"""An Orbit approval must still refer to the calendar used to find the slot."""
from contextlib import closing
import json
from urllib.parse import parse_qs, urlsplit

from cryptography.fernet import Fernet
import pytest

from server import db, google_link as gl
from test_chat_delegation import send
from test_orbit_api import Session, app, owner  # noqa: F401
from test_schedule_receipt import act, read, scope  # noqa: F401
from test_task_chain import WINDOW, blocks, tasks


@pytest.mark.parametrize("change", [
    "local", "unchanged", "occupied", "pause", "remove", "disconnect", "expired", "other_device", "other_account",
])
def test_google_slot_at_task_approval(owner, scope, app, monkeypatch, change):
    args, day = scope
    subject, busy = "fixture-first", []
    private = ["fixture-token", "fixture-code", "fixture-first", "fixture-second", "@example.invalid", owner.csrf]

    def provider(method, url, **kwargs):
        if url == gl.REVOKE:
            return b""
        if url == gl.TOKEN:
            data = {"access_token": "fixture-token", "scope": gl.SCOPE + gl.SCOPES["busy"], "expires_in": 120}
        elif url == gl.USER:
            data = {"sub": subject, "email": subject + "@example.invalid", "email_verified": True}
        else:
            assert method == "POST" and url.endswith("/freeBusy")
            data = {key: kwargs["json"][key] for key in ("timeMin", "timeMax")}
            data["calendars"] = {"primary": {"busy": busy}}
        return json.dumps(data).encode()

    def authorize():
        status = owner.get("/api/google/status").raise_for_status().json()
        response = owner.post("/api/google/begin", {"kind": "busy", "lifetime": "session",
                                                    "access_revision": status["access_revision"]})
        nonce = parse_qs(urlsplit(response.raise_for_status().json()["url"]).query)["state"][0]
        owner.post("/api/google/finish", {"state": nonce, "code": "fixture-code"}).raise_for_status()
        revision = owner.get("/api/google/status").json()["grants"][0]["revision"]
        with db.get_db() as conn:
            private.extend([nonce, revision, conn.execute("SELECT generation FROM google_grants").fetchone()[0]])
        return {"day": day, "zone": "Asia/Shanghai", "revision": revision}

    with closing(Session(app)) as other:
        other.start(other.c.post("/api/auth/demo"))
        private.append(other.csrf)
        # Both sessions are synthetic. Only replace Google's transport after demo sign-in.
        monkeypatch.setenv("ORBIT_DEMO", "0")
        for key, value in {"CLIENT_ID": "fixture-client", "CLIENT_SECRET": "fixture-secret",
                           "TOKEN_KEY": Fernet.generate_key().decode(),
                           "REDIRECT_URI": "http://localhost/api/google/callback"}.items():
            monkeypatch.setenv("ORBIT_GOOGLE_" + key, value)
        monkeypatch.setattr(gl, "request", provider)
        if change != "local":
            query = authorize()
            assert owner.post("/api/google/day", query).raise_for_status().json()["intervals"] == []
        pending = send(owner, WINDOW, **args)
        assert pending["action"]["steps"][-1]["start"] == "09:00"
        if change != "local":
            if change != "unchanged":
                busy.append({"start": day + "T09:00:00+08:00", "end": day + "T12:00:00+08:00"})
            assert bool(owner.post("/api/google/day", query).raise_for_status().json()["intervals"]) == bool(busy)
            if change in ("pause", "remove", "other_account"):
                owner.post("/api/google/manage", {"kind": "busy", "revision": query["revision"],
                           "action": "pause" if change == "pause" else "remove"}).raise_for_status()
            if change == "disconnect":
                version = owner.get("/api/google/status").json()["access_revision"]
                owner.post("/api/google/manage", {"action": "disconnect", "revision": version}).raise_for_status()
            if change == "other_account":
                subject = "fixture-second"
                busy.clear()
                assert owner.post("/api/google/day", authorize()).raise_for_status().json()["intervals"] == []
            if change == "expired":
                # Expire the grant while its five-minute busy check would still be fresh.
                later = gl.now() + 121
                monkeypatch.setattr(gl, "now", lambda: later)
        response = act(other if change == "other_device" else owner, pending).raise_for_status().json()
        receipt = read(owner, pending)
        public = json.dumps([pending, response, receipt], ensure_ascii=False)
        assert not any(value in public for value in private)
        tid, = tasks(owner, "复核合同")
        if change in ("local", "unchanged"):
            assert blocks(tid) == [("09:00", "09:30")]
        else:
            assert not blocks(tid)
            assert [step["kind"] for step in receipt["action"]["steps"]] == ["create_task"]
            assert "未排入日程" in receipt["content"]["zh"] and "wasn’t scheduled" in receipt["content"]["en"]
