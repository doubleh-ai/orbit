"""No provider traffic. Exercise the real Orbit session and CSRF dependencies."""
import json
from contextlib import contextmanager
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from urllib.parse import parse_qs, urlsplit

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from server import google_link as gl
from server import google_workspace as gw
from server.db import get_db


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("ORBIT_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("ORBIT_DEMO", "1")
    monkeypatch.setenv("ORBIT_HEARTBEAT_SEC", "0")
    from server.app import app
    with TestClient(app, base_url="http://localhost") as c:
        token = c.post("/api/auth/demo").json()["csrf"]
        c.headers["X-Orbit-CSRF"] = token
        yield c


def connect(c, kind, **extra):
    r = c.post("/api/google/begin", json={"kind": kind, "demo": True, **extra})
    assert r.status_code == 200, r.text


@contextmanager
def as_request(client):
    from server import config
    from server.security import token_hash
    bound = gl.request_session.set(token_hash(client.cookies.get(config.SESSION_COOKIE)))
    try:
        yield
    finally:
        gl.request_session.reset(bound)


def test_scope_and_privacy(client):
    c = client
    assert c.get("/api/google/status").json()["grants"] == []
    assert c.post("/api/google/begin", headers={"X-Orbit-CSRF": "bad"}, json={"kind": "files"}).status_code == 403
    assert c.post("/api/google/begin", json={"kind": "busy", "demo": True, "lifetime": "trip",
                                           "trip_id": 912345}).status_code == 422
    assert c.post("/api/google/begin", headers={"X-Orbit-Temporary": "1"}, json={
        "kind": "busy", "demo": True, "lifetime": "ongoing"}).status_code == 403
    connect(c, "busy")
    day = {"day": "2030-04-02", "zone": "Asia/Tokyo"}
    assert c.post("/api/google/day", json={**day, "details": True}).status_code == 403
    data = c.post("/api/google/day", json=day).json()
    a, b = data["intervals"][0]
    assert b - a == 1800 and "title" not in str(data)
    uid = c.get("/api/me").json()["user"]["id"]
    with get_db() as db, as_request(c):
        assert gl.cached_busy(db, uid, a - 20, a) is False
        assert gl.cached_busy(db, uid, a, b) is True
        assert gl.cached_busy(db, uid, 10, 15) is None
        assert gl.cached_busy(db, uid + 1, a, b) is None
    c.post("/api/google/manage", json={"action": "pause", "kind": "busy"}).raise_for_status()
    assert c.post("/api/google/day", json=day).status_code == 403
    c.post("/api/google/manage", json={"action": "resume", "kind": "busy"}).raise_for_status()
    with get_db() as db, as_request(c):
        assert gl.cached_busy(db, uid, a, b) is None
    assert c.post("/api/google/day", json=day).status_code == 200
    c.post("/api/google/manage", json={"action": "disconnect"}).raise_for_status()
    assert c.get("/api/google/status").json()["grants"] == []
    with get_db() as db:
        assert not db.execute("SELECT 1 FROM google_cache").fetchall()


def test_docs_sheets_and_selected_mail(client):
    c = client
    connect(c, "files")
    assert c.post("/api/google/file", json={"file_id": "../bad"}).status_code == 422
    assert c.post("/api/google/file", json={"file_id": "sample-doc"}).json()["text"].startswith("Kyoto")
    cell = {"area": "B2", "file_id": "sample-sheet"}
    data = c.post("/api/google/file", json=cell).json()
    assert data["rows"] == [["1300"]]
    preview = {**cell, "version": data["version"], "old": "1300", "value": "1000"}
    one = c.post("/api/google/cell", json=preview).json()["ticket"]
    stale = c.post("/api/google/cell", json=preview).json()["ticket"]
    assert c.post("/api/google/file", json=cell).json()["rows"] == [["1300"]]
    form = {"kind": "files", "ticket": one, "confirm": True}
    r = c.post("/api/google/confirm", json=form).json()
    assert r["status"] == "done"
    assert c.post("/api/google/confirm", json=form).json() == r
    assert c.post("/api/google/confirm", json={**form, "ticket": stale}).status_code == 409
    assert c.post("/api/google/file", json=cell).json()["rows"] == [["1000"]]
    assert c.post("/api/google/mail", json={}).status_code == 403
    connect(c, "mail")
    assert c.post("/api/google/mail", json={"message": "sample"}).status_code == 403
    matches = c.post("/api/google/mail", json={}).json()["matches"]
    mid = next(row["id"] for row in matches if "QA812" in row["subject"])
    assert "QA812" in c.post("/api/google/mail", json={"message": mid}).json()["text"]


def test_default_mail_links_to_seeded_flight_and_missed_rail_transfer(client):
    c = client
    connect(c, "mail")
    trip = c.get("/api/state").json()["trip_items"]
    flight, = [i for i in trip if i["badge"] == "NH960" and i["kind"] == "transit"]
    train, = [i for i in trip if i["project_id"] == flight["project_id"] and i.get("transport_mode") == "rail"]
    assert flight["date"] == train["date"] and flight["dest_tz"] == train["origin_tz"] == "Asia/Tokyo"
    options = c.post("/api/google/mail", json={"view": "kyoto-default-view"}).raise_for_status().json()["matches"]
    assert options[0]["subject"].startswith(flight["badge"]) and "text" not in options[0]
    result = c.post("/api/google/mail", json={"message": options[0]["id"]}).raise_for_status().json()
    assert f"{flight['end']} → 14:20" in result["text"] and flight["end"] < train["start"] < "14:20"
    assert c.get("/api/state").json()["trip_items"] == trip


def test_event_ticket(client):
    connect(client, "calendar")
    event = {"title": "Bus to hotel", "start": "2030-04-02T18:30:00+09:00", "end": "2030-04-02T19:15:00+09:00"}
    ticket = client.post("/api/google/event", json=event).json()["ticket"]
    op = {"kind": "calendar", "ticket": ticket}
    assert client.post("/api/google/confirm", json={**op, "confirm": False}).status_code == 422
    receipt = client.post("/api/google/confirm", json={**op, "confirm": True}).json()
    assert receipt == {"id": ticket, "status": "done"}
    assert client.get("/api/google/receipt/calendar/" + ticket).json() == receipt
    assert client.post("/api/google/confirm", json={**op, "confirm": True}).json() == receipt
    client.post("/api/google/manage", json={"kind": "calendar", "action": "remove"}).raise_for_status()
    assert client.get("/api/google/receipt/calendar/" + ticket).status_code == 403


def test_oauth_binding_refresh_encryption_and_sync(client, monkeypatch):
    for k, v in {"CLIENT_ID": "test", "CLIENT_SECRET": "test", "TOKEN_KEY": Fernet.generate_key().decode(),
                 "REDIRECT_URI": "http://127.0.0.1:8098/api/google/callback"}.items():
        monkeypatch.setenv("ORBIT_GOOGLE_" + k, v)
    monkeypatch.setenv("ORBIT_DEMO", "0")
    c = client
    calls = []

    def remote(method, url, **kw):
        calls.append((url, kw))
        if url == gl.TOKEN:
            assert "code_verifier" in kw["data"] or kw["data"]["refresh_token"] == "secret-refresh"
            return json.dumps({"access_token": "private-bearer", "expires_in": 12, "refresh_token": "secret-refresh",
                               "scope": gl.SCOPE + "calendar.events.readonly"}).encode()
        if url == gl.USER:
            return b'{"sub":"case123","email":"one@example.org","email_verified":true}'
        if url == gl.REVOKE:
            return b""
        assert url == gw.CAL + "/calendars/primary/events"
        if kw["params"].get("syncToken"):
            assert "timeMin" not in kw["params"]
            raise gl.HTTPException(410, "google_changed")
        return b'{"items":[{"id":"1","summary":"Busy review","start":{"date":"2030-04-02"},"end":{"date":"2030-04-03"}}],"nextSyncToken":"next"}'

    monkeypatch.setattr(gl, "request", remote)
    begin = c.post("/api/google/begin", json={"kind": "events", "lifetime": "ongoing"}).json()
    args = parse_qs(urlsplit(begin["url"]).query)
    assert args["code_challenge_method"] == ["S256"]
    assert "gmail" not in args["scope"][0]
    verify = {"state": args["state"][0], "code": "fake"}
    assert c.post("/api/google/finish", json={**verify, "state": "bad" * 14}).status_code == 403
    assert c.post("/api/google/finish", json=verify).status_code == 200
    assert c.post("/api/google/finish", json=verify).status_code == 403
    with get_db() as db:
        value = db.execute("SELECT credential FROM google_grants").fetchone()[0]
        assert "secret-refresh" not in value and "private-bearer" not in value
    for _ in range(2):
        events = c.post("/api/google/day", json={"day": "2030-04-02", "zone": "Asia/Tokyo", "details": True})
        assert "Busy review" in events.text, events.text
    assert len([u for u, _ in calls if u.endswith("/events")]) == 3
    preview = c.post("/api/google/day", json={"day": "2030-04-02", "zone": "Asia/Shanghai",
                                              "details": True, "private_preview": True})
    assert "Busy review" in preview.text
    with get_db() as db:
        assert db.execute("SELECT COUNT(*) FROM google_cache WHERE name LIKE 'events/%'").fetchone()[0] == 1
    c.post("/api/google/manage", json={"action": "disconnect"}).raise_for_status()
    assert calls[-1][0] == gl.REVOKE



def test_session_grants_expire_with_logout_and_busy_converts_zone(client):
    connect(client, "busy")
    connect(client, "events", lifetime="ongoing")
    uid = client.get("/api/me").json()["user"]["id"]
    client.post("/api/google/day", json={"day":"2030-04-02","zone":"Asia/Tokyo"}).raise_for_status()
    with get_db() as conn:
        assert gl.busy_window(conn, uid) is None  # No request in a background job.
        with as_request(client):
            assert gl.busy_minutes(conn, uid, "2030-04-02", "Asia/Shanghai") == [(1080, 1110)]
            assert gl.busy_minutes(conn, uid, "2030-04-03", "Asia/Shanghai") == []
    client.post("/api/auth/logout").raise_for_status()
    with get_db() as conn:
        assert not gl.busy_window(conn, uid)
        assert [r[0] for r in conn.execute("SELECT kind FROM google_grants WHERE uid=?", (uid,))] == ["events"]


def test_disconnect_cancels_inflight_grant(client, monkeypatch):
    for k, v in {"CLIENT_ID": "test", "CLIENT_SECRET": "test", "TOKEN_KEY": Fernet.generate_key().decode(),
                 "REDIRECT_URI": "http://localhost/api/google/callback"}.items():
        monkeypatch.setenv("ORBIT_GOOGLE_" + k, v)
    monkeypatch.setenv("ORBIT_DEMO", "0")
    begin = client.post("/api/google/begin", json={"kind":"busy"}).json()
    nonce = parse_qs(urlsplit(begin["url"]).query)["state"][0]
    def remote(method, url, **kwargs):
        if url == gl.TOKEN:
            return json.dumps({"access_token":"example","scope":gl.SCOPE+"calendar.freebusy"}).encode()
        with get_db() as conn:
            conn.execute("DELETE FROM google_state")
        return b'{"sub":"example","email":"one@example.org","email_verified":true}'
    monkeypatch.setattr(gl, "request", remote)
    assert client.post("/api/google/finish",json={"state":nonce,"code":"example"}).status_code == 403
    assert client.get("/api/google/status").json()["grants"] == []


@pytest.fixture
def oauth_devices(client, monkeypatch):
    with TestClient(client.app, base_url="http://localhost") as other:
        other.headers["X-Orbit-CSRF"] = other.post("/api/auth/demo").json()["csrf"]
        assert client.get("/api/me").json()["user"]["id"] == other.get("/api/me").json()["user"]["id"]
        monkeypatch.setenv("ORBIT_DEMO", "0")
        for key, value in {"CLIENT_ID": "fixture-client", "CLIENT_SECRET": "fixture-secret",
                           "TOKEN_KEY": Fernet.generate_key().decode(),
                           "REDIRECT_URI": "http://localhost/api/google/callback"}.items():
            monkeypatch.setenv("ORBIT_GOOGLE_" + key, value)
        yield client, other


def oauth_form(device, kind):
    response = device.post("/api/google/begin", json={"kind": kind, "lifetime": "ongoing"})
    state = parse_qs(urlsplit(response.raise_for_status().json()["url"]).query)["state"][0]
    return {"state": state, "code": "fixture-code"}


def test_new_device_authorization_supersedes_an_exchange_in_progress(oauth_devices, monkeypatch):
    old, new = oauth_devices
    entered, respond = Event(), Event()

    def remote(method, url, **kwargs):
        if url == gl.TOKEN:
            code = kwargs["data"]["code"]
            return json.dumps({"access_token": code, "scope": gl.SCOPE + gl.SCOPES["busy"]}).encode()
        assert url == gl.USER
        if kwargs["headers"]["Authorization"] == "Bearer older-code":
            entered.set()
            assert respond.wait(5)
        return b'{"sub":"fixture-owner","email":"fixture@example.invalid","email_verified":true}'

    monkeypatch.setattr(gl, "request", remote)
    form = {**oauth_form(old, "busy"), "code": "older-code"}
    with ThreadPoolExecutor(max_workers=1) as executor:
        pending = executor.submit(old.post, "/api/google/finish", json=form)
        try:
            assert entered.wait(5)
            new.post("/api/google/finish", json=oauth_form(new, "busy")).raise_for_status()
        finally:
            respond.set()
        assert pending.result(timeout=5).json() == {"detail": "google_inactive"}
    assert [grant["kind"] for grant in old.get("/api/google/status").json()["grants"]] == ["busy"]


@pytest.mark.parametrize("change", ["remove", "pause_resume", "logout"])
def test_google_document_result_is_checked_after_provider_reply(oauth_devices, monkeypatch, change):
    reader, manager = oauth_devices
    entered, respond = Event(), Event()

    def remote(method, url, **kwargs):
        if url == gl.TOKEN:
            return json.dumps({"access_token": "fixture-token", "scope": gl.SCOPE + gl.SCOPES["files"]}).encode()
        if url == gl.USER:
            return b'{"sub":"fixture-owner","email":"fixture@example.invalid","email_verified":true}'
        if url == gw.DRIVE + "test-file":
            return b'{"id":"test-file","name":"Fixture","mimeType":"application/vnd.google-apps.document"}'
        assert url == gw.DRIVE + "test-file/export"
        if not respond.is_set():
            entered.set()
            assert respond.wait(5)
        return b"synthetic document contents"

    monkeypatch.setattr(gl, "request", remote)
    reader.post("/api/google/finish", json=oauth_form(reader, "files")).raise_for_status()
    with get_db() as db:
        grant = db.execute("SELECT * FROM google_grants WHERE kind='files'").fetchone()
        gl.put(db, grant, "test-durable", "fixture-value", 0)
        gl.put(db, grant, "test-temporary", "fixture-preview")
    with ThreadPoolExecutor(max_workers=1) as executor:
        body = {"file_id": "test-file"}
        pending = executor.submit(reader.post, "/api/google/file", json=body)
        try:
            assert entered.wait(5)
            if change == "logout":
                reader.post("/api/auth/logout").raise_for_status()
            else:
                for action in (["pause", "resume"] if change == "pause_resume" else ["remove"]):
                    manager.post("/api/google/manage", json={"kind": "files", "action": action}).raise_for_status()
        finally:
            respond.set()
        reply = pending.result(timeout=5)
    assert reply.status_code == 403 and reply.json() == {"detail": "google_inactive"}
    if change == "pause_resume":
        with get_db() as db:
            grant = db.execute("SELECT * FROM google_grants WHERE kind='files'").fetchone()
            assert gl.get(db, grant, "test-durable") == "fixture-value"
            assert gl.get(db, grant, "test-temporary") is None
    if change != "remove":
        assert manager.post("/api/google/file", json=body).json()["text"] == "synthetic document contents"


def test_sheet_preview_bound_to_range_and_sharing(client, monkeypatch):
    connect(client, "files")
    item = {"file_id":"sample-sheet","area":"B2"}
    info = client.post("/api/google/file", json=item).json()
    change = {**item,"version":info["version"],"old":"1300","value":"500"}
    assert client.post("/api/google/cell",json={**change,"area":"B3","old":"-300"}).status_code == 409
    preview = client.post("/api/google/cell",json=change).json()
    metadata = gw.metadata
    monkeypatch.setattr(gw, "metadata", lambda s, fid: {**metadata(s,fid),"shared":True})
    response = client.post("/api/google/confirm",json={"kind":"files","ticket":preview["ticket"],"confirm":True})
    assert response.status_code == 403
    assert client.post("/api/google/file",json=item).json()["rows"]==[["1300"]]


def test_calendar_unknown_is_not_retried(client, monkeypatch):
    connect(client, "calendar")
    data = {"title":"sample","start":"2030-04-02T01:00:00Z","end":"2030-04-02T01:30:00Z"}
    ticket = client.post("/api/google/event",json=data).json()["ticket"]
    calls = []
    def timeout(s, t, payload):
        calls.append(t)
        raise gl.HTTPException(502,"google_unavailable")
    monkeypatch.setattr(gw, "write_event", timeout)
    payload = {"kind":"calendar","ticket":ticket,"confirm":True}
    assert client.post("/api/google/confirm",json=payload).status_code == 502
    assert client.post("/api/google/confirm",json=payload).json()["status"] == "unknown"
    assert client.get("/api/google/receipt/calendar/"+ticket).json()["status"] == "unknown"
    assert calls == [ticket]


@pytest.mark.parametrize("lifetime", ["trip", "session"])
def test_busy_day_drives_personal_connection_and_revocation_cancels_old_choice(client, lifetime):
    from datetime import date, timedelta
    from server import seed
    from uuid import uuid4

    day = (date.today() + timedelta(days=5)).isoformat()
    user = client.get("/api/me").json()["user"]
    trip = client.post("/api/projects", json={"name":"Example Japan", "domain":"trip", "destination":"Kyoto",
                       "start_date":day, "end_date":day, "timezone":"Asia/Tokyo"}).json()["id"]
    with get_db() as conn:
        flight = seed.add_trip_item(conn, trip, "transit", "抵达", "Arrival", 1, "11:00", "15:40",
                                    "Asia/Shanghai", "Asia/Tokyo", badge="QA812")
        train = seed.add_trip_item(conn, trip, "transit", "列车", "Train", 1, "17:00", "17:45",
                                   "Asia/Tokyo", "Asia/Tokyo")
    base = f"/api/trips/{trip}/watches"
    watch = client.post(base,json={"arrival_item_id":flight,"connection_item_id":train,"buffer_min":50})
    assert watch.status_code == 201, watch.text
    path = f"{base}/{watch.json()['id']}"
    def current():
        return client.get(base).json()["watches"][0]

    initial = current()
    client.put(path+"/arrival",json={"version":initial["version"], "source_version":initial["arrival"]["version"],
               "report_kind":"estimate","arrival_local":day+"T17:10"}).raise_for_status()
    changed = current()
    assert changed["arrival_delta"] == 90 and changed["connection_state"] == "missed"
    client.put(path+"/option",json={"version":changed["version"],"connection_version":changed["connection"]["version"],
               "departure_local":day+"T18:30","arrival_local":day+"T19:15"}).raise_for_status()
    assert current()["proposal"]["conflict"]["google"] is None
    connect(client, "busy", lifetime=lifetime, **({"trip_id": trip} if lifetime == "trip" else {}))
    client.post("/api/google/day",json={"day":day,"zone":"Asia/Tokyo"}).raise_for_status()
    option = current()
    assert option["proposal"]["conflict"]["google"] is True
    peer = TestClient(client.app, base_url="http://localhost")
    try:
        peer.headers["X-Orbit-CSRF"] = peer.post("/api/auth/demo").json()["csrf"]
        assert peer.get("/api/me").json()["user"]["id"] == user["id"]
        other = peer.get(base).json()["watches"][0]
        assert other["proposal"]["conflict"]["google"] is (True if lifetime == "trip" else None)
        assert current()["proposal"]["conflict"]["google"] is True
    finally:
        peer.close()
    action = {"version":option["version"],"operation_id":uuid4().hex,"target":option["proposal"]["version"]}
    client.post("/api/google/manage",json={"action":"remove","kind":"busy"}).raise_for_status()
    assert client.post(path+"/apply",json=action).status_code == 409
    assert current()["proposal"]["conflict"]["google"] is None
    with get_db() as conn:
        assert gl.busy_window(conn,user["id"]) is None
        assert conn.execute("SELECT start_time FROM trip_items WHERE id=?", (train,)).fetchone()[0] == "17:00"
