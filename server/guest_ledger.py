"""Explicit collaboration link payloads, separate from the authenticated book and reports."""
from __future__ import annotations

import re

from . import ledger, ledger_reports, timezones
from .security import token_hash

# Independent of the signed-in history window.
VISIBLE_LIMIT = 200
_REF = re.compile(r"g:[0-9a-f]{24}")


def member_ref(token, person):
    """A join key for one link only. Never send a login name in a key or split map."""
    ident = person["id"] or ("former:" + person["member_key"])
    return "g:" + token_hash(f"guest-member:{token}:{ident}")[:24]


def bind_original_payer(db, book, result, entry_id, request_key):
    """Only the exact unedited guest write can bind the next payment in this tab.

    The owner can change the payer to a different visitor with the same name.
    That receipt still proves a write, but its current payer is no longer proof
    of which participant made the original request.
    """
    payer = db.execute(
        "SELECT p.id FROM ledger_entries e JOIN ledger_participants p "
        "ON p.ledger_id=e.ledger_id AND p.member_key=e.payer_key "
        "WHERE e.ledger_id=? AND e.id=? AND e.request_id=? AND e.created_by_user_id IS NULL "
        "AND e.edit_revision=0 AND p.user_id IS NULL AND p.is_virtual=1",
        (book["id"], entry_id, request_key),
    ).fetchone()
    if payer:
        result["confirmed_payer_key"] = member_ref(book["share_token"], payer)


def resolve_entry(db, book, body):
    """Resolve public split keys before applying the normal member and receipt checks.

    Older clients can submit plain keys. A retired public reference must never
    fall through to the default payer or to an implicit equal split.
    """
    requested = [body.payer_key.strip(), *body.beneficiaries, *body.splits]
    if not any(_REF.fullmatch(key) for key in requested):
        return body
    lookup = {member_ref(book["share_token"], p): p["member_key"] for p in ledger.active_participants(db, book["id"])}

    def resolve(key):
        if not _REF.fullmatch(key):
            return key
        if key not in lookup:
            raise ValueError("ledger participant changed")
        return lookup[key]

    splits = {resolve(k): amount for k, amount in body.splits.items()}
    if len(splits) != len(body.splits):
        raise ValueError("duplicate shares")
    return body.model_copy(update={
        "payer_key": resolve(body.payer_key.strip()),
        "beneficiaries": [resolve(key) for key in body.beneficiaries],
        "splits": splits,
    })


def default_day(db, book):
    """Guests have no account zone. A trip uses its own day, other books the owner's."""
    row = db.execute(
        "SELECT u.home_timezone, p.timezone AS trip_zone FROM users u "
        "LEFT JOIN projects p ON p.id=? AND p.domain='trip' WHERE u.id=?",
        (book["project_id"], book["owner_id"]),
    ).fetchone()
    zone = row["trip_zone"] if book["kind"] == "trip" and row["trip_zone"] else ""
    return timezones.today_in(zone if zone and timezones.valid_tz(zone) else row["home_timezone"])


def parse_text(text, currency, parts, today):
    """Treat a public 'Sam (2)' as a single person, not Sam and an amount."""
    labels = {p["display_name"].casefold() for p in parts}
    numbered = {label: base for label in labels
                if (base := re.sub(r" \(\d+\)$", "", label)) != label and base in labels}
    if numbered:
        choices = set(numbered) | set(numbered.values())
        selected = set()

        def select(match):
            selected.add(match[0].casefold())
            return re.sub(r" \(\d+\)$", "", match[0])

        names = "|".join(map(re.escape, sorted(choices, key=len, reverse=True)))
        text = re.sub(rf"(?<![a-z0-9_])(?:{names})(?![a-z0-9_])", select,
                      ledger.expense_clause(text), flags=re.I)
        for part in parts:
            name = part["display_name"].casefold()
            if name in choices:
                part["display_name"] = numbered.get(name, name) if name in selected else ""
    return ledger.parse_ledger_text_local(text, currency, parts, today)


def preview(summary, protected):
    """Show the owner the guest-facing title and names, even before enabling a link."""
    names, title = ledger_reports.public_labels(summary["participants"], {}, protected, keys_only=True)
    return {
        "name": title(summary["name"]),
        "members": [names[p["member_key"]] for p in summary["participants"]],
        "count": min(VISIBLE_LIMIT, summary["posted_count"]),
    }


def payload(summary, token, confirmed=None, protected=()):
    """Compute balances first on the full ledger, then project the visible entries."""
    window = summary["entries"][:VISIBLE_LIMIT]
    visible = {e["id"] for e in window}
    refs = {p["member_key"]: member_ref(token, p) for p in summary["participants"]}
    # Disambiguate labels for display only. References stay anchored to the
    # original participant, never to a name or roster position.
    names, title = ledger_reports.public_labels(summary["participants"], {}, protected, keys_only=True)
    guests = [{
        "member_key": refs[p["member_key"]], "display_name": names[p["member_key"]],
        "is_virtual": p["is_virtual"], "net_base": p["net_base"],
    } for p in summary["participants"]]
    result = {
        "locked": False,
        "name": title(summary["name"]),
        "kind": summary["kind"],
        "base_currency": summary["base_currency"],
        "total_base": summary["total_base"],
        "share_allow_write": summary["share_allow_write"],
        "truncated": len(summary["entries"]) > VISIBLE_LIMIT,
        "participants": guests,
        "entries": [],
    }
    for entry in window:
        item = {key: entry[key] for key in (
            "id", "entry_type", "spent_date", "currency", "amount", "amount_base",
            "split_mode", "allocation_pending",
        )}
        item.update({
            "title": title(entry["title"]),
            "payer_key": refs[entry["payer_key"]],
            "payer_name": names[entry["payer_key"]],
            "beneficiaries": [refs[key] for key in entry["beneficiaries"]],
            "splits": {refs[k]: v for k, v in entry["splits"].items()},
        })
        if original := entry["refund_of"]:
            if original in visible:
                item["refund_of"] = original
            else:
                # Refund titles are generated by copying the original title.
                item["title"] = {"zh": "退款", "en": "Refund"}
        if entry["id"] == confirmed:
            result["confirmed_entry_id"] = confirmed
            item["created_by_label"] = title(entry["created_by_label"])
            item["category"] = entry["category"]
        result["entries"].append(item)
    if debt := summary.get("debt_summary"):
        def amounts(row):
            return {k: row[k] for k in ("advanced_base", "repaid_base", "outstanding_base")}
        result["debt_summary"] = {
            **amounts(debt), "pairs": [{
                **amounts(pair), "debtor_key": refs[pair["debtor_key"]], "creditor_key": refs[pair["creditor_key"]],
            } for pair in debt["pairs"]],
        }
    return result
