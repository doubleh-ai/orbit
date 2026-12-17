"""Test submission boundaries without connecting to an external service."""
import io
import sqlite3
import urllib.request
from datetime import datetime
from email.message import Message
from urllib.response import addinfourl
from zoneinfo import ZoneInfo

import pytest

from server import db, notify, trip_notifications
from test_notification_io import fake_keys, setup_delivery  # noqa: F401
from test_trip_notifications import add_leg, add_trip, add_user, database, instant  # noqa: F401


@pytest.mark.parametrize("push", [False, True])
@pytest.mark.parametrize("status", [301, 302, 303, 307, 308])
def test_redirect_never_follows_or_resubmits(monkeypatch, push, status):
    requests = []

    def reply(handler, request):
        requests.append(request.get_method())
        if len(requests) > 1:
            pytest.fail("Unexpected redirection or retry")
        headers = Message()
        headers.add_header("Location", "https://other.invalid/private")
        response = addinfourl(io.BytesIO(b""), headers, request.full_url, status)
        response.msg = "Redirect"
        return response

    monkeypatch.setattr(urllib.request.HTTPSHandler, "https_open", reply)
    with db.get_db() as conn:
        user = setup_delivery(conn, push=push)
    notify.scheduled_briefing(user, instant("08:01"))
    with db.get_db() as conn:
        receipts = [tuple(r) for r in conn.execute("SELECT status,detail FROM notification_logs ORDER BY id")]
        assert receipts == [("attempting", ""), ("failed", f"HTTP {status}")]
        assert not conn.execute("SELECT 1 FROM direct_notification_queue").fetchone()
    assert requests == ["POST"]


@pytest.mark.parametrize("kind", ["morning", "trip"])
@pytest.mark.parametrize("failure", ["before", "after"])
def test_local_queue_rolls_back_with_claim_and_resumes_once(monkeypatch, kind, failure):
    now = instant("09:00")
    monkeypatch.setattr(notify.time, "time", lambda: now.timestamp())
    with db.get_db() as conn:
        uid = add_user(conn, "recipient")
        user = dict(conn.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone())
        if kind == "trip":
            pid = add_trip(conn, uid)
            add_leg(conn, pid, "Flight AB123", "09:00", "10:00", zones=("UTC", "UTC"))
        conn.execute(f"CREATE TRIGGER interrupt {failure} INSERT ON direct_notification_queue "
                     "BEGIN SELECT RAISE(ABORT, 'interrupted local write'); END")

    def run():
        if kind == "morning":
            return notify.scheduled_briefing(user, now)
        return trip_notifications.deliver_due(uid, now)

    if kind == "morning":
        with pytest.raises(sqlite3.IntegrityError, match="interrupted local write"):
            run()
    else:
        assert not run()
    with db.get_db() as conn:
        assert not conn.execute("SELECT 1 FROM direct_notification_queue").fetchone()
        assert not conn.execute("SELECT 1 FROM notification_logs").fetchone()
        conn.execute("DROP TRIGGER interrupt")
    db.init_db()
    now = instant("09:01")
    assert run() and not run()
    with db.get_db() as conn:
        assert conn.execute("SELECT count(*) FROM direct_notification_queue").fetchone()[0] == 1
        assert [r[0] for r in conn.execute("SELECT status FROM notification_logs ORDER BY id")] == [
            "attempting", "delivered_direct",
        ]


@pytest.mark.parametrize("zone,day,delay,status", [
    ("UTC", "2026-12-11", 3, "expired"),
    ("America/New_York", "2026-03-08", 1, "delivered_direct"),
    ("America/New_York", "2026-11-01", 2, "expired"),
])
def test_copy_generation_consumes_the_original_briefing_window(monkeypatch, zone, day, delay, status):
    start = datetime.fromisoformat(day + "T10:30:58").replace(tzinfo=ZoneInfo(zone))
    elapsed = 0
    copy = notify.morning_copy

    def slow_copy(*args):
        nonlocal elapsed
        result = copy(*args)
        elapsed += delay
        return result

    monkeypatch.setattr(notify.time, "monotonic", lambda: elapsed)
    monkeypatch.setattr(notify.time, "time", lambda: start.timestamp() + elapsed)
    monkeypatch.setattr(notify, "morning_copy", slow_copy)
    with db.get_db() as conn:
        uid = add_user(conn, "recipient", home=zone)
        user = dict(conn.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone())
    notify.scheduled_briefing(user, start)
    with db.get_db() as conn:
        assert conn.execute("SELECT status FROM notification_logs ORDER BY id DESC LIMIT 1").fetchone()[0] == status
        # Direct pickup uses an inclusive 24-hour window.
        deadlines = [r[0] for r in conn.execute("SELECT created_at + 86401 FROM direct_notification_queue")]
        assert deadlines == ([] if status == "expired" else [start.timestamp() + 2])
