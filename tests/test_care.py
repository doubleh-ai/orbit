"""Regressions for time-limited memory, guarded decisions and notification receipts."""
from datetime import date, timedelta
import time
from urllib.error import URLError

from test_orbit_api import app, owner
from server import agent_brain, db, heartbeat, notify, schedule, seed


def test_focus_end_or_absolute_time_wakes_once_and_drops_obsolete(owner):
    uid = owner.get("/api/state").json()["user"]["id"]
    with db.get_db() as conn:
        ids = [seed.add_triage(conn, uid, "action", "navi", "note", "提示", "Test", payload=p)
               for p in ({}, {}, {"task_id": 9999999})]
    for i, item in enumerate(ids):
        data = {"wake_on_focus": True} if not i else {"wake_at": int(time.time()) + 60}
        assert owner.post(f"/api/triage/{item}/decide", {"action": "snooze", **data}).status_code == 200
    assert owner.post("/api/schedule/focus-sessions", {"title": "work", "status": "cancelled"}).status_code == 201
    assert {card["id"] for card in owner.get("/api/state").json()["snoozed"]} == set(ids[:2])
    assert owner.post("/api/schedule/focus-sessions", {"title": "work"}).status_code == 201
    with db.get_db() as conn:
        conn.execute("UPDATE triage_items SET wake_at=1 WHERE id=?", (ids[1],))
        assert heartbeat.wake_due_items(conn, uid) == 1
        assert heartbeat.wake_due_items(conn, uid) == 0
    cards = {c["id"]: c for c in owner.get("/api/state").json()["triage"]}
    assert not cards[ids[0]]["missed"] and cards[ids[1]]["missed"] and ids[2] not in cards


def test_milestone_approval_can_edit_but_never_clobber(owner):
    state = owner.get("/api/state").json()
    uid = state["user"]["id"]
    card = next(c for c in state["triage"] if c["kind"] == "milestone_approval")
    task = card["task_id"]
    with db.get_db() as conn:
        duplicate = seed.add_triage(conn, uid, "action", "forge", "milestone_approval", "改期", "Reschedule",
                                    payload={"task_id": task, "new_due": card["new_due"]})
    assert owner.post(f"/api/triage/{card['id']}/decide", {"action": "approve", "new_due": "2044-04-12"}).status_code == 200
    assert owner.post(f"/api/triage/{duplicate}/decide", {"action": "approve"}).status_code == 409
    with db.get_db() as conn:
        assert conn.execute("SELECT due_date FROM tasks WHERE id=?", (task,)).fetchone()[0] == "2044-04-12"


def test_private_project_scope_soft_rules_and_temporary_exception(owner):
    state = owner.get("/api/state").json()
    uid = state["user"]["id"]
    pid = next(p["id"] for p in state["projects"] if p["domain"] == "work")
    day = (date.fromisoformat(state["today"]) + timedelta(days=60)).isoformat()
    def remember(content, **kw):
        ret = owner.post("/api/memories", {"content": content, "agent_key": "atlas", **kw})
        assert ret.status_code == 201, ret.text
        return ret.json()["id"]

    key = remember("仅限项目内的特别事项", scope="project", project_id=pid)
    remember("每天 12:00-13:00 午休")
    remember("尽量不早起")
    remember(f"{day} 12:15-12:45 可以开会", exception=True)
    today_only = remember("once only", scope="once")
    with db.get_db() as conn:
        def visible(seat, project):
            return {m["id"] for m in agent_brain.active_memories(conn, uid, seat, project, day)}
        assert key in visible("tempo", pid)
        assert today_only not in visible("tempo", pid)
        assert key not in visible("forge", pid) | visible("tempo", None)
        assert schedule.is_slot_free(conn, uid, day, "12:20", "12:40")
        assert not schedule.is_slot_free(conn, uid, day, "12:10", "12:30")
        assert schedule.find_free_slots(conn, uid, day, 30)[0]["start"] == "10:00"
        assert schedule.is_slot_free(conn, uid, day, "09:00", "09:30")
        conn.execute("DELETE FROM project_members WHERE project_id=? AND user_id=?", (pid, uid))
        assert key not in visible("tempo", pid)


