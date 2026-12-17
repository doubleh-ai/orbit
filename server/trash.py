"""Universal 30-day Recycle Bin (Trash) across all Orbit cabins."""

from __future__ import annotations

import hashlib
import json
import os
import secrets
import stat
import time
from typing import Any

from . import config, ledger, schedule, trip_calendar, trip_changes, trip_document_links as links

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


def _review_rows(db, user_id: int, now: int, *, trash_id=None):
    # Only the list fields travel to the client. Most archives are immutable;
    # a partial trip recovery can replace the pending files under the same id.
    sql = f"""SELECT id, cabin, entity_kind, original_id, title_zh, title_en,
                     subtitle_zh, subtitle_en, deleted_at, purge_after,
                     CASE WHEN entity_kind='trip_attachment_recovery' THEN payload_json END AS pending
              FROM trash_items WHERE user_id=? AND purge_after>? AND {_VISIBLE_HISTORY}"""
    args = [user_id, now]
    if trash_id is not None:
        sql += " AND id=?"
        args.append(trash_id)
    return db.execute(sql + " ORDER BY deleted_at DESC, id DESC", args).fetchall()


def _item_version(user_id, row):
    return trip_changes.version("trash-item", user_id, *row)


def _review(user_id, rows, days, now):
    # Bind destructive actions to the exact displayed set, not just its size.
    groups = {c: [] for c in (*VALID_CABINS, "all")}
    for row in rows:
        version = _item_version(user_id, row)
        groups["all"].append(version)
        groups[row["cabin"]].append(version)
    versions = {c: trip_changes.version("trash", user_id, c, keys) for c, keys in groups.items()}
    options = {}
    for target in VALID_RETENTION_DAYS:
        expiring = sum(row["deleted_at"] + target * 86400 <= now for row in rows)
        options[target] = {
            "expires_now": expiring,
            "version": trip_changes.version("retention", versions["all"], days, target, expiring),
        }
    return groups["all"], versions, options


def list_trash(db, user_id: int, cabin: str | None = None) -> dict[str, Any]:
    now = _now()
    purge_expired(db, now)
    days = _user_retention_days(db, user_id)
    rows = _review_rows(db, user_id, now)
    keys, versions, options = _review(user_id, rows, days, now)
    items = []
    counts = dict.fromkeys(VALID_CABINS, 0)
    for r, version in zip(rows, keys):
        counts[r["cabin"]] += 1
        if cabin is not None and cabin != r["cabin"]:
            continue
        items.append({
            "id": r["id"],
            "version": version,
            "cabin": r["cabin"],
            "entity_kind": r["entity_kind"],
            "original_id": r["original_id"],
            "title": {"zh": r["title_zh"], "en": r["title_en"]},
            "subtitle": {"zh": r["subtitle_zh"], "en": r["subtitle_en"]},
            "deleted_at": int(r["deleted_at"]),
            "purge_after": int(r["purge_after"]),
            "days_left": (int(r["purge_after"]) - now + 86399) // 86400,
        })
    return {
        "retention_days": days, "retention_options": options, "versions": versions,
        "total": len(rows), "by_cabin": counts, "items": items,
    }


class ReviewChanged(Exception):
    """The old confirmation no longer authorizes this action."""


def _require_review(expected, actual):
    if expected != actual:
        raise ReviewChanged()


def update_retention(db, user_id: int, days: int, *, expected=None) -> dict[str, Any]:
    if days not in VALID_RETENTION_DAYS:
        raise ValueError("retention_days must be 7, 14, 30, or 90")
    now = _now()
    purge_expired(db, now)
    previous = _user_retention_days(db, user_id)
    rows = _review_rows(db, user_id, now)
    if expected is not None or (rows and days < previous):
        _, _, options = _review(user_id, rows, previous, now)
        _require_review(expected, options[days]["version"])
    db.execute("UPDATE users SET trash_retention_days=? WHERE id=?", (days, user_id))
    # Inaccessible itinerary history keeps its original expiry.
    db.execute(
        f"UPDATE trash_items SET purge_after=deleted_at + ? WHERE user_id=? AND {_VISIBLE_HISTORY}",
        (days * 86400, user_id),
    )
    return trash_summary(db, user_id)


