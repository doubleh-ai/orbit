"""Execute a structured private draft and its linked reminder in the chat transaction."""

import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace
from zoneinfo import ZoneInfo

from fastapi import HTTPException

from . import followups, ledger, personal_requests


_INVALID = ("请核对费用金额、币种、分摊人数和提醒时间。本次没有改动。",
            "Check the amount, currency, split and reminder time. Nothing changed.")
_STALE = ("待记费用或提醒已变化。请在「今天」核对后再修改，本次没有改动。",
          "Review the current draft and reminder in Today. Nothing changed.")
_UNVERIFIED = ("未能核实保存结果，本次改动已撤回。", "Couldn't verify the saved result. Changes rolled back.")
_TIMES = {"remind_at", "reminder_time", "delay_minutes"}


class _Reject(Exception):
    """Return a private explanation after rolling back all steps of this intent."""


def _require(condition, reason=_INVALID):
    if not condition:
        raise _Reject(reason)


def _validated(spec):
    # Never treat model-provided IDs, payer names, posting flags or messages as authority.
    fields = {k: v for k, v in spec.items() if v is not None}
    editing = fields.get("kind") == "expense_edit"
    _require(editing or fields.get("kind") == "expense")
    _require(fields.keys() <= {"kind", "amount", "currency", "headcount", "participant_names",
                               "title", "reminder_title"} | _TIMES)
    if "amount" in fields:
        amount = fields["amount"]
        _require(type(amount) in (float, int) and 0 < amount < 100_000_000
                 and Decimal(str(amount)).as_tuple().exponent >= -2)
    if "currency" in fields:
        cur = fields["currency"]
        _require(isinstance(cur, str) and cur.upper() in ledger.SUPPORTED_CURRENCIES)
        fields["currency"] = cur.upper()
    if "participant_names" in fields:
        names = fields["participant_names"]
        _require(isinstance(names, list) and 1 <= len(names) <= 29 and all(
            isinstance(n, str) and n and n.strip() == n and len(n) <= 64 and n.isprintable() for n in names))
        fields.setdefault("headcount", len(names) + 1)
    if "headcount" in fields:
        n = fields["headcount"]
        _require(type(n) is int and 2 <= n <= 30)
    for key, limit in (("title", 60), ("reminder_title", 150)):
        if key in fields:
            value = fields[key]
            _require(isinstance(value, str) and value.strip() and len(value) <= limit and value.isprintable())
            fields[key] = value.strip()
    times = _TIMES.intersection(fields)
    _require(len(times) <= 1)
    if editing:
        _require(not {"title", "reminder_title"}.intersection(fields))
        _require(times or {"amount", "currency", "headcount"}.intersection(fields))
    else:
        _require("amount" in fields and "currency" in fields)
        _require(times <= {"remind_at"} and ("remind_at" in fields) == ("reminder_title" in fields))
    return fields


def _when(spec, now, original=None):
    try:
        if "delay_minutes" in spec:
            delay = spec["delay_minutes"]
            _require(original and type(delay) is int and 0 < abs(delay) <= 60 * 24 * 365)
            when = (original.astimezone(UTC) + timedelta(minutes=delay)).astimezone(now.tzinfo)
        else:
            raw = spec.get("remind_at") or spec.get("reminder_time")
            _require(isinstance(raw, str))
            if "reminder_time" in spec:
                _require(original)
                raw = f"{original:%Y-%m-%d} {raw}"
            raw = raw.replace("T", " ")
            when = datetime.strptime(raw, "%Y-%m-%d %H:%M").replace(tzinfo=now.tzinfo)
            _require(raw == when.strftime("%Y-%m-%d %H:%M"))
        _require(when.timestamp() > now.timestamp() and when.utcoffset() == when.replace(fold=1).utcoffset()
                 and when.astimezone(UTC).astimezone(when.tzinfo) == when)
        return when
    except (ValueError, OverflowError, OSError):
        raise _Reject(_INVALID) from None


def _linked_reminder(db, uid, channel, origin, reason):
    rows = db.execute(
        "SELECT id,title_zh,wake_at,payload_json FROM triage_items WHERE user_id=? AND kind='personal_reminder' "
        "AND status='snoozed' AND wake_at>unixepoch() AND json_extract(payload_json,'$.channel')=? "
        "AND json_extract(payload_json,'$.origin')=? LIMIT 2",
        (uid, channel, origin),
    ).fetchall()
    if reason:
        _require(len(rows) == 1, reason)
    return rows[0] if len(rows) == 1 else None


