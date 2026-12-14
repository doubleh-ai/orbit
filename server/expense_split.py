"""Shared, cent-accurate allocations for linked travel expenses and ledger entries."""

import json
import math
from decimal import Decimal

from .debt import cents


def participants(row, people, payer):
    """Read legacy rows defensively and resolve implicit equal/reimbursement groups."""
    try:
        raw = row.get("beneficiaries")
        if raw is None:
            raw = json.loads(row.get("beneficiaries_json") or "[]")
    except (TypeError, ValueError):
        raw = []
    selected = list(dict.fromkeys(k for k in raw if isinstance(k, str) and k in people)) if isinstance(raw, list) else []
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
            weights = {k: v for k, v in parts.items() if k in people and type(v) in (int, float)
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
    units = {k: max(1, int(Decimal(str(weights.get(k, 1))) * 10000)) for k in targets}
    return {k: v / 100 for k, v in _divide(cents(amount), units).items()}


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
