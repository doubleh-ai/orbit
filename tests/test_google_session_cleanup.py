"""Operations ending a session must also end its Google access. No provider traffic."""
import json

import pytest
from fastapi import Response

from server import google_link as gl
from server.db import get_db
from test_google_workspace import client, oauth_devices, oauth_form  # noqa: F401


@pytest.fixture
def ops_headers(monkeypatch):
    token = "fixture-only-operator"
    monkeypatch.setenv("ORBIT_OPS_TOKEN", token)
    return {"X-Orbit-Ops-Token": token, "X-Orbit-Ops-Action": "1"}


def setup(db, uid, csrf, kind, *, session=True):
    ctx = {"user": {"id": uid}, "csrf": csrf}
    gl.save(db, ctx, kind, {"sub": "first", "email": "first@example.invalid"},
            {"access_token": "fixture", "expiry": gl.now() + 3600}, gl.now() + 3600 if session else 0, session)
    grant = gl.checked(db, ctx, kind)
    gl.put(db, grant, "test", {"example": kind})
    return grant["generation"]


def keys(db):
    return {r[0] for r in db.execute("SELECT generation FROM google_cache")}


@pytest.mark.parametrize("action", [{"is_active": False}, {"new_password": "fixture-new-password"},
                                    {"revoke_sessions": True}])
def test_forced_logout_leaves_ongoing_grant_and_other_owner_untouched(oauth_devices, ops_headers, action):
    from server.app import _start_session

    device, _ = oauth_devices
    uid = device.get("/api/me").json()["user"]["id"]
    with get_db() as db:
        peer = db.execute("SELECT id FROM users WHERE username='alex'").fetchone()[0]
        csrf = _start_session(db, Response(), peer)
        keep = setup(db, uid, device.headers["X-Orbit-CSRF"], "busy")
        ongoing = setup(db, peer, csrf, "calendar", session=False)
        setup(db, peer, csrf, "events")
    pending = oauth_form(device, "files")
    device.patch(f"/api/ops/users/{peer}", headers=ops_headers, json=action).raise_for_status()
    with get_db() as db:
        assert not db.execute("SELECT 1 FROM sessions WHERE user_id=?", (peer,)).fetchone()
        assert keys(db) == {keep, ongoing}
        assert db.execute("SELECT state FROM google_state WHERE uid=?", (uid,)).fetchone()[0] == gl.digest(pending["state"])
    assert device.get("/api/google/status").json()["grants"][0]["kind"] == "busy"


@pytest.mark.parametrize("cleanup", ["prune", "expired", "orphaned"])
def test_expired_session_clears_only_its_own_pending_and_granted_access(oauth_devices, ops_headers, cleanup):
    reader, other = oauth_devices
    uid = reader.get("/api/me").json()["user"]["id"]
    old = reader.headers["X-Orbit-CSRF"]
    with get_db() as db:
        setup(db, uid, old, "mail")
        keep = setup(db, uid, other.headers["X-Orbit-CSRF"], "events")
    oauth_form(reader, "files")
    pending = oauth_form(other, "busy")
    with get_db() as db:
        if cleanup == "orphaned":
            db.execute("DELETE FROM sessions WHERE csrf_token=?", (old,))
        else:
            db.execute("UPDATE sessions SET expires_at=1 WHERE csrf_token=?", (old,))
    if cleanup == "prune":
        result = other.post("/api/ops/prune-sessions", headers=ops_headers).raise_for_status()
        assert result.json()["deleted"] == 1
    else:
        other.get("/api/google/status").raise_for_status()
    with get_db() as db:
        assert keys(db) == {keep}
        assert [r[0] for r in db.execute("SELECT state FROM google_state")] == [gl.digest(pending["state"])]


def test_no_invisible_account_blocks_sign_in_after_admin_revoke(oauth_devices, monkeypatch, ops_headers):
    old, new = oauth_devices
    uid = old.get("/api/me").json()["user"]["id"]
    with get_db() as db:
        setup(db, uid, old.headers["X-Orbit-CSRF"], "events")
    pending = oauth_form(old, "mail")
    new.patch(f"/api/ops/users/{uid}", json={"revoke_sessions": True}, headers=ops_headers).raise_for_status()
    assert old.get("/api/google/status").status_code == 401
    with monkeypatch.context() as demo:
        demo.setenv("ORBIT_DEMO", "1")
        new.headers["X-Orbit-CSRF"] = new.post("/api/auth/demo").raise_for_status().json()["csrf"]
    assert new.get("/api/me").json()["user"]["id"] == uid
    assert new.get("/api/google/status").json()["grants"] == []

    def remote(method, url, **kw):
        if url == gl.TOKEN:
            return json.dumps({"access_token": "fixture", "scope": gl.SCOPE + gl.SCOPES["events"]}).encode()
        assert url == gl.USER
        return b'{"sub":"second","email":"second@example.invalid","email_verified":true}'

    monkeypatch.setattr(gl, "request", remote)
    assert new.post("/api/google/finish", json=pending).status_code == 403
    new.post("/api/google/finish", json=oauth_form(new, "events")).raise_for_status()
    assert new.get("/api/google/status").json()["email"] == "second@example.invalid"
