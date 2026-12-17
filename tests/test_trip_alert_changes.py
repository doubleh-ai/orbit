"""Unseen combined flight alerts can lose one event before their first display."""

import json
from contextlib import closing
from datetime import timedelta
from types import SimpleNamespace

import pytest

from server import db, trip_changes, trip_notifications as alerts, webpush
from test_orbit_api import app, register  # noqa: F401
from test_push_ownership import DIRECT, PUSH, other, provider, resolve, subscribe  # noqa: F401
from test_trip_notifications import add_leg, add_trip, add_user, instant

COMBINED = "Scheduled landing and travel meetup"
LANDING = "Scheduled flight landing"
MEETUP = "Scheduled travel meetup"
SECOND = {"client_id": "second-device"}
LATER = {"client_id": "new-device"}


@pytest.fixture
def clock(monkeypatch):
    clock = SimpleNamespace(now=instant("12:00"))
    monkeypatch.setattr(alerts.time, "time", lambda: clock.now.timestamp())
    return clock


@pytest.fixture
def owner(app, clock):
    with closing(register(app, "trip-receiver")) as device:
        yield device


@pytest.fixture
def trip(owner, clock, provider):
    user = owner.get("/api/me").json()["user"]
    uid = user["id"]
    with db.get_db() as conn:
        conn.execute("UPDATE users SET locale='en',home_timezone='UTC',quiet_hours='',focus_dnd=0 WHERE id=?", (uid,))
        peer = add_user(conn, "peer-traveler", push=False)
        pid = add_trip(conn, uid, peer)
        own = add_leg(conn, pid, "PVG → NRT", "09:00", "12:00", zones=("UTC", "UTC"),
                      badge="QA101", traveler=user["username"])
        leg = add_leg(conn, pid, "HKG → NRT", "08:00", "12:00", zones=("UTC", "UTC"),
                      badge="QA202", traveler="peer-traveler")
    return SimpleNamespace(uid=uid, username=user["username"], pid=pid, peer=peer, own=own, leg=leg, clock=clock)


def queued(trip):
    with db.get_db() as conn:
        return [dict(r) for r in conn.execute(
            "SELECT * FROM direct_notification_queue WHERE user_id=? AND url=? ORDER BY id",
            (trip.uid, f"/?trip_reminder={trip.pid}#trips"),
        )]


def queue_combined(owner, trip, *, web=False):
    if web:
        subscribe(owner)
    else:
        owner.post(f"{PUSH}/subscribe/direct", DIRECT).raise_for_status()
    assert alerts.deliver_due(trip.uid, trip.clock.now) == 1
    row, = queued(trip)
    assert row["title"] == COMBINED and row["delivered_at"] is None
    return row


def change(owner, trip, reason):
    if reason in ("airport", "delay", "restore", "reassign"):
        patch = {"airport": {"title": "HKG → HND"}, "delay": {"end_time": "14:00"},
                 "restore": {"title": "HKG → NRT"}, "reassign": {"travelers": ["peer-traveler"]}}[reason]
        leg = trip.own if reason == "reassign" else trip.leg
        owner.patch(f"/api/trips/items/{leg}", patch).raise_for_status()
        return
    with db.get_db() as conn:
        if reason in ("member", "revoked"):
            conn.execute("DELETE FROM project_members WHERE project_id=? AND user_id=?",
                         (trip.pid, trip.peer if reason == "member" else trip.uid))
            return
        assert reason in ("arrived", "estimate")
        project = conn.execute("SELECT * FROM projects WHERE id=?", (trip.pid,)).fetchone()
        item = conn.execute("SELECT * FROM trip_items WHERE id=?", (trip.own,)).fetchone()
        at = instant("11:58" if reason == "arrived" else "14:00")
        report = {"kind": reason, "time": {"at": int(at.timestamp()), "zone": "UTC"},
                  "recorded_at": int(trip.clock.now.timestamp()),
                  "source_version": trip_changes.transit_version(item, project)}
        conn.execute(
            "INSERT INTO trip_watches(user_id,project_id,traveler,arrival_item_id,buffer_min,until_at,"
            "baseline_at,baseline_zone,created_at,report_json) VALUES(?,?,?,?,50,?,?,'UTC',?,?)",
            (trip.uid, trip.pid, trip.username, trip.own, int(instant("18:00").timestamp()),
             int(instant("12:00").timestamp()), int(instant("11:00").timestamp()), json.dumps(report)),
        )


def pull(owner, device=DIRECT):
    return owner.get(f"{PUSH}/pull", params=device).raise_for_status().json()["items"]


