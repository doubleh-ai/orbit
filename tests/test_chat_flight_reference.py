"""Exercise scoped flight lookups through the same send endpoint used by Navi."""
import json

import pytest

from server import agent_brain, app as app_mod, delegation, llm
from test_chat_flight_status import _send
from test_chat_trip_progress import _flight
from test_v0171_coop_fixes import _setup


@pytest.fixture
def session(tmp_path, monkeypatch):
    user, _, pid = _setup(tmp_path, monkeypatch)
    monkeypatch.setattr(app_mod, "_today", lambda user: "2031-04-01")
    monkeypatch.setattr(llm, "_live_config", lambda *_: None)
    searches = []

    def lookup(db, uid, agent, number, day, **kwargs):
        searches.append((number, day.isoformat()))

    monkeypatch.setattr(llm, "try_live_flight_status", lookup)
    return user, pid, searches


@pytest.mark.parametrize(("message", "codes"), [
    ("Check the status of flight NH1 on 2031-04-10", {"NH1"}),
    ("Is MM 578 on time? Departure at 13:20, boarding in 20 minutes.", {"MM578"}),
    ("Flight IN 20 on 2031-04-10", {"IN20"}),
    ("in 20 minutes, by 30 May, on 2031-04-10, at 19:40", set()),
    ("on 2031-04-10, NH-1, PNR: AB123", {"NH1"}),
    ("航班 ＭＭ５７８，订单号 AB123", {"MM578"}),
    ("Flight 9C 1234. Booking ref: QA123. Ticket number AB112.", {"9C1234"}),
    ("My flight has been delayed by 10 minutes, are we on time?", set()),
])
def test_numbers_do_not_turn_ordinary_words_into_public_queries(message, codes):
    assert agent_brain.flight_numbers(message) == codes


@pytest.mark.parametrize("answer", ["MM578 2031-04-10", "MM 578，4月10日", "2031年4月10日，MM578",
                                   "2031 年 4 月 10 日，MM578", "MM578 4　月 10 号",
                                   "MM-578 on 2031-04-10", "ＭＭ５７８，２０３１－０４－１０",
                                   "MM578 2031/4/10", "2031.4.10 MM578"])
def test_combined_answer_fills_the_slots_navi_asked_for(session, answer):
    user, _, calls = session
    first = _send(user, "帮忙查一下航班状态", single_agent=True)
    assert not calls and "航班号" in first["content"]["zh"]
    _send(user, answer, reply_to_id=first["id"], single_agent=True)
    assert calls == [("MM578", "2031-04-10")]


def test_flight_date_in_natural_question_and_followup_with_spaces(session):
    user, _, calls = session
    first = _send(user, "4 月 17 日的 PF747 航班有延误吗？", single_agent=True)
    _send(user, "改到 4 月 18 日呢", reply_to_id=first["id"], single_agent=True)
    assert calls == [("PF747", "2031-04-17"), ("PF747", "2031-04-18")]


@pytest.mark.parametrize("personal", ["生日 1990 年 4 月 10 日", "出生日期1990年4月10日", "DOB: 1990/04/10"])
def test_private_dates_do_not_supply_a_departure_day(personal):
    assert not agent_brain.flight_dates(f"{personal}，查下 MM578 航班")
    assert agent_brain.flight_dates(f"{personal}，查下 4 月 17 日的 MM578") == ["4 月 17 日"]


def test_number_only_completes_an_already_known_date(session):
    user, _, calls = session
    first = _send(user, "2031-04-10 的航班有延误吗？")
    assert not calls
    _send(user, "NH1", reply_to_id=first["id"])
    assert calls == [("NH1", "2031-04-10")]


def test_pinned_reply_does_not_follow_a_newer_chat_or_inherit_its_permission(session):
    user, _, calls = session
    first = _send(user, "查一下 MM578 2031-04-10 航班动态，别联网", single_agent=True)
    second = _send(user, "现在可以联网了，查一下 NH12 2031-04-11 航班状态", single_agent=True)
    assert calls == [("NH12", "2031-04-11")]
    local = _send(user, "再查一下", reply_to_id=first["id"], single_agent=True, web_search=True)
    assert "MM578 2031-04-10" in local["content"]["zh"] and "离线" in local["content"]["zh"]
    assert len(calls) == 1
    _send(user, "查一下", reply_to_id=second["id"], single_agent=True, web_search=True)
    assert calls[1:] == [("NH12", "2031-04-11")]
    _send(user, "再查一下", reply_to_id=None, single_agent=True, web_search=True)
    for stale in (None, second["id"] + 99999):
        _send(user, "NH1 2031-04-10", reply_to_id=stale, single_agent=True)
    assert len(calls) == 2


