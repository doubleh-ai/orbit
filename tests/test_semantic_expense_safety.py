"""The model proposes values. Only this turn can authorize a draft and its reminder."""

import json
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from server import db
from test_chat_delegation import send
from test_orbit_api import app, owner  # noqa: F401
from test_semantic_delegation import records, schedule, work  # noqa: F401
from test_workspace_tools import gateway


REQUEST = "刚才打车花了七百六十泰铢，先存个草稿，明早八点叫我给酒店打个电话。"
DRAFT = {"kind": "expense", "amount": 760, "currency": "THB", "title": "打车费"}


def combined(day):
    return {**DRAFT, "remind_at": f"{day} 08:00", "reminder_title": "给酒店打个电话"}


@pytest.mark.parametrize("case", [
    "clock-as-price", "wrong-currency", "imagined-reminder", "wrong-time",
    "dropped-reminder", "wrong-task", "invented-split", "veto", "conditional", "wrong-title",
    "invented-proof", "headcount-as-price", "cancel-without-reference", "wrong-payer", "private-title",
    "partial-price", "negative", "zh-payer", "wrong-instruction", "wrong-name-source",
])
def test_reject_unsubstantiated_draft(owner, work, monkeypatch, case):
    args, day = work
    text, plan = {
        "clock-as-price": (REQUEST, {**combined(day), "amount": 8}),
        "wrong-currency": (REQUEST, {**combined(day), "currency": "CNY"}),
        "imagined-reminder": ("打车七百六十泰铢先存草稿。", combined(day)),
        "wrong-time": (REQUEST, {**combined(day), "remind_at": f"{day} 20:00"}),
        "dropped-reminder": (REQUEST, DRAFT),
        "wrong-task": (REQUEST, {**schedule(day), "title": "给酒店打个电话"}),
        "invented-split": (REQUEST, {**combined(day), "headcount": 2}),
        "veto": ("打车七百六十泰铢，先别存草稿。", DRAFT),
        "conditional": ("打车七百六十泰铢，等我确认后才存草稿。", DRAFT),
        "wrong-title": (REQUEST, {**combined(day), "reminder_title": "联系银行"}),
        "invented-proof": (REQUEST, {**combined(day), "price_quote": "760 THB"}),
        "headcount-as-price": ("我们三人平摊车费，先存草稿。", {**DRAFT, "amount": 3, "headcount": 3}),
        "cancel-without-reference": ("取消这笔草稿。", {"kind": "expense_cancel"}),
        "wrong-payer": ("Alex paid 760 baht for a taxi. Save a draft.", DRAFT),
        "zh-payer": ("小周垫的车费 760 泰铢，存草稿。", DRAFT),
        "private-title": (REQUEST, {**combined(day), "title": "打车费用 给酒店打个电话"}),
        "partial-price": ("车费 7 60 泰铢，暂存草稿。", {**DRAFT, "amount": 60, "price_quote": "60 泰铢"}),
        "negative": ("车费负 760 泰铢，先存草稿。", DRAFT),
        "wrong-instruction": ("车费 760 泰铢，明早提醒我叫车。", {**schedule(day), "title": "叫车"}),
        "wrong-name-source": ("打车 760 泰铢，两人平摊，先存草稿。明早八点提醒我联系小王。",
                              {**combined(day), "reminder_title": "联系小王", "headcount": 2, "participant_names": ["小王"]}),
    }[case]
    calls = gateway(monkeypatch, lambda *_: plan)
    before = records()
    reply = send(owner, text, **args)
    assert len(calls) == 1 and reply["meta"]["delegation"] == "clarify"
    assert not reply["action_results"] and records() == before


def pending():
    with db.get_db() as conn:
        row, = conn.execute("SELECT * FROM assistant_followups WHERE kind='expense' AND status='waiting'")
        return {"id": row["id"], "version": row["version"]}, json.loads(row["payload"])


def test_english_price_correction_keeps_split_and_reminder(owner, work, monkeypatch):
    args, day = work
    plans = iter([
        {**combined(day), "title": "Taxi", "price_quote": "760 baht", "headcount": 2,
         "split_quote": "split two ways", "reminder_title": "call the hotel", "time_quote": "tomorrow at 8 am"},
        {"kind": "expense_edit", "amount": 128.36, "currency": "CNY", "price_quote": "128.36 CNY"},
        {"kind": "expense_cancel"},
    ])
    gateway(monkeypatch, lambda *_: next(plans))
    first = send(owner, "Taxi cost 760 baht, save a draft, split two ways. "
                        "Remind me tomorrow at 8 am to call the hotel.", **args)
    ref, draft = pending()
    assert draft["headcount"] == 2
    reply = send(owner, "Correction: make that 128.36 CNY, same split.",
                 **args, expense_ref=ref, reply_to_id=first["id"])
    new_ref, revised = pending()
    assert new_ref == {"id": ref["id"], "version": 2}
    assert (revised["amount"], revised["currency"]) == (128.36, "CNY")
    assert revised["headcount"] == 2 and revised["reminder"] == draft["reminder"]
    cancel = send(owner, "Cancel the taxi draft, keep the call reminder.",
                  **args, expense_ref=new_ref, reply_to_id=reply["id"])
    assert cancel["meta"]["delegation"] == "expense_cancel"


