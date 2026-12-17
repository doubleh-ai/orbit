"""A synthetic planner with the real chat, approval, in-app watch and undo paths."""
from datetime import datetime

import pytest

from server import db, trip_watch
from test_companion_journey import BETA, SHANGHAI, approval, item, journey as journey, leg, state, suggest


@pytest.fixture
def transfer(journey, monkeypatch):
    j = journey
    clock = [int(datetime.fromisoformat("2031-04-10T10:00:00+09:00").timestamp())]
    monkeypatch.setattr(trip_watch, "_now", lambda: clock[0])
    j.inbound = leg(j, j.beta, BETA, "ZX101", "PVG → NRT", "20:00", "23:05", origin=SHANGHAI)
    j.onward = leg(j, j.beta, BETA, "ZX303", "NRT → CTS", "02:40", "04:10", date="2031-04-11")
    j.base = j.trip + "/watches"
    j.wid = j.beta("POST", j.base, 201, {"arrival_item_id": j.inbound, "connection_item_id": j.onward,
                                        "buffer_min": 50})["id"]

    def tick(seconds=trip_watch.CHECK_SECONDS):
        clock[0] += seconds
        with db.get_db() as conn:
            trip_watch.tick(conn)

    j.tick = tick
    return j


def watch(j):
    row, = j.beta("GET", j.base)["watches"]
    assert (row["id"], row["arrival_item_id"], row["connection_item_id"]) == (j.wid, j.inbound, j.onward)
    return row


def notices(actor):
    return [i["id"] for i in state(actor)["triage"] if i["kind"] == "trip_watch"]


def report(j):
    previous = watch(j)
    j.beta("PUT", f"{j.base}/{j.wid}/arrival", body={
        "version": previous["version"], "source_version": previous["arrival"]["version"],
        "report_kind": "estimate", "arrival_local": "2031-04-11T03:15",
    })


def test_rebook_watch_proactive_once_and_undo(transfer):
    j = transfer
    before = state(j.beta)
    assert watch(j)["connection_gap_min"] == 165
    card = suggest(j, j.beta, j.inbound, "rebook-proactive", badge="ZX202", start_time="23:20",
                   end_time="03:15", day_offset=1)
    assert [r["status"] for r in card["action_results"]] == ["queued"]
    risk = {"short_min": 85, "buffer_min": 50, "badge": "ZX303"}
    assert card["action"]["steps"][0]["connection_warning"] == risk
    assert item(state(j.beta), j.inbound) == item(before, j.inbound)
    assert not notices(j.beta)
    assert j.second("POST", approval(card), body={"action": "approve"})["action_state"] == "applied"
    # No follow-up, manual check, or background work before /state.
    notice, = notices(j.beta)
    assert not notices(j.owner) and not notices(j.gamma)
    assert item(state(j.beta), j.onward) == item(before, j.onward)
    assert item(state(j.beta), j.inbound)["badge"] == "ZX202"
    assert watch(j)["connection_gap_min"] == -85
    get_card = f"/api/chat/messages/{card['id']}"
    assert j.second("GET", get_card)["action"]["steps"][0]["connection_warning"] == risk
    for _ in range(2):
        j.tick()
        assert notices(j.second) == [notice]
    assert j.beta("POST", approval(card), body={"action": "dismiss"})["action_state"] == "undone"
    assert not notices(j.second)
    assert item(state(j.beta), j.inbound) == item(before, j.inbound)
    assert watch(j)["connection_gap_min"] == 165
    assert "connection_warning" not in str(j.second("GET", get_card)["action"])
    j.tick()
    assert not notices(j.beta)


@pytest.mark.parametrize("cause", ["undo", "refresh"])
def test_watch_same_confirmed_risk_after_automatic_withdrawal(transfer, cause):
    j = transfer
    report(j)
    j.tick()
    assert len(notices(j.beta)) == 1
    if cause == "undo":
        card = suggest(j, j.beta, j.inbound, "rebook-estimate", badge="ZX202", end_time="23:40")
        assert j.second("POST", approval(card), body={"action": "approve"})["action_state"] == "applied"
    else:
        j.tick(trip_watch.ESTIMATE_MAX_AGE)
    assert watch(j)["connection_state"] == "uncertain"
    assert not notices(j.beta)
    if cause == "undo":
        assert j.beta("POST", approval(card), body={"action": "dismiss"})["action_state"] == "undone"
    else:
        report(j)
    j.tick()
    current = watch(j)
    assert current["report"]["freshness"] == "current"
    assert current["connection_state"] == "missed" and current["connection_gap_min"] == -85
    # No one dismissed the alert. Once the same estimate is trustworthy again,
    # the confirmed risk needs one visible reminder, not zero and not two.
    assert len(notices(j.beta)) == 1
    restored, = notices(j.beta)
    j.tick()
    assert notices(j.beta) == [restored]


