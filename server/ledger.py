"""Multi-book, multi-person, multi-currency collaborative ledger engine."""

from __future__ import annotations

import hashlib
import json
import re
import secrets
import time
import urllib.request
from datetime import date, datetime, timezone
from decimal import Decimal, ROUND_HALF_UP

from . import debt, expense_split, seed, travel

# Read offline by deployment preflight. Older readers count estimates as posted expenses.
LEDGER_DB_FORMAT = 1

SUPPORTED_CURRENCIES: tuple[str, ...] = (
    "CNY", "JPY", "USD", "EUR", "GBP", "HKD", "SGD",
    "TWD", "KRW", "THB", "AUD", "CAD", "CHF", "MYR", "NZD",
)
SUPPORTED_CATEGORIES: tuple[str, ...] = (
    "dining", "transit", "stay", "tickets", "shopping", "groceries", "utilities", "other",
)
SUPPORTED_SPLIT_MODES: tuple[str, ...] = ("equal", "shares", "exact", "reimburse")
SUPPORTED_LEDGER_KINDS: tuple[str, ...] = ("personal", "shared", "trip", "household", "work")

_FX_CACHE_TTL_SEC = 6 * 3600
_FX_MEM_CACHE: dict[str, object] = {"ts": 0.0, "rates": None, "source": "fallback"}


def default_fx_to_cny() -> dict[str, float]:
    return {cur: float(travel.FX_TO_CNY.get(cur, 1.0)) for cur in SUPPORTED_CURRENCIES}


def _fetch_live_fx_to_cny() -> dict[str, float] | None:
    """Fetch CNY-based exchange rates from open.er-api.com (no API key required)."""
    url = "https://open.er-api.com/v6/latest/CNY"
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Orbit-LivingOS/1.0"})
        with urllib.request.urlopen(req, timeout=4.0) as resp:
            raw = resp.read(128 * 1024)
        data = json.loads(raw.decode("utf-8", errors="replace"))
        rates = data.get("rates")
        if not isinstance(rates, dict) or not rates.get("USD"):
            return None
        out = default_fx_to_cny()
        for cur in SUPPORTED_CURRENCIES:
            if cur == "CNY":
                out["CNY"] = 1.0
                continue
            per_cny = rates.get(cur)
            if isinstance(per_cny, (int, float)) and per_cny > 0:
                out[cur] = round(1.0 / float(per_cny), 6)
        return out
    except Exception:
        return None


def get_fx_to_cny(db=None, *, force_refresh: bool = False) -> tuple[dict[str, float], str, int]:
    """Return (rates_to_cny, source, updated_at_epoch)."""
    now = time.time()
    cached_rates = _FX_MEM_CACHE.get("rates")
    cached_ts = float(_FX_MEM_CACHE.get("ts") or 0.0)
    if not force_refresh and isinstance(cached_rates, dict) and (now - cached_ts) < _FX_CACHE_TTL_SEC:
        return dict(cached_rates), str(_FX_MEM_CACHE.get("source") or "live"), int(cached_ts)

    if not force_refresh and db is not None:
        row = db.execute("SELECT value, updated_at FROM system_settings WHERE key='fx_rates_cache_json'").fetchone()
        if row and row["value"] and (now - int(row["updated_at"] or 0)) < _FX_CACHE_TTL_SEC:
            try:
                parsed = json.loads(row["value"])
                if isinstance(parsed, dict) and parsed.get("USD"):
                    merged = {**default_fx_to_cny(), **{k: float(v) for k, v in parsed.items() if k in SUPPORTED_CURRENCIES}}
                    _FX_MEM_CACHE.update({"ts": float(row["updated_at"]), "rates": merged, "source": "cached"})
                    return dict(merged), "cached", int(row["updated_at"])
            except (TypeError, ValueError):
                pass

    if force_refresh:
        live = _fetch_live_fx_to_cny()
        if live:
            ts = int(now)
            _FX_MEM_CACHE.update({"ts": now, "rates": live, "source": "live"})
            if db is not None:
                db.execute(
                    "INSERT OR REPLACE INTO system_settings(key,value,updated_at) VALUES('fx_rates_cache_json',?,?)",
                    (json.dumps(live, ensure_ascii=False), ts),
                )
            return dict(live), "live", ts

    fallback = default_fx_to_cny()
    return fallback, "reference", int(now)


def compute_cross_rate(from_currency: str, to_currency: str, fx_to_cny: dict[str, float] | None = None) -> float:
    rates = fx_to_cny or default_fx_to_cny()
    fc = (from_currency or "CNY").upper()
    tc = (to_currency or "CNY").upper()
    if fc == tc:
        return 1.0
    from_cny = float(rates.get(fc, 1.0))
    to_cny = float(rates.get(tc, 1.0))
    if to_cny <= 0:
        return 1.0
    return round(from_cny / to_cny, 6)


def make_member_key(name: str, existing_keys: set[str]) -> str:
    slug = re.sub(r"[^a-zA-Z0-9\u4e00-\u9fff_-]+", "_", (name or "").strip()).strip("_")[:24].lower()
    if not slug:
        slug = "member"
    candidate = slug
    idx = 2
    while candidate in existing_keys:
        candidate = f"{slug}_{idx}"
        idx += 1
    return candidate


def recorded_keys(db, lid):
    """Historical keys are still in use, including entries pending undo."""
    return {r[0] for r in db.execute("""
        WITH recorded(payer, people, weights) AS (
            SELECT payer_key, beneficiaries_json, splits_json FROM ledger_entries WHERE ledger_id=:lid
            UNION ALL
            SELECT json_extract(payload_json, '$.entry.payer_key'),
                   json_extract(payload_json, '$.entry.beneficiaries_json'),
                   json_extract(payload_json, '$.entry.splits_json')
            FROM trash_items WHERE entity_kind='ledger_entry'
            AND json_extract(payload_json, '$.entry.ledger_id')=:lid
        )
        SELECT payer FROM recorded
        UNION SELECT value FROM recorded, json_each(CASE WHEN json_valid(people) THEN people END)
        UNION SELECT key FROM recorded, json_each(CASE WHEN json_valid(weights) THEN weights END)
    """, {"lid": lid})}


def reserved_keys(db, lid):
    taken = {r[0] for r in db.execute(
        "SELECT member_key FROM ledger_participants WHERE ledger_id=? "
        "UNION SELECT member_key FROM ledger_retired_keys WHERE ledger_id=?", (lid, lid))}
    return taken | recorded_keys(db, lid)


