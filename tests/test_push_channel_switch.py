"""Pause device notifications without forgetting devices. All network calls are synthetic."""
import pytest

from server import app as api, db, notify, trip_notifications, webpush
from test_deferred_pickup import claim, listing
from test_notification_handles import check, device  # noqa: F401
from test_notification_recovery import Response
from test_orbit_api import app  # noqa: F401
from test_push_ownership import DIRECT, PUSH, other, provider, resolve, subscribe  # noqa: F401
from test_push_test_receipts import receipts, send
from test_push_transition import enroll, subscriptions
from test_trip_alert_changes import SECOND, clock, owner, pull  # noqa: F401
from test_trip_notifications import add_leg, add_trip, instant


@pytest.fixture
def switch(owner):
    channels = owner.get("/api/state").raise_for_status().json()["channels"]
    channel, = [row for row in channels if row["provider"] == "webpush"]
    assert channel["enabled"]
    return "/api/channels/" + str(channel["id"])


def paused(response):
    assert response.status_code == 409
    assert response.json()["detail"] == "device notifications paused"


def toggle(switch, uid, enabled):
    # Simulate another signed-in tab while the HTTP provider is in flight.
    api.patch_channel(int(switch.rsplit("/", 1)[1]), api.ChannelPatch(enabled=enabled),
                      {"user": {"id": uid}}, if_match=None)


def test_pause_withdraws_visible_and_pending_copies_only_for_this_account(owner, other, device, provider, switch):
    web, _ = subscribe(owner)
    other.post(PUSH + "/subscribe/direct", DIRECT).raise_for_status()
    assert send(other) == 1
    assert send(owner) == 2
    direct, = listing(owner)
    proof = {"X-Orbit-Pickup-Id": "655e5088-9c79-4b0d-8759-591352b1cc92"}
    claim(owner, direct, **proof).raise_for_status()
    viewed = provider[0]["notice"]
    resolve(owner, viewed, True).raise_for_status()
    check(owner, [direct, viewed], [direct, viewed])
    assert send(owner) == 2
    pending, = listing(owner)
    waiting = provider[1]["notice"]

    for enabled in (False, True):
        owner.patch(switch, {"enabled": enabled}).raise_for_status()
        db.init_db()
        assert subscriptions(owner) == {device.sub, web}
        assert {r["status"] for r in receipts(owner).values()} == {"cancelled"}
        check(owner, [direct, viewed, pending, waiting], [])
        assert not listing(owner) and not pull(owner)
        assert claim(owner, pending).status_code == 404
        assert claim(owner, direct, **proof).status_code == 404
        assert resolve(owner, waiting, True).status_code == 404
        assert resolve(owner, viewed).status_code == resolve(owner, direct).status_code == 404

    assert len(pull(other)) == 1
    assert send(owner) == 2 and len(provider) == 3
    assert len(pull(owner)) == 1
    resolve(owner, provider[-1]["notice"], True).raise_for_status()


def test_failed_or_unchanged_setting_does_not_destroy_queued_copies(owner, other, device, switch):
    assert send(owner) == 1
    pending = listing(owner)
    assert other.patch(switch, {"enabled": False}).status_code == 404
    stale = owner.c.patch(switch, headers={**owner.h(), "If-Match": '"old"'}, json={"enabled": False})
    assert stale.status_code == 412
    owner.patch(switch, {"enabled": True}).raise_for_status()
    assert listing(owner) == pending and len(pull(owner)) == 1


def test_pre_upgrade_paused_account_cannot_restore_existing_copies(owner, device, provider, switch):
    subscribe(owner)
    assert send(owner) == 2
    direct, = pull(owner)
    assert send(owner) == 2
    with db.get_db() as conn:
        conn.execute("UPDATE notification_channels SET enabled=0 WHERE user_id=? AND provider='webpush'", (device.uid,))
    check(owner, [direct["notice"]], [])
    assert resolve(owner, provider[0]["notice"], True).status_code == 404
    owner.patch(switch, {"enabled": True}).raise_for_status()
    assert not listing(owner)
    assert resolve(owner, provider[1]["notice"], True).status_code == 404
    assert resolve(owner, direct["notice"]).status_code == 404


def test_paused_devices_can_be_listed_and_removed_but_not_tested_or_rebound(owner, other, device, provider, switch):
    theirs, enrollment = subscribe(other)
    owner.patch(switch, {"enabled": False}).raise_for_status()
    paused(owner.post(PUSH + "/test"))
    paused(owner.post(PUSH + "/subscribe", enrollment))
    paused(owner.post(PUSH + "/subscribe/direct", SECOND))
    assert subscriptions(other) == {theirs}
    assert subscriptions(owner) == {device.sub}
    owner.delete(f"{PUSH}/subscriptions/{device.sub}").raise_for_status()
    assert not subscriptions(owner) and not provider
    paused(owner.post(PUSH + "/test"))


