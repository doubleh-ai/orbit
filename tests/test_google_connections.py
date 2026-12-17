"""Google connection lifecycle using only the isolated test database and synthetic provider replies."""
from contextlib import contextmanager
import json

import httpx
import pytest

import test_google_workspace as workspace
from server import google_link as gl
from server import google_workspace as gw
from server.db import get_db

client = workspace.client
oauth_devices = workspace.oauth_devices
DAY = {"day": "2030-04-02", "zone": "Asia/Tokyo"}


@pytest.mark.parametrize("origin", [
    "http://127.0.0.1", "http://localhost:8098", "https://localhost", "null", "https://[bad",
])
def test_oauth_wrong_origin_cannot_replace_a_pending_callback(oauth_devices, origin):
    device, _ = oauth_devices
    pending = workspace.oauth_form(device, "mail")
    result = device.post("/api/google/begin", json={"kind": "mail"}, headers={"Origin": origin})
    assert result.status_code == 409 and result.json()["detail"] == "google_origin"
    with get_db() as db:
        assert [r[0] for r in db.execute("SELECT state FROM google_state")] == [gl.digest(pending["state"])]


def test_oauth_return_section_is_bound_to_one_time_state(oauth_devices, monkeypatch):
    from urllib.parse import parse_qs, urlsplit

    device, _ = oauth_devices
    response = device.post("/api/google/begin", json={"kind": "mail"}, headers={"Origin": "http://localhost:80"})
    state = parse_qs(urlsplit(response.raise_for_status().json()["url"]).query)["state"][0]
    assert state.startswith("mail.")
    monkeypatch.setattr(gl, "request", lambda *a, **kw: pytest.fail("unexpected Google request"))
    for value in ("files." + state.split(".", 1)[1], state.split(".", 1)[1]):
        assert device.post("/api/google/finish", json={"state": value, "code": "example"}).status_code == 403
    assert device.post("/api/google/finish", json={"state": state, "code": ""}).status_code == 403
    assert device.post("/api/google/finish", json={"state": state, "code": "example"}).status_code == 403
    assert device.get("/api/google/status").json()["grants"] == []


@pytest.mark.parametrize("case, expected", [
    ("cancel", "google_code"), ("expired_code", "google_code"), ("identity_only", "google_scope"),
    ("wrong_scope", "google_scope"), ("unverified", "google_identity"), ("string_false", "google_identity"),
    ("network", "google_unavailable"),
])
def test_oauth_finish_failure_explains_recovery_and_drops_claim(oauth_devices, monkeypatch, case, expected):
    device, _ = oauth_devices
    form = workspace.oauth_form(device, "mail")
    if case == "cancel":
        form["code"] = ""

    @contextmanager
    def provider(method, url, **kwargs):
        assert case != "cancel"
        if url == gl.TOKEN:
            if case == "expired_code":
                yield httpx.Response(400, json={"error": "invalid_grant", "error_description": "synthetic detail"})
                return
            if case == "network":
                raise httpx.ReadTimeout("synthetic detail")
            scope = {"identity_only": "openid email", "wrong_scope": gl.SCOPE + gl.SCOPES["busy"]}.get(
                case, gl.SCOPE + gl.SCOPES["mail"])
            yield httpx.Response(200, json={"access_token": "fixture", "scope": scope})
            return
        assert url == gl.USER and expected == "google_identity"
        yield httpx.Response(200, json={"sub": "fixture", "email": "fixture@example.invalid",
                                        "email_verified": False if case == "unverified" else "false"})

    monkeypatch.setattr(gl.httpx, "stream", provider)
    reply = device.post("/api/google/finish", json=form)
    assert reply.status_code == (502 if case == "network" else 403)
    assert reply.json() == {"detail": expected}
    assert device.post("/api/google/finish", json=form).json() == {"detail": "google_state"}
    with get_db() as db:
        assert not db.execute("SELECT 1 FROM google_state").fetchone()
        assert not db.execute("SELECT 1 FROM google_grants").fetchone()


