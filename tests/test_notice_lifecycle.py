"""User-local notification lifecycle tests. No production data or outbound requests."""

import json
from datetime import datetime

import pytest

from server import app, db as db_mod, heartbeat, notify, seed, webpush
from test_trip_notifications import add_trip, add_user, database as database, instant


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    def reject(*args, **kwargs):
        pytest.fail("Unexpected outbound delivery")

    monkeypatch.setattr("server.notification_http.post", reject)


def card(db, uid, key, snoozed=False):
    cid = seed.add_triage(db, uid, "action", "navi", "duty_reminder", "提醒", "Check", payload={"duty_key": key})
    if snoozed:
        db.execute("UPDATE triage_items SET status='snoozed',wake_at=1,focus_after=1 WHERE id=?", (cid,))
    return cid


def member(db, uid):
    return dict(db.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone())


@pytest.mark.parametrize("action", ["renew", "delete", "reclassify", "expire"])
def test_pending_and_snoozed_life_reminders_stop_before_wake(action):
    with db_mod.get_db() as db:
        uid, peer = add_user(db, "amy"), add_user(db, "ben")
        day = notify.timezones.today_in("UTC")
        expiry = "2000-02-12" if action == "expire" else day
        item = seed.add_vault_item(db, uid, "document", "证照", "Private", expiry)
        peer_item = seed.add_vault_item(db, peer, "document", "证照", "Private", day)
        card(db, uid, f"vault:{item}:{expiry}")
        card(db, uid, f"vault:{item}:{expiry}", snoozed=True)
        card(db, peer, f"vault:{peer_item}:{day}")
        if action == "renew":
            db.execute("UPDATE life_vault SET expiry_date='2042-03-05' WHERE id=?", (item,))
        if action == "delete":
            db.execute("DELETE FROM life_vault WHERE id=?", (item,))
        if action == "reclassify":
            db.execute("UPDATE life_vault SET kind='routine' WHERE id=?", (item,))
        heartbeat.wake_due_items(db, uid)
        assert notify._pending_count(db, uid) == 0
        assert notify._pending_count(db, peer) == 1
        for row in db.execute("SELECT * FROM triage_items WHERE user_id=?", (uid,)):
            assert (row["status"], row["wake_at"], row["focus_after"]) == ("dismissed", None, None)
            assert "duty_key" not in json.loads(row["payload_json"])


@pytest.mark.parametrize("action", ["checked", "archived", "paused", "yesterday", "weekend"])
def test_habit_wake_rechecks_user_calendar_and_current_state(monkeypatch, action):
    local_day = "2026-12-12" if action == "weekend" else "2026-12-11"
    now = datetime.fromisoformat(local_day + "T19:00:00+08:00")

    class Clock:
        @staticmethod
        def now(zone):
            return now.astimezone(zone)

    monkeypatch.setattr(heartbeat, "datetime", Clock)
    with db_mod.get_db() as db:
        uid = add_user(db, "amy", home="Asia/Shanghai")
        db.execute("INSERT INTO habits(id,user_id,title,cadence,created_at) VALUES('h1',?,'Example','weekdays',1)", (uid,))
        key = "habit_evening:h1:" + ("2026-12-10" if action == "yesterday" else local_day)
        card(db, uid, key, snoozed=True)
        if action == "checked":
            db.execute("INSERT INTO habit_logs VALUES('l1','h1',?,?,1,1)", (uid, local_day))
        if action == "archived":
            db.execute("UPDATE habits SET active=0 WHERE user_id=?", (uid,))
        if action == "paused":
            db.execute("INSERT INTO assistant_pauses(user_id,day) VALUES(?,?)", (uid, local_day))
        heartbeat.wake_due_items(db, uid)
        assert db.execute("SELECT status FROM triage_items").fetchone()[0] == "dismissed"


def test_duplicate_reconciliation_preserves_snooze_and_explicit_decisions():
    with db_mod.get_db() as db:
        uid = add_user(db, "amy")
        day = notify.timezones.today_in("UTC")
        item = seed.add_vault_item(db, uid, "document", "证照", "Private", day)
        key = f"vault:{item}:{day}"
        card(db, uid, key)
        cid = card(db, uid, key, snoozed=True)
        db.execute("UPDATE triage_items SET wake_at=unixepoch()+3600 WHERE id=?", (cid,))
        prior = card(db, uid, f"vault:{item}:2020-01-01")
        db.execute("UPDATE triage_items SET status='approved' WHERE id=?", (prior,))
        heartbeat.wake_due_items(db, uid)
        assert [r[0] for r in db.execute("SELECT status FROM triage_items ORDER BY id")] == [
            "dismissed", "snoozed", "approved"]


