"""Device transitions use fake push endpoints and local sandbox accounts only."""

import secrets

import pytest

from server import db, webpush
from test_orbit_api import app, owner  # noqa: F401
from test_push_ownership import DIRECT, PUSH, other, provider, resolve  # noqa: F401


def registration(key, cid=""):
    return {
        "endpoint": f"https://push.invalid/{key}", "p256dh": webpush.generate_vapid_keypair()[1],
        "auth": webpush.b64u_encode(secrets.token_bytes(16)), "direct_client_id": cid,
    }


def enroll(client, key, cid=DIRECT["client_id"]):
    res = client.post(PUSH + "/subscribe", registration(key, cid))
    assert res.status_code == 201
    return res.json()["id"]


def subscriptions(client):
    return {row["id"] for row in client.get("/api/pwa/status").json()["subscriptions"]}


def test_legacy_direct_upgrade_removes_only_local_route_on_commit(owner, other, provider):
    old = owner.post(PUSH + "/subscribe/direct", DIRECT).json()["id"]
    remote = owner.post(PUSH + "/subscribe/direct", {"client_id": "another-device"}).json()["id"]
    theirs = other.post(PUSH + "/subscribe/direct", DIRECT).json()["id"]
    packet = dict(registration("new-browser"), retire_direct_client_id=DIRECT["client_id"])
    for invalid in ({"auth": "bad"}, {"direct_client_id": "another-device"},
                    {"retire_direct_client_id": "bad/path"}):
        assert owner.post(PUSH + "/subscribe", packet | invalid).status_code in (400, 422)
        assert subscriptions(owner) == {old, remote}
    assert owner.post(PUSH + "/verify", packet).json() == {"id": None}
    saved = owner.post(PUSH + "/subscribe", packet).json()
    assert saved["mode"] == "webpush" and saved["client_id"] == ""
    assert owner.post(PUSH + "/verify", packet).json() == {"id": saved["id"]}
    assert subscriptions(owner) == {remote, saved["id"]}
    assert subscriptions(other) == {theirs}
    assert owner.post(PUSH + "/test").json()["sent"] == 2
    assert len(provider) == 1


@pytest.mark.parametrize("cid", ["", DIRECT["client_id"]])
def test_unknown_enrollment_result_verifies_only_current_device_without_writing(owner, other, provider, cid):
    packet = registration("first", cid)
    saved = owner.post(PUSH + "/subscribe", packet).json()
    before = owner.get("/api/pwa/status").json()
    for delta in ({"auth": registration("other")["auth"]}, {"endpoint": "https://push.invalid/other"},
                  {"p256dh": registration("other")["p256dh"]}, {"direct_client_id": "different-id"}):
        assert owner.post(PUSH + "/verify", packet | delta).json() == {"id": None}
    assert other.post(PUSH + "/verify", packet).json() == {"id": None}
    assert owner.c.post(PUSH + "/verify", json=packet, headers=owner.h() | {"X-Orbit-Temporary": "1"}).status_code == 403
    for _ in range(2):
        assert owner.post(PUSH + "/verify", packet).json() == {"id": saved["id"]}
    after = owner.get("/api/pwa/status").json()
    assert before["subscriptions"] == after["subscriptions"] and before["subscriptions_version"] == after["subscriptions_version"]
    assert not provider
    assert owner.delete(f"{PUSH}/subscriptions/{saved['id']}").status_code == 200
    assert owner.post(PUSH + "/verify", packet).json() == {"id": None}
    assert not subscriptions(owner)


def test_late_android_auto_fallback_cannot_replace_a_webpush_subscription(owner, provider):
    fallback = DIRECT | {"only_if_missing": True}
    assert owner.post(PUSH + "/subscribe/direct", fallback).status_code == 201
    packet = registration("primary", DIRECT["client_id"])
    primary = owner.post(PUSH + "/subscribe", packet).json()["id"]
    assert owner.post(PUSH + "/subscribe/direct", fallback).status_code == 409
    assert owner.post(PUSH + "/verify", packet).json() == {"id": primary}
    assert subscriptions(owner) == {primary}
    assert not provider


