"""Persisted chat receipts must track committed work, including selective and rejected undo."""
import json
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import pytest

from server import db, llm, seed, timezones
from test_chat_delegation import gear, send
from test_orbit_api import app, owner  # noqa: F401


@pytest.fixture
def plan(owner, monkeypatch):
    gear(owner, "copilot")

    def prepare(*actions):
        monkeypatch.setattr(llm, "try_live_plan", lambda *a, **kw: {
            "model": "fixture", "prompt_tokens": 1, "completion_tokens": 1,
            "plan": {"reply": "已处理。", "reply_kind": "proposal", "actions": actions},
        })
        reply = send(owner, "按清单更新工作和生活安排", web_search=False)
        assert [step["status"] for step in reply["action_results"]] == ["queued"] * len(actions)
        return f"/api/chat/messages/{reply['id']}"

    return prepare


def decide(owner, path, action="approve", status=200):
    result = owner.post(path + "/action", {"action": action})
    assert result.status_code == status, result.text
    return result.json()


def task(owner):
    project = next(p for p in owner.get("/api/state").json()["projects"] if p["domain"] == "work")
    return owner.post("/api/tasks", {"project_id": project["id"], "title": "归档材料", "priority": "P2"}).json()["id"]


MEMORY = {"type": "save_memory", "agent_key": "navi", "category": "fact", "content": "报价用人民币"}
DAY = "2037-05-08"


def test_changed_task_rolls_back_other_reversals_and_keeps_the_receipt(owner, plan):
    tid = task(owner)
    path = plan({"type": "update_task", "task_id": tid, "priority": "p1", "estimate_min": 90}, MEMORY)
    _, memory = decide(owner, path)["action_results"]
    assert owner.patch(f"/api/tasks/{tid}", {"estimate_min": 105}).status_code == 200
    before = owner.get(path).json()
    decide(owner, path, "dismiss", 409)
    assert owner.get(path).json() == before
    assert any(m["id"] == memory["id"] for m in owner.get("/api/memories").json())
    changed = owner.get(f"/api/tasks/{tid}/details").json()["task"]
    assert changed["estimate_min"] == 105 and changed["priority"] == "P0"


def test_undo_only_reverts_task_fields_actually_changed(owner, plan):
    tid = task(owner)
    path = plan({"type": "update_task", "task_id": tid, "priority": "p1"})
    decide(owner, path)
    assert owner.patch(f"/api/tasks/{tid}", {"estimate_min": 105}).status_code == 200
    decide(owner, path, "dismiss")
    changed = owner.get(f"/api/tasks/{tid}/details").json()["task"]
    assert changed["estimate_min"] == 105 and changed["priority"] == "P2"
    assert not owner.get(path).json()["meta"].get("ui_intents")
    decide(owner, path, "dismiss", 409)
    decide(owner, path, "approve", 409)


@pytest.mark.parametrize(("locale", "detail"), [("zh", "旧回执"), ("en", "older receipt")])
def test_legacy_full_row_undo_has_no_safe_baseline_but_manual_edits_work(owner, plan, locale, detail):
    tid = task(owner)
    path = plan({"type": "update_task", "task_id": tid, "priority": "p1"})
    legacy = {"kind": "restore_task_fields", "task_id": tid,
              "prev": {"status": "backlog", "priority": "P2", "estimate_min": 30, "due_date": ""}}
    decide(owner, path)
    with db.get_db() as conn:
        conn.execute("UPDATE agent_messages SET applied_refs_json=? WHERE id=?",
                     (json.dumps([{"index": 0, "undo": legacy}]), int(path.split("/")[-1])))
    assert owner.patch("/api/me/preferences", {"locale": locale}).status_code == 200
    assert detail in decide(owner, path, "dismiss", 409)["detail"]
    assert owner.get(f"/api/tasks/{tid}/details").json()["task"]["priority"] == "P0"
    assert owner.patch(f"/api/tasks/{tid}", {"priority": "P2"}).status_code == 200
    assert owner.get(f"/api/tasks/{tid}/details").json()["task"]["priority"] == "P2"


def test_approval_skips_stale_target_and_undo_reports_only_actual_work(owner, plan):
    tid = task(owner)
    path = plan({"type": "update_task", "task_id": tid, "priority": "p1"}, MEMORY)
    assert owner.patch(f"/api/tasks/{tid}", {"priority": "P1"}).status_code == 200
    result = decide(owner, path)
    assert [r["status"] for r in result["action_results"]] == ["skipped", "applied"]
    assert "已完成 1 项" in owner.get(path).json()["content"]["zh"]
    restored = decide(owner, path, "dismiss")
    assert [r["status"] for r in restored["action_results"]] == ["skipped", "undone"]
    message = owner.get(path).json()
    assert "已撤销 1 项" in message["content"]["zh"] and "已跳过 1 项" in message["content"]["zh"]
    assert owner.get(f"/api/tasks/{tid}/details").json()["task"]["priority"] == "P1"