def check_reduced(item, expected, trip):
    assert item["title"] == expected
    assert item["url"] == f"/?trip_reminder={trip.pid}#trips"
    assert "12:00 UTC+0000" in item["body"]
    assert ("unconfirmed" in item["body"]) == (expected == LANDING)
    assert ("meetup" in item["body"]) == (expected == MEETUP)
    assert all(x not in str(item) for x in ("PVG", "HKG", "NRT", "HND", "QA101", "QA202", "peer-traveler", trip.username))


@pytest.mark.parametrize("reason", ["airport", "delay", "member", "arrived"])
@pytest.mark.parametrize("scheduler_first", [False, True])
def test_unread_direct_copy_keeps_only_the_valid_event(owner, trip, reason, scheduler_first):
    original = queue_combined(owner, trip)
    change(owner, trip, reason)
    db.init_db()
    if scheduler_first:
        alerts.deliver_due(trip.uid, trip.clock.now)
    item, = pull(owner)
    check_reduced(item, MEETUP if reason == "arrived" else LANDING, trip)
    assert (item["id"], item["created_at"]) == (original["id"], original["created_at"])
    assert resolve(owner, item["notice"]).json()["title"] == item["title"]
    assert not alerts.deliver_due(trip.uid, trip.clock.now) and not pull(owner)


@pytest.mark.parametrize("reason", ["airport", "arrived"])
@pytest.mark.parametrize("scheduler_first", [False, True])
def test_web_push_first_display_rechecks_both_events_and_owner(owner, other, trip, provider, reason, scheduler_first):
    original = queue_combined(owner, trip, web=True)
    assert provider == [{"notice": original["client_id"]}]
    key = original["client_id"]
    change(owner, trip, reason)
    db.init_db()
    if scheduler_first:
        alerts.deliver_due(trip.uid, trip.clock.now)
    assert resolve(other, key, True).status_code == 404
    item = resolve(owner, key, True).raise_for_status().json()
    check_reduced(item, MEETUP if reason == "arrived" else LANDING, trip)
    assert resolve(owner, key, True).status_code == 404
    assert resolve(owner, key).json()["title"] == item["title"]
    assert not alerts.deliver_due(trip.uid, trip.clock.now) and len(provider) == 1
    stored, = queued(trip)
    assert stored["id"] == original["id"] and stored["created_at"] == original["created_at"]


@pytest.mark.parametrize("web", [False, True])
def test_only_a_live_click_resolves_the_travelers_own_leg(owner, other, trip, web):
    row = queue_combined(owner, trip, web=web)
    notice = row["client_id"] if web else f"dp.{row['id']}"
    display = resolve(owner, notice, True).json() if web else pull(owner)[0]
    assert "flight" not in display and "item_id" not in display
    assert resolve(other, notice).status_code == 404
    target = resolve(owner, notice).raise_for_status().json()["flight"]
    leg = next(item for item in owner.get("/api/state").json()["trip_items"] if item["id"] == trip.own)
    assert target == {"project_id": trip.pid, "item_id": trip.own, "version": leg["version"],
                      "kind": "landing_meetup", "at": int(trip.clock.now.timestamp())}
    change(owner, trip, "delay")
    assert resolve(owner, notice).status_code == 404


def test_delay_preserves_landing_and_delivers_the_later_meetup_only_once(owner, trip):
    queue_combined(owner, trip)
    change(owner, trip, "delay")
    first, = pull(owner)
    check_reduced(first, LANDING, trip)
    trip.clock.now = instant("14:00")
    db.init_db()
    assert alerts.deliver_due(trip.uid, trip.clock.now) == 1
    later, = pull(owner)
    assert later["id"] != first["id"]
    assert later["title"] == MEETUP and "14:00 UTC+0000" in later["body"]
    assert resolve(owner, first["notice"]).status_code == 404
    assert not alerts.deliver_due(trip.uid, trip.clock.now) and not pull(owner)


def test_same_time_departure_airport_edit_invalidates_click_and_restoration_never_replays(owner, trip):
    trip.clock.now = instant("09:00")
    owner.post(f"{PUSH}/subscribe/direct", DIRECT).raise_for_status()
    assert alerts.deliver_due(trip.uid, trip.clock.now) == 1
    original, = pull(owner)
    assert original["title"] == "Scheduled flight departure"
    assert resolve(owner, original["notice"]).status_code == 200
    path = f"/api/trips/items/{trip.own}"
    owner.patch(path, {"title": "SHA → NRT"}).raise_for_status()
    assert resolve(owner, original["notice"]).status_code == 404
    assert not alerts.deliver_due(trip.uid, trip.clock.now) and not pull(owner)
    owner.patch(path, {"title": "PVG → NRT"}).raise_for_status()
    db.init_db()
    assert not alerts.deliver_due(trip.uid, trip.clock.now) and not pull(owner)