def delete_trash_item(db, user_id: int, trash_id: int, *, expected=None) -> bool:
    rows = _review_rows(db, user_id, _now(), trash_id=trash_id)
    if not rows:
        return False
    _require_review(expected, _item_version(user_id, rows[0]))
    cur = db.execute("DELETE FROM trash_items WHERE id=? AND user_id=?", (trash_id, user_id))
    return cur.rowcount > 0


def empty_trash(db, user_id: int, cabin: str | None = None, *, expected=None) -> int:
    if cabin is not None and cabin not in VALID_CABINS:
        raise ValueError("invalid cabin")
    now = _now()
    rows = _review_rows(db, user_id, now)
    _, versions, _ = _review(user_id, rows, _user_retention_days(db, user_id), now)
    _require_review(expected, versions[cabin or "all"])
    ids = [(r["id"], user_id) for r in rows if cabin is None or r["cabin"] == cabin]
    cur = db.executemany("DELETE FROM trash_items WHERE id=? AND user_id=?", ids)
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


def _snapshot_trip_reminders(db, pid, item_id=None):
    # Both tables cascade on leg deletion. The target is already a one-way
    # channel fingerprint, never a push endpoint or notification credential.
    params = (pid, item_id, item_id)
    return {
        "claims": [dict(r) for r in db.execute(
            "SELECT c.user_id,c.item_id,c.kind,c.scheduled_at FROM trip_notification_claims c "
            "JOIN trip_items i ON i.id=c.item_id WHERE i.project_id=? AND (? IS NULL OR i.id=?)", params)],
        "targets": [dict(r) for r in db.execute(
            "SELECT user_id,item_id,tag,hex(target) AS target,expires_at,status FROM trip_notification_targets "
            "WHERE project_id=? AND (? IS NULL OR item_id=?)", params)],
    }


def _restore_trip_reminders(db, pid, item_map, snapshot):
    # Preserve deduplication across a later re-invite, but only reinstate
    # individual delivery states for current members of the restored trip.
    db.executemany(
        "INSERT INTO trip_notification_claims(user_id,item_id,kind,scheduled_at) "
        "SELECT id,?,?,? FROM users WHERE id=?",
        [(item_map[c["item_id"]], c["kind"], c["scheduled_at"], c["user_id"])
         for c in snapshot.get("claims", []) if c["item_id"] in item_map],
    )
    db.executemany(
        "INSERT INTO trip_notification_targets(user_id,project_id,item_id,tag,target,expires_at,status) "
        "SELECT user_id,project_id,?,?,?,?,? FROM project_members WHERE project_id=? AND user_id=?",
        [(t["item_id"], t["tag"], bytes.fromhex(t["target"]), t["expires_at"], t["status"], pid, t["user_id"])
         for t in snapshot.get("targets", []) if item_map.get(t["item_id"]) == t["item_id"]],
    )


def snapshot_trip_receipts(db, pid):
    return {
        "_reminders": _snapshot_trip_reminders(db, pid),
        "_imports": [dict(r) for r in db.execute(
            "SELECT user_id,request_id,digest,committed_ids,saved_at,source_documents FROM trip_import_receipts "
            "WHERE project_id=? ORDER BY rowid", (pid,))],
    }


