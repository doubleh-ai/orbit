"""No provider traffic. Exercise the real Orbit session and CSRF dependencies."""
import json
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
    with get_db() as db:
        assert gl.cached_busy(db, uid, a - 20, a) is False
        assert gl.cached_busy(db, uid, a, b) is True
        assert gl.cached_busy(db, uid, 10, 15) is None
        assert gl.cached_busy(db, uid + 1, a, b) is None
    c.post("/api/google/manage", json={"action": "pause", "kind": "busy"}).raise_for_status()
    assert c.post("/api/google/day", json=day).status_code == 403
    c.post("/api/google/manage", json={"action": "resume", "kind": "busy"}).raise_for_status()
    with get_db() as db:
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
    mid = c.post("/api/google/mail", json={}).json()["matches"][0]["id"]
    assert "QA812" in c.post("/api/google/mail", json={"message": mid}).json()["text"]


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
    c.post("/api/google/manage", json={"action": "disconnect"}).raise_for_status()
    assert calls[-1][0] == gl.REVOKE



def test_session_grants_expire_with_logout_and_busy_converts_zone(client):
    connect(client, "busy")
    connect(client, "events", lifetime="ongoing")
    uid = client.get("/api/me").json()["user"]["id"]
    client.post("/api/google/day", json={"day":"2030-04-02","zone":"Asia/Tokyo"}).raise_for_status()
    with get_db() as conn:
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


def test_busy_day_drives_personal_connection_and_revocation_cancels_old_choice(client):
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
    connect(client,"busy",lifetime="trip",trip_id=trip)
    client.post("/api/google/day",json={"day":day,"zone":"Asia/Tokyo"}).raise_for_status()
    option = current()
    assert option["proposal"]["conflict"]["google"] is True
    action = {"version":option["version"],"operation_id":uuid4().hex,"target":option["proposal"]["version"]}
    client.post("/api/google/manage",json={"action":"remove","kind":"busy"}).raise_for_status()
    assert client.post(path+"/apply",json=action).status_code == 409
    assert current()["proposal"]["conflict"]["google"] is None
    with get_db() as conn:
        assert gl.busy_window(conn,user["id"]) is None
        assert conn.execute("SELECT start_time FROM trip_items WHERE id=?", (train,)).fetchone()[0] == "17:00"
