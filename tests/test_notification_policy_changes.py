"""An already queued reminder must respect the current local notification settings."""

import json
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

import pytest

from server import app, db as db_mod, notify, seed, trip_notifications
from test_notification_recovery import add_webhook, no_external_requests as no_external_requests
from test_trip_notifications import add_leg, add_trip, add_user, database as database, instant


def member(db, uid):
    return dict(db.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone())


def hold_times(db, uid):
    due, expiry = db.execute("SELECT due_at,expires_at FROM notification_holds WHERE user_id=?", (uid,)).fetchone()
    return due, expiry


def test_summary_toggle_retimes_a_quiet_hold_and_respects_overlapping_focus(monkeypatch):
    monkeypatch.setattr(notify.time, "time", lambda: instant("08:15").timestamp())
    with db_mod.get_db() as db:
        uid = add_user(db, "alice")
        db.execute("UPDATE users SET quiet_hours='07:30-09:00' WHERE id=?", (uid,))
        for start, end in [("08:50", "09:25"), ("09:15", "09:30")]:
            seed.add_block(db, uid, "2026-12-11", start, end, "专注", "Focus", "human", "focus")
        seed.add_block(db, uid, "2026-12-11", "10:00", "11:00", "会", "Meeting", "human", "meeting")
        assert notify.dispatch_notification(db, member(db, uid), "secret", "detail", now=instant("08:00"))["held"]
        _, expiry = hold_times(db, uid)
        notify.set_policy(db, uid, summary_only=True)
        assert hold_times(db, uid) == (instant("19:00").timestamp(), expiry)
        notify.set_policy(db, uid, summary_only=False)
        assert hold_times(db, uid) == (instant("08:15").timestamp(), expiry)
        for time in ("08:30", "09:00", "09:25"):
            assert not notify.flush_holds(db, member(db, uid), instant(time))
        assert notify.flush_holds(db, member(db, uid), instant("09:30"))
        assert not notify.flush_holds(db, member(db, uid), instant("09:31"))
        row, = db.execute("SELECT * FROM triage_items WHERE kind='notification_digest'")
        assert "1 upcoming" in row["bullets_json"] and "secret" not in str(dict(row))
        assert not db.execute("SELECT 1 FROM direct_notification_queue").fetchone()


def test_local_evening_follows_timezone_change_and_current_quiet_hours(monkeypatch):
    monkeypatch.setattr(notify.time, "time", lambda: instant("09:00").timestamp())
    with db_mod.get_db() as db:
        uid = add_user(db, "alice")
        seed.add_vault_item(db, uid, "document", "证照", "Document", "2026-12-13")
        notify.set_policy(db, uid, summary_only=True)
        old_user = member(db, uid)
        assert notify.dispatch_notification(db, old_user, "private", "detail", now=instant("08:00"))["held"]
        _, expiry = hold_times(db, uid)
    app.preferences(app.Preferences(home_timezone="Asia/Shanghai", quiet_hours="18:00-20:00"),
                    {"user": old_user}, x_orbit_expected=None)
    with db_mod.get_db() as db:
        assert hold_times(db, uid) == (instant("11:00").timestamp(), expiry)
        assert not notify.flush_holds(db, old_user, instant("10:59"))
        assert not notify.flush_holds(db, old_user, instant("11:00"))
    app.preferences(app.Preferences(quiet_hours=""), {"user": old_user}, x_orbit_expected=None)

    def flush(_):
        with db_mod.get_db() as db:
            return notify.flush_holds(db, old_user, instant("11:01"))

    with ThreadPoolExecutor(max_workers=4) as pool:
        assert sum(pool.map(flush, range(4))) == 1
    with db_mod.get_db() as db:
        assert db.execute("SELECT count(*) FROM triage_items WHERE kind='notification_digest'").fetchone()[0] == 1


def test_expired_hold_cannot_move_a_new_evening_summary_before_its_slot():
    with db_mod.get_db() as db:
        uid = add_user(db, "alice")
        notify.set_policy(db, uid, summary_only=True)
        seed.add_vault_item(db, uid, "document", "证照", "Document", "2026-12-15")
        for day in ("2026-12-11", "2026-12-13"):
            assert notify.dispatch_notification(db, member(db, uid), "private", "detail", now=instant("08:00", day))["held"]
        assert not notify.flush_holds(db, member(db, uid), instant("08:01", "2026-12-13"))
        assert notify.flush_holds(db, member(db, uid), instant("19:00", "2026-12-13"))


