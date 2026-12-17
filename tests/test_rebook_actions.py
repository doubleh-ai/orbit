"""Actual routes and storage. Replace only the planner, never the write or read-back."""
import json

from server import agent_brain, db, llm
from test_companion_journey import (
    ARRIVAL, BETA, LATE_RETURN, SHANGHAI, TOKYO, approval, item, journey, leg, state, suggest,
)


def test_rebook_preview_and_undo_use_both_local_dates(journey):
    j = journey
    iid = leg(j, j.beta, BETA, "ZX101", "HND → CTS", "11:15", "12:50")
    before = item(state(j.beta), iid)
    card = suggest(j, j.beta, iid, "rebook-overnight", title="PVG → NRT", date=LATE_RETURN,
                   badge="ZX202", start_time="23:20", end_time="03:15", day_offset=1,
                   origin_tz=SHANGHAI, dest_tz=TOKYO)
    step = card["action"]["steps"][0]
    assert step["badge"] == "ZX202" and step["previous_badge"] == "ZX101"
    assert (step["date"], step["start"], step["origin_tz"]) == (LATE_RETURN, "23:20", SHANGHAI)
    assert (step["arrival_date"], step["end"], step["dest_tz"]) == ("2031-04-16", "03:15", TOKYO)
    assert item(state(j.beta), iid) == before
    assert j.second("POST", approval(card), body={"action": "approve"})["action_state"] == "applied"
    saved = state(j.beta, "2031-04-16")
    changed = item(saved, iid)
    assert (changed["date"], changed["badge"], changed["day_offset"]) == (LATE_RETURN, "ZX202", 1)
    assert (changed["origin_tz"], changed["dest_tz"], changed["duration_min"]) == (SHANGHAI, TOKYO, 175)
    assert [p["end_date"] for p in saved["projects"] if p["id"] == j.pid] == ["2031-04-16"]
    assert any(b.get("trip_item_id") == iid and b["badge"] == "ZX202" for b in saved["schedule"])
    assert not any(b.get("trip_item_id") == iid for b in state(j.beta)["schedule"])
    assert j.beta("POST", approval(card), body={"action": "dismiss"})["action_state"] == "undone"
    assert item(state(j.beta), iid) == before
    assert not any(b.get("trip_item_id") == iid for b in state(j.beta, "2031-04-16")["schedule"])


def test_arrival_only_change_has_complete_preview_and_restores(journey):
    j = journey
    iid = leg(j, j.beta, BETA, "ZX101", "HND → CTS", "20:00", "22:30")
    card = suggest(j, j.beta, iid, "rebook-arrival-only", end_time="01:10", arrival_date="2031-04-11")
    step = card["action"]["steps"][0]
    assert (step["date"], step["start"], step["end"], step["day_offset"]) == (ARRIVAL, "20:00", "01:10", 1)
    assert step["badge"] == "ZX101"
    j.beta("POST", approval(card), body={"action": "approve"})
    assert item(state(j.beta), iid)["duration_min"] == 310
    j.beta("POST", approval(card), body={"action": "dismiss"})
    assert item(state(j.beta), iid)["duration_min"] == 150


def test_bad_rebooking_is_never_partially_applied(journey):
    j = journey
    iid = leg(j, j.beta, BETA, "ZX101", "HND → CTS", "20:00", "22:30")
    before = item(state(j.beta), iid)
    problems = [
        {"end_time": "19:00"}, {"end_time": "25:10"}, {"day_offset": True}, {"day_offset": 4},
        {"origin_tz": "JST/Japan"}, {"badge": "DIRECT-AM"}, {"badge": "Z"*25},
        {"date": "2031-04-11", "day_index": 4}, {"arrival_date": "2031-04-13", "day_offset": 1},
        {"date": "2031-10-10"}, {"match_date": "2031-04-11"}, {"date": "2031-02-29"},
    ]
    with db.get_db() as conn:
        uid = conn.execute("SELECT id FROM users WHERE username=?", (BETA,)).fetchone()[0]
        for change in problems:
            act = {"type": "update_trip_item", "item_id": iid, "meta": "must not stick", **change}
            assert agent_brain.guard_action(conn, uid, act, j.pid) is None, change
        context = agent_brain.build_user_context(conn, uid, "zh", project_id=j.pid)
        flight = next(row for row in context["trip_items"] if row["id"] == iid)
        assert flight["origin_tz"] == TOKYO and flight["day_offset"] == 0
    assert item(state(j.beta), iid) == before