def link_reminder(db, user, channel, origin):
    """Snapshot a reminder created after the offline planner saved its draft in the same transaction."""
    row = _linked_reminder(db, user["id"], channel, origin, None)
    if row:
        db.execute(
            "UPDATE assistant_followups SET payload=json_set(payload,'$.reminder',json(?)) "
            "WHERE user_id=? AND kind='expense' AND status='waiting' AND version=1 AND scope=? AND origin=?",
            (json.dumps([row["id"], row["wake_at"], row["title_zh"]]), user["id"], channel, origin),
        )


def _save_reminder(db, user, channel, origin, spec, now, payload, gear):
    uid = user["id"]
    if spec["kind"] == "expense":
        title = spec["reminder_title"]
        when = _when(spec, now)
        request = personal_requests.Reminder(title, when)
        personal_requests.set_reminder(db, user, request, gear, channel=channel, origin=origin)
        expected_id = None
    else:
        row = _linked_reminder(db, uid, channel, origin, _STALE)
        expected_id, title = row["id"], row["title_zh"]
        _require(json.loads(row["payload_json"])["timezone"] == user["home_timezone"], _STALE)
        if saved := payload.get("reminder"):
            _require(saved == [expected_id, row["wake_at"], title], _STALE)
        original = datetime.fromtimestamp(row["wake_at"], now.tzinfo)
        when = _when(spec, now, original)
        _require(personal_requests.move_reminder(db, user, row, when), _STALE)
    current = _linked_reminder(db, uid, channel, origin, _UNVERIFIED)
    _require((not expected_id or current["id"] == expected_id)
             and current["wake_at"] == int(when.timestamp()) and current["title_zh"] == title, _UNVERIFIED)
    payload["reminder"] = [current["id"], current["wake_at"], title]
    return personal_requests.reminder_label(user, when)


def _save(db, user, turn, spec, origin, gear, channel, row=None, *, clear_names=False):
    uid = user["id"]
    now = datetime.now(ZoneInfo(user["home_timezone"]))
    _require(db.execute("SELECT 1 FROM agent_messages WHERE id=? AND user_id=? AND sender_kind='user'",
                        (origin, uid)).fetchone(), _STALE)
    editing = spec["kind"] == "expense_edit"
    if editing:
        _require(row, _STALE)
        payload = json.loads(row["payload"])
        payload["last_message_id"] = origin
        origin = row["origin"]
        # Re-evaluate write access and membership under the same lock used for the edit.
        current, _ = followups.expense_draft(db, user, turn, payload["date"], payload["label"],
                                             payload["amount"], payload["currency"])
        _require(current and all(current["books"].get(k) == v for k, v in payload["books"].items()), _STALE)
        _require(all(current["roster_versions"].get(k) == v
                     for k, v in payload.get("roster_versions", {}).items()), _STALE)
        _require(all(followups.current_expense_selection(db, payload, value)
                     for value in payload.get("selections", {})), _STALE)
        if "headcount" in spec or (payload.get("headcount") and "selections" not in payload):
            _require(followups.can_resize_split(payload), _STALE)
            if clear_names:
                payload.pop("participant_names", None)
            followups._split_size(db, payload, spec.get("headcount") or payload["headcount"],
                                  spec.get("participant_names"))
        if "currency" in spec or "amount" in spec:
            followups.update_expense_price(payload, spec.get("amount", payload["amount"]),
                                           spec.get("currency", payload["currency"]))
    else:
        payload, error = followups.expense_draft(db, user, turn, now.date().isoformat(),
                                                 spec.get("title", "费用 / Expense"), spec["amount"],
                                                 spec["currency"], count=spec.get("headcount"),
                                                 participant_names=spec.get("participant_names"))
        if error:
            raise _Reject((error["zh"], error["en"]))

    _require(followups.visible(db, uid, payload), _STALE)
    label = _save_reminder(db, user, channel, origin, spec, now, payload, gear) if _TIMES.intersection(spec) else None
    if editing:
        try:
            followups.revise_expense(db, row, payload)
        except HTTPException as exc:
            raise _Reject(_UNVERIFIED) from exc
        fid, version = row["id"], row["version"] + 1
    else:
        fid = followups.create(db, uid, origin, channel, "expense", "navi", payload)
        version = 1
    stored = db.execute(
        "SELECT payload FROM assistant_followups WHERE id=? AND user_id=? AND scope=? AND origin=? "
        "AND kind='expense' AND status='waiting' AND version=?", (fid, uid, channel, origin, version),
    ).fetchone()
    _require(stored and json.loads(stored["payload"]) == payload, _UNVERIFIED)
    if payload.get("headcount"):
        # Check both eligible choices and a deliberate no-match against the roster after writing.
        reviewed = json.loads(stored["payload"])
        followups._split_size(db, reviewed, payload["headcount"])
        _require(reviewed == payload, _UNVERIFIED)
    title = payload["title"]["zh"]
    zh = f"已{'更新' if editing else '保留'}待记费用「{title}」，未入账。"
    en = f"{'Updated' if editing else 'Saved'} a private draft for {title}. Not posted."
    if label:
        actual = _linked_reminder(db, uid, channel, origin, _UNVERIFIED)
        _require(payload["reminder"] == [actual["id"], actual["wake_at"], actual["title_zh"]], _UNVERIFIED)
        name = actual["title_zh"]
        zh += f"私人提醒「{name}」已{'改到' if editing else '设为'} {label}，仅应用内提醒。"
        en += f" Private in-app reminder {'moved to' if editing else 'set for'} {label}: {name}."
    return zh + payload["detail"]["zh"], en + " " + payload["detail"]["en"]


