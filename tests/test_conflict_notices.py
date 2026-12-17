"""Navi and Today must stop reporting an overlap that is no longer actionable."""

from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from server import agent_brain, db, heartbeat, schedule, seed


DAY = "2033-04-12"
ZONE = "Asia/Shanghai"


class Clock(datetime):
    instant = datetime.fromisoformat(DAY + "T10:00:00+08:00")

    @classmethod
    def now(cls, tz=None):
        return cls.instant.astimezone(tz)


@pytest.fixture
def desk(tmp_path, monkeypatch):
    monkeypatch.setenv("ORBIT_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(heartbeat, "datetime", Clock)
    monkeypatch.setattr(schedule, "datetime", Clock)
    db.init_db()
    with db.get_db() as conn:
        uid = seed.new_user(conn, "home", "Home", None, home_tz=ZONE)
        seed._agents_and_channels(conn, uid)
        conn.execute("UPDATE personal_agents SET autonomy_gear='copilot' WHERE user_id=?", (uid,))
        yield conn, uid


def add(conn, uid, start, end, kind="focus", title="家庭接送"):
    return seed.add_block(conn, uid, DAY, start, end, title, title, "human", kind)


def inspect(conn, uid):
    return heartbeat.run_user_duties(conn, uid, agent_key="tempo")


def pending(conn, uid):
    return [row[0] for row in conn.execute(
        "SELECT id FROM triage_items WHERE user_id=? AND status IN ('pending','snoozed') ORDER BY id", (uid,)
    )]


def test_resolved_card_stays_retired_after_snooze_and_same_conflict_can_recur(desk):
    conn, uid = desk
    add(conn, uid, "12:00", "13:00")
    meeting = add(conn, uid, "12:30", "13:30", "meeting")
    run, = inspect(conn, uid)
    first, = pending(conn, uid)
    conn.execute("UPDATE triage_items SET status='snoozed',wake_at=1,focus_after=1,missed=1 WHERE id=?", (first,))
    # Another device moved the meeting. Do not reawaken a stale card or expose it to Navi.
    conn.execute("UPDATE schedule_blocks SET start_time='13:00' WHERE id=?", (meeting,))
    assert heartbeat.wake_due_items(conn, uid, 2) == 1
    assert not pending(conn, uid)
    assert agent_brain.build_user_context(conn, uid, "zh")["triage_pending_count"] == 0
    assert tuple(conn.execute(
        "SELECT status,wake_at,focus_after,missed,json_extract(payload_json,'$.duty_key') FROM triage_items WHERE id=?",
        (first,),
    ).fetchone()) == ("dismissed", None, None, 0, None)
    assert not inspect(conn, uid)
    conn.execute("UPDATE schedule_blocks SET start_time='12:30' WHERE id=?", (meeting,))
    inspect(conn, uid)
    second, = pending(conn, uid)
    assert second != first
    heartbeat.undo_autopilot_run(conn, uid, run["id"])
    assert pending(conn, uid) == [second]
    assert not inspect(conn, uid)


def test_read_only_navi_filters_obsolete_before_the_next_sync(desk):
    conn, uid = desk
    add(conn, uid, "12:00", "13:00")
    meeting = add(conn, uid, "12:30", "13:30", "meeting")
    inspect(conn, uid)
    user = dict(conn.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone())
    assert agent_brain.build_user_context(conn, uid, "zh")["triage_pending_count"] == 1
    conn.execute("DELETE FROM schedule_blocks WHERE id=?", (meeting,))
    before = conn.total_changes
    assert agent_brain.build_user_context(conn, uid, "zh")["triage_pending_count"] == 0
    summary = agent_brain.build_grounded_briefing(conn, user, "待确认", "triage", "navi")
    assert "0 项待确认" in summary["zh"] and "家庭接送" not in summary["zh"]
    assert before == conn.total_changes and len(pending(conn, uid)) == 1


def test_overlapping_focus_once_and_independent_next_conflict_not_starved(desk):
    conn, uid = desk
    add(conn, uid, "09:00", "10:30", title="已结束的重叠")
    add(conn, uid, "09:00", "10:00", "meeting")
    add(conn, uid, "11:00", "12:00")
    add(conn, uid, "11:30", "12:30", title="项目")
    add(conn, uid, "12:30", "13:30", title="另一个任务")
    add(conn, uid, "13:00", "13:30", "external_cal")
    first, = inspect(conn, uid)
    assert "家庭接送" in first["title_zh"]
    second, = inspect(conn, uid)
    assert "另一个任务" in second["title_zh"]
    assert not inspect(conn, uid)
    assert len(pending(conn, uid)) == 2
    heartbeat.undo_autopilot_run(conn, uid, first["id"])
    assert len(inspect(conn, uid)) == 1
    assert not inspect(conn, uid)
    assert heartbeat.reconcile_conflict_notices(conn, uid, Clock.now(ZoneInfo(ZONE)).replace(hour=12)) == 1
    assert pending(conn, uid) == [second["undo_payload"]["item_id"]]


@pytest.mark.parametrize("decision", ["snoozed", "approved", "dismissed"])
def test_legacy_pair_respects_decision_and_is_scoped_to_owner(desk, decision):
    conn, uid = desk
    first = add(conn, uid, "11:00", "12:00")
    second = add(conn, uid, "11:15", "12:15")
    other = seed.new_user(conn, "other", "Other", None)

    def legacy(user, block):
        return seed.add_triage(conn, user, "action", "tempo", "duty_reminder", "旧提醒", "Old card",
                               payload={"duty_key": f"conflict:{block}:{DAY}"})

    peer = legacy(other, first)
    legacy(uid, first)
    chosen = legacy(uid, second)
    conn.execute("UPDATE triage_items SET status=?,wake_at=4000000000 WHERE id=?", (decision, chosen))
    assert heartbeat.reconcile_conflict_notices(conn, uid) == 1
    assert not inspect(conn, uid)
    assert pending(conn, uid) == ([chosen] if decision == "snoozed" else [])
    assert pending(conn, other) == [peer]
    tomorrow = Clock.now(ZoneInfo(ZONE)).replace(day=13)
    assert heartbeat.reconcile_conflict_notices(conn, uid, tomorrow) == int(decision == "snoozed")
    assert not pending(conn, uid)
