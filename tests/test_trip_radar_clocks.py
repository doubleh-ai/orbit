"""Traveler-specific radar across local midnight, the date line and daylight saving."""

from server import travel


PROJECT = {"start_date": "2026-04-11", "timezone": "Asia/Shanghai"}


def leg(i, route, start, end, *people, day=1, offset=0, **extra):
    return {"id": i, "kind": "transit", "day_index": day, "day_offset": offset, "travelers": list(people),
            "title_zh": route, "start_time": start, "end_time": end, **extra}


def test_meetup_uses_landing_day_even_when_departures_are_on_different_days():
    legs = [leg(1, "HND → LAX", "00:30", "18:00", "amy", day=2, offset=-1),
            leg(2, "SFO → LAX", "17:15", "18:45", "ben")]
    meetup, = travel.compute_trip_convergences(PROJECT, legs)
    assert (meetup["day"], meetup["wait_min"], meetup["travelers"]) == (1, 45, ["amy", "ben"])
    legs[1]["day_index"] = 2
    assert travel.compute_trip_convergences(PROJECT, legs) == []


def test_shared_onward_leg_suppresses_intermediate_meetup_for_everyone():
    legs = [leg(1, "PVG → NRT", "22:10", "02:00", "amy", offset=1),
            leg(2, "HGH → NRT", "22:40", "02:40", "ben", offset=1)]
    meetup, = travel.compute_trip_convergences(PROJECT, legs)
    assert (meetup["day"], meetup["wait_min"]) == (2, 40)
    legs.append(leg(3, "NRT → CTS", "04:15", "06:00", day=2))
    assert travel.compute_trip_convergences(PROJECT, legs) == []


def test_only_booked_flights_decide_a_meetup_even_with_a_shared_shuttle():
    flights = [leg(1, "PVG → NRT", "09:00", "12:00", "amy"),
               leg(2, "HGH → NRT", "09:20", "12:20", "ben")]
    shuttle = leg(3, "机场接驳巴士", "13:30", "14:30", code_badge="BUS")
    meetup, = travel.compute_trip_convergences(PROJECT, [*flights, shuttle])
    assert meetup["wait_min"] == 20
    assert meetup["last_arrival_at"] == int(travel._radar_legs(PROJECT, flights)[-1]["arrive"].timestamp())
    assert not travel.compute_trip_convergences(PROJECT, [flights[0], {**flights[1], "code_badge": "DIRECT-AM"}])


def test_midnight_does_not_invite_a_traveler_to_wait_during_a_short_connection():
    flights = [leg(1, "PVG → NRT", "20:00", "23:30", "amy"),
               leg(2, "HGH → NRT", "20:20", "23:45", "ben")]
    onward = leg(3, "NRT → CTS", "00:25", "02:25", "amy", day=2)
    assert not travel.compute_trip_convergences(PROJECT, [*flights, onward])
    meetup, = travel.compute_trip_convergences(PROJECT, [*flights, {**onward, "start_time": "08:10"}])
    assert meetup["wait_min"] == 15


def test_previous_day_connection_sorts_by_instant_and_requires_both_legs():
    legs = [leg(1, "HND → LAX", "00:30", "18:00", "amy", "ben", day=2, offset=-1),
            leg(2, "LAX → SEA", "18:50", "21:30", "ben", "cam", origin_tz="America/Los_Angeles")]
    warning, = travel.detect_transfer_alerts(PROJECT, legs)
    assert (warning["kind"], warning["travelers"]) == ("tight_transfer", ["ben"])
    assert "50 min" in warning["title"]["en"]
    legs[1]["travelers"] = ["cam"]
    assert travel.detect_transfer_alerts(PROJECT, legs) == []


def test_overnight_connection_counts_only_passengers_with_adjacent_legs():
    legs = [leg(1, "HGH → NRT", "19:30", "23:30", "amy", "ben"),
            leg(2, "HND → CTS", "01:05", "02:40", "ben", "cam", day=2)]
    warning, = travel.detect_transfer_alerts({}, legs)
    assert (warning["kind"], warning["travelers"]) == ("cross_airport_transfer", ["ben"])
    assert "Day 2" in warning["title"]["en"] and "95 min" in warning["title"]["en"]
    legs[1]["start_time"] = "05:00"
    assert travel.detect_transfer_alerts({}, legs) == []


