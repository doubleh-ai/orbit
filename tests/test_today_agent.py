"""Cross-surface checks for Today, conversational commands and retry behaviour."""

import json
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from threading import Event

from server import agent_brain, db, llm, schedule
from test_orbit_api import app, owner  # noqa: F401


def test_chat_clock_is_local_even_for_a_different_query_day(owner, monkeypatch):
    uid = owner.get("/api/state").json()["user"]["id"]

    def late_evening(tz):
        assert tz == "Asia/Tokyo"
        return {"date": "2026-12-31", "local_time": "23:58"}

    monkeypatch.setattr(agent_brain.timezones, "tz_snapshot", late_evening)
    with db.get_db() as conn:
        conn.execute("UPDATE users SET home_timezone='Asia/Tokyo' WHERE id=?", (uid,))
        context = agent_brain.build_user_context(conn, uid, "zh", "navi", "明天的待办有哪些")
    assert (context["today"], context["local_time"], context["timezone"]) == ("2026-12-31", "23:58", "Asia/Tokyo")
    assert context["query_date"] == "2027-01-01"


def test_today_is_independent_and_snooze_reversible(owner):
    state = owner.get("/api/state").json()
    alt = owner.get("/api/state?schedule_date=2034-08-11").json()
    assert alt["today_schedule"] == state["schedule"]
    assert alt["today_capacity"] == state["capacity"]
    item = state["triage"][0]["id"]
    url = f"/api/triage/{item}"
    assert owner.post(url + "/decide", {"action": "snooze", "snooze_minutes": 0}).status_code == 422
    assert owner.post(url + "/decide", {"action": "snooze"}).status_code == 200
    snoozed = owner.get("/api/state").json()["snoozed"]
    assert any(t["id"] == item and 3500 < t["wake_at"] - time.time() <= 3600 for t in snoozed)
    assert owner.post(url + "/wake").status_code == 200
    assert owner.post(url + "/wake").status_code == 404
    owner.post(url + "/decide", {"action": "snooze"})
    with db.get_db() as conn:
        conn.execute("UPDATE triage_items SET wake_at=1 WHERE id=?", (item,))
    assert sum(t["id"] == item for t in owner.get("/api/state").json()["triage"]) == 1


def test_requests_exactly_one_write_with_stream_replay_and_undo_after_edit(owner):
    key = "1" * 32
    payload = {"message": "新建任务：只写一次", "request_id": key, "cabin": "work"}
    original = owner.post("/api/chat/send", payload).json()
    stream = owner.post("/api/chat/stream", payload)
    packet = json.loads(stream.text.removeprefix("data: "))
    assert packet["type"] == "done" and packet["replayed"]
    assert packet["messages"] == original["messages"]
    assert owner.post("/api/chat/send", dict(payload, message="改一件事")).status_code == 409
    assert owner.post(f"/api/chat/requests/{key}/cancel").json()["status"] == "committed"
    with db.get_db() as conn:
        row, = conn.execute("SELECT id FROM tasks WHERE title_zh='只写一次'")
        conn.execute("UPDATE tasks SET title_zh='改过的任务' WHERE id=?", (row["id"],))
    run = next(r for r in owner.get("/api/state").json()["autopilot_runs"] if r["undo_payload"].get("task_id") == row["id"])
    assert owner.post(f"/api/agents/runs/{run['id']}/undo").status_code == 409
    with db.get_db() as conn:
        assert conn.execute("SELECT id FROM tasks WHERE title_zh='改过的任务'").fetchone()


def test_stop_while_planning_prevents_commit(owner, monkeypatch):
    entered, release = Event(), Event()

    def delayed(*args, **kwargs):
        entered.set()
        assert release.wait(5)

    monkeypatch.setattr(llm, "try_live_plan", delayed)
    key = "2" * 32
    payload = {"message": "创建任务：暂停后不写入", "request_id": key}
    with ThreadPoolExecutor() as pool:
        running = pool.submit(owner.post, "/api/chat/stream", payload)
        try:
            assert entered.wait(4)
            assert owner.post(f"/api/chat/requests/{key}/cancel").json()["status"] == "cancelled"
        finally:
            release.set()
        assert "chat request cancelled" in running.result().text
    assert owner.post("/api/chat/send", payload).status_code == 409
    with db.get_db() as conn:
        assert not conn.execute("SELECT id FROM tasks WHERE title_zh='暂停后不写入'").fetchone()


