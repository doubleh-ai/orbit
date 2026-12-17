"""Direct edits of single-agent proposals, including approval races and undo."""

from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from uuid import uuid4

import pytest

from server import db, seed
from test_chat_delegation import gear, send
from test_orbit_api import app, owner, register  # noqa: F401
from test_task_chain import WINDOW, blocks, busy, schedule_intent, tasks
from test_workspace_tools import gateway


def editable_calendar(owner):
    # Receipt tests need both halves of tomorrow open, even on Fridays. Only opt
    # out of Avery's sample rule. Rules created by the test still apply.
    state = gear(owner, "copilot")
    for memory in state["memories"]:
        if memory["category"] == "schedule_rule" and memory["content"] == "周五下午不排会，保留深度复盘时间":
            owner.patch(f"/api/memories/{memory['id']}", {"active": False}).raise_for_status()
    return state


def test_explicit_handoff_keeps_selected_id_among_same_name_tasks(owner):
    state = editable_calendar(owner)
    pid = next(p["id"] for p in state["projects"] if p["domain"] == "work")
    with db.get_db() as conn:
        tid = seed.add_task(conn, pid, "复核合同与报价", "Review")
        other = seed.add_task(conn, pid, "复核合同与报价", "Review")
    proposal = send(owner, "把这个任务排到明天，留出 30 分钟", cabin="work", single_agent=True,
                    project_id=pid, page_context={"project_id": pid, "task_id": tid})
    assert proposal["action_results"][-1]["task_focus"]
    assert revise(owner, proposal).status_code == 200
    assert act(owner, proposal, schedule_version=1).status_code == 200
    assert blocks(tid) == [("10:10", "10:50")] and not blocks(other)
    assert revise(owner, proposal, state="applied", start="13:00", version=1).status_code == 200
    assert blocks(tid) == [("13:00", "13:40")] and not blocks(other)
    assert act(owner, proposal, "dismiss", schedule_version=2).status_code == 200
    assert not blocks(tid) and not blocks(other)
    assert set(tasks(owner, "复核合同与报价")) == {tid, other}


@pytest.fixture
def scope(owner, monkeypatch):
    state = editable_calendar(owner)
    uid = state["user"]["id"]
    pid = next(p["id"] for p in state["projects"] if p["domain"] == "work")
    day = (date.fromisoformat(state["today"]) + timedelta(days=1)).isoformat()
    with db.get_db() as conn:
        conn.execute("DELETE FROM schedule_blocks WHERE user_id=? AND date=?", (uid, day))
    gateway(monkeypatch, lambda payload, n: schedule_intent(day) if n == 1 else {"kind": "schedule_edit", "duration": 20})
    return {"project_id": pid, "single_agent": True, "cabin": "work", "request_id": uuid4().hex}, day


def revise(owner, m, **patch):
    return owner.patch(f"/api/chat/messages/{m['id']}/schedule",
                       {"state": "pending", "version": 0, "start": "10:10", "duration": 40, **patch})


def act(owner, m, action="approve", **fields):
    return owner.post(f"/api/chat/messages/{m['id']}/action", {"action": action, **fields})


def read(owner, m):
    return owner.get(f"/api/chat/messages/{m['id']}").json()


def test_edit_before_and_after_approval_keeps_one_card_and_undo(owner, scope):
    args, _ = scope
    proposal = send(owner, WINDOW, **args)
    edited = revise(owner, proposal)
    assert edited.status_code == 200, edited.text
    updated = edited.json()
    assert updated == read(owner, proposal) == send(owner, WINDOW, **args)
    assert updated["action_state"] == "" and not tasks(owner, "复核合同")
    slot = updated["action_results"][-1]
    assert (slot["start"], slot["end"], slot["schedule_version"]) == ("10:10", "10:50", 1)
    assert "10:10–10:50" in updated["content"]["zh"] and "顺延" not in updated["content"]["zh"]
    assert "shift_until" not in slot
    assert revise(owner, proposal).status_code == 409
    assert act(owner, proposal).status_code == 409
    assert act(owner, updated, schedule_version=1).status_code == 200
    assert act(owner, updated, schedule_version=1).status_code == 409
    assert revise(owner, updated, version=1).status_code == 409
    tid, = tasks(owner, "复核合同")
    assert blocks(tid) == [("10:10", "10:50")]
    first = read(owner, proposal)["action_results"][-1]["id"]
    for version in (1, 2):
        response = revise(owner, updated, state="applied", version=version, start="13:00", duration=version * 15)
        assert response.status_code == 200, response.text
        change = response.json()
        assert change["id"] == proposal["id"] and change["action_state"] == "applied"
        assert change["action_results"][-1]["id"] == first
        assert change["action"]["steps"][-1]["end"] == f"13:{version * 15}"
    assert blocks(tid) == [("13:00", "13:30")]
    assert act(owner, proposal, "dismiss", schedule_version=2).status_code == 409
    assert act(owner, proposal, "dismiss", schedule_version=3).status_code == 200
    assert not blocks(tid) and not tasks(owner, "复核合同")
    assert read(owner, proposal)["action_state"] == "undone"
    assert revise(owner, proposal, state="applied", version=3).status_code == 409
    assert act(owner, proposal, schedule_version=3).status_code == 409
    assert act(owner, proposal, "dismiss", schedule_version=3).status_code == 409
    assert not tasks(owner, "复核合同")