@pytest.mark.parametrize("reason", ["revoked", "estimate", "reassign"])
@pytest.mark.parametrize("web", [False, True])
def test_no_partial_display_when_both_events_are_invalid(owner, trip, provider, reason, web):
    original = queue_combined(owner, trip, web=web)
    change(owner, trip, reason)
    if web:
        assert resolve(owner, original["client_id"], True).status_code == 404
    else:
        assert not pull(owner)
    db.init_db()
    assert not alerts.deliver_due(trip.uid, trip.clock.now) and not pull(owner)
    assert len(provider) == int(web)


def test_already_displayed_combined_copy_never_replays_on_edit_or_restoration(owner, trip):
    queue_combined(owner, trip)
    item, = pull(owner)
    assert item["title"] == COMBINED
    change(owner, trip, "airport")
    assert resolve(owner, item["notice"]).status_code == 404
    assert not alerts.deliver_due(trip.uid, trip.clock.now) and not pull(owner)
    change(owner, trip, "restore")
    db.init_db()
    assert not alerts.deliver_due(trip.uid, trip.clock.now) and not pull(owner)


def read_first_device(owner, trip, monkeypatch, *, interrupted):
    for device in (DIRECT, SECOND):
        owner.post(f"{PUSH}/subscribe/direct", device).raise_for_status()
    if interrupted:
        # The first copy committed before shutdown. Its peer was claimed but never attempted.
        send = alerts._send_target

        def stop_after_first(*args, **kwargs):
            assert send(*args, **kwargs)
            raise SystemExit("shutdown after first device")

        with monkeypatch.context() as pause:
            pause.setattr(alerts, "_send_target", stop_after_first)
            with pytest.raises(SystemExit):
                alerts.deliver_due(trip.uid, trip.clock.now)
    else:
        assert alerts.deliver_due(trip.uid, trip.clock.now) == 1
    delivered, = pull(owner)
    assert delivered["title"] == COMBINED
    return delivered


@pytest.mark.parametrize("interrupted", [False, True])
def test_recovery_only_updates_the_original_unread_device(owner, trip, monkeypatch, interrupted):
    delivered = read_first_device(owner, trip, monkeypatch, interrupted=interrupted)
    change(owner, trip, "airport")
    owner.post(f"{PUSH}/subscribe/direct", LATER).raise_for_status()
    db.init_db()
    alerts.deliver_due(trip.uid, trip.clock.now)
    reduced, = pull(owner, SECOND)
    check_reduced(reduced, LANDING, trip)
    assert not pull(owner) and not pull(owner, LATER)
    assert resolve(owner, delivered["notice"]).status_code == 404
    change(owner, trip, "restore")
    db.init_db()
    assert not alerts.deliver_due(trip.uid, trip.clock.now)
    assert all(not pull(owner, device) for device in (DIRECT, SECOND, LATER))


def test_edit_during_reduced_retry_cannot_release_a_previously_delivered_claim(owner, trip, monkeypatch):
    read_first_device(owner, trip, monkeypatch, interrupted=True)
    change(owner, trip, "airport")
    db.init_db()
    path = f"/api/trips/items/{trip.own}"
    deliver = alerts._deliver_claimed
    modified = []

    def edit_before_fanout(uid, events, current_time):
        modified.extend(event.kind for event in events)
        owner.patch(path, {"title": "SHA → NRT"}).raise_for_status()
        return deliver(uid, events, current_time)

    with monkeypatch.context() as edit:
        edit.setattr(alerts, "_deliver_claimed", edit_before_fanout)
        assert not alerts.deliver_due(trip.uid, trip.clock.now)
    assert modified == ["landing"] and not pull(owner, SECOND)
    owner.patch(path, {"title": "PVG → NRT"}).raise_for_status()
    change(owner, trip, "restore")
    owner.post(f"{PUSH}/subscribe/direct", LATER).raise_for_status()
    db.init_db()
    alerts.deliver_due(trip.uid, trip.clock.now)
    # A pending second device cannot make a read or newly enrolled device eligible again.
    assert not pull(owner) and not pull(owner, LATER)


