"""Exercise Ops and the user-facing services in one isolated, offline application."""

import json
import os
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

import httpx
import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from server import google_link, integration_probe, orbit_call
from server.db import get_db
from test_orbit_api import app  # noqa: F401


URL = "/api/ops/integrations"
CHECK = URL + "/check"
READ = {"X-Orbit-Ops-Token": "fixture-ops-token-123456"}
WRITE = {**READ, "X-Orbit-Ops-Action": "1", "X-Orbit-Ops-Principal": "fixture-operator"}
HOST = "orbit.example.invalid"
ORIGIN = "https://" + HOST
GOOGLE = {
    "enabled": True, "client_id": "123456-abc.apps.googleusercontent.com",
    "client_secret": "fixture-google-secret-123456", "redirect_uri": ORIGIN + "/api/google/callback",
    "picker_key": "fixture-google-picker-123456", "app_id": "123456", "generate_token_key": True,
}
VOICE = {"enabled": True, "api_key": "fixture-voice-key-123456", "seconds": 47, "turns": 3}
NEW_KEY = "replacement-voice-key-123456"
SDP = "v=0\r\nm=audio 9 UDP/TLS/RTP/SAVPF 111\r\n"


@pytest.fixture()
def client(app, monkeypatch):
    for name in tuple(os.environ):
        if name.startswith(("ORBIT_GOOGLE_", "ORBIT_CALL_", "ORBIT_INTEGRATIONS_")):
            monkeypatch.delenv(name)
    monkeypatch.setenv("ORBIT_DEMO", "0")
    monkeypatch.setenv("ORBIT_HEARTBEAT_SEC", "0")
    monkeypatch.setenv("ORBIT_OPS_TOKEN", READ["X-Orbit-Ops-Token"])
    monkeypatch.setenv("ORBIT_PUBLIC_DOMAIN", HOST)
    monkeypatch.setenv("ORBIT_INTEGRATIONS_KEY", Fernet.generate_key().decode())

    def unexpected(*args, **kwargs):
        pytest.fail("Unexpected provider request")

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", unexpected)
    monkeypatch.setattr(integration_probe, "probe", unexpected)
    with TestClient(app, base_url=ORIGIN) as device:
        yield device


@pytest.fixture()
def auth(client):
    account = client.post("/api/auth/register", json={"username": "founder", "password": "correct-horse-1"})
    return {"X-Orbit-CSRF": account.raise_for_status().json()["csrf"], "Origin": ORIGIN}


def assert_redacted(text):
    secrets = (GOOGLE["client_secret"], GOOGLE["picker_key"], VOICE["api_key"], NEW_KEY,
               os.getenv("ORBIT_INTEGRATIONS_KEY"), google_link.env("TOKEN_KEY"), READ["X-Orbit-Ops-Token"])
    assert not any(secret and secret in text for secret in secrets)


def result(response):
    assert response.status_code == 200
    assert "no-store" in response.headers["Cache-Control"]
    assert_redacted(response.text)
    return response.json()


def state(client):
    return result(client.get(URL, headers=READ))


def save(client, **changes):
    saved = result(client.patch(URL, json=changes, headers=WRITE))
    assert saved == state(client)
    return saved


def test_ops_token_and_explicit_action_required(client, monkeypatch):
    assert client.get(URL).status_code == 403
    assert client.get(URL, headers={"X-Orbit-Ops-Token": "invalid"}).status_code == 403
    for headers in (READ, {"X-Orbit-Ops-Action": "1"}):
        assert client.patch(URL, headers=headers, json={"voice": VOICE}).status_code == 403
        assert client.post(CHECK, headers=headers, json={"service": "google"}).status_code == 403
    assert not state(client)["voice"]["api_key_set"]
    monkeypatch.delenv("ORBIT_OPS_TOKEN")
    monkeypatch.setenv("ORBIT_DEMO", "1")
    assert client.patch(URL, headers=WRITE, json={"voice": VOICE}).status_code == 503
    assert client.post(CHECK, headers=WRITE, json={"service": "google"}).status_code == 503


