"""Local Google Calendar detail sync. No provider traffic or real accounts."""
import json
from concurrent.futures import ThreadPoolExecutor
from threading import Event

import pytest

from server import google_link as gl, google_workspace as gw
from server.db import get_db
from test_google_workspace import client, oauth_devices  # noqa: F401


FORM = {"day": "2026-03-29", "zone": "UTC", "details": True}
MEETING = {"id": "event-1", "summary": "Tomorrow in London",
           "start": {"dateTime": "2026-03-29T23:10:00Z"}, "end": {"dateTime": "2026-03-29T23:40:00Z"}}
CANCELLED = {"id": "event-1", "status": "cancelled"}


def grant(d, expiry=None):
    ctx = {"user": d.get("/api/me").json()["user"], "csrf": d.headers["X-Orbit-CSRF"]}
    with get_db() as db:
        gl.save(db, ctx, "events", {"sub": "fixture", "email": "fixture@example.invalid"},
                {"access_token": "fixture", "refresh_token": "test", "expiry": expiry or gl.now() + 7200},
                0, False)


def provider(monkeypatch, reply):
    def respond(method, url, params, **kw):
        assert method == "GET" and url == gw.CAL + "/calendars/primary/events"
        return json.dumps(reply(dict(params))).encode()
    monkeypatch.setattr(gl, "request", respond)


def query(device, **fields):
    return device.post("/api/google/day", json={**FORM, **fields})


def snapshots():
    with get_db() as db:
        return [gl.unseal(r[0], False) for r in db.execute("SELECT value FROM google_cache WHERE name LIKE 'events/%'")]


def test_identical_midnights_do_not_share_sync_tokens_on_dst_change(oauth_devices, monkeypatch):
    reader, other = oauth_devices
    grant(reader)
    calls = []

    def reply(params):
        calls.append(params)
        if params.get("syncToken"):
            return {"items": [], "nextSyncToken": "next"}
        return {"items": [MEETING] if params["timeZone"] == "UTC" else [], "nextSyncToken": params["timeZone"]}

    provider(monkeypatch, reply)
    first = query(reader).raise_for_status().json()["events"]
    assert first[0]["title"] == MEETING["summary"]
    # Both zones start at UTC midnight, but London ends an hour earlier.
    assert query(other, zone="Europe/London").raise_for_status().json()["events"] == []
    assert calls[1]["timeMax"] == "2026-03-30T00:00:00+01:00"
    assert query(reader).raise_for_status().json()["events"] == first
    assert calls[2]["syncToken"] == "UTC"
    assert len(snapshots()) == 2


@pytest.mark.parametrize("change", ["cancel", "failed", "private", "pause", "reconnect", "expire"])
def test_two_devices_only_latest_successful_detail_read_can_publish(oauth_devices, monkeypatch, change):
    reader, manager = oauth_devices
    at = gl.now()
    monkeypatch.setattr(gl, "now", lambda: at)
    grant(reader)
    entered, release = Event(), Event()

    def reply(params):
        if not entered.is_set():
            entered.set()
            assert release.wait(5)
            return {"items": [MEETING], "nextSyncToken": "older"}
        if change == "failed":
            raise gl.HTTPException(502, "google_unavailable")
        return {"items": [CANCELLED], "nextSyncToken": "newer"}

    provider(monkeypatch, reply)
    with ThreadPoolExecutor(max_workers=1) as pool:
        pending = pool.submit(query, reader)
        try:
            assert entered.wait(5)
            if change == "pause":
                for action in ("pause", "resume"):
                    manager.post("/api/google/manage", json={"action": action, "kind": "events"}).raise_for_status()
            elif change == "reconnect":
                grant(manager)
            elif change == "expire":
                at += 1801
            elif change == "failed":
                assert query(manager).status_code == 502
            else:
                assert query(manager, private_preview=change == "private").raise_for_status().json()["events"] == []
        finally:
            release.set()
        late = pending.result(timeout=5)

    if change in ("pause", "reconnect", "expire"):
        assert late.status_code == (409 if change == "expire" else 403)
        assert not snapshots()
        return
    snapshot, = snapshots()
    if change == "cancel":
        assert late.raise_for_status().json()["events"] == []
        assert not snapshot["items"] and snapshot["sync"] == "newer"
    else:
        assert late.raise_for_status().json()["events"][0]["title"] == MEETING["summary"]
        assert snapshot["sync"] == "older"


def test_late_refresh_cannot_undo_newer_cancellation(oauth_devices, monkeypatch):
    reader, manager = oauth_devices
    grant(reader, gl.now() + 10)
    entered, release = Event(), Event()
    calls = []

    def exchange(**fields):
        if not entered.is_set():
            entered.set()
            assert release.wait(5)
        return {"access_token": "fresh", "scope": gl.SCOPE + gl.SCOPES["events"], "expiry": gl.now() + 3600}

    def reply(params):
        calls.append(params)
        return {"items": [CANCELLED] if len(calls) == 1 else [MEETING], "nextSyncToken": str(len(calls))}

    monkeypatch.setattr(gl, "exchange", exchange)
    provider(monkeypatch, reply)
    with ThreadPoolExecutor(max_workers=1) as pool:
        pending = pool.submit(query, reader)
        try:
            assert entered.wait(5)
            assert query(manager).raise_for_status().json()["events"] == []
        finally:
            release.set()
        assert pending.result(timeout=5).raise_for_status().json()["events"] == []
    assert snapshots()[0]["sync"] == "1"


def test_missing_cursor_starts_a_clean_full_snapshot(oauth_devices, monkeypatch):
    reader, _ = oauth_devices
    grant(reader)
    replies = iter([{"items": [MEETING]}, {"items": [], "nextSyncToken": "fresh"}])
    provider(monkeypatch, lambda params: next(replies))
    assert query(reader).raise_for_status().json()["events"]
    assert not query(reader).raise_for_status().json()["events"]
    assert snapshots()[0]["sync"] == "fresh"


def test_preview_and_failed_page_preserve_original_cache_and_expiry(oauth_devices, monkeypatch):
    reader, _ = oauth_devices
    at = gl.now()
    monkeypatch.setattr(gl, "now", lambda: at)
    grant(reader)
    calls = []

    def reply(params):
        calls.append(params)
        if "pageToken" in params:
            raise gl.HTTPException(502, "google_unavailable")
        if "syncToken" in params:
            return {"items": [CANCELLED], "nextPageToken": "other"}
        return {"items": [MEETING], "nextSyncToken": "first"}

    provider(monkeypatch, reply)
    query(reader).raise_for_status()
    original = snapshots()
    at += 1000
    query(reader, private_preview=True).raise_for_status()
    assert "syncToken" not in calls[-1]
    assert query(reader).status_code == 502
    assert snapshots() == original
    at += 801
    query(reader).raise_for_status()
    assert "syncToken" not in calls[-1]
