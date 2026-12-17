"""A single per-account timer, checked against stored sessions and reminder state."""
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from server import db, notify, seed
from test_orbit_api import app, owner, register

PATH = "/api/schedule/focus-timer"


def change(user, action, previous, **values):
    body = {"action": action, "revision": previous["revision"], **values}
    if previous.get("active"):
        body["id"] = previous["active"]["id"]
    return user.post(PATH, body)


def begin(user, **links):
    snapshot = user.get(PATH).json()["timer"]
    response = change(user, "start", snapshot, title="Writing", planned_min=15, **links)
    assert response.status_code == 200, response.text
    return response.json()["timer"]


def age(uid, seconds):
    with db.get_db() as conn:
        conn.execute("UPDATE focus_timers SET started_ms=started_ms-?,resumed_ms=resumed_ms-? WHERE user_id=?",
                     (seconds * 1000, seconds * 1000, uid))


def test_only_one_timer_and_one_log_even_if_finish_is_replayed(app, owner):
    other = register(app, "clock-member")
    try:
        uid = owner.get("/api/me").json()["user"]["id"]
        first = begin(owner)
        sid = first["active"]["id"]
        stale = {"revision": 0}
        assert change(owner, "start", stale, title="Later", planned_min=30).status_code == 409
        assert other.get("/api/state").json()["focus_timer"] == {"revision": 0, "active": None}
        assert change(other, "finish", first).status_code == 409
        age(uid, 75)
        paused = change(owner, "pause", first).json()["timer"]
        assert paused["active"]["running"] is False
        age(uid, 300)
        current = owner.get(PATH).json()["timer"]
        assert current["active"]["remaining_ms"] == paused["active"]["remaining_ms"]
        assert change(owner, "discard", first).status_code == 409
        resumed = change(owner, "resume", paused).json()["timer"]
        age(uid, 50)
        saved = change(owner, "finish", resumed).json()["session"]
        assert saved["id"] == sid and saved["actual_min"] == 2
        replacement = begin(owner)
        late = change(owner, "finish", resumed).json()
        assert late["session"] == saved and late["timer"]["active"]["id"] == replacement["active"]["id"]
        assert owner.get(PATH + "?receipt=" + sid).json()["session"] == saved
        assert other.get(PATH + "?receipt=" + sid).json()["session"] is None
        assert change(owner, "discard", replacement).json()["timer"]["active"] is None
        assert change(owner, "start", stale, title="Delayed", planned_min=25).status_code == 409
        sessions = owner.get("/api/state").json()["focus_summary"]["recent_sessions"]
        assert [entry for entry in sessions if entry["id"] == sid] == [saved]
        with db.get_db() as conn:
            assert conn.execute("SELECT title FROM focus_timers WHERE user_id=?", (uid,)).fetchone()[0] is None
    finally:
        other.close()


def test_paused_minutes_stay_on_the_day_of_the_pause(owner):
    state = owner.get("/api/state").json()
    user = state["user"]
    timer = begin(owner)
    age(user["id"], 121)
    paused = change(owner, "pause", timer).json()["timer"]
    zone = ZoneInfo(user["home_timezone"])
    yesterday = (datetime.now(zone) - timedelta(days=1)).replace(hour=23, minute=55)
    stamp = int(yesterday.timestamp() * 1000)
    with db.get_db() as conn:
        conn.execute("UPDATE focus_timers SET started_ms=?,paused_ms=? WHERE user_id=?",
                     (stamp - 121000, stamp, user["id"]))
    session = change(owner, "finish", paused).json()["session"]
    assert session["actual_min"] == 2
    assert datetime.fromisoformat(session["ended_at"]).astimezone(zone).date() == yesterday.date()
    assert owner.get("/api/state").json()["focus_summary"]["today_focus_min"] == state["focus_summary"]["today_focus_min"]


