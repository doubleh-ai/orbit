"""Personal focus scheduling with a synthetic, session-bound free/busy snapshot."""

from datetime import datetime, timedelta
from uuid import uuid4
from zoneinfo import ZoneInfo

import pytest

from server import agent_brain, app as app_mod, db, google_link, schedule, seed
from test_chat_delegation import gear, send
from test_google_workspace import as_request
from test_orbit_api import app, owner  # noqa: F401
from test_schedule_receipt import act, read, revise, scope  # noqa: F401
from test_task_chain import WINDOW, blocks, tasks


def _busy(owner, day, *intervals):
    """Minutes relative to local midnight. A negative minute starts on the previous day."""
    user = owner.get("/api/me").json()["user"]
    with db.get_db() as conn:
        grant = conn.execute("SELECT * FROM google_grants WHERE kind='busy' AND uid=?", (user["id"],)).fetchone()
    if not grant:
        owner.post("/api/google/begin", {"kind": "busy", "demo": True}).raise_for_status()
    midnight = datetime.fromisoformat(day).replace(tzinfo=ZoneInfo(user["home_timezone"]))

    def stamp(minutes):
        return int((midnight + timedelta(minutes=minutes)).timestamp())

    with db.get_db() as conn:
        grant = conn.execute("SELECT * FROM google_grants WHERE kind='busy' AND uid=?", (user["id"],)).fetchone()
        assert grant["session_hash"]
        google_link.put(conn, grant, "window", {"start": stamp(-1440), "end": stamp(2880),
                                               "intervals": [[stamp(a), stamp(b)] for a, b in intervals]})
    return user["id"]


def test_approval_uses_current_overnight_busy_and_reflects_the_actual_shift(owner, scope):
    args, day = scope
    proposal = send(owner, WINDOW, **args)
    assert proposal["action"]["steps"][-1]["start"] == "09:00"
    _busy(owner, day, (-30, 563), (585, 595))
    assert act(owner, proposal).status_code == 200
    tid, = tasks(owner, "复核合同")
    assert blocks(tid) == [("09:55", "10:25")]
    assert read(owner, proposal)["action"]["steps"][-1]["start"] == "09:55"
    _busy(owner, day, (590, 625))
    assert act(owner, proposal, "dismiss").status_code == 200
    assert not tasks(owner, "复核合同")


def test_changed_private_event_blocks_manual_move_and_late_approval(owner, scope):
    args, day = scope
    proposal = send(owner, WINDOW, **args)
    _busy(owner, day, (610, 611))
    rejected = revise(owner, proposal)
    assert rejected.status_code == 409 and rejected.json()["detail"] == "schedule occupied"
    assert read(owner, proposal) == proposal
    _busy(owner, day, (580, 610))
    updated = revise(owner, proposal).json()
    _busy(owner, day, (649, 650))
    assert act(owner, proposal, schedule_version=1).status_code == 409
    assert read(owner, proposal) == updated and not tasks(owner, "复核合同")
    owner.post("/api/google/manage", {"kind": "busy", "action": "pause"}).raise_for_status()
    assert act(owner, proposal, schedule_version=1).status_code == 409
    assert read(owner, proposal) == updated and not tasks(owner, "复核合同")
    # A fresh, explicit time can still be confirmed against the local calendar.
    assert revise(owner, proposal, start="11:00", version=1).status_code == 200
    assert act(owner, proposal, schedule_version=2).status_code == 200
    tid, = tasks(owner, "复核合同")
    assert blocks(tid) == [("11:00", "11:40")]


def test_can_move_an_applied_block_away_from_a_new_local_conflict(owner, scope):
    args, day = scope
    proposal = send(owner, WINDOW, **args)
    assert act(owner, proposal).status_code == 200
    tid, = tasks(owner, "复核合同")
    uid = owner.get("/api/me").json()["user"]["id"]
    with db.get_db() as conn:
        seed.add_block(conn, uid, day, "09:15", "09:30", "私事", "Personal", "human", "meeting")
        schedule.recompute_conflicts(conn, uid, day)
    result = revise(owner, proposal, state="applied")
    assert result.status_code == 200, result.text
    assert blocks(tid) == [("10:10", "10:50")]
    _busy(owner, day, (675, 720))
    assert revise(owner, proposal, state="applied", version=1, start="11:00").status_code == 409
    assert blocks(tid) == [("10:10", "10:50")]


def test_undo_move_cannot_reoccupy_a_newly_busy_original_slot(owner, scope):
    args, day = scope
    proposal = send(owner, WINDOW, **args)
    assert act(owner, proposal).status_code == 200
    correction = send(owner, "改成二十分钟", **{**args, "request_id": uuid4().hex}, reply_to_id=proposal["id"])
    assert revise(owner, correction).status_code == 200
    assert act(owner, correction, schedule_version=1).status_code == 200
    tid, = tasks(owner, "复核合同")
    _busy(owner, day, (555, 570))
    assert act(owner, correction, "dismiss", schedule_version=1).status_code == 409
    assert blocks(tid) == [("10:10", "10:50")]
    _busy(owner, day, (570, 600))
    assert act(owner, correction, "dismiss", schedule_version=1).status_code == 200
    assert blocks(tid) == [("09:00", "09:30")]