def remember_identities(db, lid, accounts):
    """Keep only account bindings with records. Never restore permissions."""
    used = recorded_keys(db, lid)
    db.executemany(
        "INSERT OR IGNORE INTO ledger_retired_keys(ledger_id,member_key,user_id) "
        "SELECT ?,?,id FROM users WHERE id=?",
        [(lid, key, uid) for key, uid in accounts.items() if uid is not None and key in used],
    )


def can_reclaim_key(db, lid, key, uid):
    # A deleted virtual guest (or an unverified legacy key) is never an account.
    current = db.execute("SELECT user_id,is_virtual FROM ledger_participants WHERE ledger_id=? AND member_key=?",
                         (lid, key)).fetchone()
    if current and (current["user_id"] is not None or current["is_virtual"]):
        return current["user_id"] == uid
    former = db.execute("SELECT user_id FROM ledger_retired_keys WHERE ledger_id=? AND member_key=?",
                        (lid, key)).fetchone()
    return former["user_id"] == uid if former else key not in recorded_keys(db, lid)


def _ensure_participant(
    db,
    ledger_id: int,
    *,
    user_id: int | None,
    member_key: str,
    display_name: str,
    role: str = "editor",
    is_virtual: int = 0,
) -> None:
    db.execute(
        "INSERT OR IGNORE INTO ledger_participants"
        "(ledger_id,user_id,member_key,display_name,role,is_virtual,created_at)"
        " VALUES(?,?,?,?,?,?,?)",
        (ledger_id, user_id, member_key, display_name, role, is_virtual, int(time.time())),
    )


# Project-linked ledgers follow live project membership. Retained payer records
# preserve historical names and splits and must never grant access.
MEMBER_ROLE_SQL = """CASE WHEN l.project_id IS NOT NULL THEN
    (SELECT pm.role FROM project_members pm WHERE pm.project_id=l.project_id AND pm.user_id=:uid)
    WHEN l.owner_id=:uid THEN 'owner' ELSE
    (SELECT lp.role FROM ledger_participants lp WHERE lp.ledger_id=l.id AND lp.user_id=:uid) END"""


def member_book(db, ledger_id, uid):
    book = db.execute(
        f"SELECT l.*, {MEMBER_ROLE_SQL} AS access_role FROM ledgers l WHERE l.id=:lid",
        {"lid": ledger_id, "uid": uid},
    ).fetchone()
    return book if book is not None and book["access_role"] is not None else None


def can_write(book):
    return book is not None and book["access_role"] in ("owner", "editor")


def active_participants(db, ledger_id):
    """A trip can retain a payer row after access has been withdrawn."""
    return [dict(row) for row in db.execute(
        "SELECT p.* FROM ledger_participants p JOIN ledgers b ON b.id=p.ledger_id WHERE p.ledger_id=? "
        "AND (b.project_id IS NULL OR p.user_id IS NULL OR EXISTS (SELECT 1 FROM project_members m "
        "WHERE m.project_id=b.project_id AND m.user_id=p.user_id)) ORDER BY (p.role='owner') DESC, p.id",
        (ledger_id,),
    )]


def ensure_trip_ledger(db, project_id: int, fallback_uid: int) -> int | None:
    proj = db.execute("SELECT * FROM projects WHERE id=? AND domain='trip'", (project_id,)).fetchone()
    if not proj:
        return None
    existing = db.execute("SELECT id, base_currency FROM ledgers WHERE project_id=?", (project_id,)).fetchone()
    now_ts = int(time.time())
    if existing:
        lid = int(existing["id"])
        base_cur = existing["base_currency"] or "CNY"
    else:
        owner_id = int(proj["owner_id"] or fallback_uid)
        cur = db.execute(
            "INSERT INTO ledgers(owner_id,project_id,name_zh,name_en,kind,base_currency,monthly_budget,"
            "share_token,share_enabled,share_allow_write,share_passcode_hash,created_at,updated_at)"
            " VALUES(?,?,?,?, 'trip', 'CNY', 0, ?, 0, 1, '', ?, ?)",
            (owner_id, project_id, proj["name_zh"], proj["name_en"], secrets.token_urlsafe(16), now_ts, now_ts),
        )
        lid = int(cur.lastrowid)
        base_cur = "CNY"

    # A first read can create the ledger. Copying the existing trip roster
    # into an empty book must not invalidate a booking or voucher preview.
    # Read the revision after the insert, while holding the write lock.
    if not existing:
        proj = db.execute("SELECT * FROM projects WHERE id=?", (project_id,)).fetchone()

    # Sync all project members into ledger_participants
    members = db.execute(
        "SELECT m.user_id, m.role, u.username, u.display_name "
        "FROM project_members m JOIN users u ON u.id=m.user_id WHERE m.project_id=? ORDER BY m.joined_at, u.id",
        (project_id,),
    ).fetchall()
    for m in members:
        _ensure_participant(
            db, lid,
            user_id=int(m["user_id"]),
            member_key=m["username"],
            display_name=m["display_name"] or m["username"],
            role=m["role"] if m["role"] in ("owner", "editor", "viewer") else "editor",
            is_virtual=0,
        )
        db.execute("UPDATE ledger_participants SET role=? WHERE ledger_id=? AND user_id=? AND role!=?",
                   (m["role"], lid, m["user_id"], m["role"]))
    if "companions_json" in proj.keys():
        for comp in travel.parse_companions_json(proj["companions_json"]):
            _ensure_participant(
                db, lid,
                user_id=None,
                member_key=comp["username"],
                display_name=comp["display_name"],
                role="editor",
                is_virtual=1,
            )

    if not existing:
        db.execute("UPDATE projects SET members_version=? WHERE id=?", (proj["members_version"], project_id))

    # Backfill any trip_expenses not yet mirrored into ledger_entries
    exps = db.execute(
        "SELECT t.* FROM trip_expenses t WHERE t.project_id=? AND NOT EXISTS "
        "(SELECT 1 FROM ledger_entries e WHERE e.ledger_id=? AND e.source_trip_expense_id=t.id) ORDER BY t.id",
        (project_id, lid),
    ).fetchall()
    fx = default_fx_to_cny()
    for e in exps:
        cur_code = str(e["currency"] or "CNY").upper()
        if cur_code not in fx:
            cur_code = "CNY"
        rate = compute_cross_rate(cur_code, base_cur, fx)
        amt = float(e["amount"] or 0.0)
        amt_base = converted_amount(amt, rate)
        spent_day = datetime.fromtimestamp(int(e["created_at"] or now_ts), tz=timezone.utc).date().isoformat()
        ben_json = e["beneficiaries_json"] if "beneficiaries_json" in e.keys() and e["beneficiaries_json"] else "[]"
        payer_key = e["payer"] or (members[0]["username"] if members else "me")
        _ensure_participant(db, lid, user_id=None, member_key=payer_key, display_name=payer_key, role="editor", is_virtual=0)
        db.execute(
            "INSERT INTO ledger_entries(ledger_id,entry_type,payer_key,amount,currency,fx_rate_to_base,amount_base,"
            "category,split_mode,splits_json,beneficiaries_json,title_zh,title_en,note,spent_date,"
            "source_trip_expense_id,created_by_user_id,created_by_label,created_at)"
            " VALUES(?, 'expense', ?, ?, ?, ?, ?, ?, 'equal', '{}', ?, ?, ?, '', ?, ?, ?, ?, ?)",
            (
                lid, payer_key, amt, cur_code, rate, amt_base,
                e["category"] or "other", ben_json, e["title_zh"], e["title_en"],
                spent_day, e["id"], e["user_id"] if "user_id" in e.keys() else None,
                payer_key, int(e["created_at"] or now_ts),
            ),
        )
    return lid


