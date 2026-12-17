"""No provider I/O. Drive trip mutations against a disposable, clock-controlled database."""

import json

import pytest

from server import agent_brain, app, db as db_mod, heartbeat, ledger, notify, schedule, seed, trip_notifications
from test_trip_notifications import add_leg, add_trip, add_user, database as database, instant, queued


@pytest.fixture(autouse=True)
def local_only(monkeypatch):
    def unexpected(*args, **kwargs):
        pytest.fail("Unexpected outbound notification")

    monkeypatch.setattr("server.notification_http.post", unexpected)


def test_inferred_airport_clock_and_personal_track_match_after_rebooking(monkeypatch):
    with db_mod.get_db() as db:
        alice, bob = add_user(db, "Alice"), add_user(db, "bob")
        pid = add_trip(db, alice, bob)
        leg = add_leg(db, pid, "PVG → NRT", "09:00", "13:00", traveler="alice")
        day = "2026-12-11"
        block, = schedule.trip_schedule_blocks(db, alice, day, day)
        assert (block["start"], block["end"]) == ("01:00", "04:00")
    monkeypatch.setattr(trip_notifications.time, "time", lambda: instant("01:00").timestamp())
    assert trip_notifications.deliver_due(alice, instant("01:00")) == 1
    patch = app.TripItemPatch(start_time="09:30", travelers=["bob"])
    assert app.patch_trip_item(leg, patch, ctx={"user": {"id": alice}})["calendar_target"] is None
    with db_mod.get_db() as db:
        assert not schedule.trip_schedule_blocks(db, alice, day, day)
        block, = schedule.trip_schedule_blocks(db, bob, day, day)
        assert (block["start"], block["end"]) == ("01:30", "04:00")
        changes = {r[0]: r[1] for r in db.execute("SELECT user_id,bullets_json FROM triage_items WHERE kind='trip_change'")}
        assert "no longer on your track" in changes[alice]
        assert "09:30" in changes[bob]
        trip_notifications.prune_direct_queue(db, alice, "Alice", int(instant("01:01").timestamp()))
    assert not queued()
    assert not trip_notifications.deliver_due(alice, instant("01:30"))
    assert trip_notifications.deliver_due(bob, instant("01:30")) == 1
    assert [row["user_id"] for row in queued()] == [bob]


def test_edit_returns_true_home_calendar_day_and_rejects_impossible_arrival_atomically(tmp_path, monkeypatch):
    from test_v0171_coop_fixes import _setup

    maya, _, pid = _setup(tmp_path, monkeypatch)
    response = maya.post(f"/api/trips/{pid}/items", {
        "kind": "transit", "date": "2031-04-11", "title": "HND → LAX",
        "start_time": "00:30", "end_time": "18:00", "travelers": ["mayademo"],
    })
    assert response.status_code == 201, response.text
    leg = response.json()["id"]
    path = f"/api/trips/items/{leg}"
    reply = maya.patch(path, {"date": "2031-04-12", "day_offset": -1})
    assert reply.status_code == 200, reply.text
    assert reply.json()["calendar_target"] == {"day": "2031-04-11", "block_id": -leg}
    state = maya.get("/api/state?schedule_date=2031-04-11").json()
    item, = [r for r in state["trip_items"] if r["id"] == leg]
    block, = [r for r in state["schedule"] if r.get("trip_item_id") == leg]
    assert (item["origin_tz"], item["dest_tz"]) == ("Asia/Tokyo", "America/Los_Angeles")
    assert item["duration_min"] == 570
    assert block["id"] == -leg and block["start"] == "23:30"
    assert block["transit"]["arrival"] == "2031-04-11T18:00-07:00"
    project = next(p for p in state["projects"] if p["id"] == pid)
    # 08:30 the prior day in LA is 00:30 in Tokyo. Equal instants are invalid too.
    for arrival in ("08:00", "08:30"):
        bad = maya.patch(path, {"date": "2031-04-08", "end_time": arrival, "base_version": item["version"]})
        assert bad.status_code == 422, bad.text
    final = maya.get("/api/state?schedule_date=2031-04-11").json()
    assert next(i for i in final["trip_items"] if i["id"] == leg) == item
    assert next(p for p in final["projects"] if p["id"] == pid)["version"] == project["version"]
    assert final["triage"] == state["triage"]
    assert maya.patch(path, {"start_time": ""}).json()["calendar_target"] is None


