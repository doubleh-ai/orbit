"""Regression tests for one actionable reminder per uninterrupted period of inactivity."""

import json
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from threading import Barrier

import pytest

from server import db, heartbeat, seed
from test_orbit_api import app, register


class Clock(datetime):
    @classmethod
    def now(cls, tz=None):
        return cls.fromtimestamp(cls.instant, tz)


@pytest.fixture
def desk(app, monkeypatch):
    session = register(app, "work-desk")
    uid = session.get("/api/me").json()["user"]["id"]
    # 23:56 in the user's home time zone. Neither the day counter nor
    # the task revision changes on the first pass after midnight.
    monkeypatch.setattr(Clock, "instant", int(datetime(2026, 12, 14, 15, 56, tzinfo=UTC).timestamp()), raising=False)
    monkeypatch.setattr(heartbeat, "datetime", Clock)
    monkeypatch.setattr(seed, "_now", lambda: Clock.instant)
    with db.get_db() as conn:
        conn.execute("UPDATE users SET home_timezone='Asia/Shanghai' WHERE id=?", (uid,))
        conn.execute("UPDATE personal_agents SET autonomy_gear='copilot' WHERE user_id=? AND slug='forge'", (uid,))
        conn.execute("UPDATE tasks SET status='done' WHERE owner_id=?", (uid,))
        pid = seed.add_project(conn, uid, "desk", "工作", "Work", "", "", "")
        task = stalled(conn, pid)
    yield session, uid, pid, task
    session.close()


def stalled(conn, pid):
    tid = seed.add_task(conn, pid, "同名评审", "Review", status="in_progress")
    conn.execute("UPDATE tasks SET updated_at=? WHERE id=?", (Clock.instant - 3 * 86400 - 3600, tid))
    return tid


def inspect(uid):
    with db.get_db() as conn:
        return heartbeat.run_user_duties(conn, uid, agent_key="forge")


def cards(session, key="triage"):
    state = session.get("/api/state")
    assert state.status_code == 200, state.text
    return [r for r in state.json()[key] if r["kind"] == "duty_reminder" and r["agent"] == "forge"
            and "已停滞" in r["title"]["zh"]]


def test_midnight_does_not_create_a_second_card(desk):
    session, uid, _, task = desk
    inspect(uid)
    original, = cards(session)
    inspect(uid)
    assert cards(session) == [original]
    Clock.instant += 8 * 60
    inspect(uid)
    assert cards(session) == [original]
    Clock.instant += 86400
    inspect(uid)
    later, = cards(session)
    assert later["id"] == original["id"] and later["task_id"] == task
    assert "4 天" in later["title"]["zh"] and "4d" in later["title"]["en"]
    with db.get_db() as conn:
        assert conn.execute("SELECT count(*) FROM autopilot_runs WHERE user_id=? AND duty_key LIKE 'stalled_task:%'",
                            (uid,)).fetchone()[0] == 1

def legacy(conn, uid, pid, task, status="pending", *, day="2026-12-14", wake_at=None):
    item = seed.add_triage(conn, uid, "action", "forge", "duty_reminder", "旧提醒", "Old card",
                           payload={"duty_key": f"stalled_task:{task}:{day}"}, pid=pid)
    conn.execute("UPDATE triage_items SET status=?,wake_at=?,snooze_count=? WHERE id=?",
                 (status, wake_at, int(status == "snoozed"), item))
    return item


def decide(session, item, action, **options):
    res = session.post(f"/api/triage/{item}/decide", {"action": action, **options})
    assert res.status_code == 200, res.text


@pytest.mark.parametrize("action", ["approve", "dismiss"])
def test_legacy_decision_beats_inbox_duplicates_and_survives_login(desk, action):
    session, uid, pid, tid = desk
    with db.get_db() as conn:
        first = legacy(conn, uid, pid, tid)
        second = legacy(conn, uid, pid, tid, day="2026-12-15")
    decide(session, first, action)
    assert session.post(f"/api/triage/{second}/decide", {"action": "approve"}).status_code == 404
    Clock.instant += 86400
    with db.get_db() as conn:
        legacy(conn, uid, pid, tid, day="2026-12-16")
    inspect(uid)
    assert session.post("/api/auth/logout").is_success
    session.start(session.c.post("/api/auth/login", json={"username": "work-desk", "password": "correct-horse-1"}))
    assert not cards(session)
    with db.get_db() as conn:
        assert conn.execute("SELECT status FROM triage_items WHERE id=?", (first,)).fetchone()[0] == (
            "approved" if action == "approve" else "dismissed")
        assert heartbeat.reconcile_stalled(conn, uid) == 0