def ensure_ledgers_synced(db, user: dict) -> None:
    """Ensure the user has at least one personal ledger and synced trip ledgers."""
    uid = int(user["id"])
    now_ts = int(time.time())
    has_personal = db.execute(
        "SELECT id FROM ledgers WHERE owner_id=? AND project_id IS NULL LIMIT 1",
        (uid,),
    ).fetchone()
    if not has_personal:
        cur = db.execute(
            "INSERT INTO ledgers(owner_id,project_id,name_zh,name_en,kind,base_currency,monthly_budget,"
            "share_token,share_enabled,share_allow_write,share_passcode_hash,created_at,updated_at)"
            " VALUES(?, NULL, '日常总账本', 'Daily Ledger', 'personal', 'CNY', 6000, ?, 0, 1, '', ?, ?)",
            (uid, secrets.token_urlsafe(16), now_ts, now_ts),
        )
        lid = int(cur.lastrowid)
        _ensure_participant(
            db, lid,
            user_id=uid,
            member_key=user["username"],
            display_name=user["display_name"] or user["username"],
            role="owner",
            is_virtual=0,
        )

    trip_rows = db.execute(
        "SELECT p.id FROM projects p JOIN project_members m ON m.project_id=p.id "
        "WHERE p.domain='trip' AND m.user_id=? ORDER BY p.id",
        (uid,),
    ).fetchall()
    for tr in trip_rows:
        ensure_trip_ledger(db, int(tr["id"]), uid)


def trip_expense_members(db, project_id, travelers, expenses, payments=()):
    """Include book-only guests and historical parties when computing the same split in both views."""
    keys = [p["username"] for p in travelers]
    if not expenses and not payments:
        return keys
    keys.extend(p["member_key"] for p in db.execute(
        "SELECT p.member_key FROM ledger_participants p JOIN ledgers l ON l.id=p.ledger_id "
        "WHERE l.project_id=? AND p.user_id IS NULL ORDER BY p.id", (project_id,),
    ))
    # A removed person who never paid anything may only appear on the
    # beneficiary side. Keep them even after restoring a private trip.
    for row in (*expenses, *payments):
        names, _ = expense_split.participants(row, (), row["payer"], keep_recorded=True)
        keys.extend(names)
    return list(dict.fromkeys(keys))


def trip_expense_rows(db, project_id):
    """Use the same locked conversion, split and refund rounding as the linked book."""
    return [dict(row) for row in db.execute(
        """SELECT t.*, CASE WHEN b.base_currency='CNY' THEN e.amount_base END AS locked_cny,
           b.id AS ledger_id, e.id AS entry_id, e.refund_of, e.split_mode, e.splits_json, e.spent_date, e.allocation_pending,
           e.edit_revision, (e.id IS NULL OR b.owner_id=t.user_id OR e.created_by_user_id IS t.user_id) AS creator_can_delete,
           (e.refund_of IS NOT NULL OR EXISTS (SELECT 1 FROM ledger_entries r WHERE r.refund_of=e.id)) AS linked_refund
           FROM trip_expenses t LEFT JOIN ledgers b ON b.project_id=t.project_id
           LEFT JOIN ledger_entries e ON e.ledger_id=b.id AND e.source_trip_expense_id=t.id
           WHERE t.project_id=? ORDER BY t.id DESC""",(project_id,),
    )]


def trip_settlement_rows(db, project_id):
    """Read transfers stored only in the linked ledger for trip balance calculations."""
    return [dict(row) for row in db.execute(
        """SELECT e.payer_key AS payer, e.amount, e.currency, e.entry_type, e.beneficiaries_json,
                  CASE WHEN b.base_currency='CNY' THEN e.amount_base END AS locked_cny
           FROM ledger_entries e JOIN ledgers b ON b.id=e.ledger_id
           WHERE b.project_id=? AND e.entry_type='settlement' ORDER BY e.id""", (project_id,),
    )]


def merge_trip_expenses(db, source_pid, target_pid, uid):
    """Move both sides together under the trip merge lock. Never rebuild a payment from its lossy mirror."""
    source = ensure_trip_ledger(db, source_pid, uid)
    entries = [dict(r) for r in db.execute("SELECT * FROM ledger_entries WHERE ledger_id=?", (source,))]
    if not entries:
        return
    target = ensure_trip_ledger(db, target_pid, uid)
    if member_book(db, source, uid)["base_currency"] != member_book(db, target, uid)["base_currency"]:
        raise ValueError("Trip ledgers must use the same base currency to preserve exchange rates.")
    if any(e["stage"] != "posted" or e["allocation_pending"] or e["items_json"] != "[]"
           or e["note"] or e["estimated_amount"] is not None for e in entries):
        new_readers = db.execute(
            "SELECT user_id FROM project_members WHERE project_id=? EXCEPT "
            "SELECT user_id FROM project_members WHERE project_id=?", (target_pid, source_pid),
        ).fetchone()
        if new_readers:
            raise ValueError("This merge would expose expense notes, items or estimates to new trip members. "
                             "Review the source ledger before merging.")
    if db.execute(
        "SELECT 1 FROM ledger_entries s JOIN ledger_entries t "
        "ON t.created_by_user_id=s.created_by_user_id AND t.request_id=s.request_id "
        "WHERE s.ledger_id=? AND t.ledger_id=? LIMIT 1", (source, target),
    ).fetchone():
        raise ValueError("A payment request already exists in both trips. Review duplicate entries before merging.")

    def identities(lid):
        return {r["member_key"]: (r["user_id"], r["is_virtual"]) for r in db.execute(
            "SELECT * FROM ledger_participants WHERE ledger_id=? ORDER BY id", (lid,),
        )}

    before, after = identities(source), identities(target)
    for entry in entries:
        payer = entry["payer_key"]
        people, weights = expense_split.participants(entry, before, payer, keep_recorded=True)
        if any(key not in after or after[key] != before.get(key) for key in [payer, *people]):
            raise ValueError("Add the original payers and beneficiaries to the destination trip before merging.")
        # Freeze legacy implicit splits so unrelated travelers cannot inherit a share.
        if people and not weights and expense_split.participants(entry, after, payer)[0] != people:
            group = json.dumps(people, ensure_ascii=False)
            db.execute("UPDATE ledger_entries SET beneficiaries_json=? WHERE id=?", (group, entry["id"]))
            db.execute("UPDATE trip_expenses SET beneficiaries_json=? WHERE id=? AND project_id=?",
                       (group, entry["source_trip_expense_id"], source_pid))
    db.execute("UPDATE ledger_entries SET ledger_id=?,edit_revision=edit_revision+1 WHERE ledger_id=?", (target, source))
    db.execute("UPDATE trip_expenses SET project_id=? WHERE project_id=?", (target_pid, source_pid))