def test_channel_retry_only_for_known_non_submission_and_no_repeat(owner, monkeypatch):
    uid = owner.get("/api/state").json()["user"]["id"]
    calls = []
    def handler(req, timeout):
        calls.append(req.full_url)
        if "refused" in req.full_url and len(calls) == 1:
            raise URLError(ConnectionRefusedError())
        if "timeout" in req.full_url:
            raise TimeoutError()
        class Response:
            status = 200
            def read(self, limit):
                return b'{"code":200}'
            def __enter__(self):
                return self
            def __exit__(self, *_):
                pass
        return Response()
    monkeypatch.setattr("server.notification_http.post", handler)
    with db.get_db() as conn:
        user = dict(conn.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone())
        conn.execute("DELETE FROM notification_channels WHERE user_id=?", (uid,))
        for url in ["refused", "timeout", "ok"]:
            conn.execute("INSERT INTO notification_channels(user_id,provider,label,enabled,webhook_url) VALUES(?,?,?,1,?)",
                         (uid, "bark", url, f"https://{url}.invalid/secret"))
        result = notify.dispatch_notification(conn, user, "hello", "body", force=True)
        assert [r["status"] for r in result["results"]] == ["accepted", "delivery_unknown", "accepted"]
        assert len(calls) == 4 and result["dispatched"] == 2
        assert conn.execute("SELECT count(*) FROM notification_logs WHERE detail LIKE '%secret%'").fetchone()[0] == 0
        assert conn.execute("SELECT count(*) FROM notification_logs WHERE status='retry_pending'").fetchone()[0] == 1


def test_hold_and_digest_only_current_information(owner, monkeypatch):
    uid = owner.get("/api/state").json()["user"]["id"]
    policy = {"urgent": "none", "summary_only": False}
    assert owner.patch("/api/notifications/policy", policy).status_code == 200
    assert owner.get("/api/state").json()["notification_policy"] == policy
    snap = {"date": "2031-02-01", "local_time": "01:00"}
    monkeypatch.setattr(notify.timezones, "tz_snapshot", lambda zone: snap)
    with db.get_db() as conn:
        user = dict(conn.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone())
        user["quiet_hours"] = "23:00-07:00"
        for _ in range(2):
            result = notify.dispatch_notification(conn, user, "stale", "private", tier="action")
            assert result["held"] and result["dispatched"] == 0
        assert not notify.flush_holds(conn, user)
        snap["local_time"] = "09:00"
        assert notify.flush_holds(conn, user)
        assert not notify.flush_holds(conn, user)
        item, = conn.execute("SELECT * FROM triage_items WHERE kind='notification_digest'")
        assert "private" not in str(dict(item)) and "stale" not in str(dict(item))


def test_absolute_reminder_in_specified_zone_and_dst_fold():
    from datetime import datetime
    from server.personal_requests import reminder
    now = datetime.fromisoformat("2026-10-31T23:00:00+00:00")
    request = reminder("日本时间明天上午九点提醒我联系 Lin", "Europe/London", now)
    assert request.title == "联系 Lin" and request.when.isoformat() == "2026-11-02T09:00:00+09:00"
    assert reminder("纽约时间明天01:30提醒我出发", "Asia/Tokyo", now).when is None


def test_approval_rechecks_capacity_after_proposal(owner):
    state = owner.get("/api/state").json()
    uid = state["user"]["id"]
    day = (date.fromisoformat(state["today"]) + timedelta(days=120)).isoformat()
    with db.get_db() as conn:
        card = seed.add_triage(conn, uid, "action", "tempo", "schedule_proposal", "专注", "Focus",
                               payload={"date": day, "start": "14:00", "end": "15:00", "block_kind": "focus",
                                        "title_zh": "专注", "title_en": "Focus"})
        conn.execute("UPDATE users SET daily_capacity_hours=1 WHERE id=?", (uid,))
        seed.add_block(conn, uid, day, "09:00", "10:00", "已排", "Existing", "human", "focus")
    assert owner.post(f"/api/triage/{card}/decide", {"action": "approve"}).status_code == 409
    with db.get_db() as conn:
        assert schedule.planned_hours(conn, uid, day) == 1
        assert conn.execute("SELECT status FROM triage_items WHERE id=?", (card,)).fetchone()[0] == "pending"