def test_navi_connection_uses_the_readers_live_buffer_after_rebooking_and_undo(journey):
    j = journey
    inbound = leg(j, j.beta, BETA, "ZX101", "PVG → NRT", "20:00", "23:05", origin=SHANGHAI)
    onward = leg(j, j.beta, BETA, "ZX303", "NRT → CTS", "02:40", "04:10", date="2031-04-11")
    j.beta("POST", j.trip + "/watches", 201, {"arrival_item_id": inbound, "connection_item_id": onward, "buffer_min": 50})

    def timing(actor):
        uid = state(actor)["user"]["id"]
        ctx = {}
        with db.get_db() as conn:
            llm._ground_trip_progress(conn, uid, j.pid, "trips", "navi", "router", ctx)
        return ctx["trip_progress"].get("connections", [])

    assert timing(j.owner) == []
    assert timing(j.beta)[0]["gap_after_buffer_min"] == 165
    card = suggest(j, j.beta, inbound, "navi-watch-check", badge="ZX202", start_time="23:20",
                   end_time="03:15", day_offset=1)
    j.second("POST", approval(card), body={"action": "approve"})
    transfer, = timing(j.beta)
    assert transfer["gap_after_buffer_min"] == -85 and transfer["state"] == "missed"
    assert transfer["arrival"] == "2031-04-11T03:15+09:00"
    assert transfer["ready"] == "2031-04-11T04:05+09:00"
    assert transfer["departure"] == "2031-04-11T02:40+09:00"
    assert timing(j.gamma) == []
    j.second("POST", approval(card), body={"action": "dismiss"})
    assert timing(j.beta)[0]["gap_after_buffer_min"] == 165
    j.owner("PATCH", f"/api/trips/items/{onward}", body={"travelers": ["journey_gamma"]})
    assert timing(j.beta) == []


def test_existing_itinerary_intent_precedes_status_lookup(journey, monkeypatch):
    j = journey
    iid = leg(j, j.beta, BETA, "ZX101", "PVG → NRT", "20:00", "23:05", origin=SHANGHAI)
    j.plan[:] = [dict(type="update_trip_item", item_id=iid, badge="ZX202",
                     start_time="23:20", end_time="03:15", day_offset=1)]
    message = "上海飞成田的 ZX101 改签了，换成当晚 23:20 起飞的 ZX202，次日 03:15 到。更新一下原行程。"
    assert agent_brain.flight_status_requested(message)  # also matches the legacy status heuristic
    monkeypatch.setattr(llm, "_live_config", lambda *_: ({}, "test"))
    monkeypatch.setattr(llm, "_chat_completion", lambda *a, **kw: ('{"kind":"itinerary_edit"}', None))
    original = llm.try_live_plan

    def private(*args, **kw):
        assert kw["web_search"] is False
        return original(*args, **kw)

    def unexpected(*args, **kw):
        raise AssertionError("no flight lookup needed")

    monkeypatch.setattr(llm, "try_live_plan", private)
    monkeypatch.setattr(llm, "try_live_flight_status", unexpected)

    def ask(msg):
        return j.beta("POST", "/api/chat/send", body=dict(message=msg, project_id=j.pid, cabin="trips",
                      single_agent=True, web_search=True, target="navi"))["messages"][-1]

    row = ask(message)
    assert [r["status"] for r in row["action_results"]] == ["queued"]
    assert item(state(j.beta), iid)["badge"] == "ZX101"
    assert not ask("只看看，别修改。ZX101 已改签了吗？")["action_results"]
    j.plan.append(dict(type="create_task", title="unrelated"))
    assert not ask(message + "只处理这一条。")["action_results"]
    assert item(state(j.beta), iid)["badge"] == "ZX101"