def test_quiet_life_only_digest_rechecks_renewals_before_and_after_release():
    with db_mod.get_db() as db:
        uid = add_user(db, "amy")
        db.execute("UPDATE users SET quiet_hours='07:00-09:00' WHERE id=?", (uid,))
        user = member(db, uid)
        first = seed.add_vault_item(db, uid, "document", "机密", "Private", "2026-12-13")
        second = seed.add_vault_item(db, uid, "document", "机密", "Private", "2026-12-19")
        for _ in range(2):
            assert notify.build_morning_briefing(db, user, force=False, now=instant("08:10"))["held"]
        db.execute("UPDATE life_vault SET expiry_date='2028-08-03' WHERE id=?", (first,))
        assert notify.flush_holds(db, user, instant("09:05"))
        assert not notify.flush_holds(db, user, instant("09:10"))
        row, = db.execute("SELECT * FROM triage_items WHERE kind='notification_digest'")
        assert "1 expiring" in row["bullets_json"] and "Private" not in row["bullets_json"]
        db.execute("DELETE FROM life_vault WHERE id=?", (second,))
        notify.flush_holds(db, user, instant("09:25"))
        assert db.execute("SELECT status FROM triage_items WHERE id=?", (row["id"],)).fetchone()[0] == "dismissed"
        assert not db.execute("SELECT 1 FROM direct_notification_queue").fetchone()


def test_summary_only_releases_once_on_local_evening_and_drops_yesterdays_digest():
    with db_mod.get_db() as db:
        uid = add_user(db, "private-client", home="Asia/Shanghai")
        notify.set_policy(db, uid, summary_only=True, urgent="none")
        user = member(db, uid)
        seed.add_vault_item(db, uid, "document", "证照", "Private", "2026-12-13")
        for _ in range(2):
            assert notify.dispatch_notification(db, user, "Title", "Sensitive", now=instant("00:10"))["held"]
        assert not notify.flush_holds(db, user, instant("10:59"))
        assert notify.flush_holds(db, user, instant("11:00"))
        notify._hold(db, uid, user["home_timezone"], None, False, int(instant("11:15").timestamp()), None)
        assert not notify.flush_holds(db, user, instant("11:15"))
        row, = db.execute("SELECT * FROM triage_items WHERE kind='notification_digest'")
        assert row["status"] == "pending" and "Sensitive" not in row["bullets_json"]
        assert notify.flush_holds(db, user, instant("16:01"))
        assert db.execute("SELECT status FROM triage_items WHERE id=?", (row["id"],)).fetchone()[0] == "dismissed"
        assert not db.execute("SELECT 1 FROM direct_notification_queue").fetchone()


def test_briefing_skips_malformed_dates_and_separates_expired_from_upcoming():
    with db_mod.get_db() as db:
        uid = add_user(db, "amy", push=False)
        for day in ("2026-02-30", "", "2026-12-10", "2026-12-11", "2027-01-10", "2027-01-11"):
            seed.add_vault_item(db, uid, "document", "机密", "Private", day)
        result = notify.build_morning_briefing(db, member(db, uid), now=instant("08:00"))
        assert "2 expiring" in result["body"]["en"] and "1 expired" in result["body"]["en"]
        assert "Private" not in result["body"]["en"]


def test_revoked_project_omitted_from_pending_count_briefing_and_digest():
    with db_mod.get_db() as db:
        uid = add_user(db, "amy", push=False)
        pid = add_trip(db, add_user(db, "ben"), uid)
        seed.add_triage(db, uid, "action", "navi", "note", "项目", "Project", pid=pid)
        db.execute("DELETE FROM project_members WHERE user_id=? AND project_id=?", (uid, pid))
        notify._hold(db, uid, "UTC", None, False, int(instant("07:00").timestamp()), None)
        assert notify._pending_count(db, uid) == 0
        assert not notify.flush_holds(db, member(db, uid), instant("09:10"))
        result = notify.build_morning_briefing(db, member(db, uid), now=instant("09:11"))
        assert "0 pending" in result["title"]["en"]


@pytest.mark.parametrize("renew", [False, True])
def test_unsubscribe_clears_private_non_trip_delivery_even_if_client_id_is_reused(renew):
    with db_mod.get_db() as db:
        uid = add_user(db, "private-client")
        user = member(db, uid)
        item = db.execute("SELECT id FROM push_subscriptions WHERE user_id=?", (uid,)).fetchone()[0]
        assert notify.dispatch_notification(db, user, "Private receipt", "Old", force=True)["dispatched"] == 1
    app.pwa_push_unsubscribe(item, ctx={"user": user})
    if renew:
        with db_mod.get_db() as db:
            db.execute("INSERT INTO push_subscriptions(user_id,endpoint,p256dh,auth,created_at,last_used_at) "
                       "VALUES (?,'orbit-direct://private-client','','',1,1)", (uid,))
            assert notify.dispatch_notification(db, user, "New receipt", "New", force=True)["dispatched"] == 1
    db_mod.init_db()
    items = app.pwa_push_pull("private-client", ctx={"user": user})["items"]
    assert [r["title"] for r in items] == (["New receipt"] if renew else [])


