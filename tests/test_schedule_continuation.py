"""Two sessions resume the missing time slot of a partially approved task plan."""

import json
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from uuid import uuid4

import pytest

from server import db
from test_chat_delegation import send
from test_orbit_api import Session, app, owner  # noqa: F401
from test_schedule_receipt import act, read, scope  # noqa: F401
from test_task_chain import WINDOW, blocks, tasks


@pytest.fixture
def phone(owner, app):
    with closing(Session(app)) as other:
        other.start(other.c.post("/api/auth/demo"))
        assert owner.csrf != other.csrf
        yield other


@pytest.fixture
def partial(owner, phone, scope):
    args, day = scope
    proposal = send(owner, WINDOW, **args)
    assert proposal["action_results"][-1]["start"] == "09:00"
    meeting = phone.post("/api/schedule/blocks", {
        "date": day, "start": "09:00", "end": "10:40", "title": "临时会议",
    }).raise_for_status().json()
    result = act(owner, proposal).raise_for_status().json()
    task, slot = result["action_results"]
    assert (task["type"], task["status"]) == ("create_task", "applied")
    assert (slot["type"], slot["status"]) == ("create_block", "skipped")
    assert tasks(phone, "复核合同") == [task["id"]] and not blocks(task["id"])
    return read(phone, proposal), task["id"], meeting["id"]


def correction(scope, receipt, request_id=None):
    # The stub in scope returns only schedule_edit + duration. All other fields
    # must come from the expressly quoted receipt, even after another message.
    return {
        **scope[0], "request_id": request_id or uuid4().hex, "reply_to_id": receipt["id"],
        "message": "这件事改成20分钟，其他不变。",
    }


def retry(device, scope, receipt, request_id=None):
    result = device.post("/api/chat/send", correction(scope, receipt, request_id))
    return result.raise_for_status().json()["messages"][-1]


def preview(reply, day, start, end):
    assert not reply["action_state"]
    assert [r["type"] for r in reply["action_results"]] == ["create_block"], reply["content"]
    slot, = reply["action_results"]
    assert slot["status"] == "queued" and slot["task_focus"]
    step, = reply["action"]["steps"]
    assert step["kind"] == "create_block" and step["linked_task"] and step["title"] == "复核合同"
    assert (step["date"], step["start"], step["end"]) == (day, start, end)


def day_blocks(day):
    with db.get_db() as conn:
        return [tuple(row) for row in conn.execute(
            "SELECT id,task_id,start_time,end_time FROM schedule_blocks "
            "WHERE date=? AND track='human' ORDER BY start_time", (day,),
        )]


def refused(response):
    if response.status_code != 409:
        assert response.status_code == 200, response.text
        result = response.json()
        assert not result["action_state"] and not result["ui_intents"]
        assert [r["status"] for r in result["action_results"]] == ["skipped"]


def test_quoted_partial_only_adds_and_undoes_the_missing_slot(owner, phone, scope, partial):
    receipt, tid, meeting = partial
    _, day = scope
    original = [(meeting, None, "09:00", "10:40")]
    request_id = uuid4().hex
    review = retry(phone, scope, receipt, request_id)
    preview(review, day, "10:40", "11:00")
    assert retry(owner, scope, receipt, request_id) == review
    assert tasks(owner, "复核合同") == [tid] and day_blocks(day) == original
    assert act(phone, receipt).status_code == 409

    result = act(owner, review).raise_for_status().json()
    slot, = result["action_results"]
    assert (slot["type"], slot["status"]) == ("create_block", "applied")
    assert act(phone, review).status_code == 409
    assert act(phone, receipt, "dismiss").status_code == 409
    repeated = retry(phone, scope, receipt)
    assert not any(r["status"] in ("queued", "applied") for r in repeated["action_results"])
    assert day_blocks(day) == original + [(slot["id"], tid, "10:40", "11:00")]
    assert tasks(phone, "复核合同") == [tid]

    undone = act(phone, review, "dismiss").raise_for_status().json()
    assert undone["action_state"] == "undone"
    assert act(owner, review).status_code == 409
    assert read(owner, receipt)["action_results"] == receipt["action_results"]
    assert tasks(owner, "复核合同") == [tid] and day_blocks(day) == original


@pytest.mark.parametrize("same_card", [True, False])
def test_parallel_approvals_cannot_duplicate_the_slot(owner, phone, scope, partial, same_card):
    receipt, tid, meeting = partial
    _, day = scope
    # Two slots would fit. A time conflict alone cannot prevent duplicate shifts.
    phone.patch(f"/api/schedule/blocks/{meeting}", {"start": "09:00", "end": "10:00"}).raise_for_status()
    first = retry(phone, scope, receipt)
    second = read(owner, first) if same_card else retry(owner, scope, receipt)
    assert (first["id"] == second["id"]) is same_card
    for card in (first, second):
        preview(card, day, "10:00", "10:20")
    with ThreadPoolExecutor(2) as pool:
        responses = list(pool.map(act, (owner, phone), (first, second)))
    winner, = [r for r in responses if r.status_code == 200 and r.json()["action_state"] == "applied"]
    other, = [r for r in responses if r is not winner]
    if same_card:
        assert other.status_code == 409
    else:
        refused(other)
    assert tasks(phone, "复核合同") == [tid] and blocks(tid) == [("10:00", "10:20")]


