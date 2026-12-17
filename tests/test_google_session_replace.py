"""Replacing another login's session grant requires fresh, deliberate consent."""
import json
from urllib.parse import parse_qs, urlsplit

import pytest

from server import google_link as gl
from server.db import get_db
from test_google_workspace import as_request, client, oauth_devices  # noqa: F401


DAY = {"day": "2035-01-09", "zone": "Asia/Shanghai"}


def status(device):
    return device.get("/api/google/status").raise_for_status().json()


def begin(device, kind="busy", **options):
    response = device.post("/api/google/begin", json={"kind": kind, "lifetime": "session", **options})
    return parse_qs(urlsplit(response.raise_for_status().json()["url"]).query)["state"][0]


def finish(device, nonce, code="busy"):
    return device.post("/api/google/finish", json={"state": nonce, "code": code})


@pytest.fixture
def sessions(oauth_devices, monkeypatch):
    def remote(method, url, **kwargs):
        if url == gl.TOKEN:
            code = kwargs["data"]["code"]
            scope = gl.SCOPES["events" if code == "events" else "busy"]
            result = {"access_token": code, "scope": gl.SCOPE + scope}
        elif url == gl.USER:
            subject = "other-id" if kwargs["headers"]["Authorization"] == "Bearer wrong" else "fixture-id"
            result = {"sub": subject, "email": subject + "@example.invalid", "email_verified": True}
        else:
            assert method == "POST" and url.endswith("/freeBusy")
            result = {key: kwargs["json"][key] for key in ("timeMin", "timeMax")}
            result["calendars"] = {"primary": {"busy": [
                {"start": "2035-01-09T10:00:00+08:00", "end": "2035-01-09T11:00:00+08:00"}]}}
        return json.dumps(result).encode()

    monkeypatch.setattr(gl, "request", remote)
    a, b = oauth_devices
    finish(a, begin(a)).raise_for_status()
    query = {**DAY, "revision": status(a)["grants"][0]["revision"]}
    interval, = a.post("/api/google/day", json=query).raise_for_status().json()["intervals"]
    uid = a.get("/api/me").json()["user"]["id"]

    def cached(device):
        with as_request(device), get_db() as conn:
            return gl.cached_busy(conn, uid, *interval)

    assert cached(a) is True and cached(b) is None
    assert status(b)["grants"] == [] and not status(b)["email"]
    return a, b, query, cached


@pytest.mark.parametrize("lifetime", ["session", "ongoing"])
def test_begin_requires_explicit_replacement_and_current_version(sessions, lifetime):
    a, b, query, cached = sessions
    version = status(b)["access_revision"]
    for options in ({}, {"access_revision": version}, {"replace_session": True},
                    {"access_revision": version, "replace_session": False}):
        result = b.post("/api/google/begin", json={"kind": "busy", "lifetime": lifetime, **options})
        assert result.status_code == 409 and result.json() == {"detail": "google_other_session"}
        assert status(b)["access_revision"] == version  # No pending OAuth state was created.
    assert cached(a) is True
    a.post("/api/google/day", json=query).raise_for_status()


@pytest.mark.parametrize("code", ["", "wrong", "busy"])
def test_only_successful_finish_replaces_the_grant_without_copying_busy(sessions, code):
    a, b, query, cached = sessions
    nonce = begin(b, access_revision=status(b)["access_revision"], replace_session=True)
    a.post("/api/google/day", json=query).raise_for_status()
    assert cached(a) is True and cached(b) is None
    assert b.post("/api/google/day", json=DAY).status_code == 403
    result = finish(b, nonce, code)
    if code != "busy":
        assert result.status_code == (409 if code else 403)
        assert result.json()["detail"] == ("google_mismatch" if code else "google_code")
        assert cached(a) is True and cached(b) is None
        a.post("/api/google/day", json=query).raise_for_status()
        assert not status(b)["grants"]
        return
    result.raise_for_status()
    assert cached(a) is None and cached(b) is None
    assert not status(a)["grants"] and a.post("/api/google/day", json=query).status_code == 403
    assert b.post("/api/google/day", json=query).status_code == 409
    b.post("/api/google/day", json=DAY).raise_for_status()
    assert cached(b) is True and cached(a) is None


def test_new_grant_invalidates_replacement_consent_but_not_unrelated_access(sessions):
    a, b, _, _ = sessions
    finish(b, begin(b, "events"), "events").raise_for_status()
    before = status(b)["access_revision"]
    finish(a, begin(a)).raise_for_status()
    assert status(b)["access_revision"] != before
    stale = b.post("/api/google/begin", json={"kind": "busy", "replace_session": True, "access_revision": before})
    assert stale.status_code == 409 and stale.json() == {"detail": "google_permissions"}
    assert [g["kind"] for g in status(b)["grants"]] == ["events"]
    a.post("/api/google/day", json=DAY).raise_for_status()
