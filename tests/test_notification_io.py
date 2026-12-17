"""Provider latency must not hold up unrelated Orbit writes or bypass revocation."""
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from types import SimpleNamespace
from urllib.error import HTTPError

import pytest
from fastapi import HTTPException

from server import app, db as db_mod, notify, trip_notifications, webpush
from test_notification_recovery import Response, add_webhook, no_external_requests as no_external_requests
from test_trip_notifications import add_leg, add_trip, add_user, database as database, instant


def setup_delivery(db, push=False):
    uid = add_user(db, "alice", push=False)
    db.execute("UPDATE users SET quiet_hours='' WHERE id=?", (uid,))
    if push:
        db.execute("INSERT INTO push_subscriptions(user_id,endpoint,p256dh,auth,created_at,last_used_at,direct_client_id) "
                   "VALUES(?,'https://push.invalid/example','test','test',1,1,'fallback')", (uid,))
    else:
        add_webhook(db, uid, "wecom")
    return dict(db.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone())


@pytest.fixture(autouse=True)
def fake_keys(monkeypatch):
    monkeypatch.setattr(webpush, "get_or_create_vapid_keys", lambda _: ("", ""))
    monkeypatch.setattr(webpush, "encrypt_webpush", lambda *_: b"synthetic")
    monkeypatch.setattr(webpush, "build_vapid_headers", lambda *_: {})


@pytest.mark.parametrize("kind", ["scheduled", "trip", "briefing", "push", "ingest"])
def test_external_wait_allows_other_writers_and_commits_claim_first(monkeypatch, kind):
    with db_mod.get_db() as db:
        user = setup_delivery(db, push=kind == "push")
        uid = user["id"]
        writer = add_user(db, "bob", push=False)
        pid = add_trip(db, uid)
        add_leg(db, pid, "Flight CA123", "09:00", "11:00", zones=("UTC", "UTC"))
        token = app._get_or_create_ingest_token(db, uid)
    started, finish = Event(), Event()

    def wait(*args, **kwargs):
        started.set()
        assert finish.wait(5)
        return Response(b'{"errcode":0}')

    monkeypatch.setattr("server.notification_http.post", wait)
    manual = {"user": user}
    send = {
        "scheduled": lambda: notify.scheduled_briefing(user, instant("09:00")),
        "trip": lambda: trip_notifications.deliver_due(uid, instant("09:00")),
        "briefing": lambda: app.test_morning_briefing(manual, if_match=None),
        "push": lambda: app.pwa_push_test(manual),
        "ingest": lambda: app.pwa_quick_ingest(app.QuickIngestReq(target="task", text="Private task"),
                                              SimpleNamespace(headers={"x-orbit-ingest-token": token})),
    }[kind]
    with ThreadPoolExecutor(max_workers=1) as pool:
        result = pool.submit(send)
        try:
            assert started.wait(2)
            with db_mod.get_db() as db:
                db.execute("PRAGMA busy_timeout=120")
                db.execute("UPDATE users SET display_name='Writer' WHERE id=?", (writer,))
                assert db.execute("SELECT 1 FROM notification_logs WHERE user_id=? AND status='delivery_unknown'",
                                  (uid,)).fetchone()
                if kind == "ingest":
                    assert db.execute("SELECT 1 FROM tasks WHERE owner_id=?", (uid,)).fetchone()
            if kind in ("briefing", "push"):
                with pytest.raises(HTTPException) as repeated:
                    send()
                assert repeated.value.status_code == 409
            elif kind in ("scheduled", "trip"):
                assert not send()
        finally:
            finish.set()
        assert result.result()
    with db_mod.get_db() as db:
        assert not db.execute("SELECT 1 FROM notification_logs WHERE status='delivery_unknown'").fetchone()
        assert not db.execute("SELECT 1 FROM notification_test_runs").fetchone()


@pytest.mark.parametrize("change", ["replace", "disable", "focus", "summary"])
def test_definite_disconnect_rechecks_destination_and_policy_within_same_minute(monkeypatch, change):
    now = instant("09:00")
    with db_mod.get_db() as db:
        user = setup_delivery(db)
    sent = []

    def refused(*args):
        sent.append(True)
        with db_mod.get_db() as db:
            if change == "replace":
                db.execute("UPDATE notification_channels SET webhook_url='https://new.invalid/destination'")
            elif change == "disable":
                db.execute("UPDATE notification_channels SET enabled=0")
            elif change == "summary":
                notify.set_policy(db, user["id"], summary_only=True)
            else:
                db.execute("INSERT INTO focus_timers(user_id,id,resumed_ms,planned_min,elapsed_ms) VALUES(?, 'f',?,15,0)",
                           (user["id"], int(now.timestamp()) * 1000))
        return False, "not_connected"

    monkeypatch.setattr(notify, "_post_webhook", refused)
    assert notify.scheduled_briefing(user, now)
    assert len(sent) == 1
    with db_mod.get_db() as db:
        held = change in ("focus", "summary")
        assert bool(db.execute("SELECT 1 FROM notification_holds").fetchone()) == held
        statuses = [row[0] for row in db.execute("SELECT status FROM notification_logs ORDER BY id")]
        assert statuses == ["attempting", "retry_pending", "summary_queued" if held else "cancelled"]


