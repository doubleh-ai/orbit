"""Directed advances and repayments recorded using the existing double-sided ledger entries."""

import hashlib
import json
from collections import defaultdict
from decimal import Decimal, ROUND_HALF_UP


class DebtError(ValueError):
    pass


def is_debt(row):
    return "purpose" in row.keys() and row["purpose"] == "debt"


def guest_can_write(book):
    return not is_debt(book) and bool(book["share_allow_write"])


def party_identities(db, ledger_id, row):
    debtor, creditor = counterparties(row)
    parties = db.execute("SELECT id,member_key,user_id FROM ledger_participants "
                         "WHERE ledger_id=? AND member_key IN (?,?)", (ledger_id, debtor, creditor))
    return {p["member_key"]: (f"user:{p['user_id']}" if p["user_id"] is not None else f"virtual:{p['id']}")
            for p in parties}


def cents(value):
    return int((Decimal(str(value)) * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def counterparties(row):
    recipients = json.loads(row["beneficiaries_json"])
    if len(recipients) != 1 or not recipients[0] or recipients[0] == row["payer_key"]:
        raise DebtError("Choose two different participants for each entry.")
    payer, recipient = row["payer_key"], recipients[0]
    return (payer, recipient) if row["entry_type"] == "settlement" else (recipient, payer)


def summary(rows):
    pairs = defaultdict(lambda: [0, 0])
    for row in rows:
        pair = counterparties(row)
        pairs[pair][row["entry_type"] == "settlement"] += cents(row["amount_base"])
    entries = []
    advanced = repaid = 0
    for (debtor, creditor), (loan, paid) in sorted(pairs.items()):
        if paid > loan:
            raise DebtError("Repayments exceed advances between these participants.")
        advanced += loan
        repaid += paid
        entries.append({"debtor_key": debtor, "creditor_key": creditor, "advanced_base": loan / 100,
                        "repaid_base": paid / 100, "outstanding_base": (loan - paid) / 100})
    return {"advanced_base": advanced / 100, "repaid_base": repaid / 100,
            "outstanding_base": (advanced - repaid) / 100, "pairs": entries}


def read_rows(db, lid):
    return [dict(r) for r in db.execute("SELECT * FROM ledger_entries WHERE ledger_id=? ORDER BY spent_date DESC,id DESC", (lid,))]


def check_change(db, lid, *, adding=None, excluding=None):
    rows = (r for r in read_rows(db, lid) if r["id"] != excluding)
    return summary([*rows, adding] if adding else rows)


def conversion(db, book, choices):
    if book["kind"] != "shared" or book["project_id"] is not None or is_debt(book):
        raise DebtError("Choose a standalone shared ledger to convert.")
    members = {r[0] for r in db.execute("SELECT member_key FROM ledger_participants WHERE ledger_id=?", (book["id"],))}
    rows = read_rows(db, book["id"])
    by_id = {c.entry_id: c for c in choices}
    if len(choices) != len(by_id) or set(by_id) != {r["id"] for r in rows}:
        raise DebtError("Review all current entries before converting the ledger.")
    changes = []
    for r in rows:
        if r["stage"] != "posted" or r["allocation_pending"] or r["items_json"] != "[]" or r["refund_of"]:
            raise DebtError("Resolve unfinished or itemized purchases and refunds before converting this ledger.")
        choice = by_id[r["id"]]
        if r["payer_key"] not in members or choice.counterparty_key not in members or choice.counterparty_key == r["payer_key"]:
            raise DebtError("Choose a different member as the counterparty for every entry.")
        changes.append({**r, "entry_type": choice.entry_type, "beneficiaries_json": json.dumps([choice.counterparty_key])})
    amounts = summary(changes)
    material = [book["id"], book["base_currency"], sorted(members), rows,
                [(r["id"], r["entry_type"], r["beneficiaries_json"]) for r in changes]]
    token = hashlib.sha256(json.dumps(material, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
    return changes, amounts, token
