"""Synthetic notification receipts and policy changes before device pickup."""

import pytest

from server import app, db as db_mod, notify, seed
from test_notification_io import fake_keys as fake_keys, setup_delivery
from test_notification_policy_changes import member
from test_notification_recovery import Response, add_webhook, no_external_requests as no_external_requests
from test_trip_notifications import add_trip, add_user, database as database, instant


@pytest.mark.parametrize("provider,body,status", [
    ("bark", b'{"code":200,"message":"success"}', "accepted"),
    ("bark", b'{"code":400,"message":"private"}', "failed"),
    ("bark", b'{}', "delivery_unknown"),
    ("bark", b'{"code":200,"error":"private"}', "delivery_unknown"),
    ("bark", b'{"code":200,"message":"rejected"}', "delivery_unknown"),
    ("ntfy", b'{"id":"test","event":"message","topic":"orbit"}', "accepted"),
    ("ntfy", b'{"code":40101,"error":"private"}', "failed"),
    ("ntfy", b'{"event":"keepalive","topic":"orbit"}', "delivery_unknown"),
    ("ntfy", b'{"id":"test","event":"message","topic":"other"}', "delivery_unknown"),
    ("telegram", b'{"ok":false,"error_code":400,"description":"private"}', "failed"),
    ("telegram", b'{"ok":true,"result":{"message_id":123}}', "accepted"),
    ("wecom", b'{"errcode":0}', "accepted"),
    ("wecom", b'{"errcode":0,"code":500}', "delivery_unknown"),
    ("wecom", b'{"errcode":0,"errmsg":"access denied"}', "delivery_unknown"),
    ("wecom", b'{"errcode":false}', "delivery_unknown"),
    ("wecom", b'{"errcode":9,"errcode":0}', "delivery_unknown"),
    ("wecom", b'{"errcode":0}' + b' ' * 8192 + b'{}', "delivery_unknown"),
    ("feishu", b'{"StatusCode":0}', "accepted"),
    ("feishu", b'{"StatusCode":9,"code":0}', "delivery_unknown"),
    ("feishu", b'{"code":0,"code":9}', "delivery_unknown"),
])
def test_business_receipt_controls_result_and_log(monkeypatch, provider, body, status):
    calls = []

    def reply(*args, **kwargs):
        calls.append(True)
        return Response(body)

    monkeypatch.setattr("server.notification_http.post", reply)
    with db_mod.get_db() as db:
        uid = add_user(db, "receiver", push=False)
        add_webhook(db, uid, provider)
        result = notify.dispatch_notification(db, member(db, uid), "Reminder", "Test", force=True)
        assert len(calls) == 1
        assert [r["status"] for r in result["results"]] == [status]
        assert result["dispatched"] == int(status == "accepted")
        logs = list(db.execute("SELECT status,detail FROM notification_logs ORDER BY id"))
        assert [r["status"] for r in logs] == ["attempting", status]
        assert all("private" not in r["detail"] and "synthetic.invalid" not in r["detail"] for r in logs)


def test_interrupted_briefing_never_retries_a_duplicate_channel(monkeypatch):
    with db_mod.get_db() as db:
        uid = add_user(db, "receiver", push=False)
        for provider in ("wecom", "wecom", "feishu"):
            add_webhook(db, uid, provider)
        add_webhook(db, uid, "wecom", "other")
        user = member(db, uid)
    calls = []

    def send(provider, url, *args):
        calls.append((provider, url))
        if len(calls) == 1:
            raise SystemExit("crash after submission")
        return True, "HTTP 200"

    monkeypatch.setattr(notify, "_post_webhook", send)
    with pytest.raises(SystemExit):
        notify.scheduled_briefing(user, instant("08:05"))
    db_mod.init_db()
    assert notify.scheduled_briefing(user, instant("08:06"))
    assert not notify.scheduled_briefing(user, instant("08:07"))
    assert calls == [
        ("wecom", "https://synthetic.invalid/hook"),
        ("feishu", "https://synthetic.invalid/hook"),
        ("wecom", "https://synthetic.invalid/other"),
    ]


def test_direct_queue_has_its_own_receipt_before_pickup(monkeypatch):
    monkeypatch.setattr("server.notification_http.post", lambda *a, **kw: Response(b'{"errcode":0}'))
    with db_mod.get_db() as db:
        uid = add_user(db, "receiver")
        add_webhook(db, uid, "wecom")
        result = notify.dispatch_notification(db, member(db, uid), "Reminder", "Test", force=True)
        assert [r["status"] for r in result["results"]] == ["accepted", "delivered_direct"]
        assert result["dispatched"] == 2
        assert db.execute("SELECT delivered_at FROM direct_notification_queue").fetchone()[0] is None
        assert db.execute("SELECT status FROM notification_logs WHERE provider='PWA Push' "
                          "ORDER BY id DESC LIMIT 1").fetchone()[0] == "delivered_direct"


def test_webpush_test_timeout_without_fallback_preserves_unknown_receipt(monkeypatch):
    calls = []

    def timeout(*args, **kwargs):
        calls.append(True)
        raise TimeoutError("private gateway detail")

    monkeypatch.setattr("server.notification_http.post", timeout)
    with db_mod.get_db() as db:
        user = setup_delivery(db, push=True)
        db.execute("UPDATE push_subscriptions SET direct_client_id=''")
    result = app.pwa_push_test({"user": user})
    assert len(calls) == 1 and result["sent"] == 0
    with db_mod.get_db() as db:
        receipt, = db.execute("SELECT status,detail FROM notification_logs")
        assert receipt["status"] == "delivery_unknown"
        assert "private" not in receipt["detail"]


@pytest.mark.parametrize("change", ["revoke", "quiet", "focus", "summary"])
def test_scheduled_briefing_checks_current_access_and_policy_at_pickup(monkeypatch, change):
    now = instant("08:01")
    monkeypatch.setattr(notify.time, "time", lambda: now.timestamp())
    with db_mod.get_db() as db:
        uid = add_user(db, "receiver")
        project = add_trip(db, add_user(db, "owner", push=False), uid)
        seed.add_triage(db, uid, "action", "navi", "note", "测试", "Test", pid=project)
        user = member(db, uid)
    assert notify.scheduled_briefing(user, now)
    now = instant("08:02")
    with db_mod.get_db() as db:
        assert "1 pending approvals" in db.execute("SELECT title FROM direct_notification_queue").fetchone()[0]
        if change == "revoke":
            db.execute("DELETE FROM project_members WHERE project_id=? AND user_id=?", (project, uid))
        elif change == "quiet":
            db.execute("UPDATE users SET quiet_hours='08:01-09:00' WHERE id=?", (uid,))
        elif change == "focus":
            seed.add_block(db, uid, "2026-12-11", "08:00", "09:00", "专注", "Focus", "human", "focus")
        else:
            notify.set_policy(db, uid, summary_only=True)
    db_mod.init_db()
    result = app.pwa_push_pull("receiver", ctx={"user": user})
    if change == "revoke":
        item, = result["items"]
        assert item["badge"] == result["badge"] == 0
        assert "0 pending approvals" in item["title"]
    else:
        assert result["items"] == []
    assert not app.pwa_push_pull("receiver", ctx={"user": user})["items"]
    with db_mod.get_db() as db:
        assert db.execute("SELECT count(*) FROM notification_holds").fetchone()[0] == int(change != "revoke")
