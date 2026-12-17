import io
import json
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

import pytest

from server import app as app_mod, db as db_mod, notify, trip_changes, trip_notifications, webpush
from test_trip_notifications import add_leg, add_trip, add_user, database as database, instant, queued


class Response(io.BytesIO):
    status = 200


@pytest.fixture(autouse=True)
def no_external_requests(monkeypatch):
    def unexpected(*args, **kwargs):
        pytest.fail("Use a synthetic notification response")

    monkeypatch.setattr("server.notification_http.post", unexpected)


def add_webhook(db, uid, provider, path="hook"):
    db.execute(
        "INSERT INTO notification_channels(user_id,provider,label,enabled,webhook_url) VALUES(?,?,?,1,?)",
        (uid, provider, provider, f"https://synthetic.invalid/{path}"),
    )


def test_http_success_requires_a_provider_receipt(monkeypatch):
    responses = iter([b'{"errcode":93000,"errmsg":"synthetic payload"}', b'{"code":0}', b'not json'])
    monkeypatch.setattr("server.notification_http.post", lambda *a, **kw: Response(next(responses)))
    with db_mod.get_db() as db:
        uid = add_user(db, "receiver", push=False)
        add_webhook(db, uid, "wecom")
        add_webhook(db, uid, "feishu")
        add_webhook(db, uid, "feishu", "unconfirmed")
        user = dict(db.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone())
        result = notify.dispatch_notification(db, user, "Synthetic notification", "Test", force=True)
        assert [row["status"] for row in result["results"]] == ["failed", "accepted", "delivery_unknown"]
        assert result["dispatched"] == 1
        assert db.execute("SELECT 1 FROM notification_logs WHERE detail LIKE '%synthetic payload%'").fetchone() is None


def test_restart_skips_an_uncertain_send_and_recovers_untouched_reminders(monkeypatch):
    with db_mod.get_db() as db:
        uid = add_user(db, "receiver", push=False)
        pid = add_trip(db, uid)
        first = add_leg(db, pid, "Flight CA123", "09:00", "11:00", zones=("UTC", "UTC"))
        second = add_leg(db, pid, "Flight CA456", "09:05", "11:00", zones=("UTC", "UTC"))
        add_webhook(db, uid, "bark")

    received = []

    def server(req, timeout):
        received.append(json.loads(req.data)["body"].split(" · ")[0])
        if len(received) == 1:
            raise SystemExit("interrupt after receipt, before local commit")
        return Response(b'{"code":200}')

    monkeypatch.setattr("server.notification_http.post", server)
    now = instant("09:10")
    with pytest.raises(SystemExit):
        trip_notifications.deliver_due(uid, now)
    db_mod.init_db()
    assert trip_notifications.deliver_due(uid, now) == 1
    assert trip_notifications.deliver_due(uid, now) == 0
    assert received == ["12-11 09:00 UTC+0000", "12-11 09:05 UTC+0000"]
    with db_mod.get_db() as db:
        assert [r[0] for r in db.execute("SELECT item_id FROM trip_notification_claims ORDER BY item_id")] == [first, second]
        assert [r[0] for r in db.execute("SELECT status FROM notification_logs ORDER BY id")] == [
            "delivery_unknown", "attempting", "accepted",
        ]


@pytest.mark.parametrize("wake, reschedule, expected", [("09:10", False, True), ("09:30", False, False), ("09:10", True, False)])
def test_quiet_trip_hold_uses_current_event_and_expires_across_restart(wake, reschedule, expected):
    with db_mod.get_db() as db:
        uid = add_user(db, "receiver")
        db.execute("UPDATE users SET notify_urgent='none',quiet_hours='08:00-09:10' WHERE id=?", (uid,))
        pid = add_trip(db, uid)
        item = add_leg(db, pid, "Flight CA123", "09:00", "11:00", zones=("UTC", "UTC"))

    assert trip_notifications.deliver_due(uid, instant("09:00")) == 0
    db_mod.init_db()
    with db_mod.get_db() as db:
        assert db.execute("SELECT COUNT(*) FROM notification_holds").fetchone()[0] == 1
        if reschedule:
            db.execute("UPDATE trip_items SET start_time='10:00' WHERE id=?", (item,))
        user = dict(db.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone())
        assert notify.flush_holds(db, user, instant(wake)) is expected
        assert not notify.flush_holds(db, user, instant(wake))
        assert db.execute("SELECT COUNT(*) FROM triage_items WHERE kind='notification_digest'").fetchone()[0] == int(expected)
    assert queued() == []


