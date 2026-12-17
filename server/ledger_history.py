"""Read a member's ledger history from a single, permission-checked SQLite snapshot."""

import hashlib
import json
import re
import threading
from collections import OrderedDict

from . import ledger


def roster(db, lid):
    return ledger.active_participants(db, lid)


def version(book, people, uid):
    # A roster or role change also changes names, implicit splits and allowed
    # actions even if the entry rows themselves have not been touched.
    context = [uid, book["id"], book["history_revision"], book["history_stamp"], book["access_role"], book["owner_id"],
               book["project_id"], book["kind"], book["purpose"], book["base_currency"],
               book["name_zh"], book["name_en"], people]
    return hashlib.sha256(json.dumps(context, sort_keys=True).encode()).hexdigest()


def details(db, book, people, uid, ids):
    """Hydrate selected rows and their complete refund groups with one indexed read."""
    if not ids:
        return {}
    # Cumulative credits can be on either side of a date or filter boundary.
    # NOT INDEXED keeps the two id lists on direct rowid lookups instead of
    # scanning every row in the ledger's date index to satisfy ORDER BY.
    rows = db.execute("""
        WITH originals(id) AS (
            SELECT COALESCE(refund_of, id) FROM ledger_entries NOT INDEXED
            WHERE ledger_id=:lid AND id IN (SELECT value FROM json_each(:ids))
        )
        SELECT * FROM ledger_entries NOT INDEXED WHERE ledger_id=:lid AND id IN (
            SELECT id FROM originals
            UNION ALL
            SELECT id FROM ledger_entries WHERE refund_of IN (SELECT id FROM originals)
        ) ORDER BY spent_date DESC, id DESC""", {"lid": book["id"], "ids": json.dumps(ids)})
    summary = ledger.summarize_ledger(book, people, [dict(row) for row in rows], viewer_uid=uid, entries_only=True)
    return {entry["id"]: entry for entry in summary["entries"]}


# Bounded per-worker rollups. Only used inside an authenticated workspace
# snapshot. Never store an entry, note, share credential or serialized response.
_rollups = OrderedDict()
_rollup_lock = threading.Lock()
_ROLLUP_FIELDS = (
    "entry_count", "history_window", "settlement_version", "debt_summary", "guest_preview",
    "total_base", "month_total_base", "pending_base", "estimated_base",
    "posted_count", "by_currency", "by_category", "participants", "settlements",
)


def remember_rollup(key, summary):
    if summary["entry_count"] <= len(summary["entries"]):
        return
    # Serialize once so two readers never share mutable dicts. The ids include
    # unfinished purchases and estimates outside the normal preview window.
    data = {name: summary[name] for name in _ROLLUP_FIELDS if name in summary}
    ids = [row["id"] for row in summary["entries"]]
    payload = json.dumps([data, ids], separators=(",", ":")).encode()
    if len(payload) > 32 * 1024:
        return
    with _rollup_lock:
        _rollups[key] = payload
        _rollups.move_to_end(key)
        if len(_rollups) > 128:
            _rollups.popitem(last=False)


def read_rollup(key, db, book, people, uid):
    with _rollup_lock:
        payload = _rollups.get(key)
        if payload is None:
            return None
        _rollups.move_to_end(key)
    data, ids = json.loads(payload)
    # Reuse the history reader so refund siblings on either side of the
    # preview and member-specific edit/delete rights are always reconciled.
    rows = details(db, book, people, uid, ids)
    if not all(i in rows for i in ids):
        return None
    return {**data, **ledger.book_metadata(book, uid, data["month_total_base"]),
            "entries": [rows[i] for i in ids]}


def _category_filter(db, book, people, uid, category, params):
    # Only refunds need the amounts of their siblings. For unrefunded items,
    # reuse the purchase allocation logic (including any unitemized remainder).
    def has_category(encoded, main, amount, base):
        totals, _ = ledger._item_totals({"category": main}, amount, base, json.loads(encoded))
        return category in totals

    db.create_function("item_category", 4, has_category, deterministic=True)
    # A normal single-category credit inherits the category of the purchase.
    # Only mixed purchases (and inconsistent legacy rows) need reconciliation.
    credits = [r[0] for r in db.execute("""
        SELECT r.id FROM ledger_entries r
        JOIN ledger_entries o ON o.id=r.refund_of AND o.ledger_id=r.ledger_id
        WHERE r.ledger_id=? AND r.refund_of IS NOT NULL
          AND (o.items_json!='[]' OR o.category!=r.category)""", (book["id"],),
    )]
    groups = details(db, book, people, uid, credits)
    params["category"] = category
    params["credits"] = json.dumps(credits)
    params["matching"] = json.dumps([rid for rid in credits if category in groups[rid]["category_base"]])
    return """entry_type='expense' AND CASE
        WHEN stage='estimate' THEN category=:category
        WHEN refund_of IS NOT NULL AND id IN (SELECT value FROM json_each(:credits))
            THEN id IN (SELECT value FROM json_each(:matching))
        WHEN items_json='[]' THEN category=:category
        ELSE item_category(items_json, category, amount, amount_base) END"""


def page(db, book, people, uid, body):
    where = ["ledger_id=:lid"]
    params = {"lid": book["id"]}
    if body.stage == "pending":
        where.append("allocation_pending=1")
    elif body.stage != "all":
        where.append("stage=:stage")
        params["stage"] = body.stage
    if body.query:
        if re.fullmatch(r"#[0-9]+", body.query):
            where.append("id=:number")
            params["number"] = body.query[1:]
        else:
            # Match the palette and the in-browser preview. SQLite lower()
            # alone does not fold accented titles or notes.
            db.create_function("fold", 1, str.lower, deterministic=True)
            where.append("""(instr(fold(title_zh), :q) OR instr(fold(title_en), :q)
                          OR instr(fold(note), :q) OR instr(spent_date, :q))""")
            params["q"] = body.query.lower()
    if body.category and body.category != "all":
        where.append(_category_filter(db, book, people, uid, body.category, params))

    # Count the complete filter, not just the rows following the cursor.
    clause = "FROM ledger_entries WHERE " + " AND ".join(where)
    total = db.execute("SELECT COUNT(*) " + clause, params).fetchone()[0]
    if body.before:
        clause += " AND (spent_date,id)<(:day,:id)"
        params.update(day=body.before.spent_date, id=body.before.id)
    params["size"] = body.limit + 1
    ids = [r[0] for r in db.execute(
        "SELECT id " + clause + " ORDER BY spent_date DESC, id DESC LIMIT :size", params,
    )]
    selected = ids[:body.limit]
    entries = details(db, book, people, uid, selected)
    return {"entries": [entries[key] for key in selected], "total": total, "has_more": len(ids) > body.limit}
