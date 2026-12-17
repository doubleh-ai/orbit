"""Manually schedule only the missing half of a task receipt, in isolated sessions."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from server import db, schedule
from test_calendar_coverage import check, connect, expire_cache
from test_chat_delegation import send
from test_orbit_api import app, owner, register  # noqa: F401
from test_schedule_continuation import day_blocks, namesake, partial, phone  # noqa: F401
from test_schedule_receipt import act, read, revise, scope  # noqa: F401
from test_task_chain import WINDOW, blocks, tasks


def save(device, receipt, day, **fields):
    return device.post(f"/api/chat/messages/{receipt['id']}/schedule/retry", {
        "version": 0, "date": day, "start": "13:15", "duration": 35, **fields,
    })


def check_source(device, original, day, version, scheduled):
    current = read(device, original)
    assert current["action_state"] == "applied"
    assert current["action_results"] == original["action_results"]
    assert current["schedule_retry"] == {
        "date": day, "start": "09:00", "until": "11:00", "duration": 30, "timezone": "Asia/Shanghai",
        "version": version, "scheduled": scheduled,
    }


def message_ids():
    with db.get_db() as conn:
        return {r["id"] for r in conn.execute("SELECT id FROM agent_messages")}


def test_manual_save_is_a_separate_editable_receipt_with_its_own_undo(owner, phone, scope, partial):
    original, tid, meeting = partial
    args, day = scope
    other_day = (date.fromisoformat(day) + timedelta(days=30)).isoformat()
    other = namesake(owner, scope)
    before = message_ids()
    check_source(owner, original, day, 0, False)
    child = save(phone, original, other_day).raise_for_status().json()
    assert message_ids() - before == {child["id"]}
    assert child == read(owner, child) and child["action_state"] == "applied"
    assert child["meta"]["reply_to_id"] == original["id"] and child["meta"]["single_agent"]
    assert child["meta"]["scope_project"] == args["project_id"] and child["meta"]["cabin"] == "work"
    slot, = child["action_results"]
    assert (slot["type"], slot["status"], slot["focus_date"]) == ("create_block", "applied", other_day)
    step, = child["action"]["steps"]
    assert step["linked_task"] and (step["date"], step["start"], step["end"]) == (other_day, "13:15", "13:50")
    intent, = child["meta"]["ui_intents"]
    assert intent["action_id"] == "schedule.focus_block"
    assert (intent["target_id"], intent["date"]) == (slot["id"], other_day)
    assert day_blocks(other_day) == [(slot["id"], tid, "13:15", "13:50")] and not blocks(other)
    check_source(owner, original, day, 1, True)
    assert act(owner, original, "dismiss").status_code == 409
    assert save(owner, original, day, version=1).status_code == 409
    assert save(owner, child, day).status_code == 409

    edited = revise(owner, child, state="applied", start="14:07", duration=40).raise_for_status().json()
    assert edited["id"] == child["id"] and edited == read(phone, child)
    assert "14:07–14:47" in edited["content"]["zh"] and "13:15" not in edited["content"]["en"]
    assert day_blocks(other_day) == [(slot["id"], tid, "14:07", "14:47")]
    assert act(phone, child, "dismiss").status_code == 409
    act(phone, edited, "dismiss", schedule_version=1).raise_for_status()
    assert read(owner, child)["action_state"] == "undone"
    assert act(owner, child, "dismiss", schedule_version=1).status_code == 409
    check_source(phone, original, day, 2, False)
    for stale in (0, 1):
        assert save(phone, original, other_day, version=stale).status_code == 409
    assert not blocks(tid) and not blocks(other)
    assert set(tasks(owner, "复核合同")) == {tid, other}
    assert day_blocks(day) == [(meeting, None, "09:00", "10:40")]
    fresh = save(owner, original, day, version=2).raise_for_status().json()
    assert fresh["id"] != child["id"] and blocks(tid) == [("13:15", "13:50")]
    check_source(phone, original, day, 3, True)


def test_missing_slot_at_proposal_has_no_retry_until_the_task_is_created(owner, phone, scope):
    args, day = scope
    meeting = owner.post("/api/schedule/blocks", {
        "date": day, "start": "09:00", "end": "11:00", "title": "Planning",
    }).raise_for_status().json()
    proposal = send(owner, WINDOW, **args)
    assert [s["status"] for s in proposal["action_results"]] == ["queued", "skipped"]
    assert "schedule_retry" not in proposal and save(phone, proposal, day).status_code == 409
    assert not tasks(phone, "复核合同")
    act(owner, proposal).raise_for_status()
    original = read(phone, proposal)
    tid, = tasks(owner, "复核合同")
    check_source(phone, original, day, 0, False)
    child = save(phone, original, day, start="11:00", duration=20).raise_for_status().json()
    assert blocks(tid) == [("11:00", "11:20")]
    act(owner, child, "dismiss").raise_for_status()
    assert tasks(phone, "复核合同") == [tid] and not blocks(tid)
    act(phone, original, "dismiss").raise_for_status()
    assert save(owner, original, day, version=2).status_code == 409
    assert not tasks(owner, "复核合同") and day_blocks(day) == [(meeting["id"], None, "09:00", "11:00")]


@pytest.mark.parametrize("second", ["13:15", "15:15"])
def test_simultaneous_saves_and_replay_leave_only_one_child(owner, phone, scope, partial, second):
    original, tid, _ = partial
    day = scope[1]
    before = message_ids()
    with ThreadPoolExecutor(2) as pool:
        left = pool.submit(save, owner, original, day)
        right = pool.submit(save, phone, original, day, start=second)
        results = [left.result(timeout=5), right.result(timeout=5)]
    assert sorted(r.status_code for r in results) == [200, 409]
    child, = [r.json() for r in results if r.is_success]
    slot, = child["action_results"]
    assert save(phone, original, day, start=slot["start"]).status_code == 409
    assert read(owner, child) == child and message_ids() - before == {child["id"]}
    assert blocks(tid) == [(slot["start"], slot["end"])] and tasks(phone, "复核合同") == [tid]
    check_source(owner, original, day, 1, True)


def alter_access(owner, scope, tid, change):
    if change == "moved":
        pid = owner.post("/api/projects", {"domain": "work", "name": "Other work"}).raise_for_status().json()["id"]
        owner.patch(f"/api/tasks/{tid}", {"project_id": pid}).raise_for_status()
    elif change == "renamed":
        owner.patch(f"/api/tasks/{tid}", {"title": "New title"}).raise_for_status()
    elif change == "timezone":
        owner.patch("/api/me/preferences", {"home_timezone": "Pacific/Honolulu"}).raise_for_status()
    else:
        uid = owner.get("/api/me").json()["user"]["id"]
        with db.get_db() as conn:
            if change == "removed":
                conn.execute("DELETE FROM project_members WHERE project_id=? AND user_id=?",
                             (scope[0]["project_id"], uid))
            else:
                conn.execute("UPDATE project_members SET role='viewer' WHERE project_id=? AND user_id=?",
                             (scope[0]["project_id"], uid))


@pytest.mark.parametrize("change,code", [
    ("viewer", 403), ("removed", 404), ("moved", 409), ("renamed", 409), ("timezone", 409),
])
def test_manual_save_rechecks_access_and_task_identity(owner, phone, scope, partial, change, code):
    original, tid, _ = partial
    day = scope[1]
    alter_access(owner, scope, tid, change)
    before = message_ids(), day_blocks(day)
    assert save(phone, original, day).status_code == code
    assert before == (message_ids(), day_blocks(day)) and not blocks(tid)


@pytest.mark.parametrize("change,code", [("viewer", 403), ("moved", 409)])
def test_unedited_child_also_rechecks_role_and_project_on_undo(owner, phone, scope, partial, change, code):
    original, tid, _ = partial
    day = scope[1]
    child = save(owner, original, day).raise_for_status().json()
    alter_access(owner, scope, tid, change)
    assert act(phone, child, "dismiss").status_code == code
    assert read(owner, child) == child and blocks(tid) == [("13:15", "13:50")]
    check_source(owner, original, day, 1, True)


def test_another_account_cannot_read_or_retry_the_receipt(owner, app, scope, partial):
    original, tid, _ = partial
    with closing(register(app, "otherreceipt")) as other:
        assert other.get(f"/api/chat/messages/{original['id']}").status_code == 404
        response = save(other, original, scope[1])
        assert response.status_code == 404 and "复核合同" not in response.text
    assert not blocks(tid) and read(owner, original) == original


def test_exact_time_never_shifts_and_rechecks_private_calendar_coverage(owner, phone, scope, partial):
    original, tid, _ = partial
    day = scope[1]
    before = message_ids(), day_blocks(day)

    def refused(start, reason):
        response = save(phone, original, day, start=start)
        assert response.status_code == 409 and response.json()["detail"] == "schedule " + reason
        assert before == (message_ids(), day_blocks(day))
        assert not blocks(tid) and read(owner, original) == original

    refused("10:35", "occupied")
    connect(owner, "ongoing")
    refused("13:15", "unchecked")
    check(owner, day)
    refused("19:05", "occupied")
    expire_cache()
    refused("13:15", "unchecked")
    check(phone, day)
    save(phone, original, day).raise_for_status()
    assert blocks(tid) == [("13:15", "13:50")]


def test_explicit_start_today_need_not_wait_for_the_next_quarter_hour(owner, phone, scope, partial, monkeypatch):
    original, tid, _ = partial
    day = scope[1]
    now = datetime.fromisoformat(day + "T13:01").replace(tzinfo=ZoneInfo("Asia/Shanghai"))
    monkeypatch.setattr(schedule, "_local_now", lambda *_: now)
    past = save(phone, original, day, start="13:00")
    assert past.status_code == 409 and past.json()["detail"] == "schedule past"
    save(owner, original, day, start="13:05").raise_for_status()
    assert blocks(tid) == [("13:05", "13:40")]


def test_bad_or_stale_inputs_leave_no_partial_receipt(owner, scope, partial):
    original, tid, _ = partial
    day = scope[1]
    before = message_ids(), day_blocks(day)
    for bad in ({"version": False}, {"duration": True}, {"duration": 4}, {"duration": 481}, {"task_id": tid},
                {"date": "2030-02-30"}, {"start": "24:00"}, {"start": "9:15"}, {"shift": True}):
        assert save(owner, original, day, **bad).status_code == 422
    assert save(owner, original, day, version=1).status_code == 409
    assert save(owner, original, day, start="23:45", duration=15).status_code == 409
    assert before == (message_ids(), day_blocks(day)) and read(owner, original) == original