def test_recovery_omits_a_departure_after_the_scheduled_landing():
    with db_mod.get_db() as db:
        uid = add_user(db, "receiver")
        pid = add_trip(db, uid)
        add_leg(db, pid, "Flight CA123", "09:00", "09:20", zones=("UTC", "UTC"))
    db_mod.init_db()
    assert trip_notifications.deliver_due(uid, instant("09:21")) == 1
    assert [r["title"] for r in queued()] == ["Scheduled flight landing"]


def test_delay_between_claim_and_fanout_is_revalidated(monkeypatch):
    with db_mod.get_db() as db:
        uid = add_user(db, "receiver")
        pid = add_trip(db, uid)
        item = add_leg(db, pid, "Flight CA123", "09:00", "11:00", zones=("UTC", "UTC"))

    deliver = trip_notifications._deliver_claimed

    def delay(*args):
        with db_mod.get_db() as db:
            db.execute("UPDATE trip_items SET start_time='10:00' WHERE id=?", (item,))
        return deliver(*args)

    monkeypatch.setattr(trip_notifications, "_deliver_claimed", delay)
    assert trip_notifications.deliver_due(uid, instant("09:05")) == 0
    with db_mod.get_db() as db:
        assert db.execute("SELECT count(*) FROM trip_notification_claims").fetchone()[0] == 0
    db_mod.init_db()
    assert trip_notifications.deliver_due(uid, instant("09:10")) == 0
    assert trip_notifications.deliver_due(uid, instant("10:00")) == 1
    assert [r["body"].split(" · ")[0] for r in queued()] == ["12-11 10:00 UTC+0000"]


def test_fresh_private_delay_blocks_obsolete_landing_and_meetup_after_restart():
    with db_mod.get_db() as db:
        uid = add_user(db, "receiver")
        peer = add_user(db, "companion")
        pid = add_trip(db, uid, peer)
        item = add_leg(db, pid, "PVG → NRT", "09:00", "12:00", traveler="receiver", zones=("UTC", "UTC"))
        add_leg(db, pid, "HKG → NRT", "10:00", "12:10", traveler="companion", zones=("UTC", "UTC"))
        project = db.execute("SELECT * FROM projects WHERE id=?", (pid,)).fetchone()
        leg = db.execute("SELECT * FROM trip_items WHERE id=?", (item,)).fetchone()
        report = {"kind": "estimate", "time": {"at": int(instant("14:00").timestamp()), "zone": "UTC"},
                  "recorded_at": int(instant("11:50").timestamp()), "source_version": trip_changes.item_version(leg, project)}
        db.execute(
            "INSERT INTO trip_watches(user_id,project_id,traveler,arrival_item_id,buffer_min,until_at,baseline_at,"
            "baseline_zone,created_at,report_json) VALUES(?,?,?,?,50,?,?,'UTC',?,?)",
            (uid, pid, "receiver", item, int(instant("18:00").timestamp()), int(instant("12:00").timestamp()),
             int(instant("11:30").timestamp()), json.dumps(report)),
        )
    db_mod.init_db()
    assert trip_notifications.deliver_due(uid, instant("12:10")) == 0
    assert trip_notifications.deliver_due(peer, instant("12:10")) == 1
    assert [(row["user_id"], row["title"]) for row in queued()] == [(peer, "Scheduled landing and travel meetup")]