@pytest.mark.parametrize("demo,key", [(True, "valid"), (False, ""), (False, "not-a-key")])
def test_read_only_when_demo_or_storage_key_unavailable(client, monkeypatch, demo, key):
    monkeypatch.setenv("ORBIT_DEMO", str(int(demo)))
    if key != "valid":
        monkeypatch.setenv("ORBIT_INTEGRATIONS_KEY", key)
    before = state(client)
    assert before["demo"] is demo and not before["editable"]
    for response in (client.patch(URL, headers=WRITE, json={"google": GOOGLE}),
                     client.post(CHECK, headers=WRITE, json={"service": "google"})):
        assert response.status_code in (403, 503)
        assert_redacted(response.text)
    assert state(client) == before


def test_existing_environment_configuration_can_be_paused_without_reentering_credentials(client, monkeypatch):
    for name in ("client_id", "client_secret", "redirect_uri", "picker_key", "app_id"):
        monkeypatch.setenv("ORBIT_GOOGLE_" + name.upper(), GOOGLE[name])
    monkeypatch.setenv("ORBIT_GOOGLE_TOKEN_KEY", Fernet.generate_key().decode())
    monkeypatch.setenv("ORBIT_CALL_ENABLED", "1")
    monkeypatch.setenv("ORBIT_CALL_OPENAI_API_KEY", VOICE["api_key"])
    with monkeypatch.context() as legacy:
        legacy.delenv("ORBIT_INTEGRATIONS_KEY")
        deployed = state(client)
        assert not deployed["editable"]
        assert deployed["google"]["configured"] and deployed["google"]["picker_ready"]
        assert deployed["voice"]["configured"]
    for service in ("google", "voice"):
        assert not save(client, **{service: {"enabled": False}})[service]["enabled"]
        assert save(client, **{service: {"enabled": True}})[service]["configured"]


def test_google_and_voice_apply_live_without_disclosing_secrets(client, auth):
    before = state(client)
    assert before["editable"] and not before["demo"]
    assert not before["google"]["configured"] and not before["voice"]["configured"]
    assert not result(client.get("/api/google/status"))["configured"]
    assert not result(client.get("/api/orbit-call/config"))["realtime"]

    google = save(client, google=GOOGLE)["google"]
    assert all(google[field] for field in ("enabled", "configured", "picker_ready", "client_id_set",
                                          "client_secret_set", "token_key_set", "picker_key_set", "app_id_set"))
    assert google["redirect_uri"] == GOOGLE["redirect_uri"]
    status = result(client.get("/api/google/status"))
    assert status["configured"] and status["picker"]
    start = result(client.post("/api/google/begin", headers=auth, json={"kind": "busy"}))
    params = parse_qs(urlsplit(start["url"]).query)
    for field in ("client_id", "redirect_uri"):
        assert params[field] == [GOOGLE[field]]

    saved = save(client, voice=VOICE)
    assert saved["google"] == google
    assert all(saved["voice"][field] for field in ("enabled", "configured", "api_key_set"))
    voice = result(client.get("/api/orbit-call/config"))
    assert voice["realtime"] and voice["seconds"] == 47 and voice["turns"] == 3

    save(client, google={"enabled": False})
    assert not result(client.get("/api/google/status"))["configured"]
    denied = client.post("/api/google/begin", headers=auth, json={"kind": "busy"})
    assert denied.status_code == 503 and denied.json()["detail"] == "google_unconfigured"
    save(client, voice={"enabled": False})
    assert not result(client.get("/api/orbit-call/config"))["realtime"]
    offer = {"operation_id": str(uuid4()), "locale": "en", "sdp": SDP}
    assert result(client.post("/api/orbit-call", headers=auth, json=offer)) == {"status": "unavailable"}

    assert save(client, google={"enabled": True})["google"] == google
    assert save(client, voice={"enabled": True})["voice"] == saved["voice"]
    result(client.get("/api/ops/state", headers=READ))
    audit = result(client.get("/api/ops/audit", headers=READ))["entries"]
    updates = [row for row in audit if row["action"] == "integration_update"]
    assert len(updates) == 6 and {row["target"] for row in updates} == {"voice", "google"}
    assert all(row["actor"] == "fixture-operator" for row in updates)
    with get_db() as db:
        assert_redacted("\n".join(db.iterdump()))


