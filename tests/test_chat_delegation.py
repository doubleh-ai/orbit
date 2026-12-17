"""Verify a turn all the way through the permission check, result card and persisted history."""
import pytest

from server import agent_brain, db
from test_orbit_api import app, owner
from test_workspace_tools import gateway


def gear(owner, mode):
    state = owner.get("/api/state").json()
    navi = next(a for a in state["agents"] if a["slug"] == "navi")
    assert owner.patch(f"/api/agents/{navi['id']}", {"autonomy_gear": mode}).status_code == 200
    return state


def send(owner, text, **extra):
    res = owner.post("/api/chat/send", {"message": text, **extra})
    assert res.status_code == 200, res.text
    return res.json()["messages"][-1]


def decide(owner, reply, action):
    res = owner.post(f"/api/chat/messages/{reply['id']}/action", {"action": action})
    assert res.status_code == 200, res.text
    state = owner.get("/api/state").json()
    message = next(m for m in state["messages"] if m["id"] == reply["id"])
    return state, message["content"]


@pytest.mark.parametrize("mode", ["shadow", "copilot", "autopilot"])
def test_explicit_delegation_has_one_receipt_and_honors_gear(owner, monkeypatch, mode):
    before = gear(owner, mode)
    calls = gateway(monkeypatch, lambda *_: pytest.fail("literal commands should not need a model"))
    text = "创建任务：整理报价；创建任务：复核合同，顺便记住报价用人民币"
    reply = send(owner, text, request_id="b" * 32)
    assert send(owner, text, request_id="b" * 32)["id"] == reply["id"]
    assert not calls
    titles = ["整理报价", "复核合同", "报价用人民币"]
    assert [r["title"] for r in reply["action_results"]] == titles
    after = owner.get("/api/state").json()
    if mode != "autopilot":
        assert before["tasks"] == after["tasks"] and before["memories"] == after["memories"]
    if mode == "shadow":
        assert "Shadow" in reply["content"]["en"] and not reply["action"]
        return
    if mode == "copilot":
        assert "待确认 3 项" in reply["content"]["zh"]
        assert [s["title"] for s in reply["action"]["steps"]] == titles
        after, receipt = decide(owner, reply, "approve")
    else:
        receipt = reply["content"]
    assert "已完成 3 项" in receipt["zh"] and "confirmation" not in receipt["en"]
    assert sum(t["title"]["zh"] in titles for t in after["tasks"]) == 2
    assert sum(m["content"] == titles[2] for m in after["memories"]) == 1
    if mode == "copilot":
        undone, receipt = decide(owner, reply, "dismiss")
        assert "已撤销 3 项" in receipt["zh"]
        assert before["tasks"] == undone["tasks"] and before["memories"] == undone["memories"]


@pytest.mark.parametrize("text", ["把任务状态设为完成", "请将任务状态设置为已完成", "Mark this task status done"])
def test_clear_instruction_survives_qa_and_overrules_inaccurate_model_claims(owner, monkeypatch, text):
    state = gear(owner, "copilot")
    task = next(t for t in state["tasks"] if t["status"] != "done")
    gateway(monkeypatch, lambda *_: {
        "reply": "已经操作成功！", "reply_kind": "grounded_qa",
        "actions": [{"type": "update_task", "task_id": task["id"], "status": "done", "priority": "p2",
                     "due_date": "2030-01-07", "estimate_min": 30}],
    })
    reply = send(owner, text, web_search=False)
    assert reply["content"]["zh"] == "待确认 1 项。"
    step, = reply["action"]["steps"]
    assert (step["status"], step["priority"], step["due_date"], step["estimate_min"]) == ("done", "P1", "2030-01-07", 30)
    assert "task_id" not in step
    after, receipt = decide(owner, reply, "approve")
    assert receipt["zh"] == "已完成 1 项。"
    assert next(t for t in after["tasks"] if t["id"] == task["id"])["status"] == "done"
    restored, receipt = decide(owner, reply, "dismiss")
    assert receipt["zh"] == "已撤销 1 项。"
    assert next(t for t in restored["tasks"] if t["id"] == task["id"])["status"] == task["status"]


def test_autopilot_rejects_suggestions_on_questions_and_only_receipts_real_changes(owner, monkeypatch):
    state = gear(owner, "autopilot")
    task = next(t for t in state["tasks"] if t["status"] != "done")
    gateway(monkeypatch, lambda *_: {
        "reply": "请确认后修改。", "reply_kind": "proposal",
        "actions": [{"type": "update_task", "task_id": task["id"], "status": "done"}],
    })
    for text in ("任务状态是否已经设为完成？", "怎么把任务状态设为完成", "不要把任务状态设为完成",
                 "如果把任务状态设为完成会怎样", "Don't mark the task as done", "把任务状态设为完成会怎样",
                 "把任务状态设为完成需要什么权限", "Set the task status to done only if approved",
                 "创建任务：甲；创建任务：乙，可以吗？", "创建任务：甲；创建任务：乙，暂时不要执行"):
        assert not send(owner, text, web_search=False)["action_results"]
    assert owner.get("/api/state").json()["tasks"] == state["tasks"]
    reply = send(owner, "帮我把任务状态标记为完成", web_search=False)
    assert reply["content"]["zh"] == "已完成 1 项。"
    assert next(t for t in owner.get("/api/state").json()["tasks"] if t["id"] == task["id"])["status"] == "done"