@pytest.mark.parametrize("already_queued", [False, True])
def test_private_arrival_confirmation_retires_landing_but_not_meetup_or_peer(already_queued):
    now = instant("12:00")
    with db_mod.get_db() as db:
        uid, peer = add_user(db, "receiver"), add_user(db, "companion")
        pid = add_trip(db, uid, peer)
        item = add_leg(db, pid, "PVG → NRT", "09:00", "12:00", traveler="receiver", zones=("UTC", "UTC"))
        add_leg(db, pid, "HKG → NRT", "10:00", "12:10", traveler="companion", zones=("UTC", "UTC"))
    if already_queued:
        assert trip_notifications.deliver_due(uid, now) == 1
    with db_mod.get_db() as db:
        project = db.execute("SELECT * FROM projects WHERE id=?", (pid,)).fetchone()
        leg = db.execute("SELECT * FROM trip_items WHERE id=?", (item,)).fetchone()
        report = {"kind": "arrived", "time": {"at": int(instant("11:50").timestamp()), "zone": "UTC"},
                  "recorded_at": int(now.timestamp()), "source_version": trip_changes.transit_version(leg, project)}
        db.execute(
            "INSERT INTO trip_watches(user_id,project_id,traveler,arrival_item_id,buffer_min,until_at,baseline_at,"
            "baseline_zone,created_at,report_json) VALUES(?,?,?,?,50,?,?,'UTC',?,?)",
            (uid, pid, "receiver", item, int(instant("18:00").timestamp()), int(now.timestamp()),
             int(instant("11:00").timestamp()), json.dumps(report)),
        )
    db_mod.init_db()
    assert trip_notifications.deliver_due(uid, now) == 0
    with db_mod.get_db() as db:
        trip_notifications.prune_direct_queue(db, uid, "receiver", int(now.timestamp()))
    assert not queued()
    assert trip_notifications.deliver_due(uid, instant("12:10")) == 1
    assert trip_notifications.deliver_due(peer, instant("12:10")) == 1
    assert [(row["user_id"], row["title"]) for row in queued()] == [
        (uid, "Scheduled travel meetup"), (peer, "Scheduled landing and travel meetup"),
    ]


def test_direct_queue_cannot_return_an_expired_trip_on_first_pull_after_restart(monkeypatch):
    now = instant("09:00")
    monkeypatch.setattr(webpush.time, "time", lambda: now.timestamp())
    with db_mod.get_db() as db:
        uid = add_user(db, "synthetic-client")
        pid = add_trip(db, uid)
        add_leg(db, pid, "Flight CA123", "09:00", "10:00", zones=("UTC", "UTC"))
        webpush.enqueue_direct_push(db, uid, "synthetic-client", {"title": "Ordinary notification"})
    assert trip_notifications.deliver_due(uid, now) == 1
    assert len(queued()) == 2
    db_mod.init_db()
    now += timedelta(minutes=30)
    pulled = app_mod.pwa_push_pull("synthetic-client", ctx={"user": {"id": uid}})["items"]
    assert [item["title"] for item in pulled] == ["Ordinary notification"]


def test_recovery_prunes_a_queued_direct_reminder_after_reschedule(monkeypatch):
    now = instant("09:00")
    monkeypatch.setattr(webpush.time, "time", lambda: now.timestamp())
    with db_mod.get_db() as db:
        uid = add_user(db, "synthetic-client")
        pid = add_trip(db, uid)
        item = add_leg(db, pid, "Flight CA123", "09:00", "10:30", zones=("UTC", "UTC"))
    assert trip_notifications.deliver_due(uid, now) == 1
    assert len(queued()) == 1
    with db_mod.get_db() as db:
        db.execute("UPDATE trip_items SET start_time='10:00' WHERE id=?", (item,))
    db_mod.init_db()
    now += timedelta(minutes=5)
    assert trip_notifications.deliver_due(uid, now) == 0
    assert app_mod.pwa_push_pull("synthetic-client", ctx={"user": {"id": uid}})["items"] == []
    now += timedelta(minutes=55)
    assert trip_notifications.deliver_due(uid, now) == 1
    assert len(queued()) == 1


