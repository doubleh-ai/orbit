"""Restoring a work task must preserve each member's own time and calendar."""
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from server import db, heartbeat
from test_orbit_api import app, owner, register


def _project(member):
    pid = member.post("/api/projects", {"domain": "work", "name": "Review"}).json()["id"]
    tid = member.post("/api/tasks", {"project_id": pid, "title": "Proofread", "priority": "P0"}).json()["id"]
    return pid, tid


def _plan(member, tid, minutes):
    day = (datetime.now(ZoneInfo("Asia/Shanghai")) + timedelta(days=2)).date().isoformat()
    bid = member.post("/api/schedule/blocks", {
        "task_id": tid, "title": "Private calendar", "date": day, "start": "09:00", "end": "10:00",
    }).json()["id"]
    session = member.post("/api/schedule/focus-sessions", {
        "title": "Private session", "task_id": tid, "actual_min": minutes,
    }).json()["session"]
    return day, bid, session["id"]


def _state(member, tid):
    task = next(t for t in member.get("/api/state").json()["tasks"] if t["id"] == tid)
    return (task.get("next_block") or {}).get("id"), task["actual_focus_min"]


def test_recovered_task_keeps_separate_calendars_and_focus(app, owner):
    peer = register(app, "reviewer")
    try:
        pid, tid = _project(owner)
        assert owner.post(f"/api/projects/{pid}/members", {"username": "reviewer", "role": "editor"}).status_code == 201
        _, bid, _ = _plan(owner, tid, 17)
        _, peer_bid, _ = _plan(peer, tid, 26)
        expected = [(bid, 17), (peer_bid, 26)]
        assert [_state(user, tid) for user in (owner, peer)] == expected
        rid = peer.delete(f"/api/tasks/{tid}").json()["trash_id"]
        with db.get_db() as conn:
            snapshot = conn.execute("SELECT payload_json FROM trash_items WHERE id=?", (rid,)).fetchone()[0]
            assert "Private calendar" not in snapshot and "Private session" not in snapshot
        assert owner.post(f"/api/trash/{rid}/restore").status_code == 404
        assert peer.post(f"/api/trash/{rid}/restore").status_code == 200
        assert peer.post(f"/api/trash/{rid}/restore").status_code == 404
        assert [_state(user, tid) for user in (owner, peer)] == expected
    finally:
        peer.close()


def test_recovered_task_does_not_trigger_second_scheduling_suggestion(app, owner, monkeypatch):
    user = register(app, "writer")
    try:
        _, tid = _project(user)
        assert user.patch(f"/api/tasks/{tid}", {"due_date": "2001-01-01"}).status_code == 200
        day, bid, _ = _plan(user, tid, 14)
        uid = user.get("/api/me").json()["user"]["id"]

        class Morning(datetime):
            @classmethod
            def now(cls, tz=None):
                return datetime.fromisoformat(day + "T08:00:00+08:00").astimezone(tz)

        monkeypatch.setattr(heartbeat, "datetime", Morning)

        def patrol():
            assert user.post("/api/agents/run-duty").status_code == 200
            with db.get_db() as conn:
                return conn.execute("SELECT COUNT(*) FROM autopilot_runs WHERE user_id=? AND duty_key=?",
                                    (uid, f"task:{tid}:{day}")).fetchone()[0]

        assert patrol() == 0
        rid = user.delete(f"/api/tasks/{tid}").json()["trash_id"]
        assert user.post(f"/api/trash/{rid}/restore").status_code == 200
        assert patrol() == patrol() == 0
        # Once the user really frees the slot, the same duty can fire just once.
        assert user.delete(f"/api/schedule/blocks/{bid}").is_success
        assert patrol() == patrol() == 1
    finally:
        user.close()