def test_only_corrected_price_supplies_evidence(owner, work, monkeypatch):
    args, day = work
    plans = iter([
        combined(day),
        {"kind": "expense_edit", "amount": 760, "currency": "THB", "price_quote": "760 泰铢"},
        {"kind": "expense_edit", "amount": 790, "currency": "THB", "price_quote": "七百九十泰铢"},
    ])
    gateway(monkeypatch, lambda *_: next(plans))
    first = send(owner, REQUEST, **args)
    ref, draft = pending()
    correction = "这笔车费不是 760 泰铢，改成七百九十泰铢。"
    before = records()
    wrong = send(owner, correction, **args, expense_ref=ref, reply_to_id=first["id"])
    assert wrong["meta"]["delegation"] == "clarify" and records() == before
    send(owner, correction, **args, expense_ref=ref, reply_to_id=first["id"])
    new_ref, revised = pending()
    assert new_ref == {"id": ref["id"], "version": 2}
    assert (revised["amount"], revised["currency"]) == (790, "THB")
    assert revised["reminder"] == draft["reminder"]


def test_expense_changes_only_the_requested_fields(owner, work, monkeypatch):
    args, day = work
    plans = iter([
        {**combined(day), "price_quote": "七百六十泰铢", "time_quote": "明早八点"},
        {"kind": "expense_edit", "headcount": 2, "delay_minutes": 90,
         "split_quote": "我跟同伴平摊", "time_quote": "晚一个半小时"},
        {"kind": "expense_edit", "reminder_time": "10:30", "time_quote": "十点半"},
        {"kind": "expense_edit", "amount": 790, "currency": "THB", "price_quote": "790 泰铢"},
        {"kind": "expense_cancel"},
    ])
    calls = gateway(monkeypatch, lambda *_: next(plans))
    before = records()
    for version, (message, amount, clock) in enumerate([
        (REQUEST, 760, "08:00"),
        ("车钱我跟同伴平摊，电话晚一个半小时再打", 760, "09:30"),
        ("改到十点半打，钱别动", 760, "10:30"),
        ("车费其实是 790 泰铢，电话时间保持不变", 790, "10:30"),
    ], 1):
        reply = send(owner, message, **args)
        assert not reply["action_results"]
        ref, draft = pending()
        assert (ref["version"], draft["amount"], draft["currency"]) == (version, amount, "THB")
        if version > 1:
            assert draft["headcount"] == 2
        when = datetime.fromtimestamp(draft["reminder"][1], ZoneInfo(calls[-1]["timezone"]))
        assert when.strftime("%Y-%m-%d %H:%M") == f"{day} {clock}"
        args = {**args, "expense_ref": ref, "reply_to_id": reply["id"]}
    reminders = records()["triage_items"]
    reply = send(owner, "把这笔车费草稿取消，打电话的提醒留着", **args)
    assert len(calls) == 5 and reply["meta"]["delegation"] == "expense_cancel"
    after = records()
    assert after["triage_items"] == reminders
    with db.get_db() as conn:
        assert not conn.execute("SELECT 1 FROM assistant_followups WHERE kind='expense' AND status='waiting'").fetchone()
    for table in ("ledger_entries", "trip_expenses", "tasks", "schedule_blocks"):
        assert after[table] == before[table]


@pytest.mark.parametrize("text,fields", [
    ("电话推迟90分钟。", {"delay_minutes": 90, "amount": 90}),
    ("改到十点半打，钱别动。", {"reminder_time": "10:30", "currency": "JPY"}),
    ("车费我和旅伴分摊，电话推迟半小时。", {"headcount": 2}),
    ("我俩平分，电话提前半小时。", {"headcount": 2, "delay_minutes": 30}),
    ("三个人均摊。", {"headcount": 2}),
    ("打电话晚一个半小时。", {"delay_minutes": 30}),
    ("取消这笔费用草稿和提醒。", {"kind": "expense_cancel"}),
    ("等我同意再取消车费草稿。", {"kind": "expense_cancel"}),
    ("改到十点半打。", {"kind": "expense_cancel"}),
])
def test_edit_or_cancel_must_not_trigger_unrequested_writes(owner, work, monkeypatch, text, fields):
    args, day = work
    plans = iter([combined(day), {"kind": "expense_edit", **fields}])
    gateway(monkeypatch, lambda *_: next(plans))
    first = send(owner, REQUEST, **args)
    ref, _ = pending()
    before = records()
    reply = send(owner, text, **args, expense_ref=ref, reply_to_id=first["id"])
    assert reply["meta"]["delegation"] == "clarify"
    assert not reply["action_results"] and records() == before
