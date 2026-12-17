"""Server-only checks for changes between a preview, its write and a later undo."""
import hashlib
import json

from . import timezones


class UndoConflict(ValueError):
    def __init__(self, zh="记录已有变化，本次撤销没有生效。请查看最新内容后手动调整。",
                 en="The record changed. Nothing was undone. Review the latest version and edit it manually."):
        super().__init__(en)
        self.zh = zh


def _digest(row):
    return hashlib.sha256(json.dumps(dict(row), sort_keys=True).encode()).hexdigest() if row else ""


def block_state(db, uid, block_id):
    # Conflict is derived from the rest of the calendar. A new overlapping event
    # must not stop us from removing the exact block that we originally added.
    return db.execute(
        "SELECT id,user_id,task_id,date,start_time,end_time,title_zh,title_en,track,kind,source,agent_slug,"
        "external_uid,subscription_id,created_at,EXISTS(SELECT 1 FROM focus_sessions f WHERE f.block_id=b.id) AS used "
        "FROM schedule_blocks b WHERE id=? AND user_id=?", (block_id, uid),
    ).fetchone()


def _trip_item(db, item_id):
    row = db.execute(
        "SELECT t.*,date(p.start_date,printf('%+d days',t.day_index-1)) AS departure "
        "FROM trip_items t JOIN projects p ON p.id=t.project_id WHERE t.id=?", (item_id,),
    ).fetchone()
    if not row:
        return None
    item = dict(row)
    # Another leg may extend the group window, shifting all relative indices.
    if item["departure"]:
        day = item.pop("day_index")
        if item["end_day"]:
            item["end_day"] -= day
    return item


def check_trip_empty(db, uid, pid):
    """The project foreign keys cascade. Only remove the original empty shell."""
    for table in ("trip_items", "trip_todos", "trip_documents", "trip_expenses", "project_milestones",
                  "project_updates", "companion_memories", "tasks"):
        if db.execute(f"SELECT 1 FROM {table} WHERE project_id=? LIMIT 1", (pid,)).fetchone():
            raise UndoConflict()
    if db.execute(
        "SELECT 1 FROM projects p WHERE p.id=? AND (p.trip_memo_md!='' OR p.companions_json!='[]' "
        "OR p.share_enabled OR p.coop_enabled "
        "OR EXISTS(SELECT 1 FROM project_members WHERE project_id=p.id AND user_id!=?) "
        "OR EXISTS(SELECT 1 FROM trip_shares WHERE trip_id=p.id AND revoked=0) "
        "OR EXISTS(SELECT 1 FROM trip_expense_shares WHERE trip_id=p.id) "
        # Merely viewing the trip creates an empty book with one owner.
        "OR EXISTS(SELECT 1 FROM ledgers b WHERE b.project_id=p.id AND (b.share_enabled OR b.share_passcode_hash!='' "
        "OR b.monthly_budget!=0 OR b.base_currency!='CNY' "
        "OR EXISTS(SELECT 1 FROM ledger_entries WHERE ledger_id=b.id) "
        "OR EXISTS(SELECT 1 FROM ledger_report_shares WHERE ledger_id=b.id) "
        "OR EXISTS(SELECT 1 FROM ledger_participants WHERE ledger_id=b.id AND user_id IS NOT p.owner_id))))",
        (pid, uid),
    ).fetchone():
        raise UndoConflict()


def before(db, uid, action):
    """Only persisted previews get a baseline. Never trust a value from the model."""
    kind = action["type"]
    if kind in ("update_task", "move_task"):
        return _digest(db.execute("SELECT * FROM tasks WHERE id=?", (action["task_id"],)).fetchone())
    if kind in ("move_block", "delete_block"):
        return _digest(block_state(db, uid, action["block_id"]))
    if kind in ("update_trip_item", "delete_trip_item"):
        return _digest(_trip_item(db, action["item_id"]))
    if kind == "toggle_habit":
        zone = db.execute("SELECT home_timezone FROM users WHERE id=?", (uid,)).fetchone()[0]
        day = timezones.today_in(zone)
        return _digest(db.execute(
            "SELECT h.*,? AS day,l.id AS log_id,l.done FROM habits h LEFT JOIN habit_logs l "
            "ON l.habit_id=h.id AND l.user_id=h.user_id AND l.log_date=? WHERE h.id=? AND h.user_id=?",
            (day, day, action["habit_id"], str(uid)),
        ).fetchone())
    if kind == "update_vault_item":
        return _digest(db.execute("SELECT * FROM life_vault WHERE id=? AND user_id=?",
                                  (action["item_id"], uid)).fetchone())
    if kind == "update_trip_memo":
        return _digest(db.execute("SELECT trip_memo_md,trip_memo_updated_by,trip_memo_updated_at FROM projects WHERE id=?",
                                  (action["trip_id"],)).fetchone())
    return None