def sync_trip_expense_to_ledger(db, project_id: int, expense_id: int, fallback_uid: int) -> None:
    lid = ensure_trip_ledger(db, project_id, fallback_uid)
    if lid:
        freeze_implicit_shares(db, lid)


def delete_trip_expense_from_ledger(db, expense_id: int) -> None:
    db.execute("DELETE FROM ledger_entries WHERE source_trip_expense_id=?", (expense_id,))


def sync_ledger_entry_to_trip_expense(db, ledger_row, entry_row, uid: int | None) -> None:
    """Mirror a new expense or update its original trip row without changing its identity."""
    if not ledger_row["project_id"] or entry_row["entry_type"] != "expense" or entry_row["stage"] == "estimate":
        return
    cat = entry_row["category"]
    if cat not in ("dining", "transit", "stay", "tickets", "shopping", "other"):
        cat = "other"
    if entry_row["source_trip_expense_id"]:
        updated = db.execute(
            "UPDATE trip_expenses SET payer=?,amount=?,currency=?,category=?,title_zh=?,title_en=?,beneficiaries_json=? "
            "WHERE id=? AND project_id=?",
            (entry_row["payer_key"], entry_row["amount"], entry_row["currency"], cat, entry_row["title_zh"],
             entry_row["title_en"], entry_row["beneficiaries_json"], entry_row["source_trip_expense_id"],
             ledger_row["project_id"]),
        )
        if not updated.rowcount:
            raise ValueError("Linked trip expense is missing.")
        return
    eid = seed.add_trip_expense(
        db,
        int(ledger_row["project_id"]),
        entry_row["payer_key"],
        float(entry_row["amount"]),
        entry_row["currency"],
        cat,
        entry_row["title_zh"],
        entry_row["title_en"],
        user_id=uid,
    )
    if entry_row["beneficiaries_json"] and entry_row["beneficiaries_json"] != "[]":
        db.execute("UPDATE trip_expenses SET beneficiaries_json=? WHERE id=?", (entry_row["beneficiaries_json"], eid))
    db.execute("UPDATE ledger_entries SET source_trip_expense_id=? WHERE id=?", (eid, entry_row["id"]))


def converted_amount(amount, rate):
    return debt.cents(Decimal(str(amount)) * Decimal(str(rate))) / 100


def cumulative_refund(original, total):
    """Round the cumulative share of the original locked charge, including half cents."""
    base = Decimal(str(original["amount_base"]))
    return debt.cents(base * Decimal(str(total)) / Decimal(str(original["amount"]))) / 100


def checked_amount(amount):
    if amount != round(amount, 2):
        raise ValueError("Use up to two decimal places for the expense.")
    return amount


def checked_split(mode, amount, valid, beneficiaries, splits):
    """Validate new amounts before allocation. Historical rows remain readable as weights."""
    if not splits or not set(splits) <= valid:
        raise ValueError("Choose current participants and enter their shares.")
    decimals = 2 if mode == "exact" else 4
    if any(not 0 < v <= 100_000_000 or round(v, decimals) != v for v in splits.values()):
        raise ValueError(f"Use positive shares with up to {decimals} decimal places.")
    if mode == "exact" and sum(debt.cents(v) for v in splits.values()) != debt.cents(amount):
        raise ValueError("Exact amounts must add up to the original currency total.")
    selected = beneficiaries or list(splits)
    if set(selected) != set(splits) or len(selected) != len(splits):
        raise ValueError("The selected participants and shares must match.")
    return selected


def purchase_stage(stage, amount, items, pending, *, was_itemized=False):
    """Items partition a single payment in its original currency. They are never ledger rows."""
    if items or pending or stage != "posted":
        checked_amount(amount)
    if stage == "estimate" and (items or pending):
        raise ValueError("Confirm the actual expense before recording items or pending shares.")
    if items or was_itemized:
        if any(i["amount"] != round(i["amount"], 2) for i in items):
            raise ValueError("Use up to two decimals per item.")
        remaining = debt.cents(amount) - sum(debt.cents(i["amount"]) for i in items)
        if remaining < 0:
            raise ValueError(f"Items exceed the expense by {-remaining / 100:.2f}.")
        stage = "itemizing" if remaining else "posted"
    return stage, json.dumps(items, ensure_ascii=False)


def _item_totals(entry, amount, base, items):
    """Allocate the locked converted amount once, including any unitemized remainder."""
    if not items:
        return {entry["category"]: base}, amount if entry.get("stage") == "itemizing" else 0
    by_category = {}
    for item in items:
        key = item["category"]
        by_category[key] = by_category.get(key, 0) + debt.cents(item["amount"])
    remainder = debt.cents(amount) - sum(by_category.values())
    if remainder:
        key = entry["category"]
        by_category[key] = by_category.get(key, 0) + remainder
    return expense_split.allocate(base, by_category, by_category), remainder / 100