@pytest.mark.parametrize("decision", ["approve", "dismiss"])
def test_confirmed_risk_keeps_previous_explicit_decision(transfer, decision):
    j = transfer
    report(j)
    j.tick()
    old, = notices(j.beta)
    j.beta("POST", f"/api/triage/{old}/decide", body={"action": decision})
    j.tick(trip_watch.ESTIMATE_MAX_AGE)
    assert watch(j)["connection_state"] == "uncertain"
    report(j)
    j.tick()
    assert watch(j)["connection_gap_min"] == -85
    assert not notices(j.beta)


@pytest.mark.parametrize("resume", ["manual", "automatic"])
def test_pause_hides_but_resume_restores_still_actionable_risk(transfer, resume):
    j = transfer
    report(j)
    j.tick()
    assert len(notices(j.beta)) == 1
    control = f"{j.base}/{j.wid}/control"
    j.beta("POST", control, body={"version": watch(j)["version"], "action": "pause",
                                  "pause_local": "2031-04-10T11:00"})
    j.tick()
    assert watch(j)["status"] == "paused"
    assert not notices(j.beta)
    if resume == "manual":
        j.beta("POST", control, body={"version": watch(j)["version"], "action": "resume"})
    j.tick(3600)
    current = watch(j)
    assert current["status"] == "active" and current["connection_state"] == "missed"
    assert len(notices(j.beta)) == 1
    restored, = notices(j.beta)
    j.tick()
    assert notices(j.beta) == [restored]


@pytest.mark.parametrize("change", ["none", "undo", "later"])
def test_restore_previous_watch_after_rebooking(transfer, change):
    j = transfer
    card = suggest(j, j.beta, j.inbound, "rebook-restore", badge="ZX202", start_time="23:20",
                   end_time="03:15", day_offset=1)
    j.second("POST", approval(card), body={"action": "approve"})
    old, = notices(j.beta)
    archived = j.beta("POST", f"/api/triage/{old}/decide", body={"action": "dismiss"})["trash_id"]
    if change == "undo":
        j.second("POST", approval(card), body={"action": "dismiss"})
        assert watch(j)["connection_state"] == "reachable"
    elif change == "later":
        newer = suggest(j, j.beta, j.inbound, "rebook-later", end_time="03:30")
        j.second("POST", approval(newer), body={"action": "approve"})
        assert watch(j)["connection_gap_min"] == -100
        current, = notices(j.beta)
        assert current != old
    j.beta("POST", f"/api/trash/{archived}/restore", 200 if change == "none" else 409)
    j.tick()
    actual = notices(j.beta)
    expected = [old] if change == "none" else [current] if change == "later" else []
    assert actual == expected


@pytest.mark.parametrize("by_focus", [True, False])
def test_pausing_a_watch_does_not_cancel_or_wake_snoozed_notice(transfer, by_focus):
    j = transfer
    report(j)
    j.tick()
    old, = notices(j.beta)
    j.beta("POST", f"/api/triage/{old}/decide", body={"action": "snooze", "wake_on_focus": by_focus})

    def saved():
        with db.get_db() as conn:
            return tuple(conn.execute("SELECT status,wake_at,focus_after FROM triage_items WHERE id=?", (old,)).fetchone())

    before = saved()
    assert before[0] == "snoozed" and before[1 if not by_focus else 2]
    control = f"{j.base}/{j.wid}/control"
    j.beta("POST", control, body={"version": watch(j)["version"], "action": "pause",
                                  "pause_local": "2031-04-10T11:00"})
    assert saved() == ("dismissed", None, None)
    j.beta("POST", control, body={"version": watch(j)["version"], "action": "resume"})
    j.tick()
    assert saved() == before
    assert not notices(j.beta)


def test_rebooking_preview_is_personal_and_rechecks_current_connection(transfer):
    j = transfer
    change = dict(badge="ZX202", start_time="23:20", end_time="03:15", day_offset=1)
    owner = suggest(j, j.owner, j.inbound, "no-personal-watch", **change)
    assert "connection_warning" not in str(owner["action"])
    card = suggest(j, j.beta, j.inbound, "checked-warning", **change)
    url = f"/api/chat/messages/{card['id']}"
    assert card["action"]["steps"][0]["connection_warning"]["short_min"] == 85
    j.beta("PATCH", f"{j.base}/{j.wid}", body={"version": watch(j)["version"], "connection_item_id": j.onward,
                                               "buffer_min": 20, "until_local": "2031-04-11T06:00"})
    assert j.second("GET", url)["action"]["steps"][0]["connection_warning"]["short_min"] == 55
    j.beta("POST", f"{j.base}/{j.wid}/control", body={"version": watch(j)["version"], "action": "stop"})
    assert "connection_warning" not in str(j.second("GET", url)["action"])
    assert not notices(j.beta)
