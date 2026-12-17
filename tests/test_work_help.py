"""Work UI questions use only the current authorized view and a read-only, private answer."""
import hashlib
import json

import pytest

from server import db, llm
from server.app import ChatSend, _chat_digest
from test_chat_continuity import planner, send
from test_chat_delegation import gear
from test_orbit_api import app, owner  # noqa: F401
from test_semantic_delegation import records
from test_wave4_chat_multimodal import _upload


ANSWER = "待评审是任务状态，不代表已经发出审批通知。"
RESPONSE = json.dumps({
    "reply": ANSWER, "reply_kind": "proposal", "navigate_to": "trips", "open_ritual": "kickoff",
    "read": {"tool": "tasks"}, "actions": [{"type": "create_task", "title": "Injected task"}],
})


def test_milestone_filter_does_not_invalidate_existing_chat_receipts():
    body = ChatSend(message="Look here", single_agent=True, reply_to_id=None, cabin="work",
                    page_context={"scope": "project", "project_id": 1, "tab": "timeline"})
    before = body.model_dump(mode="json", exclude={"request_id", "temporary", "expense_ref", "voice_turn"})
    before["page_context"].pop("milestone_id")
    old_digest = hashlib.sha256(json.dumps(before, sort_keys=True).encode()).hexdigest()
    assert _chat_digest(body) == old_digest
    body.page_context.milestone_id = 2
    assert _chat_digest(body) != old_digest


def gateway(monkeypatch, answer=RESPONSE, after_intent=None, after_answer=None):
    requests = []

    def complete(cfg, model, system, data, files, tokens, **kw):
        payload = json.loads(data)
        assert not files and kw["web_search"] is False
        assert not {"workspace", "history", "read_tools", "read_results", "actions", "tools"} & payload.keys()
        requests.append((system, payload))
        if "local_time" in payload:
            assert "page_context" not in payload and payload["cabin"] == "work"
            if after_intent:
                after_intent()
            content = '{"kind":"work_help"}'
        else:
            assert set(payload) == {"request", "language", "page_context"}
            if after_answer:
                after_answer()
            content = answer
        if content is None:
            return None
        return content, {"model": model, "prompt_tokens": 32, "completion_tokens": 10}

    monkeypatch.setenv("ORBIT_LLM_API_KEY", "fixture")
    monkeypatch.setattr(llm, "_chat_completion", complete)
    return requests


def snapshot():
    with db.get_db() as conn:
        milestones = [tuple(row) for row in conn.execute("SELECT * FROM project_milestones ORDER BY id")]
    return records(), milestones


def help_turn(owner, calls, text, **options):
    before = snapshot()
    reply = send(owner, text, cabin="work", **options)
    assert reply["meta"]["delegation"] == "work_help"
    assert not reply["action"] and not reply["action_results"] and not reply["meta"].get("ui_intents")
    assert snapshot() == before and len(calls) == 2
    assert calls[-1][1]["request"] == text
    return reply["content"]["zh"], calls[-1][1]["page_context"]


@pytest.fixture
def selected(owner):
    gear(owner, "autopilot")
    pid = owner.post("/api/projects", {"name": "Alpha"}).json()["id"]
    mid = owner.post(f"/api/projects/{pid}/milestones", {
        "title": "交付验收", "description": "私有说明", "target_date": "2031-04-20",
    }).json()["id"]
    owner.post("/api/tasks", {"project_id": pid, "title": "项目内部任务", "milestone_id": mid})
    return {"scope": "project", "tab": "timeline", "project_id": pid, "milestone_id": mid}


@pytest.mark.parametrize("has_history", [False, True])
def test_review_help_ignores_history_images_and_fake_actions(owner, monkeypatch, has_history):
    gear(owner, "autopilot")
    anchor = None
    if has_history:
        planner(monkeypatch)
        anchor = send(owner, "过往对话标记", attachment_ids=[_upload(owner).json()["id"]])["id"]
    calls = gateway(monkeypatch)
    reply, context = help_turn(owner, calls, "待评审是什么意思？", reply_to_id=anchor)
    assert reply == ANSWER and not context
    guide = calls[-1][0]
    assert "待评审" in guide and "推进" in guide
    assert "过往对话标记" not in str(calls) and "三个选项" not in str(calls)