def test_failed_exchange_preserves_a_newer_pending_authorization(oauth_devices, monkeypatch):
    old, new = oauth_devices
    pending = workspace.oauth_form(old, "mail")
    replacement = {}

    def replace(method, url, **kwargs):
        assert url == gl.TOKEN
        replacement.update(workspace.oauth_form(new, "mail"))
        return b'{"access_token":"fixture","scope":"openid email"}'

    monkeypatch.setattr(gl, "request", replace)
    assert old.post("/api/google/finish", json=pending).json() == {"detail": "google_scope"}
    with get_db() as db:
        assert [r[0] for r in db.execute("SELECT state FROM google_state")] == [gl.digest(replacement["state"])]


def test_oauth_callback_needs_no_script_download_or_embedded_code(client):
    import re

    seen = set()
    for _ in range(2):
        response = client.get("/api/google/callback?code=synthetic-only&state=opaque-only")
        assert response.headers["referrer-policy"] == "no-referrer"
        assert response.headers["cache-control"] == "no-store"
        assert "synthetic-only" not in response.text and "opaque-only" not in response.text
        nonce = re.search(r'<script nonce="([^"]+)">', response.text)[1]
        policy = response.headers["content-security-policy"]
        assert f"script-src 'nonce-{nonce}'" in policy and "frame-ancestors 'none'" in policy
        assert "<script src" not in response.text and response.text.index("history.replaceState") < response.text.index("fetch(")
        assert 'href="/#agents' in response.text
        seen.add(nonce)
    assert len(seen) == 2


def setup_grant(client, kind, *, expired=False):
    user = client.get("/api/me").json()["user"]
    ctx = {"user": user, "csrf": client.headers["X-Orbit-CSRF"]}
    with get_db() as db:
        gl.save(db, ctx, kind, {"sub": "demo-owner", "email": "alex@example.invalid"}, {
            "access_token": "synthetic-bearer", "refresh_token": "synthetic-refresh",
            "scope": gl.SCOPE + gl.SCOPES[kind], "expiry": gl.now() + (0 if expired else 3600),
        }, 0, False)
        grant = gl.checked(db, ctx, kind)
        gl.put(db, grant, "window", {"intervals": [[10, 30]], "start": 0, "end": 90})
        return user["id"]


def test_expired_refresh_closes_only_that_purpose_and_never_returns_cached_busy(oauth_devices, monkeypatch):
    device, _ = oauth_devices
    setup_grant(device, "calendar")
    uid = setup_grant(device, "busy", expired=True)

    @contextmanager
    def rejected(method, url, **kwargs):
        assert method == "POST" and url == gl.TOKEN
        yield httpx.Response(400, json={"error": "invalid_grant", "error_description": "private synthetic detail"})

    monkeypatch.setattr(gl.httpx, "stream", rejected)
    response = device.post("/api/google/day", json=DAY)
    assert response.status_code == 403 and response.json() == {"detail": "google_reconnect"}
    assert [g["kind"] for g in device.get("/api/google/status").json()["grants"]] == ["calendar"]
    with get_db() as db:
        assert gl.busy_window(db, uid) is None
    assert device.post("/api/google/day", json=DAY).json() == {"detail": "google_inactive"}


@pytest.mark.parametrize("code,expected", [(401, "google_reconnect"), (403, "google_denied"),
                                            (429, "google_limited"), (503, "google_unavailable")])
def test_only_an_auth_failure_invalidates_the_grant(oauth_devices, monkeypatch, code, expected):
    device, _ = oauth_devices
    uid = setup_grant(device, "busy")

    @contextmanager
    def failure(method, url, **kwargs):
        assert url == gw.CAL + "/freeBusy"
        yield httpx.Response(code, json={"error": {"message": "private"}})

    monkeypatch.setattr(gl.httpx, "stream", failure)
    assert device.post("/api/google/day", json=DAY).json() == {"detail": expected}
    with get_db() as db:
        assert bool(gl.busy_window(db, uid)) is (code != 401)


def test_stale_auth_error_does_not_remove_replacement(oauth_devices, monkeypatch):
    device, _ = oauth_devices
    uid = setup_grant(device, "busy")

    def reconnect(*args, **kwargs):
        setup_grant(device, "busy")
        raise gl.HTTPException(403, "google_reconnect")

    monkeypatch.setattr(gl, "request", reconnect)
    assert device.post("/api/google/day", json=DAY).status_code == 403
    with get_db() as db:
        assert gl.busy_window(db, uid)