@pytest.mark.parametrize("status", ["dismissed", "approved", "snoozed"])
def test_legacy_action_precedes_unhandled_copies(desk, status):
    session, uid, pid, tid = desk
    with db.get_db() as conn:
        legacy(conn, uid, pid, tid)
        chosen = legacy(conn, uid, pid, tid, status, wake_at=4000000000 if status == "snoozed" else None)
        legacy(conn, uid, pid, tid, day="2026-12-15")
    inspect(uid)
    assert not cards(session)
    if status == "snoozed":
        item, = cards(session, "snoozed")
        assert (item["id"], item["wake_at"], item["snooze_count"]) == (chosen, 4000000000, 1)
        assert session.post(f"/api/triage/{chosen}/wake").json()["status"] == "pending"
        assert [i["id"] for i in cards(session)] == [chosen]
    with db.get_db() as conn:
        assert conn.execute("SELECT count(*) FROM triage_items WHERE user_id=? AND kind='duty_reminder' "
                            "AND project_id=?", (uid, pid)).fetchone()[0] == 3


@pytest.mark.parametrize("options", [{}, {"wake_at": 4000000000}, {"wake_on_focus": True}])
def test_snooze_then_due_once_across_midnight(desk, options):
    session, uid, pid, tid = desk
    inspect(uid)
    item, = cards(session)
    decide(session, item["id"], "snooze", **options)
    Clock.instant += 8 * 60
    with db.get_db() as conn:
        legacy(conn, uid, pid, tid, day="2026-12-15")
    inspect(uid)
    assert not cards(session)
    later, = cards(session, "snoozed")
    assert later["id"] == item["id"] and later["snooze_count"] == 1
    with db.get_db() as conn:
        if options.get("wake_on_focus"):
            assert heartbeat.wake_due_items(conn, uid, focus_end=4000000000) == 1
        else:
            conn.execute("UPDATE triage_items SET wake_at=unixepoch()-1 WHERE id=?", (later["id"],))
    assert [i["id"] for i in cards(session)] == [later["id"]]
    inspect(uid)
    assert len(cards(session)) == 1 and not cards(session, "snoozed")


def test_task_edit_renewal_and_completion(desk):
    session, uid, pid, tid = desk
    inspect(uid)
    first, = cards(session)
    with db.get_db() as conn:
        conn.execute("UPDATE tasks SET updated_at=? WHERE id=?", (Clock.instant + 1, tid))
    assert not cards(session)
    Clock.instant += 3 * 86400
    inspect(uid)
    assert not cards(session)
    Clock.instant += 1
    inspect(uid)
    second, = cards(session)
    assert second["id"] != first["id"] and second["task_id"] == tid
    decide(session, second["id"], "snooze")
    with db.get_db() as conn:
        conn.execute("UPDATE tasks SET status='done' WHERE id=?", (tid,))
    assert not cards(session, "snoozed") and not cards(session)


def test_simultaneous_inspections_and_distinct_tasks(desk):
    session, uid, pid, first = desk
    ready = Barrier(2)

    def runner():
        ready.wait(timeout=10)
        inspect(uid)

    with ThreadPoolExecutor(2) as pool:
        results = [pool.submit(runner) for _ in range(2)]
        for future in results:
            future.result(timeout=15)
    assert [c["task_id"] for c in cards(session)] == [first]
    with db.get_db() as conn:
        second = stalled(conn, pid)
    inspect(uid)
    assert {c["task_id"] for c in cards(session)} == {first, second}