@pytest.mark.parametrize("status", ["cancelled", "Canceled"])
def test_cancelled_trip_never_occupies_calendar_or_appears_in_shared_whereabouts(status):
    with db_mod.get_db() as db:
        uid = add_user(db, "alice")
        user = db.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()
        pid = add_trip(db, uid)
        add_leg(db, pid, "PVG → NRT", "09:00", "13:00", zones=("Asia/Shanghai", "Asia/Tokyo"))
        add_leg(db, pid, "NRT → CTS", "12:25", "14:00", badge="AB200")
        now = instant("01:00")
        day = now.date().isoformat()

        def shared():
            return schedule.shared_schedule_view(db, user, now.date(), "UTC", True, "full", True, False, now)

        assert schedule.trip_schedule_blocks(db, uid, day, day)
        assert schedule.trip_day_banners(db, uid, day, day)
        assert schedule.day_timezone_jump(db, uid, day)
        assert shared()["trips"]
        assert heartbeat._trip_signal(db, user, now).key == f"trip_alert:{pid}:overlap_transfer"
        db.execute("UPDATE projects SET status=? WHERE id=?", (status, pid))
        assert not schedule.trip_schedule_blocks(db, uid, day, day)
        assert not schedule.trip_day_banners(db, uid, day, day)
        assert not schedule.day_timezone_jump(db, uid, day)
        assert not shared()["trips"] and "PVG" not in json.dumps(shared())
        assert heartbeat._trip_signal(db, user, now) is None
        assert not list(trip_notifications._due_reminders(db, user, now))


@pytest.mark.parametrize("dst", [False, True])
def test_rebooking_finds_own_next_leg_across_date_line_or_spring_clock_change(dst, monkeypatch):
    monkeypatch.setattr(trip_notifications.time, "time", lambda: instant("00:00", "2026-03-07").timestamp())
    with db_mod.get_db() as db:
        alice, bob = add_user(db, "alice"), add_user(db, "bob")
        pid = add_trip(db, alice, bob)
        if dst:
            db.execute("UPDATE projects SET start_date='2026-03-08',end_date='2026-03-09' WHERE id=?", (pid,))
            inbound = add_leg(db, pid, "SEA → LAX", "00:05", "01:10", traveler="alice")
            arrival, other, onward, end = "01:50", "03:05", "03:30", "04:55"
        else:
            inbound = add_leg(db, pid, "HND → LAX", "00:30", "17:00", traveler="alice", day=2, offset=-1)
            arrival, other, onward, end = "18:00", "18:05", "18:50", "21:00"
        add_leg(db, pid, "LAX → SFO", other, end, traveler="bob")
        add_leg(db, pid, "LAX → SEA", onward, end, traveler="alice")
    app.patch_trip_item(inbound, app.TripItemPatch(end_time=arrival), ctx={"user": {"id": alice}})
    with db_mod.get_db() as db:
        change, = db.execute("SELECT user_id,bullets_json FROM triage_items WHERE kind='trip_change'")
        assert change["user_id"] == alice
        text = change["bullets_json"]
        assert "SEA" in text and "less than an hour" in text
        assert "SFO" not in text and "last recorded leg" not in text


