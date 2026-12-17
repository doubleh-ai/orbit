"""Exercise call authorization and lifecycle with an in-process, offline provider."""

import json
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from threading import Event
from types import SimpleNamespace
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
        db.executescript("""
            CREATE TABLE users (id INTEGER PRIMARY KEY, is_active INTEGER NOT NULL DEFAULT 1);
            INSERT INTO users(id) VALUES(1),(2);
            CREATE TABLE sessions (token_hash TEXT PRIMARY KEY, user_id INTEGER, csrf_token TEXT, expires_at INTEGER);
            INSERT INTO sessions VALUES ('fixture-primary',1,'fixture-csrf',4102444800),
                                        ('fixture-secondary',1,'second-csrf',4102444800),
                                        ('fixture-other',2,'fixture-csrf',4102444800);
        """)

    def auth(request: Request):
        user = request.headers.get("X-Fixture-User")
        if user not in ("1", "2"):
            raise HTTPException(401)
        csrf = request.headers.get(config.CSRF_HEADER)
        if request.method == "POST" and csrf not in ("fixture-csrf", "second-csrf"):
            raise HTTPException(403)
        return {"user": {"id": int(user)}, "csrf": csrf}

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


def start_budget(client, headers=CSRF):
    response = client.get(ENDPOINT + "/config", headers=headers)
    assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
    data = response.json()
    remaining, retry = data["starts_remaining"], data["retry_after_seconds"]
    assert type(remaining) is int and 0 <= remaining <= 6
    assert type(retry) is int and (0 < retry <= 3600 if not remaining else retry == 0)
    return remaining, retry


def assert_limited(client, retry=None):
    response = client.post(ENDPOINT, json=offer(str(uuid4())), headers=CSRF)
    assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
    data = response.json()
    assert type(data["retry_after_seconds"]) is int and 0 < data["retry_after_seconds"] <= 3600
    assert data == {"status": "limited", "starts_remaining": 0,
                    "retry_after_seconds": retry if retry is not None else data["retry_after_seconds"]}


def test_start_budget_read_only_until_an_explicit_offer_or_hangup(call_api, monkeypatch):
    client, attempts, scheduled, *_ = call_api
    now = 1_800_000_000.25
    monkeypatch.setattr(orbit_call, "time", SimpleNamespace(time=lambda: now))

    @contextmanager
    def read_only_db():
        with get_db() as db:
            db.execute("PRAGMA query_only=ON")
            yield db

    # A first-time config read on a fresh account must not create any tables.
    with monkeypatch.context() as read:
        read.setattr(orbit_call, "get_db", read_only_db)
        assert start_budget(client) == (6, 0)
    assert not attempts and not scheduled
    operation = str(uuid4())
    assert client.post(ENDPOINT, json=offer(operation), headers=CSRF).json()["status"] == "active"
    second = {**CSRF, config.CSRF_HEADER: "second-csrf"}
    assert client.post(ENDPOINT, json=offer(operation), headers=second).json()["status"] == "active"
    assert client.post(ENDPOINT, json=offer(str(uuid4())), headers=second).json()["status"] == "busy"
    assert start_budget(client, second) == (5, 0)
    now += 43  # Simulate an expired call whose timer was lost.
    with monkeypatch.context() as read:
        read.setattr(orbit_call, "get_db", read_only_db)
        assert start_budget(client) == start_budget(client, second) == (5, 0)
        assert start_budget(client, {**CSRF, "X-Fixture-User": "2"}) == (6, 0)
    assert len(attempts) == len(scheduled) == 1
    assert client.post(f"{ENDPOINT}/{operation}/end", headers=second).json()["status"] == "ended"
    assert start_budget(client) == (5, 0)
    assert len(attempts) == 2