def _target(db, uid, undo):
    kind = undo["kind"]
    if kind in ("delete_block", "restore_block"):
        return block_state(db, uid, undo["block_id"])
    if kind == "delete_memory":
        return db.execute("SELECT * FROM companion_memories WHERE id=? AND user_id=?",
                          (undo["memory_id"], uid)).fetchone()
    if kind in ("restore_task_fields", "restore_task_status"):
        row = db.execute("SELECT * FROM tasks WHERE id=?", (undo["task_id"],)).fetchone()
        fields = ("status",) if kind == "restore_task_status" else tuple(undo["prev"])
        return {k: row[k] for k in ("owner_id", "project_id", *fields)} if row else None
    if kind in ("delete_vault_item", "restore_vault_item"):
        return db.execute("SELECT * FROM life_vault WHERE id=? AND user_id=?", (undo["item_id"], uid)).fetchone()
    if kind == "restore_habit_log":
        return db.execute("SELECT * FROM habit_logs WHERE habit_id=? AND log_date=? AND user_id=?",
                          (undo["habit_id"], undo["log_date"], uid)).fetchone()
    if kind == "delete_contact":
        return db.execute("SELECT * FROM network_contacts WHERE id=? AND owner_id=?", (undo["contact_id"], uid)).fetchone()
    if kind == "delete_trip_todo":
        return db.execute("SELECT * FROM trip_todos WHERE id=?", (undo["todo_id"],)).fetchone()
    if kind in ("delete_trip_item", "restore_trip_item"):
        return _trip_item(db, undo["item_id"])
    if kind == "delete_trip_project":
        return db.execute(
            "SELECT name_zh,name_en,destination_zh,destination_en,description_zh,description_en,timezone,"
            "start_date,end_date,visibility,status FROM projects WHERE id=? AND owner_id=? AND domain='trip'",
            (undo["project_id"], uid),
        ).fetchone()
    if kind == "restore_trip_memo":
        return db.execute("SELECT trip_memo_md,trip_memo_updated_by,trip_memo_updated_at FROM projects WHERE id=?",
                          (undo["project_id"],)).fetchone()
    return None


def check(row, **expected):
    if not row or any(row[k] != value for k, value in expected.items()):
        raise ValueError("saved record differs from the requested change")


def seal(db, uid, undo, **expected):
    """Check actual saved values, storing only a digest of the result for undo."""
    row = _target(db, uid, undo)
    check(row, **expected)
    undo["_after"] = _digest(row)
    return undo


def check_undo(db, uid, undo):
    kind = undo.get("kind")
    if "_after" in undo:
        if not undo["_after"] or _digest(_target(db, uid, undo)) != undo["_after"]:
            raise UndoConflict()
    elif (kind in ("restore_task_fields", "restore_vault_item", "restore_trip_memo")
          or (kind == "restore_trip_item" and not undo.get("applied_transit_version"))):
        # Old receipts saved only the previous values, so restoring them could
        # replace later edits even if the user only requested a one-field undo.
        raise UndoConflict("这条旧回执缺少执行后的记录，无法安全撤销。未改动任何内容，请在原位置手动调整。",
                           "This older receipt lacks a saved result for comparison. Nothing was undone. "
                           "Please edit the original record manually.")
    elif kind == "delete_memory":
        # Legacy memory receipts have no digest, but edits advance updated_at.
        memory = _target(db, uid, undo)
        if memory and memory["created_at"] != memory["updated_at"]:
            raise UndoConflict()
