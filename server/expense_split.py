"""Shared, cent-accurate allocations for linked travel expenses and ledger entries."""

import json
import math
from decimal import Decimal

from .debt import cents


def participants(row, people, payer, *, keep_recorded=False):
    """Read legacy rows defensively and resolve implicit equal/reimbursement groups."""
    if row.get("stage") == "estimate" or row.get("allocation_pending"):
        return [], {}
    try:
        raw = row.get("beneficiaries")
        if raw is None:
            encoded = row.get("beneficiaries_json")
            raw = json.loads(encoded) if encoded and encoded != "[]" else []
    except (TypeError, ValueError):
        raw = []

    if not raw and row.get("split_mode") == "equal" and row.get("entry_type") != "settlement":
        return list(people), {}

    def eligible(key):
        return isinstance(key, str) and bool(key) and (keep_recorded or key in people)

    selected = list(dict.fromkeys(k for k in raw if eligible(k))) if isinstance(raw, list) else []
    if row.get("entry_type") == "settlement":
        recipient = selected[0] if selected else next((k for k in people if k != payer), payer)
        return [recipient], {}
    mode = row.get("split_mode")
    if mode in ("exact", "shares"):
        try:
            parts = json.loads(row.get("splits_json") or "{}")
        except (TypeError, ValueError):
            parts = {}
        if isinstance(parts, dict):
            weights = {k: v for k, v in parts.items() if eligible(k) and type(v) in (int, float)
                       and v > 0 and (isinstance(v, int) or math.isfinite(v))}
            if weights:
                return list(weights), weights
    if not selected and mode == "reimburse":
        selected = [k for k in people if k != payer]
    return selected or list(people), {}


def _divide(total, weights):
    """Largest remainders with stable ties independent of display order."""
    denominator = sum(weights.values())
    parts = {k: divmod(abs(total) * weight, denominator) for k, weight in weights.items()}
    extra = abs(total) - sum(q for q, _ in parts.values())
    winners = set(sorted(parts, key=lambda k: (-parts[k][1], k))[:extra])
    sign = -1 if total < 0 else 1
    return {k: sign * (q + (k in winners)) for k, (q, _) in parts.items()}


def allocate(amount, targets, weights):
    if not targets:
        return {}
    if len(targets) == 1:
        return {next(iter(targets)): cents(amount) / 100}
    units = {k: max(1, int(Decimal(str(weights.get(k, 1))) * 10000)) for k in targets}
    return {k: v / 100 for k, v in _divide(cents(amount), units).items()}


def settlements(balances):
    """Match the largest balances first, independent of roster or display order."""
    units = {key: cents(value) for key, value in balances.items()}
    debtors = sorted((value, key) for key, value in units.items() if value < 0)
    creditors = sorted((-value, key) for key, value in units.items() if value > 0)
    i = j = 0
    while i < len(debtors) and j < len(creditors):
        payer, recipient = debtors[i][1], creditors[j][1]
        amount = min(-units[payer], units[recipient])
        yield payer, recipient, amount / 100
        units[payer] += amount
        units[recipient] -= amount
        if not units[payer]:
            i += 1
        if not units[recipient]:
            j += 1


def reconcile_refunds(items, *fields, id_key="id"):
    """Distribute partial credits over remaining cents, so a full refund nets to zero."""
    groups = {}
    for item in items:
        if item.get("refund_of"):
            groups.setdefault(item["refund_of"], []).append(item)
    if not groups:
        return
    originals = {item[id_key]: item for item in items if item.get(id_key) in groups}
    for original_id, refunds in groups.items():
        if original_id not in originals:
            continue
        for field in fields:
            remaining = {k: cents(v) for k, v in originals[original_id][field].items()}
            for item in sorted(refunds, key=lambda item: item[id_key]):
                credit = -sum(cents(v) for v in item[field].values())
                if credit <= 0 or credit > sum(remaining.values()):
                    continue
                distribution = _divide(credit, remaining)
                item[field] = {k: -v / 100 for k, v in distribution.items()}
                for key, value in distribution.items():
                    remaining[key] -= value


def category_amounts(entries, member=None):
    """Allocate the same locked cents across categories, members and successive partial refunds."""
    totals, outstanding = {}, {}
    for entry in entries:
        if entry.get("stage") == "estimate" or entry["entry_type"] == "settlement":
            continue
        categories, owed = entry["category_base"], entry["owed_base"]
        # A payment awaiting allocation is part of book spending, but nobody's
        # personal cost yet. The payer's cash outflow is reported separately.
        if not member:
            totals[entry["id"]] = categories
        elif not entry["allocation_pending"] and owed.get(member):
            totals[entry["id"]] = {next(iter(categories)): owed[member]}
        else:
            totals[entry["id"]] = {}
        if entry["refund_of"] or len(categories) == 1 or entry["allocation_pending"]:
            continue

        # The original payment fixes both margins. Draw from remaining category
        # cents so independent rounding cannot overcharge the last participant.
        available = {key: cents(value) for key, value in categories.items()}
        shares = {}
        for key in sorted(owed):
            if not owed[key]:
                continue
            shares[key] = _divide(cents(owed[key]), available)
            for name, value in shares[key].items():
                available[name] -= value
        if member:
            totals[entry["id"]] = {k: v / 100 for k, v in shares.get(member, {}).items() if v}
        if entry["refunded"]:
            outstanding[entry["id"]] = shares

    if outstanding:
        credits = (e for e in entries if e["refund_of"] in outstanding)
        for credit in sorted(credits, key=lambda e: e["id"]):
            rows = outstanding[credit["refund_of"]]
            distribution = {}
            for person, value in credit["owed_base"].items():
                if not value or (member and person != member):
                    continue
                remaining = rows[person]
                for name, part in _divide(cents(value), remaining).items():
                    remaining[name] += part
                    distribution[name] = distribution.get(name, 0) + part
            totals[credit["id"]] = {k: v / 100 for k, v in distribution.items() if v}
    return totals
