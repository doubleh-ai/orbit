"""Discard is a terminal decision for unexecuted chat proposals, never an undo."""
import json
from concurrent.futures import ThreadPoolExecutor

import pytest

from server import db, seed
from server.app import _say
from test_chat_action_integrity import MEMORY, decide, plan  # noqa: F401
from test_chat_delegation import gear, send
from test_orbit_api import app, owner, register  # noqa: F401


TASK = {"type": "create_task", "title": "hello", "priority": "p2"}
DISCARDED = {"action_state": "dismissed", "action_results": [], "ui_intents": []}


def inbox(session):
    return {row["message_id"]: row for row in session.get("/api/state").json()["followups"]
            if row["kind"] == "plan"}


def request(conn, uid, pid):
    return conn.execute(
        "INSERT INTO agent_messages(user_id,project_id,mode,sender_kind,content_zh,content_en,created_at) "
        "VALUES(?,?,'router','user','给我加个任务','Add a task',1)", (uid, pid),
    ).lastrowid


def propose(conn, uid, pid, origin, action=TASK):
    proposal = {"kind": "structured_plan", "user_message_id": origin,
                "queued": [{"index": 0, "action": action}],
                "results": [{"type": action["type"], "title": action["title"], "status": "pending"}]}
    return _say(conn, uid, pid, "router", "navi", "待确认 1 项", "1 awaiting confirmation", proposal)


def test_unscoped_legacy_shared_task_survives_failed_approval_and_can_be_discarded(owner):
    uid = owner.get("/api/me").json()["user"]["id"]
    with db.get_db() as conn:
        pid = seed.add_project(conn, uid, "pending", "共享工作", "Shared", "", "", "")
        conn.execute("UPDATE projects SET share_enabled=1 WHERE id=?", (pid,))
        origin = request(conn, uid, pid)
        old = propose(conn, uid, pid, origin)
        latest = propose(conn, uid, pid, origin)
        different = propose(conn, uid, pid, origin, {**TASK, "title": "复核报价"})
        separate = propose(conn, uid, pid, request(conn, uid, pid))
        conn.execute("UPDATE agent_messages SET created_at=1700000000 WHERE project_id=?", (pid,))
        for _ in range(63):
            _say(conn, uid, pid, "router", "navi", "已读", "Read")
    assert latest not in [m["id"] for m in owner.get("/api/state").json()["messages"]]
    pending = inbox(owner)
    assert old not in pending and {latest, different, separate} <= pending.keys()
    assert pending[latest]["title"]["zh"] == "新建任务 · hello"
    assert pending[latest]["title"]["en"] == "Create task · hello"
    assert pending[different]["title"]["zh"] == "新建任务 · 复核报价"
    assert pending[latest]["detail"] != pending[separate]["detail"]
    assert pending[latest]["can_discard"]
    path = f"/api/chat/messages/{latest}"
    card = owner.get(path).json()
    assert card["user_message_id"] == origin and card["can_discard"]
    assert decide(owner, path, status=409)["detail"] == "reselect-project"
    assert owner.get(path).json() == card
    for message in (latest, old):
        link = f"/api/chat/messages/{message}"
        assert decide(owner, link, "discard") == DISCARDED
        assert decide(owner, link, "discard") == DISCARDED
        decide(owner, link, "approve", 409)
        decide(owner, link, "dismiss", 409)
        after = owner.get(link).json()
        assert after["action_state"] == "dismissed" and after["action"] is None
        assert not after["action_results"] and not after.get("can_discard")
        assert "已放弃" in after["content"]["zh"]
    assert inbox(owner) == {k: v for k, v in pending.items() if k != latest}
    with db.get_db() as conn:
        assert not conn.execute("SELECT 1 FROM tasks WHERE project_id=?", (pid,)).fetchone()


@pytest.mark.parametrize("legacy", ["manifest", "create_task"])
def test_legacy_actions_are_also_retired_and_cannot_be_replayed(owner, legacy):
    uid = owner.get("/api/me").json()["user"]["id"]
    with db.get_db() as conn:
        pid = seed.add_project(conn, uid, "legacy", "旧项目", "Legacy", "", "", "")
        action = {"kind": "create_task", "project_id": pid, "title": "Draft"}
        if legacy == "manifest":
            action = {"kind": "manifest", "steps": [action]}
        message = _say(conn, uid, pid, "direct", "forge", "待确认", "Pending", action)
    path = f"/api/chat/messages/{message}"
    assert owner.get(path).json()["can_discard"]
    assert decide(owner, path, "discard") == DISCARDED
    assert message not in inbox(owner)
    decide(owner, path, "approve", 409)
    decide(owner, path, "dismiss", 409)


def test_older_draft_with_missing_result_slots_is_readable_and_discardable(owner):
    uid = owner.get("/api/me").json()["user"]["id"]
    with db.get_db() as conn:
        pid = seed.add_project(conn, uid, "old-draft", "旧草稿", "Old draft", "", "", "")
        draft = {"kind": "structured_plan", "queued": [{"action": TASK}]}
        mid = _say(conn, uid, pid, "router", "navi", "待确认", "Review", draft)
    assert inbox(owner)[mid]["can_discard"]
    path = f"/api/chat/messages/{mid}"
    assert owner.get(path).json()["action"]["steps"][0]["title"] == "hello"
    decide(owner, path, "approve", 409)
    assert decide(owner, path, "discard") == DISCARDED


