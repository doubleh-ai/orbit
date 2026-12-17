"""Explicit replies to a member's meeting proposal, on two separate accounts."""
from concurrent.futures import ThreadPoolExecutor

import pytest

from test_chat_meeting import CHOICE, DAY, GRANT, occupy, prepare, state
from test_delegation_portal import app, calendar_pair  # noqa: F401


def outgoing(sender):
    return state(sender)["delegation"].get("meetings", [])


def send_proposal(host, sender, manual=False):
    if manual:
        url = "/api/delegation/peers/calendar_host/propose"
        data = {"kind": "schedule", "date": DAY, "start": "15:00", "end": "15:30",
                "title": CHOICE["title"], "request_id": "meeting-round-trip"}
    else:
        message, _ = prepare(sender)
        url, data = message + "/meeting-proposal", CHOICE
    saved = sender.post(url, data)
    assert saved.is_success and saved.json() == sender.post(url, data).json()
    cards = [i for i in state(host)["triage"] if i["kind"] == "delegated_schedule"]
    assert len(cards) == 1
    return cards[0]


def decide(host, card, action="approve", reply=True):
    data = {"action": action}
    if reply:
        data["meeting_reply"] = card["meeting_reply"]["ref"]
    return host.post(f"/api/triage/{card['id']}/decide", data)


def add_path(row):
    return f"/api/delegation/meetings/{row['ref']}/add"


def blocks(client, day=DAY):
    return client.get(f"/api/state?schedule_date={day}").json()["schedule"]


@pytest.mark.parametrize("manual", [False, True])
def test_round_trip_does_not_book_the_sender_until_requested(calendar_pair, manual):
    host, sender, _ = calendar_pair
    card = send_proposal(host, sender, manual)
    assert len(outgoing(sender)) == 1
    row, = outgoing(sender)
    assert row["status"] == "waiting" and row["username"] == "calendar_host"
    assert bool(row["message_id"]) == (not manual)
    assert row["ref"] == card["meeting_reply"]["ref"]
    url = add_path(row)
    assert sender.post(url, {}).status_code == 409
    assert decide(host, card).status_code == 200
    assert host.post(url, {}).status_code == 404
    assert outgoing(sender)[0]["status"] == "accepted"
    assert not blocks(sender) and len(blocks(host)) == 1
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: sender.post(url, {}), range(2)))
    assert all(r.is_success for r in results) and results[0].json() == results[1].json()
    mine, = blocks(sender)
    assert mine["id"] == results[0].json()["id"] == outgoing(sender)[0]["mine"]["id"]
    assert mine["start"] == "15:00" and mine["end"] == "15:30"
    assert sender.delete(f"/api/schedule/blocks/{mine['id']}").is_success
    assert sender.post(url, {}).status_code == 409
    assert not blocks(sender)


def undo(client, result):
    return client.post(f"/api/trash/{result.json()['trash_id']}/restore", {})


def test_private_decisions_and_undo_do_not_leak_details(calendar_pair):
    host, sender, _ = calendar_pair
    card = send_proposal(host, sender)
    pending = outgoing(sender)
    assert decide(host, card, "snooze", reply=False).is_success
    assert outgoing(sender) == pending
    assert host.post(f"/api/triage/{card['id']}/wake", {}).is_success
    ignored = decide(host, card, "dismiss", reply=False)
    assert outgoing(sender) == pending
    assert undo(host, ignored).is_success
    assert decide(host, card, "dismiss").status_code == 409  # prior to the undo
    card, = [i for i in state(host)["triage"] if i["kind"] == "delegated_schedule"]
    declined = decide(host, card, "dismiss")
    assert outgoing(sender)[0]["status"] == "declined"
    assert undo(host, declined).is_success
    assert outgoing(sender) == pending
    assert decide(host, card, reply=False).is_success
    assert outgoing(sender) == pending
    assert len(blocks(host)) == 1


@pytest.mark.parametrize("action", ["snooze", "dismiss"])
def test_withdraw_after_private_action_is_final(calendar_pair, action):
    host, sender, _ = calendar_pair
    card = send_proposal(host, sender)
    prior = decide(host, card, action, reply=False)
    url = f"/api/delegation/meetings/{outgoing(sender)[0]['ref']}/withdraw"
    assert host.post(url, {}).status_code == 404
    for _ in range(2):
        assert sender.post(url, {}).json() == {"status": "withdrawn"}
    assert outgoing(sender)[0]["status"] == "withdrawn"
    assert decide(host, card).status_code == 409
    if action == "dismiss":
        assert undo(host, prior).status_code == 409
    else:
        assert host.post(f"/api/triage/{card['id']}/wake", {}).status_code == 404
    assert not blocks(host)


