"""A task + focus request is one scoped plan, even if another device changes availability."""
from datetime import date, timedelta
from uuid import uuid4

import pytest

from server import db, schedule
from test_chat_delegation import decide, gear, linked_blocks, send
from test_orbit_api import app, owner
from test_workspace_tools import gateway

WINDOW = "创建任务：复核合同，明天上午9点到11点之间给它排半小时，9点优先，撞会就往后找。"
EXISTING = "明天10点先留45分钟核对报价，冲突可以往后挪，最晚11点半结束。缺任务就新建。"
FIXED = "新建整理周报，明天上午9点整给它排半小时，11点半前我都有空，但不要自己换时间。"
FULL = "先建整理票据的任务，明天9点到9点半之间帮我找30分钟，空不出来就保留任务。"
CORRECT = "帮我建整理图纸，明早9点到11点之间安排一个小时，遇到冲突往后挪。"
SHORTEN = "更正，半小时就行，其他不变。"


@pytest.fixture
def setup(owner, monkeypatch):
    state = gear(owner, "copilot")
    day = (date.fromisoformat(state["today"]) + timedelta(days=1)).isoformat()
    uid = state["user"]["id"]
    with db.get_db() as conn:
        conn.execute("DELETE FROM schedule_blocks WHERE user_id=? AND date=?", (uid, day))
    gateway(monkeypatch, lambda *_: pytest.fail("a literal compound should not need a model"))
    pid = next(p["id"] for p in state["projects"] if p["domain"] == "work")
    return pid, day


def schedule_intent(day, title="复核合同", duration=30, latest="11:00"):
    return {"kind": "schedule", "title": title, "date": day, "duration": duration,
            "earliest": "09:00", "latest": latest, "flexible": True, "shift": True}


def busy(owner, day, start):
    end = schedule.clock(schedule.minutes(start) + 30)
    assert owner.post("/api/schedule/blocks", {"date": day, "start": start, "end": end, "title": "Meeting"}).status_code == 201


def tasks(owner, title):
    return [t["id"] for t in owner.get("/api/state").json()["tasks"] if t["title"]["zh"] == title]


def blocks(task):
    return [(b["start_time"], b["end_time"]) for b in linked_blocks({"task_id": task})]


@pytest.mark.parametrize("text,title,start,expected", [
    (WINDOW, "复核合同", "09:00", [("09:30", "10:00")]),
    (EXISTING, "核对报价", "10:00", [("10:30", "11:15")]),
    (FIXED, "整理周报", "09:00", []),
    (FULL, "整理票据", "09:00", []),
    (CORRECT, "整理图纸", "09:00", [("09:30", "10:00")]),
])
def test_task_time_chain_rechecks_the_users_window_at_approval(owner, setup, text, title, start, expected):
    pid, day = setup
    request_id = uuid4().hex
    reply = send(owner, text, request_id=request_id, project_id=pid)
    if text == CORRECT:
        old = reply
        reply = send(owner, SHORTEN, project_id=pid)
        assert owner.post(f"/api/chat/messages/{old['id']}/action", {"action": "approve"}).status_code == 404
    else:
        assert send(owner, text, request_id=request_id, project_id=pid)["id"] == reply["id"]
    task, focus = reply["action"]["steps"]
    assert task["title"] == focus["title"] == title
    assert focus["linked_task"] and "task_id" not in focus and focus["start"] == start and focus["date"] == day
    assert not tasks(owner, title)
    busy(owner, day, start)
    state, receipt = decide(owner, reply, "approve")
    card = next(msg for msg in state["messages"] if msg["id"] == reply["id"])["action"]
    created, = tasks(owner, title)
    assert blocks(created) == expected
    if expected:
        assert "已完成 2 项" in receipt["zh"] and "–".join(expected[0]) in receipt["zh"]
        assert card["steps"][1]["start"] == expected[0][0] and card["steps"][1]["end"] == expected[0][1]
    else:
        assert f"已创建任务「{title}」" in receipt["zh"] and "未排入日程" in receipt["zh"]
        assert "未通过校验" not in receipt["zh"] and "wasn’t scheduled" in receipt["en"]
        assert [s["kind"] for s in card["steps"]] == ["create_task"]
    decide(owner, reply, "dismiss")
    assert not tasks(owner, title) and not blocks(created)


