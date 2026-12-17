"""Delivery history is per destination, not per transport event or subject line."""
from datetime import timedelta

import pytest
import test_push_ownership
import test_trip_alert_changes
from test_orbit_api import app  # noqa: F401
from test_push_ownership import DIRECT, PUSH, resolve, subscribe
from test_push_test_receipts import claim, receipts, report
from test_trip_alert_changes import SECOND, pull

from server import db, notify, webpush

other, provider = test_push_ownership.other, test_push_ownership.provider
clock, owner = test_trip_alert_changes.clock, test_trip_alert_changes.owner


def dispatch(owner, **options):
    uid = owner.get("/api/me").json()["user"]["id"]
    with db.get_db() as conn:
        user = dict(conn.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone())
        conn.execute("UPDATE notification_channels SET enabled=0 WHERE provider!='webpush' AND user_id=?", (uid,))
        return notify.dispatch_notification(conn, user, "Update", "private", force=True,
                                            tag="orbit-action", revalidate=lambda: True, **options)


def history(client):
    return client.get("/api/state").raise_for_status().json()["notification_logs"]


def test_same_subject_and_time_do_not_merge_across_devices_or_accounts(owner, other, clock):
    devices = [owner.post(PUSH + "/subscribe/direct", dict(device, device_label=label)).raise_for_status().json()["id"]
               for device, label in [(DIRECT, "Laptop"), (SECOND, "Phone")]]
    dispatch(owner)
    assert [item["status"] for item in history(owner)] == ["delivered_direct"] * 2
    assert not history(other)
    assert len(pull(owner, SECOND)) == 1
    db.init_db()
    rows = history(owner)
    assert [(row["device_label"], row["status"]) for row in rows] == [
        ("Phone", "device_fetched"), ("Laptop", "delivered_direct")]
    assert receipts(owner) == dict.fromkeys(devices)
    assert not any(field in str(rows) for field in ("queue_id", "shared-test-device", "private"))
    owner.delete(f"{PUSH}/subscriptions/{devices[0]}").raise_for_status()
    assert [item["status"] for item in history(owner)] == ["device_fetched", "cancelled"]
    clock.now += timedelta(days=3)
    dispatch(owner)
    assert history(owner)[1]["status"] == "device_fetched"


def test_deferred_listing_is_not_pickup_and_regular_send_keeps_test_separate(owner, clock):
    sid = owner.post(PUSH + "/subscribe/direct", DIRECT).raise_for_status().json()["id"]
    owner.post(PUSH + "/test").raise_for_status()
    dispatch(owner)
    listing = owner.get(PUSH + "/pull", params=DIRECT, headers={"X-Orbit-Pickup": "deferred"})
    assert len(listing.raise_for_status().json()["items"]) == 2
    assert [item["status"] for item in history(owner)] == ["delivered_direct"] * 2
    assert receipts(owner)[sid]["status"] == "delivered_direct"
    assert len(pull(owner)) == 2
    assert [item["status"] for item in history(owner)] == ["device_fetched"] * 2
    assert receipts(owner)[sid]["status"] == "device_fetched"


def test_short_lived_notice_expires_without_a_pull(owner, clock):
    owner.post(PUSH + "/subscribe/direct", DIRECT).raise_for_status()
    dispatch(owner, expires_at=int(clock.now.timestamp()) + 60)
    assert history(owner)[0]["status"] == "delivered_direct"
    clock.now += timedelta(seconds=60)
    assert history(owner)[0]["status"] == "expired"
    assert not pull(owner)


@pytest.mark.parametrize("early", [True, False])
@pytest.mark.parametrize("result", ["accepted", "rejected"])
def test_browser_receipt_survives_lost_transport_response(owner, provider, monkeypatch, early, result):
    sid, _ = subscribe(owner)

    def finish():
        report(owner, claim(owner, provider[0]["notice"]), result).raise_for_status()

    def timeout(*args, **kwargs):
        if early:
            finish()
        raise TimeoutError()

    monkeypatch.setattr(webpush.notification_http, "post", timeout)
    response = dispatch(owner)
    if not early:
        finish()
    else:
        assert response["results"][0]["outcome"] == "browser_" + result
        assert response["results"][0]["log_id"] == history(owner)[0]["id"]
    assert len(provider) == 1
    assert [row["status"] for row in history(owner)] == ["browser_" + result]
    assert receipts(owner) == {sid: None}


def test_browser_receipt_after_dispatcher_restart(owner, provider, monkeypatch):
    sid, _ = subscribe(owner)

    def interrupt(*args, **kwargs):
        raise SystemExit()

    monkeypatch.setattr(webpush.notification_http, "post", interrupt)
    with pytest.raises(SystemExit):
        dispatch(owner)
    db.init_db()
    assert [r["status"] for r in history(owner)] == ["delivery_unknown"]
    report(owner, claim(owner, provider[0]["notice"]), "accepted").raise_for_status()
    assert [r["status"] for r in history(owner)] == ["browser_accepted"]
    assert len(provider) == 1 and receipts(owner) == {sid: None}


@pytest.mark.parametrize("early", [True, False])
def test_pickup_supersedes_lost_provider_response(owner, provider, monkeypatch, early):
    sid, _ = subscribe(owner)
    observed = []

    def timeout(*args, **kwargs):
        if early:
            observed.append(resolve(owner, provider[0]["notice"], True).status_code)
        raise TimeoutError()

    monkeypatch.setattr(webpush.notification_http, "post", timeout)
    dispatch(owner)
    if not early:
        assert history(owner)[0]["status"] == "delivery_unknown"
        observed.append(resolve(owner, provider[0]["notice"], True).status_code)
    assert observed == [200]
    assert [row["status"] for row in history(owner)] == ["device_fetched"]
    assert receipts(owner) == {sid: None}


def test_retry_preserves_audit_but_only_one_final_receipt_per_send(owner, monkeypatch):
    uid = owner.get("/api/me").json()["user"]["id"]
    responses = iter([(False, "not_connected"), (True, "HTTP 200")] * 11)
    monkeypatch.setattr(notify, "_post_webhook", lambda *args: next(responses))
    with db.get_db() as conn:
        user = dict(conn.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone())
        conn.execute("DELETE FROM notification_channels WHERE user_id=?", (uid,))
        conn.execute("INSERT INTO notification_channels(user_id,provider,label,enabled,webhook_url) "
                     "VALUES(?, 'bark', 'Personal', 1, 'https://example.invalid/hidden')", (uid,))
        for _ in range(11):
            notify.dispatch_notification(conn, user, "Update", "private", force=True)
        assert conn.execute("SELECT count(*) FROM notification_logs WHERE status='retry_pending'").fetchone()[0] == 11
    rows = history(owner)
    assert len(rows) == 10
    assert all(r["status"] == "accepted" and r["attempts"] == 2 for r in rows)