def test_focus_alarm_expires_before_manual_logging_and_cannot_wake_new_snooze(owner):
    uid = owner.get("/api/me").json()["user"]["id"]
    with db.get_db() as conn:
        item = seed.add_triage(conn, uid, "action", "navi", "note", "提醒", "Review", payload={})
    decide = f"/api/triage/{item}/decide"
    snooze = {"action": "snooze", "wake_on_focus": True}
    assert owner.post(decide, snooze).status_code == 200
    timer = begin(owner)
    age(uid, 70)
    paused = change(owner, "pause", timer).json()["timer"]
    with db.get_db() as conn:
        assert not notify._in_active_focus(conn, uid, "2000-01-01", "10:00")
    change(owner, "discard", paused)
    assert item in [row["id"] for row in owner.get("/api/state").json()["snoozed"]]
    timer = begin(owner)
    with db.get_db() as conn:
        assert notify._in_active_focus(conn, uid, "2000-01-01", "10:00")
    age(uid, 999)
    with db.get_db() as conn:
        # Move the original snooze with the clock, before the timer's deadline.
        conn.execute("UPDATE triage_items SET focus_after=focus_after-999 WHERE id=?", (item,))
        assert not notify._in_active_focus(conn, uid, "2000-01-01", "10:00")
    from server.app import _trip_notification_pass
    assert _trip_notification_pass()
    with db.get_db() as conn:
        assert conn.execute("SELECT status FROM triage_items WHERE id=?", (item,)).fetchone()[0] == "pending"
        assert not conn.execute("SELECT 1 FROM focus_sessions WHERE id=?", (timer["active"]["id"],)).fetchone()
    assert owner.post(decide, snooze).status_code == 200
    assert change(owner, "pause", timer).status_code == 409
    assert change(owner, "finish", timer).json()["session"]["actual_min"] == 15
    assert item in [row["id"] for row in owner.get("/api/state").json()["snoozed"]]
    last = begin(owner)
    assert change(owner, "finish", last).status_code == 200
    assert item in [row["id"] for row in owner.get("/api/state").json()["triage"]]


def test_timer_validates_task_and_detaches_deleted_links(owner, app):
    other = register(app, "clock-guest")
    try:
        pid = next(p["id"] for p in owner.get("/api/state").json()["projects"] if p["domain"] == "work")
        tid = owner.post("/api/tasks", {"title": "Private project note", "project_id": pid}).json()["id"]
        bid = owner.post("/api/schedule/blocks", {"title": "Editing", "start": "06:00", "end": "06:45",
                                                  "task_id": tid}).json()["id"]
        for links in ({"task_id": tid}, {"block_id": bid}):
            assert change(other, "start", {"revision": 0}, title="Test", planned_min=15, **links).status_code == 404
        assert change(owner, "start", {"revision": 0}, title="Test", planned_min=15, block_id=bid,
                      task_id=tid + 1).status_code == 422
        timer = begin(owner, block_id=bid)
        assert timer["active"]["task_id"] == tid
        with db.get_db() as conn:
            conn.execute("DELETE FROM schedule_blocks WHERE id=?", (bid,))
            conn.execute("DELETE FROM tasks WHERE id=?", (tid,))
        saved = change(owner, "finish", timer).json()["session"]
        assert saved["task_id"] is None and saved["block_id"] is None
    finally:
        other.close()


def test_timer_rechecks_session_after_waiting_for_write_lock(owner, monkeypatch):
    from server import app as backend

    timer = begin(owner)
    real_session = backend._session
    checked = []

    def logout_between_reads(request, conn):
        result = real_session(request, conn)
        if not checked:
            checked.append(True)
            conn.execute("DELETE FROM sessions WHERE token_hash=?", (result["token_hash"],))
        return result

    monkeypatch.setattr(backend, "_session", logout_between_reads)
    assert change(owner, "discard", timer).status_code == 401
    with db.get_db() as conn:
        assert conn.execute("SELECT 1 FROM focus_timers WHERE id=?", (timer["active"]["id"],)).fetchone()