def test_web_push_ttl_is_remaining_reminder_window(monkeypatch):
    requests = []
    monkeypatch.setattr(webpush, "get_or_create_vapid_keys", lambda db: ("", ""))
    monkeypatch.setattr(webpush, "encrypt_webpush", lambda *args: b"synthetic")
    monkeypatch.setattr(webpush, "build_vapid_headers", lambda *args: {"TTL": "86400"})

    def provider(req, timeout):
        requests.append(req.get_header("Ttl"))
        return Response(b"{}")

    monkeypatch.setattr("server.notification_http.post", provider)
    with db_mod.get_db() as db:
        uid = add_user(db, "receiver", push=False)
        pid = add_trip(db, uid)
        add_leg(db, pid, "Flight CA123", "09:00", "11:00", zones=("UTC", "UTC"))
        db.execute("INSERT INTO push_subscriptions(user_id,endpoint,p256dh,auth,created_at,last_used_at) "
                   "VALUES (?,'https://push.synthetic.invalid/','unused','unused',1,1)", (uid,))

    assert trip_notifications.deliver_due(uid, instant("09:25")) == 1
    assert requests == ["300"]


@pytest.mark.parametrize("change", ["reschedule", "replace", "remove", "revoke", "renew", "unchanged"])
def test_direct_pull_rechecks_flight_without_waiting_for_scheduler(monkeypatch, change):
    now = instant("09:00")
    monkeypatch.setattr(webpush.time, "time", lambda: now.timestamp())
    with db_mod.get_db() as db:
        uid = add_user(db, "synthetic-client")
        pid = add_trip(db, add_user(db, "owner", push=False), uid)
        leg = add_leg(db, pid, "Flight CA123", "09:00", "10:00", zones=("UTC", "UTC"))
    assert trip_notifications.deliver_due(uid, now) == 1
    with db_mod.get_db() as db:
        webpush.enqueue_direct_push(db, uid, "synthetic-client", {"title": "Ordinary notification"})
        if change == "reschedule":
            db.execute("UPDATE trip_items SET start_time='09:03' WHERE id=?", (leg,))
        elif change == "replace":
            db.execute("UPDATE trip_items SET code_badge='CA457' WHERE id=?", (leg,))
        elif change == "remove":
            db.execute("DELETE FROM project_members WHERE user_id=? AND project_id=?", (uid, pid))
        elif change in ("revoke", "renew"):
            db.execute("DELETE FROM push_subscriptions WHERE user_id=?", (uid,))
            if change == "renew":
                db.execute("INSERT INTO push_subscriptions(user_id,endpoint,p256dh,auth,created_at,last_used_at) "
                           "VALUES (?,'orbit-direct://synthetic-client','','',1,1)", (uid,))
    now += timedelta(minutes=5)
    pulled = app_mod.pwa_push_pull("synthetic-client", ctx={"user": {"id": uid}})["items"]
    expected = ["Scheduled flight departure"] if change == "unchanged" else []
    assert [item["title"] for item in pulled] == expected + ["Ordinary notification"]
    assert app_mod.pwa_push_pull("synthetic-client", ctx={"user": {"id": uid}})["items"] == []


def test_morning_claim_is_atomic_across_heartbeats_and_skips_days_without_channels(monkeypatch):
    with db_mod.get_db() as db:
        uid = add_user(db, "receiver", push=False)
        old = dict(db.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone())
    now = instant("08:10")
    assert not notify.scheduled_briefing(old, now)
    with db_mod.get_db() as db:
        add_webhook(db, uid, "bark")
    delivered = []
    monkeypatch.setattr(notify, "_post_webhook", lambda *args: (not delivered.append(args), "HTTP 200"))
    with ThreadPoolExecutor(max_workers=6) as pool:
        result = list(pool.map(lambda _: notify.scheduled_briefing(old, now), range(6)))
    assert sum(result) == len(delivered) == 1
    assert not notify.scheduled_briefing(old, now)
    assert not notify.scheduled_briefing(old, now + timedelta(days=1, hours=3))
    assert notify.scheduled_briefing(old, now + timedelta(days=1))
    assert not notify.scheduled_briefing(old, now)
    with db_mod.get_db() as db:
        assert [r[0] for r in db.execute("SELECT status FROM notification_logs ORDER BY id")] == [
            "attempting", "accepted", "attempting", "accepted",
        ]