def test_edited_blocks_reassigned_sessions_and_new_grants_take_precedence(app, owner):
    peer = register(app, "reviewer")
    try:
        pid, tid = _project(owner)
        path = f"/api/projects/{pid}/members"
        invite = {"username": "reviewer", "role": "editor"}
        assert owner.post(path, invite).is_success
        _, bid, sid = _plan(owner, tid, 17)
        _plan(peer, tid, 26)
        _, replacement = _project(owner)
        rid = owner.delete(f"/api/tasks/{tid}").json()["trash_id"]
        assert owner.patch(f"/api/schedule/blocks/{bid}", {"start": "09:30"}).is_success
        with db.get_db() as conn:
            conn.execute("UPDATE focus_sessions SET task_id=? WHERE id=?", (replacement, sid))
        assert owner.delete(path + "/reviewer").is_success
        assert owner.post(path, invite).is_success
        assert owner.post(f"/api/trash/{rid}/restore").is_success
        assert _state(owner, tid) == _state(peer, tid) == (None, 0)
        assert _state(owner, replacement) == (None, 17)
    finally:
        peer.close()


def test_restored_project_is_private_preserving_only_unchanged_detached_tasks(app, owner):
    peer = register(app, "reviewer")
    try:
        pid, tid = _project(owner)
        assert owner.post(f"/api/projects/{pid}/members", {"username": "reviewer", "role": "editor"}).is_success
        _, bid, _ = _plan(owner, tid, 12)
        edited = owner.post("/api/tasks", {"project_id": pid, "title": "Draft"}).json()["id"]
        rid = owner.delete(f"/api/projects/{pid}").json()["trash_id"]
        assert owner.patch(f"/api/tasks/{edited}", {"title": "Personal"}).is_success
        assert owner.post(f"/api/trash/{rid}/restore").is_success
        assert peer.get(f"/api/state?project_id={pid}").status_code == 404
        assert peer.get(f"/api/tasks/{tid}/details").status_code == 404
        assert owner.get(f"/api/tasks/{tid}/details").json()["task"]["project_id"] == pid
        assert owner.get(f"/api/tasks/{edited}/details").json()["task"]["project_id"] is None
        assert _state(owner, tid) == (bid, 12)
    finally:
        peer.close()


def test_recovery_never_guesses_links_for_legacy_or_removed_slots(owner):
    _, tid = _project(owner)
    _, bid, _ = _plan(owner, tid, 15)
    rid = owner.delete(f"/api/tasks/{tid}").json()["trash_id"]
    assert owner.delete(f"/api/schedule/blocks/{bid}").is_success
    assert owner.post(f"/api/trash/{rid}/restore").is_success
    assert _state(owner, tid) == (None, 15)
    with db.get_db() as conn:
        assert not conn.execute("SELECT 1 FROM schedule_blocks WHERE id=?", (bid,)).fetchone()

    _plan(owner, tid, 10)
    rid = owner.delete(f"/api/tasks/{tid}").json()["trash_id"]
    with db.get_db() as conn:
        conn.execute("UPDATE trash_items SET payload_json=json_remove(payload_json,'$.time_links') WHERE id=?", (rid,))
    assert owner.post(f"/api/trash/{rid}/restore").is_success
    assert _state(owner, tid) == (None, 0)


def test_revoked_editor_cannot_restore_a_task_to_a_private_project(app, owner):
    peer = register(app, "reviewer")
    try:
        pid, tid = _project(owner)
        assert owner.post(f"/api/projects/{pid}/members", {"username": "reviewer", "role": "editor"}).is_success
        _, bid, _ = _plan(owner, tid, 12)
        rid = peer.delete(f"/api/tasks/{tid}").json()["trash_id"]
        assert owner.delete(f"/api/projects/{pid}/members/reviewer").is_success
        assert peer.post(f"/api/trash/{rid}/restore").status_code == 409
        assert owner.get(f"/api/tasks/{tid}/details").status_code == 404
        with db.get_db() as conn:
            assert conn.execute("SELECT task_id FROM schedule_blocks WHERE id=?", (bid,)).fetchone()[0] is None
    finally:
        peer.close()