@pytest.mark.parametrize("role,change", [("owner", False), ("editor", False), ("viewer", False), ("viewer", True)])
def test_milestone_context_uses_latest_membership(owner, monkeypatch, selected, role, change):
    uid = owner.get("/api/me").json()["user"]["id"]

    def set_role():
        with db.get_db() as conn:
            conn.execute("UPDATE project_members SET role=? WHERE project_id=? AND user_id=?",
                         (role, selected["project_id"], uid))

    if not change:
        set_role()
    calls = gateway(monkeypatch, after_intent=set_role if change else None)
    _, page = help_turn(owner, calls, "我能在哪里改这个里程碑的时间？", page_context=selected)
    assert page["tab"] == "timeline" and page["scope"] == "project"
    assert page["role"] == role and page["can_edit_milestones"] is (role != "viewer")
    assert page["project_name"] == "Alpha" and "milestone_id" not in page
    assert page["milestone_filter"] == {"title": "交付验收", "target_date": "2031-04-20"}
    assert "编辑里程碑" in calls[-1][0]
    assert "私有说明" not in str(calls) and "项目内部任务" not in str(calls)


def test_no_help_query_after_project_access_revoked(owner, monkeypatch, selected):
    def revoke():
        with db.get_db() as conn:
            conn.execute("DELETE FROM project_members WHERE project_id=?", (selected["project_id"],))

    calls = gateway(monkeypatch, after_intent=revoke)
    result = owner.post("/api/chat/send", {"single_agent": True, "cabin": "work", "web_search": True,
                                           "page_context": selected, "message": "如何修改里程碑？"})
    assert result.status_code == 404 and len(calls) == 1
    assert "交付验收" not in str(calls)


@pytest.mark.parametrize("change", ["downgrade", "rename"])
def test_changed_selection_during_answer_does_not_save_stale_guidance(owner, monkeypatch, selected, change):
    uid = owner.get("/api/me").json()["user"]["id"]

    def alter():
        with db.get_db() as conn:
            if change == "downgrade":
                conn.execute("UPDATE project_members SET role='viewer' WHERE project_id=? AND user_id=?",
                             (selected["project_id"], uid))
            else:
                conn.execute("UPDATE project_milestones SET title_zh='新的名称' WHERE id=?", (selected["milestone_id"],))

    calls = gateway(monkeypatch, '{"reply":"你可以编辑交付验收。"}', after_answer=alter)
    before = records(include_chat=True)
    result = owner.post("/api/chat/send", {"single_agent": True, "cabin": "work", "web_search": True,
                                           "page_context": selected, "message": "如何修改这个里程碑？"})
    assert len(calls) == 2 and calls[-1][1]["page_context"]["can_edit_milestones"]
    assert result.status_code == 409 and result.json()["detail"] == "work selection changed"
    assert records(include_chat=True) == before


def test_milestone_id_is_bound_to_selected_project(owner, monkeypatch, selected):
    other = owner.post("/api/projects", {"name": "Beta"}).json()["id"]
    mid = owner.post(f"/api/projects/{other}/milestones", {"title": "另一项目的里程碑"}).json()["id"]
    calls = gateway(monkeypatch)
    _, page = help_turn(owner, calls, "How do I edit milestones?", page_context={**selected, "milestone_id": mid})
    assert "milestone_id" not in page and "milestone_filter" not in page
    assert page["project_name"] == "Alpha" and "另一项目的里程碑" not in str(calls)


@pytest.mark.parametrize("scope", ["all", "unassigned"])
def test_aggregate_work_view_has_no_default_project(owner, monkeypatch, selected, scope):
    calls = gateway(monkeypatch)
    page = {"scope": scope, "tab": "list"}
    _, context = help_turn(owner, calls, "怎样编辑里程碑？",
                           page_context={**page, "milestone_id": selected["milestone_id"]})
    assert context == page


@pytest.mark.parametrize("answer", [None, '{"reply":"截断', '{"read":{"tool":"tasks"}}'])
def test_unavailable_help_never_requests_screenshot_or_returns_digest(owner, monkeypatch, selected, answer):
    calls = gateway(monkeypatch, answer)
    text, _ = help_turn(owner, calls, "待评审是做什么的？", page_context=selected)
    assert text == "这次没能核对工作舱的操作说明，请稍后重试。"
