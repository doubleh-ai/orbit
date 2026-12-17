"""Voice transcripts may navigate or propose changes. Speech alone never approves them."""
import json
from uuid import uuid4

import pytest

from server import agent_brain, db
from test_chat_delegation import decide, gear
from test_orbit_api import app, owner  # noqa: F401
from test_semantic_delegation import records, schedule, work  # noqa: F401
from test_task_only_intent import REQUEST, TITLE, intent
from test_workspace_tools import gateway


def voice(message, **extra):
    return {"message": message, "mode": "router", "target": "navi", "single_agent": True, "voice_turn": True,
            "web_search": False, "request_id": uuid4().hex, **extra}


def stream(owner, body):
    response = owner.post("/api/chat/stream", body)
    assert response.status_code == 200, response.text
    events = [json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: ")]
    assert events[-1]["type"] == "done", events[-1]
    receipt = owner.get(f"/api/chat/requests/{body['request_id']}").json()
    assert receipt["status"] == "done" and receipt["messages"] == events[-1]["messages"][-2:]
    return events[-1]


@pytest.mark.parametrize("change", [
    {"single_agent": False}, {"mode": "roundtable"}, {"request_id": None}, {"temporary": True},
    {"attachment_ids": ["a" * 32]}, {"expense_ref": {"id": 1, "version": 1}}, {"voice_turn": "true"},
])
def test_reject_mixed_or_untracked_voice_requests(owner, change):
    before = records(include_chat=True)
    for path in ("stream", "send"):
        result = owner.post(f"/api/chat/{path}", voice("创建任务：复查样品", **change))
        assert result.status_code == 422
    assert before == records(include_chat=True)


def test_offline_navigation_and_replay(owner):
    before = records()
    body = voice("帮我打开工作舱")
    receipt = stream(owner, body)
    answer = receipt["messages"][-1]
    assert answer["meta"]["voice_turn"] and not answer["action"]
    nav, = answer["meta"]["ui_intents"]
    assert nav["cabin"] == "work" and nav["action_id"] == "cabin.navigate"
    replay = stream(owner, body)
    assert replay["replayed"] and replay["messages"][-1]["id"] == answer["id"]
    assert owner.post("/api/chat/send", {**body, "voice_turn": False}).status_code == 409
    assert records() == before


def test_stray_word_in_work_is_not_a_new_task(owner, work):
    before = records()
    answer = stream(owner, voice("够", **work[0]))["messages"][-1]
    assert not answer["action"] and not answer["meta"].get("ui_intents")
    assert records() == before


def test_uncaught_write_in_planner_rolls_back_chat_and_task(owner, work, monkeypatch):
    # A future tool forgetting the voice policy must fail before its first write.
    def unexpected_write(conn, *args, **kwargs):
        conn.execute("UPDATE tasks SET title_zh='unexpected'")

    monkeypatch.setattr(agent_brain, "run_chat_plan", unexpected_write)
    before = records(include_chat=True)
    body = voice("创建任务：准备材料", **work[0])
    response = owner.post("/api/chat/stream", body)
    terminal = json.loads(response.text.strip().splitlines()[-1][6:])
    assert terminal["type"] == "error" and terminal["status"] == 500
    assert records(include_chat=True) == before
    assert owner.get(f"/api/chat/requests/{body['request_id']}").json() == {"status": "missing"}


def test_semantic_navigation_and_selected_project_read(owner, monkeypatch):
    pid = owner.post("/api/projects", {"name": "当前项目"}).json()["id"]
    owner.post("/api/tasks", {"project_id": pid, "title": "打样"})
    done = owner.post("/api/tasks", {"project_id": pid, "title": "已交样"}).json()["id"]
    owner.patch(f"/api/tasks/{done}", {"status": "done"})
    other = owner.post("/api/projects", {"name": "无关项目"}).json()["id"]
    owner.post("/api/tasks", {"project_id": other, "title": "无关事项"})
    calls = gateway(monkeypatch, lambda _, n: {"kind": "navigate", "cabin": "work"} if n == 1
                    else {"kind": "work_open_tasks"})
    before = records()
    nav = stream(owner, voice("帮我打开工作场工作场"))["messages"][-1]
    assert nav["meta"]["ui_intents"][0]["cabin"] == "work"
    body = voice("这个项目还有什么没做完的？", cabin="work", reply_to_id=nav["id"],
                 page_context={"scope": "project", "project_id": pid})
    result = stream(owner, body)["messages"][-1]
    zh = result["content"]["zh"]
    assert "1 项未完成" in zh and "打样" in zh and "已交样" not in zh and "无关事项" not in zh
    assert not result["action"] and "ui_intents" not in result["meta"]
    missing = stream(owner, voice("看看这个项目", cabin="work", page_context={"scope": "all"}))["messages"][-1]
    assert "选中一个项目" in missing["content"]["zh"]
    assert len(calls) == 3 and records() == before


@pytest.mark.parametrize("gear_name", ["shadow", "copilot", "autopilot"])
@pytest.mark.parametrize("text", ["创建任务：复核样品", "记住：偏好上午开会"])
def test_literal_commands_never_apply_even_in_autopilot(owner, text, gear_name):
    gear(owner, gear_name)
    before = records()
    body = voice(text)
    answer = stream(owner, body)["messages"][-1]
    result, = answer["action_results"]
    assert records() == before
    if gear_name == "shadow":
        assert result["status"] == "observed" and not answer["action"]
        return
    assert result["status"] == "queued" and answer["action"] and not answer["action_state"]
    assert "待确认" in answer["content"]["zh"]
    assert not answer["meta"].get("ui_intents")
    decide(owner, answer, "approve")
    after = records()
    table = "tasks" if result["type"] == "create_task" else "companion_memories"
    assert len(after[table]) == len(before[table]) + 1
    assert stream(owner, body)["replayed"]
    assert records() == after


@pytest.mark.parametrize("text", [
    "30分钟后提醒我开会", "普通通知只汇总", "帮我记一笔车费30元", "给我暂停今天的习惯",
])
def test_voice_does_not_commit_followups_or_reminders(owner, work, text):
    before = records()
    answer = stream(owner, voice(text, **work[0]))["messages"][-1]
    assert records() == before and answer["content"]["zh"].strip()


def test_delegation_and_focus_are_proposals(owner, work, monkeypatch):
    args, day = work
    calls = gateway(monkeypatch, lambda _, n: intent(exclusion="") if n == 1 else schedule(day))
    before = records()
    task = stream(owner, voice(REQUEST, **args))["messages"][-1]
    assert task["action_results"][0]["title"] == TITLE and task["action_results"][0]["status"] == "queued"
    focus = stream(owner, voice("核对交接单，明早给这事儿留半小时，任务也帮我建上。", **args))["messages"][-1]
    assert [r["status"] for r in focus["action_results"]] == ["queued", "queued"]
    assert records() == before and len(calls) == 2


def test_verify_edit_access_again_before_persisting_proposal(owner, work, monkeypatch):
    args, _ = work
    uid = owner.get("/api/me").json()["user"]["id"]

    def downgrade(*_):
        with db.get_db() as conn:
            conn.execute("UPDATE project_members SET role='viewer' WHERE project_id=? AND user_id=?",
                         (args["project_id"], uid))
        return intent(exclusion="")

    gateway(monkeypatch, downgrade)
    before = records(include_chat=True)
    result = owner.post("/api/chat/send", voice(REQUEST, **args))
    assert result.status_code == 403 and records(include_chat=True) == before
