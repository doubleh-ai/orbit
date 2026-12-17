"""Local-only calendar sync with independent users and subscriptions."""

from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime

import pytest
from fastapi import HTTPException

from server import app, db as db_mod, schedule, seed, trip_notifications, trip_watch
from test_trip_notifications import add_user


OVERNIGHT = "DTSTART:20420411T154500Z\nDTEND:20420411T170000Z"
SHORT = "DTSTART:20420411T090000\nDURATION:PT45M"
CANCEL = "STATUS:CANCELLED"
ALL_DAY = "DTSTART;VALUE=DATE:20420411\nDTEND;VALUE=DATE:20420413"
SOURCE = "https://example.invalid/work"


@pytest.fixture
def users(tmp_path, monkeypatch):
    monkeypatch.setenv("ORBIT_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("ORBIT_DEMO", "0")
    db_mod.init_db()
    with db_mod.get_db() as db:
        return [add_user(db, name, home="Asia/Shanghai", push=False) for name in ("alice", "bob")]


def event(times, key="event", title="Review"):
    uid = f"UID:{key}\r\n" if key else ""
    return f"BEGIN:VEVENT\r\n{uid}SUMMARY:{title}\r\n{times}\r\nEND:VEVENT\r\n"


def sync(db, uid, body, label="Work", url="", sid=None):
    feed = "BEGIN:VCALENDAR\r\nVERSION:2.0\r\n" + body + "END:VCALENDAR"
    return app._sync_ics_subscription(db, uid, "Asia/Shanghai", label, url, feed, sub_id=sid)


def records(db, uid):
    return db.execute("SELECT * FROM schedule_blocks WHERE user_id=? AND kind='external_cal' ORDER BY id",
                      (uid,)).fetchall()


def test_overnight_sync_reexport_and_conflict_recalculation(users):
    uid = users[0]
    with db_mod.get_db() as db:
        user = db.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()
        result = sync(db, uid, event(OVERNIGHT))
        assert result["imported"] == result["parsed"] == 1
        rows = records(db, uid)
        assert [(r["date"], r["start_time"], r["end_time"]) for r in rows] == [
            ("2042-04-11", "23:45", "24:00"), ("2042-04-12", "00:00", "01:00"),
        ]
        exported = schedule.ics_feed(rows, "token")
        assert "DTEND:20420411T160000Z" in exported and "DTSTART:20420411T160000Z" in exported
        assert "DTEND:20420411T170000Z" in exported and "UID:event" not in exported
        start = datetime(2042, 4, 11, 15, 45, tzinfo=UTC)
        end = datetime(2042, 4, 11, 17, 0, tzinfo=UTC)
        reminder = trip_notifications.Reminder(1, 1, "landing", start, "revision")
        assert trip_notifications._meeting_overlap(db, user, reminder)
        impact = trip_watch._collisions(db, user, {}, [], int(start.timestamp()), int(end.timestamp()), set())
        assert impact["local_known"] and impact["local_min"] == 75
        focus = seed.add_block(db, uid, "2042-04-12", "00:20", "00:40", "写作", "Write", "human", "focus")
        schedule.recompute_conflicts(db, uid, "2042-04-12")
        assert db.execute("SELECT conflict FROM schedule_blocks WHERE id=?", (focus,)).fetchone()[0] == 1
        assert sync(db, uid, event(OVERNIGHT))["days"] == []
        assert db.execute("SELECT imported_count FROM ics_subscriptions").fetchone()[0] == 1
        assert sync(db, uid, event(SHORT, title="Moved"))["updated"] == 1
        remaining, = records(db, uid)
        assert remaining["id"] == rows[0]["id"] and remaining["end_time"] == "09:45"
        assert db.execute("SELECT conflict FROM schedule_blocks WHERE id=?", (focus,)).fetchone()[0] == 0
        assert schedule.is_slot_free(db, uid, "2042-04-12", "00:45", "01:00")
        assert sync(db, uid, event(CANCEL))["removed"] == 1
        assert sync(db, uid, event(CANCEL))["removed"] == 0


def test_cancel_is_scoped_by_owner_source_and_kind_even_with_the_same_uid_and_title(users):
    alice, bob = users
    with db_mod.get_db() as db:
        manual = seed.add_block(db, alice, "2042-04-11", "09:00", "09:45", "Review", "Review", "human", "meeting")
        first = sync(db, alice, event(SHORT), url=SOURCE)["subscription_id"]
        second = sync(db, alice, event(SHORT), url=SOURCE + "2")["subscription_id"]
        sync(db, bob, event(SHORT), url=SOURCE)
        assert first != second and len(records(db, alice)) == 2
        sync(db, alice, event(ALL_DAY), url=SOURCE, sid=first)
        assert len(records(db, alice)) == 3
        assert sync(db, alice, event(CANCEL), url=SOURCE, sid=first)["removed"] == 1
        survivor, = records(db, alice)
        assert survivor["subscription_id"] == second and survivor["start_time"] == "09:00"
        assert db.execute("SELECT kind FROM schedule_blocks WHERE id=?", (manual,)).fetchone()[0] == "meeting"
        with pytest.raises(HTTPException) as stale:
            sync(db, bob, event(CANCEL), url=SOURCE, sid=second)
        assert stale.value.status_code == 404 and len(records(db, bob)) == 1
        db.execute("DELETE FROM ics_subscriptions WHERE id=?", (first,))
        with pytest.raises(HTTPException):
            sync(db, alice, event(SHORT), url=SOURCE, sid=first)


def test_date_only_floating_days_duration_and_midnight_exclusive():
    pieces = schedule.parse_ics_events(event(ALL_DAY), "America/Los_Angeles")
    assert [(e["date"], e["start"], e["end"]) for e in pieces] == [
        ("2042-04-11", "00:00", "24:00"), ("2042-04-12", "00:00", "24:00"),
    ]
    whole, = schedule.parse_ics_events(event("DTSTART;VALUE=DATE:20420411"))
    assert (whole["start"], whole["end"]) == ("00:00", "24:00")
    part, = schedule.parse_ics_events(event("DTSTART:20420411T230000\nDURATION:PT1H"))
    assert part["end"] == "24:00"
    short, = schedule.parse_ics_events(event("DTSTART:20420411T235955\nDURATION:PT5S"))
    assert (short["start"], short["end"]) == ("23:59", "24:00")
    timed, = schedule.parse_ics_events(event("DTSTART;TZID=Europe/London:20270328T003000\nDURATION:PT2H"), "UTC")
    assert (timed["start"], timed["end"]) == ("00:30", "02:30")
    before, after = schedule.parse_ics_events(event("DTSTART;TZID=Europe/London:20270327T120000\nDURATION:P1D"), "UTC")
    assert (before["start"], after["end"]) == ("12:00", "11:00")
    with pytest.raises(ValueError):
        schedule.parse_ics_events("BEGIN:VCALENDAR\n" + event(CANCEL))


def test_pasted_legacy_subscription_is_reused_and_repaired_without_claiming_new_sources(users):
    uid = users[0]
    with db_mod.get_db() as db:
        original = sync(db, uid, event(SHORT))
        sid = original["subscription_id"]
        db.execute("UPDATE schedule_blocks SET start_time='23:45',end_time='23:30' WHERE subscription_id=?", (sid,))
        db.execute("INSERT INTO ics_subscriptions(user_id,label,created_at) VALUES (?,'Work',2)", (uid,))
        assert sync(db, uid, event(OVERNIGHT))["subscription_id"] == sid
        assert len(records(db, uid)) == 2
        sync(db, uid, event(OVERNIGHT), label="Family")
        assert sync(db, uid, event(CANCEL))["removed"] == 1
        assert [r["source"] for r in records(db, uid)] == ["Family", "Family"]
        assert sync(db, uid, event(SHORT, key=""))["imported"] == 1
        assert sync(db, uid, event(SHORT, key=""))["imported"] == 0
        assert sync(db, uid, event(CANCEL, key=""))["removed"] == 0


def test_method_cancel_is_a_calendar_property_not_an_alarm_or_a_second_calendar(users):
    uid = users[0]
    with db_mod.get_db() as db:
        alarm = "BEGIN:VALARM\nMETHOD:CANCEL\nSTATUS:CANCELLED\nSUMMARY:Reminder\nEND:VALARM"
        imported = sync(db, uid, event(SHORT + "\n" + alarm) + event(OVERNIGHT, "second"))
        assert imported["imported"] == 2 and records(db, uid)[0]["title_en"] == "Review"
        joined = event(SHORT) + "END:VCALENDAR\nBEGIN:VCALENDAR\nMETHOD:CANCEL\n" + event("", "second")
        with pytest.raises(HTTPException) as invalid:
            sync(db, uid, joined)
        assert invalid.value.status_code == 422 and len(records(db, uid)) == 3
        assert sync(db, uid, "METHOD:CANCEL\n" + event("", "second"))["removed"] == 1
        remaining, = records(db, uid)
        assert remaining["external_uid"] == "event"


@pytest.mark.parametrize("bad", [
    event("DTSTART:20420411T120000\nDTEND:20420411T110000"),
    event("DTSTART:20420230T110000"),
    event("DTSTART;TZID=No/Zone:20420411T120000"),
    event("DTSTART;VALUE=DATE:20420411\nDTEND;VALUE=DATE:20990411"),
    event("DTSTART:20420411T110000\nDURATION:PT0S"),
    event(SHORT) * 201,
    "BEGIN:VEVENT\nUID:event\nSTATUS:CANCELLED",
    event(SHORT + "\nBEGIN:VALARM\nSUMMARY:Unclosed alarm"),
    event("DURATION:PT20M"),
])
def test_invalid_or_oversized_feed_never_partially_applies_a_cancellation(users, bad):
    uid = users[0]
    with db_mod.get_db() as db:
        sync(db, uid, event(SHORT))
        with pytest.raises(HTTPException) as invalid:
            sync(db, uid, event(CANCEL) + bad)
        assert invalid.value.status_code == 422
        assert len(records(db, uid)) == 1


def test_concurrent_pastes_and_long_uids_cannot_duplicate_or_truncate_identity(users):
    uid = users[0]
    prefix = "shared-prefix-" * 14

    def paste(_):
        with db_mod.get_db() as db:
            return sync(db, uid, event(OVERNIGHT, prefix + "1") + event(SHORT, prefix + "2"))

    with ThreadPoolExecutor(max_workers=3) as pool:
        outcomes = list(pool.map(paste, range(3)))
    assert len({r["subscription_id"] for r in outcomes}) == 1
    assert sum(r["imported"] for r in outcomes) == 2
    with db_mod.get_db() as db:
        assert len(records(db, uid)) == 3
        sync(db, uid, event(CANCEL, prefix + "1"))
        assert records(db, uid)[0]["external_uid"] == prefix + "2"