def test_push_only_tests_the_reviewed_device_set(owner, other, provider):
    def version():
        return owner.get("/api/pwa/status").json()["subscriptions_version"]

    def send(stamp):
        return owner.c.post(PUSH + "/test", headers={**owner.h(), "If-Match": f'"{stamp}"'})

    first = enroll(owner, "desk", "")
    seen = version()
    enroll(other, "different-account", "")
    assert version() == seen
    direct = owner.post(PUSH + "/subscribe/direct", DIRECT).json()["id"]
    assert send(seen).status_code == 412 and not provider
    assert owner.get(PUSH + "/pull", params=DIRECT).json()["items"] == []
    reviewed = version()
    assert send(reviewed).json()["sent"] == 2
    assert len(provider) == 1 and version() == reviewed
    assert owner.delete(f"{PUSH}/subscriptions/{direct}").status_code == 200
    assert send(reviewed).status_code == 412
    assert version() == seen
    with db.get_db() as con:
        con.execute("UPDATE push_subscriptions SET direct_client_id=? WHERE id=?", ("changed-device", first))
    assert send(seen).status_code == 412
    second = enroll(owner, "same-label", "")
    assert owner.delete(f"{PUSH}/subscriptions/{first}").status_code == 200
    assert subscriptions(owner) == {second}
    assert send(seen).status_code == 412 and len(provider) == 1


def test_android_switches_push_mode_without_duplicate_or_stale_deliveries(owner, other, provider):
    remote = enroll(owner, "remote", "separate-device")
    theirs = enroll(other, "second", DIRECT["client_id"])
    first = enroll(owner, "first")
    assert owner.post(PUSH + "/test").json()["sent"] == 2
    prior = provider[-1]["notice"]
    assert resolve(owner, prior).status_code == 200
    direct = owner.post(PUSH + "/subscribe/direct", DIRECT).json()["id"]
    assert subscriptions(owner) == {remote, direct}
    assert subscriptions(other) == {theirs}
    assert resolve(owner, prior).status_code == 404
    assert owner.post(PUSH + "/test").json()["sent"] == 2
    one, = owner.get(PUSH + "/pull", params=DIRECT).json()["items"]
    assert resolve(owner, one["notice"]).status_code == 200
    second = enroll(owner, "second-user-device")
    assert subscriptions(owner) == {remote, second}
    assert resolve(owner, one["notice"]).status_code == 404
    refreshed = enroll(owner, "replacement")
    assert refreshed not in (first, second)
    assert subscriptions(owner) == {remote, refreshed}
    assert owner.post(PUSH + "/test").json()["sent"] == 2


@pytest.mark.parametrize("logout", [True, False])
def test_logout_or_unsubscribe_also_retires_legacy_route_of_same_device(owner, other, provider, logout):
    remote = enroll(owner, "remote", "")
    same = enroll(other, "peer")
    primary = enroll(owner, "primary")
    # Older clients could create a second route for this same Android browser.
    with db.get_db() as con:
        local = con.execute(
            "INSERT INTO push_subscriptions(user_id, endpoint, direct_client_id, p256dh, auth, created_at, last_used_at) "
            "SELECT user_id,'orbit-direct://'||direct_client_id,direct_client_id,'direct','direct',1,1 "
            "FROM push_subscriptions WHERE id=?", (primary,)).lastrowid
    owner.post(PUSH + "/test")
    notice = provider[-1]["notice"]
    assert resolve(owner, notice).status_code == 200
    assert other.delete(f"{PUSH}/subscriptions/{local}").status_code == 404
    if logout:
        result = owner.c.post("/api/auth/logout", headers={**owner.h(), "X-Orbit-Push-Subscription": str(local)})
        assert result.status_code == 200
        owner.start(owner.c.post("/api/auth/demo"))
    else:
        assert owner.delete(f"{PUSH}/subscriptions/{primary}").status_code == 200
    assert subscriptions(owner) == {remote}
    assert subscriptions(other) == {same}
    assert resolve(owner, notice).status_code == 404
