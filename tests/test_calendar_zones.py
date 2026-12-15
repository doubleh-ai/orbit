"""Calendar-day projections must partition a trip without changing its ticket."""
from datetime import date

import pytest

from server import db, schedule, seed

# Sunday to Monday, across both a month and a year.
START = "2028-12-31"
NEXT = "2029-01-01"
TOKYO = "Asia/Tokyo"
SHANGHAI = "Asia/Shanghai"


@pytest.fixture
def trip(tmp_path, monkeypatch):
    monkeypatch.setenv("ORBIT_DATA_DIR", str(tmp_path))
    db.init_db()
    with db.get_db() as conn:
        uid = seed.new_user(conn, "traveler", "Traveler", None, home_tz=SHANGHAI)
        pid = seed.add_project(conn, uid, "night-flight", "夜航", "Flight", "", "", "",
                               domain="trip", tz=TOKYO, start=START, end="2029-01-04")
        yield conn, uid, pid


def intervals(blocks):
    return [(b["date"], b["start"], b["end"]) for b in blocks]


def test_overnight_splits_at_calendar_midnight_and_survives_week_boundaries(trip):
    conn, uid, pid = trip
    iid = seed.add_trip_item(conn, pid, "transit", "东京 → 上海", "Tokyo → Shanghai",
                             start="22:50", end="03:10", origin_tz=TOKYO, dest_tz=SHANGHAI, offset=1)
    blocks = schedule.trip_schedule_blocks(conn, uid, START, NEXT)
    assert intervals(blocks) == [(START, "21:50", "24:00"), (NEXT, "00:00", "03:10")]
    for block in blocks:
        assert block["trip_item_id"] == iid and block["id"] == -iid
        assert block["transit"] == {
            "departure": START + "T22:50+09:00", "arrival": NEXT + "T03:10+08:00",
        }
        assert schedule.blocks_for_day(conn, uid, block["date"], SHANGHAI) == [block]
    sunday = schedule.week_schedule(conn, uid, date(2028, 12, 25))["days"][-1]
    monday = schedule.week_schedule(conn, uid, date(2029, 1, 1))["days"][0]
    assert sunday["blocks"] + monday["blocks"] == blocks
    assert (sunday["total_busy_min"], monday["total_busy_min"]) == (130, 190)
    month = schedule.month_schedule(conn, uid, 2029, 1)["days"][0]
    assert month["blocks"] == [blocks[1]] and month["total_busy_min"] == 190
    assert not schedule.is_slot_free(conn, uid, START, "23:59", "24:00")
    assert not schedule.is_slot_free(conn, uid, NEXT, "01:00", "02:00")
    assert schedule.is_slot_free(conn, uid, NEXT, "03:10", "04:10")
    assert schedule.find_free_slots(conn, uid, NEXT, 30, "00:00", "03:40") == [
        {"start": "03:10", "end": "03:40"}
    ]


@pytest.mark.parametrize("arrival", ["00:00", "00:05"])
def test_midnight_and_short_tail_do_not_overbook(trip, arrival):
    conn, uid, pid = trip
    seed.add_trip_item(conn, pid, "transit", "夜航", "Flight", start="23:55", end=arrival,
                       origin_tz=SHANGHAI, dest_tz=SHANGHAI, offset=1)
    blocks = schedule.trip_schedule_blocks(conn, uid, START, NEXT)
    assert intervals(blocks[:1]) == [(START, "23:55", "24:00")]
    assert intervals(blocks[1:]) == ([] if arrival == "00:00" else [(NEXT, "00:00", arrival)])
    assert schedule.is_slot_free(conn, uid, NEXT, arrival, "00:30")
    assert schedule.is_slot_free(conn, uid, NEXT, "00:00", "00:01") == (arrival == "00:00")


def test_split_follows_owner_zone_not_ticket_dates(trip):
    conn, uid, pid = trip
    # Tokyo already rolled into January, but both endpoints are in December in Shanghai.
    seed.add_trip_item(conn, pid, "transit", "国内", "Domestic", start="22:30", end="00:20",
                       origin_tz=TOKYO, dest_tz=TOKYO, offset=1)
    assert intervals(schedule.trip_schedule_blocks(conn, uid, START, NEXT)) == [(START, "21:30", "23:20")]
    assert intervals(schedule.trip_schedule_blocks(conn, uid, START, NEXT, TOKYO)) == [
        (START, "22:30", "24:00"), (NEXT, "00:00", "00:20")
    ]
    # A same-day domestic ticket can likewise span two days for its owner.
    seed.add_trip_item(conn, pid, "transit", "凌晨", "Early", day=2, start="00:20", end="01:10",
                       origin_tz=TOKYO, dest_tz=TOKYO)
    assert intervals(schedule.trip_schedule_blocks(conn, uid, START, NEXT)) == [
        (START, "21:30", "23:20"), (START, "23:20", "24:00"), (NEXT, "00:00", "00:10")
    ]


def test_clock_rollback_does_not_remove_a_real_segment(trip):
    conn, uid, pid = trip
    # In New York, 05:45–06:15 UTC spans 01:45 EDT to 01:15 EST.
    day = "2029-11-04"
    conn.execute("UPDATE projects SET start_date=?,end_date=? WHERE id=?", (day, day, pid))
    seed.add_trip_item(conn, pid, "transit", "短程", "Short", start="05:45", end="06:15",
                       origin_tz="UTC", dest_tz="UTC")
    blocks = schedule.trip_schedule_blocks(conn, uid, day, day, "America/New_York")
    assert intervals(blocks) == [(day, "01:45", "02:15")]
    assert blocks[0]["transit"]["arrival"] == day + "T06:15+00:00"


def test_full_days_and_arrival_only_query_do_not_lose_transit(trip):
    conn, uid, pid = trip
    seed.add_trip_item(conn, pid, "transit", "夜车", "Train", start="22:00", end="05:00",
                       origin_tz=SHANGHAI, dest_tz=SHANGHAI, offset=3)
    arrival = "2029-01-03"
    blocks = schedule.trip_schedule_blocks(conn, uid, START, arrival)
    assert intervals(blocks) == [
        (START, "22:00", "24:00"), (NEXT, "00:00", "24:00"),
        ("2029-01-02", "00:00", "24:00"), (arrival, "00:00", "05:00")
    ]
    assert schedule.trip_schedule_blocks(conn, uid, arrival, arrival) == blocks[-1:]
    assert not schedule.find_free_slots(conn, uid, NEXT)