def test_device_badges_recheck_access_at_queue_and_pull():
    with db_mod.get_db() as db:
        uid = add_user(db, "private-client")
        user = member(db, uid)
        pid = add_trip(db, add_user(db, "ben", push=False), uid)
        seed.add_triage(db, uid, "action", "navi", "note", "共享", "Shared", pid=pid)
        seed.add_triage(db, uid, "action", "navi", "note", "个人", "Personal")
    assert app.pwa_push_test(ctx={"user": user})["sent"] == 1
    with db_mod.get_db() as db:
        db.execute("DELETE FROM project_members WHERE project_id=? AND user_id=?", (pid, uid))
    assert app.pwa_push_test(ctx={"user": user})["sent"] == 1
    with db_mod.get_db() as db:
        assert [r[0] for r in db.execute("SELECT badge FROM direct_notification_queue ORDER BY id")] == [2, 1]
    pulled = app.pwa_push_pull("private-client", ctx={"user": user})
    assert pulled["badge"] == 1
    assert [item["badge"] for item in pulled["items"]] == [1, 1]


def test_migration_only_retires_unverifiable_pending_queue_and_keeps_receipts():
    with db_mod.get_db() as db:
        uid = add_user(db, "private-client")
        db.execute("ALTER TABLE direct_notification_queue DROP COLUMN subscription_id")
        for delivered in (None, 1):
            db.execute("INSERT INTO direct_notification_queue(user_id,client_id,title,body,created_at,delivered_at) "
                       "VALUES (?,'private-client','Legacy','Receipt',unixepoch(),?)", (uid, delivered))
    db_mod.init_db()
    assert app.pwa_push_pull("private-client", ctx={"user": {"id": uid}})["items"] == []
    with db_mod.get_db() as db:
        before, delivered = db.execute("SELECT *,created_at<unixepoch()-86400 AS expired FROM direct_notification_queue ORDER BY id")
        assert before["expired"] and before["delivered_at"] is None
        assert not delivered["expired"] and delivered["delivered_at"] == 1
        assert not db.execute("PRAGMA foreign_key_check").fetchall()
        assert notify.dispatch_notification(db, member(db, uid), "After upgrade", "Receipt", force=True)["dispatched"] == 1
    db_mod.init_db()
    items = app.pwa_push_pull("private-client", ctx={"user": {"id": uid}})["items"]
    assert [r["title"] for r in items] == ["After upgrade"]
    with db_mod.get_db() as db:
        db.execute("UPDATE direct_notification_queue SET created_at=unixepoch()-172801 WHERE id=?", (before["id"],))
        notify.dispatch_notification(db, member(db, uid), "Trigger normal cleanup", "Test", force=True)
        assert not db.execute("SELECT 1 FROM direct_notification_queue WHERE id=?", (before["id"],)).fetchone()
        assert db.execute("SELECT delivered_at FROM direct_notification_queue WHERE id=?", (delivered["id"],)).fetchone()[0] == 1


def test_rebound_fallback_and_expired_provider_subscription_cannot_return_queued_content(monkeypatch):
    with db_mod.get_db() as db:
        uid = add_user(db, "amy", push=False)
        sid = db.execute("INSERT INTO push_subscriptions(user_id,endpoint,direct_client_id,p256dh,auth,created_at,last_used_at) "
                         "VALUES (?,'https://invalid.example','old-client','stub','stub',1,1)", (uid,)).lastrowid
        sub = dict(db.execute("SELECT * FROM push_subscriptions WHERE id=?", (sid,)).fetchone())
        monkeypatch.setattr(webpush, "send_web_push", lambda *args: (False, 0, "Offline test"))
        assert webpush.deliver_subscription_push(db, uid, sub, {"title": "Old"})[0]
        db.execute("UPDATE push_subscriptions SET direct_client_id='new-client' WHERE id=?", (sid,))
    assert app.pwa_push_pull("old-client", ctx={"user": {"id": uid}})["items"] == []
    with db_mod.get_db() as db:
        def gone(*args):
            db.execute("DELETE FROM push_subscriptions WHERE id=?", (sid,))
            return False, 410, "Gone"
        monkeypatch.setattr(webpush, "send_web_push", gone)
        sub = dict(db.execute("SELECT * FROM push_subscriptions WHERE id=?", (sid,)).fetchone())
        assert not webpush.deliver_subscription_push(db, uid, sub, {"title": "Discard"})[0]
        assert not db.execute("SELECT 1 FROM direct_notification_queue").fetchone()