def test_legacy_combined_receipt_cannot_prove_which_event_survived(owner, trip):
    queue_combined(owner, trip)
    with db.get_db() as conn:
        conn.execute("UPDATE trip_notification_targets SET part_tags='' WHERE user_id=?", (trip.uid,))
    change(owner, trip, "airport")
    db.init_db()
    assert not pull(owner)
    assert not alerts.deliver_due(trip.uid, trip.clock.now)
    change(owner, trip, "restore")
    assert not alerts.deliver_due(trip.uid, trip.clock.now) and not pull(owner)


def _lose_gateway_reply(monkeypatch):
    def timeout(*args, **kwargs):
        raise TimeoutError()

    monkeypatch.setattr(webpush.notification_http, "post", timeout)


@pytest.mark.parametrize("reason", ["unchanged", "airport", "arrived"])
@pytest.mark.parametrize("scheduler_first", [False, True])
def test_delayed_push_after_timeout_uses_only_current_travel_events(
    owner, other, trip, provider, monkeypatch, reason, scheduler_first,
):
    subscribe(owner)
    _lose_gateway_reply(monkeypatch)
    assert not alerts.deliver_due(trip.uid, trip.clock.now)
    row, = queued(trip)
    key = row["client_id"]
    assert provider == [{"notice": key}]
    if reason != "unchanged":
        change(owner, trip, reason)
    db.init_db()
    if scheduler_first:
        assert not alerts.deliver_due(trip.uid, trip.clock.now)
    assert resolve(other, key, True).status_code == 404
    assert resolve(owner, key).status_code == 404
    shown = resolve(owner, key, True).raise_for_status().json()
    expected = {"unchanged": COMBINED, "airport": LANDING, "arrived": MEETUP}[reason]
    assert shown["title"] == expected and "flight" not in shown
    assert resolve(owner, key, True).status_code == 404
    assert resolve(owner, key).raise_for_status().json()["flight"]["item_id"] == trip.own
    assert not alerts.deliver_due(trip.uid, trip.clock.now) and len(provider) == 1
    with db.get_db() as conn:
        assert conn.execute("SELECT status FROM notification_logs WHERE user_id=? AND queue_id=?",
                            (trip.uid, row["id"])).fetchone()[0] == "device_fetched"


@pytest.mark.parametrize("reason", ["expired", "revoked", "no_proof", "disabled"])
def test_timeout_never_bypasses_eligibility(owner, trip, provider, monkeypatch, reason):
    sid, _ = subscribe(owner)
    _lose_gateway_reply(monkeypatch)
    assert not alerts.deliver_due(trip.uid, trip.clock.now)
    key = provider[0]["notice"]
    if reason == "expired":
        trip.clock.now += timedelta(minutes=30)
    elif reason == "revoked":
        change(owner, trip, "revoked")
    elif reason == "disabled":
        owner.delete(f"{PUSH}/subscriptions/{sid}").raise_for_status()
    else:
        with db.get_db() as conn:
            conn.execute("UPDATE notification_logs SET status='failed' WHERE status='delivery_unknown'")
    assert resolve(owner, key, True).status_code == 404
    assert resolve(owner, key).status_code == 404
    assert len(provider) == 1


def test_timeout_receipt_waits_for_last_device_without_resending(owner, trip, provider, monkeypatch):
    subscribe(owner, endpoint="first")
    subscribe(owner, endpoint="second")
    _lose_gateway_reply(monkeypatch)
    assert not alerts.deliver_due(trip.uid, trip.clock.now)
    first, second = provider

    def receipts():
        with db.get_db() as conn:
            return [r[0] for r in conn.execute(
                "SELECT status FROM triage_items WHERE user_id=? AND kind='trip_delivery'", (trip.uid,))]

    assert receipts() == ["pending"]
    resolve(owner, second["notice"], True).raise_for_status()
    assert receipts() == ["pending"]
    assert not alerts.deliver_due(trip.uid, trip.clock.now)
    resolve(owner, first["notice"], True).raise_for_status()
    assert receipts() == ["dismissed"]
    assert not alerts.deliver_due(trip.uid, trip.clock.now) and len(provider) == 2


def test_reduced_copy_never_outlives_the_original_window(owner, trip):
    queue_combined(owner, trip)
    change(owner, trip, "airport")
    trip.clock.now += timedelta(minutes=29)
    alerts.deliver_due(trip.uid, trip.clock.now)
    trip.clock.now += timedelta(minutes=1)
    assert not pull(owner)
    assert not alerts.deliver_due(trip.uid, trip.clock.now)