def test_compound_parser_preserves_literals_and_rejects_overflow(owner):
    for text in ("记住：创建任务：开会；创建任务：复盘", "创建任务：写下「创建任务：甲；创建任务：乙」",
                 "创建任务：如果获批，创建任务：报销", "创建任务：买菜，买牛奶"):
        assert not agent_brain.explicit_task_batch(text, "navi")
    actions = agent_brain.explicit_task_batch("Create a task: Write draft and then add a task: Review it", "forge")
    assert [a["title"] for a in actions] == ["Write draft", "Review it"]
    before = gear(owner, "autopilot")
    text = "；".join(f"创建任务：任务 {i}" for i in range(agent_brain.MAX_PLAN_ACTIONS + 1))
    assert owner.post("/api/chat/send", {"message": text}).status_code == 422
    assert owner.get("/api/state").json()["tasks"] == before["tasks"]


def new_task(owner):
    pid = next(p["id"] for p in owner.get("/api/state").json()["projects"] if p["domain"] == "work")
    task = owner.post("/api/tasks", {"project_id": pid, "title": "Review the sample"}).json()
    return {"project_id": pid, "task_id": task["id"]}


def linked_blocks(task):
    with db.get_db() as conn:
        return [dict(b) for b in conn.execute("SELECT * FROM schedule_blocks WHERE task_id=?", (task["task_id"],))]


def test_task_focus_uses_selected_task_and_rechecks_slot_without_a_gateway(owner, monkeypatch):
    calls = gateway(monkeypatch, lambda *_: pytest.fail("selected task should not need the gateway"))
    page = new_task(owner)
    text = "把这个任务排到明天，留出 30 分钟"
    reply = send(owner, text, cabin="work", page_context=page)
    step, = reply["action"]["steps"]
    assert step["linked_task"] and step["title"] == "Review the sample"
    assert not linked_blocks(page)
    assert owner.post("/api/schedule/blocks", {"date": step["date"], "start": step["start"],
                                              "end": step["end"], "title": "New appointment"}).status_code == 201
    _, receipt = decide(owner, reply, "approve")
    assert "没有排入" in receipt["zh"] and not linked_blocks(page)
    retry = send(owner, text, cabin="work", page_context=page)
    new, = retry["action"]["steps"]
    assert new["start"] != step["start"]
    decide(owner, retry, "approve")
    block, = linked_blocks(page)
    assert block["date"] == new["date"] and block["start_time"] == new["start"]
    assert send(owner, text, cabin="work", page_context=page)["action_results"][0]["status"] == "skipped"
    assert len(linked_blocks(page)) == 1
    decide(owner, retry, "dismiss")
    assert not linked_blocks(page) and not calls


def test_gateway_links_two_tasks_and_keeps_its_answer_after_approval(owner, monkeypatch):
    first, second = new_task(owner), new_task(owner)
    finding = "有两件工作还没完成。"
    gateway(monkeypatch, lambda *_: {
        "reply": "请确认", "findings": finding, "reply_kind": "proposal",
        "actions": [{"type": "create_block", "date": "2031-01-08", "kind": "deep", "task_id": p["task_id"],
                     "find_slot": True, "duration_min": 30} for p in (first, second)],
    })
    reply = send(owner, "看看两个任务进度，把它们安排到 2031-01-08 的日程", web_search=True)
    assert finding in reply["content"]["zh"]
    a, b = reply["action"]["steps"]
    assert a["end"] <= b["start"]
    _, receipt = decide(owner, reply, "approve")
    assert finding in receipt["zh"] and "已完成 2 项" in receipt["zh"]
    assert len(linked_blocks(first)) == len(linked_blocks(second)) == 1


def test_scheduling_cannot_substitute_missing_or_changed_task(owner, monkeypatch):
    page = new_task(owner)
    actions = [{"type": "create_block", "date": "2031-01-08", "kind": "deep", "task_id": task_id,
                "title": "Made up", "start_time": "10:30", "end_time": "11:00"}
               for task_id in [page["task_id"], 999999999]]
    gateway(monkeypatch, lambda *_: {"reply": "OK", "reply_kind": "proposal", "actions": actions})
    reply = send(owner, "请安排任务专注时间", web_search=True)
    assert [r["status"] for r in reply["action_results"]] == ["queued", "skipped"]
    assert reply["action"]["steps"][0]["title"] == "Review the sample"
    assert owner.patch(f"/api/tasks/{page['task_id']}", {"status": "done"}).status_code == 200
    _, receipt = decide(owner, reply, "approve")
    assert "已跳过 2 项" in receipt["zh"] and not linked_blocks(page)


def test_permissions_answer_uses_users_real_gear(owner):
    for mode, label in [("autopilot", "自动模式"), ("shadow", "观察模式"), ("copilot", "协作模式")]:
        gear(owner, mode)
        reply = send(owner, "你有哪些权限？")
        assert label in reply["content"]["zh"] and not reply["action_results"]


def test_continue_last_task_without_retyping_or_guessing_another_thread(owner):
    gear(owner, "copilot")
    followup = "把它排到明天，留出 30 分钟"
    assert not send(owner, followup)["action_results"]
    new = send(owner, "创建任务：确认航班")
    task_id = new["action_results"][0]["id"]
    proposal = send(owner, followup)
    block, = proposal["action"]["steps"]
    assert block["title"] == "确认航班" and block["linked_task"]
    outcome = owner.post(f"/api/chat/messages/{proposal['id']}/action", {"action": "approve"}).json()
    assert outcome["ui_intents"][0]["date"] == block["date"]
    assert len(linked_blocks({"task_id": task_id})) == 1
    send(owner, "创建任务：不要猜测其他对话", mode="direct", target="forge")
    assert not send(owner, followup)["action_results"]