@pytest.mark.parametrize("mutation", ["reschedule", "delete", "reassign", "activity"])
def test_snoozed_rebooking_rechecks_current_personal_connection(monkeypatch, mutation):
    now = instant("08:00")
    monkeypatch.setattr(trip_notifications.time, "time", lambda: now.timestamp())
    with db_mod.get_db() as db:
        alice, bob = add_user(db, "alice"), add_user(db, "bob")
        pid = add_trip(db, alice, bob)
        inbound = add_leg(db, pid, "PVG → NRT", "09:00", "11:00", traveler="alice", zones=("UTC", "UTC"))
        next_id = add_leg(db, pid, "Private onward", "12:45", "14:00", traveler="alice", zones=("UTC", "UTC"))
        if mutation == "activity":
            db.execute("UPDATE trip_items SET kind='activity' WHERE id=?", (next_id,))
        add_leg(db, pid, "Bob only", "12:35", "14:15", traveler="bob", zones=("UTC", "UTC"))
    ctx = {"user": {"id": alice}}
    app.patch_trip_item(inbound, app.TripItemPatch(end_time="12:30"), ctx=ctx)
    wake = int(instant("08:30").timestamp())
    with db_mod.get_db() as db:
        card, = db.execute("SELECT * FROM triage_items WHERE kind='trip_change'")
        assert "Private onward" in card["bullets_json"]
        db.execute("UPDATE triage_items SET status='snoozed',wake_at=? WHERE id=?", (wake, card["id"]))
    if mutation in ("delete", "activity"):
        app.delete_trip_item(next_id, ctx=ctx)
    elif mutation == "reassign":
        app.patch_trip_item(next_id, app.TripItemPatch(travelers=["bob"]), ctx=ctx)
    else:
        app.patch_trip_item(next_id, app.TripItemPatch(start_time="13:40"), ctx=ctx)
    with db_mod.get_db() as db:
        fresh = db.execute("SELECT * FROM triage_items WHERE id=?", (card["id"],)).fetchone()
        assert (fresh["status"], fresh["wake_at"]) == ("snoozed", wake)
        lines = fresh["bullets_json"]
        assert "12:30" in lines and "Private onward" not in lines and "Bob only" not in lines
        assert ("last recorded leg" in lines) == (mutation != "reschedule")
        assert trip_notifications.reconcile_notices(db, alice) == 0


def test_rebooking_expiry_and_code_follow_each_recipients_own_leg(monkeypatch):
    now = instant("08:00")
    monkeypatch.setattr(trip_notifications.time, "time", lambda: now.timestamp())
    with db_mod.get_db() as db:
        alice, bob = add_user(db, "alice"), add_user(db, "bob")
        pid = add_trip(db, alice, bob)
        leg = add_leg(db, pid, "PVG → NRT", "09:00", "12:00", traveler="alice", zones=("UTC", "UTC"))
    patch = app.TripItemPatch(date="2026-12-12", badge="XX123", travelers=["bob"])
    app.patch_trip_item(leg, patch, ctx={"user": {"id": alice}})
    with db_mod.get_db() as db:
        cards = {c["user_id"]: c for c in db.execute("SELECT * FROM triage_items WHERE kind='trip_change'")}
        assert "CA123" in cards[alice]["title_en"] and "XX123" in cards[bob]["title_en"]
        assert "2026-12-12" not in cards[alice]["bullets_json"]
        now = instant("02:00", "2026-12-12")
        for uid in (alice, bob):
            heartbeat.retire_stale_snoozes(db, uid)
        assert [r[0] for r in db.execute("SELECT user_id FROM triage_items WHERE status='pending'")] == [bob]
        now = instant("02:00", "2026-12-13")
        heartbeat.retire_stale_snoozes(db, bob)
        assert not db.execute("SELECT 1 FROM triage_items WHERE status='pending'").fetchone()


@pytest.mark.parametrize("old_day,new_day,recipient", [(1, 1, None), (1, 3, "bob"), (3, 1, "alice")])
def test_editing_past_flight_only_notifies_recipient_with_a_live_booking(monkeypatch, old_day, new_day, recipient):
    monkeypatch.setattr(trip_notifications.time, "time", lambda: instant("02:00", "2026-12-12").timestamp())
    with db_mod.get_db() as db:
        alice, bob = add_user(db, "alice"), add_user(db, "bob")
        pid = add_trip(db, alice, bob)
        leg = add_leg(db, pid, "PVG → NRT", "09:00", "12:00", traveler="alice", day=old_day)
    patch = app.TripItemPatch(date=f"2026-12-{10 + new_day}", travelers=["bob"])
    app.patch_trip_item(leg, patch, ctx={"user": {"id": alice}})
    with db_mod.get_db() as db:
        rows = db.execute("SELECT username FROM triage_items t JOIN users u ON t.user_id=u.id "
                          "WHERE kind='trip_change' AND status='pending'")
        assert [r["username"] for r in rows] == ([recipient] if recipient else [])