def test_invalid_replacement_date_never_falls_back_to_the_previous_flight(session):
    user, _, calls = session
    _send(user, "查一下 MM578 2031-04-10 航班动态")
    for msg in ("MM578 2031年2月31日", "再查一下", "查下 MM578 2031-04-10 或 2031-04-11 航班动态"):
        answer = _send(user, msg)
        assert "出发地当地日期" in answer["content"]["zh"]
    assert len(calls) == 1


def test_single_digit_flight_uses_the_visible_itinerary_and_stays_private(session):
    user, pid, calls = session
    _flight(user, pid, "mayademo", "NH1", "08:00", "12:00")
    answer = _send(user, "Is my flight on 2031-04-10 delayed?", single_agent=True, project_id=pid)
    assert "Orbit itinerary plan" in answer["content"]["en"]
    assert calls == [("NH1", "2031-04-10")]


def test_explicit_id_and_day_are_still_scoped_by_opt_out(session):
    user, _, calls = session
    _send(user, "别联网，查下我的航班动态")
    reply = _send(user, "NH1 2031-04-10", web_search=True)
    assert "离线处理" in reply["content"]["zh"] and not calls


def test_supplying_an_itinerary_edit_is_not_a_lookup(session):
    user, _, calls = session
    _send(user, "MM578 2031-04-10 航班有延误吗？")
    assert len(calls) == 1
    for text in ("把 MM578 2031-04-12 记到日程里", "2031-04-10 NH1 hotel ticket", "帮我查一下明天的天气"):
        assert not agent_brain.flight_status_requested(text, has_context=True)


def _classifier(monkeypatch, *answers):
    incoming = iter(answers)
    turns = []
    monkeypatch.setattr(llm, "_live_config", lambda *_: ({}, "test"))

    def route(cfg, model, system, payload, *args, **kwargs):
        assert system == delegation._INSTRUCTIONS and kwargs["web_search"] is False
        turns.append(json.loads(payload))
        return json.dumps(next(incoming)), None

    monkeypatch.setattr(llm, "_chat_completion", route)
    monkeypatch.setattr(llm, "try_live_plan", lambda *a, **kw: pytest.fail("unguarded generic tool"))
    return turns


def test_colloquial_flight_intent_routes_through_the_public_field_allowlist(session, monkeypatch):
    user, _, calls = session
    status = {"kind": "flight_status", "previous": False, "offline": False}
    again = {**status, "previous": True}
    inputs = _classifier(monkeypatch, status, again, {**again, "offline": True}, again, again)
    first = _send(user, "NH1 2031-04-10，轮子挨地了没？", single_agent=True, reply_to_id=None)
    assert calls == [("NH1", "2031-04-10")]
    assert not inputs[-1].get("flight_reference")
    _send(user, "刚那架还在天上不？", single_agent=True, reply_to_id=first["id"])
    assert inputs[-1]["flight_reference"] and "NH1" not in str(inputs[-1])
    assert calls == [("NH1", "2031-04-10")] * 2
    private = _send(user, "只看手边的资料，看到哪了？", single_agent=True, reply_to_id=first["id"])
    assert "离线处理" in private["content"]["zh"]
    _send(user, "有新动静了么？", single_agent=True, reply_to_id=private["id"], web_search=True)
    missing = _send(user, "刚那架还在天上不？", single_agent=True, reply_to_id=None)
    assert "重新提供" in missing["content"]["zh"] and len(calls) == 2


def test_flight_intent_cannot_invent_an_identifier_or_grant_search(session, monkeypatch):
    user, _, calls = session
    status = {"kind": "flight_status", "previous": False, "offline": False}
    for key in ("number", "date", "trip_id", "web_search", "action", "source_url"):
        assert delegation._parse(json.dumps({**status, key: "NH1"})) is None
    for key in ("previous", "offline"):
        assert delegation._parse(json.dumps({**status, key: "true"})) is None
        assert delegation._parse(json.dumps({k: v for k, v in status.items() if k != key})) is None
    _classifier(monkeypatch, status, status, status)
    _send(user, "NH1 2031-04-10，轮子挨地了没？", single_agent=True, web_search=False)
    _send(user, "NH1 2031-04-10，别联网，轮子挨地了没？", single_agent=True, web_search=True)
    _send(user, "这个什么情况", single_agent=True, reply_to_id=None)
    assert not calls


def test_ambiguous_flights_cannot_silently_switch_to_a_different_visible_booking(session):
    user, pid, calls = session
    _flight(user, pid, "mayademo", "NH1", "08:00", "12:00")
    first = _send(user, "查一下 MM578 和 NH12 的航班状态 2031-04-10", project_id=pid)
    _send(user, "再查一下", reply_to_id=first["id"], project_id=pid)
    assert not calls