def _restore_trip_receipts(db, pid, item_map, payload):
    _restore_trip_reminders(db, pid, item_map, payload.get("_reminders", {}))
    # Keep the importing account and the original confirmation time. A missing
    # leg must still produce a conflict on retry instead of creating a new leg.
    for receipt in payload.get("_imports", []):
        saved = json.loads(receipt["committed_ids"])
        ids = saved["ids"] if isinstance(saved, dict) else saved
        ids[:] = [item_map.get(i, i) for i in ids]
        db.execute(
            "INSERT INTO trip_import_receipts(project_id,user_id,request_id,digest,committed_ids,saved_at,source_documents) "
            "SELECT ?,id,?,?,?,?,? FROM users WHERE id=?",
            (pid, receipt["request_id"], receipt["digest"], json.dumps(saved), receipt["saved_at"],
             receipt["source_documents"], receipt["user_id"]),
        )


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
    return {"trip_item": item, "departure_date": original_date, "_document_links": refs,
            "_reminders": _snapshot_trip_reminders(db, item["project_id"], item["id"])}


def _require_project_write(db, pid, uid):
    if not db.execute("SELECT 1 FROM project_members WHERE project_id=? AND user_id=? AND role IN ('owner','editor')",
                      (pid, uid)).fetchone():
        raise ValueError("parent project is no longer writable")


def restore_trip_item(db, uid, item, *, original_date=None, document_links=(), reminders=None):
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
    if reminders:
        _restore_trip_reminders(db, pid, {item["id"]: iid}, reminders)
    for ref in document_links:
        doc = db.execute("SELECT trip_item_id FROM trip_documents WHERE id=? AND project_id=?",
                         (ref["document_id"], pid)).fetchone()
        if doc:
            links.append_items(db, pid, ref["document_id"], [iid])
            if ref["was_primary"] and doc["trip_item_id"] == ref.get("fallback_primary"):
                db.execute("UPDATE trip_documents SET trip_item_id=? WHERE id=? AND project_id=?",
                           (iid, ref["document_id"], pid))
    return iid


_TASK_TIME_FIELDS = {
    # A conflict flag can change because of unrelated calendar activity.
    "schedule_blocks": "id,user_id,created_at,date,start_time,end_time,title_zh,title_en,track,kind,source",
    "focus_sessions": "id,user_id,created_at,started_at,ended_at,status,actual_min",
}


def _task_grants(db, task):
    if task["project_id"] is None:
        return {int(task["owner_id"]): "owner"}
    # Reinviting a member can reuse their ID, role and even join timestamp.
    return {r["user_id"]: "owner" if r["role"] == "owner" else r["members_version"]
            for r in db.execute(
                "SELECT m.user_id,m.role,p.members_version FROM project_members m "
                "JOIN projects p ON p.id=m.project_id WHERE m.project_id=?", (task["project_id"],))}


def snapshot_task_time_links(db, task):
    """Only save references and digests, never another member's private calendar or focus history."""
    grants = _task_grants(db, task)
    return {
        table: {str(r["id"]): trip_changes.version(tuple(r), grants[uid])
                for r in db.execute(f"SELECT {fields} FROM {table} WHERE task_id=?", (task["id"],))
                if (uid := int(r["user_id"])) in grants}
        for table, fields in _TASK_TIME_FIELDS.items()
    }


def _restore_task_time_links(db, task, tid, refs):
    # ON DELETE SET NULL detached these rows. A later edit, reassignment or
    # change of access takes precedence over the archived link.
    grants = _task_grants(db, task)
    for table, fields in _TASK_TIME_FIELDS.items():
        saved = refs.get(table)
        if not saved:
            continue
        rows = db.execute(
            f"SELECT {fields} FROM {table} WHERE task_id IS NULL AND id IN (SELECT value FROM json_each(?))",
            (json.dumps(list(saved)),),
        ).fetchall()
        for row in rows:
            grant = grants.get(int(row["user_id"]))
            if grant and saved.get(str(row["id"])) == trip_changes.version(tuple(row), grant):
                db.execute(f"UPDATE {table} SET task_id=? WHERE id=? AND task_id IS NULL", (tid, row["id"]))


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
    ledger.freeze_implicit_shares(db, book["id"])
    return {
        "ledger": {k: book[k] for k in book.keys() if k not in ("share_token", "share_passcode_hash")},
        "participants": [dict(r) for r in db.execute("SELECT * FROM ledger_participants WHERE ledger_id=?", (book["id"],))],
        "retired_keys": dict(db.execute("SELECT member_key,user_id FROM ledger_retired_keys WHERE ledger_id=?", (book["id"],))),
        "entries": [dict(r) for r in db.execute("SELECT * FROM ledger_entries WHERE ledger_id=?", (book["id"],))],
    }