def test_background_pass_retires_a_change_at_midnight_in_arrival_zone(monkeypatch):
    now = instant("07:59", "2026-12-12")  # Still Dec 11 in Los Angeles, Dec 12 at origin and at home.
    monkeypatch.setattr(trip_notifications.time, "time", lambda: now.timestamp())
    with db_mod.get_db() as db:
        uid = add_user(db, "alice", home="Asia/Shanghai", push=False)
        pid = add_trip(db, uid)
        leg = add_leg(db, pid, "HND → LAX", "00:30", "17:00", day=2, offset=-1)
    app.patch_trip_item(leg, app.TripItemPatch(end_time="18:00"), ctx={"user": {"id": uid}})
    assert not app._trip_notification_pass()
    now = instant("08:00", "2026-12-12")
    assert app._trip_notification_pass()
    assert not app._trip_notification_pass()
    with db_mod.get_db() as db:
        row, = db.execute("SELECT status FROM triage_items WHERE kind='trip_change'")
        assert row["status"] == "dismissed"


def test_older_rebooking_rebuilt_from_live_track_and_retired_on_lost_access(monkeypatch):
    monkeypatch.setattr(trip_notifications.time, "time", lambda: instant("08:00").timestamp())
    with db_mod.get_db() as db:
        alice, bob = add_user(db, "alice"), add_user(db, "bob")
        pid = add_trip(db, alice, bob)
        leg = add_leg(db, pid, "PVG → NRT", "09:00", "12:00", traveler="bob", zones=("UTC", "UTC"))
        add_leg(db, pid, "Alice only", "12:20", "14:00", traveler="alice", zones=("UTC", "UTC"))
        add_leg(db, pid, "Bob only", "12:40", "14:30", traveler="bob", zones=("UTC", "UTC"))
        card = seed.add_triage(db, bob, "briefing", "roam", "trip_change", "旧版", "Old", ["旧的"], ["Old"],
                               payload={"item_id": leg}, pid=pid)
    db_mod.init_db()
    with db_mod.get_db() as db:
        assert heartbeat.retire_stale_snoozes(db, bob) == 1
        assert heartbeat.retire_stale_snoozes(db, bob) == 0
        text = db.execute("SELECT bullets_json FROM triage_items WHERE id=?", (card,)).fetchone()[0]
        assert "Bob only" in text and "Alice only" not in text and "Old" not in text
        db.execute("DELETE FROM project_members WHERE project_id=? AND user_id=?", (pid, bob))
        assert heartbeat.retire_stale_snoozes(db, bob) == 1
        assert db.execute("SELECT status FROM triage_items WHERE id=?", (card,)).fetchone()[0] == "dismissed"


