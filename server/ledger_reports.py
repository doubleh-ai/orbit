"""Read-only, full-history statements. Store only the projection reviewed by the owner."""

import json
import re
import time
from collections import defaultdict
from typing import Annotated

from fastapi import Depends, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from . import expense_split
from .db import get_db
from .debt import cents
from .security import new_token, token_hash


class PreviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    member_key: str = Field(default="", max_length=128)
    public_names: dict[Annotated[str, Field(max_length=128)], Annotated[str, Field(max_length=32)]] = Field(
        default_factory=dict, max_length=100,
    )


class OwnerPreviewRequest(PreviewRequest):
    include_purchase_context: bool = False


class ShareRequest(PreviewRequest):
    preview_token: str = Field(default="", max_length=64)


class ReadRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    token: str = Field(max_length=128)


def _public_labels(participants, public_names):
    """Never use a login or a missing participant's internal key as a name."""
    accounts = {p["member_key"].casefold() for p in participants if not p["is_virtual"] or not p["id"]}
    if public_names.keys() - {p["member_key"] for p in participants}:
        raise HTTPException(409, "Report participants changed")
    names, used = {}, set()
    for pos, person in enumerate(participants, start=1):
        name = person["display_name"].strip()
        if not name or name.lstrip("@").casefold() in accounts:
            name = f"#{pos}"
        # The owner can supply a family nickname for this projection only.
        custom = public_names.get(person["member_key"], "").strip()
        if custom:
            if custom.lstrip("@").casefold() in accounts or not custom.isprintable():
                raise HTTPException(422, "Use a nickname different from an account handle")
            name = custom
        label = name
        suffix = 2
        while label.casefold() in used:
            label = f"{name} ({suffix})"
            suffix += 1
        names[person["member_key"]] = label
        used.add(label.casefold())

    aliases = defaultdict(set)
    for person in participants:
        key = person["member_key"]
        for alias in (key, person["display_name"], names[key]):
            if alias.strip().lstrip("@"):
                aliases[alias.strip().lstrip("@").casefold()].add(key)

    ascii_word = re.compile(r"[a-z0-9_]")
    patterns = []
    for alias in sorted(aliases, key=len, reverse=True):
        left = r"(?<![a-zA-Z0-9_])" if ascii_word.fullmatch(alias[0]) else ""
        right = r"(?![a-zA-Z0-9_])" if ascii_word.fullmatch(alias[-1]) else ""
        patterns.append(left + "@?" + re.escape(alias) + right)
    handles = re.compile("|".join(patterns), re.IGNORECASE) if patterns else None

    def title(text, visible=None):
        def replace(match):
            keys = aliases.get(match[0].lstrip("@").casefold(), set())
            if len(keys) != 1 or (visible is not None and keys - visible):
                return "…"
            return names[next(iter(keys))]

        return {lang: handles.sub(replace, text[lang]) if handles else text[lang] for lang in ("zh", "en")}

    return names, title


def _columns():
    return dict.fromkeys(("paid", "owed", "refunded", "refund_share", "settled_out", "settled_in", "pending"), 0)


def _amounts(row):
    net = (row["paid"] - row["pending"] - row["refunded"] - row["owed"]
           + row["refund_share"] + row["settled_out"] - row["settled_in"])
    return {**{k: v / 100 for k, v in row.items() if k != "pending" or v}, "net": net / 100}