@pytest.mark.parametrize("title", ["排期", ""])
def test_chat_replay_is_scoped_to_the_same_request_and_actions(desk, title):
    session, uid, pid, _ = desk

    def write(origin=None, text=title):
        plan = {
            "kind": "structured_plan", "user_message_id": origin,
            "queued": [{"index": 0, "action": {"type": "create_task", "title": text, "priority": "p3"}}],
            "results": [{"type": "create_task", "title": text, "status": "pending"}],
        }
        return conn.execute(
            "INSERT INTO agent_messages(user_id,project_id,mode,sender_kind,speaker_slug,content_zh,content_en,"
            "action_json,created_at) VALUES(?,?,'router',?,'navi','相同摘要','Same summary',?,?)",
            (uid, pid, "agent" if origin else "user", json.dumps(plan) if origin else "", Clock.instant),
        ).lastrowid

    with db.get_db() as conn:
        original = write()
        duplicate = write(original)
        latest = write(original)
        different_action = write(original, "其他操作")
        different_request = write(write())

    def inbox():
        return {row["message_id"] for row in session.get("/api/state").json()["followups"] if row["kind"] == "plan"}

    assert inbox() == {latest, different_action, different_request}
    accepted = session.post(f"/api/chat/messages/{latest}/action", {"action": "approve"})
    assert accepted.status_code == 200, accepted.text
    assert accepted.json()["action_results"][0]["status"] == ("applied" if title else "skipped")
    assert inbox() == {different_action, different_request}
    assert session.post(f"/api/chat/messages/{duplicate}/action", {"action": "approve"}).status_code in (404, 409)
    with db.get_db() as conn:
        assert conn.execute("SELECT COUNT(*) FROM tasks WHERE project_id=? AND title_zh=?", (pid, title)).fetchone()[0] == int(bool(title))


def test_membership_and_personal_stalls_do_not_cross_users(desk, app):
    owner, uid, pid, shared = desk
    other = register(app, "other-desk")
    try:
        other_uid = other.get("/api/me").json()["user"]["id"]
        with db.get_db() as conn:
            conn.execute("INSERT INTO project_members VALUES(?,?,'editor',?)", (pid, other_uid, Clock.instant))
            conn.execute("UPDATE personal_agents SET autonomy_gear='copilot' WHERE user_id=? AND slug='forge'", (other_uid,))
            private = stalled(conn, pid)
            conn.execute("UPDATE tasks SET project_id=NULL WHERE id=?", (private,))
        inspect(uid)
        inspect(uid)
        inspect(other_uid)
        assert {c["task_id"] for c in cards(owner)} == {shared, private}
        peer, = cards(other)
        assert peer["task_id"] == shared
        decide(owner, next(c["id"] for c in cards(owner) if c["task_id"] == shared), "dismiss")
        assert cards(other) == [peer]
        with db.get_db() as conn:
            conn.execute("UPDATE project_members SET role='viewer' WHERE project_id=? AND user_id=?", (pid, other_uid))
        assert not cards(other)
    finally:
        other.close()


def test_briefing_before_opening_today_sees_one_card_then_none(desk, monkeypatch):
    from server import notify

    _, uid, pid, tid = desk
    monkeypatch.setattr(notify, "dispatch_notification", lambda *args, **kwargs: {})
    with db.get_db() as conn:
        user = dict(conn.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone())
        baseline = notify._pending_count(conn, uid)
        legacy(conn, uid, pid, tid)
        legacy(conn, uid, pid, tid, day="2026-12-15")
        report = notify.build_morning_briefing(conn, user)
        assert f"{baseline + 1} pending approvals" in report["title"]["en"]
        conn.execute("UPDATE tasks SET status='done' WHERE id=?", (tid,))
        assert notify._pending_count(conn, uid) == baseline


def test_decision_from_an_older_stall_does_not_silence_new_stall(desk):
    session, uid, pid, tid = desk
    with db.get_db() as conn:
        previous = legacy(conn, uid, pid, tid, "dismissed")
        conn.execute("UPDATE tasks SET updated_at=? WHERE id=?", (Clock.instant + 2, tid))
    Clock.instant += 4 * 86400
    inspect(uid)
    current, = cards(session)
    assert current["task_id"] == tid and current["id"] != previous
    with db.get_db() as conn:
        conn.execute("UPDATE users SET home_timezone='America/New_York' WHERE id=?", (uid,))
    inspect(uid)
    assert cards(session) == [current]
