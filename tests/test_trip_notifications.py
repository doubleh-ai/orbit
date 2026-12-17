from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

import pytest

from server import app as app_mod, db as db_mod, notify, trip_notifications


@pytest.fixture(autouse=True)
def database(tmp_path, monkeypatch):
    monkeypatch.setenv("ORBIT_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("ORBIT_DEMO", "0")
    db_mod.init_db()


def instant(hhmm, day="2026-12-11"):
    return datetime.fromisoformat(f"{day}T{hhmm}:00+00:00")


def add_user(db, name, locale="en", home="UTC", push=True):
    uid = db.execute(
        "INSERT INTO users(username,display_name,password_hash,locale,home_timezone,ics_token,created_at) "
        "VALUES (?,?,'unused',?,?,?,1)", (name, name, locale, home, name),
    ).lastrowid
    if push:
        db.execute(
            "INSERT INTO push_subscriptions(user_id,endpoint,p256dh,auth,created_at,last_used_at) "
            "VALUES (?,?,'','',1,1)", (uid, f"orbit-direct://{name}"),
        )
    return uid


def add_trip(db, owner, *members):
    pid = db.execute(
        "INSERT INTO projects(owner_id,slug,name_zh,name_en,domain,timezone,start_date,end_date,created_at,updated_at) "
        "VALUES (?,'private-trip','Private Trip','Private Trip','trip','Asia/Tokyo','2026-12-11','2026-12-14',1,1)",
        (owner,),
    ).lastrowid
    db.execute("INSERT INTO project_members VALUES (?,?,'owner',1)", (pid, owner))
    db.executemany("INSERT INTO project_members VALUES (?,?,'editor',1)", [(pid, uid) for uid in members])
    return pid


def add_leg(db, pid, title, start, end, *, badge="CA123", zones=("", ""), traveler=None, day=1, offset=0):
    return db.execute(
        "INSERT INTO trip_items(project_id,day_index,kind,start_time,end_time,origin_tz,dest_tz,day_offset,code_badge,"
        "title_zh,title_en,travelers_json,created_at) VALUES (?,?,'transit',?,?,?,?,?,?,?,?,?,1)",
        (pid, day, start, end, *zones, offset, badge, title, title, f'["{traveler}"]' if traveler else "[]"),
    ).lastrowid


def queued():
    with db_mod.get_db() as db:
        return [dict(row) for row in db.execute(
            "SELECT user_id,title,body,url,tag FROM direct_notification_queue ORDER BY id",
        )]


def test_due_times_shared_and_personal_dispatch_through_scheduler(monkeypatch):
    with db_mod.get_db() as db:
        alice = add_user(db, "alice", home="Asia/Tokyo")
        bob = add_user(db, "bob", locale="zh")
        add_user(db, "outsider")
        pid = add_trip(db, alice, bob)
        add_leg(db, pid, "Private Route PVG → NRT", "09:00", "13:00", traveler="alice")
        add_leg(db, pid, "Shared Route NRT → CTS", "17:00", "18:45")
        db.execute(
            "INSERT INTO notification_channels(user_id,provider,label,enabled,webhook_url) VALUES (?,?,?,1,?)",
            (alice, "bark", "local test", "https://example.invalid"),
        )
        db.execute(
            "INSERT INTO schedule_blocks(user_id,date,start_time,end_time,title_zh,title_en,track,kind,created_at) "
            "VALUES (?,'2026-12-11','11:00','11:30','Private Meeting','Private Meeting','human','meeting',1)", (alice,),
        )
    webhook = []
    monkeypatch.setattr(notify, "_post_webhook", lambda *args: (not webhook.append(args), "test HTTP 200"))

    class Clock:
        current = instant("00:59")

        @classmethod
        def now(cls, _zone):
            return cls.current

    monkeypatch.setattr(app_mod, "datetime", Clock)
    assert not app_mod._trip_notification_pass()
    Clock.current = instant("01:00")
    assert app_mod._trip_notification_pass()
    Clock.current = instant("04:00")
    assert app_mod._trip_notification_pass()
    Clock.current = instant("08:00")
    assert app_mod._trip_notification_pass()
    rows = queued()
    assert [(row["user_id"], row["title"]) for row in rows] == [
        (alice, "Scheduled flight departure"), (alice, "Scheduled flight landing"),
        (alice, "Scheduled flight departure"), (bob, "航班计划起飞时间已到"),
    ]
    assert "calendar commitment" in rows[0]["body"]
    assert "unconfirmed" in rows[1]["body"]
    assert "calendar commitment" not in rows[1]["body"]
    assert len(webhook) == 3 and "calendar commitment" in webhook[0][-1]
    assert all(row["url"] == f"/?trip_reminder={pid}#trips" for row in rows)
    assert len({row["tag"] for row in rows}) == len(rows)
    assert all(secret not in str((rows, webhook)) for secret in ("Private", "CA123", "Shared Route", "PVG", "NRT", "CTS"))


def test_overnight_meetup_uses_local_arrival_day_and_combines_simultaneous_landing():
    with db_mod.get_db() as db:
        alice = add_user(db, "alice")
        bob = add_user(db, "bob")
        carol = add_user(db, "carol")
        pid = add_trip(db, alice, bob, carol)
        add_leg(db, pid, "SFO → NRT", "12:00", "16:30", traveler="alice", offset=1)
        add_leg(db, pid, "HKG → NRT", "10:00", "15:50", traveler="bob", day=2)
        add_leg(db, pid, "HKG → KIX", "10:00", "16:30", traveler="carol", day=2)
    assert trip_notifications.deliver_due(bob, instant("06:50", "2026-12-12")) == 1
    due = instant("07:30", "2026-12-12")
    for uid in (alice, bob, carol):
        assert trip_notifications.deliver_due(uid, due) == 1
        assert trip_notifications.deliver_due(uid, due) == 0
    assert [(r["user_id"], r["title"]) for r in queued()] == [
        (bob, "Scheduled flight landing"), (alice, "Scheduled landing and travel meetup"),
        (bob, "Scheduled travel meetup"), (carol, "Scheduled flight landing"),
    ]
    assert all("12-12 16:30 UTC+0900" in r["body"] for r in queued()[1:])


@pytest.mark.parametrize("onward", ["15:00", "13:20"])
def test_shared_connection_supersedes_an_intermediate_arrival_meetup(onward):
    from server import travel

    with db_mod.get_db() as db:
        alice = add_user(db, "alice")
        bob = add_user(db, "bob")
        pid = add_trip(db, alice, bob)
        add_leg(db, pid, "HKG → NRT", "09:00", "14:00", traveler="alice")
        add_leg(db, pid, "PVG → NRT", "11:00", "14:00", traveler="bob")
        add_leg(db, pid, "NRT → CTS", onward, "16:50")
        items = [dict(r) for r in db.execute("SELECT * FROM trip_items WHERE project_id=?", (pid,))]
        project = dict(db.execute("SELECT * FROM projects WHERE id=?", (pid,)).fetchone())
        assert not travel.compute_trip_convergences(project, items)
    assert trip_notifications.deliver_due(alice, instant("05:00")) == 1
    assert trip_notifications.deliver_due(bob, instant("05:00")) == 1
    assert {r["title"] for r in queued()} == {"Scheduled flight landing"}


def test_midnight_tight_connection_does_not_issue_a_meetup_notice():
    with db_mod.get_db() as db:
        alice = add_user(db, "alice")
        bob = add_user(db, "bob")
        pid = add_trip(db, alice, bob)
        add_leg(db, pid, "HKG → NRT", "19:00", "23:30", traveler="alice")
        add_leg(db, pid, "PVG → NRT", "19:50", "23:45", traveler="bob")
        add_leg(db, pid, "NRT → CTS", "00:25", "02:25", day=2, traveler="alice")
    assert trip_notifications.deliver_due(alice, instant("14:45")) == 1
    assert trip_notifications.deliver_due(bob, instant("14:45")) == 1
    assert [r["title"] for r in queued()] == ["Scheduled flight landing"] * 2


def test_reschedule_missing_zones_rail_and_stale_events():
    with db_mod.get_db() as db:
        alice = add_user(db, "alice")
        pid = add_trip(db, alice)
        leg = add_leg(db, pid, "Flight WZ7200", "12:00", "15:00", zones=("Unknown/Zone", "UTC"))
        add_leg(db, pid, "CTS → NRT", "19:15", "20:00")  # too old at 12:00 UTC
        add_leg(db, pid, "NRT airport train", "12:00", "14:00", badge="G1234", zones=("UTC", "UTC"))
        add_leg(db, pid, "Tokyo → Osaka", "12:00", "14:00", badge="D45", zones=("UTC", "UTC"))
        edited = add_leg(db, pid, "PVG → NRT", "20:00", "22:30")
        db.execute("UPDATE trip_items SET start_time='21:00' WHERE id=?", (edited,))
    assert trip_notifications.deliver_due(alice, instant("12:00")) == 0
    assert trip_notifications.deliver_due(alice, instant("13:00")) == 1
    with db_mod.get_db() as db:
        db.execute("UPDATE trip_items SET start_time='21:20' WHERE id=?", (edited,))
    assert trip_notifications.deliver_due(alice, instant("13:20")) == 1
    assert trip_notifications.deliver_due(alice, instant("15:00")) == 1  # independently known landing zone
    with db_mod.get_db() as db:
        db.execute("UPDATE trip_items SET start_time='21:00', origin_tz='Unknown/Zone' WHERE id=?", (edited,))
        claims = db.execute("SELECT item_id,kind FROM trip_notification_claims ORDER BY scheduled_at").fetchall()
    assert trip_notifications.deliver_due(alice, instant("13:25")) == 0
    assert [tuple(r) for r in claims] == [(edited, "departure"), (edited, "departure"), (leg, "landing")]


def test_airport_ground_transport_does_not_trigger_flight_reminders():
    with db_mod.get_db() as db:
        alice = add_user(db, "alice")
        pid = add_trip(db, alice)
        for title in ("打车去机场", "Airport express to hotel", "机场快线", "接机 MU9002", "地铁到机场",
                      "Airport", "NRT → HND shuttle", "Taxi to flight CA888", "G1234"):
            add_leg(db, pid, title, "09:00", "10:00", badge="", zones=("Asia/Shanghai", "Asia/Shanghai"))
        flight = add_leg(db, pid, "MU9002", "09:00", "10:00", badge="", zones=("Asia/Shanghai", "Asia/Shanghai"))
    assert trip_notifications.deliver_due(alice, instant("01:00")) == 1
    assert trip_notifications.deliver_due(alice, instant("02:00")) == 1
    with db_mod.get_db() as db:
        assert {row[0] for row in db.execute("SELECT item_id FROM trip_notification_claims")} == {flight}


def test_concurrent_ticks_and_database_restart_do_not_repeat_delivery():
    with db_mod.get_db() as db:
        alice = add_user(db, "alice")
        pid = add_trip(db, alice)
        add_leg(db, pid, "PVG → NRT", "09:00", "13:00")
    now = instant("01:10")
    with ThreadPoolExecutor(max_workers=8) as pool:
        deliveries = list(pool.map(lambda _: trip_notifications.deliver_due(alice, now), range(8)))
    assert sum(deliveries) == 1
    db_mod.init_db()
    assert trip_notifications.deliver_due(alice, now) == 0
    assert len(queued()) == 1


def test_moving_a_leg_to_another_trip_preserves_its_existing_claim():
    with db_mod.get_db() as db:
        alice = add_user(db, "alice")
        source = add_trip(db, alice)
        target = add_trip(db, alice)
        item = add_leg(db, source, "PVG → NRT", "09:00", "13:00")
    now = instant("01:10")
    assert trip_notifications.deliver_due(alice, now) == 1
    with db_mod.get_db() as db:
        db.execute("UPDATE trip_items SET project_id=? WHERE id=?", (target, item))
        db.execute("DELETE FROM projects WHERE id=?", (source,))
    assert trip_notifications.deliver_due(alice, now) == 0
    assert len(queued()) == 1


def test_failed_delivery_leaves_one_in_app_receipt(monkeypatch):
    with db_mod.get_db() as db:
        alice = add_user(db, "alice")
        pid = add_trip(db, alice)
        add_leg(db, pid, "PVG → NRT", "09:00", "13:00")
    calls = []

    def dispatch(*args, **kwargs):
        calls.append(kwargs["tag"])
        return {"dispatched": 1, "results": [{"status": "webpush_error"}]}

    monkeypatch.setattr(notify, "dispatch_notification", dispatch)
    for _ in range(2):
        assert not trip_notifications.deliver_due(alice, instant("01:10"))
    assert len(calls) == 1
    with db_mod.get_db() as db:
        receipt, = db.execute("SELECT * FROM triage_items WHERE kind='trip_delivery'")
        assert receipt["user_id"] == alice and "unconfirmed" in receipt["title_en"]


def test_mixed_case_personal_routes_trigger_local_landing_and_meetup_once():
    with db_mod.get_db() as db:
        alice, bob, carol = [add_user(db, name) for name in ("alice", "bob", "carol")]
        pid = add_trip(db, alice, bob, carol)
        add_leg(db, pid, "ca123", "09:00", "13:00", badge="", traveler="alice",
                zones=("Asia/Shanghai", "Asia/Tokyo"))
        add_leg(db, pid, "hKg → NrT", "09:00", "13:50", badge="", traveler="bob")
        add_leg(db, pid, "Sfo → nrt", "12:00", "14:10", badge="", traveler="carol", offset=1)
        add_leg(db, pid, "Pvg → nrt", "09:00", "14:10", badge="", traveler="alice", day=2)
        add_leg(db, pid, "meet at 10", "09:00", "14:10", badge="", zones=("Asia/Shanghai", "Asia/Shanghai"))
        add_leg(db, pid, "g1037", "09:00", "14:10", badge="", zones=("Asia/Shanghai", "Asia/Shanghai"))
        add_leg(db, pid, "shuttle pvg → nrt", "09:00", "14:10", badge="", zones=("Asia/Shanghai", "Asia/Tokyo"))
    assert trip_notifications.deliver_due(alice, instant("01:00")) == 1
    assert trip_notifications.deliver_due(bob, instant("01:00")) == 1
    assert trip_notifications.deliver_due(carol, instant("01:00")) == 0
    assert trip_notifications.deliver_due(alice, instant("04:00")) == 1
    assert trip_notifications.deliver_due(bob, instant("04:50")) == 1
    due = instant("05:10", "2026-12-12")
    for uid in (alice, carol):
        assert trip_notifications.deliver_due(uid, due) == 1
        assert trip_notifications.deliver_due(uid, due) == 0
    assert not trip_notifications.deliver_due(bob, due)
    assert [row["title"] for row in queued()][-2:] == ["Scheduled landing and travel meetup"] * 2