def _statement(book, member_key, public_names, purchase_context=None):
    """Use the ledger's locked allocations and suggestions, never today's FX or a second split."""
    names, title = _public_labels(book["participants"], public_names)
    if member_key and member_key not in names:
        raise HTTPException(404, "ledger participant not found")
    people = {key: _columns() for key in names if not member_key or member_key == key}
    totals = _columns()
    currencies = defaultdict(_columns)
    categories = defaultdict(int)
    rows = []
    related = {member_key}
    member_categories = expense_split.category_amounts(book["entries"], member_key) if member_key else None
    for entry in book["entries"]:
        if entry["stage"] == "estimate":
            continue
        pending = entry["allocation_pending"]
        payer = entry["payer_key"]
        own_payment = payer in people
        owed, owed_base = entry["owed"], entry["owed_base"]
        if not own_payment and not (owed.get(member_key) or owed_base.get(member_key)):
            continue
        if member_key:
            related.add(payer)
            if own_payment:
                related.update(key for key, value in owed_base.items() if value)
        transfer = entry["entry_type"] == "settlement"
        refund = bool(entry["refund_of"]) or entry["amount"] < 0
        category = entry["category"]
        currency = currencies[entry["currency"]]
        amount, base = abs(entry["amount"]), abs(entry["amount_base"])
        if own_payment:
            field = "settled_out" if transfer else "refunded" if refund else "paid"
            currency[field] += cents(amount)
            people[payer][field] += cents(base)
            if pending:
                currency["pending"] += cents(amount)
                people[payer]["pending"] += cents(base)
        else:
            # A beneficiary sees their own charges, never the group's purchase price.
            amount, base = abs(owed[member_key]), abs(owed_base[member_key])
            if purchase_context is not None and not transfer and not refund and book["kind"] != "debt":
                purchase_context.append({"index": len(rows), "amount": abs(entry["amount"]), "count": len(owed)})

        if not transfer:
            totals_by_category = member_categories[entry["id"]] if member_key else entry["category_base"]
            for label, subtotal in totals_by_category.items():
                categories[label] += cents(subtotal)
        shares = []
        for key, value in owed.items():
            if key in people:
                field = "settled_in" if transfer else "refund_share" if refund else "owed"
                currency[field] += abs(cents(value))
                people[key][field] += abs(cents(owed_base[key]))
            elif not transfer and book["kind"] != "debt":
                continue
            # A direct repayment/advance needs the other party, even in a personal statement.
            share = {"name": names[key], "amount": abs(value), "amount_base": abs(owed_base[key])}
            if not member_key and not refund and not transfer and entry["split_mode"] == "shares" and key in entry["splits"]:
                share["weight"] = entry["splits"][key]
            shares.append(share)

        visible = ({payer, member_key, *(owed if transfer or book["kind"] == "debt" else ())}
                   if member_key else None)
        rows.append({
            "spent_date": entry["spent_date"], "title": title(entry["title"], visible),
            "entry_type": "refund" if refund else entry["entry_type"], "category": category,
            "currency": entry["currency"], "fx_rate_to_base": entry["fx_rate_to_base"],
            "amount": amount, "amount_base": base, "payer_name": names[payer], "shares": shares,
            "split_method": (entry["split_mode"] if entry["splits"] or entry["split_mode"] == "reimburse" else "equal")
            if not transfer and not pending else None,
            **({"allocation_pending": True} if pending else {}),
        })

    for person in people.values():
        for field, value in person.items():
            totals[field] += value
    days = [row["spent_date"] for row in rows if row["spent_date"]]
    settlements = [s for s in book["settlements"] if s["from_key"] in people or s["to_key"] in people]
    projected_settlements = [s for s in settlements
                             if not member_key or {s["from_key"], s["to_key"]} <= related]
    return {
        "name": title(book["name"], {member_key} if member_key else None),
        "kind": book["kind"], "base_currency": book["base_currency"],
        "scope": "member" if member_key else "summary", "member_name": names.get(member_key),
        "start_date": min(days, default=""), "end_date": max(days, default=""), "entry_count": len(rows),
        "totals": _amounts(totals),
        "people": [{"name": names[key], **_amounts(person)} for key, person in people.items()],
        "by_category": {cat: n / 100 for cat, n in categories.items()},
        "by_currency": {cur: _amounts(values) for cur, values in currencies.items()},
        "settlements_partial": len(projected_settlements) < len(settlements),
        "settlements": [
            {"from_name": names[s["from_key"]], "to_name": names[s["to_key"]], "amount_base": s["amount_base"]}
            for s in projected_settlements
        ],
        "entries": rows,
    }


def _preview(db, book, member_key, public_names, purchase_context=None):
    report = _statement(book, member_key, public_names, purchase_context)
    # Bind the reviewed output to this exact ledger and scope. The creation time
    # is assigned by the server, independently of the time spent reviewing.
    roster = [(p["member_key"], p["id"], p["user_id"]) for p in book["participants"]]
    if book["project_id"]:
        # Removed travelers may remain in the ledger for historical allocations.
        roster.extend(tuple(r) for r in db.execute(
            "SELECT user_id,joined_at FROM project_members WHERE project_id=? ORDER BY user_id", (book["project_id"],)
        ))
        roster.append(db.execute("SELECT companions_json FROM projects WHERE id=?", (book["project_id"],)).fetchone()[0])
    digest = token_hash(json.dumps([book["id"], member_key, roster, report], ensure_ascii=False, sort_keys=True))
    report["generated_at"] = int(time.time())
    return report, digest