def test_reconnect_and_same_request_retry_show_the_terminal_receipt(owner):
    gear(owner, "copilot")
    rid = "c" * 32
    text = "创建任务：整理报价；创建任务：复核合同，顺便记住报价用人民币"
    first = send(owner, text, request_id=rid)
    assert first["can_discard"]
    assert decide(owner, f"/api/chat/messages/{first['id']}", "discard") == DISCARDED
    again = send(owner, text, request_id=rid)
    saved = owner.get(f"/api/chat/requests/{rid}").json()["messages"][-1]
    assert again == saved
    assert again["id"] == first["id"] and again["action_state"] == "dismissed"
    assert not again["action"] and first["id"] not in inbox(owner)


def test_discard_never_undoes_an_applied_or_reversed_action(owner, plan):
    path = plan(TASK)
    applied = decide(owner, path)
    task_id = applied["action_results"][0]["id"]
    assert applied["action_state"] == "applied"
    decide(owner, path, "discard", 409)
    assert not owner.get(path).json().get("can_discard")
    with db.get_db() as conn:
        assert conn.execute("SELECT title_zh FROM tasks WHERE id=?", (task_id,)).fetchone()[0] == "hello"
    assert decide(owner, path, "dismiss")["action_state"] == "undone"
    decide(owner, path, "discard", 409)
    assert owner.get(path).json()["action_state"] == "undone"


@pytest.mark.parametrize("receipt", ["results", "runs", "refs", "task_id"])
def test_discard_rejects_partial_writes_even_with_empty_outer_state(owner, plan, receipt):
    path = plan(TASK)
    mid = owner.get(path).json()["id"]
    with db.get_db() as conn:
        draft = json.loads(conn.execute("SELECT action_json FROM agent_messages WHERE id=?", (mid,)).fetchone()[0])
        if receipt == "results":
            draft["results"].append({"status": "applied", "type": "save_memory", "id": 2})
        elif receipt == "runs":
            draft["_runs"] = {"2": 0}
        conn.execute("UPDATE agent_messages SET action_json=?,applied_task_id=?,applied_refs_json=? WHERE id=?",
                     (json.dumps(draft), 1 if receipt == "task_id" else None, '[{"id":2}]' if receipt == "refs" else "[]", mid))
    before = owner.get(path).json()
    assert not before["action_state"] and not before.get("can_discard")
    assert not inbox(owner)[mid]["can_discard"]
    decide(owner, path, "discard", 409)
    assert owner.get(path).json() == before


def test_cards_do_not_copy_private_details_or_follow_foreign_references(owner, app, plan):
    path = plan({**TASK, "title": "回复 example@example.org"}, MEMORY)
    mid = owner.get(path).json()["id"]
    summary = inbox(owner)[mid]
    assert "回复" in summary["title"]["zh"] and "保存记忆" in summary["detail"]["zh"]
    assert "example.org" not in str(summary) and MEMORY["content"] not in str(summary)
    peer = register(app, "other-card-owner")
    try:
        decide(peer, path, "discard", 404)
        uid = peer.get("/api/me").json()["user"]["id"]
        with db.get_db() as conn:
            pid = seed.add_project(conn, uid, "private", "私人", "Private", "", "", "")
            source = request(conn, uid, pid)
            private = propose(conn, uid, pid, owner.get(path).json()["user_message_id"])
            restricted = propose(conn, uid, pid, source)
        assert not peer.get(f"/api/chat/messages/{private}").json().get("user_message_id")
        with db.get_db() as conn:
            conn.execute("DELETE FROM project_members WHERE user_id=? AND project_id=?", (uid, pid))
        assert restricted not in inbox(peer)
        decide(peer, f"/api/chat/messages/{restricted}", "discard", 403)
    finally:
        peer.close()


def test_today_preview_rechecks_a_target_project_outside_the_conversation(owner):
    uid = owner.get("/api/me").json()["user"]["id"]
    with db.get_db() as conn:
        pid = seed.add_project(conn, uid, "target", "临时项目", "Temporary", "", "", "")
        draft = propose(conn, uid, None, request(conn, uid, None),
                        {**TASK, "project_id": pid, "title": "校对验收清单", "due_date": "2031-02-03"})
    shown = inbox(owner)[draft]
    assert "校对验收清单" in shown["title"]["zh"] and "2031-02-03" in shown["detail"]["zh"]
    with db.get_db() as conn:
        conn.execute("DELETE FROM project_members WHERE project_id=? AND user_id=?", (pid, uid))
    hidden = inbox(owner)[draft]
    assert "校对验收清单" not in str(hidden) and "2031-02-03" not in str(hidden)
    assert hidden["can_discard"]


def test_discard_and_approval_cannot_both_win(owner, plan):
    path = plan(TASK)
    with ThreadPoolExecutor(max_workers=2) as executor:
        responses = list(executor.map(lambda action: owner.post(path + "/action", {"action": action}),
                                      ("approve", "discard")))
    assert sorted(r.status_code for r in responses) == [200, 409]
    state = next(r.json()["action_state"] for r in responses if r.is_success)
    assert owner.get(path).json()["action_state"] == state
    with db.get_db() as conn:
        assert conn.execute("SELECT COUNT(*) FROM tasks WHERE title_zh='hello'").fetchone()[0] == int(state == "applied")