@pytest.mark.parametrize("existing_key", [False, True])
def test_preserve_existing_google_tokens_and_encrypted_file(client, monkeypatch, tmp_path, existing_key):
    setup = GOOGLE.copy()
    if existing_key:
        monkeypatch.setenv("ORBIT_GOOGLE_TOKEN_KEY", Fernet.generate_key().decode())
        setup.pop("generate_token_key")
    saved = save(client, google=setup)
    original_key = google_link.env("TOKEN_KEY")
    sealed = google_link.seal({"token": "fixture-token"}, demo=False)
    path = tmp_path / ".integrations.enc"
    original = path.read_bytes()
    assert original and path.stat().st_mode & 0o077 == 0
    assert_redacted(original.decode("latin-1"))

    regenerate = client.patch(URL, headers=WRITE, json={"google": {"generate_token_key": True}})
    assert regenerate.status_code == 409
    assert_redacted(regenerate.text)
    with monkeypatch.context() as changed:
        changed.setenv("ORBIT_INTEGRATIONS_KEY", Fernet.generate_key().decode())
        rejected = client.patch(URL, headers=WRITE, json={"voice": VOICE})
        assert rejected.status_code in (409, 503)
    assert_redacted(rejected.text)
    assert path.read_bytes() == original and state(client) == saved
    save(client, google={"enabled": False})
    save(client, google={"enabled": True})
    assert google_link.env("TOKEN_KEY") == original_key
    assert google_link.unseal(sealed, demo=False) == {"token": "fixture-token"}


def test_invalid_edits_are_atomic_and_do_not_echo_credentials(client):
    before = state(client)
    for body in (
        {}, {"google": GOOGLE, "voice": VOICE},
        {"google": {**GOOGLE, "app_id": "999999"}},
        {"google": {**GOOGLE, "client_id": "123456-abc.example.invalid"}},
        {"google": {**GOOGLE, "redirect_uri": "https://elsewhere.invalid/api/google/callback"}},
        {"google": {**GOOGLE, "redirect_uri": "http://" + HOST + "/api/google/callback"}},
        {"google": {**GOOGLE, "redirect_uri": GOOGLE["redirect_uri"] + "?secret=" + GOOGLE["client_secret"]}},
        {"google": {**GOOGLE, "token_key": GOOGLE["client_secret"]}},
        {"voice": {**VOICE, "base_url": "https://elsewhere.invalid"}},
        {"voice": {**VOICE, "enabled": "false"}}, {"voice": {**VOICE, "turns": True}},
        {"voice": {**VOICE, "seconds": 29}}, {"voice": {**VOICE, "seconds": 601}},
        {"voice": {**VOICE, "turns": 0}}, {"voice": {**VOICE, "turns": 25}},
    ):
        response = client.patch(URL, headers=WRITE, json=body)
        assert response.status_code == 422
        assert_redacted(response.text)
    response = client.post(CHECK, headers=WRITE, json={"service": VOICE["api_key"]})
    assert response.status_code == 422
    assert_redacted(response.text)
    assert state(client) == before
    assert result(client.get("/api/ops/audit", headers=READ))["entries"] == []