def test_already_busy_fixed_slot_keeps_the_task_and_shadow_never_writes(owner, setup):
    pid, day = setup
    busy(owner, day, "09:00")
    gear(owner, "shadow")
    reply = send(owner, WINDOW, project_id=pid)
    assert [a["status"] for a in reply["action_results"]] == ["observed", "observed"]
    assert not tasks(owner, "复核合同")
    gear(owner, "autopilot")
    reply = send(owner, FIXED, project_id=pid)
    assert [a["status"] for a in reply["action_results"]] == ["applied", "skipped"]
    task, = tasks(owner, "整理周报")
    assert not blocks(task)


def test_autopilot_correction_resizes_the_same_block_and_does_not_duplicate(owner, setup):
    pid, day = setup
    busy(owner, day, "09:00")
    gear(owner, "autopilot")
    new = send(owner, CORRECT, project_id=pid)
    task, = tasks(owner, "整理图纸")
    assert blocks(task) == [("09:30", "10:30")]
    correction = send(owner, SHORTEN, project_id=pid)
    assert correction["action_results"][0]["id"] == new["action_results"][1]["id"]
    assert blocks(task) == [("09:30", "10:00")]
    send(owner, CORRECT, project_id=pid)
    assert tasks(owner, "整理图纸") == [task] and blocks(task) == [("09:30", "10:00")]


def test_existing_task_and_intervening_edits_are_never_silently_substituted(owner, setup):
    pid, day = setup
    create = {"project_id": pid, "title": "核对报价"}
    pending = send(owner, EXISTING, project_id=pid)
    tid = owner.post("/api/tasks", create).json()["id"]
    decide(owner, pending, "approve")
    assert tasks(owner, "核对报价") == [tid] and not blocks(tid)
    existing = send(owner, EXISTING, project_id=pid)
    assert [a["kind"] for a in existing["action"]["steps"]] == ["create_block"]
    assert owner.patch(f"/api/tasks/{tid}", {"priority": "P0"}).status_code == 200
    decide(owner, existing, "approve")
    assert not blocks(tid)
    fresh = send(owner, EXISTING, project_id=pid)
    decide(owner, fresh, "approve")
    assert blocks(tid) == [("10:00", "10:45")]
    decide(owner, fresh, "dismiss")
    assert tasks(owner, "核对报价") == [tid]
    owner.post("/api/tasks", create)
    ambiguous = send(owner, EXISTING, project_id=pid)
    assert "同名任务" in ambiguous["content"]["zh"] and not ambiguous["action_results"]


def test_no_time_given_and_invalid_windows_are_distinct(owner, setup):
    pid, day = setup
    reply = send(owner, "创建任务：整理行李，并把它排到明天，留出 30 分钟", project_id=pid)
    task, slot = reply["action"]["steps"]
    assert task["title"] == "整理行李" and slot["date"] == day
    assert schedule.minutes(slot["end"]) - schedule.minutes(slot["start"]) == 30
    invalid = send(owner, WINDOW.replace("11点", "8点"), project_id=pid)
    assert not invalid["action_results"] and not tasks(owner, "复核合同")


def test_explicitly_empty_reference_does_not_revise_another_tabs_plan(owner, setup):
    pid, _ = setup
    first = send(owner, CORRECT, project_id=pid)
    edit = send(owner, SHORTEN, project_id=pid, reply_to_id=None)
    assert not edit.get("action") and not edit.get("action_results")
    decide(owner, first, "approve")
    drawing, = tasks(owner, "整理图纸")
    assert blocks(drawing) == [("09:00", "10:00")]


