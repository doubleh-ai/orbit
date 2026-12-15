"""Universal 30-day Recycle Bin (Trash) across all Orbit cabins."""

from __future__ import annotations

import hashlib
import json
import os
import secrets
import stat
import time
from typing import Any

from . import config, ledger, trip_calendar, trip_changes, trip_document_links as links

VALID_RETENTION_DAYS = (7, 14, 30, 90)
VALID_CABINS = ("triage", "schedule", "work", "trips", "ledger", "life", "connections", "agents")
TRIP_VERSION = "trip_item_version"
TRIP_ATTACHMENT_RECOVERY = "trip_attachment_recovery"
TRIP_VERSION_FIELDS = (
    "day_index", "end_day", "title_zh", "title_en", "meta_zh", "meta_en", "code_badge",
    "start_time", "end_time", "origin_tz", "dest_tz", "day_offset", "travelers_json", "assignee", "address",
)
_VISIBLE_HISTORY = """(entity_kind != 'trip_item_version' OR EXISTS (
    SELECT 1 FROM trip_items i JOIN project_members m ON m.project_id=i.project_id
    WHERE i.id=CAST(trash_items.original_id AS INTEGER)
    AND i.project_id=json_extract(trash_items.payload_json,'$.project_id')
    AND i.kind != 'checklist' AND m.user_id=trash_items.user_id AND m.role IN ('owner','editor')
))"""


def _now() -> int:
    return int(time.time())


def _user_retention_days(db, user_id: int) -> int:
    row = db.execute("SELECT trash_retention_days FROM users WHERE id=?", (user_id,)).fetchone()
    days = int(row["trash_retention_days"]) if row and row["trash_retention_days"] else 30
    return days if days in VALID_RETENTION_DAYS else 30


def purge_expired(db, now_ts: int | None = None) -> int:
    ts = _now() if now_ts is None else int(now_ts)
    cur = db.execute("DELETE FROM trash_items WHERE purge_after <= ?", (ts,))
    return int(cur.rowcount or 0)


def archive_item(
    db,
    *,
    user_id: int,
    cabin: str,
    entity_kind: str,
    original_id: str | int,
    title_zh: str,
    title_en: str = "",
    subtitle_zh: str = "",
    subtitle_en: str = "",
    payload: dict[str, Any],
) -> int:
    if cabin not in VALID_CABINS:
        cabin = "work"
    now = _now()
    days = _user_retention_days(db, user_id)
    purge_after = now + days * 86400
    t_zh = (title_zh or str(original_id)).strip()[:160]
    t_en = (title_en or t_zh).strip()[:160]
    s_zh = (subtitle_zh or "").strip()[:240]
    s_en = (subtitle_en or s_zh).strip()[:240]
    if entity_kind in ("project", "trip"):
        project = {k: v for k, v in payload["project"].items()
                   if k not in ("share_token", "share_passcode_hash", "coop_token", "coop_passcode_hash")}
        payload = {**payload, "project": project}
    elif entity_kind == "contact":
        payload = {**payload, "contact": {k: v for k, v in payload["contact"].items() if k != "bind_token"}}
    cur = db.execute(
        "INSERT INTO trash_items("
        "user_id,cabin,entity_kind,original_id,title_zh,title_en,subtitle_zh,subtitle_en,payload_json,deleted_at,purge_after"
        ") VALUES(?,?,?,?,?,?,?,?,?,?,?)",
        (user_id, cabin, entity_kind, str(original_id), t_zh, t_en, s_zh, s_en,
         json.dumps(payload, ensure_ascii=False), now, purge_after),
    )
    return int(cur.lastrowid)


def trash_summary(db, user_id: int) -> dict[str, Any]:
    purge_expired(db)
    days = _user_retention_days(db, user_id)
    rows = db.execute(
        f"SELECT cabin, COUNT(*) AS cnt FROM trash_items WHERE user_id=? AND {_VISIBLE_HISTORY} GROUP BY cabin",
        (user_id,),
    ).fetchall()
    by_cabin = {c: 0 for c in VALID_CABINS}
    total = 0
    for r in rows:
        by_cabin[r["cabin"]] = int(r["cnt"])
        total += int(r["cnt"])
    return {"total": total, "retention_days": days, "by_cabin": by_cabin}