def edit_expense(db, book, row, changes):
    """Apply validated changes to an authorized, version-checked row inside its write transaction."""
    if "spent_date" in changes:
        try:
            if date.fromisoformat(changes["spent_date"]).isoformat() != changes["spent_date"]:
                raise ValueError
        except ValueError:
            raise ValueError("Invalid expense date.") from None

    valid = {p["member_key"] for p in active_participants(db, book["id"])}
    payer = changes.get("payer_key", row["payer_key"])
    if payer != row["payer_key"] and payer not in valid:
        raise ValueError("Choose a current payer.")
    amount = changes.get("amount", row["amount"])
    if "amount" in changes:
        checked_amount(amount)
    currency = changes.get("currency", row["currency"]).upper()
    if currency not in SUPPORTED_CURRENCIES:
        raise ValueError("Unsupported currency.")
    rate = changes.get("fx_rate_to_base", row["fx_rate_to_base"])
    if currency != row["currency"] and "fx_rate_to_base" not in changes:
        rate = compute_cross_rate(currency, book["base_currency"], get_fx_to_cny(db)[0])
    base_amount = row["amount_base"]
    if (currency, rate, amount) != (row["currency"], row["fx_rate_to_base"], row["amount"]):
        if currency == book["base_currency"] and rate != 1:
            raise ValueError("Use rate 1 for the book currency.")
        base_amount = converted_amount(amount, rate)

    stage = changes.get("stage", row["stage"])
    if stage == "estimate" and row["stage"] != "estimate":
        raise ValueError("A confirmed expense cannot become an estimate.")
    converting = row["stage"] == "estimate" and stage != "estimate"
    if converting and payer not in valid:
        raise ValueError("Choose a current payer before confirming an estimate.")
    estimated = row["amount"] if converting else row["estimated_amount"]
    estimated_currency = row["currency"] if converting else row["estimated_currency"]
    pending = changes.get("allocation_pending", bool(row["allocation_pending"]))
    old_items = json.loads(row["items_json"])
    stage, items_json = purchase_stage(stage, amount, changes.get("items", old_items), pending,
                                       was_itemized=bool(old_items))
    mode = changes.get("split_mode", row["split_mode"])
    bens_json, splits_json = row["beneficiaries_json"], row["splits_json"]
    if stage == "estimate" or pending:
        mode, bens_json, splits_json = "equal", "[]", "{}"
    elif ({"beneficiaries", "splits", "split_mode"} & changes.keys()
          or (mode == "exact" and amount != row["amount"]) or row["allocation_pending"] or converting):
        old_bens, old_splits = expense_split.participants(row, valid, payer)
        if mode in ("exact", "shares"):
            splits = changes.get("splits", old_splits if mode == row["split_mode"] else {})
            beneficiaries = checked_split(mode, amount, valid, changes.get("beneficiaries"), splits)
        else:
            if changes.get("splits"):
                raise ValueError("This split mode does not accept individual shares.")
            splits = {}
            beneficiaries = changes.get("beneficiaries", old_bens if mode == row["split_mode"] else [])
            if not beneficiaries:
                beneficiaries = sorted(valid - {payer} if mode == "reimburse" else valid)
        if (not beneficiaries or len(beneficiaries) != len(set(beneficiaries))
                or not set(beneficiaries) <= valid):
            raise ValueError("Choose current, distinct participants.")
        bens_json = json.dumps(beneficiaries, ensure_ascii=False)
        splits_json = json.dumps(splits, ensure_ascii=False)

    db.execute(
        "UPDATE ledger_entries SET title_zh=?,title_en=?,note=?,spent_date=?,payer_key=?,category=?,"
        "amount=?,currency=?,fx_rate_to_base=?,amount_base=?,split_mode=?,beneficiaries_json=?,splits_json=?,"
        "stage=?,allocation_pending=?,items_json=?,estimated_amount=?,estimated_currency=?,"
        "edit_revision=edit_revision+1 WHERE ledger_id=? AND id=?",
        (changes.get("title", row["title_zh"]), changes.get("title", row["title_en"]),
         changes.get("note", row["note"]), changes.get("spent_date", row["spent_date"]), payer,
         changes.get("category", row["category"]), amount, currency, rate, base_amount, mode, bens_json, splits_json,
         stage, int(pending), items_json, estimated, estimated_currency, book["id"], row["id"]),
    )
    db.execute("UPDATE ledgers SET updated_at=unixepoch() WHERE id=?", (book["id"],))


def delete_ledger_entry_from_trip_expense(db, entry_row) -> None:
    if entry_row["source_trip_expense_id"]:
        db.execute("DELETE FROM trip_expenses WHERE id=?", (entry_row["source_trip_expense_id"],))


def freeze_implicit_shares(db, ledger_id, *, people=None):
    """Resolve legacy 'everyone' against the roster before a participant leaves."""
    rows = db.execute(
        "SELECT id,payer_key,entry_type,split_mode,splits_json,beneficiaries_json,source_trip_expense_id FROM ledger_entries "
        "WHERE ledger_id=? AND stage!='estimate' AND allocation_pending=0 "
        "AND beneficiaries_json IN ('[]','')", (ledger_id,)
    ).fetchall()
    if rows and people is None:
        people = [p["member_key"] for p in active_participants(db, ledger_id)]
    for row in rows:
        names, _ = expense_split.participants(dict(row), people, row["payer_key"], keep_recorded=True)
        db.execute("UPDATE ledger_entries SET beneficiaries_json=? WHERE id=?", (json.dumps(names), row["id"]))
        if row["source_trip_expense_id"]:
            db.execute("UPDATE trip_expenses SET beneficiaries_json=? WHERE id=?", (json.dumps(names), row["source_trip_expense_id"]))


