"""Synthetic account pairs. Calendar suggestions must not expose private schedule sources."""

from datetime import UTC, date, datetime, timedelta

import pytest

from server import assistant_queries, db as db_mod, google_link, life_calendar, schedule, seed
from test_trip_notifications import add_leg, add_trip, add_user


DAY = date(2042, 4, 11)
NOW = datetime(2042, 4, 10, 1, 10, tzinfo=UTC)
QUERY = "Is @cal_host free at 09:00 on 2042-04-11 Tokyo time?"


@pytest.fixture
def pair(tmp_path, monkeypatch):
    monkeypatch.setenv("ORBIT_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("ORBIT_DEMO", "0")
    db_mod.init_db()
    with db_mod.get_db() as db:
        host_id = add_user(db, "cal_host", home="Asia/Tokyo", push=False)
        peer_id = add_user(db, "cal_peer", home="Asia/Shanghai", push=False)
        pid = add_trip(db, host_id)
        db.execute("UPDATE projects SET start_date='2042-04-11',end_date='2042-04-13' WHERE id=?", (pid,))
        db.execute("INSERT INTO user_delegation_grants(host_user_id,grantee_user_id,include_trips,created_at,updated_at) "
                   "VALUES (?,?,1,0,0)", (host_id, peer_id))
        host, peer = db.execute("SELECT * FROM users ORDER BY id").fetchall()
        yield db, host, peer, pid


def shared(db, host, tier="free_busy", *, trips=True, now=NOW):
    return schedule.shared_schedule_view(db, host, DAY, "Asia/Tokyo", True, tier, trips, True, now)


@pytest.mark.parametrize("tier", ["free_busy", "full"])
def test_overnight_trip_is_split_at_real_midnight_and_not_2359(pair, tier):
    db, host, _, pid = pair
    add_leg(db, pid, "NRT → CTS", "23:30", "02:30", offset=1)
    add_leg(db, pid, "Private other traveler", "14:30", "17:00", traveler="someone_else")
    view = shared(db, host, tier)
    first, second = view["days"][:2]
    assert (first["total_busy_min"], second["total_busy_min"]) == (30, 150)
    part, = first["blocks"]
    assert (part["end"], part["viewer_end"], part["end_day_delta"]) == ("24:00", "00:00", 1)
    continuation, = second["blocks"]
    assert (continuation["start"], continuation["end"]) == ("00:00", "02:30")
    assert "Private other traveler" not in str(view)
    assert ("NRT" in str(view)) == (tier == "full")
    west = schedule.shared_schedule_view(db, host, DAY, "Asia/Shanghai", True, tier, True, True, NOW)
    part, = west["days"][0]["blocks"]
    assert (part["viewer_end"], part["end_day_delta"]) == ("23:00", 0)


def test_unshared_trip_does_not_change_free_slots_rechecks_or_assistant_suggestions(pair, monkeypatch):
    db, host, peer, pid = pair
    db.execute("UPDATE user_delegation_grants SET include_trips=0")

    def owner_only(conn, uid, day, zone):
        assert uid == peer["id"], "A peer must not see their host's private Google snapshot"
        return [], []

    monkeypatch.setattr(google_link, "private_minutes", owner_only)
    before = shared(db, host, trips=False)
    add_leg(db, pid, "Private NRT → CTS", "09:00", "12:30")
    assert shared(db, host, trips=False) == before
    assert shared(db, host, "full", trips=False)["days"][0]["free_slots"] == before["days"][0]["free_slots"]
    assert schedule.shared_slot_available(db, host, DAY, "09:00", "10:00", False, now_utc=NOW)
    assert not schedule.is_slot_free(db, host["id"], DAY.isoformat(), "09:00", "10:00")
    reply = assistant_queries.contact_time(db, peer, QUERY, NOW)
    assert "09:00–09:30 Asia/Tokyo" in reply["en"] and "shared availability" in reply["en"]
    db.execute("UPDATE user_delegation_grants SET include_trips=1")
    assert not schedule.shared_slot_available(db, host, DAY, "09:00", "10:00", True, now_utc=NOW)
    assert shared(db, host)["days"][0]["free_slots"][0]["start"] == "12:30"
    reply = assistant_queries.contact_time(db, peer, QUERY, NOW)
    assert "12:30–13:00 Asia/Tokyo" in reply["en"] and "I’m unavailable" not in reply["en"]
    assert "Private" not in str(reply) and "NRT" not in str(reply)


def test_shared_clock_and_conflicts_are_rechecked_on_the_host_day(pair):
    db, host, _, _ = pair
    now = datetime(2042, 4, 11, 1, 12, tzinfo=UTC)
    slot = shared(db, host, now=now)["days"][0]["free_slots"][0]
    assert slot["start"] == "10:15"
    assert not shared(db, host, now=now + timedelta(days=1))["days"][0]["free_slots"]
    assert not schedule.shared_slot_available(db, host, DAY, "10:12", "11:12", False, now_utc=now)
    assert schedule.shared_slot_available(db, host, DAY, "10:15", "11:15", False, now_utc=now)
    seed.add_block(db, host["id"], DAY.isoformat(), "10:55", "11:15", "私事", "Private", "human", "meeting")
    assert not schedule.shared_slot_available(db, host, DAY, "10:15", "11:15", False, now_utc=now)
    assert schedule.shared_slot_available(db, host, DAY, "11:15", "12:15", False, now_utc=now)
    assert "Private" not in str(shared(db, host, "unknown", now=now))


@pytest.mark.parametrize("change", [
    "DELETE FROM user_delegation_grants",
    "UPDATE user_delegation_grants SET allow_view_schedule=0",
    "UPDATE user_delegation_grants SET include_trips=0",
    "UPDATE users SET home_timezone='UTC' WHERE username='cal_host'",
    "UPDATE users SET is_active=0 WHERE username='cal_peer'",
])
def test_stale_grant_cannot_query_busy_times(pair, change, monkeypatch):
    db, host, peer, _ = pair
    grant = db.execute("SELECT include_trips FROM user_delegation_grants").fetchone()
    db.execute(change)
    monkeypatch.setattr(schedule, "shared_busy_windows", lambda *args: pytest.fail("Stale grant was used"))
    assert life_calendar.candidates(db, peer, host, grant, DAY, "Asia/Tokyo", "09:00", "12:00", 30, NOW) is None


def test_revoke_during_selection_discards_all_shared_suggestions(pair, monkeypatch):
    db, host, peer, _ = pair
    original = schedule.shared_busy_windows

    def revoke(*args):
        windows = original(*args)
        db.execute("UPDATE user_delegation_grants SET allow_view_schedule=0")
        return windows

    monkeypatch.setattr(schedule, "shared_busy_windows", revoke)
    seed.add_block(db, host["id"], DAY.isoformat(), "09:00", "12:00", "客户", "Private", "human", "meeting")
    reply = assistant_queries.contact_time(db, peer, QUERY, NOW)
    assert "changed" in reply["en"] and "Suggested" not in reply["en"] and "12:00" not in str(reply)
    reply = assistant_queries.contact_time(db, peer, QUERY, NOW)
    assert "No calendar permission" in reply["en"] and "09:00–09:30 Asia/Tokyo" in reply["en"]


def test_no_proposal_crosses_midnight_on_the_other_calendar(pair):
    db, host, peer, _ = pair
    grant = db.execute("SELECT include_trips FROM user_delegation_grants").fetchone()
    # 00:30 Tokyo to 01:30 is 23:30 to 00:30 in Shanghai. A one-day proposal cannot represent it.
    fits = life_calendar.candidates(db, peer, host, grant, DAY, "Asia/Tokyo", "00:30", "02:00", 60, NOW)
    assert len(fits) == 1 and "01:00–02:00 Asia/Tokyo" in life_calendar.label(fits[0], "Asia/Tokyo")


def test_true_2359_not_expanded_to_midnight_and_dst_folds_never_auto_proposed(pair):
    db, host, peer, _ = pair
    seed.add_block(db, host["id"], DAY.isoformat(), "23:30", "23:59", "私事", "Private", "human", "meeting")
    assert schedule.shared_busy_windows(db, host, DAY, False) == [(1410, 1439)]
    assert shared(db, host)["days"][0]["total_busy_min"] == 29
    db.execute("UPDATE users SET home_timezone='Europe/London' WHERE id=?", (host["id"],))
    london = db.execute("SELECT * FROM users WHERE id=?", (host["id"],)).fetchone()
    grant = db.execute("SELECT include_trips FROM user_delegation_grants").fetchone()
    fold = date(2027, 10, 31)
    before = datetime(2027, 10, 29, tzinfo=UTC)
    assert not schedule.shared_slot_available(db, london, fold, "01:00", "01:30", True, now_utc=before)
    # 09:00 Shanghai is the second occurrence of 01:00 in London. The host's form cannot resolve it.
    fits = life_calendar.candidates(db, peer, london, grant, fold, "Asia/Shanghai", "09:00", "10:30", 30, before)
    assert len(fits) == 1 and "02:00–02:30 Europe/London" in life_calendar.label(fits[0], "Europe/London")