def test_daylight_saving_wait_uses_elapsed_time_even_with_same_airport_zone():
    project = {"start_date": "2026-03-08", "timezone": "Asia/Tokyo"}
    legs = [leg(1, "SEA → LAX", "00:05", "01:50", "amy"),
            leg(2, "LAX → SFO", "03:30", "04:45", "amy")]
    warning, = travel.detect_transfer_alerts(project, legs)
    assert "40 min" in warning["title"]["en"]
    legs[1] = leg(3, "SFO → LAX", "01:10", "03:30", "ben")
    meetup, = travel.compute_trip_convergences(project, legs)
    assert meetup["wait_min"] == 40


def test_overnight_delay_turns_a_tight_transfer_into_a_conflict_for_the_right_passenger():
    flight = leg(1, "HGH → NRT", "21:10", "02:10", "amy", "ben", offset=1, code_badge="AB100")
    onward = leg(2, "NRT → CTS", "02:40", "04:00", "ben", "cam", day=2, code_badge="CD200")
    assert travel.detect_transfer_alerts(PROJECT, [flight, onward])[0]["kind"] == "tight_transfer"
    flight["end_time"] = "03:15"
    warning, = travel.detect_transfer_alerts(PROJECT, [flight, onward])
    assert (warning["kind"], warning["travelers"]) == ("overlap_transfer", ["ben"])
    assert "35 分钟" in warning["title"]["zh"] and "35 min" in warning["title"]["en"]
    assert "AB100" in warning["title"]["zh"] and "CD200" in warning["title"]["en"]
    assert not travel.detect_transfer_alerts({**PROJECT, "status": "Canceled"}, [flight, onward])
    assert not travel.detect_transfer_alerts(PROJECT, [flight, {**flight, "id": 3}])
    assert not travel.detect_transfer_alerts(PROJECT, [flight, {**onward, "code_badge": "DIRECT-AM"}])
    assert not travel.detect_transfer_alerts(PROJECT, [flight, {**onward, "travelers": ["cam"]}])


def test_relative_unzoned_legs_keep_project_clock_and_shared_warning():
    legs = [leg(1, "Train A", "8:00", "9:30"), leg(2, "Train B", "10:30", "12:00")]
    warning, = travel.detect_transfer_alerts({}, legs, [{"username": "amy"}, {"username": "ben"}])
    assert warning["travelers"] == [] and "60 min" in warning["title"]["en"]


def test_intervening_personal_leg_breaks_only_that_persons_shared_pair():
    legs = [leg(1, "Train A", "8:00", "9:30", code_badge="G1"),
            leg(2, "Train B", "9:40", "10:20", "amy", code_badge="G2"),
            leg(3, "Train C", "10:30", "12:00", code_badge="G3")]
    reports = travel.detect_transfer_alerts(PROJECT, legs, [{"username": "amy"}, {"username": "ben"}])
    assert len(reports) == 3
    assert next(r for r in reports if "G1 → G3" in r["title"]["en"])["travelers"] == ["ben"]
    assert all(r["travelers"] == ["amy"] for r in reports if "G2" in r["title"]["en"])


def test_duty_skips_another_passengers_warning_before_selecting_own(tmp_path, monkeypatch):
    from server import db as db_mod, heartbeat
    from test_trip_notifications import add_leg, add_trip, add_user, instant

    monkeypatch.setenv("ORBIT_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("ORBIT_DEMO", "0")
    db_mod.init_db()
    with db_mod.get_db() as db:
        amy, ben = add_user(db, "Amy"), add_user(db, "ben")
        pid = add_trip(db, amy, ben)
        db.execute("UPDATE projects SET end_date=start_date WHERE id=?", (pid,))
        add_leg(db, pid, "PVG → NRT", "06:00", "10:00")
        add_leg(db, pid, "NRT → HND", "11:35", "12:20", traveler="amy")
        onward = add_leg(db, pid, "HND → CTS", "13:00", "17:00")
        db.execute("""UPDATE trip_items SET travelers_json='["amy","ben"]'
                      WHERE project_id=? AND travelers_json='[]'""", (pid,))
        a, b = db.execute("SELECT * FROM users ORDER BY id")
        now = instant("00:00")
        assert heartbeat._trip_signal(db, a, now).key == f"trip_alert:{pid}:tight_transfer"
        assert heartbeat._trip_signal(db, b, now).key == f"trip_alert:{pid}:cross_airport_transfer"
        db.execute("UPDATE trip_items SET start_time='13:55' WHERE id=?", (onward,))
        assert heartbeat._trip_signal(db, a, now) is None
        assert heartbeat._trip_signal(db, b, now).key == f"trip_alert:{pid}:cross_airport_transfer"