def test_checks_use_saved_service_and_record_both_outcomes(client, monkeypatch):
    calls = []

    def probe(service, api_key=""):
        calls.append((service, api_key))
        items = dict.fromkeys(integration_probe._GOOGLE if service == "google" else integration_probe._MODELS, True)
        if service == "google":
            items["gmail"] = False
        return {"at": 1797465600, "ok": all(items.values()), "items": items}

    monkeypatch.setattr(integration_probe, "probe", probe)
    save(client, google=GOOGLE)
    save(client, voice=VOICE)
    assert not calls
    for service in ("google", "voice"):
        checked = result(client.post(CHECK, headers=WRITE, json={"service": service}))
        assert checked == state(client)
    assert calls == [("google", ""), ("voice", VOICE["api_key"])]
    checks = checked["checks"]
    assert not checks["google"]["ok"] and not checks["google"]["items"]["gmail"]
    assert checks["voice"]["ok"]
    entries = result(client.get("/api/ops/audit", headers=READ))["entries"]
    assert {r["target"] for r in entries if r["action"] == "integration_check"} == {"google", "voice"}
    edited = save(client, voice={"api_key": NEW_KEY})
    assert not edited["checks"].get("voice") and edited["checks"]["google"] == checks["google"]


def test_reject_malformed_oversized_or_ambiguous_credentials_without_echo(client):
    before = state(client)
    body = json.dumps({"voice": VOICE})
    duplicate = '{"voice":{"api_key":"' + NEW_KEY + '","api_key":"' + VOICE["api_key"] + '"}}'
    for content in (body[:-1], duplicate, "[" + body + "]", body + " " * 16384):
        response = client.patch(URL, headers={**WRITE, "Content-Type": "application/json"}, content=content)
        assert response.status_code == 422
        assert_redacted(response.text)
    response = client.patch(URL, headers={**WRITE, "Content-Type": "text/plain"}, content=body)
    assert response.status_code == 422
    assert_redacted(response.text)
    response = client.post(CHECK, headers=WRITE, json={"service": "voice", "api_key": NEW_KEY})
    assert response.status_code == 422
    assert_redacted(response.text)
    assert state(client) == before


@pytest.mark.parametrize("stop_during_exchange", [False, True])
def test_staging_google_and_protecting_pending_then_active_grants(client, auth, monkeypatch, stop_during_exchange):
    staged = {k: v for k, v in GOOGLE.items() if k != "enabled"}
    assert not save(client, google=staged)["google"]["enabled"]
    assert not result(client.get("/api/google/status"))["configured"]
    save(client, google={"enabled": True})
    start = result(client.post("/api/google/begin", headers=auth, json={"kind": "busy"}))
    nonce = parse_qs(urlsplit(start["url"]).query)["state"][0]
    replacement = {"client_id": "123456-new.apps.googleusercontent.com"}

    def blocked():
        response = client.patch(URL, headers=WRITE, json={"google": replacement})
        assert response.status_code == 409 and response.json()["detail"] == "integration_in_use"
        assert google_link.env("CLIENT_ID") == GOOGLE["client_id"]

    def provider(method, url, **kwargs):
        if url == google_link.TOKEN:
            assert kwargs["data"]["client_id"] == GOOGLE["client_id"]
            return json.dumps({"access_token": "fixture-token",
                               "scope": google_link.SCOPE + google_link.SCOPES["busy"]}).encode()
        if url == google_link.REVOKE:
            return b"{}"
        assert url == google_link.USER
        if stop_during_exchange:
            save(client, google={"enabled": False})
        return b'{"sub":"test","email":"fixture@example.invalid","email_verified":true}'

    monkeypatch.setattr(google_link, "request", provider)
    blocked()
    finish = client.post("/api/google/finish", headers=auth, json={"state": nonce, "code": "fixture-code"})
    if stop_during_exchange:
        assert finish.status_code in (403, 409, 503)
        assert not result(client.get("/api/google/status"))["grants"]
        save(client, google=replacement)
        return
    result(finish)
    assert result(client.get("/api/google/status"))["grants"][0]["kind"] == "busy"
    blocked()
    save(client, google={"enabled": False})
    blocked()
    result(client.post("/api/google/manage", headers=auth, json={"action": "disconnect"}))
    save(client, google=replacement)
    assert google_link.env("CLIENT_ID") == replacement["client_id"]