def test_changed_occupancy_does_not_leave_partial_work(owner, scope):
    args, day = scope
    proposal = send(owner, WINDOW, **args)
    busy(owner, day, "10:15")
    response = revise(owner, proposal)
    assert response.status_code == 409 and response.json()["detail"] == "schedule occupied"
    assert read(owner, proposal) == proposal
    edited = revise(owner, proposal, start="11:30").json()
    busy(owner, day, "11:45")
    assert act(owner, edited, schedule_version=1).status_code == 409
    assert not tasks(owner, "复核合同") and read(owner, proposal) == edited
    assert revise(owner, edited, start="14:00", version=1).status_code == 200
    assert act(owner, edited, schedule_version=2).status_code == 200
    tid, = tasks(owner, "复核合同")
    assert revise(owner, edited, state="applied", version=2).status_code == 409
    assert blocks(tid) == [("14:00", "14:40")]


def test_concurrent_edits_cannot_overwrite_the_other_preview(owner, scope):
    args, _ = scope
    original = send(owner, WINDOW, **args)
    with ThreadPoolExecutor(2) as pool:
        a, b = pool.map(lambda start: revise(owner, original, start=start), ("10:05", "11:30"))
    assert sorted((a.status_code, b.status_code)) == [200, 409]
    assert read(owner, original) == (a if a.status_code == 200 else b).json()
    assert not tasks(owner, "复核合同")


@pytest.mark.parametrize("applied", [False, True])
def test_receipt_requires_original_scope_owner_role_and_task_version(owner, app, scope, applied):
    args, _ = scope
    pid = args["project_id"]
    with db.get_db() as conn:
        tid = seed.add_task(conn, pid, "复核合同", "Review contract")
    proposal = send(owner, WINDOW, **args)
    if applied:
        assert act(owner, proposal).status_code == 200
    before = read(owner, proposal)
    state = "applied" if applied else "pending"
    other = register(app, "receiptother")
    try:
        assert revise(other, proposal, state=state).status_code == 404
    finally:
        other.close()
    uid = owner.get("/api/state").json()["user"]["id"]
    with db.get_db() as conn:
        conn.execute("UPDATE project_members SET role='viewer' WHERE project_id=? AND user_id=?", (pid, uid))
    assert revise(owner, proposal, state=state).status_code == 403
    with db.get_db() as conn:
        conn.execute("UPDATE project_members SET role='owner' WHERE project_id=? AND user_id=?", (pid, uid))
        conn.execute("UPDATE tasks SET status='in_progress' WHERE id=?", (tid,))
    assert revise(owner, proposal, state=state).status_code == 409
    assert read(owner, proposal) == before
    assert blocks(tid) == ([("09:00", "09:30")] if applied else [])


def test_approved_correction_reverts_to_original_time_after_card_edits(owner, scope):
    args, _ = scope
    proposal = send(owner, WINDOW, **args)
    assert act(owner, proposal).status_code == 200
    correction = send(owner, "改成二十分钟", **{**args, "request_id": uuid4().hex}, reply_to_id=proposal["id"])
    assert correction["action_results"][-1]["type"] == "move_block"
    response = revise(owner, correction)
    assert response.status_code == 200, response.text
    assert act(owner, correction, schedule_version=1).status_code == 200
    tid, = tasks(owner, "复核合同")
    assert blocks(tid) == [("10:10", "10:50")]
    assert revise(owner, proposal, state="applied", start="15:00").status_code == 409
    assert revise(owner, correction, state="applied", version=1, start="15:00").status_code == 200
    assert blocks(tid) == [("15:00", "15:40")]
    assert act(owner, correction, "dismiss", schedule_version=2).status_code == 200
    assert blocks(tid) == [("09:00", "09:30")]
    assert act(owner, proposal, "dismiss").status_code == 200
    assert not blocks(tid) and not tasks(owner, "复核合同")