def test_rolling_start_window_matches_refusal_and_refresh_at_the_exact_cutoff(call_api, monkeypatch):
    client, attempts, scheduled, _, _, result = call_api
    first = 1_800_000_000 - 2.25  # Cross a clock-hour boundary without resetting the budget.
    now = first
    monkeypatch.setattr(orbit_call, "time", SimpleNamespace(time=lambda: now))
    result.update(status=429, location="", sdp="")
    original = str(uuid4())
    for i in range(6):
        now = first + i * 10
        assert start_budget(client) == (6 - i, 0)
        operation = original if i == 0 else str(uuid4())
        assert client.post(ENDPOINT, json=offer(operation), headers=CSRF).json()["status"] == "failed"
    now += .25
    assert start_budget(client) == (0, 3550)
    assert_limited(client, 3550)
    assert start_budget(client, {**CSRF, "X-Fixture-User": "2"}) == (6, 0)
    now = first + 3599.75
    assert start_budget(client) == (0, 1)
    assert_limited(client, 1)
    now = first + 3600
    assert start_budget(client) == (1, 0)
    # Replaying the first offer returns its original receipt, not another paid attempt.
    assert client.post(ENDPOINT, json=offer(original), headers=CSRF).json()["status"] == "failed"
    assert start_budget(client) == (1, 0)
    assert len(attempts) == 6
    assert client.post(ENDPOINT, json=offer(str(uuid4())), headers=CSRF).json()["status"] == "failed"
    assert start_budget(client) == (0, 10)
    assert_limited(client, 10)
    now = first + 7200
    assert start_budget(client) == (6, 0)
    assert len(attempts) == 7 and not scheduled


def test_explicit_start_csrf_scoped_receipt_and_provider_config(call_api):
    client, attempts, scheduled, *_ = call_api
    operation = str(uuid4())
    assert client.get(ENDPOINT + "/config").status_code == 401
    settings = client.get(ENDPOINT + "/config", headers=CSRF)
    assert settings.json() == {"realtime": True, "seconds": 42, "turns": 3, "output_tokens_per_reply": 160,
                               "starts_remaining": 6, "retry_after_seconds": 0}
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
    assert start_budget(client) == (6, 0)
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
    assert_limited(client)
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
    assert start_budget(client)[0] == 0
    assert_limited(client)
    assert len(attempts) == 6


def test_reconnect_finishes_offline_hangup_without_waiting_for_the_original_deadline(call_api):
    client, attempts, scheduled, _, _, result = call_api
    old, new = str(uuid4()), str(uuid4())
    path = f"{ENDPOINT}/{old}"
    assert client.post(ENDPOINT, json=offer(old), headers=CSRF).json()["status"] == "active"
    result["hangups"] = [httpx.ReadTimeout("offline"), httpx.ReadTimeout("offline"), 410]
    assert client.post(path + "/end", headers=CSRF).json()["status"] == "closing"
    assert client.get(path, headers=CSRF).json()["remaining_seconds"] > 0
    scheduled.clear()  # The prior worker and its retry timer have gone away.
    assert client.post(ENDPOINT, json=offer(new), headers=CSRF).json() == {"status": "busy"}
    assert [url.rsplit("/", 1)[1] for url, _ in attempts] == ["calls", "hangup", "hangup"]
    assert client.post(ENDPOINT, json=offer(new), headers=CSRF).json()["status"] == "active"
    assert client.get(path, headers=CSRF).json()["status"] == "ended"
    for _, callback, *args in scheduled[:-1]:
        callback(*args)
    assert [url.rsplit("/", 1)[1] for url, _ in attempts] == ["calls", "hangup", "hangup", "hangup", "calls"]
    assert client.get(f"{ENDPOINT}/{new}", headers=CSRF).json()["status"] == "active"