@pytest.mark.parametrize("stop_during_setup", [False, True])
def test_voice_key_rotation_waits_until_the_call_ends(client, auth, monkeypatch, stop_during_setup):
    save(client, voice=VOICE)
    entered, release = Event(), Event()

    def provider(path, key, **kwargs):
        assert key == VOICE["api_key"]
        if path == orbit_call._CALLS:
            entered.set()
            assert release.wait(5)
            return httpx.Response(201, headers={"Location": "/v1/realtime/calls/rtc_fixture"}, text=SDP)
        assert path.endswith("/rtc_fixture/hangup")
        return httpx.Response(204)

    def blocked():
        response = client.patch(URL, headers=WRITE, json={"voice": {"api_key": NEW_KEY}})
        assert response.status_code == 409 and response.json()["detail"] == "integration_in_use"

    monkeypatch.setattr(orbit_call, "_post", provider)
    monkeypatch.setattr(orbit_call, "_schedule", lambda *args: None)
    offer = {"operation_id": str(uuid4()), "locale": "en", "sdp": SDP}
    stop = "/api/orbit-call/" + offer["operation_id"] + "/end"
    with ThreadPoolExecutor(max_workers=1) as pool:
        pending = pool.submit(client.post, "/api/orbit-call", headers=auth, json=offer)
        try:
            assert entered.wait(5)
            blocked()
            if stop_during_setup:
                assert result(client.post(stop, headers=auth))["status"] == "closing"
                blocked()
        finally:
            release.set()
        assert result(pending.result())["status"] == ("failed" if stop_during_setup else "active")
    if not stop_during_setup:
        blocked()
        save(client, voice={"enabled": False})
        blocked()
    assert result(client.post(stop, headers=auth))["status"] == "ended"
    save(client, voice={"api_key": NEW_KEY})
    assert orbit_call._provider_key() == NEW_KEY


def test_late_probe_cannot_approve_replaced_configuration(client, monkeypatch):
    save(client, voice=VOICE)
    entered, release = Event(), Event()

    def provider(service, api_key=""):
        if api_key == VOICE["api_key"]:
            entered.set()
            assert release.wait(5)
        else:
            assert api_key == NEW_KEY
        return {"at": 1797465600, "ok": True, "items": {"model": True, "transcription": True}}

    monkeypatch.setattr(integration_probe, "probe", provider)
    with ThreadPoolExecutor(max_workers=1) as pool:
        pending = pool.submit(client.post, CHECK, headers=WRITE, json={"service": "voice"})
        try:
            assert entered.wait(5)
            assert client.post(CHECK, headers=WRITE, json={"service": "voice"}).status_code == 409
            save(client, voice={"api_key": NEW_KEY})
        finally:
            release.set()
        late = pending.result()
    assert late.status_code == 409 and late.json()["detail"] == "integration_busy"
    assert not state(client)["checks"].get("voice")
    fresh = result(client.post(CHECK, headers=WRITE, json={"service": "voice"}))
    assert fresh["checks"]["voice"]["ok"]


def test_storage_error_preserves_original_settings_and_rolls_back_audit(client, monkeypatch, tmp_path):
    saved = save(client, voice=VOICE)
    original = (tmp_path / ".integrations.enc").read_bytes()
    audit = result(client.get("/api/ops/audit", headers=READ))

    def unavailable(src, dest):
        assert dest == tmp_path / ".integrations.enc"
        raise OSError(NEW_KEY)

    with monkeypatch.context() as patch:
        patch.setattr(os, "replace", unavailable)
        failed = client.patch(URL, headers=WRITE, json={"voice": {"api_key": NEW_KEY}})
    assert failed.status_code == 503
    assert_redacted(failed.text)
    assert state(client) == saved
    assert (tmp_path / ".integrations.enc").read_bytes() == original
    assert not list(tmp_path.glob(".integrations-*"))
    assert result(client.get("/api/ops/audit", headers=READ)) == audit