@pytest.mark.parametrize("change,code", [("role", 403), ("link", 409)])
def test_undo_rechecks_access_and_original_block_link(owner, scope, change, code):
    args, _ = scope
    pid = args["project_id"]
    uid = owner.get("/api/state").json()["user"]["id"]
    with db.get_db() as conn:
        tid = seed.add_task(conn, pid, "复核合同", "Review contract")
    proposal = send(owner, WINDOW, **args)
    assert revise(owner, proposal).status_code == 200
    assert act(owner, proposal, schedule_version=1).status_code == 200
    applied = read(owner, proposal)
    assert blocks(tid) == [("10:10", "10:50")]
    with db.get_db() as conn:
        if change == "role":
            conn.execute("UPDATE project_members SET role='viewer' WHERE project_id=? AND user_id=?", (pid, uid))
        else:
            # Keep the same title and time so the changed task ID is the only stale field.
            new_id = seed.add_task(conn, pid, "复核合同", "Review contract")
            conn.execute("UPDATE schedule_blocks SET task_id=? WHERE id=?", (new_id, applied["action_results"][-1]["id"]))
            tid = new_id
    assert act(owner, proposal, "dismiss", schedule_version=1).status_code == code
    assert read(owner, proposal)["action_state"] == "applied"
    assert blocks(tid) == [("10:10", "10:50")]


def add_project_rule(owner, pid):
    return owner.post("/api/memories", {
        "category": "schedule_rule", "scope": "project", "project_id": pid,
        "content": "每天 09:00-09:30 不排会",
    }).raise_for_status().json()["id"]


@pytest.mark.parametrize("same_project", [True, False])
def test_undo_correction_rechecks_current_project_rules(owner, scope, same_project):
    args, _ = scope
    plan = send(owner, WINDOW, **args)
    assert act(owner, plan).status_code == 200
    tid, = tasks(owner, "复核合同")
    assert blocks(tid) == [("09:00", "09:30")]
    change = send(owner, "改成二十分钟", **{**args, "request_id": uuid4().hex}, reply_to_id=plan["id"])
    assert revise(owner, change).status_code == 200
    assert act(owner, change, schedule_version=1).status_code == 200
    before = read(owner, change)
    assert before["action_state"] == "applied" and blocks(tid) == [("10:10", "10:50")]

    pid = args["project_id"]
    if not same_project:
        uid = owner.get("/api/me").json()["user"]["id"]
        with db.get_db() as conn:
            pid = seed.add_project(conn, uid, "other-project", "另一个项目", "Other", "", "", "")
    rule = add_project_rule(owner, pid)
    if same_project:
        assert act(owner, change, "dismiss", schedule_version=1).status_code == 409
        assert blocks(tid) == [("10:10", "10:50")] and read(owner, change) == before
        owner.delete(f"/api/memories/{rule}").raise_for_status()
    assert act(owner, change, "dismiss", schedule_version=1).status_code == 200
    assert blocks(tid) == [("09:00", "09:30")] and tasks(owner, "复核合同") == [tid]
    assert read(owner, change)["action_state"] == "undone"


def test_undo_deleted_block_respects_project_rule_without_blocking_unlinked_time(owner, scope):
    from server import action_receipts, heartbeat

    args, day = scope
    uid = owner.get("/api/me").json()["user"]["id"]
    pid = args["project_id"]
    with db.get_db() as conn:
        tid = seed.add_task(conn, pid, "复核合同", "Review contract")
        bid = seed.add_block(conn, uid, day, "09:00", "09:30", "复核合同", "Review", "human", "focus", task_id=tid)
        snap = dict(conn.execute("SELECT * FROM schedule_blocks WHERE id=?", (bid,)).fetchone())
        conn.execute("DELETE FROM schedule_blocks WHERE id=?", (bid,))
    rule = add_project_rule(owner, pid)
    with db.get_db() as conn:
        payload = {"kind": "restore_deleted_block", "snapshot": snap}
        with pytest.raises(action_receipts.UndoConflict):
            heartbeat.reverse_run_action(conn, uid, payload)
        assert not conn.execute("SELECT 1 FROM schedule_blocks WHERE id=?", (bid,)).fetchone()
        heartbeat.reverse_run_action(conn, uid, {**payload, "snapshot": {**snap, "task_id": None}})
        conn.execute("DELETE FROM schedule_blocks WHERE id=? AND task_id IS NULL", (bid,))
    owner.delete(f"/api/memories/{rule}").raise_for_status()
    with db.get_db() as conn:
        heartbeat.reverse_run_action(conn, uid, payload)
    assert blocks(tid) == [("09:00", "09:30")]


def test_bad_input_never_mutates_message(owner, scope):
    args, _ = scope
    original = send(owner, WINDOW, **args)
    for bad in ({"duration": True}, {"duration": 4}, {"duration": 481}, {"version": False}, {"state": "undone"},
                {"task_id": 1}, {"start": "24:00"}, {"start": "9:30"}, {"date": "2040-01-01"}):
        assert revise(owner, original, **bad).status_code == 422
    assert revise(owner, original, start="23:45").status_code == 409
    assert revise(owner, original, start="09:00", duration=30).status_code == 409
    assert read(owner, original) == original and not tasks(owner, "复核合同")