def test_changes_from_the_same_approval_do_not_stale_the_next_step(owner, plan):
    tid = task(owner)
    path = plan({"type": "update_task", "task_id": tid, "estimate_min": 90},
                {"type": "update_task", "task_id": tid, "priority": "p1"})
    assert [r["status"] for r in decide(owner, path)["action_results"]] == ["applied", "applied"]
    changed = owner.get(f"/api/tasks/{tid}/details").json()["task"]
    assert (changed["estimate_min"], changed["priority"]) == (90, "P0")
    decide(owner, path, "dismiss")
    original = owner.get(f"/api/tasks/{tid}/details").json()["task"]
    assert (original["estimate_min"], original["priority"]) == (30, "P2")


def test_edited_memory_blocks_the_whole_reversal(owner, plan):
    path = plan(MEMORY, {"type": "create_task", "title": "报价", "priority": "p2"})
    memory, created = decide(owner, path)["action_results"]
    assert owner.patch(f"/api/memories/{memory['id']}", {"content": "已更正为美元"}).status_code == 200
    decide(owner, path, "dismiss", 409)
    assert owner.get(f"/api/tasks/{created['id']}/details").status_code == 200
    assert any(m["content"] == "已更正为美元" for m in owner.get("/api/memories").json())


def test_yesterdays_habit_proposal_never_marks_today(owner, plan, monkeypatch):
    uid = owner.get("/api/state").json()["user"]["id"]
    with db.get_db() as conn:
        hid = conn.execute("SELECT id FROM habits WHERE user_id=? LIMIT 1", (str(uid),)).fetchone()[0]
    monkeypatch.setattr(timezones, "today_in", lambda *_: DAY)
    path = plan({"type": "toggle_habit", "habit_id": hid, "done": True})
    monkeypatch.setattr(timezones, "today_in", lambda *_: "2037-05-09")
    assert decide(owner, path)["action_results"][0]["status"] == "skipped"
    with db.get_db() as conn:
        assert not conn.execute("SELECT 1 FROM habit_logs WHERE habit_id=? AND log_date>=?", (hid, DAY)).fetchone()


def test_deleted_block_restore_requires_available_slot_and_keeps_original_id(owner, plan):
    slot = {"date": DAY, "start": "09:00", "end": "09:45", "title": "核对报价"}
    bid = owner.post("/api/schedule/blocks", slot).json()["id"]
    path = plan({"type": "delete_block", "block_id": bid})
    assert not decide(owner, path)["ui_intents"]
    assert not owner.get(path).json()["meta"].get("ui_intents")
    other = owner.post("/api/schedule/blocks", {**slot, "title": "另有安排"}).json()["id"]
    decide(owner, path, "dismiss", 409)
    assert owner.delete(f"/api/schedule/blocks/{other}").status_code == 200
    decide(owner, path, "dismiss")
    blocks = owner.get("/api/state?schedule_date=" + DAY).json()["schedule"]
    assert [b["id"] for b in blocks if b["title"]["zh"] == slot["title"]] == [bid]


def test_stale_deletion_never_removes_the_rescheduled_block(owner, plan):
    bid = owner.post("/api/schedule/blocks", {"date": DAY, "start": "10:00", "end": "10:30", "title": "复盘"}).json()["id"]
    path = plan({"type": "delete_block", "block_id": bid})
    assert owner.patch(f"/api/schedule/blocks/{bid}", {"start": "12:00", "end": "12:30"}).status_code == 200
    result = decide(owner, path)
    assert not result["action_state"] and result["action_results"][0]["status"] == "skipped"
    with db.get_db() as conn:
        assert conn.execute("SELECT start_time FROM schedule_blocks WHERE id=?", (bid,)).fetchone()[0] == "12:00"


@pytest.mark.parametrize(("key", "action"), [
    ("task_id", {"type": "create_task", "title": "复盘", "priority": "p2"}),
    ("block_id", {"type": "create_block", "title": "复盘", "date": DAY, "kind": "deep",
                  "start_time": "10:00", "end_time": "10:30"}),
])
def test_later_focus_record_cannot_be_detached_by_undo(owner, plan, key, action):
    path = plan(action)
    result, = decide(owner, path)["action_results"]
    session = owner.post("/api/schedule/focus-sessions", {"title": "复盘", key: result["id"]})
    assert session.status_code == 201, session.text
    decide(owner, path, "dismiss", 409)
    with db.get_db() as conn:
        record = conn.execute("SELECT * FROM focus_sessions WHERE id=?", (session.json()["session"]["id"],)).fetchone()
        assert int(record[key]) == result["id"]


def test_readback_failure_rolls_back_every_write_and_keeps_pending_receipt(owner, plan, monkeypatch):
    path = plan(MEMORY, {"type": "create_task", "title": "核对报价", "priority": "p2"})
    pending = owner.get(path).json()
    before = owner.get("/api/memories").json()
    add_task = seed.add_task

    def wrong_title(conn, *args, **kwargs):
        tid = add_task(conn, *args, **kwargs)
        conn.execute("UPDATE tasks SET title_zh='错误标题' WHERE id=?", (tid,))
        return tid

    with monkeypatch.context() as patch:
        patch.setattr(seed, "add_task", wrong_title)
        decide(owner, path, "approve", 409)
    assert owner.get(path).json() == pending
    assert owner.get("/api/memories").json() == before
    with db.get_db() as conn:
        assert not conn.execute("SELECT 1 FROM tasks WHERE title_zh='错误标题'").fetchone()
    assert all(r["status"] == "applied" for r in decide(owner, path)["action_results"])


