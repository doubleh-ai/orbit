"""A test receipt follows the exact device and test run. No real provider or device is used."""

from datetime import timedelta
from uuid import uuid4

import pytest
import test_push_ownership
import test_trip_alert_changes
from test_orbit_api import app  # noqa: F401
from test_push_ownership import DIRECT, PUSH, resolve, subscribe
from test_trip_alert_changes import SECOND, pull

from server import db, webpush

# Register the shared fixtures only in this module.
other, provider = test_push_ownership.other, test_push_ownership.provider
clock, owner = test_trip_alert_changes.clock, test_trip_alert_changes.owner


def receipts(client):
    rows = client.get("/api/pwa/status").raise_for_status().json()["subscriptions"]
    return {row["id"]: row["test_receipt"] for row in rows}


def send(client):
    return client.post(PUSH + "/test").raise_for_status().json()["sent"]


def claim(client, notice, **headers):
    response = resolve(client, notice, True, **{"X-Orbit-Handoff": "1", **headers}).raise_for_status()
    assert response.headers["cache-control"] == "no-store"
    return response.json()["handoff"]


def report(client, proof, result, **headers):
    return client.c.post(PUSH + "/handoff", headers={
        **client.h(), "X-Orbit-Handoff": proof["token"], "X-Orbit-Result": result, **headers,
    })


@pytest.mark.parametrize("result", ["accepted", "rejected"])
def test_direct_retry_invalidates_first_proof_and_report_consumes_pickup(owner, other, result):
    sid = owner.post(PUSH + "/subscribe/direct", DIRECT).raise_for_status().json()["id"]
    assert send(owner) == 1
    pending = owner.get(PUSH + "/pull", params=DIRECT, headers={"X-Orbit-Pickup": "deferred"})
    notice = pending.json()["items"][0]["notice"]
    headers = {"X-Orbit-Client": DIRECT["client_id"], "X-Orbit-Pickup-Id": str(uuid4())}
    old = claim(owner, notice, **headers)
    proof = claim(owner, notice, **headers)
    assert list(proof) == ["token"] and proof != old
    assert "handoff" not in resolve(owner, notice, **{"X-Orbit-Handoff": "1"}).json()
    assert report(owner, old, result).status_code == 404
    assert report(other, proof, result).status_code == 404
    assert report(owner, proof, result, **{"X-Orbit-Temporary": "1"}).status_code == 403
    assert report(owner, proof, result, **{"X-Orbit-CSRF": ""}).status_code == 403
    assert report(owner, proof, "shown").status_code == 400
    assert receipts(owner)[sid]["status"] == "device_fetched"
    db.init_db()
    report(owner, proof, result).raise_for_status()
    assert report(owner, proof, "accepted").status_code == 404
    assert resolve(owner, notice, True, **headers).status_code == 404
    assert not pull(owner)
    assert receipts(owner)[sid]["status"] == "browser_" + result
    logs = owner.get("/api/state").json()["notification_logs"]
    assert [r["status"] for r in logs] == ["browser_" + result] and proof["token"] not in str(logs)


@pytest.mark.parametrize("reason", ["expired", "unenrolled", "newer", "new_session"])
def test_web_receipt_is_bound_to_claim_and_session(owner, provider, clock, reason):
    sid, _ = subscribe(owner)
    assert send(owner) == 1
    proof = claim(owner, provider[0]["notice"])
    assert proof["csrf"] == owner.csrf
    if reason == "expired":
        clock.now += timedelta(seconds=301)
    elif reason == "unenrolled":
        owner.delete(f"{PUSH}/subscriptions/{sid}").raise_for_status()
    elif reason == "new_session":
        owner.start(owner.c.post("/api/auth/login", json={"username": "trip-receiver", "password": "correct-horse-1"}))
    else:
        assert send(owner) == 1
        report(owner, proof, "rejected").raise_for_status()
        assert receipts(owner)[sid]["status"] == "delivered_webpush"
        return
    assert report(owner, proof, "accepted").status_code == 404


