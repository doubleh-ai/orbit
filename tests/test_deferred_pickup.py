"""Direct listings survive an interrupted wake-up. Only the device claiming a row consumes it."""
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

import pytest

from server import db, webpush
from test_orbit_api import app  # noqa: F401
from test_push_ownership import DIRECT, PUSH, TEMP, other, provider, resolve  # noqa: F401
from test_push_test_receipts import receipts, send
from test_trip_alert_changes import (  # noqa: F401
    LANDING, SECOND, alerts, change, check_reduced, clock, owner, pull, queue_combined, trip,
)


def listing(owner, device=DIRECT):
    response = owner.get(PUSH + "/pull", params=device, headers={"X-Orbit-Pickup": "deferred"})
    assert response.headers["cache-control"] == "no-store"
    items = response.raise_for_status().json()["items"]
    assert all(set(row) == {"notice"} for row in items)
    return [row["notice"] for row in items]


def claim(owner, notice, device=DIRECT, **headers):
    return resolve(owner, notice, True, **{"X-Orbit-Client": device["client_id"], **headers})


def test_list_is_not_a_receipt_and_claim_is_exclusive(owner, other, clock):
    sid = owner.post(PUSH + "/subscribe/direct", DIRECT).raise_for_status().json()["id"]
    assert send(owner) == 1
    key, = listing(owner)
    assert receipts(owner)[sid]["status"] == "delivered_direct"
    assert resolve(owner, key).status_code == 404
    assert resolve(owner, key, True).status_code == 404
    assert claim(owner, key, SECOND).status_code == 404
    assert claim(other, key).status_code == 404
    assert claim(owner, key, **TEMP).status_code == 403
    db.init_db()
    assert listing(owner) == [key]
    with ThreadPoolExecutor(3) as pool:
        statuses = list(pool.map(lambda _: claim(owner, key).status_code, range(3)))
    assert sorted(statuses) == [200, 404, 404]
    assert listing(owner) == [] and not pull(owner)
    assert receipts(owner)[sid]["status"] == "device_fetched"
    assert resolve(owner, key).status_code == 200  # Clicking a displayed notice still works.


def test_disconnect_mid_batch_only_returns_unclaimed_rows(owner, clock):
    sid = owner.post(PUSH + "/subscribe/direct", DIRECT).raise_for_status().json()["id"]
    uid = owner.get("/api/me").json()["user"]["id"]
    with db.get_db() as conn:
        for i in range(22):
            webpush.enqueue_direct_push(conn, uid, DIRECT["client_id"], {"title": str(i)}, subscription_id=sid)
    batch = listing(owner)
    assert len(batch) == 20
    assert claim(owner, batch[0]).json()["title"] == "0"
    clock.now += timedelta(seconds=18)
    db.init_db()
    remaining = listing(owner)
    assert remaining[:-1] == batch[1:]
    assert claim(owner, batch[0]).status_code == 404
    # Old clients still take the complete payload. A newer tab must not claim it again.
    assert [item["title"] for item in pull(owner)] == [str(i) for i in range(1, 21)]
    assert claim(owner, batch[1]).status_code == 404
    last, = listing(owner)
    assert claim(owner, last).json()["title"] == "21"
    assert not listing(owner)


@pytest.mark.parametrize("reason", ["delay", "revoked", "expired", "quiet"])
def test_recheck_at_display_after_resume(owner, trip, reason):
    queue_combined(owner, trip)
    key, = listing(owner)
    if reason == "expired":
        trip.clock.now += timedelta(minutes=30)
    elif reason == "quiet":
        with db.get_db() as conn:
            conn.execute("UPDATE users SET notify_urgent='none',quiet_hours='11:00-13:00' WHERE id=?", (trip.uid,))
    else:
        change(owner, trip, reason)
    fetched = claim(owner, key)
    if reason == "delay":
        check_reduced(fetched.raise_for_status().json(), LANDING, trip)
    else:
        assert fetched.status_code == 404
    with db.get_db() as conn:
        topics = conn.execute("SELECT topic FROM notification_holds WHERE user_id=?", (trip.uid,)).fetchall()
        assert len(topics) == (2 if reason == "quiet" else 0)
    alerts.deliver_due(trip.uid, trip.clock.now)
    assert not listing(owner)