def test_disconnect_cannot_apply_to_a_different_set_of_permissions(client):
    workspace.connect(client, "files", lifetime="ongoing")
    def version():
        return client.get("/api/google/status").json()["access_revision"]
    first = version()
    client.post("/api/google/file", json={"file_id": "sample-sheet", "area": "B2"}).raise_for_status()
    assert version() == first  # last_used does not change consent
    workspace.connect(client, "mail")
    stale = {"action": "disconnect", "revision": first}
    assert client.post("/api/google/manage", json=stale).status_code == 409
    assert client.post("/api/google/begin", json={
        "demo": True, "kind": "files", "access_revision": first}).status_code == 409
    assert len(client.get("/api/google/status").json()["grants"]) == 2
    second = version()
    assert second != first
    client.post("/api/google/manage", json={"action": "pause", "kind": "files"}).raise_for_status()
    paused = version()
    assert paused != second
    client.post("/api/google/manage", json={"action": "resume", "kind": "files"}).raise_for_status()
    assert version() != paused
    client.post("/api/google/manage", json={"action": "disconnect", "revision": version()}).raise_for_status()
    assert not client.get("/api/google/status").json()["grants"]


def test_disconnect_includes_session_only_grants_without_listing_them(client):
    from fastapi.testclient import TestClient
    workspace.connect(client, "files", lifetime="ongoing")
    with TestClient(client.app, base_url="http://localhost") as other:
        other.headers["X-Orbit-CSRF"] = other.post("/api/auth/demo").json()["csrf"]
        old = other.get("/api/google/status").json()["access_revision"]
        workspace.connect(client, "mail")
        status = other.get("/api/google/status").json()
        assert [g["kind"] for g in status["grants"]] == ["files"]
        assert "mail" not in str(status["grants"])
        assert old != status["access_revision"]
        assert other.post("/api/google/manage", json={"action": "disconnect", "revision": old}).status_code == 409
        assert len(client.get("/api/google/status").json()["grants"]) == 2


def test_manage_only_visible_current_permission(client):
    from fastapi.testclient import TestClient
    workspace.connect(client, "busy")
    with TestClient(client.app, base_url="http://localhost") as other:
        other.headers["X-Orbit-CSRF"] = other.post("/api/auth/demo").json()["csrf"]
        assert other.get("/api/google/status").json()["grants"] == []
        for action in ("pause", "remove", "resume"):
            denied = other.post("/api/google/manage", json={"kind": "busy", "action": action})
            assert denied.status_code == 403
    grants = client.get("/api/google/status").json()["grants"]
    assert grants[0]["session"] and not grants[0]["paused"]
    stale = {"kind": "busy", "action": "remove", "revision": grants[0]["revision"]}
    workspace.connect(client, "busy", lifetime="ongoing")
    assert client.post("/api/google/manage", json=stale).status_code == 409
    current = client.get("/api/google/status").json()["grants"][0]
    assert not current["session"] and current["revision"] != stale["revision"]
    client.post("/api/google/day", json=DAY).raise_for_status()


def test_read_receipt_never_refreshes_provider_token_or_bypasses_pause(oauth_devices, monkeypatch):
    device, _ = oauth_devices
    setup_grant(device, "calendar", expired=True)
    ticket = "f" * 32
    with get_db() as db:
        grant = db.execute("SELECT * FROM google_grants WHERE kind='calendar'").fetchone()
        gl.put(db, grant, "confirm/" + ticket, {"status": "done", "id": ticket})
    monkeypatch.setattr(gl, "request", lambda *a, **kw: pytest.fail("unexpected provider call"))
    url = "/api/google/receipt/calendar/" + ticket
    assert device.get(url).json() == {"status": "done", "id": ticket}
    device.post("/api/google/manage", json={"kind": "calendar", "action": "pause"}).raise_for_status()
    assert device.get(url).status_code == 403


