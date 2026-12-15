"""Exercise call authorization and lifecycle with an in-process, offline provider."""

import json
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from uuid import uuid4

import httpx
import pytest
from fastapi import FastAPI, HTTPException, Request
from fastapi.testclient import TestClient

from server import config, orbit_call
from server.db import get_db

OFFER = "v=0\r\nm=audio 9 UDP/TLS/RTP/SAVPF 111\r\n"
ENDPOINT = "/api/orbit-call"
CSRF = {config.CSRF_HEADER: "fixture-csrf", "X-Fixture-User": "1"}


@pytest.fixture()
def call_api(tmp_path, monkeypatch):
    monkeypatch.setenv("ORBIT_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("ORBIT_DEMO", "0")
    monkeypatch.setenv("ORBIT_CALL_ENABLED", "1")
    monkeypatch.setenv("ORBIT_CALL_OPENAI_API_KEY", "offline-fixture")
    monkeypatch.setenv("ORBIT_CALL_SECONDS", "42")
    monkeypatch.setenv("ORBIT_CALL_MAX_REPLIES", "3")
    with get_db() as db:
        db.executescript("CREATE TABLE users (id INTEGER PRIMARY KEY); INSERT INTO users VALUES(1),(2);")

    def auth(request: Request):
        user = request.headers.get("X-Fixture-User")
        if user not in ("1", "2"):
            raise HTTPException(401)
        if request.method == "POST" and request.headers.get(config.CSRF_HEADER) != "fixture-csrf":
            raise HTTPException(403)
        return {"user": {"id": int(user)}}

    attempts, scheduled = [], []
    entered, respond = Event(), Event()
    respond.set()
    result = {"status": 201, "location": "/v1/realtime/calls/rtc_offline", "sdp": OFFER, "hangups": []}

    def provider(url, **options):
        attempts.append((url, options))
        if url.endswith("/hangup"):
            outcome = result["hangups"].pop(0) if result["hangups"] else 200
            if isinstance(outcome, Exception):
                raise outcome
            return httpx.Response(outcome)
        entered.set()
        assert respond.wait(5), "test did not release signaling"
        if "start_error" in result:
            raise result["start_error"]
        return httpx.Response(result["status"], headers={"Location": result["location"]}, text=result["sdp"])

    monkeypatch.setattr(orbit_call.httpx, "post", provider)
    monkeypatch.setattr(orbit_call, "_schedule", lambda *args: scheduled.append(args))
    app = FastAPI()
    orbit_call.install(app, auth)
    return TestClient(app), attempts, scheduled, entered, respond, result


def offer(operation):
    return {"operation_id": operation, "sdp": OFFER, "locale": "zh"}


def test_explicit_start_csrf_scoped_receipt_and_provider_config(call_api):
    client, attempts, scheduled, *_ = call_api
    operation = str(uuid4())
    assert client.get(ENDPOINT + "/config").status_code == 401
    settings = client.get(ENDPOINT + "/config", headers=CSRF)
    assert settings.json() == {"realtime": True, "seconds": 42, "turns": 3, "output_tokens_per_reply": 160}
    assert settings.headers["cache-control"] == "no-store"
    assert client.post(ENDPOINT, json=offer(operation), headers={"X-Fixture-User": "1"}).status_code == 403
    assert not attempts

    answer = client.post(ENDPOINT, json=offer(operation), headers=CSRF)
    assert answer.json()["sdp"] == OFFER
    assert answer.json()["status"] == "active"
    assert 0 < answer.json()["remaining_seconds"] <= 42
    assert "offline-fixture" not in answer.text and "rtc_offline" not in answer.text
    url, request = attempts[0]
    assert url == "https://api.openai.com/v1/realtime/calls"
    assert request["headers"]["Authorization"] == "Bearer offline-fixture"
    assert request["files"]["sdp"] == (None, OFFER)
    session = json.loads(request["files"]["session"][1])
    assert session["tools"] == [] and session["tool_choice"] == "none"
    assert session["audio"]["input"]["turn_detection"]["create_response"] is False
    assert session["audio"]["input"]["transcription"]["model"] == "gpt-4o-mini-transcribe"
    assert session["max_output_tokens"] == 160
    assert len(scheduled) == 1 and scheduled[0][0] <= 42

    receipt_url = ENDPOINT + "/" + operation
    other = {**CSRF, "X-Fixture-User": "2"}
    assert client.get(receipt_url, headers=other).json()["status"] == "missing"
    assert client.post(receipt_url + "/end", headers=other).status_code == 404
    duplicate = client.post(ENDPOINT, json=offer(operation), headers=CSRF)
    assert duplicate.json()["status"] == "active" and "sdp" not in duplicate.json()
    assert client.post(ENDPOINT, json=offer(str(uuid4())), headers=CSRF).json()["status"] == "busy"
    assert len(attempts) == 1

    ended = client.post(receipt_url + "/end", headers=CSRF)
    assert ended.json()["status"] == "ended"
    assert client.get(receipt_url, headers=CSRF).json()["status"] == "ended"
    assert client.post(receipt_url + "/end", headers=CSRF).json()["status"] == "ended"
    assert [path.rsplit("/", 1)[1] for path, _ in attempts] == ["calls", "hangup"]


def test_install_is_disabled_in_demo_or_without_key(call_api, monkeypatch):
    client, attempts, *_ = call_api
    monkeypatch.setenv("ORBIT_DEMO", "1")
    assert client.get(ENDPOINT + "/config", headers=CSRF).json()["realtime"] is False
    assert client.post(ENDPOINT, json=offer(str(uuid4())), headers=CSRF).json()["status"] == "unavailable"
    monkeypatch.setenv("ORBIT_DEMO", "0")
    monkeypatch.delenv("ORBIT_CALL_OPENAI_API_KEY")
    assert client.get(ENDPOINT + "/config", headers=CSRF).json()["realtime"] is False
    assert not attempts


def test_cancel_during_signaling_hangs_up_late_answer_once(call_api):
    client, attempts, scheduled, entered, respond, _ = call_api
    operation = str(uuid4())
    respond.clear()
    with ThreadPoolExecutor(max_workers=1) as executor:
        future = executor.submit(client.post, ENDPOINT, json=offer(operation), headers=CSRF)
        assert entered.wait(5), "test offer never reached the provider fixture"
        try:
            end = client.post(f"{ENDPOINT}/{operation}/end", headers=CSRF)
            assert end.json()["status"] == "closing"
            assert client.post(ENDPOINT, json=offer(operation), headers=CSRF).json()["status"] == "closing"
        finally:
            respond.set()
        assert future.result(timeout=5).json() == {"status": "failed"}
    assert client.get(f"{ENDPOINT}/{operation}", headers=CSRF).json()["status"] == "ended"
    assert len(attempts) == 2 and attempts[-1][0].endswith("/hangup")
    assert not scheduled


def test_end_before_offer_is_a_tombstone_and_deadline_hangs_up(call_api):
    client, attempts, scheduled, *_ = call_api
    operation = str(uuid4())
    assert client.post(f"{ENDPOINT}/{operation}/end", headers=CSRF).json()["status"] == "cancelled"
    assert client.post(ENDPOINT, json=offer(operation), headers=CSRF).json()["status"] == "cancelled"
    assert not attempts
    next_id = str(uuid4())
    assert client.post(ENDPOINT, json=offer(next_id), headers=CSRF).json()["status"] == "active"
    _, callback, *args = scheduled.pop()
    callback(*args)
    assert attempts[-1][0] == "https://api.openai.com/v1/realtime/calls/rtc_offline/hangup"
    assert client.get(f"{ENDPOINT}/{next_id}", headers=CSRF).json()["status"] == "ended"


def test_upstream_failures_are_sanitized_and_new_offers_are_limited(call_api):
    client, attempts, _, _, _, result = call_api
    result.update(status=429, location="", sdp="provider private response")
    for _ in range(6):
        assert client.post(ENDPOINT, json=offer(str(uuid4())), headers=CSRF).json() == {"status": "failed"}
    assert client.post(ENDPOINT, json=offer(str(uuid4())), headers=CSRF).json() == {"status": "limited"}
    assert len(attempts) == 6


def test_deadline_retries_a_hangup_that_failed_while_offline(call_api):
    client, attempts, scheduled, _, _, result = call_api
    result["hangups"] = [httpx.ReadTimeout("offline"), httpx.ReadTimeout("offline"), 404]
    operation = str(uuid4())
    path = f"{ENDPOINT}/{operation}"
    assert client.post(ENDPOINT, json=offer(operation), headers=CSRF).json()["status"] == "active"
    _, deadline, *deadline_args = scheduled.pop(0)
    assert client.post(path + "/end", headers=CSRF).json() == {"status": "closing"}
    _, retry, *retry_args = scheduled.pop(0)
    retry(*retry_args)
    assert client.get(path, headers=CSRF).json()["status"] == "closing"
    deadline(*deadline_args)
    assert client.get(path, headers=CSRF).json()["status"] == "ended"
    assert len(attempts) == 4


def test_reconnect_recovers_expired_call_before_new_paid_offer(call_api):
    client, attempts, scheduled, _, _, result = call_api
    operation, next_id = str(uuid4()), str(uuid4())
    path = f"{ENDPOINT}/{operation}"
    assert client.post(ENDPOINT, json=offer(operation), headers=CSRF).json()["status"] == "active"
    scheduled.clear()  # Simulate a worker restart that lost its in-process timer.
    with get_db() as db:
        db.execute("UPDATE orbit_voice_calls SET expires_at=0 WHERE operation_id=?", (operation,))
    assert client.get(path, headers=CSRF).json() == {"status": "closing", "remaining_seconds": 0}
    assert len(attempts) == 1
    result["hangups"] = [httpx.ReadTimeout("offline"), 410]
    assert client.post(ENDPOINT, json=offer(next_id), headers=CSRF).json() == {"status": "busy"}
    _, stale_retry, *retry_args = scheduled.pop(0)
    assert client.post(ENDPOINT, json=offer(next_id), headers=CSRF).json()["status"] == "active"
    stale_retry(*retry_args)
    assert client.get(path, headers=CSRF).json()["status"] == "ended"
    assert [url.rsplit("/", 1)[1] for url, _ in attempts] == ["calls", "hangup", "hangup", "calls"]


def test_restart_recovers_without_redial_and_skips_live_calls(call_api, monkeypatch):
    client, attempts, scheduled, _, _, result = call_api
    expired, live = str(uuid4()), str(uuid4())
    other = {**CSRF, "X-Fixture-User": "2"}
    assert client.post(ENDPOINT, json=offer(expired), headers=CSRF).json()["status"] == "active"
    result["location"] = "/realtime/calls/rtc_other"
    assert client.post(ENDPOINT, json=offer(live), headers=other).json()["status"] == "active"
    scheduled.clear()
    with get_db() as db:
        db.execute("UPDATE orbit_voice_calls SET expires_at=0 WHERE operation_id=?", (expired,))
    monkeypatch.setenv("ORBIT_CALL_ENABLED", "0")
    with monkeypatch.context() as absent:
        absent.delenv("ORBIT_CALL_OPENAI_API_KEY")
        orbit_call.recover_expired_calls()
    assert len(attempts) == 2
    result["hangups"] = [httpx.ReadTimeout("offline"), 410]
    orbit_call.recover_expired_calls()
    scheduled.clear()
    orbit_call.recover_expired_calls()
    orbit_call.recover_expired_calls()
    assert len(attempts) == 4
    assert all(url.endswith("/hangup") and "rtc_other" not in url for url, _ in attempts[2:])
    assert client.get(f"{ENDPOINT}/{expired}", headers=CSRF).json()["status"] == "ended"
    assert client.get(f"{ENDPOINT}/{live}", headers=other).json()["status"] == "active"


def test_disabling_new_calls_still_allows_existing_hangup(call_api, monkeypatch):
    client, attempts, *_ = call_api
    operation = str(uuid4())
    assert client.post(ENDPOINT, json=offer(operation), headers=CSRF).json()["status"] == "active"
    monkeypatch.setenv("ORBIT_CALL_ENABLED", "0")
    assert client.post(ENDPOINT, json=offer(str(uuid4())), headers=CSRF).json() == {"status": "unavailable"}
    assert client.post(f"{ENDPOINT}/{operation}/end", headers=CSRF).json() == {"status": "ended"}
    assert len(attempts) == 2 and attempts[-1][0].endswith("/hangup")


def test_cancelled_offer_with_unknown_provider_outcome_still_counts_toward_budget(call_api):
    client, attempts, _, entered, respond, result = call_api
    result["start_error"] = httpx.ReadTimeout("offline")
    with ThreadPoolExecutor(max_workers=1) as executor:
        for _ in range(6):
            entered.clear()
            respond.clear()
            operation = str(uuid4())
            pending = executor.submit(client.post, ENDPOINT, json=offer(operation), headers=CSRF)
            try:
                assert entered.wait(5)
                assert client.post(f"{ENDPOINT}/{operation}/end", headers=CSRF).json() == {"status": "closing"}
            finally:
                respond.set()
            assert pending.result(timeout=5).json() == {"status": "failed"}
            assert client.get(f"{ENDPOINT}/{operation}", headers=CSRF).json()["status"] == "cancelled"
    assert client.post(ENDPOINT, json=offer(str(uuid4())), headers=CSRF).json() == {"status": "limited"}
    assert len(attempts) == 6