@pytest.mark.parametrize("change", ["revoke", "expire", "reschedule"])
def test_failed_trip_does_not_retry_or_add_obsolete_inbox_card(monkeypatch, change):
    with db_mod.get_db() as db:
        user = setup_delivery(db)
        uid = user["id"]
        pid = add_trip(db, add_user(db, "owner", push=False), uid)
        add_leg(db, pid, "Flight CA123", "09:00", "11:00", zones=("UTC", "UTC"))
        add_webhook(db, uid, "feishu")
    calls = []
    elapsed = 0
    monkeypatch.setattr(notify.time, "monotonic", lambda: elapsed)

    def send(*args):
        nonlocal elapsed
        calls.append(True)
        with db_mod.get_db() as db:
            if change == "revoke":
                db.execute("DELETE FROM project_members WHERE user_id=?", (uid,))
            elif change == "expire":
                elapsed = 60
            else:
                db.execute("UPDATE trip_items SET start_time='10:00'")
        return False, "not_connected" if change == "revoke" else "HTTP 400"

    monkeypatch.setattr(notify, "_post_webhook", send)
    assert not trip_notifications.deliver_due(uid, instant("09:29"))
    assert len(calls) == 1
    with db_mod.get_db() as db:
        assert not db.execute("SELECT 1 FROM triage_items WHERE kind='trip_delivery'").fetchone()
        assert not db.execute("SELECT 1 FROM notification_holds").fetchone()


@pytest.mark.parametrize("change", ["rotate", "display", "withdraw"])
def test_webpush_inflight_device_change_or_display_never_duplicates_fallback(monkeypatch, change):
    with db_mod.get_db() as db:
        user = setup_delivery(db, push=True)

    def respond(req, timeout):
        with db_mod.get_db() as db:
            assert db.execute("SELECT 1 FROM direct_notification_queue WHERE client_id LIKE 'wp.%'").fetchone()
            if change == "rotate":
                db.execute("UPDATE push_subscriptions SET auth='other',direct_client_id='new'")
            elif change == "display":
                db.execute("UPDATE direct_notification_queue SET delivered_at=1")
            else:
                db.execute("DELETE FROM push_subscriptions")
        if change == "rotate":
            raise HTTPError(req.full_url, 410, "Gone", {}, None)
        raise TimeoutError("sensitive endpoint information")

    monkeypatch.setattr("server.notification_http.post", respond)
    result = app.pwa_push_test({"user": user})
    assert result["sent"] == int(change == "display")
    with db_mod.get_db() as db:
        assert not db.execute("SELECT 1 FROM direct_notification_queue WHERE delivered_at IS NULL").fetchone()
        assert not db.execute("SELECT 1 FROM notification_logs WHERE detail LIKE '%sensitive%'").fetchone()
        if change == "rotate":
            assert db.execute("SELECT auth FROM push_subscriptions").fetchone()[0] == "other"


def test_abandoned_manual_test_keeps_uncertain_receipt_until_explicit_retry(monkeypatch):
    with db_mod.get_db() as db:
        user = setup_delivery(db)

    def interrupt(*args):
        raise SystemExit("provider may have accepted")

    monkeypatch.setattr(notify, "_post_webhook", interrupt)
    with pytest.raises(SystemExit):
        app.test_morning_briefing({"user": user}, if_match=None)
    with pytest.raises(HTTPException) as pending:
        app.test_morning_briefing({"user": user}, if_match=None)
    assert pending.value.status_code == 409
    with db_mod.get_db() as db:
        db.execute("UPDATE notification_test_runs SET expires_at=0")
    monkeypatch.setattr(notify, "_post_webhook", lambda *args: (True, "HTTP 200"))
    assert app.test_morning_briefing({"user": user}, if_match=None)["dispatched"] == 1
    with db_mod.get_db() as db:
        assert [row[0] for row in db.execute("SELECT status FROM notification_logs ORDER BY id")] == [
            "delivery_unknown", "attempting", "accepted",
        ]


def test_webpush_expiring_during_encryption_is_never_published(monkeypatch):
    with db_mod.get_db() as db:
        user = setup_delivery(db, push=True)
        pid = add_trip(db, user["id"])
        add_leg(db, pid, "Flight CA123", "09:00", "11:00", zones=("UTC", "UTC"))
    elapsed = 0

    def slow_encrypt(*args):
        nonlocal elapsed
        elapsed = 60
        return b"synthetic"

    monkeypatch.setattr(notify.time, "monotonic", lambda: elapsed)
    monkeypatch.setattr(webpush, "encrypt_webpush", slow_encrypt)
    assert not trip_notifications.deliver_due(user["id"], instant("09:29"))
    with db_mod.get_db() as db:
        assert db.execute("SELECT status FROM notification_logs ORDER BY id DESC LIMIT 1").fetchone()[0] == "expired"
        assert not db.execute("SELECT 1 FROM direct_notification_queue").fetchone()