@pytest.mark.parametrize("kind", ["calendar", "files"])
@pytest.mark.parametrize("matches", [False, True])
def test_writes_require_the_matching_provider_result_and_never_replay(oauth_devices, monkeypatch, kind, matches):
    device, _ = oauth_devices
    setup_grant(device, kind)
    mutations, calendar_reads = [], []

    def provider(method, url, **kwargs):
        if url == gw.CAL + "/calendars":
            return b'{"id":"private-calendar"}'
        if url == gw.CAL + "/calendars/private-calendar/events":
            assert method == "POST" and kwargs["params"]["sendUpdates"] == "none"
            mutations.append(method)
            return json.dumps({"id": kwargs["json"]["id"] if matches else "different-event"}).encode()
        if url.startswith(gw.CAL + "/calendars/private-calendar/events/"):
            # A matching ID alone cannot confirm the contents or privacy of the event.
            assert method == "GET" and matches and mutations == ["POST"]
            assert url == gw.CAL + "/calendars/private-calendar/events/" + ticket
            calendar_reads.append(ticket)
            return json.dumps({"id": ticket, "status": "confirmed", "visibility": "private", "summary": "Trip",
                               "start": {"dateTime": "2030-04-02T01:00:00Z"},
                               "end": {"dateTime": "2030-04-02T01:30:00Z"}}).encode()
        if url == gw.DRIVE + "private-sheet":
            return json.dumps({"id": "private-sheet", "mimeType": "application/vnd.google-apps.spreadsheet",
                               "name": "Travel", "version": "2" if mutations else "1", "shared": False,
                               "ownedByMe": True, "capabilities": {"canEdit": True}}).encode()
        assert url in (gw.SHEETS + "private-sheet/values/B2", gw.SHEETS + "private-sheet/values/Sheet1%21B2")
        if method == "PUT":
            mutations.append(method)
            assert url.endswith("/Sheet1%21B2")
            assert kwargs["json"] == {"values": [["2100"]]}
            return b'{"spreadsheetId":"private-sheet","updatedRange":"Sheet1!B2","updatedCells":1}'
        value = "2100" if mutations and matches else "1300"
        return json.dumps({"range": "Sheet1!B2", "values": [[value]]}).encode()

    monkeypatch.setattr(gl, "request", provider)
    if kind == "calendar":
        preview = device.post("/api/google/event", json={
            "title": "Trip", "start": "2030-04-02T01:00:00Z", "end": "2030-04-02T01:30:00Z",
        })
    else:
        cell = {"file_id": "private-sheet", "area": "B2"}
        sheet = device.post("/api/google/file", json=cell).json()
        preview = device.post("/api/google/cell", json={
            **cell, "old": sheet["rows"][0][0], "value": "2100", "version": sheet["version"],
        })
    ticket = preview.raise_for_status().json()["ticket"]
    payload = {"kind": kind, "ticket": ticket, "confirm": True}
    assert device.get(f"/api/google/receipt/{kind}/{ticket}").json() == {"status": "ready"}
    assert not mutations
    response = device.post("/api/google/confirm", json=payload)
    assert response.status_code == (200 if matches else 502)
    stored = device.get(f"/api/google/receipt/{kind}/{ticket}").json()
    assert stored["status"] == ("done" if matches else "unknown")
    assert device.post("/api/google/confirm", json=payload).json() == stored
    assert len(mutations) == 1
    assert calendar_reads == ([ticket] if kind == "calendar" and matches else [])


def test_disconnect_discards_all_local_rights_if_remote_revoke_is_unavailable(oauth_devices, monkeypatch):
    device, _ = oauth_devices
    setup_grant(device, "busy")
    setup_grant(device, "mail")
    calls = []

    def offline(method, url, **kwargs):
        calls.append((method, url))
        raise gl.HTTPException(502, "google_unavailable")

    monkeypatch.setattr(gl, "request", offline)
    assert device.post("/api/google/manage", json={"action": "disconnect"}).json() == {"manual": True}
    assert calls == [("POST", gl.REVOKE)]
    assert device.get("/api/google/status").json()["grants"] == []
    assert device.post("/api/google/day", json=DAY).status_code == 403
    assert device.post("/api/google/mail", json={}).status_code == 403
    with get_db() as db:
        assert db.execute("SELECT COUNT(*) FROM google_cache").fetchone()[0] == 0