@pytest.mark.parametrize("marker", ["我的PNR：", "订座号 ", "预订编号为", "Booking ID: ", "Reservation no. ", "PNR is "])
def test_private_identifiers_never_supply_the_public_flight_number(session, monkeypatch, marker):
    user, _, calls = session
    inputs = _classifier(monkeypatch, {"kind": "flight_status", "previous": False, "offline": False})
    msg = f"查一下 2031-04-10 航班状态，{marker}AB1234"
    answer = _send(user, msg, single_agent=True, reply_to_id=None)
    assert not calls and "航班号" in answer["content"]["zh"]
    assert "AB1234" not in inputs[0]["request"]
    assert agent_brain.flight_numbers(msg + " NH1") == {"NH1"}


@pytest.mark.parametrize("question", ["现在合作项目的状态如何？", "查查明天 PR-94 的状态", "查一下今天 G1234 晚点了吗？"])
def test_unrelated_question_overrides_legacy_guess(session, monkeypatch, question):
    user, _, calls = session
    prior = _send(user, "查下 NH1 2031-04-10 航班动态")
    _classifier(monkeypatch, {"kind": "other"})

    def private(*args, **kw):
        assert kw["web_search"] is False

    monkeypatch.setattr(llm, "try_live_plan", private)
    _send(user, question, single_agent=True, reply_to_id=prior["id"], web_search=True)
    assert calls == [("NH1", "2031-04-10")]


@pytest.mark.parametrize(("followup", "day"), [
    ("改查 4/11 的那班", "2031-04-11"), ("换到4月12那班呢？", "2031-04-12"),
    ("how about April 11?", "2031-04-11"), ("2031年4月15那趟呢？", "2031-04-15"),
    ("查查下周一那班", "2031-04-07"), ("try 11 Apr 2031", "2031-04-11"),
    ("next month", None), ("4/31 呢", None), ("下周那趟呢", None),
    ("换成明早那班呢？", "2031-04-02"), ("改查今晚的", "2031-04-01"), ("昨晚呢", "2031-03-31"),
    ("明日那班呢", "2031-04-02"), ("昨日的", "2031-03-31"), ("今日那趟", "2031-04-01"),
    ("last Tuesday", "2031-03-25"), ("last Monday", "2031-03-31"),
    ("上周一那趟呢", "2031-03-24"), ("上一星期五", "2031-03-28"),
    ("what about last Friday?", "2031-03-28"), ("tonight?", "2031-04-01"),
    ("4-15 那班", "2031-04-15"), ("04.16", "2031-04-16"), ("4-12 那班", None),
    ("what about 04.12?", None), ("02-31", None), ("12.25 or 12.26?", None),
])
def test_new_date_never_reverts_to_the_previous_one(session, monkeypatch, followup, day):
    user, _, calls = session
    prior = _send(user, "查下 NH1 2031-04-10 航班动态")
    _classifier(monkeypatch, {"kind": "flight_status", "previous": True, "offline": False})
    result = _send(user, followup, single_agent=True, reply_to_id=prior["id"])
    if day:
        assert calls[1:] == [("NH1", day)]
    else:
        assert not calls[1:] and "出发地当地日期" in result["content"]["zh"]


def test_uncertain_short_date_clears_old_lookup_until_date_is_supplied(session):
    user, _, calls = session
    first = _send(user, "查下 NH1 2031-04-10 航班动态")
    for msg in ("4-12", "再查一下"):
        first = _send(user, msg, reply_to_id=first["id"])
        assert "出发地当地日期" in first["content"]["zh"]
    assert calls == [("NH1", "2031-04-10")]
    _send(user, "4月12日", reply_to_id=first["id"])
    assert calls[-1] == ("NH1", "2031-04-12")


@pytest.mark.parametrize("text", [
    "NH-1 14:04-15:08", "NH1 delayed by 1.25 hours", "等 5-15 分钟", "订单号 04-12",
    "Please retry at 4.15 pm", "按 4.15 元补差价", "MM578 预计晚 15-20 分钟",
    "4.15 美元", "paid 5.15 GBP", "6.15 日元", "1.25 EUR",
])
def test_clock_duration_and_booking_number_are_not_service_dates(text):
    assert not agent_brain.flight_dates(text)


@pytest.mark.parametrize("text", ["明早帮我约时间", "4.15 元记个账", "last Friday's project summary",
                                 "show the calendar for tonight", "4-15", "04.12"])
def test_date_alone_does_not_grant_permission_to_search(text):
    assert not agent_brain.flight_status_requested(text)
    assert not agent_brain.unbound_lookup(text)
