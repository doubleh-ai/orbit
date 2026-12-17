"""A shared opening in Navi can send a single, explicitly chosen proposal."""
from concurrent.futures import ThreadPoolExecutor

import pytest

from test_assistant_journeys import send, state
from test_delegation_portal import app, calendar_pair  # noqa: F401

GRANT = "/api/delegation/grants/calendar_peer"
DAY = "2042-04-10"
CHOICE = {"slot_index": 0, "title": "Review slides"}


def ask(peer):
    return send(peer, f"Is @calendar_host free at 15:00 on {DAY}?", single_agent=True, cabin="schedule")


def prepare(peer):
    message = ask(peer)
    offer = message["meta"]["meeting_offer"]
    assert offer["username"] == "calendar_host"
    assert offer["slots"][0]["start"] == "15:00"
    return f"/api/chat/messages/{message['id']}", offer


def occupy(client):
    result = client.post("/api/schedule/blocks", {
        "title": "Private appointment", "date": DAY, "start": "15:15", "end": "15:30",
    })
    assert result.is_success, result.text


def test_only_owner_can_choose_one_recorded_slot(calendar_pair):
    host, peer, _ = calendar_pair
    before = len(state(host)["triage"])
    msg, offer = prepare(peer)
    url = msg + "/meeting-proposal"
    assert peer.get(msg).json()["meta"]["meeting_offer"] == offer
    assert host.post(url, CHOICE).status_code == 404
    for invalid in ({"username": "other"}, {"start": "15:30"}, {"slot_index": 3},
                    {"slot_index": True}, {"title": "  "}):
        assert peer.post(url, {**CHOICE, **invalid}).status_code == 422
    assert len(state(host)["triage"]) == before
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: peer.post(url, CHOICE), range(2)))
    assert all(r.status_code == 201 and r.json() == CHOICE for r in results), [r.text for r in results]
    occupy(peer)
    assert peer.post(url, CHOICE).json() == CHOICE
    assert peer.post(url, {**CHOICE, "slot_index": 1}).status_code == 409
    assert peer.get(msg).json()["meta"]["meeting_offer"]["sent"] == CHOICE
    assert len(state(host)["triage"]) == before + 1


@pytest.mark.parametrize("index", [0, 1])
def test_recheck_both_participants_without_substitution(calendar_pair, index):
    host, peer, _ = calendar_pair
    msg, _ = prepare(peer)
    url = msg + "/meeting-proposal"
    occupy(calendar_pair[index])
    before = len(state(host)["triage"])
    blocked = peer.post(url, CHOICE)
    assert blocked.status_code == 409 and blocked.json()["detail"] == "slot_changed"
    assert len(state(host)["triage"]) == before
    assert "sent" not in peer.get(msg).json()["meta"]["meeting_offer"]
    assert peer.post(url, {**CHOICE, "slot_index": 1}).is_success


def test_reissue_does_not_revive_a_prior_offer(calendar_pair):
    host, peer, _ = calendar_pair
    msg, _ = prepare(peer)
    before = len(state(host)["triage"])
    assert host.delete(GRANT).is_success
    assert "meeting_offer" not in ask(peer)["meta"]
    for allow in (False, True):
        assert host.put(GRANT, {"allow_view_schedule": True, "allow_propose": allow}).is_success
        assert ("meeting_offer" in ask(peer)["meta"]) == allow
        result = peer.post(msg + "/meeting-proposal", CHOICE)
        assert result.status_code == 409 and result.json()["detail"] == "delegation_changed"
    assert len(state(host)["triage"]) == before


@pytest.mark.parametrize("index", [0, 1])
def test_zone_change_cannot_shift_the_confirmed_time(calendar_pair, index):
    host, peer, _ = calendar_pair
    msg, _ = prepare(peer)
    before = len(state(host)["triage"])
    assert calendar_pair[index].patch("/api/me/preferences", {"home_timezone": "America/Toronto"}).is_success
    assert peer.post(msg + "/meeting-proposal", CHOICE).status_code == 409
    assert len(state(host)["triage"]) == before


def test_different_local_days_share_one_instant(calendar_pair):
    host, peer, _ = calendar_pair
    assert peer.patch("/api/me/preferences", {"home_timezone": "America/Los_Angeles"}).is_success
    message = send(peer, f"@calendar_host 在 {DAY} 09:00 有空吗？", single_agent=True)
    slot = message["meta"]["meeting_offer"]["slots"][0]
    assert (slot["date"], slot["start"]) == ("2042-04-09", "18:00")
    assert slot["peer"] == {"date": DAY, "start": "09:00", "end": "09:30"}
    assert peer.post(f"/api/chat/messages/{message['id']}/meeting-proposal", CHOICE).is_success
    assert "09:00–09:30" in str(state(host)["triage"])