def test_interrupted_morning_heartbeat_keeps_unknown_receipt_without_retry(monkeypatch):
    with db_mod.get_db() as db:
        uid = add_user(db, "receiver", push=False)
        add_webhook(db, uid, "bark")

    class Clock:
        @classmethod
        def now(cls, zone):
            return instant("08:10").astimezone(zone)

    attempts = []

    def send(*args):
        attempts.append(args)
        raise SystemExit("provider received request before shutdown")

    monkeypatch.setattr(app_mod, "datetime", Clock)
    monkeypatch.setattr(notify, "_post_webhook", send)
    with pytest.raises(SystemExit):
        app_mod._heartbeat_pass()
    db_mod.init_db()
    app_mod._heartbeat_pass()
    assert len(attempts) == 1
    with db_mod.get_db() as db:
        assert db.execute("SELECT last_briefing_date FROM users WHERE id=?", (uid,)).fetchone()[0] == "2026-12-11"
        receipt, = db.execute("SELECT * FROM notification_logs WHERE user_id=?", (uid,))
        assert receipt["status"] == "delivery_unknown" and "invalid" not in receipt["detail"]


@pytest.mark.parametrize("change", ["valid", "expired", "next_day", "disabled", "new_endpoint", "inactive", "timezone"])
def test_morning_restart_only_resumes_unattempted_original_targets(monkeypatch, change):
    with db_mod.get_db() as db:
        uid = add_user(db, "receiver", push=False)
        for provider in ("bark", "wecom"):
            add_webhook(db, uid, provider)
        user = db.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()

    attempts = []

    def send(provider, *args):
        attempts.append(provider)
        if len(attempts) == 1:
            raise SystemExit("provider received first request before shutdown")
        return True, "HTTP 200"

    monkeypatch.setattr(notify, "_post_webhook", send)
    with pytest.raises(SystemExit):
        notify.scheduled_briefing(user, instant("08:10"))
    db_mod.init_db()
    with db_mod.get_db() as db:
        add_webhook(db, uid, "ntfy")
        if change == "disabled":
            db.execute("UPDATE notification_channels SET enabled=0 WHERE provider='wecom'")
        elif change == "new_endpoint":
            db.execute("UPDATE notification_channels SET webhook_url='https://other.invalid' WHERE provider='wecom'")
        elif change == "inactive":
            db.execute("UPDATE users SET is_active=0 WHERE id=?", (uid,))
        elif change == "timezone":
            db.execute("UPDATE users SET home_timezone='Asia/Tokyo' WHERE id=?", (uid,))
        restarted = db.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()
    now = instant("10:31" if change == "expired" else "08:11")
    if change == "next_day":
        now += timedelta(days=1)
    with ThreadPoolExecutor(max_workers=3) as pool:
        list(pool.map(lambda _: notify.scheduled_briefing(restarted, now), range(3)))
    assert not notify.scheduled_briefing(restarted, now)
    expected = {"valid": ["wecom"], "next_day": ["bark", "wecom", "ntfy"]}.get(change, [])
    assert attempts[0] == "bark" and sorted(attempts[1:]) == sorted(expected)
    with db_mod.get_db() as db:
        receipt, = db.execute("SELECT provider FROM notification_logs WHERE status='delivery_unknown'")
        assert receipt[0] == "bark"


def test_recovered_morning_direct_push_keeps_original_deadline(monkeypatch):
    with db_mod.get_db() as db:
        uid = add_user(db, "synthetic-client")
        add_webhook(db, uid, "bark")
        user = db.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()

    def interrupt(*args):
        raise SystemExit("first channel interrupted")

    monkeypatch.setattr(notify, "_post_webhook", interrupt)
    now = instant("08:10")
    monkeypatch.setattr(webpush.time, "time", lambda: now.timestamp())
    with pytest.raises(SystemExit):
        notify.scheduled_briefing(user, now)
    db_mod.init_db()
    now = instant("10:30")
    assert notify.scheduled_briefing(user, now)
    assert len(queued()) == 1
    now = instant("10:31")
    assert app_mod.pwa_push_pull("synthetic-client", ctx={"user": {"id": uid}})["items"] == []


