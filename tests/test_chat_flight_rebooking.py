"""A follow-up must use the current, authorized itinerary item even after a rebooking."""

from uuid import uuid4

import pytest

from server import db, llm
from test_chat_flight_status import _send
from test_chat_trip_progress import _flight
from test_v0171_coop_fixes import _setup


@pytest.fixture
def itinerary(tmp_path, monkeypatch):
    maya, jo, pid = _setup(tmp_path, monkeypatch)
    _flight(maya, pid, "jodemo", "MM578", "08:00", "12:00")
    with db.get_db() as conn:
        item = conn.execute("SELECT id FROM trip_items WHERE project_id=? AND code_badge='MM578'", (pid,)).fetchone()
    calls = []

    def lookup(_db, _uid, _agent, number, day, **_kwargs):
        calls.append((number, day.isoformat()))

    monkeypatch.setattr(llm, "_live_config", lambda *_: None)
    monkeypatch.setattr(llm, "try_live_flight_status", lookup)
    assert " 08:00+" in _send(jo, "查下 MM578 航班动态", single_agent=True)["content"]["zh"]
    assert calls == [("MM578", "2031-04-10")]
    return maya, jo, pid, item["id"], calls


def _change(actor, iid, **fields):
    response = actor.patch(f"/api/trips/items/{iid}", fields)
    assert response.status_code == 200, response.text


@pytest.mark.parametrize("badge,day", [("MU222", "2031-04-11"), ("MM578", "2031-04-11"), ("MU222", "2031-04-10")])
def test_followup_uses_exact_rebooked_item_not_matching_badge_or_day(itinerary, badge, day):
    maya, jo, pid, iid, calls = itinerary
    _change(maya, iid, date=day, badge=badge, start_time="23:50", end_time="03:00", day_offset=1,
            origin_tz="Asia/Shanghai", dest_tz="Asia/Tokyo")
    _flight(maya, pid, "jodemo", "MM578", "09:15", "12:00")
    _flight(maya, pid, "jodemo", badge, "15:00", "19:00", day_index=1 if day.endswith("10") else 2)
    answer = _send(jo, "再查一下", single_agent=True)["content"]["zh"]
    assert calls[1:] == [(badge, day)]
    assert f"{badge} {day}" in answer and f"{day} 23:50+08:00" in answer
    assert ("2031-04-11" if day.endswith("10") else "2031-04-12") + " 03:00+09:00" in answer
    assert "09:15" not in answer and "15:00" not in answer


def test_explicit_alternate_day_does_not_snap_back_on_next_followup(itinerary):
    maya, jo, _, iid, calls = itinerary
    _change(maya, iid, date="2031-04-11", badge="MU222")
    for question in ("4月12日呢", "再查一下"):
        answer = _send(jo, question)["content"]["zh"]
        assert "MU222 2031-04-12" in answer and "Orbit 行程计划" not in answer
    assert calls[1:] == [("MU222", "2031-04-12")] * 2
    _change(maya, iid, travelers=["mayademo"])
    assert "请重新提供航班号" in _send(jo, "再查一下")["content"]["zh"]
    assert len(calls) == 3


@pytest.mark.parametrize("changes", [{"badge": ""}, {"day_index": 0}, {"travelers": ["mayademo"]},
                                     {"badge": "G1234", "title": "高铁 上海虹桥 → 杭州东"}])
def test_unavailable_or_incomplete_leg_does_not_switch_to_another_flight(itinerary, changes):
    maya, jo, pid, iid, calls = itinerary
    _change(maya, iid, **changes)
    _flight(maya, pid, "jodemo", "MM578", "09:15", "12:00")
    for question in ("再查一下", "确认下航班状态"):
        answer = _send(jo, question, web_search=True)
        assert "请重新提供航班号" in answer["content"]["zh"] and "MM578" not in str(answer)
    assert len(calls) == 1


def test_number_explicitly_given_by_user_is_not_silently_replaced(itinerary):
    maya, jo, _, iid, calls = itinerary
    _change(maya, iid, date="2031-04-11", badge="MU222")
    answer = _send(jo, "查下 MM578 航班动态")["content"]["zh"]
    assert "请提供出发地当地日期" in answer and "MU222" not in answer and len(calls) == 1
    answer = _send(jo, "4月10日")["content"]["zh"]
    assert "MM578 2031-04-10" in answer and "Orbit 行程计划" not in answer
    assert calls[1:] == [("MM578", "2031-04-10")]


def test_rebooked_number_stays_offline_and_follows_the_same_leg_across_cabins(itinerary):
    maya, jo, pid, iid, calls = itinerary
    _send(jo, "再查一下，别联网", web_search=True)
    _change(maya, iid, badge="MU222", date="2031-04-12")
    _flight(maya, pid, "jodemo", "MU222", "16:00", "19:00", day_index=3)
    for text in ("查下 MU222 航班状态", "再查一下"):
        answer = _send(jo, text, cabin="trips", project_id=pid, web_search=True)["content"]["zh"]
        assert "MU222 2031-04-12" in answer and " 08:00+" in answer and "16:00" not in answer
        assert "离线处理" in answer
    assert len(calls) == 1


def test_explicitly_switching_trips_does_not_carry_over_another_itinerary(itinerary):
    _, jo, _, _, calls = itinerary
    other_trip = jo.post("/api/projects", {"name": "Second trip", "domain": "trip", "start_date": "2031-04-10",
                                          "end_date": "2031-04-12", "timezone": "Asia/Tokyo"}).json()["id"]
    _flight(jo, other_trip, "jodemo", "MM578", "16:00", "19:00")
    answer = _send(jo, "再查一下", cabin="trips", project_id=other_trip)["content"]["zh"]
    assert "请重新提供航班号" in answer and "MM578" not in answer and len(calls) == 1
    answer = _send(jo, "查 MM578 航班状态", cabin="trips", project_id=other_trip)["content"]["zh"]
    assert "16:00" in answer and " 08:00+" not in answer and len(calls) == 2


def test_rebooking_during_lookup_prevents_saving_outdated_schedule(itinerary, monkeypatch):
    maya, jo, _, iid, _ = itinerary

    def change(*_args, **_kwargs):
        _change(maya, iid, start_time="09:00")

    monkeypatch.setattr(llm, "try_live_flight_status", change)
    request_id = uuid4().hex
    response = jo.post("/api/chat/send", {"message": "再查一下", "cabin": "work", "request_id": request_id})
    assert response.status_code == 409 and "08:00" not in response.text
    assert jo.get("/api/chat/requests/" + request_id).json() == {"status": "missing"}
