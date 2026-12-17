"""Synthetic Web Push transport and authenticated notification handoff. No external requests."""
import io
import json
import secrets

import pytest

from server import db, trip_notifications, webpush
from test_orbit_api import app, owner, register  # noqa: F401
from test_trip_notifications import add_leg, add_trip, add_user, instant


PUSH = "/api/pwa/push"
DIRECT = {"client_id": "shared-test-device"}
TEMP = {"X-Orbit-Temporary": "1"}


@pytest.fixture(autouse=True)
def provider(monkeypatch):
    captured = []

    class Accepted(io.BytesIO):
        status = 201

    def transport(data, *args):
        captured.append(json.loads(data))
        return b"mock"

    monkeypatch.setattr(webpush, "validate_push_endpoint", lambda ep: ep.startswith("https://push.invalid/"))
    monkeypatch.setattr(webpush, "encrypt_webpush", transport)
    monkeypatch.setattr(webpush, "build_vapid_headers", lambda *args: {})
    monkeypatch.setattr("server.notification_http.post", lambda *a, **kw: Accepted())
    return captured


@pytest.fixture
def other(app):
    session = register(app, "second-notice-user")
    yield session
    session.close()


def subscribe(owner, *, endpoint="one"):
    payload = {"endpoint": f"https://push.invalid/{endpoint}", "p256dh": webpush.generate_vapid_keypair()[1],
               "auth": webpush.b64u_encode(secrets.token_bytes(16))}
    response = owner.post(PUSH + "/subscribe", payload)
    assert response.status_code == 201, response.text
    return response.json()["id"], payload


def resolve(user, notice, display=False, **headers):
    return user.get(PUSH + "/resolve", headers={"X-Orbit-Notice": notice, "X-Orbit-Display": str(int(display)), **headers})


def test_transport_is_opaque_switch_and_rebind_revoke_only_the_original_endpoint(owner, other, provider):
    sid, enrollment = subscribe(owner)
    assert owner.post(PUSH + "/test").json()["sent"] == 1
    envelope, = provider
    assert list(envelope) == ["notice"]
    key = envelope["notice"]
    assert key.startswith("wp.") and len(key) == 35
    assert other.get(PUSH + "/pull?client_id=" + key).json()["items"] == []
    assert resolve(other, key, True).status_code == 404
    viewed = resolve(owner, key, True)
    assert viewed.status_code == 200 and viewed.headers["cache-control"] == "no-store"
    assert viewed.json()["owner"] == owner.get("/api/me").json()["user"]["id"]
    assert viewed.json()["subscription_id"] == sid
    assert resolve(owner, key, True).status_code == 404
    assert resolve(owner, key).status_code == 200
    second, _ = subscribe(owner, endpoint="two")
    assert other.post(PUSH + "/subscribe", enrollment).json()["id"] != sid
    assert resolve(owner, key).status_code == resolve(other, key).status_code == 404
    assert [s["id"] for s in owner.get("/api/pwa/status").json()["subscriptions"]] == [second]


def test_logout_retires_this_subscription_not_another_device(owner, provider):
    sid, _ = subscribe(owner)
    other_sid = owner.post(PUSH + "/subscribe/direct", DIRECT).json()["id"]
    assert owner.post(PUSH + "/test").json()["sent"] == 2
    key = provider[0]["notice"]
    assert owner.c.post("/api/auth/logout", headers={**owner.h(), "X-Orbit-Push-Subscription": str(sid)}).status_code == 200
    assert resolve(owner, key).status_code == 401
    owner.start(owner.c.post("/api/auth/demo"))
    assert resolve(owner, key).status_code == 404
    assert [s["id"] for s in owner.get("/api/pwa/status").json()["subscriptions"]] == [other_sid]


def test_temporary_devices_cannot_enroll_pull_reveal_or_send(owner, provider):
    _, subscription = subscribe(owner)
    assert owner.post(PUSH + "/test").json()["sent"] == 1
    for path, body in [("/subscribe", subscription), ("/subscribe/direct", DIRECT), ("/test", {})]:
        assert owner.c.post(PUSH + path, headers={**owner.h(), **TEMP}, json=body).status_code == 403
    assert owner.get(PUSH + "/pull", params=DIRECT, headers=TEMP).status_code == 403
    assert resolve(owner, provider[0]["notice"], True, **TEMP).status_code == 403
    assert len(provider) == 1


def test_direct_uses_current_user_and_original_subscription_even_after_pull(owner, other):
    sid = owner.post(PUSH + "/subscribe/direct", DIRECT).json()["id"]
    other.post(PUSH + "/subscribe/direct", DIRECT)
    assert owner.post(PUSH + "/test").json()["sent"] == 1
    assert other.get(PUSH + "/pull", params=DIRECT).json()["items"] == []
    item, = owner.get(PUSH + "/pull", params=DIRECT).json()["items"]
    key = item["notice"]
    assert resolve(owner, key).raise_for_status().json()["subscription_id"] == sid
    assert resolve(other, key).status_code == 404
    assert owner.delete(f"{PUSH}/subscriptions/{sid}").status_code == 200
    assert owner.post(PUSH + "/subscribe/direct", DIRECT).status_code == 201
    assert resolve(owner, key).status_code == 404


@pytest.mark.parametrize("direct", [False, True])
def test_click_rechecks_live_itinerary_membership(owner, provider, monkeypatch, direct):
    uid = owner.get("/api/me").json()["user"]["id"]
    if direct:
        owner.post(PUSH + "/subscribe/direct", DIRECT)
    else:
        subscribe(owner)
    now = instant("09:00")
    monkeypatch.setattr(webpush.time, "time", lambda: now.timestamp())
    with db.get_db() as conn:
        conn.execute("UPDATE users SET home_timezone='UTC',quiet_hours='',focus_dnd=0 WHERE id=?", (uid,))
        pid = add_trip(conn, add_user(conn, "host", push=False), uid)
        add_leg(conn, pid, "Restricted itinerary", "09:00", "11:00", zones=("UTC", "UTC"))
    assert trip_notifications.deliver_due(uid, now) >= 1
    key = owner.get(PUSH + "/pull", params=DIRECT).json()["items"][0]["notice"] if direct else provider[0]["notice"]
    assert resolve(owner, key, True).json()["url"] == f"/?trip_reminder={pid}#trips"
    with db.get_db() as conn:
        conn.execute("DELETE FROM project_members WHERE user_id=? AND project_id=?", (uid, pid))
    assert resolve(owner, key).status_code == 404


def test_expired_queued_push_never_reaches_display(owner, provider):
    subscribe(owner)
    owner.post(PUSH + "/test")
    key = provider[0]["notice"]
    with db.get_db() as conn:
        conn.execute("UPDATE direct_notification_queue SET created_at=unixepoch()-86401 WHERE client_id=?", (key,))
    assert resolve(owner, key, True).status_code == 404