def install(app, auth, need_ledger, ledger_summary, headers):
    Context = Annotated[dict, Depends(auth)]

    @app.get("/api/ledgers/{ledger_id}/report")
    def preview_ledger_report(ledger_id: int, ctx: Context, member_key: str = ""):
        return preview(ledger_id, ctx, member_key, {})

    @app.post("/api/ledgers/{ledger_id}/report/preview")
    def preview_named_report(ledger_id: int, body: OwnerPreviewRequest, ctx: Context):
        return preview(ledger_id, ctx, body.member_key, body.public_names, body.include_purchase_context)

    def preview(ledger_id, ctx, member_key, public_names, include_purchase_context=False):
        uid = ctx["user"]["id"]
        with get_db() as db:
            db.execute("BEGIN")
            row = need_ledger(db, ledger_id, uid)
            owner = row["owner_id"] == uid and row["access_role"] == "owner"
            if include_purchase_context and not owner:
                raise HTTPException(403, "ledger owner required")
            context = [] if member_key and include_purchase_context else None
            report, digest = _preview(db, ledger_summary(db, row, uid), member_key, public_names, context)
            share = db.execute(
                "SELECT shared_at FROM ledger_report_shares WHERE ledger_id=? AND member_key=? AND owner_id=?",
                (ledger_id, member_key, uid),
            ).fetchone() if owner else None
        payload = {"report": report, "can_share": owner, "preview_token": digest if owner else "",
                   "shared_at": share["shared_at"] if share else None}
        if context is not None:
            payload["purchase_context"] = context
        return JSONResponse(payload, headers=headers)

    @app.post("/api/ledgers/{ledger_id}/report/share", status_code=201)
    def share_ledger_report(ledger_id: int, body: ShareRequest, ctx: Context):
        uid = ctx["user"]["id"]
        with get_db() as db:
            db.execute("BEGIN IMMEDIATE")
            row = need_ledger(db, ledger_id, uid, owner_only=True)
            report, digest = _preview(db, ledger_summary(db, row, uid), body.member_key, body.public_names)
            if digest != body.preview_token:
                raise HTTPException(409, "The report changed. Review it again before sharing.")
            token = new_token()
            db.execute(
                """INSERT INTO ledger_report_shares(ledger_id,member_key,owner_id,token_hash,report_json,shared_at)
                   VALUES(?,?,?,?,?,?) ON CONFLICT(ledger_id,member_key) DO UPDATE SET
                   owner_id=excluded.owner_id, token_hash=excluded.token_hash,
                   report_json=excluded.report_json, shared_at=excluded.shared_at""",
                (ledger_id, body.member_key, uid, token_hash(token), json.dumps(report, ensure_ascii=False),
                 report["generated_at"]),
            )
        return JSONResponse({"token": token, "shared_at": report["generated_at"]}, status_code=201, headers=headers)

    @app.delete("/api/ledgers/{ledger_id}/report/share")
    def revoke_ledger_report(ledger_id: int, ctx: Context, member_key: str = ""):
        with get_db() as db:
            db.execute("BEGIN IMMEDIATE")
            need_ledger(db, ledger_id, ctx["user"]["id"], owner_only=True)
            db.execute("DELETE FROM ledger_report_shares WHERE ledger_id=? AND member_key=?", (ledger_id, member_key))
        return JSONResponse({"ok": True}, headers=headers)

    # Keep bearer tokens in the request body, out of access logs and referrers.
    @app.post("/api/public/ledger-report")
    def read_ledger_report(body: ReadRequest):
        with get_db() as db:
            share = db.execute(
                """SELECT s.report_json FROM ledger_report_shares s
                   JOIN ledgers l ON l.id=s.ledger_id AND l.owner_id=s.owner_id
                   JOIN users u ON u.id=s.owner_id AND u.is_active=1 WHERE s.token_hash=?""",
                (token_hash(body.token),),
            ).fetchone()
        if not share:
            raise HTTPException(404, "Shared report not found", headers=headers)
        return JSONResponse({"report": json.loads(share["report_json"])}, headers=headers)