def summarize_ledger(
    ledger_row,
    participants: list[dict],
    entries: list[dict],
    *,
    viewer_uid: int | None = None,
    today_str: str = "",
    preview_limit: int | None = None,
    entries_only: bool = False,
) -> dict:
    base_currency = str(ledger_row["base_currency"] or "CNY").upper()
    month_prefix = (today_str or datetime.now(timezone.utc).date().isoformat())[:7]

    p_map: dict[str, dict] = {}
    for p in participants:
        p_map[p["member_key"]] = {
            "id": p["id"],
            "member_key": p["member_key"],
            "display_name": p["display_name"],
            "role": p["role"],
            "is_virtual": bool(p["is_virtual"]),
            "user_id": p["user_id"],
            "paid_base": 0.0,
            "owed_base": 0.0,
            "net_base": 0.0,
        }

    # Preserve historical shares without granting membership or allowing
    # former participants into any new implicit split.
    current_keys = list(p_map)

    def include_history(pk):
        if pk and pk not in p_map:
            p_map[pk] = {
                "id": 0,
                "member_key": pk,
                "display_name": pk,
                "role": "viewer",
                "historical": True,
                "is_virtual": True,
                "user_id": None,
                "paid_base": 0.0,
                "owed_base": 0.0,
                "net_base": 0.0,
            }
    if not p_map and not entries:
        p_map["me"] = {
            "id": 0, "member_key": "me", "display_name": "Me", "role": "owner",
            "is_virtual": False, "user_id": viewer_uid,
            "paid_base": 0.0, "owed_base": 0.0, "net_base": 0.0,
        }
    roster = sorted((p["member_key"], p["id"], p["user_id"]) for p in participants)
    version_context = hashlib.sha256(json.dumps([base_currency, debt.is_debt(ledger_row), roster]).encode())
    writable = viewer_uid is not None and "access_role" in ledger_row.keys() and can_write(ledger_row)

    total_base = 0.0
    estimated_cents = 0
    pending_cents = dict.fromkeys(p_map, 0)
    month_total_base = 0.0
    posted_count = 0
    by_currency: dict[str, float] = {}
    by_category: dict[str, float] = {}
    enriched_entries: list[dict] = []
    visible_entries: list[dict] = []
    refunds: dict[int, float] = {}
    for e in entries:
        original = e["refund_of"] if "refund_of" in e.keys() else None
        if original:
            refunds[original] = round(refunds.get(original, 0.0) - e["amount"], 2)

    def accumulate(categories, owed):
        for category, value in categories.items():
            by_category[category] = round(by_category.get(category, 0.0) + value, 2)
        for key, value in owed.items():
            p_map[key]["owed_base"] = round(p_map[key]["owed_base"] + value, 2)

    for index, raw_entry in enumerate(entries):
        e = raw_entry if isinstance(raw_entry, dict) else dict(raw_entry)
        stage = e.get("stage", "posted")
        estimate = stage == "estimate"
        pending = bool(e.get("allocation_pending"))
        if estimate and viewer_uid is None:
            continue
        amt = float(e["amount"] or 0.0)
        cur = str(e["currency"] or base_currency).upper()
        rate = float(e["fx_rate_to_base"] or 1.0)
        amt_base = float(e["amount_base"] if e["amount_base"] is not None else round(amt * rate, 2))
        etype = e["entry_type"] or "expense"
        split_mode = e["split_mode"] or "equal"
        payer = e["payer_key"]
        bens, splits = expense_split.participants(e, current_keys, payer, keep_recorded=True)
        if not estimate:
            posted_count += 1
            for key in (payer, *bens):
                if key not in p_map:
                    include_history(key)
                    pending_cents[key] = 0
        encoded = e.get("items_json")
        items = json.loads(encoded) if encoded and encoded != "[]" else []
        category_base, remaining = _item_totals(e, amt, amt_base, items)
        if estimate:
            estimated_cents += debt.cents(amt_base)
        else:
            p_map[payer]["paid_base"] = round(p_map[payer]["paid_base"] + amt_base, 2)
            if pending:
                pending_cents[payer] += debt.cents(amt_base)
        if not estimate and etype != "settlement":
            total_base += amt_base
            if (e["spent_date"] or "").startswith(month_prefix):
                month_total_base += amt_base
            by_currency[cur] = round(by_currency.get(cur, 0.0) + amt, 2)

        hidden = (viewer_uid is not None and preview_limit is not None and index >= preview_limit
                  and stage == "posted" and not pending)
        owed_base = expense_split.allocate(amt_base, bens, splits)
        # Without refunds each row can be folded in order, even those outside
        # the visible window. Estimates and settlements have no category spend.
        if not refunds:
            if estimate or etype == "settlement":
                category_base = {}
            accumulate(category_base, owed_base)
            if hidden:
                continue

        # For a refund, the original can fall outside the preview. Reconcile
        # its exact allocations before summing balances or hiding the details.
        detail = {
            "id": e["id"],
            "entry_type": etype,
            "refund_of": e.get("refund_of"),
            "refunded": refunds.get(e["id"], 0.0),
            "owed_base": owed_base,
            "category_base": category_base,
            "allocation_pending": pending,
        }
        if refunds:
            enriched_entries.append(detail)
        if viewer_uid is not None:
            detail["stage"] = stage
            detail["owed"] = (owed_base.copy() if amt == amt_base
                              else expense_split.allocate(amt, bens, splits))
            if hidden:
                continue

        can_delete = writable and viewer_uid in (ledger_row["owner_id"], e["created_by_user_id"])
        detail.update({
            "ledger_id": e["ledger_id"],
            "payer_key": payer,
            "payer_name": p_map[payer]["display_name"] if payer in p_map else payer,
            "amount": amt,
            "currency": cur,
            "fx_rate_to_base": rate,
            "amount_base": round(amt_base, 2),
            "category": e["category"] or "other",
            "split_mode": split_mode,
            "splits": splits,
            "beneficiaries": bens,
            "title": {"zh": e["title_zh"], "en": e["title_en"]},
            "spent_date": e["spent_date"] or "",
            "created_by_label": e["created_by_label"] or p_map.get(payer, {}).get("display_name", payer),
            "created_at": e["created_at"],
            "can_refund": can_delete and stage == "posted" and not pending
                          and etype == "expense" and amt > detail["refunded"]
                          and not debt.is_debt(ledger_row),
            "can_delete": can_delete and e["id"] not in refunds,
        })
        if viewer_uid is not None:
            digest = version_context.copy()
            digest.update(json.dumps([e, refunds.get(e["id"])], sort_keys=True).encode())
            detail.update({
                "version": digest.hexdigest(),
                "note": e["note"] or "",
                "items": items,
                "remaining": remaining,
                "estimated_amount": e.get("estimated_amount"),
                "estimated_currency": e.get("estimated_currency"),
                "can_edit": (can_delete and etype == "expense" and amt > 0 and not debt.is_debt(ledger_row)
                             and e["id"] not in refunds and not e.get("refund_of")),
            })
        visible_entries.append(detail)

    if refunds:
        fields = ("owed_base", "owed") if viewer_uid is not None else ("owed_base",)
        expense_split.reconcile_refunds(enriched_entries, "category_base", *fields)
        categories = expense_split.category_amounts(enriched_entries)
        for entry in enriched_entries:
            entry["category_base"] = categories.get(entry["id"], {})
            accumulate(entry["category_base"], entry["owed_base"])
    if viewer_uid is None:
        for entry in visible_entries:
            entry.pop("owed_base")
            entry.pop("category_base")

    if entries_only:
        # A page contains whole refund groups but not necessarily both sides
        # of a debt. Only a complete ledger can validate repayment balances.
        return {"entries": visible_entries}

    for p in p_map.values():
        p["owed_base"] = round(p["owed_base"], 2)
        p["pending_base"] = pending_cents[p["member_key"]] / 100
        p["net_base"] = round(p["paid_base"] - p["pending_base"] - p["owed_base"], 2)

    debt_summary = debt.summary(entries) if debt.is_debt(ledger_row) else None
    if debt_summary is not None:
        settlements = []
        for pair in debt_summary["pairs"]:
            if pair["outstanding_base"] > 0:
                fk, tk = pair["debtor_key"], pair["creditor_key"]
                settlements.append({"from_key": fk, "from_name": p_map.get(fk, {}).get("display_name", fk),
                                    "to_key": tk, "to_name": p_map.get(tk, {}).get("display_name", tk),
                                    "amount_base": pair["outstanding_base"]})
    else:
        balances = {key: person["net_base"] for key, person in p_map.items()}
        settlements = [
            {"from_key": fk, "from_name": p_map[fk]["display_name"],
             "to_key": tk, "to_name": p_map[tk]["display_name"], "amount_base": amount}
            for fk, tk, amount in expense_split.settlements(balances)
        ]

    return {
        **book_metadata(ledger_row, viewer_uid, round(month_total_base, 2)),
        **({"debt_summary": debt_summary} if debt_summary is not None else {}),
        "total_base": round(total_base, 2),
        "pending_base": sum(pending_cents.values()) / 100,
        **({"estimated_base": estimated_cents / 100, "posted_count": posted_count} if viewer_uid is not None else {}),
        "by_currency": by_currency,
        "by_category": by_category,
        "participants": list(p_map.values()),
        "settlements": settlements,
        "entries": visible_entries,
    }