@pytest.mark.parametrize("source", ["calendar", "document", "ledger"])
def test_snoozed_rebooking_rechecks_private_advice_in_both_directions(monkeypatch, source):
    now = instant("07:00")
    monkeypatch.setattr(trip_notifications.time, "time", lambda: now.timestamp())
    with db_mod.get_db() as db:
        alice, bob = add_user(db, "alice", home="Asia/Shanghai"), add_user(db, "bob")
        pid = add_trip(db, alice, bob)
        leg = add_leg(db, pid, "PVG → NRT", "09:00", "11:00", traveler="alice", zones=("UTC", "UTC"))
        if source == "calendar":
            warning = "Your calendar overlaps"
            db.execute("INSERT INTO schedule_blocks(user_id,date,start_time,end_time,title_zh,title_en,track,kind,created_at) "
                       "VALUES (?,'2026-12-11','17:45','18:15','私事','Private appointment','human','meeting',1)", (alice,))
        elif source == "document":
            warning = "document in your private vault"
            seed.add_vault_item(db, alice, "document", "证件", "Private identity", "2026-12-13")
        else:
            warning = "unsettled trip expenses"
            lid = ledger.ensure_trip_ledger(db, pid, alice)
            db.execute("INSERT INTO ledger_entries(ledger_id,payer_key,amount,amount_base,title_zh,title_en,created_at) "
                       "VALUES (?,'alice',100,100,'花费','Private expense',1)", (lid,))
    app.patch_trip_item(leg, app.TripItemPatch(end_time="12:00"), ctx={"user": {"id": alice}})
    with db_mod.get_db() as db:
        card, = db.execute("SELECT * FROM triage_items WHERE kind='trip_change'")
        assert warning in card["bullets_json"]
        wake = int(instant("08:00").timestamp())
        db.execute("UPDATE triage_items SET status='snoozed',wake_at=? WHERE id=?", (wake, card["id"]))
        if source == "calendar":
            db.execute("UPDATE schedule_blocks SET start_time='20:00',end_time='20:30' WHERE user_id=?", (alice,))
        elif source == "document":
            db.execute("UPDATE life_vault SET expiry_date='2027-09-01' WHERE user_id=?", (alice,))
        else:
            db.execute("INSERT INTO ledger_entries(ledger_id,entry_type,payer_key,beneficiaries_json,amount,amount_base,"
                       "title_zh,title_en,created_at) VALUES (?,'settlement','bob','[\"alice\"]',50,50,'平账','Paid',1)",
                       (lid,))
        assert trip_notifications.reconcile_notices(db, alice) == 1
        row, = db.execute("SELECT * FROM triage_items WHERE kind='trip_change'")
        assert row["id"] == card["id"] and row["status"] == "snoozed" and row["wake_at"] == wake
        assert warning not in row["bullets_json"] and "12:00" in row["bullets_json"]
        assert "Private" not in row["payload_json"] and "2027-09-01" not in row["payload_json"]
        if source == "calendar":
            db.execute("UPDATE schedule_blocks SET start_time='19:30' WHERE user_id=?", (alice,))
        elif source == "document":
            db.execute("UPDATE life_vault SET expiry_date='2026-12-12' WHERE user_id=?", (alice,))
        else:
            db.execute("DELETE FROM ledger_entries WHERE ledger_id=? AND entry_type='settlement'", (lid,))
        assert trip_notifications.reconcile_notices(db, alice) == 1
        row, = db.execute("SELECT * FROM triage_items WHERE kind='trip_change'")
        assert warning in row["bullets_json"]
        assert trip_notifications.reconcile_notices(db, alice) == 0


def test_rebookings_share_one_balance_check_per_book_and_skip_unchanged_history(monkeypatch):
    monkeypatch.setattr(trip_notifications.time, "time", lambda: instant("07:00").timestamp())
    with db_mod.get_db() as db:
        alice, bob = add_user(db, "alice"), add_user(db, "bob")
        pid = add_trip(db, alice, bob)
        lid = ledger.ensure_trip_ledger(db, pid, alice)
        legs = [add_leg(db, pid, title, start, end, traveler="alice", zones=("UTC", "UTC"))
                for title, start, end in (("PVG → NRT", "09:00", "12:00"), ("NRT → CTS", "14:00", "16:00"))]
    for leg in legs:
        app.patch_trip_item(leg, app.TripItemPatch(badge="XX123"), ctx={"user": {"id": alice}})
    calls, summarize = [], ledger.summarize_ledger

    def counted(book, *args, **kwargs):
        calls.append(book["id"])
        return summarize(book, *args, **kwargs)

    monkeypatch.setattr(ledger, "summarize_ledger", counted)
    with db_mod.get_db() as db:
        assert trip_notifications.reconcile_notices(db, alice) == 0
        assert calls == []
        db.execute("INSERT INTO ledger_entries(ledger_id,payer_key,amount,amount_base,title_zh,title_en,created_at) "
                   "VALUES (?,'alice',100,100,'花费','Private expense',1)", (lid,))
        assert trip_notifications.reconcile_notices(db, alice) == 2
        assert trip_notifications.reconcile_notices(db, alice) == 0
        assert calls == [lid]
        cards = list(db.execute("SELECT * FROM triage_items WHERE kind='trip_change' AND status='pending'"))
        assert len(cards) == 2 and all("unsettled trip expenses" in c["bullets_json"] for c in cards)
        db.execute("UPDATE ledger_entries SET allocation_pending=1 WHERE ledger_id=?", (lid,))
        assert trip_notifications.reconcile_notices(db, alice) == 2
        assert calls == [lid, lid]
        assert not db.execute("SELECT 1 FROM triage_items WHERE bullets_json LIKE '%unsettled trip expenses%'").fetchone()