def test_only_the_requested_leg_can_be_previewed_when_protecting_a_connection(journey, monkeypatch):
    j = journey
    outbound = leg(j, j.beta, BETA, "ZX101", "PVG → NRT", "20:00", "23:05", origin=SHANGHAI)
    onward = leg(j, j.beta, BETA, "ZX303", "NRT → CTS", "02:40", "04:10", date="2031-04-11")
    with db.get_db() as conn:
        conn.execute("UPDATE personal_agents SET autonomy_gear='autopilot' WHERE slug='navi'")
    spec = dict(kind="itinerary_edit", original_flight="ZX101", request_quote="替我改下去程", keep_quote="转机那班别动")
    message = "上海去成田的 ZX101 改到 ZX202 了，当晚 23:20 从上海走，隔天日本时间 03:15 才到。替我改下去程，转机那班别动。"
    monkeypatch.setattr(llm, "_live_config", lambda *_: ({}, "test"))
    monkeypatch.setattr(llm, "_chat_completion", lambda *a, **kw: (json.dumps(spec), None))

    def ask(text=message):
        return j.beta("POST", "/api/chat/send", body=dict(message=text, project_id=j.pid, cabin="trips",
                      single_agent=True, web_search=True, target="navi"))["messages"][-1]

    update = dict(type="update_trip_item", item_id=outbound, badge="ZX202", start_time="23:20",
                  end_time="03:15", day_offset=1)
    j.plan[:] = [update]
    card = ask()
    assert [r["status"] for r in card["action_results"]] == ["queued"]
    assert card["action"]["steps"][0]["previous_badge"] == "ZX101"
    assert not ask(message + "先不要执行。")["action_results"]
    assert not ask(message.replace("替我改下去程", "先看看"))["action_results"]
    assert not ask(message.replace("转机那班别动", "别动"))["action_results"]
    j.plan.append(dict(update, item_id=onward))
    assert not ask()["action_results"]
    j.plan.pop(0)
    assert not ask()["action_results"]
    # Even if the classifier loses part or all of the protected clause, the
    # planner cannot change the connection or run the edit automatically.
    incomplete = message.replace("转机那班别动", "转机那班别改")
    saved = spec.copy()
    spec.pop("keep_quote")
    assert not ask(incomplete)["action_results"]
    spec.clear()
    spec["kind"] = "itinerary_edit"
    assert not ask(incomplete)["action_results"]
    j.plan[:] = [update]
    assert [r["status"] for r in ask(incomplete)["action_results"]] == ["queued"]
    spec.update(saved)
    leg(j, j.beta, BETA, "ZX101", "PVG → NRT", "20:00", "23:05", date=LATE_RETURN, origin=SHANGHAI)
    assert not ask()["action_results"]
    assert item(state(j.beta), outbound)["badge"] == "ZX101"
    assert item(state(j.beta), onward)["badge"] == "ZX303"


def test_delete_rechecks_the_reviewed_item_version(journey):
    j = journey
    iid = leg(j, j.beta, BETA, "ZX101", "HND → CTS", "20:00", "22:30")
    path = f"/api/trips/items/{iid}"
    first = item(state(j.beta), iid)
    edit = j.second("PATCH", path, body={"base_version": first["version"], "badge": "ZX202"})
    j.beta("DELETE", path + "?base_version=" + first["version"], 409)
    latest = item(state(j.beta), iid)
    assert latest["badge"] == "ZX202" and latest["version"] == edit["version"]
    deleted = j.beta("DELETE", path + "?base_version=" + latest["version"])
    assert deleted["trash_id"]
    assert not any(x["id"] == iid for x in state(j.beta)["trip_items"])