def list_trash(db, user_id: int, cabin: str | None = None) -> dict[str, Any]:
    now = _now()
    purge_expired(db, now)
    summary = trash_summary(db, user_id)
    if cabin and cabin in VALID_CABINS:
        rows = db.execute(
            f"SELECT * FROM trash_items WHERE user_id=? AND cabin=? AND {_VISIBLE_HISTORY} "
            "ORDER BY deleted_at DESC, id DESC LIMIT 200",
            (user_id, cabin),
        ).fetchall()
    else:
        rows = db.execute(
            f"SELECT * FROM trash_items WHERE user_id=? AND {_VISIBLE_HISTORY} ORDER BY deleted_at DESC, id DESC LIMIT 200",
            (user_id,),
        ).fetchall()
    items = []
    for r in rows:
        rem_sec = max(0, int(r["purge_after"]) - now)
        days_left = max(1, (rem_sec + 86399) // 86400) if rem_sec > 0 else 0
        items.append({
            "id": r["id"],
            "cabin": r["cabin"],
            "entity_kind": r["entity_kind"],
            "original_id": r["original_id"],
            "title": {"zh": r["title_zh"], "en": r["title_en"]},
            "subtitle": {"zh": r["subtitle_zh"], "en": r["subtitle_en"]},
            "deleted_at": int(r["deleted_at"]),
            "purge_after": int(r["purge_after"]),
            "days_left": days_left,
        })
    return {
        "retention_days": summary["retention_days"],
        "total": summary["total"],
        "by_cabin": summary["by_cabin"],
        "items": items,
    }


def update_retention(db, user_id: int, days: int) -> dict[str, Any]:
    if days not in VALID_RETENTION_DAYS:
        raise ValueError("retention_days must be 7, 14, 30, or 90")
    db.execute("UPDATE users SET trash_retention_days=? WHERE id=?", (days, user_id))
    db.execute(
        "UPDATE trash_items SET purge_after = deleted_at + ? WHERE user_id=?",
        (days * 86400, user_id),
    )
    purge_expired(db)
    return trash_summary(db, user_id)


def delete_trash_item(db, user_id: int, trash_id: int) -> bool:
    cur = db.execute("DELETE FROM trash_items WHERE id=? AND user_id=?", (trash_id, user_id))
    return cur.rowcount > 0


def empty_trash(db, user_id: int, cabin: str | None = None) -> int:
    if cabin and cabin in VALID_CABINS:
        cur = db.execute("DELETE FROM trash_items WHERE user_id=? AND cabin=?", (user_id, cabin))
    else:
        cur = db.execute("DELETE FROM trash_items WHERE user_id=?", (user_id,))
    return int(cur.rowcount or 0)


def _table_columns(db, table: str) -> set[str]:
    return {r["name"] for r in db.execute(f"PRAGMA table_info({table})").fetchall()}


def _insert_row(db, table: str, row_dict: dict[str, Any], *, keep_id: bool = True) -> int | str:
    cols_allowed = _table_columns(db, table)
    data = {k: v for k, v in row_dict.items() if k in cols_allowed}
    if table == "trip_items" and "address" not in data and data.get("kind") in ("stay", "activity"):
        from .trip_locations import legacy_address
        data["address"] = legacy_address(data.get("meta_zh"), data.get("meta_en"))
    if not keep_id:
        data.pop("id", None)
    keys = list(data.keys())
    marks = ",".join("?" for _ in keys)
    cols_sql = ",".join(keys)
    cur = db.execute(f"INSERT INTO {table}({cols_sql}) VALUES({marks})", [data[k] for k in keys])
    return data["id"] if ("id" in data and isinstance(data["id"], str)) else int(cur.lastrowid)


def _id_available(db, table: str, row_id: Any) -> bool:
    if row_id is None:
        return False
    return db.execute(f"SELECT 1 FROM {table} WHERE id=?", (row_id,)).fetchone() is None


def _version_date(db, item, project):
    return db.execute("SELECT date(?,?)", (project["start_date"], f"{item['day_index'] - 1:+d} days")).fetchone()[0] or ""


def archive_trip_version(db, uid, item, project):
    day = _version_date(db, item, project)
    return archive_item(
        db, user_id=uid, cabin="trips", entity_kind=TRIP_VERSION, original_id=item["id"],
        title_zh=item["title_zh"], title_en=item["title_en"], subtitle_zh=day,
        payload={"project_id": item["project_id"], "created_at": item["created_at"], "kind": item["kind"],
                 "date": day, "timezone": project["timezone"], "fields": {k: item[k] for k in TRIP_VERSION_FIELDS}},
    )


def _trip_version_context(db, row, uid):
    payload = json.loads(row["payload_json"])
    pid = payload["project_id"]
    project = db.execute(
        "SELECT p.* FROM projects p JOIN project_members m ON m.project_id=p.id "
        "WHERE p.id=? AND p.domain='trip' AND m.user_id=? AND m.role IN ('owner','editor')", (pid, uid),
    ).fetchone()
    item = db.execute(
        "SELECT * FROM trip_items WHERE id=? AND project_id=? AND kind=? AND kind!='checklist' AND created_at=?",
        (row["original_id"], pid, payload["kind"], payload["created_at"]),
    ).fetchone()
    if not project or not item:
        raise KeyError("trip version unavailable")
    newest = db.execute(
        "SELECT MAX(id) FROM trash_items WHERE entity_kind=? AND original_id=? AND id>=?",
        (TRIP_VERSION, row["original_id"], row["id"]),
    ).fetchone()[0]
    base = trip_changes.version(row["id"], newest, trip_changes.item_version(item, project), project["end_date"])
    return payload, item, project, base


def _active_trash_item(db, uid, trash_id):
    row = db.execute(
        "SELECT * FROM trash_items WHERE id=? AND user_id=? AND purge_after>?", (trash_id, uid, _now()),
    ).fetchone()
    if not row:
        raise KeyError("trash item not found")
    return row


def preview_trash_item(db, uid, trash_id):
    row = _active_trash_item(db, uid, trash_id)
    if row["entity_kind"] in ("trip", TRIP_ATTACHMENT_RECOVERY):
        payload = json.loads(row["payload_json"])
        ready, blocked, version = _trip_attachment_plan(db, row, payload)
        return {
            "kind": row["entity_kind"], "base_version": version, "available_attachments": len(ready),
            "unavailable_attachments": [
                {"reason": reason, **_visible_attachment_label(attachment["document"], uid)}
                for attachment, reason in blocked
            ],
        }
    if row["entity_kind"] != TRIP_VERSION:
        raise KeyError("trip version unavailable")
    payload, item, project, base = _trip_version_context(db, row, uid)
    return {
        "base_version": base,
        "current": {"date": _version_date(db, item, project), "timezone": project["timezone"],
                    **{k: item[k] for k in TRIP_VERSION_FIELDS}},
        "historical": {"date": payload["date"], "timezone": payload["timezone"], **payload["fields"]},
    }


def _restore_trip_version(db, row, uid, base_version):
    payload, item, project, base = _trip_version_context(db, row, uid)
    if (base_version != base or payload["timezone"] != project["timezone"]
            or bool(payload["date"]) != bool(project["start_date"])):
        raise ValueError("The itinerary changed. Preview the current version again.")
    fields = payload["fields"]
    undo_id = archive_trip_version(db, uid, item, project)
    if payload["date"]:
        relative_end = fields["end_day"] - fields["day_index"]
        duration = max(0, relative_end) if item["kind"] == "stay" else fields["day_offset"]
        fields["day_index"] = trip_calendar.ensure_trip_date(db, project["id"], payload["date"], duration_days=duration)
        if fields["end_day"]:
            fields["end_day"] = fields["day_index"] + relative_end
    db.execute(
        "UPDATE trip_items SET " + ",".join(f"{key}=?" for key in TRIP_VERSION_FIELDS) + " WHERE id=? AND project_id=?",
        (*[fields[key] for key in TRIP_VERSION_FIELDS], item["id"], project["id"]),
    )
    trip_changes.after_edit(db, item, project)
    return {"ok": True, "cabin": "trips", "entity_kind": TRIP_VERSION, "restored_id": item["id"], "undo_id": undo_id}


def snapshot_trip_item(db, row):
    item = dict(row)
    original_date = None if item["kind"] == "checklist" or item["day_index"] < 1 else db.execute(
        "SELECT date(start_date, ?) FROM projects WHERE id=?", (f"+{item['day_index'] - 1} days", item["project_id"]),
    ).fetchone()[0]
    refs = [dict(r) for r in db.execute(
        "SELECT l.document_id,d.trip_item_id=l.trip_item_id AS was_primary FROM trip_document_items l "
        "JOIN trip_documents d ON d.id=l.document_id AND d.project_id=l.project_id "
        "WHERE l.project_id=? AND l.trip_item_id=?", (item["project_id"], item["id"]))]
    for ref in refs:
        if ref["was_primary"]:
            ref["fallback_primary"] = min(
                (iid for iid in links.item_ids(db, item["project_id"], ref["document_id"]) if iid != item["id"]),
                default=None,
            )
    return {"trip_item": item, "departure_date": original_date, "_document_links": refs}


def _require_project_write(db, pid, uid):
    if not db.execute("SELECT 1 FROM project_members WHERE project_id=? AND user_id=? AND role IN ('owner','editor')",
                      (pid, uid)).fetchone():
        raise ValueError("parent project is no longer writable")


def restore_trip_item(db, uid, item, *, original_date=None, document_links=()):
    item = dict(item)
    pid = item["project_id"]
    _require_project_write(db, pid, uid)
    if item["kind"] == "checklist" and item.get("packing_scope") != "shared":
        owner = db.execute("SELECT owner_id FROM projects WHERE id=?", (pid,)).fetchone()[0]
        if (item.get("packing_user_id") or owner) != uid:
            raise ValueError("packing item belongs to a different user")
    if item.get("packing_user_id") and not db.execute("SELECT 1 FROM users WHERE id=?", (item["packing_user_id"],)).fetchone():
        item["packing_user_id"] = None
    if original_date and item["kind"] != "checklist":
        nights = max(0, (item.get("end_day") or 0) - item["day_index"])
        item["day_index"] = trip_calendar.ensure_trip_date(
            db, pid, original_date, duration_days=nights if item["kind"] == "stay" else item.get("day_offset", 0))
        if item.get("end_day"):
            item["end_day"] = item["day_index"] + nights
    iid = _insert_row(db, "trip_items", item, keep_id=_id_available(db, "trip_items", item.get("id")))
    for ref in document_links:
        doc = db.execute("SELECT trip_item_id FROM trip_documents WHERE id=? AND project_id=?",
                         (ref["document_id"], pid)).fetchone()
        if doc:
            links.append_items(db, pid, ref["document_id"], [iid])
            if ref["was_primary"] and doc["trip_item_id"] == ref.get("fallback_primary"):
                db.execute("UPDATE trip_documents SET trip_item_id=? WHERE id=? AND project_id=?",
                           (iid, ref["document_id"], pid))
    return iid


def snapshot_trip_documents(db, pid):
    return {
        "trip_documents": [dict(r) for r in db.execute("SELECT * FROM trip_documents WHERE project_id=?", (pid,))],
        "trip_document_items": [dict(r) for r in db.execute("SELECT * FROM trip_document_items WHERE project_id=?", (pid,))],
        "chat_trip_archives": [dict(r) for r in db.execute("SELECT * FROM chat_trip_archives WHERE project_id=?", (pid,))],
    }


def snapshot_document_archives(db, pid, doc_id):
    return [dict(r) for r in db.execute(
        "SELECT * FROM chat_trip_archives WHERE project_id=? AND document_id=?", (pid, doc_id),
    )]


def _restore_document_archive(db, pid, doc_id, arc):
    db.execute(
        "INSERT INTO chat_trip_archives(attachment_id,project_id,document_id) "
        "SELECT a.id,d.project_id,d.id FROM chat_attachments a JOIN trip_documents d ON d.uploader_user_id=a.user_id "
        "WHERE a.id=? AND d.project_id=? AND d.id=? "
        "ON CONFLICT(attachment_id,project_id) DO UPDATE SET document_id=excluded.document_id "
        "WHERE NOT EXISTS (SELECT 1 FROM trip_documents existing "
        "WHERE existing.id=chat_trip_archives.document_id AND existing.project_id=chat_trip_archives.project_id)",
        (arc["attachment_id"], pid, doc_id),
    )


def _document_uploader_available(db, doc):
    uid = doc.get("uploader_user_id")
    if uid is None:
        return doc.get("visibility") != "private"
    return db.execute("SELECT 1 FROM users WHERE id=?", (uid,)).fetchone() is not None


def _document_file_issue(doc):
    try:
        base = config.data_dir().resolve()
        vault = base / "trip_vault"
        path = base / (doc.get("local_rel_path") or "")
        if vault not in path.parents or path.resolve() != path:
            return "missing"
        fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
        with os.fdopen(fd, "rb") as file:
            info = os.fstat(file.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_size != doc["byte_size"]:
                return "damaged"
            if hashlib.file_digest(file, "sha256").hexdigest() != doc.get("sha256"):
                return "damaged"
            current = path.stat(follow_symlinks=False)
            if (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns) != (
                    current.st_dev, current.st_ino, current.st_size, current.st_mtime_ns, current.st_ctime_ns):
                return "damaged"
    except FileNotFoundError:
        return "missing"
    except (OSError, RuntimeError, ValueError):
        return "damaged"
    return None


def _insert_restored_document(db, pid, doc, item_ids):
    row = {**doc, "project_id": pid}
    available = {r[0] for r in db.execute("SELECT id FROM trip_items WHERE project_id=?", (pid,))}
    ids = [i for i in item_ids if i in available]
    row["trip_item_id"] = ids[0] if ids else None
    if row.get("uploader_user_id") is None:
        row["uploader_user_id"] = db.execute("SELECT owner_id FROM projects WHERE id=?", (pid,)).fetchone()[0]
    row["visibility"] = "private"
    if not _id_available(db, "trip_documents", row["id"]):
        row["id"] = secrets.token_hex(16)
    doc_id = _insert_row(db, "trip_documents", row)
    links.append_items(db, pid, doc_id, ids)
    return doc_id


def _trip_attachment_snapshot(payload):
    pid = payload["project"]["id"]
    refs = {}
    for ref in payload.get("trip_document_items", []):
        if ref["project_id"] == pid:
            refs.setdefault(ref["document_id"], []).append(ref["trip_item_id"])
    archives = {}
    for arc in payload.get("chat_trip_archives", []):
        if arc["project_id"] == pid:
            archives.setdefault(arc["document_id"], []).append(arc)
    attachments = []
    for doc in payload.get("trip_documents", []):
        if doc["project_id"] != pid:
            continue
        primary = doc["trip_item_id"]
        ids = ([primary] if primary is not None else []) + refs.get(doc["id"], [])
        attachments.append({"document": doc, "item_ids": list(dict.fromkeys(ids)), "archives": archives.get(doc["id"], [])})
    return attachments


def _visible_attachment_label(doc, uid):
    if doc.get("visibility") == "private" and doc.get("uploader_user_id") != uid:
        return {"name": None, "title": None}
    return {"name": doc.get("original_name") or None, "title": doc.get("title") or None}


def _trip_attachment_plan(db, row, payload):
    project = payload["project"]
    if row["entity_kind"] == TRIP_ATTACHMENT_RECOVERY:
        uid = row["user_id"]
        target = db.execute(
            "SELECT 1 FROM projects p JOIN project_members m ON m.project_id=p.id "
            "WHERE p.id=? AND p.slug=? AND p.created_at=? AND p.domain='trip' "
            "AND p.owner_id=? AND m.user_id=? AND m.role='owner'",
            (project["id"], project["slug"], project["created_at"], uid, uid),
        ).fetchone()
        if not target:
            raise KeyError("attachment recovery unavailable")
        attachments = payload["attachments"]
    else:
        attachments = _trip_attachment_snapshot(payload)
    ready, blocked, statuses = [], [], []
    for attachment in attachments:
        doc = attachment["document"]
        issue = _document_file_issue(doc) if _document_uploader_available(db, doc) else "uploader"
        statuses.append((doc["id"], issue))
        if issue:
            blocked.append((attachment, issue))
        else:
            ready.append(attachment)
    version = trip_changes.version(row["id"], row["user_id"], row["entity_kind"], project["id"], statuses)
    return ready, blocked, version


def _restore_trip_attachments(db, pid, attachments):
    for attachment in attachments:
        # Restoring the local copy does not republish a previously exported Drive link.
        doc = {**attachment["document"], "storage_backend": "local", "gdrive_file_id": "",
               "gdrive_web_url": "", "gdrive_synced_at": 0}
        doc_id = _insert_restored_document(db, pid, doc, attachment["item_ids"])
        for arc in attachment["archives"]:
            _restore_document_archive(db, pid, doc_id, arc)


def _keep_pending_attachments(db, row, project, pid, blocked):
    payload = {
        "project": {"id": pid, "slug": project["slug"], "created_at": project["created_at"]},
        "attachments": [attachment for attachment, _ in blocked],
    }
    db.execute(
        "UPDATE trash_items SET entity_kind=?, original_id=?, payload_json=? WHERE id=? AND user_id=?",
        (TRIP_ATTACHMENT_RECOVERY, str(pid), json.dumps(payload, ensure_ascii=False), row["id"], row["user_id"]),
    )


def snapshot_ledger(db, book):
    return {
        "ledger": {k: book[k] for k in book.keys() if k not in ("share_token", "share_passcode_hash")},
        "participants": [dict(r) for r in db.execute("SELECT * FROM ledger_participants WHERE ledger_id=?", (book["id"],))],
        "entries": [dict(r) for r in db.execute("SELECT * FROM ledger_entries WHERE ledger_id=?", (book["id"],))],
    }


def _restore_ledger(db, uid, payload, *, pid=None, expense_map=None):
    book = dict(payload["ledger"])
    book.update(owner_id=uid, project_id=pid, updated_at=_now(), share_token=secrets.token_urlsafe(16),
                share_enabled=0, share_passcode_hash="")
    lid = _insert_row(db, "ledgers", book, keep_id=_id_available(db, "ledgers", book["id"]))
    for part in payload.get("participants", []):
        participant = {**part, "ledger_id": lid}
        if participant["user_id"] != uid:
            participant.update(user_id=None, role="editor")
        _insert_row(db, "ledger_participants", participant, keep_id=False)
    restored = {}
    for entry in sorted(payload.get("entries", []), key=lambda entry: bool(entry.get("refund_of"))):
        e = {**entry, "ledger_id": lid}
        if e.get("refund_of"):
            if e["refund_of"] not in restored:
                raise ValueError("The original expense is missing from this snapshot.")
            e["refund_of"] = restored[e["refund_of"]]
        if e.get("created_by_user_id") and not db.execute("SELECT 1 FROM users WHERE id=?", (e["created_by_user_id"],)).fetchone():
            e["created_by_user_id"] = None
        e["source_trip_expense_id"] = (expense_map or {}).get(e.get("source_trip_expense_id"))
        restored[entry["id"]] = _insert_row(db, "ledger_entries", e, keep_id=False)
    return lid


def restore_trash_item(db, user_id: int, trash_id: int, base_version: str | None = None, *,
                       allow_partial: bool = False) -> dict[str, Any]:
    row = _active_trash_item(db, user_id, trash_id)
    kind = row["entity_kind"]
    if allow_partial and kind not in ("trip", TRIP_ATTACHMENT_RECOVERY):
        raise ValueError("Partial restore is only available for trips.")
    if kind == TRIP_VERSION:
        return _restore_trip_version(db, row, user_id, base_version)
    cabin = row["cabin"]
    payload = json.loads(row["payload_json"] or "{}")
    restored_id: Any = None
    now = _now()
    ready, blocked = [], []

    if kind in ("trip", TRIP_ATTACHMENT_RECOVERY):
        ready, blocked, version = _trip_attachment_plan(db, row, payload)
        needs_preview = bool(blocked) or allow_partial or kind == TRIP_ATTACHMENT_RECOVERY
        if ((needs_preview or base_version is not None) and base_version != version
                or (blocked and not allow_partial) or (kind == TRIP_ATTACHMENT_RECOVERY and not ready)):
            raise ValueError("trip_restore_preview_required")

    if kind in ("project", "trip"):
        proj = dict(payload.get("project") or {})
        proj.update(owner_id=user_id, updated_at=now, visibility="private", share_enabled=0,
                    share_token=secrets.token_urlsafe(14) if kind == "project" else "", share_passcode_hash="",
                    coop_enabled=0, coop_token="", coop_passcode_hash="")
        keep_id = _id_available(db, "projects", proj.get("id"))
        new_pid = int(_insert_row(db, "projects", proj, keep_id=keep_id))
        restored_id = new_pid
        db.execute("INSERT INTO project_members(project_id,user_id,role,joined_at) VALUES(?,?,?,?)",
                   (new_pid, user_id, "owner", now))
        if kind == "project":
            ms_map: dict[int, int] = {}
            for ms in payload.get("milestones") or []:
                old_mid = ms.get("id")
                ms_copy = dict(ms)
                ms_copy["project_id"] = new_pid
                ms_keep = _id_available(db, "project_milestones", old_mid)
                new_mid = int(_insert_row(db, "project_milestones", ms_copy, keep_id=ms_keep))
                if old_mid is not None:
                    ms_map[int(old_mid)] = new_mid
            for upd in payload.get("updates") or []:
                u_copy = dict(upd)
                u_copy["project_id"] = new_pid
                if u_copy.get("author_id") and not db.execute("SELECT 1 FROM users WHERE id=?", (u_copy["author_id"],)).fetchone():
                    u_copy["author_id"] = user_id
                _insert_row(db, "project_updates", u_copy, keep_id=False)
            for item in payload.get("detached_tasks") or []:
                if not isinstance(item, dict) or not item.get("detached_version"):
                    continue
                tid = item["id"]
                current = db.execute("SELECT * FROM tasks WHERE id=? AND project_id IS NULL AND owner_id=?",
                                     (tid, user_id)).fetchone()
                if not current or trip_changes.version(dict(current)) != item["detached_version"]:
                    continue
                old_ms = item.get("milestone_id")
                mapped_ms = ms_map.get(int(old_ms)) if old_ms is not None else None
                db.execute(
                    "UPDATE tasks SET project_id=?, milestone_id=?, updated_at=? WHERE id=? AND project_id IS NULL AND owner_id=?",
                    (new_pid, mapped_ms, now, tid, user_id),
                )
        else:
            item_map = {}
            for ti in payload.get("trip_items") or []:
                if ti["project_id"] != proj["id"]:
                    continue
                ti_copy = dict(ti)
                ti_copy["project_id"] = new_pid
                if ti_copy.get("packing_user_id") and not db.execute("SELECT 1 FROM users WHERE id=?", (ti_copy["packing_user_id"],)).fetchone():
                    ti_copy["packing_user_id"] = None
                item_map[ti["id"]] = _insert_row(db, "trip_items", ti_copy, keep_id=_id_available(db, "trip_items", ti_copy.get("id")))
            for todo in payload.get("trip_todos", []):
                _insert_row(db, "trip_todos", {**todo, "project_id": new_pid},
                            keep_id=_id_available(db, "trip_todos", todo["id"]))
            expense_map = {}
            for te in payload.get("trip_expenses") or []:
                te_copy = dict(te)
                te_copy["project_id"] = new_pid
                if te_copy.get("user_id") and not db.execute("SELECT 1 FROM users WHERE id=?", (te_copy["user_id"],)).fetchone():
                    te_copy["user_id"] = user_id
                expense_map[te["id"]] = _insert_row(
                    db, "trip_expenses", te_copy, keep_id=_id_available(db, "trip_expenses", te_copy.get("id")),
                )
            if payload.get("trip_ledger"):
                _restore_ledger(db, user_id, payload["trip_ledger"], pid=new_pid, expense_map=expense_map)
            user_row = db.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone()
            if user_row:
                ledger.ensure_ledgers_synced(db, user_row)
            for attachment in ready + [attachment for attachment, _ in blocked]:
                attachment["item_ids"] = [item_map[i] for i in attachment["item_ids"] if i in item_map]
            _restore_trip_attachments(db, new_pid, ready)
            if blocked:
                _keep_pending_attachments(db, row, proj, new_pid, blocked)

    elif kind == TRIP_ATTACHMENT_RECOVERY:
        project = payload["project"]
        restored_id = project["id"]
        _restore_trip_attachments(db, restored_id, ready)
        if blocked:
            _keep_pending_attachments(db, row, project, restored_id, blocked)

    elif kind == "milestone":
        ms = dict(payload.get("milestone") or {})
        pid = ms.get("project_id")
        _require_project_write(db, pid, user_id)
        new_mid = int(_insert_row(db, "project_milestones", ms, keep_id=_id_available(db, "project_milestones", ms.get("id"))))
        restored_id = new_mid
        for tid in payload.get("task_ids") or []:
            db.execute("UPDATE tasks SET milestone_id=?, updated_at=? WHERE id=? AND project_id=? AND milestone_id IS NULL",
                       (new_mid, now, tid, pid))

    elif kind == "task":
        t = dict(payload.get("task") or {})
        pid = t.get("project_id")
        if pid is not None:
            _require_project_write(db, pid, user_id)
        elif t.get("owner_id") not in (None, user_id):
            raise ValueError("task belongs to a different user")
        mid = t.get("milestone_id")
        if mid is not None and not db.execute("SELECT 1 FROM project_milestones WHERE id=? AND project_id=?", (mid, pid)).fetchone():
            t["milestone_id"] = None
        if not t.get("owner_id"):
            t["owner_id"] = user_id
        t["updated_at"] = now
        new_tid = int(_insert_row(db, "tasks", t, keep_id=_id_available(db, "tasks", t.get("id"))))
        restored_id = new_tid
        for st in payload.get("subtasks") or []:
            st_copy = dict(st)
            st_copy["task_id"] = str(new_tid)
            if not _id_available(db, "task_subtasks", st_copy.get("id")):
                st_copy["id"] = f"st-{secrets.token_hex(8)}"
            _insert_row(db, "task_subtasks", st_copy, keep_id=True)
        for cm in payload.get("comments") or []:
            cm_copy = dict(cm)
            cm_copy["task_id"] = str(new_tid)
            if not _id_available(db, "task_comments", cm_copy.get("id")):
                cm_copy["id"] = f"cm-{secrets.token_hex(8)}"
            _insert_row(db, "task_comments", cm_copy, keep_id=True)

    elif kind == "trip_item":
        ti = dict(payload.get("trip_item") or {})
        restored_id = restore_trip_item(db, user_id, ti, original_date=payload.get("departure_date"),
                                        document_links=payload.get("_document_links", []))

    elif kind == "trip_expense":
        te = dict(payload.get("trip_expense") or {})
        pid = te.get("project_id")
        if not db.execute("SELECT 1 FROM project_members WHERE project_id=? AND user_id=? AND role IN ('owner','editor')",
                          (pid, user_id)).fetchone():
            raise ValueError("parent trip is no longer writable")
        linked = dict(payload.get("entry") or {})
        if linked:
            book = ledger.member_book(db, linked["ledger_id"], user_id)
            if (not ledger.can_write(book) or book["project_id"] != pid
                    or payload["base_currency"] != book["base_currency"]):
                raise ValueError("The linked trip ledger is missing or its currency changed.")
        restored_id = int(_insert_row(db, "trip_expenses", te, keep_id=_id_available(db, "trip_expenses", te.get("id"))))
        if linked:
            linked["source_trip_expense_id"] = restored_id
            _insert_row(db, "ledger_entries", linked, keep_id=_id_available(db, "ledger_entries", linked["id"]))
        ledger.ensure_trip_ledger(db, pid, user_id)

    elif kind == "trip_document":
        td = dict(payload.get("trip_document") or {})
        pid = td.get("project_id")
        _require_project_write(db, pid, user_id)
        if td.get("visibility") == "private" and td.get("uploader_user_id") != user_id:
            raise ValueError("private attachment belongs to a different user")
        if not _document_uploader_available(db, td):
            raise ValueError("original uploader no longer exists")
        if _document_file_issue(td):
            raise ValueError("A retained attachment is missing or damaged.")
        restored_id = _insert_restored_document(db, pid, td, payload.get("trip_item_ids", [td.get("trip_item_id")]))
        for ar in payload.get("chat_trip_archives", []):
            _restore_document_archive(db, pid, restored_id, ar)

    elif kind == "trip_todo":
        tt = dict(payload.get("trip_todo") or {})
        pid = tt.get("project_id")
        _require_project_write(db, pid, user_id)
        tt["updated_at"] = now
        restored_id = _insert_row(db, "trip_todos", tt, keep_id=_id_available(db, "trip_todos", tt.get("id")))

    elif kind == "schedule_block":
        blk = dict(payload.get("block") or {})
        blk["user_id"] = user_id
        if blk.get("task_id") and not db.execute("SELECT 1 FROM tasks WHERE id=?", (blk["task_id"],)).fetchone():
            blk["task_id"] = None
        if blk.get("subscription_id") and not db.execute("SELECT 1 FROM ics_subscriptions WHERE id=?", (blk["subscription_id"],)).fetchone():
            blk["subscription_id"] = None
        restored_id = _insert_row(db, "schedule_blocks", blk, keep_id=_id_available(db, "schedule_blocks", blk.get("id")))

    elif kind == "ics_subscription":
        sub = dict(payload.get("subscription") or {})
        sub["user_id"] = user_id
        new_sid = int(_insert_row(db, "ics_subscriptions", sub, keep_id=_id_available(db, "ics_subscriptions", sub.get("id"))))
        restored_id = new_sid
        for blk in payload.get("blocks") or []:
            b_copy = dict(blk)
            b_copy["user_id"] = user_id
            b_copy["subscription_id"] = new_sid
            _insert_row(db, "schedule_blocks", b_copy, keep_id=_id_available(db, "schedule_blocks", b_copy.get("id")))

    elif kind == "ledger":
        restored_id = _restore_ledger(db, user_id, payload)

    elif kind == "ledger_entry":
        e = dict(payload.get("entry") or {})
        lid = e.get("ledger_id")
        book = ledger.member_book(db, lid, user_id)
        if not book:
            raise ValueError("parent ledger no longer exists")
        if e.get("created_by_user_id") and not db.execute("SELECT 1 FROM users WHERE id=?", (e["created_by_user_id"],)).fetchone():
            e["created_by_user_id"] = user_id
        if not ledger.can_write(book):
            raise ValueError("ledger is no longer writable")
        if book["owner_id"] != user_id and e.get("created_by_user_id") != user_id:
            raise ValueError("only the owner or creator can restore this entry")
        if payload.get("base_currency") and book["base_currency"] != payload["base_currency"]:
            raise ValueError("The ledger currency changed after this entry was deleted.")
        if ledger.debt.is_debt(book):
            if not payload.get("debt_entry") or not payload.get("base_currency") or e.get("split_mode") != "reimburse":
                raise ValueError("Record this entry again using its debt direction and original currency.")
            parties = ledger.debt.party_identities(db, lid, e)
            if len(parties) != 2 or parties != payload.get("parties"):
                raise ValueError("The original debt participants must still belong to the ledger.")
            ledger.debt.check_change(db, lid, adding=e)
        if e.get("refund_of"):
            remaining = db.execute(
                "SELECT amount + COALESCE((SELECT SUM(amount) FROM ledger_entries WHERE refund_of=o.id),0),o.edit_revision "
                "FROM ledger_entries o WHERE o.id=? AND o.ledger_id=? AND o.currency=? AND o.amount>0",
                (e["refund_of"], lid, e["currency"]),
            ).fetchone()
            if (not remaining or round(remaining[0]+e["amount"], 2) < 0
                    or remaining["edit_revision"] != payload.get("refund_parent_revision", 0)):
                raise ValueError("The original expense is missing or its refundable balance changed.")
        if book["project_id"] and e.get("source_trip_expense_id"):
            e["source_trip_expense_id"] = None
        restored_id = _insert_row(db, "ledger_entries", e, keep_id=_id_available(db, "ledger_entries", e.get("id")))
        new_entry = db.execute("SELECT * FROM ledger_entries WHERE id=?", (restored_id,)).fetchone()
        ledger.sync_ledger_entry_to_trip_expense(db, book, new_entry, e.get("created_by_user_id"))

    elif kind == "vault_item":
        v = dict(payload.get("vault_item") or {})
        v["user_id"] = user_id
        v["updated_at"] = now
        restored_id = _insert_row(db, "life_vault", v, keep_id=_id_available(db, "life_vault", v.get("id")))

    elif kind == "habit":
        h = dict(payload.get("habit") or {})
        h["user_id"] = str(user_id)
        hid = h.get("id")
        if not _id_available(db, "habits", hid):
            hid = f"hb-{secrets.token_hex(8)}"
            h["id"] = hid
        restored_id = _insert_row(db, "habits", h, keep_id=True)
        for lg in payload.get("logs") or []:
            lg_copy = dict(lg)
            lg_copy["habit_id"] = str(restored_id)
            lg_copy["user_id"] = str(user_id)
            if not _id_available(db, "habit_logs", lg_copy.get("id")):
                lg_copy["id"] = f"hl-{secrets.token_hex(8)}"
            db.execute(
                "INSERT OR IGNORE INTO habit_logs(id,habit_id,user_id,log_date,done,created_at) VALUES(?,?,?,?,?,?)",
                (lg_copy["id"], lg_copy["habit_id"], lg_copy["user_id"], lg_copy["log_date"], lg_copy.get("done", 1), lg_copy.get("created_at", "")),
            )

    elif kind == "journal_entry":
        j = dict(payload.get("journal_entry") or {})
        j["user_id"] = str(user_id)
        if j.get("source") == "shutdown":
            existing = db.execute(
                "SELECT id FROM journal_entries WHERE user_id=? AND entry_date=? AND source='shutdown'",
                (str(user_id), j.get("entry_date", "")),
            ).fetchone()
            if existing:
                j["source"] = "manual"
        if not _id_available(db, "journal_entries", j.get("id")):
            j["id"] = f"jn-{secrets.token_hex(8)}"
        restored_id = _insert_row(db, "journal_entries", j, keep_id=True)

    elif kind == "memory":
        m = dict(payload.get("memory") or {})
        m["user_id"] = str(user_id)
        if not _id_available(db, "companion_memories", m.get("id")):
            m["id"] = f"mem-{secrets.token_hex(8)}"
        restored_id = _insert_row(db, "companion_memories", m, keep_id=True)

    elif kind == "contact":
        c = dict(payload.get("contact") or {})
        c["owner_id"] = user_id
        c["linked_user_id"] = None
        c["updated_at"] = now
        c["bind_token"] = "bnd_" + secrets.token_urlsafe(12)
        restored_id = _insert_row(db, "network_contacts", c, keep_id=_id_available(db, "network_contacts", c.get("id")))

    elif kind == "triage_item":
        ti = dict(payload.get("triage_item") or {})
        tid = ti.get("id")
        wake_at = ti.get("wake_at") if ti.get("status") == "snoozed" else None
        ti["status"] = "snoozed" if wake_at and wake_at > time.time() else "pending"
        ti["wake_at"] = wake_at if ti["status"] == "snoozed" else None
        current = db.execute("SELECT * FROM triage_items WHERE id=? AND user_id=?", (tid, user_id)).fetchone()
        if current:
            newest = db.execute(
                "SELECT MAX(id) FROM trash_items WHERE user_id=? AND entity_kind='triage_item' AND original_id=?",
                (user_id, row["original_id"]),
            ).fetchone()[0]
            if current["status"] != "dismissed" or newest != row["id"]:
                raise ValueError("The current triage item changed after dismissal.")
            db.execute("UPDATE triage_items SET status=?,wake_at=? WHERE id=? AND user_id=?",
                       (ti["status"], ti["wake_at"], tid, user_id))
            restored_id = tid
        else:
            ti["user_id"] = user_id
            if ti.get("project_id") and not db.execute("SELECT 1 FROM projects WHERE id=?", (ti["project_id"],)).fetchone():
                ti["project_id"] = None
            restored_id = _insert_row(db, "triage_items", ti, keep_id=_id_available(db, "triage_items", tid))
    else:
        raise ValueError(f"unsupported trash entity_kind: {kind}")

    if not blocked:
        db.execute("DELETE FROM trash_items WHERE id=? AND user_id=?", (trash_id, user_id))
    return {"ok": True, "cabin": cabin, "entity_kind": kind, "restored_id": restored_id,
            **({"remaining_attachments": len(blocked)} if blocked else {})}