def test_personal_reminder_in_app_only_and_cancel_restore(owner):
    payload = {"message": "我到京都了，机场快线 1200 日元，提醒我一小时后联系 Lin，别发到群里。", "cabin": "trips"}
    result = owner.post("/api/chat/send", payload).json()["messages"][-1]
    assert all(word in result["content"]["zh"] for word in ("京都", "费用尚未录入", "私人提醒", "仅应用内"))
    assert result["action"] is None
    item, = [row for row in owner.get("/api/state").json()["snoozed"] if row["kind"] == "personal_reminder"]
    assert item["title"]["zh"] == "联系 Lin"
    assert 3550 < item["wake_at"] - time.time() <= 3600
    trash = owner.post(f"/api/triage/{item['id']}/decide", {"action": "dismiss"}).json()["trash_id"]
    assert owner.post(f"/api/trash/{trash}/restore").status_code == 200
    assert item in owner.get("/api/state").json()["snoozed"]


def test_no_write_for_negatives_and_no_private_history_in_router(owner):
    for text in ("取消明天上午的会议", "只告诉我明天的飞机，别录入", "别再加任务了", "我今天太累了，别安排会议"):
        msg = owner.post("/api/chat/send", {"message": text, "cabin": "trips"}).json()["messages"][-1]
        assert msg["action"] is None and not msg["action_results"]
    marker = "sample-private-marker"
    owner.post("/api/chat/send", {"message": marker, "mode": "direct", "target": "iggy"})
    owner.post("/api/memories", {"content": marker, "agent_key": "iggy"})
    uid = owner.get("/api/state").json()["user"]["id"]
    with db.get_db() as conn:
        for mode in ("roundtable", "router"):
            assert marker not in str(agent_brain.build_chat_history_window(conn, uid, mode, "navi", "zh"))
        assert marker not in str(agent_brain.build_user_context(conn, uid, "zh", "forge"))
        assert marker in str(agent_brain.build_user_context(conn, uid, "zh", "iggy"))
        assert not conn.execute("SELECT id FROM llm_ledger WHERE summary LIKE ?", (f"%{marker}%",)).fetchone()


def test_temporary_rules_reflow_and_capacity(owner):
    state = owner.get("/api/state").json()
    uid = state["user"]["id"]
    today = date.fromisoformat(state["today"])
    assert agent_brain.requested_day("后天下午", today) == today + timedelta(days=2)
    tuesday = today + timedelta(days=8 - today.weekday())
    day = tuesday.isoformat()
    owner.post("/api/memories", {"content": "下周二 12:00-13:00 不排会"})
    with db.get_db() as conn:
        # Next Tuesday can also be the first travel day of the demo trip.
        # Keep this test specific to the temporary rule and the two meetings.
        conn.execute("UPDATE projects SET status='cancelled' WHERE owner_id=? AND slug='kyoto-winter'", (uid,))
        assert (720, 780) in schedule.memory_blocked_windows(conn, uid, day)
        assert (720, 780) not in schedule.memory_blocked_windows(conn, uid, (tuesday + timedelta(days=7)).isoformat())
    owner.post("/api/schedule/blocks", {"date": day, "start": "11:30", "end": "12:00", "title": "午间"})
    with db.get_db() as conn:
        from server.seed import add_block
        add_block(conn, uid, day, "11:30", "12:00", "会议", "Meeting", "human", "meeting")
    preview = owner.post(f"/api/schedule/reflow?date={day}&dry_run=true").json()["changes"]
    assert preview[0]["new_start"] == "13:00"
    assert owner.post(f"/api/schedule/reflow?date={day}").json()["changes"] == preview
    assert owner.post("/api/schedule/reflow?date=2030-02-30").status_code == 422
    task = next(t for t in state["tasks"] if t["status"] == "backlog")
    result = owner.post("/api/rituals/kickoff", {"capacity_hours": 1, "task_ids": [task["id"]]}).json()
    assert result["slotted"] == 0
    assert next(t for t in owner.get("/api/state").json()["tasks"] if t["id"] == task["id"])["status"] == "backlog"
    owner.post("/api/rituals/shutdown", {"enable_dnd": False, "roll_unfinished": False})
    assert "已关闭" in next(t for t in owner.get("/api/state").json()["triage"] if t["kind"] == "shutdown")["title"]["zh"]


def test_reflow_never_offers_a_past_slot(owner, monkeypatch):
    uid = owner.get("/api/state").json()["user"]["id"]
    with db.get_db() as conn:
        afternoon = schedule._local_now(conn, uid).replace(hour=16, minute=4)
    monkeypatch.setattr(schedule, "_local_now", lambda *args: afternoon)
    changes = owner.post("/api/schedule/reflow?dry_run=true").json()["changes"]
    assert changes and all(change["new_start"] >= "16:15" for change in changes)
    assert all(slot["start"] >= "16:15" for slot in owner.get("/api/state").json()["free_slots"])