def edit_receipt(db, user, fid, version, fields):
    """A direct edit selects a single card. Its owner, scope and reminder come from storage."""
    row = db.execute(
        "SELECT * FROM assistant_followups WHERE id=? AND user_id=? AND kind='expense' "
        "AND status='waiting' AND version=?", (fid, user["id"], version),
    ).fetchone()
    if not row or not followups.visible(db, user["id"], p := json.loads(row["payload"])):
        raise HTTPException(409, "Review the current expense.")
    turn = SimpleNamespace(page={"ledger_id": p.get("ledger"), "project_id": p.get("project")},
                           domain="trip" if p.get("project") else "ledger")
    try:
        # Only a deliberate empty list in the form can turn a named split into a numeric one.
        clear_names = fields.get("participant_names") == []
        if clear_names:
            _require("headcount" in fields)
            del fields["participant_names"]
        if "remind_at" in fields:
            _require(p.get("reminder"), _STALE)
        spec = _validated({"kind": "expense_edit", **fields})
        _save(db, user, turn, spec, p.get("last_message_id", row["origin"]), None, row["scope"], row,
              clear_names=clear_names)
    except _Reject as exc:
        raise HTTPException(422 if exc.args[0] == _INVALID else 409, exc.args[0][1]) from None


def execute(db, user, body, turn, spec, origin, gear):
    """A failed draft or reminder must not leave its sibling behind."""
    if gear not in ("copilot", "autopilot") or body.temporary:
        return "未保存待记费用或提醒。", "No draft or reminder saved."
    db.execute("SAVEPOINT expense_intent")
    try:
        channel = followups.scope(body, turn)
        if spec == {"kind": "expense_cancel"}:
            # The model cannot select a ledger, expense ID, version or reminder.
            row = followups._pending_expense(db, user["id"], channel, body.expense_ref)
            _require(row, _STALE)
            before = _linked_reminder(db, user["id"], channel, row["origin"], None)
            decision = SimpleNamespace(choice="cancel", version=row["version"], message_id=origin)
            followups.decide(db, user, row["id"], decision, None)
            if before:
                after = _linked_reminder(db, user["id"], channel, row["origin"], None)
                _require(after == before, _UNVERIFIED)
                return "已取消待记费用，未入账。私人提醒已保留。", "Draft cancelled. Nothing posted. Private reminder kept."
            return "已取消待记费用，未入账。", "Draft cancelled. Nothing posted."
        spec = _validated(spec)
        row = (followups._pending_expense(db, user["id"], channel, body.expense_ref)
               if spec["kind"] == "expense_edit" else None)
        return _save(db, user, turn, spec, origin, gear, channel, row)
    except _Reject as exc:
        db.execute("ROLLBACK TO expense_intent")
        return exc.args[0]
    except Exception:
        db.execute("ROLLBACK TO expense_intent")
        raise
    finally:
        db.execute("RELEASE expense_intent")