def test_concurrent_end_reconnect_deadline_and_recovery_share_one_hangup(call_api, monkeypatch):
    client, attempts, scheduled, *_ = call_api
    old, new = str(uuid4()), str(uuid4())
    path = f"{ENDPOINT}/{old}"
    assert client.post(ENDPOINT, json=offer(old), headers=CSRF).json()["status"] == "active"
    _, deadline, *args = scheduled.pop()
    entered, release = Event(), Event()
    upstream = orbit_call._post

    def hold_first(url, key, **kwargs):
        if url.endswith("/hangup") and not entered.is_set():
            entered.set()
            assert release.wait(5)
        return upstream(url, key, **kwargs)

    monkeypatch.setattr(orbit_call, "_post", hold_first)
    with ThreadPoolExecutor(max_workers=1) as executor:
        pending = executor.submit(client.post, path + "/end", headers=CSRF)
        try:
            assert entered.wait(5)
            assert client.post(path + "/end", headers=CSRF).json()["status"] == "closing"
            deadline(*args)
            orbit_call.recover_expired_calls()
            assert client.post(ENDPOINT, json=offer(new), headers=CSRF).json() == {"status": "busy"}
            assert len(attempts) == 1
        finally:
            release.set()
        assert pending.result(timeout=5).json()["status"] == "ended"
    assert client.post(ENDPOINT, json=offer(new), headers=CSRF).json()["status"] == "active"
    assert [url.rsplit("/", 1)[1] for url, _ in attempts] == ["calls", "hangup", "calls"]


def test_interrupted_hangup_lease_is_recoverable_and_does_not_block_other_owners(call_api, monkeypatch):
    client, attempts, _, _, _, result = call_api
    old, replacement = str(uuid4()), str(uuid4())
    path = f"{ENDPOINT}/{old}"
    assert client.post(ENDPOINT, json=offer(old), headers=CSRF).json()["status"] == "active"

    def interrupted(*args, **kwargs):
        raise RuntimeError("interrupted before hangup completed")

    with monkeypatch.context() as stopped:
        stopped.setattr(orbit_call, "_post", interrupted)
        with pytest.raises(RuntimeError, match="interrupted"):
            client.post(path + "/end", headers=CSRF)
    orbit_call.recover_expired_calls()
    assert client.post(ENDPOINT, json=offer(replacement), headers=CSRF).json() == {"status": "busy"}
    assert len(attempts) == 1
    other = {**CSRF, "X-Fixture-User": "2"}
    result["location"] = "/realtime/calls/rtc_other"
    assert client.post(ENDPOINT, json=offer(str(uuid4())), headers=other).json()["status"] == "active"
    with get_db() as db:
        db.execute("UPDATE orbit_voice_hangups SET until_at=0 WHERE operation_id=?", (old,))
    orbit_call.recover_expired_calls()
    assert client.get(path, headers=CSRF).json()["status"] == "ended"
    assert len(attempts) == 3 and attempts[-1][0].endswith("/rtc_offline/hangup")
    with get_db() as db:
        assert not db.execute("SELECT 1 FROM orbit_voice_hangups").fetchone()


def test_cleanup_neither_interrupts_a_pending_offer_nor_refunds_the_start_budget(call_api):
    client, attempts, _, entered, respond, result = call_api
    old = str(uuid4())
    respond.clear()
    with ThreadPoolExecutor(max_workers=1) as executor:
        first = executor.submit(client.post, ENDPOINT, json=offer(old), headers=CSRF)
        try:
            assert entered.wait(5)
            orbit_call.recover_expired_calls()
            assert start_budget(client) == (5, 0)
            assert client.post(ENDPOINT, json=offer(str(uuid4())), headers=CSRF).json() == {"status": "busy"}
            assert len(attempts) == 1
        finally:
            respond.set()
        assert first.result(timeout=5).json()["status"] == "active"
    for _ in range(5):
        result["hangups"] = [httpx.ReadTimeout("offline"), 404]
        assert client.post(f"{ENDPOINT}/{old}/end", headers=CSRF).json()["status"] == "closing"
        old = str(uuid4())
        assert client.post(ENDPOINT, json=offer(old), headers=CSRF).json()["status"] == "active"
    assert client.post(f"{ENDPOINT}/{old}/end", headers=CSRF).json()["status"] == "ended"
    assert_limited(client)
    assert sum(url.endswith("/calls") for url, _ in attempts) == 6