@pytest.mark.parametrize("timeout", [False, True])
@pytest.mark.parametrize("result", ["accepted", "rejected"])
def test_worker_report_during_test_is_final(owner, provider, monkeypatch, result, timeout):
    sid, _ = subscribe(owner)
    transport = webpush.notification_http.post

    def wake_worker(*args, **kwargs):
        report(owner, claim(owner, provider[0]["notice"]), result).raise_for_status()
        if timeout:
            raise TimeoutError()
        return transport(*args, **kwargs)

    monkeypatch.setattr(webpush.notification_http, "post", wake_worker)
    response = owner.post(PUSH + "/test").raise_for_status().json()
    assert [r["outcome"] for r in response["results"]] == ["browser_" + result]
    device, = owner.get("/api/pwa/status").json()["subscriptions"]
    assert device["last_test_id"] == response["results"][0]["log_id"]
    assert receipts(owner)[sid]["status"] == "browser_" + result
    assert len(provider) == 1


def test_each_device_reports_only_its_own_pickup(owner, other, clock):
    first, second = [owner.post(PUSH + "/subscribe/direct", device).raise_for_status().json()["id"]
                     for device in (DIRECT, SECOND)]
    foreign = other.post(PUSH + "/subscribe/direct", DIRECT).raise_for_status().json()["id"]
    assert receipts(owner) == {first: None, second: None}
    assert send(owner) == 2
    waiting = {"status": "delivered_direct", "created_at": int(clock.now.timestamp())}
    fetched = dict(waiting, status="device_fetched")
    assert receipts(owner) == {first: waiting, second: waiting}
    assert not pull(other) and receipts(other) == {foreign: None}
    assert len(pull(owner, SECOND)) == 1
    assert receipts(owner) == {first: waiting, second: fetched}
    db.init_db()
    assert len(pull(owner)) == 1
    assert receipts(owner) == {first: fetched, second: fetched}
    assert not pull(owner) and not pull(owner, SECOND)


def test_old_web_pickup_never_overwrites_a_newer_test(owner, other, provider, clock):
    sid, _ = subscribe(owner)
    assert send(owner) == 1
    older = provider[0]["notice"]
    clock.now += timedelta(seconds=5)
    assert send(owner) == 1
    newer = provider[1]["notice"]
    assert older != newer
    latest = {"status": "delivered_webpush", "created_at": int(clock.now.timestamp())}
    assert receipts(owner) == {sid: latest}
    assert resolve(other, newer, True).status_code == 404 and receipts(other) == {}
    resolve(owner, older, True).raise_for_status()
    assert receipts(owner) == {sid: latest}
    resolve(owner, newer, True).raise_for_status()
    assert receipts(owner) == {sid: dict(latest, status="device_fetched")}
    assert resolve(owner, older, True).status_code == 404


def test_expired_or_revoked_copy_cannot_acknowledge_a_new_subscription(owner, provider, clock):
    sid, payload = subscribe(owner)
    assert send(owner) == 1
    clock.now += timedelta(days=1, seconds=1)
    assert receipts(owner)[sid]["status"] == "expired"
    assert resolve(owner, provider[0]["notice"], True).status_code == 404
    assert send(owner) == 1
    owner.delete(f"{PUSH}/subscriptions/{sid}").raise_for_status()
    fresh = owner.post(PUSH + "/subscribe", payload).raise_for_status().json()["id"]
    assert fresh != sid and receipts(owner) == {fresh: None}
    assert resolve(owner, provider[1]["notice"], True).status_code == 404
    assert receipts(owner) == {fresh: None}


@pytest.mark.parametrize("timeout", [False, True])
def test_web_pickup_during_provider_wait_cannot_be_downgraded(owner, provider, monkeypatch, timeout):
    sid, _ = subscribe(owner)
    mocked_transport = webpush.notification_http.post
    observed = []

    def wake_worker_before_response(*args, **kwargs):
        # Exercise the real detached provider window with a second HTTP request.
        key = provider[0]["notice"]
        observed.append(resolve(owner, key, True).status_code)
        observed.append(receipts(owner)[sid]["status"])
        if timeout:
            raise TimeoutError("simulated lost provider response")
        return mocked_transport(*args, **kwargs)

    monkeypatch.setattr("server.notification_http.post", wake_worker_before_response)
    send(owner)
    assert observed == [200, "device_fetched"]
    assert receipts(owner)[sid]["status"] == "device_fetched"
    assert resolve(owner, provider[0]["notice"], True).status_code == 404