def snapshot_entry(db, entry):
    """Freeze a legacy implicit split before participants can change in the bin."""
    row = dict(entry)
    if row["beneficiaries_json"] in ("", "[]") and row["stage"] != "estimate" and not row["allocation_pending"]:
        keys = [p["member_key"] for p in ledger.active_participants(db, row["ledger_id"])]
        names, _ = ledger.expense_split.participants(row, keys, row["payer_key"], keep_recorded=True)
        row["beneficiaries_json"] = json.dumps(names, ensure_ascii=False)
    return row


def _restore_money_row(db, table, row):
    """A receipt, refund or second trash item may still point at this exact ID."""
    if not _id_available(db, table, row["id"]):
        raise ValueError("This record already exists.")
    # A guest has no user ID, so a UNIQUE index alone cannot detect this replay.
    if table == "ledger_entries" and row.get("request_id") and db.execute(
        "SELECT 1 FROM ledger_entries WHERE ledger_id=? AND created_by_user_id IS ? AND request_id=?",
        (row["ledger_id"], row.get("created_by_user_id"), row["request_id"]),
    ).fetchone():
        raise ValueError("This submission has already been saved.")
    return _insert_row(db, table, row)


def reconcile_refund_credits(db, ledger_id, original_id):
    """Allocate the original locked base amount in refund order, even after undo."""
    original = db.execute("SELECT amount,amount_base FROM ledger_entries WHERE ledger_id=? AND id=?",
                          (ledger_id, original_id)).fetchone()
    if not original:
        return
    total = credited = 0
    updates = []
    for row in db.execute("SELECT id,amount,amount_base FROM ledger_entries "
                          "WHERE ledger_id=? AND refund_of=? ORDER BY id", (ledger_id, original_id)):
        total = round(total - row["amount"], 2)
        cumulative = ledger.cumulative_refund(original, total)
        amount_base = round(credited - cumulative, 2)
        if row["amount_base"] != amount_base:
            updates.append((amount_base, row["id"]))
        credited = cumulative
    db.executemany("UPDATE ledger_entries SET amount_base=? WHERE id=?", updates)


def settlement_capacity(db, book, entry):
    """Cents the payer still owes and the recipient is still due without this transfer."""
    participants = ledger.active_participants(db, book["id"])
    entries = [dict(e) for e in db.execute(
        "SELECT * FROM ledger_entries WHERE ledger_id=? AND id!=? ORDER BY spent_date DESC, id DESC",
        (book["id"], entry["id"]),
    )]
    balances = ledger.summarize_ledger(book, participants, entries)["participants"]
    net = {p["member_key"]: ledger.debt.cents(p["net_base"]) for p in balances}
    payer = entry["payer_key"]
    targets, _ = ledger.expense_split.participants(
        dict(entry), [p["member_key"] for p in participants], payer, keep_recorded=True,
    )
    return min(ledger.debt.cents(entry["amount_base"]), -net.get(payer, 0), net.get(targets[0], 0))