def test_private_state_and_unscoped_free_slots_are_separate(owner):
    day = "2035-01-09"
    uid = _busy(owner, day, (-30, 595))
    assert owner.get(f"/api/state?schedule_date={day}").json()["free_slots"][0]["start"] == "09:55"
    with db.get_db() as conn:
        assert google_link.busy_window(conn, uid) is None
        with as_request(owner.c):
            assert google_link.busy_minutes(conn, uid, day, "Asia/Shanghai") == [(0, 595)]
            assert schedule.upcoming_slots(conn, uid, day, 30)[0]["start"] == "09:00"
            assert schedule.is_slot_free(conn, uid, day, "09:00", "09:30")
        conn.execute("UPDATE google_cache SET expires=1")
    assert owner.get(f"/api/state?schedule_date={day}").json()["free_slots"][0]["start"] == "09:00"


def test_reflow_dry_run_and_write_both_avoid_private_intervals(owner):
    day = "2035-01-09"
    uid = _busy(owner, day, (570, 601))
    with db.get_db() as conn:
        bid = seed.add_block(conn, uid, day, "09:00", "09:30", "复核", "Review", "human", "focus")
        seed.add_block(conn, uid, day, "09:00", "09:30", "开会", "Meeting", "human", "meeting")
    preview = owner.post(f"/api/schedule/reflow?date={day}&dry_run=true").json()["changes"]
    assert preview[0]["id"] == bid and preview[0]["new_start"] == "10:01"
    assert owner.post(f"/api/schedule/reflow?date={day}").json()["changes"] == preview


def test_selected_task_honors_busy_without_counting_it_as_focus_capacity(owner):
    state = gear(owner, "copilot")
    pid = next(p["id"] for p in state["projects"] if p["domain"] == "work")
    day = (datetime.fromisoformat(state["today"]) + timedelta(days=1)).date().isoformat()
    uid = _busy(owner, day, (540, 630))
    with db.get_db() as conn:
        conn.execute("DELETE FROM schedule_blocks WHERE user_id=? AND date=?", (uid, day))
        conn.execute("UPDATE users SET daily_capacity_hours=1 WHERE id=?", (uid,))
        tid = seed.add_task(conn, pid, "复核合同与报价", "Review")
    proposal = send(owner, "把这个任务排到明天，留出 30 分钟", cabin="work", single_agent=True,
                    project_id=pid, page_context={"project_id": pid, "task_id": tid})
    assert proposal["action"]["steps"][-1]["start"] == "10:30"
    assert act(owner, proposal).status_code == 200 and blocks(tid) == [("10:30", "11:00")]


@pytest.mark.parametrize("day,start,first_valid", [("2035-03-11", "02:00", "03:00"),
                                                   ("2035-11-04", "01:00", "02:00")])
def test_navi_never_offers_or_writes_a_missing_or_ambiguous_hour(owner, day, start, first_valid):
    uid = owner.get("/api/me").json()["user"]["id"]
    with db.get_db() as conn:
        conn.execute("UPDATE users SET home_timezone='America/New_York' WHERE id=?", (uid,))
        slots = schedule.upcoming_slots(conn, uid, day, 30, day_start=start, day_end="04:00", private_calendar=True)
        assert slots[0]["start"] == first_valid
        action = {"type": "create_block", "title": "Plan", "kind": "deep", "date": day,
                  "start_time": start, "end_time": start[:3] + "30"}
        assert not agent_brain.guard_action(conn, uid, action, None)
        assert agent_brain.guard_action(conn, uid, {**action, "start_time": first_valid,
                                                  "end_time": first_valid[:3] + "30"}, None)


def test_kickoff_and_shutdown_use_one_snapshot_per_day_not_per_task(owner, monkeypatch):
    day = "2035-01-09"
    uid = _busy(owner, day, (540, 570), (1440 + 540, 1440 + 630))
    pid = next(p["id"] for p in owner.get("/api/state").json()["projects"] if p["domain"] == "work")
    with db.get_db() as conn:
        ids = [seed.add_task(conn, pid, title, title) for title in ("A", "B")]
        conn.executemany("UPDATE tasks SET estimate_min=30 WHERE id=?", [(tid,) for tid in ids])
    monkeypatch.setattr(app_mod, "_today", lambda _: day)
    original = google_link.private_minutes
    calls = []

    def counted(conn, user_id, target, zone):
        calls.append((user_id, target))
        return original(conn, user_id, target, zone)

    monkeypatch.setattr(google_link, "private_minutes", counted)
    assert owner.post("/api/rituals/kickoff", {"task_ids": ids, "capacity_hours": 2}).json()["slotted"] == 2
    assert calls == [(uid, day)]
    assert [blocks(tid) for tid in ids] == [[("09:30", "10:00")], [("10:00", "10:30")]]
    with db.get_db() as conn:
        seed.add_block(conn, uid, day, "09:30", "10:30", "临时安排", "Personal", "human", "meeting")
        schedule.recompute_conflicts(conn, uid, day)
    response = owner.post("/api/rituals/shutdown", {"roll_unfinished": True})
    assert response.status_code == 200, response.text
    # Shutdown rechecks today’s private conflicts, then reads tomorrow once for both moves.
    assert calls == [(uid, day), (uid, day), (uid, "2035-01-10")]
    with db.get_db() as conn:
        moved = conn.execute("SELECT date,start_time,end_time FROM schedule_blocks WHERE user_id=? AND task_id IN (?,?) "
                             "ORDER BY start_time", (uid, *ids))
        assert list(map(tuple, moved)) == [("2035-01-10", "10:30", "11:00"), ("2035-01-10", "11:00", "11:30")]