@pytest.mark.parametrize("change", ["disable", "expire", "revoke"])
def test_trip_summary_window_remains_live_only_while_actionable(monkeypatch, change):
    clock = instant("09:00")
    monkeypatch.setattr(notify.time, "time", lambda: clock.timestamp())
    with db_mod.get_db() as db:
        uid = add_user(db, "alice")
        pid = add_trip(db, add_user(db, "owner", push=False), uid)
        add_leg(db, pid, "Flight CA123", "09:00", "11:00", zones=("UTC", "UTC"))
        notify.set_policy(db, uid, summary_only=True, urgent="none")
    assert not trip_notifications.deliver_due(uid, clock)
    with db_mod.get_db() as db:
        assert db.execute("SELECT 1 FROM notification_holds WHERE user_id=?", (uid,)).fetchone()
        clock = instant("09:30" if change == "expire" else "09:10")
        if change == "revoke":
            db.execute("DELETE FROM project_members WHERE project_id=? AND user_id=?", (pid, uid))
        notify.set_policy(db, uid, summary_only=False)
        assert notify.flush_holds(db, member(db, uid), clock) is (change == "disable")
        assert not db.execute("SELECT 1 FROM notification_holds").fetchone()
        assert not db.execute("SELECT 1 FROM direct_notification_queue").fetchone()


def test_two_focus_windows_for_same_trip_update_one_pending_digest(monkeypatch):
    clock = instant("09:00")
    monkeypatch.setattr(notify.time, "time", lambda: clock.timestamp())
    with db_mod.get_db() as db:
        uid = add_user(db, "alice")
        pid = add_trip(db, uid)
        for start, end in [("09:00", "09:02"), ("09:05", "09:08")]:
            add_leg(db, pid, "Flight CA123", start, "11:00", zones=("UTC", "UTC"))
            seed.add_block(db, uid, "2026-12-11", start, end, "专注", "Focus", "human", "focus")
        notify.set_policy(db, uid, urgent="none")
    for start, end in [("09:00", "09:02"), ("09:05", "09:08")]:
        clock = instant(start)
        assert not trip_notifications.deliver_due(uid, clock)
        clock = instant(end)
        with db_mod.get_db() as db:
            assert notify.flush_holds(db, member(db, uid), clock)
    with db_mod.get_db() as db:
        row, = db.execute("SELECT * FROM triage_items WHERE kind='notification_digest' AND status='pending'")
        assert len(json.loads(row["payload_json"])["trip_topics"]) == 2
        assert "1 trip." in row["bullets_json"]
        assert not db.execute("SELECT 1 FROM direct_notification_queue").fetchone()


def test_slow_destination_does_not_backdate_later_users(monkeypatch):
    with db_mod.get_db() as db:
        users = [add_user(db, name, push=False) for name in ("alice", "bob")]
        pid = add_trip(db, *users)
        add_leg(db, pid, "Flight CA123", "09:00", "11:00", zones=("UTC", "UTC"))
        for uid in users:
            add_webhook(db, uid, "wecom")
    calls = []

    class Clock:
        @staticmethod
        def now(zone):
            return instant("09:30" if calls else "09:29").astimezone(zone)

    monkeypatch.setattr(app, "datetime", Clock)
    monkeypatch.setattr(notify, "_post_webhook", lambda *args: (not calls.append(args), "HTTP 200"))
    assert app._trip_notification_pass()
    assert len(calls) == 1


@pytest.mark.parametrize("boundary", ["expired", "quiet"])
def test_failed_connection_does_not_retry_past_the_window(monkeypatch, boundary):
    elapsed = 0
    monkeypatch.setattr(notify.time, "monotonic", lambda: elapsed)
    calls = []

    def refused(*args):
        nonlocal elapsed
        calls.append(elapsed)
        elapsed += 0.6
        return False, "not_connected"

    monkeypatch.setattr(notify, "_post_webhook", refused)
    with db_mod.get_db() as db:
        uid = add_user(db, "alice", push=False)
        add_webhook(db, uid, "wecom")
        before = instant("23:00") - timedelta(milliseconds=400)
        expiry = int(instant("23:00").timestamp()) if boundary == "expired" else None
        result = notify.dispatch_notification(db, member(db, uid), "title", "body", now=before, expires_at=expiry)
        assert calls == [0]
        assert result["results"][0]["status"] == ("expired" if expiry else "summary_queued")
        assert bool(db.execute("SELECT 1 FROM notification_holds").fetchone()) == (not expiry)
