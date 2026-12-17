"""A short follow-up resolves only against the selected unscheduled task."""

from uuid import uuid4

import pytest

from server import db, task_chain
from test_calendar_coverage import connect
from test_chat_delegation import send
from test_orbit_api import app, owner  # noqa: F401
from test_schedule_continuation import day_blocks, partial, phone, preview  # noqa: F401
from test_schedule_receipt import act, read, scope  # noqa: F401
from test_task_chain import blocks, tasks
from test_workspace_tools import gateway


def follow(owner, scope, text, parent=None):
    args = {**scope[0], "request_id": uuid4().hex}
    if parent:
        args["reply_to_id"] = parent["id"]
    return send(owner, text, **args)


@pytest.mark.parametrize("values", [
    {"duration": True}, {"duration": 4}, {"duration": 481}, {"task_id": 8},
    {"title": "other"}, {"date": "2035-01-01", "earliest": "13:00"},
    {"shift": True}, {"date": "2035-01-01", "earliest": "13:00", "latest": "13:30",
                      "flexible": False, "shift": True},
])
def test_malformed_retry_is_never_a_new_task(values):
    assert task_chain.from_intent({"kind": "schedule_retry", **values}, "2035-01-01") == {}


def test_check_then_continue_keeps_task_and_sends_no_history(owner, scope, partial, monkeypatch):
    original, tid, _ = partial
    day = scope[1]
    before = day_blocks(day)
    calls = gateway(monkeypatch, lambda _, n: {"kind": "schedule_check"} if n == 1 else
                    {"kind": "schedule_retry", "duration": 20})
    question = follow(owner, scope, "先别排，只是想知道还差多少分钟。", original)
    assert "还差 10 分钟" in question["content"]["zh"] and "10:40–11:00" in question["content"]["en"]
    assert not question["action_results"] and day_blocks(day) == before
    assert question["meta"]["private_query"]
    child = follow(owner, scope, "那就只安排二十分钟吧，时间范围照旧。")
    preview(child, day, "10:40", "11:00")
    assert day_blocks(day) == before and len(calls) == 2
    for payload in calls:
        assert set(payload) == {"cabin", "local_time", "request", "timezone", "unscheduled_task_reference",
                                "pending_expense_reference"}
        assert payload["unscheduled_task_reference"] is True and "复核合同" not in str(payload)
    act(owner, child).raise_for_status()
    assert blocks(tid) == [("10:40", "11:00")] and tasks(owner, "复核合同") == [tid]
    parent = read(owner, original)
    assert "已另行安排" in parent["content"]["zh"] and "未排入" not in parent["content"]["zh"]
    act(owner, child, "dismiss").raise_for_status()
    assert day_blocks(day) == before and read(owner, original)["content"] == original["content"]
    stale = follow(owner, scope, "那现在再排一下。", question)
    assert not stale["action_results"] and not blocks(tid) and "unscheduled_task_reference" not in calls[-1]


def test_unchecked_busy_is_not_zero_available_minutes(owner, scope, partial, monkeypatch):
    original, tid, _ = partial
    connect(owner)
    gateway(monkeypatch, lambda *_: {"kind": "schedule_check"})
    result = follow(owner, scope, "How much time is available?", original)
    assert "unverified" in result["content"]["en"] and not result["action_results"] and not blocks(tid)


def test_retry_new_time_and_veto(owner, scope, partial, monkeypatch):
    original, tid, _ = partial
    day = scope[1]
    gateway(monkeypatch, lambda *_: {"kind": "schedule_retry", "date": day, "earliest": "14:00",
                                    "latest": "14:30", "flexible": False, "shift": False})
    held = follow(owner, scope, "先别排，等我确认。", original)
    assert not held["action_results"] and not blocks(tid)
    child = follow(owner, scope, "改到明天下午两点，时长不变。", original)
    preview(child, day, "14:00", "14:30")
    act(owner, child).raise_for_status()
    assert blocks(tid) == [("14:00", "14:30")] and tasks(owner, "复核合同") == [tid]


def test_receipt_changed_during_inference_cannot_retarget(owner, scope, partial, monkeypatch):
    original, tid, _ = partial

    def race(*_):
        with db.get_db() as conn:
            conn.execute("UPDATE agent_messages SET action_json=json_set(action_json,'$.retry_version',2) WHERE id=?",
                         (original["id"],))
        return {"kind": "schedule_edit", "duration": 20}

    gateway(monkeypatch, race)
    result = follow(owner, scope, "改成二十分钟吧。", original)
    assert not result["action_results"] and not blocks(tid)