def test_shared_rebooking_uses_only_recipient_schedule_and_ledger_identity(monkeypatch):
    monkeypatch.setattr(trip_notifications.time, "time", lambda: instant("07:00").timestamp())
    with db_mod.get_db() as db:
        alice, bob, cam = add_user(db, "Alice"), add_user(db, "bob"), add_user(db, "cam")
        pid = add_trip(db, alice, bob, cam)
        lid = ledger.ensure_trip_ledger(db, pid, alice)
        leg = add_leg(db, pid, "PVG → NRT", "09:00", "11:00", zones=("UTC", "UTC"))
        db.execute("INSERT INTO ledger_entries(ledger_id,payer_key,amount,amount_base,beneficiaries_json,"
                   "title_zh,title_en,created_at) VALUES (?,'Alice',100,100,'[\"bob\"]','花费','Private expense',1)", (lid,))
    app.patch_trip_item(leg, app.TripItemPatch(end_time="12:00"), ctx={"user": {"id": alice}})
    with db_mod.get_db() as db:
        db.execute("INSERT INTO schedule_blocks(user_id,date,start_time,end_time,title_zh,title_en,track,kind,created_at) "
                   "VALUES (?,'2026-12-11','11:30','12:30','私事','Private appointment','human','meeting',1)", (cam,))
        seed.add_vault_item(db, cam, "document", "证件", "Private identity", "2026-12-13")
        for uid in (alice, bob, cam):
            assert trip_notifications.reconcile_notices(db, uid) == int(uid == cam)
        rows = list(db.execute("SELECT * FROM triage_items WHERE kind='trip_change'"))
        assert len(rows) == 3
        for row in rows:
            assert ("unsettled trip expenses" in row["bullets_json"]) == (row["user_id"] != cam)
            assert ("document in your private vault" in row["bullets_json"]) == (row["user_id"] == cam)
            assert ("Your calendar overlaps" in row["bullets_json"]) == (row["user_id"] == cam)
            assert "Private" not in row["bullets_json"] + row["payload_json"]


def test_old_invalid_times_never_return_a_negative_duration():
    with db_mod.get_db() as db:
        uid = add_user(db, "alice")
        pid = add_trip(db, uid)
        leg = add_leg(db, pid, "PVG → NRT", "09:00", "09:30", zones=("Asia/Shanghai", "Asia/Tokyo"))
        row = db.execute("SELECT * FROM trip_items WHERE id=?", (leg,)).fetchone()
        project = db.execute("SELECT * FROM projects WHERE id=?", (pid,)).fetchone()
        assert app._trip_row(row, project, "UTC")["duration_min"] is None


