"""Shortcut receipts must still be authorized when a device wakes up."""
import pytest

from server import app as api, db, notify
from test_notification_handles import check, device, enqueue  # noqa: F401
from test_orbit_api import app  # noqa: F401
from test_push_ownership import DIRECT, PUSH, provider, resolve, subscribe  # noqa: F401
from test_trip_alert_changes import clock, owner, pull  # noqa: F401
from test_trip_notifications import add_trip, add_user


def ingest(client, target, trip=None):
    settings = client.get("/api/pwa/status").raise_for_status().json()
    text = "Cloud storage 订阅 68元/月 到期 2027-01-01" if target == "vault" else "Private taxi CNY 120"
    result = client.c.post(settings["ingest_endpoint"], headers={"x-orbit-ingest-token": settings["ingest_token"]},
                           json={"target": target, "trip_id": trip, "text": text})
    assert result.status_code == 201 and result.json()["kind"] == target


@pytest.mark.parametrize("change", ["remove", "viewer", "rejoin", "delete", "rotate"])
def test_trip_receipt_loses_access_before_pickup(owner, device, provider, change):
    with db.get_db() as conn:
        pid = add_trip(conn, add_user(conn, "host", push=False), device.uid)
    subscribe(owner)
    ingest(owner, "expense", pid)
    web, = provider
    assert list(web) == ["notice"]
    listed = owner.get(PUSH + "/pull", params=DIRECT, headers={"X-Orbit-Pickup": "deferred"}).json()
    direct, = listed["items"]
    assert list(direct) == ["notice"]
    with db.get_db() as conn:
        count, = conn.execute("SELECT COUNT(*) FROM direct_notification_queue WHERE user_id=?", (device.uid,)).fetchone()
        assert count == 2
        if change == "viewer":
            conn.execute("UPDATE project_members SET role='viewer' WHERE user_id=? AND project_id=?", (device.uid, pid))
        elif change == "delete":
            conn.execute("DELETE FROM projects WHERE id=?", (pid,))
        elif change != "rotate":
            conn.execute("DELETE FROM project_members WHERE user_id=? AND project_id=?", (device.uid, pid))
            if change == "rejoin":
                conn.execute("INSERT INTO project_members VALUES(?,?,'editor',1)", (pid, device.uid))
    if change == "rotate":
        owner.post("/api/pwa/ingest-token/rotate").raise_for_status()
    db.init_db()
    assert resolve(owner, direct["notice"], True, **{"X-Orbit-Client": DIRECT["client_id"]}).status_code == 404
    assert resolve(owner, web["notice"], True).status_code == 404
    assert not pull(owner)
    with db.get_db() as conn:
        assert not conn.execute("PRAGMA foreign_key_check").fetchall()


def test_revoke_only_affects_that_trips_displayed_receipts(owner, device, provider, monkeypatch):
    with db.get_db() as conn:
        pid = add_trip(conn, add_user(conn, "host", push=False), device.uid)
        own = add_trip(conn, device.uid)
    monkeypatch.setattr(api, "_parse_trip_file_or_text", lambda *a, **kw: (
        [{"kind": "activity", "day_index": 1, "title_zh": "Private visit"}], None, "",
    ))
    subscribe(owner)
    ingest(owner, "booking", pid)
    ingest(owner, "expense", own)
    ingest(owner, "task")
    receipts = pull(owner)
    assert [r["url"] for r in receipts] == ["/#trips", "/#trips", "/#work"]
    for web in provider:
        resolve(owner, web["notice"], True).raise_for_status()
    handles = [row["notice"] for row in receipts + provider]
    check(owner, handles, handles)
    with db.get_db() as conn:
        conn.execute("DELETE FROM project_members WHERE user_id=? AND project_id=?", (device.uid, pid))
    check(owner, handles, handles[1:3] + handles[4:])
    for key in (handles[0], handles[3]):
        assert resolve(owner, key).status_code == 404


@pytest.mark.parametrize("policy", ["quiet", "focus", "summary"])
def test_muted_shortcut_becomes_one_hold_without_silencing_device_test(owner, device, provider, clock, policy):
    subscribe(owner)
    ingest(owner, "task")
    with db.get_db() as conn:
        if policy == "summary":
            notify.set_policy(conn, device.uid, summary_only=True)
        elif policy == "focus":
            conn.execute("UPDATE users SET focus_dnd=1 WHERE id=?", (device.uid,))
            conn.execute("INSERT INTO focus_timers(user_id,id,resumed_ms,planned_min,elapsed_ms) VALUES(?,'f',?,15,0)",
                         (device.uid, int(clock.now.timestamp()) * 1000))
        else:
            conn.execute("UPDATE users SET quiet_hours='12:00-13:00' WHERE id=?", (device.uid,))
    owner.post(PUSH + "/test").raise_for_status()
    pending, test = provider
    assert [r["tag"] for r in pull(owner)] == ["orbit-test"]
    assert resolve(owner, pending["notice"], True).status_code == 404
    assert resolve(owner, test["notice"], True).json()["tag"] == "orbit-test"
    with db.get_db() as conn:
        holds = conn.execute("SELECT topic FROM notification_holds WHERE user_id=?", (device.uid,))
        assert [r[0] for r in holds] == ["briefing"]
        conn.execute("UPDATE users SET quiet_hours='',notify_summary=0,focus_dnd=0 WHERE id=?", (device.uid,))
    assert not pull(owner)
    assert resolve(owner, pending["notice"], True).status_code == 404


def test_muting_after_vault_pickup_withdraws_preview_without_requeuing(owner, device):
    ingest(owner, "vault")
    receipt, = pull(owner)
    assert receipt["url"] == "/#life"
    handle = receipt["notice"]
    check(owner, [handle], [handle])
    with db.get_db() as conn:
        notify.set_policy(conn, device.uid, summary_only=True)
    check(owner, [handle], [])
    assert resolve(owner, handle).status_code == 404
    with db.get_db() as conn:
        assert not conn.execute("SELECT 1 FROM notification_holds WHERE user_id=?", (device.uid,)).fetchone()


def test_legacy_unbound_shortcut_does_not_reappear(owner, device):
    enqueue(device, tag="orbit-briefing", url="/#trips", title="Legacy private receipt")
    unrelated = enqueue(device, tag="orbit-briefing", url="/#triage", title="Other receipt")
    assert [r["notice"] for r in pull(owner)] == [unrelated]