def test_legacy_account_without_a_channel_can_still_register_and_receive(owner, provider, switch):
    with db.get_db() as conn:
        conn.execute("DELETE FROM notification_channels WHERE id=?", (switch.rsplit("/", 1)[1],))
    owner.post(PUSH + "/subscribe/direct", DIRECT).raise_for_status()
    subscribe(owner)
    assert send(owner) == 2
    assert len(pull(owner)) == len(provider) == 1
    resolve(owner, provider[0]["notice"], True).raise_for_status()


@pytest.mark.parametrize("resume", [False, True])
def test_pausing_withdraws_frozen_briefing_destinations_but_not_other_channels(
    owner, device, provider, switch, monkeypatch, resume,
):
    calls = []

    def reply(req, *, timeout):
        calls.append(req.full_url)
        return Response(b'{"errcode":0}')

    monkeypatch.setattr("server.notification_http.post", reply)
    subscribe(owner)
    with db.get_db() as conn:
        conn.execute("UPDATE notification_channels SET webhook_url='https://synthetic.invalid/'||provider "
                     "WHERE user_id=? AND provider IN ('wecom','webpush')", (device.uid,))
        user = dict(conn.execute("SELECT * FROM users WHERE id=?", (device.uid,)).fetchone())
    now = instant("08:30")
    if resume:
        assert len(notify._briefing_targets(user, now.date().isoformat())) == 4
    owner.patch(switch, {"enabled": False}).raise_for_status()
    if resume:
        owner.patch(switch, {"enabled": True}).raise_for_status()
    db.init_db()
    assert notify.scheduled_briefing(user, now)
    assert calls == ["https://synthetic.invalid/wecom"]
    assert not provider and not listing(owner)
    assert not notify.scheduled_briefing(user, now)


def test_pause_during_endpoint_validation_blocks_account_transfer(owner, other, switch, monkeypatch):
    theirs, enrollment = subscribe(other)
    uid = owner.get("/api/me").json()["user"]["id"]

    def pause(endpoint):
        toggle(switch, uid, False)
        return True

    monkeypatch.setattr(webpush, "validate_push_endpoint", pause)
    paused(owner.post(PUSH + "/subscribe", enrollment))
    assert not subscriptions(owner) and subscriptions(other) == {theirs}


def test_pause_during_web_push_stops_fallback_and_remaining_devices(owner, provider, switch, monkeypatch):
    uid = owner.get("/api/me").json()["user"]["id"]
    enroll(owner, "first")
    enroll(owner, "second", "")
    calls = []

    def interrupt(req, *, timeout):
        calls.append(req.full_url)
        toggle(switch, uid, False)
        raise TimeoutError()

    monkeypatch.setattr("server.notification_http.post", interrupt)
    assert send(owner) == 0
    assert len(calls) == len(provider) == 1
    assert not listing(owner)
    assert resolve(owner, provider[0]["notice"], True).status_code == 404
    assert len(subscriptions(owner)) == 2


def test_quick_off_on_during_trip_fanout_never_replays_the_departure(owner, device, provider, switch, monkeypatch, clock):
    subscribe(owner)
    with db.get_db() as conn:
        pid = add_trip(conn, device.uid)
        add_leg(conn, pid, "Flight AB123", "12:00", "14:00", zones=("UTC", "UTC"))
        conn.execute("UPDATE notification_channels SET webhook_url='https://synthetic.invalid/wecom' "
                     "WHERE user_id=? AND provider='wecom'", (device.uid,))
    calls = []

    def reply(channel, *args):
        calls.append(channel)
        if len(calls) == 1:
            toggle(switch, device.uid, False)
            toggle(switch, device.uid, True)
        return True, "HTTP 200"

    monkeypatch.setattr(notify, "_post_webhook", reply)
    trip_notifications.deliver_due(device.uid, clock.now)
    db.init_db()
    clock.now = instant("12:01")
    trip_notifications.deliver_due(device.uid, clock.now)
    assert calls == ["wecom"] and not provider and not listing(owner)
    clock.now = instant("14:00")
    trip_notifications.deliver_due(device.uid, clock.now)
    assert calls == ["wecom", "wecom"] and len(provider) == 1
    assert len(listing(owner)) == 1
