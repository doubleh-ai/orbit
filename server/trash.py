"""Universal 30-day Recycle Bin (Trash) across all Orbit cabins."""

from __future__ import annotations

import json
import secrets
import time
from typing import Any

from . import ledger

VALID_RETENTION_DAYS = (7, 14, 30, 90)
VALID_CABINS = ("triage", "schedule", "work", "trips", "ledger", "life", "connections", "agents")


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
        "SELECT cabin, COUNT(*) AS cnt FROM trash_items WHERE user_id=? GROUP BY cabin",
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
            "SELECT * FROM trash_items WHERE user_id=? AND cabin=? ORDER BY deleted_at DESC, id DESC LIMIT 200",
            (user_id, cabin),
        ).fetchall()
    else:
        rows = db.execute(
            "SELECT * FROM trash_items WHERE user_id=? ORDER BY deleted_at DESC, id DESC LIMIT 200",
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


def restore_trash_item(db, user_id: int, trash_id: int) -> dict[str, Any]:
    row = db.execute("SELECT * FROM trash_items WHERE id=? AND user_id=?", (trash_id, user_id)).fetchone()
    if not row:
        raise KeyError("trash item not found")
    kind = row["entity_kind"]
    cabin = row["cabin"]
    payload = json.loads(row["payload_json"] or "{}")
    restored_id: Any = None
    now = _now()

    if kind in ("project", "trip"):
        proj = dict(payload.get("project") or {})
        proj["owner_id"] = user_id
        proj["updated_at"] = now
        if proj.get("domain") == "work" and not proj.get("share_token"):
            proj["share_token"] = secrets.token_urlsafe(14)
        keep_id = _id_available(db, "projects", proj.get("id"))
        new_pid = int(_insert_row(db, "projects", proj, keep_id=keep_id))
        restored_id = new_pid
        members = payload.get("members") or []
        has_owner = False
        for m in members:
            if db.execute("SELECT 1 FROM users WHERE id=?", (m["user_id"],)).fetchone():
                db.execute(
                    "INSERT OR IGNORE INTO project_members(project_id,user_id,role,joined_at) VALUES(?,?,?,?)",
                    (new_pid, m["user_id"], m["role"], m.get("joined_at", now)),
                )
                if m["user_id"] == user_id:
                    has_owner = True
        if not has_owner:
            db.execute(
                "INSERT OR IGNORE INTO project_members(project_id,user_id,role,joined_at) VALUES(?,?,?,?)",
                (new_pid, user_id, "owner", now),
            )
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
                tid = item["id"] if isinstance(item, dict) else item
                old_ms = item.get("milestone_id") if isinstance(item, dict) else None
                mapped_ms = ms_map.get(int(old_ms)) if old_ms is not None else None
                db.execute(
                    "UPDATE tasks SET project_id=?, milestone_id=?, updated_at=? WHERE id=? AND project_id IS NULL AND owner_id=?",
                    (new_pid, mapped_ms, now, tid, user_id),
                )
        else:
            for ti in payload.get("trip_items") or []:
                ti_copy = dict(ti)
                ti_copy["project_id"] = new_pid
                if ti_copy.get("packing_user_id") and not db.execute("SELECT 1 FROM users WHERE id=?", (ti_copy["packing_user_id"],)).fetchone():
                    ti_copy["packing_user_id"] = None
                _insert_row(db, "trip_items", ti_copy, keep_id=_id_available(db, "trip_items", ti_copy.get("id")))
            for te in payload.get("trip_expenses") or []:
                te_copy = dict(te)
                te_copy["project_id"] = new_pid
                if te_copy.get("user_id") and not db.execute("SELECT 1 FROM users WHERE id=?", (te_copy["user_id"],)).fetchone():
                    te_copy["user_id"] = user_id
                _insert_row(db, "trip_expenses", te_copy, keep_id=_id_available(db, "trip_expenses", te_copy.get("id")))
            user_row = db.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone()
            if user_row:
                ledger.ensure_ledgers_synced(db, user_row)

    elif kind == "milestone":
        ms = dict(payload.get("milestone") or {})
        pid = ms.get("project_id")
        if not pid or not db.execute("SELECT 1 FROM projects WHERE id=?", (pid,)).fetchone():
            raise ValueError("parent project no longer exists")
        new_mid = int(_insert_row(db, "project_milestones", ms, keep_id=_id_available(db, "project_milestones", ms.get("id"))))
        restored_id = new_mid
        for tid in payload.get("task_ids") or []:
            db.execute("UPDATE tasks SET milestone_id=?, updated_at=? WHERE id=? AND project_id=?", (new_mid, now, tid, pid))

    elif kind == "task":
        t = dict(payload.get("task") or {})
        pid = t.get("project_id")
        if pid is not None and not db.execute("SELECT 1 FROM projects WHERE id=?", (pid,)).fetchone():
            t["project_id"] = None
            t["milestone_id"] = None
        mid = t.get("milestone_id")
        if mid is not None and not db.execute("SELECT 1 FROM project_milestones WHERE id=?", (mid,)).fetchone():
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
        pid = ti.get("project_id")
        if not pid or not db.execute("SELECT 1 FROM projects WHERE id=?", (pid,)).fetchone():
            raise ValueError("parent trip no longer exists")
        restored_id = _insert_row(db, "trip_items", ti, keep_id=_id_available(db, "trip_items", ti.get("id")))

    elif kind == "trip_expense":
        te = dict(payload.get("trip_expense") or {})
        pid = te.get("project_id")
        if not pid or not db.execute("SELECT 1 FROM projects WHERE id=?", (pid,)).fetchone():
            raise ValueError("parent trip no longer exists")
        new_eid = int(_insert_row(db, "trip_expenses", te, keep_id=_id_available(db, "trip_expenses", te.get("id"))))
        restored_id = new_eid
        user_row = db.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone()
        if user_row:
            ledger.ensure_ledgers_synced(db, user_row)

    elif kind == "trip_document":
        td = dict(payload.get("trip_document") or {})
        pid = td.get("project_id")
        if not pid or not db.execute("SELECT 1 FROM projects WHERE id=?", (pid,)).fetchone():
            raise ValueError("parent trip no longer exists")
        if td.get("trip_item_id") and not db.execute("SELECT 1 FROM trip_items WHERE id=?", (td["trip_item_id"],)).fetchone():
            td["trip_item_id"] = None
        if not _id_available(db, "trip_documents", td.get("id")):
            td["id"] = secrets.token_hex(16)
        restored_id = _insert_row(db, "trip_documents", td, keep_id=True)

    elif kind == "trip_todo":
        tt = dict(payload.get("trip_todo") or {})
        pid = tt.get("project_id")
        if not pid or not db.execute("SELECT 1 FROM projects WHERE id=?", (pid,)).fetchone():
            raise ValueError("parent trip no longer exists")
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
        lg = dict(payload.get("ledger") or {})
        lg["owner_id"] = user_id
        lg["updated_at"] = now
        if lg.get("project_id") and not db.execute("SELECT 1 FROM projects WHERE id=?", (lg["project_id"],)).fetchone():
            lg["project_id"] = None
        if db.execute("SELECT 1 FROM ledgers WHERE share_token=?", (lg.get("share_token", ""),)).fetchone():
            lg["share_token"] = secrets.token_urlsafe(14)
        new_lid = int(_insert_row(db, "ledgers", lg, keep_id=_id_available(db, "ledgers", lg.get("id"))))
        restored_id = new_lid
        for p in payload.get("participants") or []:
            p_copy = dict(p)
            p_copy["ledger_id"] = new_lid
            if p_copy.get("user_id") and not db.execute("SELECT 1 FROM users WHERE id=?", (p_copy["user_id"],)).fetchone():
                p_copy["user_id"] = None
            _insert_row(db, "ledger_participants", p_copy, keep_id=False)
        for e in payload.get("entries") or []:
            e_copy = dict(e)
            e_copy["ledger_id"] = new_lid
            if e_copy.get("created_by_user_id") and not db.execute("SELECT 1 FROM users WHERE id=?", (e_copy["created_by_user_id"],)).fetchone():
                e_copy["created_by_user_id"] = None
            _insert_row(db, "ledger_entries", e_copy, keep_id=False)

    elif kind == "ledger_entry":
        e = dict(payload.get("entry") or {})
        lid = e.get("ledger_id")
        if not lid or not db.execute("SELECT 1 FROM ledgers WHERE id=?", (lid,)).fetchone():
            raise ValueError("parent ledger no longer exists")
        if e.get("created_by_user_id") and not db.execute("SELECT 1 FROM users WHERE id=?", (e["created_by_user_id"],)).fetchone():
            e["created_by_user_id"] = user_id
        restored_id = _insert_row(db, "ledger_entries", e, keep_id=_id_available(db, "ledger_entries", e.get("id")))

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
        if not c.get("bind_token"):
            c["bind_token"] = "bnd_" + secrets.token_urlsafe(12)
        restored_id = _insert_row(db, "network_contacts", c, keep_id=_id_available(db, "network_contacts", c.get("id")))

    elif kind == "triage_item":
        ti = dict(payload.get("triage_item") or {})
        tid = ti.get("id")
        if tid is not None and db.execute("SELECT 1 FROM triage_items WHERE id=? AND user_id=?", (tid, user_id)).fetchone():
            db.execute("UPDATE triage_items SET status='pending' WHERE id=? AND user_id=?", (tid, user_id))
            restored_id = tid
        else:
            ti["user_id"] = user_id
            ti["status"] = "pending"
            if ti.get("project_id") and not db.execute("SELECT 1 FROM projects WHERE id=?", (ti["project_id"],)).fetchone():
                ti["project_id"] = None
            restored_id = _insert_row(db, "triage_items", ti, keep_id=_id_available(db, "triage_items", tid))
    else:
        raise ValueError(f"unsupported trash entity_kind: {kind}")

    db.execute("DELETE FROM trash_items WHERE id=? AND user_id=?", (trash_id, user_id))
    return {"ok": True, "cabin": cabin, "entity_kind": kind, "restored_id": restored_id}
