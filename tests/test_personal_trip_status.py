from datetime import UTC, date, datetime

from server import db as db_mod, schedule, timezones
from test_v0171_coop_fixes import _setup


def test_split_departures_same_day_countdown_overnight_return_and_calendar(tmp_path, monkeypatch):
    first, second, pid = _setup(tmp_path, monkeypatch)
    def add(username, day, start, end, origin, dest, title, offset=0):
        r = first.post(f"/api/trips/{pid}/ingest/commit", {
            "kind": "transit", "title_zh": title, "day_index": day, "travelers": [username],
            "start_time": start, "end_time": end, "origin_tz": origin, "dest_tz": dest, "day_offset": offset,
        })
        assert r.status_code == 201, r.text

    add("jodemo", 1, "21:00", "23:00", "Asia/Shanghai", "Asia/Tokyo", "PVG → KIX")
    add("mayademo", 2, "08:00", "11:00", "Asia/Shanghai", "Asia/Tokyo", "PVG → KIX")
    add("mayademo", 4, "23:30", "02:00", "Asia/Tokyo", "Asia/Shanghai", "KIX → PVG", offset=1)
    assert first.post(f"/api/trips/{pid}/items", {"kind": "stay", "title": "Shared stay", "day_index": 2,
                                                   "end_day": 4, "travelers": []}).status_code == 201

    class Clock(datetime):
        instant = datetime(2031, 4, 10, 12, 59, tzinfo=UTC)
        @classmethod
        def now(cls, tz=None):
            return cls.instant.astimezone(tz)
    monkeypatch.setattr(timezones, "datetime", Clock)

    # Global status also works through a state request scoped to an unrelated project.
    work = first.post("/api/projects", {"name": "Workspace", "domain": "work"}).json()["id"]
    def shield(actor):
        return actor.get("/api/state").json()["travel_shield"]

    owner = first.get(f"/api/state?project_id={work}&schedule_date=2031-04-13").json()["travel_shield"]
    assert (owner["project_id"], owner["active"], owner["days_until"]) == (pid, False, 1)
    assert (owner["start_date"], owner["end_date"]) == ("2031-04-11", "2031-04-14")
    assert (shield(second)["days_until"], shield(second)["active"]) == (0, False)
    Clock.instant = datetime(2031, 4, 10, 13, tzinfo=UTC)
    assert shield(second)["active"] and not shield(first)["active"]
    Clock.instant = datetime(2031, 4, 10, 23, 59, tzinfo=UTC)
    assert shield(first)["days_until"] == 0 and not shield(first)["active"]
    Clock.instant = datetime(2031, 4, 11, tzinfo=UTC)
    assert shield(first)["active"]
    Clock.instant = datetime(2031, 4, 13, 17, 59, tzinfo=UTC)
    assert shield(first)["active"]
    Clock.instant = datetime(2031, 4, 13, 18, tzinfo=UTC)
    assert shield(first) is None and shield(second)["active"]
    with db_mod.get_db() as db:
        user = db.execute("SELECT * FROM users WHERE username='mayademo'").fetchone()
        week = schedule.trip_day_banners(db, user["id"], "2031-04-10", "2031-04-15")
        assert sorted(week) == ["2031-04-11", "2031-04-12", "2031-04-13", "2031-04-14"]
        external = schedule.shared_schedule_view(db, user, date(2031,4,10), "UTC", True, "free_busy", True, False,
                                                 datetime(2031,4,10,14,tzinfo=UTC))
        trip = next(t for t in external["trips"] if t["id"] == pid)
        assert not trip["active"] and trip["start_date"] == "2031-04-11"


def test_other_traveler_only_and_shared_transit(tmp_path, monkeypatch):
    first, second, pid = _setup(tmp_path, monkeypatch)
    path = f"/api/trips/{pid}/items"
    assert first.post(path, {"kind":"transit", "title":"Solo", "day_index":1, "travelers":["jodemo"]}).status_code == 201
    with db_mod.get_db() as db:
        row = db.execute("SELECT * FROM projects WHERE id=?", (pid,)).fetchone()
        from server.trip_status import personal_window
        assert personal_window(db, row, "mayademo", "UTC") is None
    assert first.post(path, {"kind":"transit", "title":"Shared", "day_index":3, "travelers":[]}).status_code == 201
    with db_mod.get_db() as db:
        row = db.execute("SELECT * FROM projects WHERE id=?", (pid,)).fetchone()
        assert personal_window(db, row, "mayademo", "UTC").departure.date() == date(2031,4,12)
        assert personal_window(db, row, "jodemo", "UTC").departure.date() == date(2031,4,10)