def book_metadata(ledger_row, viewer_uid, month_total_base):
    """Read current book settings even when the historical amounts are unchanged."""
    # Existing books may predate the cent-precision input constraint.
    budget = debt.cents(ledger_row["monthly_budget"] or 0.0) / 100
    # The percentage must agree with the displayed monthly amount, including
    # exact half-tenths such as 2.15 / 20, regardless of the number of rows.
    pct = Decimal(str(month_total_base)) * 100 / Decimal(str(budget)) if budget > 0 else Decimal(0)
    return {
        "id": ledger_row["id"],
        "owner_id": ledger_row["owner_id"],
        "project_id": ledger_row["project_id"],
        "name": {"zh": ledger_row["name_zh"], "en": ledger_row["name_en"]},
        "kind": "debt" if debt.is_debt(ledger_row) else ledger_row["kind"],
        "base_currency": str(ledger_row["base_currency"] or "CNY").upper(),
        "monthly_budget": budget,
        "month_total_base": month_total_base,
        "budget_pct": float(pct.quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)),
        "share_enabled": bool(ledger_row["share_enabled"]),
        "share_allow_write": bool(ledger_row["share_enabled"]) and debt.guest_can_write(ledger_row),
        "share_has_passcode": bool(ledger_row["share_passcode_hash"]),
        "share_token": ledger_row["share_token"] if (viewer_uid is not None and int(ledger_row["owner_id"]) == int(viewer_uid)) else "",
        "is_owner": viewer_uid is not None and int(ledger_row["owner_id"]) == int(viewer_uid),
    }


# The ledger supports more currencies than the itinerary receipt importer.
_LEDGER_UNITS = {
    "TWD": ("TWD", "新台币", "台币", "NT$"), "KRW": ("KRW", "韩元", "韩币", "₩"),
    "THB": ("THB", "泰铢", "฿"), "AUD": ("AUD", "澳元", "澳币", "A$"),
    "CAD": ("CAD", "加元", "加币", "CA$"), "CHF": ("CHF", "瑞郎", "瑞士法郎"),
    "MYR": ("MYR", "马币", "林吉特"), "NZD": ("NZD", "纽币", "新西兰元", "NZ$"),
}
_EXTRA_MARKERS = "|".join(re.escape(token) for names in _LEDGER_UNITS.values() for token in names)
_CN_DIGITS = "零一二三四五六七八九"
_CN_PRICE = re.compile(
    rf"(?<![\d万亿千百十两{_CN_DIGITS}点])([两{_CN_DIGITS}千百十]{{1,12}})(?:点([{_CN_DIGITS}]{{1,2}}))?"
    rf"(?=\s*(?:日元|日币|美元|欧元|英镑|新加坡元|新币|港元|港币|人民币|元|块钱?|{_EXTRA_MARKERS}))", re.I,
)


def _spoken_number(match: re.Match) -> str:
    """Normalize an explicit Chinese monetary quantity, leaving shorthand like 一百二 unresolved."""
    whole = match[1].replace("两", "二")
    value = 0
    digit = last_unit = None
    for index, ch in enumerate(whole):
        if ch in _CN_DIGITS:
            if digit is not None and (digit or ch == "零" or not last_unit):
                return match[0]
            digit = _CN_DIGITS.index(ch)
            continue
        unit = {"十": 10, "百": 100, "千": 1000}[ch]
        if not index and unit == 10:
            digit = 1
        if not digit or (last_unit and unit >= last_unit):
            return match[0]
        value += digit * unit
        last_unit, digit = unit, None
    if digit and last_unit in (100, 1000) and whole[-2] != "零":
        return match[0]
    decimals = "".join(str(_CN_DIGITS.index(ch)) for ch in match[2] or "")
    return str(value + (digit or 0)) + ("." + decimals if decimals else "")


def expense_clause(text: str) -> str:
    """Keep unrelated reminder instructions out of shared expense fields."""
    clauses = re.split(r"(?<=[，。；;!\n])|,(?!\d)", text)
    result = []
    for clause in clauses:
        private = re.search(r"提醒|叫我|记得|(?<![a-z])remind(?:er)?\b", clause, re.I)
        if private:
            # Spoken input need not contain punctuation between a price and the next instruction.
            prefix = clause[:private.start()]
            if not result and re.search(r"元|币|铢|円|块|\b(?:CNY|USD|THB|JPY)\b", prefix, re.I):
                result.append(re.split(r"(?:明天|明早|今晚|后天|tomorrow|\d{4}[-/年])", prefix, flags=re.I)[0])
            break
        result.append(clause)
    return "".join(result).strip()


def expense_label(text: str) -> str:
    # Drop contact details before trimming to the visible label length.
    return re.sub(r"\S+@\S+\.\S+|(?<!\d)\+?\d(?:[ ().-]{0,2}\d){9,18}(?!\d)", "", expense_clause(text)).strip("，,；;。 ")