def test_auto_readback_mismatch_never_leaves_partial_writes_or_success_run(owner, monkeypatch):
    before = gear(owner, "autopilot")
    monkeypatch.setattr(llm, "try_live_plan", lambda *a, **kw: None)
    create = seed.add_task

    def wrong_second_title(conn, *args, **kwargs):
        tid = create(conn, *args, **kwargs)
        conn.execute("UPDATE tasks SET title_zh='错误标题' WHERE id=? AND title_zh='复核合同'", (tid,))
        return tid

    monkeypatch.setattr(seed, "add_task", wrong_second_title)
    response = owner.post("/api/chat/send", {"message": "创建任务：整理报价；创建任务：复核合同", "request_id": uuid4().hex})
    assert response.status_code == 409, response.text
    after = owner.get("/api/state").json()
    assert before["tasks"] == after["tasks"] and before["autopilot_runs"] == after["autopilot_runs"]


def test_trip_created_by_chat_cannot_be_undone_over_new_user_data(owner, plan):
    path = plan({"type": "create_trip", "title": "出差", "destination": "东京",
                 "start_date": DAY, "end_date": "2037-05-11", "timezone": "Asia/Tokyo"})
    pid = decide(owner, path)["action_results"][0]["id"]
    assert owner.post(f"/api/trips/{pid}/todos", {"title": "自行补充"}).status_code == 201
    decide(owner, path, "dismiss", 409)
    with db.get_db() as conn:
        assert conn.execute("SELECT title FROM trip_todos WHERE project_id=?", (pid,)).fetchone()[0] == "自行补充"


def test_trip_dates_expanded_within_same_plan_can_still_undo(owner, plan):
    path = plan({"type": "create_trip", "title": "出差", "destination": "东京",
                 "start_date": DAY, "end_date": "2037-05-11", "timezone": "Asia/Tokyo"},
                {"type": "create_trip_item", "trip_id": "new", "kind": "activity", "title": "会面", "date": "2037-05-12"})
    assert all(r["status"] == "applied" for r in decide(owner, path)["action_results"])
    assert all(r["status"] == "undone" for r in decide(owner, path, "dismiss")["action_results"])


def test_edited_trip_item_survives_attempt_to_reverse_group(owner, plan):
    path = plan({"type": "create_trip", "title": "出差", "destination": "东京",
                 "start_date": DAY, "end_date": "2037-05-11", "timezone": "Asia/Tokyo"},
                {"type": "create_trip_item", "trip_id": "new", "kind": "activity", "title": "会面", "date": DAY})
    _, item = decide(owner, path)["action_results"]
    assert owner.patch(f"/api/trips/items/{item['id']}", {"title": "会面已改时间"}).status_code == 200
    decide(owner, path, "dismiss", 409)
    with db.get_db() as conn:
        assert conn.execute("SELECT title_zh FROM trip_items WHERE id=?", (item["id"],)).fetchone()[0] == "会面已改时间"


def test_auto_undo_updates_one_result_and_replay_after_each_success(owner, monkeypatch):
    gear(owner, "autopilot")
    monkeypatch.setattr(llm, "try_live_plan", lambda *a, **kw: None)
    text = "创建任务：整理报价；创建任务：复核合同，顺便记住报价用人民币"
    req = uuid4().hex
    reply = send(owner, text, request_id=req)
    path = f"/api/chat/messages/{reply['id']}"
    first, second, note = reply["action_results"]
    runs = owner.get("/api/state").json()["autopilot_runs"]

    def undo_url(key, result):
        run = next(r for r in runs if r["undo_payload"].get(key) == result["id"])
        assert not any(k.startswith("_") for k in run["undo_payload"])
        return f"/api/agents/runs/{run['id']}/undo"

    url = undo_url("task_id", first)
    with ThreadPoolExecutor(2) as pool:
        outcomes = list(pool.map(owner.post, [url, url]))
    assert sorted(r.status_code for r in outcomes) == [200, 409]
    res = owner.get(path).json()
    assert [r["status"] for r in res["action_results"]] == ["undone", "applied", "applied"]
    assert "已完成 2 项" in res["content"]["zh"] and "已撤销 1 项" in res["content"]["zh"]
    assert {i["target_id"] for i in res["meta"]["ui_intents"]} == {second["id"], note["id"]}
    assert send(owner, text, request_id=req) == res
    assert owner.post(undo_url("task_id", second)).status_code == 200
    assert owner.post(undo_url("memory_id", note)).status_code == 200
    final = owner.get(path).json()
    assert all(r["status"] == "undone" for r in final["action_results"])
    assert "已撤销 3 项" in final["content"]["zh"] and not final["meta"].get("ui_intents")