@pytest.mark.parametrize("cause", ["logout", "expiry", "disabled"])
def test_cleanup_ends_only_the_revoked_originating_session(call_api, cause):
    client, attempts, _, _, _, result = call_api
    first, other = str(uuid4()), str(uuid4())
    other_headers = {**CSRF, "X-Fixture-User": "2"}
    assert client.post(ENDPOINT, json=offer(first), headers=CSRF).json()["status"] == "active"
    result["location"] = "/realtime/calls/rtc_other"
    assert client.post(ENDPOINT, json=offer(other), headers=other_headers).json()["status"] == "active"
    with get_db() as db:
        db.execute("DELETE FROM sessions WHERE token_hash='fixture-secondary'")
    orbit_call.recover_expired_calls()
    assert len(attempts) == 2
    with get_db() as db:
        if cause == "logout":
            db.execute("DELETE FROM sessions WHERE token_hash='fixture-primary'")
            db.execute("INSERT INTO sessions VALUES('new-session',1,'new-csrf',4102444800)")
        elif cause == "expiry":
            db.execute("UPDATE sessions SET expires_at=0 WHERE token_hash='fixture-primary'")
        else:
            db.execute("UPDATE users SET is_active=0 WHERE id=1")
    orbit_call.recover_expired_calls()
    orbit_call.recover_expired_calls()
    assert len(attempts) == 3 and attempts[-1][0].endswith("/rtc_offline/hangup")
    assert client.get(f"{ENDPOINT}/{other}", headers=other_headers).json()["status"] == "active"
    with get_db() as db:
        assert not db.execute("SELECT 1 FROM orbit_voice_origins WHERE operation_id=?", (first,)).fetchone()


def test_logout_during_offer_never_releases_a_late_provider_answer(call_api):
    client, attempts, _, entered, respond, _ = call_api
    operation = str(uuid4())
    respond.clear()
    with ThreadPoolExecutor(max_workers=1) as executor:
        pending = executor.submit(client.post, ENDPOINT, json=offer(operation), headers=CSRF)
        try:
            assert entered.wait(5)
            with get_db() as db:
                db.execute("DELETE FROM sessions WHERE token_hash='fixture-primary'")
        finally:
            respond.set()
        assert pending.result(timeout=5).json() == {"status": "failed"}
    assert [url.rsplit("/", 1)[1] for url, _ in attempts] == ["calls", "hangup"]


def test_other_session_may_reconnect_only_after_revoked_call_is_closed(call_api):
    client, attempts, _, _, _, result = call_api
    old, new = str(uuid4()), str(uuid4())
    second = {**CSRF, config.CSRF_HEADER: "second-csrf"}
    assert client.post(ENDPOINT, json=offer(old), headers=CSRF).json()["status"] == "active"
    assert client.post(ENDPOINT, json=offer(new), headers=second).json() == {"status": "busy"}
    with get_db() as db:
        db.execute("DELETE FROM sessions WHERE token_hash='fixture-primary'")
    result["hangups"] = [httpx.ReadTimeout("offline"), 410]
    assert client.post(ENDPOINT, json=offer(new), headers=second).json() == {"status": "busy"}
    assert client.post(ENDPOINT, json=offer(new), headers=second).json()["status"] == "active"
    assert [url.rsplit("/", 1)[1] for url, _ in attempts] == ["calls", "hangup", "hangup", "calls"]


def test_pre_upgrade_unbound_call_still_uses_its_original_deadline(call_api):
    client, attempts, *_ = call_api
    operation = str(uuid4())
    with get_db() as db:
        db.execute(orbit_call._SCHEMA)
        db.execute("INSERT INTO orbit_voice_calls VALUES(?,1,'active',1,4102444800,'rtc_legacy')", (operation,))
        db.execute("DELETE FROM sessions WHERE token_hash='fixture-secondary'")
    orbit_call.recover_expired_calls()
    assert client.post(ENDPOINT, json=offer(str(uuid4())), headers=CSRF).json() == {"status": "busy"}
    assert not attempts
    with get_db() as db:
        db.execute("UPDATE orbit_voice_calls SET expires_at=0 WHERE operation_id=?", (operation,))
    orbit_call.recover_expired_calls()
    assert len(attempts) == 1 and attempts[0][0].endswith("/rtc_legacy/hangup")