def test_untouched_second_card_cannot_revive_an_undone_slot(owner, phone, scope, partial):
    receipt, tid, _ = partial
    _, day = scope
    first = retry(owner, scope, receipt)
    stale = retry(phone, scope, receipt)
    assert first["id"] != stale["id"]
    for card in (first, stale):
        preview(card, day, "10:40", "11:00")
    assert act(owner, first).raise_for_status().json()["action_state"] == "applied"
    assert act(owner, first, "dismiss").raise_for_status().json()["action_state"] == "undone"
    # No occupied slot remains to block the old approval. It must still be stale.
    refused(act(phone, stale))
    assert tasks(owner, "复核合同") == [tid] and not blocks(tid)
    fresh = retry(phone, scope, receipt)
    preview(fresh, day, "10:40", "11:00")
    assert act(owner, fresh).raise_for_status().json()["action_state"] == "applied"
    assert blocks(tid) == [("10:40", "11:00")]


def test_legacy_receipt_uses_creation_proof_and_original_shift_policy(owner, phone, scope, partial):
    receipt, tid, meeting = partial
    _, day = scope
    # Older plans saved the fingerprint only in the task undo record, and the
    # permission to shift only in the queued block.
    with db.get_db() as conn:
        row = conn.execute("SELECT action_json FROM agent_messages WHERE id=?", (receipt["id"],)).fetchone()
        plan = json.loads(row["action_json"])
        plan.pop("focus_version", None)
        for key in ("shift", "flexible"):
            plan["focus_chain"].pop(key, None)
        conn.execute("UPDATE agent_messages SET action_json=? WHERE id=?", (json.dumps(plan), receipt["id"]))
    phone.patch(f"/api/schedule/blocks/{meeting}", {"start": "09:00", "end": "10:00"}).raise_for_status()
    review = retry(owner, scope, receipt)
    preview(review, day, "10:00", "10:20")
    phone.patch(f"/api/schedule/blocks/{meeting}", {"start": "09:00", "end": "10:40"}).raise_for_status()
    assert act(phone, review).raise_for_status().json()["action_state"] == "applied"
    assert tasks(owner, "复核合同") == [tid] and blocks(tid) == [("10:40", "11:00")]


def namesake(owner, scope):
    return owner.post("/api/tasks", {
        "project_id": scope[0]["project_id"], "title": "复核合同",
    }).raise_for_status().json()["id"]


def test_explicit_reply_keeps_the_created_id_among_namesakes(owner, phone, scope, partial):
    receipt, tid, _ = partial
    other = namesake(owner, scope)
    review = retry(phone, scope, receipt)
    preview(review, scope[1], "10:40", "11:00")
    assert act(owner, review).raise_for_status().json()["action_state"] == "applied"
    assert blocks(tid) == [("10:40", "11:00")] and not blocks(other)
    assert set(tasks(phone, "复核合同")) == {tid, other}


@pytest.mark.parametrize("after_preview", [False, True])
@pytest.mark.parametrize("change", ["edited", "done", "deleted", "viewer", "timezone", "occupied"])
def test_retry_rechecks_bound_task_and_window(owner, phone, scope, partial, after_preview, change):
    receipt, tid, _ = partial
    args, day = scope
    if after_preview:
        review = retry(phone, scope, receipt)
        preview(review, day, "10:40", "11:00")
    expected = tid
    if change == "edited":
        owner.patch(f"/api/tasks/{tid}", {"priority": "P0"}).raise_for_status()
    elif change == "done":
        owner.patch(f"/api/tasks/{tid}", {"status": "done"}).raise_for_status()
    elif change == "deleted":
        expected = namesake(owner, scope)
        owner.delete(f"/api/tasks/{tid}").raise_for_status()
    elif change == "viewer":
        uid = owner.get("/api/state").json()["user"]["id"]
        with db.get_db() as conn:
            conn.execute("UPDATE project_members SET role='viewer' WHERE user_id=? AND project_id=?",
                         (uid, args["project_id"]))
    elif change == "timezone":
        owner.patch("/api/me/preferences", {"home_timezone": "Pacific/Honolulu"}).raise_for_status()
    else:
        owner.post("/api/schedule/blocks", {
            "date": day, "start": "10:45", "end": "11:00", "title": "追加会议",
        }).raise_for_status()
    before = day_blocks(day)
    if after_preview:
        refused(act(phone, review))
    elif change == "viewer":
        assert phone.post("/api/chat/send", correction(scope, receipt)).status_code == 403
    else:
        reply = retry(phone, scope, receipt)
        assert not any(r["status"] in ("queued", "applied") for r in reply["action_results"])
    assert tasks(owner, "复核合同") == [expected] and not blocks(expected)
    assert day_blocks(day) == before