def _ledger_payment(raw: str, base: str) -> tuple[str, dict]:
    spoken = _CN_PRICE.sub(_spoken_number, raw)
    parsed = travel.parse_receipt_local(spoken, extra_units=_LEDGER_UNITS)
    # A short manual title followed by one unlabeled price uses the book currency.
    # Never salvage the numeric tail of a failed receipt, order ID or time range.
    simple = re.fullmatch(r"([^\d\n:¥￥$€£₩฿#./+−-]{1,60}?) +([0-9]{1,7}(?:\.[0-9]{1,2})?)", spoken)
    if (not parsed["amount"] and simple
            and not re.search(r"订单|编号|单号|流水|尾号|电话|航班|车次|房号|折扣|优惠|退款|退回|作废|预估|小计|未付|"
                              r"币|元|铢|镑|块|円|(?<![A-Za-z])(?:order|flight|reference|invoice|"
                              r"phone|refund|discount|void|subtotal|unpaid|estimate|id|no|ref)(?![A-Za-z])", simple[1], re.I)
            and not re.search(r"(?<![A-Za-z])[A-Z]{3}$", simple[1])):
        parsed["amount"] = float(simple[2])
        parsed["currency"] = base
    # Never stop at the whole part of a fractional spoken price.
    if re.search(r"(?:元|块钱?)\s*[零一二两三四五六七八九\d]+(?:毛|角|分)", spoken):
        parsed["amount"] = None
    return spoken, parsed


def split_count_mismatch(text: str, selected: int) -> bool:
    """A stated headcount is a consistency check, never a choice of participants."""
    counts = re.findall(r"(?<![\d.])([\d一二两三四五六七八九十]+)\s*个?人\s*(?:平摊|均摊|分摊|分|AA)", text, re.I)
    for count in counts:
        if count == "十":
            count = "10"
        elif len(count) == 1 and count in _CN_DIGITS + "两":
            count = str(_CN_DIGITS.index(count.replace("两", "二")))
        if count != str(selected):
            return True
    return False


def parse_ledger_text_local(
    text: str,
    default_currency: str = "CNY",
    participants: list[dict] | None = None,
    today_str: str = "",
    *,
    viewer_id: int | None = None,
) -> dict:
    """Deterministic local fallback parser for voice transcripts or receipt text."""
    raw = expense_clause((text or "").strip())
    low = raw.lower()
    cur = default_currency if default_currency in SUPPORTED_CURRENCIES else "CNY"
    spoken, receipt = _ledger_payment(raw, cur)
    amount = receipt["amount"] or 0.0
    cur = receipt["currency"] or cur

    category = "other"
    if re.search(r"拉面|午餐|晚餐|早餐|吃饭|火锅|咖啡|奶茶|烤肉|寿司|餐厅|饭|餐|lunch|dinner|coffee|ramen|cafe|food|dining", low):
        category = "dining"
    elif re.search(r"酒店|旅馆|民宿|住宿|房费|hotel|ryokan|inn|airbnb|stay", low):
        category = "stay"
    elif re.search(r"机票|航班|新干线|jr|地铁|打车|出租车|网约车|高铁|火车|公交|加油|停车|taxi|uber|rail|train|bus|flight|suica|transit", low):
        category = "transit"
    elif re.search(r"门票|博物馆|缆车|乐园|电影|演出|ticket|museum|pass", low):
        category = "tickets"
    elif re.search(r"超市|买菜|生鲜|水果|日用品|盒马|山姆|grocery|supermarket|market", low):
        category = "groceries"
    elif re.search(r"水电|房租|物业|话费|宽带|电费|燃气|utility|rent|bill", low):
        category = "utilities"
    elif re.search(r"药妆|免税|购物|商店|百货|衣服|鞋|shop|store|mall|uniqlo|donki", low):
        category = "shopping"

    split_mode = "reimburse" if re.search(r"代付|垫付|帮.+付|帮.+买|for\s+\w+\s+only|reimburse", low) else "equal"

    matched_bens: list[str] = []
    for p in participants or []:
        mk = str(p.get("member_key") or "")
        dn = str(p.get("display_name") or "")
        if mk and mk not in matched_bens and any(
            name and re.search(rf"(?<![a-z0-9_]){re.escape(name.lower())}(?![a-z0-9_])", low)
            for name in (mk, dn)
        ):
            matched_bens.append(mk)
    if matched_bens and viewer_id is not None and re.search(r"我(?:与|和|跟)|\bsplit with\b", low):
        me = next((p["member_key"] for p in participants or [] if p.get("user_id") == viewer_id), None)
        if me and me not in matched_bens:
            matched_bens.append(me)

    # Dates, order references and the sharing instruction do not belong in the title.
    description = re.sub(r"(?:订单号?|单号|流水号|尾号|编号|(?<![a-z])(?:order|ref|invoice)(?![a-z]))"
                         r"\s*[:：#]?\s*[a-z-]*\d[\da-z-]*", " ", spoken, flags=re.I)
    description = re.sub(r"\d{4}[-./年]\d{1,2}[-./月]\d{1,2}日?|\d{1,2}:\d\d(?::\d\d)?", " ", description)
    description = re.sub(r"(?:[一二两三四五六七八九十\d]+\s*个?人|我(?:跟|和|与)[^，,。；\n]{1,50}?)\s*(?:平摊|均摊|分摊|分)", " ", description)
    clean_title = re.sub(
        r"(?:花了|消费|支付|买了|付了|实付|一共|合计|总计|均摊|平摊|代付|垫付|日元|日币|円|美元|欧元|人民币|元|块钱?|"
        rf"{_EXTRA_MARKERS}|(?<![a-z])(?:aa|jpy|usd|eur|gbp|hkd|sgd|cny|rmb)(?![a-z])|¥|￥|\$|€|£|\d[\d,\.]*)",
        " ",
        expense_label(description),
        flags=re.I,
    )
    clean_title = re.sub(r"[，。,.！!？?：:]+", " ", clean_title)
    clean_title = re.sub(r"\s+", " ", clean_title).strip()[:60]
    if not clean_title:
        clean_title = "语音记账" if re.search(r"[\u4e00-\u9fff]", raw) else "Quick expense"

    return {
        "title": clean_title,
        "amount": round(amount, 2) if amount > 0 else 0.0,
        "currency": cur,
        "category": category,
        "spent_date": receipt["spent_date"] or today_str or datetime.now(timezone.utc).date().isoformat(),
        "split_mode": split_mode,
        "beneficiaries": matched_bens,
        "review": (split_mode == "reimburse" and not matched_bens)
                  or split_count_mismatch(raw, len(matched_bens or participants or [])),
        "engine": "orbit-local",
    }
