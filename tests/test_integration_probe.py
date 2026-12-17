"""Offline Ops checks, with no provider credentials or user records."""

import time
from contextlib import contextmanager
from threading import Barrier

import httpx
import pytest

from server import integration_probe as checks

GOOGLE = {
    "token": "https://oauth2.googleapis.com/token",
    "identity": "https://www.googleapis.com/oauth2/v3/userinfo",
    "calendar": "https://www.googleapis.com/discovery/v1/apis/calendar/v3/rest",
    "drive": "https://www.googleapis.com/discovery/v1/apis/drive/v3/rest",
    "gmail": "https://gmail.googleapis.com/$discovery/rest?version=v1",
    "sheets": "https://sheets.googleapis.com/$discovery/rest?version=v4",
}
VOICE = {
    "model": "https://api.openai.com/v1/models/gpt-realtime-mini",
    "transcription": "https://api.openai.com/v1/models/gpt-4o-mini-transcribe",
}
KEY = "fixture-only-voice-key"


@pytest.fixture
def provider(monkeypatch):
    calls = []
    replies = {
        GOOGLE["token"]: httpx.Response(404, headers={"Server": "ESF"}),
        GOOGLE["identity"]: httpx.Response(401, json={"error": "invalid_request"}),
    }
    for name, version in (("calendar", "v3"), ("drive", "v3"), ("gmail", "v1"), ("sheets", "v4")):
        replies[GOOGLE[name]] = httpx.Response(200, json={
            "kind": "discovery#restDescription", "name": name, "version": version,
        })
    for url in VOICE.values():
        replies[url] = httpx.Response(200, json={"object": "model", "id": url.split("/")[-1]})

    @contextmanager
    def offline(method, url, **options):
        calls.append((method, url, options))
        reply = replies[url]
        if isinstance(reply, Exception):
            raise reply
        yield reply

    monkeypatch.setattr(httpx, "stream", offline)
    return calls, replies


@pytest.mark.parametrize("service,urls", [("google", GOOGLE), ("voice", VOICE)])
def test_exact_endpoints_and_credentials(provider, service, urls):
    calls, _ = provider
    start = int(time.time())
    result = checks.probe(service, KEY)
    assert start <= result["at"] <= int(time.time())
    assert result == {"at": result["at"], "ok": True, "items": dict.fromkeys(urls, True)}
    assert sorted(url for _, url, _ in calls) == sorted(urls.values())
    for method, _, options in calls:
        assert method == "GET" and options["follow_redirects"] is False
        assert options["trust_env"] is True and 0 < options["timeout"] < checks._DEADLINE
        assert options["headers"].get("Authorization") == ("Bearer " + KEY if service == "voice" else None)
        assert not {"params", "data", "json", "content", "cookies", "auth"} & options.keys()


def test_no_implicit_credentials_or_user_supplied_destination(provider, monkeypatch):
    calls, _ = provider
    monkeypatch.setenv("OPENAI_API_KEY", KEY)
    monkeypatch.setenv("ORBIT_CALL_OPENAI_API_KEY", KEY)
    for key in ("", "a b", "a\nb"):
        result = checks.probe("voice", key)
        assert result["ok"] is False and result["items"] == dict.fromkeys(VOICE, False)
    with pytest.raises(ValueError, match="Unknown integration"):
        checks.probe("https://example.invalid", KEY)
    assert not calls


def test_google_gateway_and_mismatched_discovery_fail(provider):
    _, replies = provider
    replies[GOOGLE["token"]] = httpx.Response(404, text="Gateway")
    replies[GOOGLE["identity"]] = httpx.Response(401, text="Gateway")
    replies[GOOGLE["calendar"]] = httpx.Response(200, html="<html>Sign in</html>")
    replies[GOOGLE["drive"]] = replies[GOOGLE["gmail"]]
    replies[GOOGLE["sheets"]] = httpx.Response(200, json={
        "kind": "discovery#restDescription", "name": "sheets", "version": "v3",
    })
    result = checks.probe("google")
    assert result["ok"] is False
    assert result["items"] == {name: name == "gmail" for name in GOOGLE}


@pytest.mark.parametrize("identity,ok", [
    (httpx.Response(200, html="proxy login"), False),
    (httpx.Response(401, json={"error": "unauthorized"}), False),
    (httpx.Response(401, json={"error": {"code": 401}}), False),
    (httpx.Response(401, headers={"WWW-Authenticate": 'Basic realm="https://accounts.google.com/"'}), False),
    (httpx.Response(401, headers={"WWW-Authenticate": 'Bearer realm="https://accounts.google.com/"'}), True),
])
def test_google_identity_requires_recognizable_challenge(provider, identity, ok):
    _, replies = provider
    replies[GOOGLE["identity"]] = identity
    result = checks.probe("google")
    assert result["ok"] is result["items"]["identity"] is ok


@pytest.mark.parametrize("reply", [
    httpx.Response(302, headers={"Location": "https://example.invalid/"}),
    httpx.Response(401, json={"error": KEY}),
    httpx.Response(502, text=KEY),
    httpx.ReadTimeout(KEY),
    httpx.Response(200, html="<html>Sign in</html>"),
    httpx.Response(200, headers={"Content-Type": "application/json"}, text=KEY),
    httpx.Response(200, json={"object": "model", "id": "gpt-4o-mini-transcribe"}),
    httpx.Response(200, json={"object": "model", "id": "gpt-realtime-mini", "error": KEY}),
    httpx.Response(200, json={"object": "model", "id": "gpt-realtime-mini"},
                   headers={"Content-Length": "1000000"}),
])
def test_voice_failure_isolated_and_redacted(provider, reply, caplog):
    calls, replies = provider
    replies[VOICE["model"]] = reply
    result = checks.probe("voice", KEY)
    assert len(calls) == 2
    assert result == {"at": result["at"], "ok": False, "items": {"model": False, "transcription": True}}
    assert KEY not in str(result) + caplog.text


def test_stream_limit_without_declared_length(provider):
    _, replies = provider
    read_past_limit = []

    def chunks():
        yield b'{"object":"model","id":"gpt-realtime-mini"}'
        yield b" " * 32_768
        read_past_limit.append(True)

    replies[VOICE["model"]] = httpx.Response(200, content=chunks(), headers={"Content-Type": "application/json"})
    assert checks.probe("voice", KEY)["items"]["model"] is False
    assert not read_past_limit


def test_checks_run_in_parallel_and_skip_expired_jobs(provider, monkeypatch):
    calls, _ = provider
    barrier = Barrier(2, timeout=3)
    check = checks._check

    def concurrent(*args):
        barrier.wait()
        return check(*args)

    monkeypatch.setattr(checks, "_check", concurrent)
    assert checks.probe("voice", KEY)["ok"]
    assert not check("model", KEY, time.monotonic() - 1)
    assert len(calls) == 2
