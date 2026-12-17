"""Notification-center cleanup uses opaque, already displayed handles. All push I/O is fake."""

from datetime import timedelta
from types import SimpleNamespace

import pytest

from server import db, notify, seed, trip_notifications, webpush
from test_orbit_api import app  # noqa: F401
from test_push_ownership import DIRECT, PUSH, TEMP, other, provider, resolve, subscribe  # noqa: F401
from test_trip_alert_changes import clock, owner, pull  # noqa: F401
from test_trip_notifications import add_leg, add_trip

ACTIVE = PUSH + "/active"


def check(client, handles, expected):
    response = client.get(ACTIVE, headers={"X-Orbit-Notices": ",".join(handles)})
    assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
    assert response.json() == {"active": expected, "owner": client.get("/api/me").json()["user"]["id"]}


@pytest.fixture
def device(owner, provider):
    account = owner.get("/api/me").json()["user"]
    uid = account["id"]
    with db.get_db() as conn:
        conn.execute("UPDATE users SET locale='en',home_timezone='UTC',quiet_hours='',focus_dnd=0 WHERE id=?", (uid,))
    sid = owner.post(PUSH + "/subscribe/direct", DIRECT).raise_for_status().json()["id"]
    return SimpleNamespace(sub=sid, uid=uid, name=account["username"])


def enqueue(device, **payload):
    with db.get_db() as conn:
        webpush.enqueue_direct_push(conn, device.uid, DIRECT["client_id"], payload, subscription_id=device.sub)
        return "dp." + str(conn.execute("SELECT last_insert_rowid()").fetchone()[0])


def test_mixed_handles_do_not_consume_queued_copies_or_reveal_another_account(owner, device, provider, other):
    _, enrollment = subscribe(owner)
    owner.post(PUSH + "/test").raise_for_status()
    web = provider[0]["notice"]
    with db.get_db() as conn:
        ids = {r["client_id"]: f"dp.{r['id']}" for r in conn.execute(
            "SELECT client_id,id FROM direct_notification_queue WHERE user_id=?", (device.uid,),
        )}
    direct = ids[DIRECT["client_id"]]
    requested = [web, ids[web], "dp.999999999999999999", direct, web, "wp." + "_" * 32]
    check(owner, requested, [])
    assert pull(owner)[0]["notice"] == direct
    check(owner, requested, [direct])
    resolve(owner, web, True).raise_for_status()
    check(owner, requested, [web, direct])
    check(owner, [ids[web]], [])  # A Web Push row ID is never a valid direct handle.
    check(other, requested, [])
    assert owner.get(ACTIVE, headers={"X-Orbit-Notices": web, **TEMP}).status_code == 403
    assert owner.get(ACTIVE, headers={"X-Orbit-Notices": web, **other.h()}).status_code == 409
    other.post(PUSH + "/subscribe", enrollment).raise_for_status()
    check(other, requested, [])
    check(owner, requested, [direct])
    owner.delete(f"{PUSH}/subscriptions/{device.sub}").raise_for_status()
    owner.post(PUSH + "/subscribe/direct", DIRECT).raise_for_status()
    check(owner, requested, [])


def test_batch_limit_applies_before_deduplication_and_bad_input_rejects_the_batch(owner, device):
    direct = enqueue(device, title="Local copy", body="Private detail")
    pull(owner)
    keys = [f"dp.{i}" for i in range(1000, 1047)] + [direct]
    check(owner, keys, [direct])
    assert owner.get(ACTIVE).status_code == 400
    for invalid in (",".join(keys + [direct]), "dp.0", "dp.01", "dp.-1", "dp." + "9" * 19, "wp." + "x" * 31,
                    "wp." + "x" * 33, "wp." + "." * 32, direct + ",", direct + ",bad", direct + ", " + direct):
        assert owner.get(ACTIVE, headers={"X-Orbit-Notices": invalid}).status_code == 400
    check(owner, [direct], [direct])


def test_expired_receipt_drops_out_without_hiding_fresh_copy_and_logout_blocks_queries(owner, device, clock):
    old = enqueue(device, title="Older import", tag="orbit-briefing")
    pull(owner)
    clock.now += timedelta(days=1)
    fresh = enqueue(device, title="Latest import", tag="orbit-briefing")
    pull(owner)
    check(owner, [old, fresh], [old, fresh])
    clock.now += timedelta(seconds=1)
    check(owner, [old, fresh], [fresh])
    owner.post("/api/auth/logout").raise_for_status()
    assert owner.get(ACTIVE, headers={"X-Orbit-Notices": fresh}).status_code == 401


@pytest.mark.parametrize("change", ["reschedule", "revoke", "expiry", "muted"])
def test_active_and_click_recheck_a_shared_trip_without_a_scheduler_pass(owner, device, other, clock, provider, change):
    host = other.get("/api/me").json()["user"]["id"]
    with db.get_db() as conn:
        pid = add_trip(conn, host, device.uid)
        item = add_leg(conn, pid, "PVG → NRT", "09:00", "12:00", zones=("UTC", "UTC"), traveler=device.name)
    subscribe(owner)
    unrelated = enqueue(device, title="Separate receipt")
    assert trip_notifications.deliver_due(device.uid, clock.now) == 1
    direct = next(row["notice"] for row in pull(owner) if row["notice"] != unrelated)
    web = provider[0]["notice"]
    resolve(owner, web, True).raise_for_status()
    handles = [web, unrelated, direct]
    check(owner, handles, handles)
    check(other, handles, [])
    if change == "reschedule":
        other.patch(f"/api/trips/items/{item}", {"end_time": "14:00"}).raise_for_status()
    elif change == "revoke":
        other.delete(f"/api/projects/{pid}/members/{device.name}").raise_for_status()
    elif change == "expiry":
        clock.now += timedelta(minutes=30)
    else:
        with db.get_db() as conn:
            notify.set_policy(conn, device.uid, summary_only=True, urgent="none")
    check(owner, handles, [unrelated])
    for key in (direct, web):
        assert resolve(owner, key).status_code == 404
    with db.get_db() as conn:
        assert not conn.execute("SELECT 1 FROM notification_holds WHERE user_id=?", (device.uid,)).fetchone()


@pytest.mark.parametrize("change", ["agenda", "zone"])
def test_stale_displayed_briefing_is_withdrawn_without_rewriting_it(owner, device, clock, change):
    with db.get_db() as conn:
        user = dict(conn.execute("SELECT * FROM users WHERE id=?", (device.uid,)).fetchone())
        title, body = notify.morning_copy(conn, user, clock.now)
    handle = enqueue(device, title=title["en"], body=body["en"], tag=notify.morning_tag(user, clock.now))
    pull(owner)
    check(owner, [handle], [handle])
    with db.get_db() as conn:
        if change == "agenda":
            seed.add_block(conn, device.uid, clock.now.date().isoformat(), "15:00", "16:00", "会", "Meeting",
                           "human", "meeting")
        else:
            conn.execute("UPDATE users SET home_timezone='Europe/London' WHERE id=?", (device.uid,))
    check(owner, [handle], [])
    with db.get_db() as conn:
        row = conn.execute("SELECT title,body FROM direct_notification_queue WHERE id=?", (int(handle[3:]),)).fetchone()
        assert tuple(row) == (title["en"], body["en"])
