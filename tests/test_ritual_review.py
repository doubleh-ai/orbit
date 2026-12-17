"""Plans for tonight and tomorrow must match the reservations the user reviewed."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from uuid import uuid4
from zoneinfo import ZoneInfo

import pytest

from server import app as api, db, google_link, schedule, seed
from test_orbit_api import app, owner  # noqa: F401


TODAY, TOMORROW = "2035-01-09", "2035-01-10"
START, CLOSE = "/api/rituals/kickoff", "/api/rituals/shutdown"
REVIEW = {"roll_unfinished": True, "enable_dnd": False, "note": "Private reflection",
          "expected_date": TODAY, "expected_note_version": None}


def morning(monkeypatch, day):
    monkeypatch.setattr(api, "_today", lambda _: day)
    now = datetime.fromisoformat(day + "T08:00").replace(tzinfo=ZoneInfo("Asia/Shanghai"))
    monkeypatch.setattr(schedule, "_local_now", lambda *_: now)


@pytest.fixture
def desk(owner, monkeypatch):
    morning(monkeypatch, TODAY)
    uid = owner.get("/api/me").json()["user"]["id"]
    with db.get_db() as conn:
        conn.execute("UPDATE users SET daily_capacity_hours=5,focus_dnd=1 WHERE id=?", (uid,))
        pid = seed.add_project(conn, uid, "ritual", "计划", "Plans", "", "", "")
        tid = seed.add_task(conn, pid, "复核", "Check")
    return uid, tid


def block(conn, uid, tid=None, start="10:00", end="10:30", *, day=TODAY, kind="focus"):
    return seed.add_block(conn, uid, day, start, end, "计划", "Plan", "human", kind,
                          source="timebox" if tid else "", task_id=tid)


def shared_task(conn, uid):
    boss = seed.new_user(conn, "planner", "Planner", None)
    pid = seed.add_project(conn, boss, "planning", "项目", "Shared", "", "", "", members=[(uid, "viewer")])
    return seed.add_task(conn, pid, "会议材料", "Meeting notes")


def revoke(uid, tid):
    with db.get_db() as conn:
        conn.execute("DELETE FROM project_members WHERE user_id=? AND project_id="
                     "(SELECT project_id FROM tasks WHERE id=?)", (uid, tid))


def snapshot():
    with db.get_db() as conn:
        rows = {table: list(map(tuple, conn.execute(f"SELECT * FROM {table} ORDER BY id")))
                for table in ("tasks", "schedule_blocks", "journal_entries", "triage_items")}
        rows["settings"] = list(map(tuple, conn.execute(
            "SELECT id,daily_capacity_hours,focus_dnd FROM users ORDER BY id")))
        rows["receipts"] = list(map(tuple, conn.execute("SELECT * FROM ritual_receipts ORDER BY user_id,request_id")))
        return rows


def review(owner, path=CLOSE, body=REVIEW, day=TODAY):
    before = snapshot()
    res = owner.post(path + "/preview", body)
    assert res.status_code == 200, res.text
    assert snapshot() == before
    plan = res.json()
    assert plan["date"] == day and plan["version"]
    commit = dict(body, expected_date=day, expected_version=plan["version"], request_id=uuid4().hex)
    items = {item["id"]: item for item in plan["items"]}
    assert len(items) == len(plan["items"])
    return items, commit


def confirm(owner, payload, path=CLOSE):
    res = owner.post(path, payload)
    assert res.status_code == 200, res.text
    return res.json()


def assert_stale(owner, payload, path=CLOSE):
    before = snapshot()
    assert owner.post(path, payload).status_code == 412
    assert snapshot() == before


def test_shutdown_uses_live_project_rules_and_keeps_manual_overlaps(owner, desk):
    uid, tid = desk
    with db.get_db() as conn:
        pid = conn.execute("SELECT project_id FROM tasks WHERE id=?", (tid,)).fetchone()[0]
        affected = block(conn, uid, tid)
        stale = block(conn, uid, None, "11:00", "11:30")
        conn.execute("UPDATE schedule_blocks SET conflict=1 WHERE id=?", (stale,))
        pair = [block(conn, uid, None, start, "14:00") for start in ("13:00", "13:30")]
    owner.post("/api/memories", {"category": "schedule_rule", "scope": "project", "project_id": pid,
                                 "content": "每天 10:00-10:30 不排会"}).raise_for_status()
    items, payload = review(owner)
    assert stale not in items
    assert all(items[bid]["reason"] == "manual" for bid in pair)
    assert items[affected]["reason"] == "scheduled" and items[affected]["start"] != "10:00"
    assert confirm(owner, payload)["rolled"] == 1
    with db.get_db() as conn:
        moved = conn.execute("SELECT id,start_time,end_time FROM schedule_blocks WHERE user_id=? AND date=?",
                             (uid, TOMORROW)).fetchall()
    assert list(map(tuple, moved)) == [(affected, items[affected]["start"], items[affected]["end"])]


def test_private_intervals_are_live_and_never_saved_as_shared_flags(owner, desk, monkeypatch):
    uid, tid = desk
    with db.get_db() as conn:
        bid = block(conn, uid, tid)
    busy = {TODAY: [(600, 630)]}
    monkeypatch.setattr(google_link, "private_minutes", lambda conn, user_id, day, zone: (busy.get(day, []), []))
    items, payload = review(owner)
    assert items[bid]["start"] == "10:00"
    busy[TOMORROW] = [(540, 660)]
    assert_stale(owner, payload)
    updated, payload = review(owner)
    assert updated[bid]["start"] == "11:00"
    assert confirm(owner, payload)["rolled"] == 1
    with db.get_db() as conn:
        assert conn.execute("SELECT conflict FROM schedule_blocks WHERE id=?", (bid,)).fetchone()[0] == 0


@pytest.mark.parametrize("change", ["done", "revoked", "deleted", "deleted_manual", "moved", "midnight", "worked"])
def test_schedule_or_access_changed_after_review(owner, desk, monkeypatch, change):
    uid, tid = desk
    if change == "deleted_manual":
        bid = owner.post("/api/schedule/blocks", {
            "date": TODAY, "start": "10:00", "end": "10:30", "task_id": tid, "title": "Manual reservation",
        }).json()["id"]
    with db.get_db() as conn:
        if change == "revoked":
            tid = shared_task(conn, uid)
        if change != "deleted_manual":
            bid = block(conn, uid, tid)
        block(conn, uid, kind="meeting")
    items, payload = review(owner)
    assert items[bid]["reason"] == "scheduled"
    if change == "done":
        owner.patch(f"/api/tasks/{tid}", {"status": "done"}).raise_for_status()
    elif change == "revoked":
        revoke(uid, tid)
    elif change in ("deleted", "deleted_manual"):
        receipt = owner.delete(f"/api/tasks/{tid}").json()
    elif change == "moved":
        owner.patch(f"/api/schedule/blocks/{bid}", {"date": TOMORROW}).raise_for_status()
    elif change == "worked":
        start = datetime.fromisoformat(TODAY + "T10:00+08:00")
        with db.get_db() as conn:
            schedule.add_focus_session(conn, uid, "Check", 30, 30, "completed",
                                       start, start + timedelta(minutes=30), bid, tid)
    else:
        morning(monkeypatch, TOMORROW)
    assert_stale(owner, payload)
    if change in ("done", "revoked", "deleted", "deleted_manual", "worked"):
        updated, payload = review(owner)
        assert updated[bid]["reason"] == ("worked" if change == "worked" else "unavailable")
        if change == "revoked":
            assert "title" not in updated[bid]
        assert confirm(owner, payload)["rolled"] == 0
        if change in ("deleted", "deleted_manual"):
            owner.post(f"/api/trash/{receipt['trash_id']}/restore").raise_for_status()
        with db.get_db() as conn:
            current = conn.execute("SELECT date,task_id FROM schedule_blocks WHERE id=?", (bid,)).fetchone()
            assert tuple(current) == (TODAY, tid)


def test_manual_conflict_does_not_resurface_revoked_task_title(owner, desk):
    uid, _ = desk
    with db.get_db() as conn:
        tid = shared_task(conn, uid)
        linked = block(conn, uid, tid)
        personal = block(conn, uid, None, "10:15", "10:45")
    items, payload = review(owner)
    assert items[linked]["reason"] == items[personal]["reason"] == "manual"
    revoke(uid, tid)
    assert_stale(owner, payload)
    items, payload = review(owner)
    assert items[linked]["reason"] == "unavailable" and "title" not in items[linked]
    assert items[personal]["reason"] == "manual"
    assert confirm(owner, payload)["rolled"] == 0


@pytest.mark.parametrize("change", ["deleted", "revoked"])
def test_restoring_calendar_after_task_loss_keeps_the_original_time(owner, desk, change):
    uid, tid = desk
    with db.get_db() as conn:
        if change == "revoked":
            tid = shared_task(conn, uid)
        bid = block(conn, uid, tid)
        block(conn, uid, kind="meeting")
    trash_id = owner.delete(f"/api/schedule/blocks/{bid}").json()["trash_id"]
    if change == "revoked":
        revoke(uid, tid)
    else:
        owner.delete(f"/api/tasks/{tid}").raise_for_status()
    owner.post(f"/api/trash/{trash_id}/restore").raise_for_status()
    items, payload = review(owner)
    assert items[bid]["reason"] == "unavailable" and "title" not in items[bid]
    assert confirm(owner, payload)["rolled"] == 0
    with db.get_db() as conn:
        row = conn.execute("SELECT date,task_id,task_detached FROM schedule_blocks WHERE id=?", (bid,)).fetchone()
        assert tuple(row) == (TODAY, None, 1)


def test_legacy_calendar_migration_distinguishes_deleted_tasks_and_independent_time(owner, desk):
    uid, tid = desk
    with db.get_db() as conn:
        conn.execute("DROP TRIGGER schedule_task_link")
        conn.execute("ALTER TABLE schedule_blocks DROP COLUMN task_detached")
        manual = seed.add_block(conn, uid, TODAY, "09:00", "09:30", "自选", "Custom", "human", "focus", task_id=tid)
        linked = block(conn, uid, tid)
        independent = block(conn, uid, None, "11:00", "11:30")
        # An old automatic block may outlive the task's trash retention period.
        orphan = seed.add_block(conn, uid, TODAY, "12:00", "12:30", "开舱", "Plan", "human", "focus",
                                source="kickoff")
        block(conn, uid, start="09:00", end="12:30", kind="meeting")
    trash_id = owner.delete(f"/api/tasks/{tid}").json()["trash_id"]
    db.init_db()
    db.init_db()
    items, payload = review(owner)
    assert items[independent]["reason"] == "scheduled"
    assert all(items[bid]["reason"] == "unavailable" for bid in (manual, linked, orphan))
    assert confirm(owner, payload)["rolled"] == 1
    owner.post(f"/api/trash/{trash_id}/restore").raise_for_status()
    with db.get_db() as conn:
        assert not conn.execute("PRAGMA foreign_key_check").fetchall()
        rows = {r["id"]: tuple(r)[1:] for r in conn.execute(
            "SELECT id,date,task_id,task_detached FROM schedule_blocks WHERE user_id=? AND kind='focus' "
            "AND date IN (?,?)", (uid, TODAY, TOMORROW))}
        assert rows == {manual: (TODAY, tid, 0), linked: (TODAY, tid, 0),
                        independent: (TOMORROW, None, 0), orphan: (TODAY, None, 1)}


@pytest.mark.parametrize("reserved", [False, True])
def test_shutdown_then_kickoff_reuses_one_personal_reservation(owner, desk, monkeypatch, reserved):
    uid, tid = desk
    with db.get_db() as conn:
        a = block(conn, uid, tid)
        b = block(conn, uid, tid, "10:30", "11:00")
        block(conn, uid, end="11:00", kind="meeting")
        if reserved:
            block(conn, uid, tid, "14:00", "14:30", day=TOMORROW)
    items, payload = review(owner)
    assert items[a]["reason"] == ("already" if reserved else "scheduled")
    assert items[b]["reason"] == "already"
    assert confirm(owner, payload)["rolled"] == int(not reserved)
    morning(monkeypatch, TOMORROW)
    items, payload = review(owner, START, {"task_ids": [tid], "capacity_hours": 4}, TOMORROW)
    assert items[tid]["reason"] == "already"
    assert confirm(owner, payload, START)["slotted"] == 0
    with db.get_db() as conn:
        assert conn.execute("SELECT count(*) FROM schedule_blocks WHERE user_id=? AND task_id=? AND date=?",
                            (uid, tid, TOMORROW)).fetchone()[0] == 1


def test_existing_human_meeting_also_counts_as_a_personal_reservation(owner, desk, monkeypatch):
    uid, tid = desk
    with db.get_db() as conn:
        bid = block(conn, uid, tid)
        block(conn, uid, kind="meeting")
        block(conn, uid, tid, "14:00", "14:30", day=TOMORROW, kind="meeting")
    items, payload = review(owner)
    assert items[bid]["reason"] == "already" and items[bid]["start"] == "14:00"
    assert confirm(owner, payload)["rolled"] == 0
    morning(monkeypatch, TOMORROW)
    items, payload = review(owner, START, {"task_ids": [tid], "capacity_hours": 4}, TOMORROW)
    assert items[tid]["reason"] == "already" and items[tid]["start"] == "14:00"
    assert confirm(owner, payload, START)["already"] == 1
    with db.get_db() as conn:
        assert schedule.planned_hours(conn, uid, TOMORROW) == 0


def test_kickoff_ignores_agent_duty_and_rechecks_date_and_task(owner, desk, monkeypatch):
    uid, tid = desk
    with db.get_db() as conn:
        seed.add_block(conn, uid, TODAY, "09:00", "09:15", "值班", "Duty", "agent", "agent_duty", task_id=tid)
    body = {"task_ids": [tid], "capacity_hours": 4}
    items, payload = review(owner, START, body)
    assert items[tid]["reason"] == "scheduled"
    morning(monkeypatch, TOMORROW)
    assert_stale(owner, payload, START)
    morning(monkeypatch, TODAY)
    owner.patch(f"/api/tasks/{tid}", {"status": "done"}).raise_for_status()
    assert_stale(owner, payload, START)
    items, payload = review(owner, START, body)
    assert items[tid]["reason"] == "unavailable"
    assert confirm(owner, payload, START)["slotted"] == 0


def test_kickoff_preserves_viewer_task_and_counts_capacity_once(owner, desk):
    uid, tid = desk
    with db.get_db() as conn:
        shared = shared_task(conn, uid)
        conn.execute("UPDATE tasks SET estimate_min=45 WHERE id=?", (shared,))
    body = {"task_ids": [shared, shared, tid], "capacity_hours": 1}
    items, payload = review(owner, START, body)
    assert items[shared]["reason"] == "scheduled" and items[tid]["reason"] == "capacity"
    assert confirm(owner, payload, START)["slotted"] == 1
    with db.get_db() as conn:
        assert conn.execute("SELECT status FROM tasks WHERE id=?", (shared,)).fetchone()[0] == "backlog"
        assert schedule.planned_hours(conn, uid, TODAY) == 0.75


@pytest.mark.parametrize("minutes", [30, 60])
def test_short_alternative_uses_only_time_left_after_the_whole_batch(owner, desk, minutes):
    _, tid = desk
    with db.get_db() as conn:
        pid = conn.execute("SELECT project_id FROM tasks WHERE id=?", (tid,)).fetchone()[0]
        second = seed.add_task(conn, pid, "报价", "Quote")
        conn.executemany("UPDATE tasks SET estimate_min=? WHERE id=?", [(90, tid), (minutes, second)])
    items, payload = review(owner, START, {"task_ids": [tid, second], "capacity_hours": 1})
    assert items[tid]["reason"] == "capacity" and items[second]["reason"] == "scheduled"
    options = [slot for slot in items[tid]["alternatives"] if slot["date"] == TODAY]
    if minutes == 60:
        assert not options
    else:
        assert len(options) == 1 and options[0]["start"] == items[second]["end"]
    result = confirm(owner, payload, START)
    assert result["skipped"][0]["alternatives"] == items[tid]["alternatives"]


@pytest.mark.parametrize("reason", ["capacity", "no_slot"])
def test_shutdown_preserves_independent_block_without_room_tomorrow(owner, desk, reason):
    uid, _ = desk
    with db.get_db() as conn:
        bid = block(conn, uid)
        block(conn, uid, kind="meeting")
        block(conn, uid, None, "09:00", "20:30", day=TOMORROW, kind="meeting" if reason == "no_slot" else "focus")
    items, payload = review(owner)
    assert items[bid]["reason"] == reason
    result = confirm(owner, payload)
    assert (result["rolled"], result["remaining"]) == (0, 1)
    with db.get_db() as conn:
        assert conn.execute("SELECT date FROM schedule_blocks WHERE id=?", (bid,)).fetchone()[0] == TODAY


@pytest.mark.parametrize("path", [START, CLOSE])
def test_parallel_retries_share_one_result_and_reject_changed_content(owner, desk, path):
    uid, tid = desk
    if path == CLOSE:
        with db.get_db() as conn:
            block(conn, uid, tid)
            block(conn, uid, kind="meeting")
    body = REVIEW if path == CLOSE else {"task_ids": [tid], "capacity_hours": 4}
    _, payload = review(owner, path, body)
    before = snapshot()
    with ThreadPoolExecutor(2) as pool:
        first, retry = pool.map(lambda _: confirm(owner, payload, path), range(2))
    assert first == retry and first["rolled" if path == CLOSE else "slotted"] == 1
    after = snapshot()
    assert len(after["triage_items"]) == len(before["triage_items"]) + 1
    assert confirm(owner, payload, path) == first
    changed = dict(payload, note="Edited") if path == CLOSE else dict(payload, capacity_hours=6)
    assert owner.post(path, changed).status_code == 409
    assert snapshot() == after


@pytest.mark.parametrize("path", [START, CLOSE])
def test_lost_reply_can_be_checked_after_midnight_without_copying_private_text(owner, desk, path, monkeypatch):
    uid, tid = desk
    title = "Private project " + uuid4().hex
    with db.get_db() as conn:
        conn.execute("UPDATE tasks SET title_zh=?,title_en=? WHERE id=?", (title, title, tid))
        if path == CLOSE:
            bid = block(conn, uid, tid)
            conn.execute("UPDATE schedule_blocks SET title_en=? WHERE id=?", (title, bid))
            block(conn, uid, kind="meeting")
    body = REVIEW if path == CLOSE else {"task_ids": [tid], "capacity_hours": 4}
    _, payload = review(owner, path, body)
    lookup = path + "/receipt"
    before = snapshot()
    assert confirm(owner, payload, lookup) is None
    assert snapshot() == before
    saved = confirm(owner, payload, path)
    morning(monkeypatch, TOMORROW)
    after = snapshot()
    receipt, = after["receipts"]
    assert title not in str(receipt) and REVIEW["note"] not in str(receipt)
    assert confirm(owner, payload, lookup) == saved
    assert confirm(owner, dict(payload, request_id=uuid4().hex), lookup) is None
    assert snapshot() == after


@pytest.mark.parametrize("change", ["limit", "timezone", "mute", "timer"])
def test_changed_settings_and_active_timers_require_review(owner, desk, change):
    uid, tid = desk
    with db.get_db() as conn:
        bid = block(conn, uid, tid)
        block(conn, uid, kind="meeting")
    path = START if change == "limit" else CLOSE
    body = {"task_ids": [tid], "capacity_hours": 6} if path == START else REVIEW
    _, payload = review(owner, path, body)
    with db.get_db() as conn:
        if change == "limit":
            conn.execute("UPDATE users SET daily_capacity_hours=4 WHERE id=?", (uid,))
        elif change == "timezone":
            conn.execute("UPDATE users SET home_timezone='Asia/Tokyo' WHERE id=?", (uid,))
        elif change == "mute":
            conn.execute("UPDATE users SET focus_dnd=0 WHERE id=?", (uid,))
        else:
            conn.execute("INSERT INTO focus_timers(user_id,id,block_id) VALUES(?,?,?)", (uid, uuid4().hex, bid))
    assert_stale(owner, payload, path)
    if change == "timer":
        items, _ = review(owner)
        assert items[bid]["reason"] == "worked"


@pytest.mark.parametrize("change", ["revoked", "done", "deleted", "timer"])
def test_reflow_respects_the_same_protected_blocks(owner, desk, change):
    uid, tid = desk
    with db.get_db() as conn:
        if change == "revoked":
            tid = shared_task(conn, uid)
        bid = block(conn, uid, tid)
        block(conn, uid, kind="meeting")
        initial = schedule.reflow(conn, uid, TODAY, dry_run=True)
        assert initial["moved"] == [bid]
    if change == "revoked":
        revoke(uid, tid)
    elif change == "done":
        owner.patch(f"/api/tasks/{tid}", {"status": "done"}).raise_for_status()
    elif change == "deleted":
        owner.delete(f"/api/tasks/{tid}").raise_for_status()
    else:
        with db.get_db() as conn:
            conn.execute("INSERT INTO focus_timers(user_id,id,block_id) VALUES(?,?,?)", (uid, uuid4().hex, bid))
    with db.get_db() as conn:
        with pytest.raises(schedule.ReflowChanged):
            schedule.reflow(conn, uid, TODAY, expected_version=initial["version"])
        updated = schedule.reflow(conn, uid, TODAY)
        assert not updated["moved"] and updated["unresolved"] == [bid]
        assert updated["remaining"][0]["reason"] == ("worked" if change == "timer" else "unavailable")
        assert conn.execute("SELECT start_time FROM schedule_blocks WHERE id=?", (bid,)).fetchone()[0] == "10:00"