@pytest.mark.parametrize("reason", ["recover", "withdraw", "timeout"])
def test_lost_response_requires_the_original_read_and_expires(owner, other, trip, reason):
    queue_combined(owner, trip)
    key, = listing(owner)
    first = {"X-Orbit-Pickup-Id": "9388f21b-f289-48bb-83d5-3ee80bb70316"}
    second = {"X-Orbit-Pickup-Id": "970614fc-ac44-47c3-847c-e4275c600e0b"}
    original = claim(owner, key, **first).raise_for_status().json()
    assert not listing(owner)
    assert claim(other, key, **first).status_code == 404
    assert claim(owner, key, SECOND, **first).status_code == 404
    assert claim(owner, key, **second).status_code == 404
    assert claim(owner, key).status_code == 404
    if reason == "withdraw":
        change(owner, trip, "revoked")
    if reason == "timeout":
        trip.clock.now += timedelta(seconds=301)
    db.init_db()
    recovered = claim(owner, key, **first)
    if reason == "recover":
        assert recovered.raise_for_status().json() == original
        assert resolve(owner, key).status_code == 200
    else:
        assert recovered.status_code == 404
    assert claim(owner, key, **first).status_code == 404


@pytest.mark.parametrize("first_was_shown", [True, False])
def test_newer_test_replaces_older_claim_and_click_only_on_same_device(owner, clock, first_was_shown):
    sid = owner.post(PUSH + "/subscribe/direct", DIRECT).raise_for_status().json()["id"]
    uid = owner.get("/api/me").json()["user"]["id"]
    with db.get_db() as conn:
        for title in ("first", "second"):
            webpush.enqueue_direct_push(conn, uid, DIRECT["client_id"], {"title": title, "tag": "orbit-test"},
                                        subscription_id=sid)
    first, second = listing(owner)
    if first_was_shown:
        assert claim(owner, first).status_code == 200
    assert claim(owner, second).status_code == 200
    assert claim(owner, first).status_code == 404
    assert resolve(owner, first).status_code == 404
    assert resolve(owner, second).status_code == 200
    result = owner.get(PUSH + "/active", headers={"X-Orbit-Notices": f"{first},{second}"})
    assert result.json()["active"] == [second]


@pytest.mark.parametrize("replacement", ["newer", "different_tag", "other_device", "unclaimed"])
def test_lost_response_never_replaces_a_newer_copy_from_another_tab(owner, clock, replacement):
    def subscribe_device(device):
        return owner.post(PUSH + "/subscribe/direct", device).raise_for_status().json()["id"]

    sid = subscribe_device(DIRECT)
    uid = owner.get("/api/me").json()["user"]["id"]
    assert send(owner) == 1
    first, = listing(owner)
    proof = {"X-Orbit-Pickup-Id": "48e26841-49d7-453a-9329-bc2533f8ef48"}
    assert claim(owner, first, **proof).status_code == 200
    device = SECOND if replacement == "other_device" else DIRECT
    if device == SECOND:
        sid = subscribe_device(device)
    with db.get_db() as conn:
        tag = "orbit-other" if replacement == "different_tag" else "orbit-test"
        webpush.enqueue_direct_push(conn, uid, device["client_id"], {"title": "newer", "tag": tag},
                                    subscription_id=sid)
    second, = listing(owner, device)
    if replacement != "unclaimed":
        assert claim(owner, second, device).status_code == 200
    assert claim(owner, first, **proof).status_code == (404 if replacement == "newer" else 200)
    assert claim(owner, first, **proof).status_code == 404
