"""Navi keeps calendar instructions in scope and Google results out of message history."""

import pytest

from test_chat_delegation import gear, send
from test_orbit_api import app, owner  # noqa: F401
from test_semantic_delegation import records, schedule, work  # noqa: F401
from test_workspace_tools import gateway


@pytest.mark.parametrize("quote,guard,title", [
    ("帮我记个核对交接单，明早留半小时", "如果撞会就往后找，别动已有的日程", "核对交接单"),
    ("Could you create an Outline task and set aside 30 minutes tomorrow morning?", "Slide if busy", "Outline"),
])
def test_polite_or_constrained_request_only_offers_a_review(owner, work, monkeypatch, quote, guard, title):
    args, day = work
    spec = dict(schedule(day), title=title, request_quote=quote, availability_quote=guard)
    calls = gateway(monkeypatch, lambda *_: spec)
    before = records()
    reply = send(owner, f"{quote} · {guard}", **args)
    assert len(calls) == 1
    assert [r["status"] for r in reply["action_results"]] == ["queued", "queued"]
    assert [s["title"] for s in reply["action"]["steps"]] == [title, title]
    assert records() == before
    gear(owner, "shadow")
    reply = send(owner, f"{quote} · {guard}", **args)
    assert {r["status"] for r in reply["action_results"]} == {"observed"}
    assert records() == before


@pytest.mark.parametrize("constraint,extra,forged", [
    ("别动其他安排", "先别执行", False),
    ("如果撞会就延后", "不要创建任务", False),
    ("别动其他安排", "如果主管批了再排", False),
    ("如果撞会就延后", "", True),
    ("先别执行", "", False),
    ("不要排", "", False),
    ("if busy do not execute", "", False),
    ("如果撞会就延后", "东京时间", False),
])
def test_constraint_cannot_swallow_a_veto_or_use_invented_evidence(owner, work, monkeypatch, constraint, extra, forged):
    args, day = work
    quote = "明早给核对交接单排半小时"
    gateway(monkeypatch, lambda *_: dict(schedule(day), request_quote=quote + ("!" if forged else ""),
                                         availability_quote=constraint))
    before = records()
    reply = send(owner, f"{quote}，{constraint}。{extra}", **args)
    assert not reply["action_results"] and records() == before


@pytest.mark.parametrize("prompt,details", [
    ("2035-01-09 Google 有什么会议？", True),
    ("Show my Google Calendar for 2035-01-09", True),
    ("谷歌日历 2035-01-09 的忙闲", False),
])
def test_google_day_offers_reader_without_fetching_or_storing_results(owner, work, prompt, details):
    args, _ = work
    before = records()
    msg = send(owner, prompt, **args)
    assert msg["meta"]["private_query"] and msg["meta"]["google_day"] == {
        "day": "2035-01-09", "zone": owner.get("/api/state").json()["user"]["home_timezone"], "details": details}
    assert not msg["action_results"] and records() == before
    assert "没有会议" not in msg["content"]["zh"] and "No meetings" not in msg["content"]["en"]


@pytest.mark.parametrize("source,day_value,expect_card", [
    ("Google", "2035-01-09", True), ("Orbit", "2035-01-09", False),
    ("Google", "2035-01-10", False), ("Google", "2035-02-29", False),
])
def test_calendar_reader_is_bound_to_source_day_and_busy_scope(owner, work, monkeypatch, source, day_value, expect_card):
    args, _ = work
    calls = gateway(monkeypatch, lambda *_: {"kind": "google_day", "date": day_value, "details": True})
    msg = send(owner, f"{source} 2035-01-09 看下忙闲", **args)
    assert len(calls) == 1
    assert bool(msg["meta"].get("google_day")) is expect_card
    if expect_card:
        assert msg["meta"]["google_day"]["details"] is False
    assert not msg["action_results"]
