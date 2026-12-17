"""A new time is an explicit replacement, never a second invitation or a moved calendar block."""
from concurrent.futures import ThreadPoolExecutor

import pytest

from test_assistant_journeys import state
from test_delegation_portal import app, calendar_pair  # noqa: F401
from test_meeting_receipts import DAY, GRANT, blocks, decide, outgoing, send_proposal, undo


def path(row):
    return "/api/delegation/meetings/" + row["ref"]


def incoming(host):
    return [i for i in state(host)["triage"] if i["kind"] == "delegated_schedule"]


def request_change(host, card):
    data = {"action": "dismiss", "meeting_reply": card["meeting_reply"]["ref"], "request_change": True}
    return host.post(f"/api/triage/{card['id']}/decide", data)


def pick(sender, row, day=DAY):
    ans = sender.get(path(row) + "/options?day=" + day)
    assert ans.is_success
    choices = ans.json()
    assert choices["day"] == day and len(choices["slots"]) == 3
    return [dict(day=day, version=s["version"], utc_start=s["utc_start"]) for s in choices["slots"]]


@pytest.mark.parametrize("manual", (False, True))
def test_change_returns_to_the_same_thread_and_never_reopens_the_old_invite(calendar_pair, manual):
    host, sender, _ = calendar_pair
    old = send_proposal(host, sender, manual)
    first, = outgoing(sender)
    conflict = dict(title="Local only", date=DAY, start="15:10", end="16:00")
    assert host.post("/api/schedule/blocks", conflict).is_success
    assert decide(host, old).status_code == 409
    assert incoming(host)[0]["stale"]
    reply = request_change(host, old)
    assert reply.is_success
    current, = outgoing(sender)
    assert current["status"] == "reschedule" and "Local only" not in str(current)
    opts = pick(sender, current)
    url = path(current) + "/replace"
    assert host.post(url, opts[0]).status_code == 404
    assert sender.post(url, dict(opts[0], title="Surprise")).status_code == 422
    assert sender.post(url, dict(opts[0], utc_start=0)).status_code in (409, 422)
    assert not incoming(host)
    with ThreadPoolExecutor(max_workers=2) as workers:
        results = list(workers.map(lambda _: sender.post(url, opts[0]), range(2)))
    assert results[0].is_success and results[0].json() == results[1].json()
    assert sender.post(url, opts[1]).status_code == 409
    updated, = outgoing(sender)
    assert updated["ref"] != first["ref"] and updated["message_id"] == first["message_id"]
    assert updated["title"] == first["title"] and updated["status"] == "waiting"
    assert (updated["start"], updated["end"]) == ("16:00", "16:30")
    fresh, = incoming(host)
    assert fresh["id"] != old["id"] and fresh["meeting_reply"]["start"] == "16:00"
    assert undo(host, reply).status_code == 409
    assert decide(host, old).status_code == 409
    assert decide(host, fresh).is_success
    assert outgoing(sender)[0]["status"] == "accepted"
    assert not blocks(sender)
    assert sender.post(path(updated) + "/add", {}).is_success
    assert [b["start"] for b in blocks(sender)] == ["16:00"]


def test_late_approval_and_replacement_cannot_both_win(calendar_pair):
    host, sender, _ = calendar_pair
    card = send_proposal(host, sender)
    row, = outgoing(sender)
    choice = pick(sender, row)[0]
    url = path(row) + "/replace"
    with ThreadPoolExecutor(max_workers=2) as workers:
        approval = workers.submit(decide, host, card)
        change = workers.submit(sender.post, url, choice)
    assert sorted([approval.result().status_code, change.result().status_code]) == [200, 409]
    assert len(incoming(host)) + len(blocks(host)) == 1
    assert len(outgoing(sender)) == 1


def test_exact_recheck_does_not_lose_the_original_or_disclose_why(calendar_pair):
    host, sender, _ = calendar_pair
    old = send_proposal(host, sender)
    row, = outgoing(sender)
    url = path(row)
    choices = pick(sender, row)
    assert sender.post("/api/schedule/blocks", dict(title="Private", date=DAY, start="15:31", end="16:05")).is_success
    lost = sender.post(url + "/replace", choices[0])
    assert lost.status_code == 409 and "Private" not in lost.text
    assert incoming(host)[0]["id"] == old["id"] and outgoing(sender) == [row]
    assert sender.get(url + "/options?day=2042-02-30").status_code == 422
    assert host.delete(GRANT).is_success
    assert host.put(GRANT, {"allow_view_schedule": True, "allow_propose": True}).is_success
    assert sender.get(url + "/options").status_code == 404
    assert sender.post(url + "/replace", choices[-1]).status_code == 404
    assert not outgoing(sender)


def test_reply_check_is_read_only_and_undo_retires_stale_click(calendar_pair):
    host, sender, _ = calendar_pair
    old = send_proposal(host, sender)
    original = outgoing(sender)
    ref = old["meeting_reply"]["ref"]
    url = f"/api/triage/{old['id']}/meeting-result"
    rejected = {"action": "dismiss", "meeting_reply": ref, "request_change": True}
    assert host.post(url, rejected).status_code == 409
    result = request_change(host, old)
    assert host.post(url, rejected).json() == result.json()
    assert sender.post(url, rejected).status_code == 404
    options = pick(sender, original[0])
    assert undo(host, result).is_success
    assert outgoing(sender) == original
    assert host.post(url, rejected).status_code == 409
    assert request_change(host, old).status_code == 409
    assert decide(host, old).status_code == 409
    assert sender.post(path(original[0]) + "/replace", options[0]).status_code == 409
    current, = incoming(host)
    accepted = decide(host, current)
    data = {"action": "approve", "meeting_reply": current["meeting_reply"]["ref"]}
    assert host.post(url, data).json() == accepted.json()
    assert accepted.is_success and len(blocks(host)) == 1


def test_can_keep_selected_slot_when_a_neighbour_changes(calendar_pair):
    host, sender, _ = calendar_pair
    send_proposal(host, sender)
    row, = outgoing(sender)
    choice = pick(sender, row)[1]
    assert host.post("/api/schedule/blocks", dict(title="Private", date=DAY, start="15:31", end="15:40")).is_success
    assert choice not in pick(sender, row)
    assert sender.post(path(row) + "/replace", choice).is_success
    assert incoming(host)[0]["meeting_reply"]["start"] == "16:00"


def test_another_request_after_undo_invalidates_previous_selection(calendar_pair):
    host, sender, _ = calendar_pair
    request = request_change(host, send_proposal(host, sender))
    row, = outgoing(sender)
    choice = pick(sender, row)[0]
    assert undo(host, request).is_success
    assert request_change(host, incoming(host)[0]).is_success
    assert sender.post(path(row) + "/replace", choice).status_code == 409
    assert not incoming(host)


def test_snooze_and_ignore_do_not_change_the_options_or_leak_a_decision(calendar_pair):
    host, sender, _ = calendar_pair
    card = send_proposal(host, sender)
    row, = outgoing(sender)
    options = pick(sender, row)
    assert decide(host, card, "snooze", reply=False).is_success
    assert pick(sender, row) == options
    dismissed = decide(host, card, "dismiss", reply=False)
    assert pick(sender, row) == options
    assert sender.post(path(row) + "/replace", options[0]).is_success
    assert undo(host, dismissed).status_code == 409
    assert len(incoming(host)) == 1 and not blocks(host)