def test_withdraw_and_confirmation_are_mutually_exclusive(calendar_pair):
    host, sender, _ = calendar_pair
    card = send_proposal(host, sender)
    url = f"/api/delegation/meetings/{outgoing(sender)[0]['ref']}/withdraw"
    with ThreadPoolExecutor(max_workers=2) as pool:
        accept = pool.submit(decide, host, card)
        withdraw = pool.submit(sender.post, url, {})
    assert sorted([accept.result().status_code, withdraw.result().status_code]) == [200, 409]
    status = outgoing(sender)[0]["status"]
    assert status == ("accepted" if accept.result().is_success else "withdrawn")
    assert len(blocks(host)) == int(status == "accepted")


def test_acceptance_checks_own_calendar_and_binds_one_specific_host_block(calendar_pair):
    host, sender, _ = calendar_pair
    card = send_proposal(host, sender)
    saved = decide(host, card).json()
    url = add_path(outgoing(sender)[0])
    occupy(sender)
    blocked = sender.post(url, {})
    assert blocked.status_code == 409 and blocked.json()["detail"] == "occupied"
    assert len(blocks(sender)) == 1
    block = f"/api/schedule/blocks/{saved['block_id']}"
    assert host.patch(block, {"start": "18:13", "end": "18:43"}).is_success
    receipt, = outgoing(sender)
    assert receipt["status"] == "changed"
    assert "18:13" not in str(receipt) and "18:43" not in str(receipt)
    assert "host_block" not in receipt
    assert sender.post(url, {}).status_code == 409
    assert host.patch(block, {"start": "15:00", "end": "15:30"}).is_success
    assert outgoing(sender)[0]["status"] == "accepted"
    deleted = host.delete(block)
    assert outgoing(sender)[0]["status"] == "changed"
    assert undo(host, deleted).is_success
    assert outgoing(sender)[0]["status"] == "accepted"


def test_revoke_prevents_new_replies_or_access_even_after_regrant(calendar_pair):
    host, sender, _ = calendar_pair
    card = send_proposal(host, sender)
    url = add_path(outgoing(sender)[0])
    assert host.delete(GRANT).is_success
    for again in (False, True):
        if again:
            assert host.put(GRANT, {"allow_view_schedule": True, "allow_propose": True}).is_success
        assert not outgoing(sender)
        assert not any(i.get("meeting_reply") for i in state(host)["triage"])
        assert sender.post(url, {}).status_code == 404
        assert decide(host, card).status_code == 409
    assert not blocks(host) and not blocks(sender)


def test_manual_proposal_keeps_its_original_zone_after_another_device_changes_it(calendar_pair):
    host, sender, _ = calendar_pair
    assert sender.patch("/api/me/preferences", {"home_timezone": "America/Los_Angeles"}).is_success
    # In the new zone this original Shanghai slot crosses midnight.
    sent = sender.post("/api/delegation/peers/calendar_host/propose", {
        "kind": "schedule", "date": DAY, "start": "14:45", "end": "15:15", "title": CHOICE["title"],
        "proposer_tz": "Asia/Shanghai", "note": "Review together",
    })
    assert sent.is_success
    item, = outgoing(sender)
    assert item["timezone"] == "Asia/Shanghai" and item["status"] == "waiting"
    card, = [c for c in state(host)["triage"] if c["id"] == sent.json()["triage_id"]]
    assert card["meeting_reply"]["note"] == "Review together" and "peer" not in card["meeting_reply"]
    assert decide(host, card).is_success
    assert outgoing(sender)[0]["status"] == "zone_changed"
    assert sender.post(add_path(item), {}).status_code == 409
    assert not blocks(sender)


def test_specific_recipient_and_day_cannot_be_overridden(calendar_pair):
    host, sender, _ = calendar_pair
    assert sender.patch("/api/me/preferences", {"home_timezone": "America/Los_Angeles"}).is_success
    card = send_proposal(host, sender, manual=True)
    item, = outgoing(sender)
    url = add_path(item)
    assert host.post(f"/api/triage/{card['id']}/decide", {
        "action": "approve", "meeting_reply": "f" * 32,
    }).status_code == 409
    assert decide(host, card).is_success
    assert sender.post(url, {"start": "11:45"}).status_code == 422
    assert sender.patch("/api/me/preferences", {"home_timezone": "Asia/Tokyo"}).is_success
    assert outgoing(sender)[0]["status"] == "zone_changed"
    assert sender.post(url, {}).status_code == 409
    assert not blocks(sender)