def test_transfer_duty_follows_personal_legs_and_never_wakes_after_reassignment(monkeypatch):
    now = instant("08:00")

    class Clock:
        @staticmethod
        def now(zone):
            return now.astimezone(zone)

    monkeypatch.setattr(heartbeat, "datetime", Clock)
    with db_mod.get_db() as db:
        alice, bob = add_user(db, "alice"), add_user(db, "bob")
        pid = add_trip(db, alice, bob)
        add_leg(db, pid, "PVG → NRT", "09:00", "12:00", traveler="alice")
        leg = add_leg(db, pid, "NRT → CTS", "12:30", "14:30", traveler="alice")
        a, b = db.execute("SELECT * FROM users ORDER BY id")
        signal = heartbeat._trip_signal(db, a, now)
        assert signal.key == f"trip_alert:{pid}:tight_transfer"
        assert heartbeat._trip_signal(db, b, now) is None
        card = heartbeat._run_agent(db, a, {"autonomy_gear": "copilot", "slug": "navi"},
                                    "2026-12-11", now, signal, "en")["undo_payload"]["item_id"]
        db.execute("UPDATE triage_items SET status='snoozed',wake_at=1 WHERE id=?", (card,))
        assert not heartbeat.retire_stale_snoozes(db, alice)
    app.patch_trip_item(leg, app.TripItemPatch(travelers=["bob"]), ctx={"user": {"id": alice}})
    with db_mod.get_db() as db:
        heartbeat.wake_due_items(db, alice)
        row = db.execute("SELECT status,wake_at,payload_json FROM triage_items WHERE id=?", (card,)).fetchone()
        assert (row["status"], row["wake_at"]) == ("dismissed", None)
        assert "duty_key" not in json.loads(row["payload_json"])


@pytest.mark.parametrize("via", ["chat", "undo", "trip"])
def test_all_delete_paths_retire_only_the_superseded_transit_change(via, monkeypatch):
    monkeypatch.setattr(trip_notifications.time, "time", lambda: instant("00:00").timestamp())
    with db_mod.get_db() as db:
        uid = add_user(db, "alice")
        pid = add_trip(db, uid)
        leg = add_leg(db, pid, "PVG → NRT", "09:00", "12:00")
        other = add_leg(db, pid, "NRT → CTS", "15:00", "16:30")
    for item_id in (leg, other):
        app.patch_trip_item(item_id, app.TripItemPatch(badge="XX101"), ctx={"user": {"id": uid}})
    with db_mod.get_db() as db:
        assert db.execute("UPDATE triage_items SET status='snoozed',wake_at=1 WHERE kind='trip_change'").rowcount == 2
        if via == "chat":
            agent_brain.apply_action(db, uid, "navi", {"type": "delete_trip_item", "item_id": leg, "title": "Leg"}, pid)
        elif via == "undo":
            heartbeat.reverse_run_action(db, uid, {"kind": "delete_trip_item", "item_id": leg})
    if via == "trip":
        app.delete_trip_item(leg, ctx={"user": {"id": uid}})
    with db_mod.get_db() as db:
        assert [tuple(r) for r in db.execute(
            "SELECT status,wake_at FROM triage_items WHERE kind='trip_change' ORDER BY id"
        )] == [("dismissed", None), ("snoozed", 1)]