def test_morning_existing_claim_without_target_snapshot_never_replays():
    with db_mod.get_db() as db:
        uid = add_user(db, "receiver", push=False)
        add_webhook(db, uid, "bark")
        db.execute("UPDATE users SET last_briefing_date='2026-12-11' WHERE id=?", (uid,))
        db.execute("DROP TABLE pending_briefing_targets")
    db_mod.init_db()
    with db_mod.get_db() as db:
        user = db.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()
    assert not notify.scheduled_briefing(user, instant("08:10"))


@pytest.mark.parametrize("change", ["valid", "expired", "removed", "replaced", "disabled", "new_endpoint"])
def test_restart_resumes_only_untouched_channels_for_the_same_flight(monkeypatch, change):
    with db_mod.get_db() as db:
        uid = add_user(db, "receiver", push=False)
        pid = add_trip(db, add_user(db, "owner", push=False), uid)
        item = add_leg(db, pid, "Flight CA123", "09:00", "11:00", zones=("UTC", "UTC"))
        add_webhook(db, uid, "bark")
        add_webhook(db, uid, "wecom")

    attempts = []

    def send(provider, *args):
        attempts.append(provider)
        if len(attempts) == 1:
            raise SystemExit("provider received request before shutdown")
        return True, "HTTP 200"

    monkeypatch.setattr(notify, "_post_webhook", send)
    now = instant("09:02")
    with pytest.raises(SystemExit):
        trip_notifications.deliver_due(uid, now)
    db_mod.init_db()
    with db_mod.get_db() as db:
        add_webhook(db, uid, "ntfy")
        if change == "expired":
            now = instant("09:30")
        elif change == "removed":
            db.execute("DELETE FROM project_members WHERE user_id=? AND project_id=?", (uid, pid))
        elif change == "replaced":
            db.execute("UPDATE trip_items SET code_badge='CA563' WHERE id=?", (item,))
        elif change == "disabled":
            db.execute("UPDATE notification_channels SET enabled=0 WHERE provider='wecom'")
        elif change == "new_endpoint":
            db.execute("UPDATE notification_channels SET webhook_url='https://other.invalid' WHERE provider='wecom'")
    assert trip_notifications.deliver_due(uid, now) == int(change == "valid")
    assert trip_notifications.deliver_due(uid, now) == 0
    assert attempts == (["bark", "wecom"] if change == "valid" else ["bark"])
    with db_mod.get_db() as db:
        logs = [tuple(r) for r in db.execute("SELECT provider,status FROM notification_logs ORDER BY id")]
        expected = [("wecom", "attempting"), ("wecom", "accepted")] if change == "valid" else []
        assert logs == [("bark", "delivery_unknown"), *expected]
        assert not db.execute("SELECT 1 FROM triage_items WHERE kind='trip_delivery'").fetchone()