def _restore_ledger(db, uid, payload, *, pid=None, expense_map=None):
    book = dict(payload["ledger"])
    book.update(owner_id=uid, project_id=pid, updated_at=_now(), share_token=secrets.token_urlsafe(16),
                share_enabled=0, share_passcode_hash="")
    lid = _restore_money_row(db, "ledgers", book)
    retired = dict(payload.get("retired_keys", {}))
    for part in payload.get("participants", []):
        participant = {**part, "ledger_id": lid}
        if participant["user_id"] != uid:
            if participant["user_id"] is not None:
                retired[participant["member_key"]] = participant["user_id"]
                if not ledger.debt.is_debt(book):
                    continue
            participant.update(user_id=None, role="editor")
        _restore_money_row(db, "ledger_participants", participant)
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
        restored[entry["id"]] = _restore_money_row(db, "ledger_entries", e)
    # Older backups used [] to mean everyone in the book at deletion, not
    # just the owner who is now allowed to open the restored book.
    if payload.get("participants") and "retired_keys" not in payload:
        ledger.freeze_implicit_shares(db, lid, people=[p["member_key"] for p in payload["participants"]])
    ledger.remember_identities(db, lid, retired)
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
    destination = {}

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
            _restore_trip_receipts(db, new_pid, item_map, payload)
            for todo in payload.get("trip_todos", []):
                _insert_row(db, "trip_todos", {**todo, "project_id": new_pid},
                            keep_id=_id_available(db, "trip_todos", todo["id"]))
            expense_map = {}
            for te in payload.get("trip_expenses") or []:
                te_copy = dict(te)
                te_copy["project_id"] = new_pid
                if te_copy.get("user_id") and not db.execute("SELECT 1 FROM users WHERE id=?", (te_copy["user_id"],)).fetchone():
                    te_copy["user_id"] = user_id
                expense_map[te["id"]] = _restore_money_row(db, "trip_expenses", te_copy)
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
        _restore_task_time_links(db, t, new_tid, payload.get("time_links") or {})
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
        destination["project_id"] = ti.get("project_id")
        restored_id = restore_trip_item(db, user_id, ti, original_date=payload.get("departure_date"),
                                        document_links=payload.get("_document_links", []), reminders=payload.get("_reminders"))

    elif kind == "trip_expense":
        te = dict(payload.get("trip_expense") or {})
        pid = te.get("project_id")
        destination["project_id"] = pid
        if not db.execute("SELECT 1 FROM project_members WHERE project_id=? AND user_id=? AND role IN ('owner','editor')",
                          (pid, user_id)).fetchone():
            raise ValueError("parent trip is no longer writable")
        linked = dict(payload.get("entry") or {})
        if linked:
            book = ledger.member_book(db, linked["ledger_id"], user_id)
            if (not ledger.can_write(book) or book["project_id"] != pid
                    or payload["base_currency"] != book["base_currency"]):
                raise ValueError("The linked trip ledger is missing or its currency changed.")
            if user_id not in (book["owner_id"], linked.get("created_by_user_id")):
                raise ValueError("only the owner or creator can restore this entry")
            te["beneficiaries_json"] = linked["beneficiaries_json"]
        restored_id = _restore_money_row(db, "trip_expenses", te)
        if linked:
            linked["source_trip_expense_id"] = restored_id
            _restore_money_row(db, "ledger_entries", linked)
        ledger.ensure_trip_ledger(db, pid, user_id)

    elif kind == "trip_document":
        td = dict(payload.get("trip_document") or {})
        pid = td.get("project_id")
        destination["project_id"] = pid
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
        destination["project_id"] = pid
        _require_project_write(db, pid, user_id)
        tt["updated_at"] = now
        restored_id = _insert_row(db, "trip_todos", tt, keep_id=_id_available(db, "trip_todos", tt.get("id")))

    elif kind == "schedule_block":
        blk = dict(payload.get("block") or {})
        destination["date"] = blk.get("date")
        blk["user_id"] = user_id
        if blk.get("task_id"):
            task = db.execute("SELECT owner_id,project_id FROM tasks WHERE id=?", (blk["task_id"],)).fetchone()
            if not task or user_id not in _task_grants(db, task):
                blk["task_id"] = None
                blk["task_detached"] = 1
        if blk.get("subscription_id") and not db.execute(
            "SELECT 1 FROM ics_subscriptions WHERE id=? AND user_id=?", (blk["subscription_id"], user_id)
        ).fetchone():
            blk["subscription_id"] = None
        restored_id = _insert_row(db, "schedule_blocks", blk, keep_id=_id_available(db, "schedule_blocks", blk.get("id")))
        schedule.recompute_conflicts(db, user_id, blk["date"])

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
        for day in {b["date"] for b in payload.get("blocks", [])}:
            schedule.recompute_conflicts(db, user_id, day)

    elif kind == "ledger":
        restored_id = _restore_ledger(db, user_id, payload)

    elif kind == "ledger_entry":
        e = dict(payload.get("entry") or {})
        lid = e.get("ledger_id")
        destination["ledger_id"] = lid
        book = ledger.member_book(db, lid, user_id)
        if not book:
            raise ValueError("parent ledger no longer exists")
        if not ledger.can_write(book):
            raise ValueError("ledger is no longer writable")
        if book["owner_id"] != user_id and e.get("created_by_user_id") != user_id:
            raise ValueError("only the owner or creator can restore this entry")
        if e.get("created_by_user_id") and not db.execute("SELECT 1 FROM users WHERE id=?", (e["created_by_user_id"],)).fetchone():
            e["created_by_user_id"] = None
        if payload.get("base_currency") and book["base_currency"] != payload["base_currency"]:
            raise ValueError("The ledger currency changed after this entry was deleted.")
        if ledger.debt.is_debt(book):
            if not payload.get("debt_entry") or not payload.get("base_currency") or e.get("split_mode") != "reimburse":
                raise ValueError("Record this entry again using its debt direction and original currency.")
            parties = ledger.debt.party_identities(db, lid, e)
            if len(parties) != 2 or parties != payload.get("parties"):
                raise ValueError("The original debt participants must still belong to the ledger.")
            ledger.debt.check_change(db, lid, adding=e)
        elif e["entry_type"] == "settlement":
            # Manual transfers need not match a suggestion. Allow an untouched
            # transfer back, but don't settle a balance already paid elsewhere.
            required = payload.get("settlement_capacity", ledger.debt.cents(e["amount_base"]))
            if settlement_capacity(db, book, e) < required:
                raise ValueError("settlement changed, check the latest balances")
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
            # Older snapshots stored the trip row ID but not the row itself.
            mirror = dict(payload.get("trip_expense") or {
                "id": e["source_trip_expense_id"], "project_id": book["project_id"],
                "user_id": e.get("created_by_user_id"), "created_at": e["created_at"],
                "payer": e["payer_key"], "amount": e["amount"], "currency": e["currency"],
                "category": e["category"], "title_zh": e["title_zh"], "title_en": e["title_en"],
            })
            if mirror["project_id"] != book["project_id"] or mirror["id"] != e["source_trip_expense_id"]:
                raise ValueError("The linked trip changed.")
            if mirror.get("user_id") and not db.execute("SELECT 1 FROM users WHERE id=?", (mirror["user_id"],)).fetchone():
                mirror["user_id"] = None
            _restore_money_row(db, "trip_expenses", mirror)
        restored_id = _restore_money_row(db, "ledger_entries", e)
        if e.get("refund_of"):
            reconcile_refund_credits(db, lid, e["refund_of"])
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
        if ti.get("kind") == "friend_request":
            raise ValueError("Friend request already resolved.")
        tid = ti.get("id")
        if ti.get("kind") == "trip_watch":
            from . import trip_watch
            if not trip_watch.restorable_notice(db, user_id, tid):
                raise ValueError("The original connection warning is no longer current.")
        if ti.get("kind") == "delegated_schedule":
            if db.execute("SELECT 1 FROM meeting_receipts WHERE triage_id=? AND reply='withdrawn'", (tid,)).fetchone():
                raise ValueError("The meeting proposal was withdrawn.")
            # An approval held in another tab before undo cannot answer the restored card.
            db.execute("UPDATE meeting_receipts SET reply='',request_change=0,decision_ref=? WHERE triage_id=?",
                       (secrets.token_hex(16), tid))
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
    return {"ok": True, "cabin": cabin, "entity_kind": kind, "restored_id": restored_id, **destination,
            **({"remaining_attachments": len(blocked)} if blocked else {})}