@pytest.mark.parametrize("mutation", ["reschedule", "delete", "reassign"])
def test_withdraw_failed_flight_and_other_travelers_meetup_together(monkeypatch, mutation):
    now = instant("12:05")
    monkeypatch.setattr(trip_notifications.time, "time", lambda: now.timestamp())
    monkeypatch.setattr(notify, "_post_webhook", lambda *a, **kw: (False, "HTTP 400"))
    with db_mod.get_db() as db:
        alice, bob = add_user(db, "alice", push=False), add_user(db, "bob", push=False)
        pid = add_trip(db, alice, bob)
        leg = add_leg(db, pid, "PVG → NRT", "09:00", "12:00", zones=("UTC", "UTC"), traveler="alice")
        add_leg(db, pid, "HKG → NRT", "09:00", "11:30", zones=("UTC", "UTC"), traveler="bob")
        for uid in (alice, bob):
            db.execute("INSERT INTO notification_channels(user_id,provider,label,enabled,webhook_url) "
                       "VALUES(?,'bark','synthetic',1,'https://synthetic.invalid/hook')", (uid,))
    for uid in (alice, bob):
        assert not trip_notifications.deliver_due(uid, now)
    with db_mod.get_db() as db:
        rows = list(db.execute("SELECT user_id,title_en FROM triage_items WHERE kind='trip_delivery' ORDER BY id"))
        assert len(rows) == 2 and "landing and travel meetup" in rows[0][1] and "travel meetup" in rows[1][1]
        db.execute("UPDATE triage_items SET status='snoozed',wake_at=1 WHERE user_id=?", (bob,))
    ctx = {"user": {"id": alice}}
    if mutation == "delete":
        app.delete_trip_item(leg, ctx=ctx)
    else:
        patch = {"end_time": "12:20"} if mutation == "reschedule" else {"travelers": ["bob"]}
        app.patch_trip_item(leg, app.TripItemPatch(**patch), ctx=ctx)
    with db_mod.get_db() as db:
        heartbeat.wake_due_items(db, bob)
        assert [tuple(r) for r in db.execute("SELECT status,wake_at FROM triage_items WHERE kind='trip_delivery'")] == [
            ("dismissed", None), ("dismissed", None),
        ]
        assert db.execute("SELECT count(*) FROM notification_logs WHERE status='failed'").fetchone()[0] == 2
    if mutation == "reschedule":
        now = instant("12:20")
        for uid in (alice, bob):
            assert not trip_notifications.deliver_due(uid, now)
            assert not trip_notifications.deliver_due(uid, now)
        with db_mod.get_db() as db:
            receipts = [r[0] for r in db.execute(
                "SELECT title_en FROM triage_items WHERE status='pending' AND kind='trip_delivery'")]
            assert len(receipts) == 2 and all("12:20" in title for title in receipts)
            db.execute("UPDATE notification_channels SET enabled=0")
        now = instant("12:50")
        assert app._trip_notification_pass()  # No UI visit, active channel or due snooze required.
        assert not app._trip_notification_pass()
        with db_mod.get_db() as db:
            assert not db.execute("SELECT 1 FROM triage_items WHERE kind='trip_delivery' AND status='pending'").fetchone()


@pytest.mark.parametrize("mixed", [False, True])
def test_digest_after_quiet_hours_rechecks_its_trip_without_losing_other_topics(monkeypatch, mixed):
    now = instant("09:10")
    monkeypatch.setattr(trip_notifications.time, "time", lambda: now.timestamp())
    with db_mod.get_db() as db:
        uid = add_user(db, "alice")
        pid = add_trip(db, uid)
        leg = add_leg(db, pid, "PVG → NRT", "09:00", "12:00", zones=("UTC", "UTC"))
        db.execute("UPDATE users SET notify_urgent='none',quiet_hours='08:00-09:10' WHERE id=?", (uid,))
        if mixed:
            notify._hold(db, uid, "UTC", None, False, int(instant("09:00").timestamp()), None)
            db.execute("INSERT INTO schedule_blocks(user_id,date,start_time,end_time,title_zh,title_en,track,kind,created_at) "
                       "VALUES (?,'2026-12-11','11:00','11:30','Meeting','Meeting','human','meeting',1)", (uid,))
    assert not trip_notifications.deliver_due(uid, instant("09:00"))
    with db_mod.get_db() as db:
        user = dict(db.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone())
        assert notify.flush_holds(db, user, now)
        db.execute("UPDATE triage_items SET status='snoozed',wake_at=1 WHERE kind='notification_digest'")
    app.delete_trip_item(leg, ctx={"user": user})
    with db_mod.get_db() as db:
        heartbeat.wake_due_items(db, uid)
        row, = db.execute("SELECT status,bullets_json FROM triage_items WHERE kind='notification_digest'")
        if mixed:
            assert row["status"] == "pending"
            bullets = json.loads(row["bullets_json"])
            assert len(bullets["zh"]) == len(bullets["en"]) == 1
            assert "1 upcoming calendar" in bullets["en"][0]
        else:
            assert row["status"] == "dismissed"