def test_concurrent_restart_preserves_confirmed_and_uncertain_channels_without_false_failures(monkeypatch):
    with db_mod.get_db() as db:
        uid = add_user(db, "receiver")
        pid = add_trip(db, uid)
        add_leg(db, pid, "Flight CA123", "09:00", "11:00", zones=("UTC", "UTC"))
        db.execute("INSERT INTO notification_channels(user_id,provider,label,enabled) VALUES(?,'bark','Local',1)", (uid,))
        for provider in ("wecom", "feishu", "ntfy"):
            add_webhook(db, uid, provider)

    attempts = []

    def send(provider, *args):
        attempts.append(provider)
        if provider == "feishu":
            raise SystemExit("second delivery uncertain")
        return True, "HTTP 200"

    monkeypatch.setattr(notify, "_post_webhook", send)
    now = instant("09:02")
    with pytest.raises(SystemExit):
        trip_notifications.deliver_due(uid, now)
    assert attempts == ["wecom", "feishu"] and not queued()
    db_mod.init_db()
    with ThreadPoolExecutor(max_workers=6) as pool:
        assert any(list(pool.map(lambda _: trip_notifications.deliver_due(uid, now), range(6))))
    assert attempts == ["wecom", "feishu", "ntfy"] and len(queued()) == 1
    assert not trip_notifications.deliver_due(uid, now)
    with db_mod.get_db() as db:
        # Independent workers may finish their two untouched destinations in either order.
        assert sorted(tuple(r) for r in db.execute(
            "SELECT provider,status FROM notification_logs WHERE status!='attempting'"
        )) == [("PWA Push", "delivered_direct"), ("feishu", "delivery_unknown"), ("ntfy", "accepted"), ("wecom", "accepted")]
        assert not db.execute("SELECT 1 FROM triage_items WHERE kind='trip_delivery'").fetchone()


def test_multiple_definite_channel_failures_create_one_in_app_receipt(monkeypatch):
    with db_mod.get_db() as db:
        uid = add_user(db, "receiver", push=False)
        pid = add_trip(db, uid)
        add_leg(db, pid, "Flight CA123", "09:00", "11:00", zones=("UTC", "UTC"))
        for provider in ("wecom", "feishu"):
            add_webhook(db, uid, provider)
    monkeypatch.setattr(notify, "_post_webhook", lambda *args: (False, "provider rejected message"))
    for _ in range(2):
        assert not trip_notifications.deliver_due(uid, instant("09:01"))
        db_mod.init_db()
    with db_mod.get_db() as db:
        assert db.execute("SELECT count(*) FROM notification_logs WHERE status='failed'").fetchone()[0] == 2
        assert db.execute("SELECT count(*) FROM triage_items WHERE kind='trip_delivery'").fetchone()[0] == 1


def test_shortened_watch_stops_affecting_a_westbound_landing_before_next_tick(monkeypatch):
    from server import trip_watch

    now = instant("16:00")  # Dec 12 in Tokyo, still Dec 11 in Los Angeles.
    stamp = int(now.timestamp())
    monkeypatch.setattr(trip_watch, "_now", lambda: stamp)
    with db_mod.get_db() as db:
        uid = add_user(db, "receiver")
        pid = add_trip(db, uid)
        item = add_leg(db, pid, "NRT → LAX", "14:00", "08:00", zones=("Asia/Tokyo", "America/Los_Angeles"))
        user = db.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()
        project = db.execute("SELECT * FROM projects WHERE id=?", (pid,)).fetchone()
        leg = db.execute("SELECT * FROM trip_items WHERE id=?", (item,)).fetchone()
        report = {"kind": "estimate", "time": {"at": stamp + 3600, "zone": "America/Los_Angeles"},
                  "recorded_at": stamp - 7200, "source_version": trip_changes.transit_version(leg, project)}
        db.execute(
            "INSERT INTO trip_watches(user_id,project_id,traveler,arrival_item_id,buffer_min,until_at,baseline_at,"
            "baseline_zone,created_at,report_json) VALUES(?,?,?,?,50,?,?,'America/Los_Angeles',?,?)",
            (uid, pid, "receiver", item, stamp + 7200, stamp, stamp - 10800, json.dumps(report)),
        )
        assert not list(trip_notifications._due_reminders(db, user, now))
        db.execute("UPDATE projects SET end_date='2026-12-11' WHERE id=?", (pid,))
        project = db.execute("SELECT * FROM projects WHERE id=?", (pid,)).fetchone()
        watch = db.execute("SELECT * FROM trip_watches WHERE user_id=?", (uid,)).fetchone()
        assert trip_watch._snapshot(db, user, project, watch, stamp)["status"] == "ended"
        before = list(trip_notifications._due_reminders(db, user, now))
        assert trip_watch.tick(db)
        after = list(trip_notifications._due_reminders(db, user, now))
        assert before == after
        assert [event.kind for event in before] == ["landing"]