def test_single_agent_correction_is_bound_to_the_replied_message_and_scope(owner, setup, monkeypatch):
    pid, day = setup
    correction = {"kind": "schedule_edit", "duration": 30}
    responses = [schedule_intent(day, "整理图纸", 60), schedule_intent(day), correction, correction]
    calls = gateway(monkeypatch, lambda payload, n: responses[n - 1])
    args = {"single_agent": True, "project_id": pid, "cabin": "work"}
    first = send(owner, CORRECT, **args)
    other = send(owner, WINDOW, **args)
    denied = send(owner, SHORTEN, reply_to_id=first["id"], project_id=pid, single_agent=True, cabin="triage")
    assert not denied["action_results"]
    edit = send(owner, SHORTEN, reply_to_id=first["id"], **args)
    assert [(c["request"], c["cabin"]) for c in calls] == [
        (CORRECT, "work"), (WINDOW, "work"), (SHORTEN, "triage"), (SHORTEN, "work"),
    ]
    assert edit["action"]["steps"][1]["title"] == "整理图纸"
    decide(owner, edit, "approve")
    decide(owner, other, "approve")
    drawing, = tasks(owner, "整理图纸")
    contract, = tasks(owner, "复核合同")
    assert blocks(drawing) == [("09:00", "09:30")]
    assert blocks(contract) == [("09:30", "10:00")]


def test_shift_never_leaves_the_window_and_approval_cannot_bypass_project_permissions(owner, setup):
    pid, day = setup
    proposal = send(owner, WINDOW, project_id=pid)
    for start in ("09:00", "09:30", "10:00", "10:30"):
        busy(owner, day, start)
    decide(owner, proposal, "approve")
    task, = tasks(owner, "复核合同")
    assert not blocks(task)
    second = send(owner, "创建任务：整理行李，并排到明天，留出30分钟", project_id=pid)
    uid = owner.get("/api/state").json()["user"]["id"]
    with db.get_db() as conn:
        conn.execute("UPDATE project_members SET role='viewer' WHERE user_id=? AND project_id=?", (uid, pid))
    result = owner.post(f"/api/chat/messages/{second['id']}/action", {"action": "approve"}).json()
    assert all(r["status"] == "skipped" for r in result["action_results"])
    assert not tasks(owner, "整理行李")


def test_subsequent_edit_protects_both_task_and_slot_during_undo(owner, setup):
    pid, day = setup
    reply = send(owner, WINDOW, project_id=pid)
    decide(owner, reply, "approve")
    task, = tasks(owner, "复核合同")
    assert owner.patch(f"/api/tasks/{task}", {"status": "in_progress"}).status_code == 200
    assert owner.post(f"/api/chat/messages/{reply['id']}/action", {"action": "dismiss"}).status_code == 409
    assert tasks(owner, "复核合同") == [task] and blocks(task) == [("09:00", "09:30")]


def test_home_timezone_cannot_shift_an_already_reviewed_window(owner, setup, monkeypatch):
    pid, _ = setup
    uid = owner.get("/api/state").json()["user"]["id"]
    with db.get_db() as conn:
        conn.execute("UPDATE users SET home_timezone='Pacific/Kiritimati' WHERE id=?", (uid,))
    today = owner.get("/api/state").json()["today"]
    tomorrow = (date.fromisoformat(today) + timedelta(days=1)).isoformat()
    calls = gateway(monkeypatch, lambda *_: schedule_intent(tomorrow))
    proposal = send(owner, WINDOW, project_id=pid, single_agent=True)
    call, = calls
    assert call["timezone"] == "Pacific/Kiritimati" and call["local_time"].split()[0] == today
    assert proposal["action"]["steps"][1]["date"] == tomorrow
    with db.get_db() as conn:
        conn.execute("UPDATE users SET home_timezone='Pacific/Honolulu' WHERE id=?", (uid,))
    decide(owner, proposal, "approve")
    tid, = tasks(owner, "复核合同")
    assert not blocks(tid)


def test_shorthand_veto_and_named_foreign_timezone_cannot_silently_write(owner, setup, monkeypatch):
    pid, day = setup
    gear(owner, "autopilot")
    # Even an over-eager model returning valid write intents cannot override these restrictions.
    responses = [schedule_intent(day, "整理票据", latest="09:30"),
                 schedule_intent(day, "整理图纸", 60), schedule_intent(day)]
    calls = gateway(monkeypatch, lambda payload, n: responses[n - 1])
    requests = [FULL + "先别执行。", CORRECT + "这是预览，可以吗？", WINDOW.replace("明天", "东京时间明天")]
    for text in requests:
        assert not send(owner, text, project_id=pid, single_agent=True)["action_results"]
    assert [c["request"] for c in calls] == requests
    assert not tasks(owner, "整理票据") and not tasks(owner, "整理图纸") and not tasks(owner, "复核合同")
