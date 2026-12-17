"""Exercise SSE handoff, cancellation and receipts against the same SQLite transactions as chat."""

import asyncio
import json
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from threading import Event
from time import monotonic, sleep
from uuid import uuid4

import pytest
from starlette.requests import ClientDisconnect

from server import app as api, db
from test_chat_delegation import gear
from test_orbit_api import app, owner, register  # noqa: F401
from test_workspace_tools import gateway


def jobs(client):
    response = client.get("/api/chat/jobs")
    assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
    return response.json()["jobs"]


def payload():
    return {"single_agent": True, "request_id": uuid4().hex, "cabin": "work",
            "message": "明早抽半小时核对交接单，顺手列个待办。"}


def pause_model(owner, monkeypatch):
    state = gear(owner, "autopilot")
    day = (date.fromisoformat(state["today"]) + timedelta(days=1)).isoformat()
    entered, release = Event(), Event()

    def handle(*args):
        entered.set()
        assert release.wait(6)
        return {"kind": "schedule", "title": "核对交接单", "date": day, "duration": 30,
                "earliest": "09:00", "latest": "12:00", "flexible": True, "shift": True}

    return entered, release, gateway(monkeypatch, handle)


def test_job_uses_one_model_call_and_one_receipt(app, owner, monkeypatch):
    body = payload()
    key = body["request_id"]
    other = register(app, "unrelated-user")
    entered, release, calls = pause_model(owner, monkeypatch)
    try:
        with ThreadPoolExecutor() as pool:
            stream = pool.submit(owner.post, "/api/chat/stream", body)
            try:
                assert entered.wait(4)
                current, = jobs(owner)
                assert current["request_id"] == key and current["cabin"] == "work"
                assert current["status"] == "running" and current["stage"] == "understanding"
                assert not current["background"] and current["message_id"] is None
                assert body["message"] not in str(current)
                assert not jobs(other)
                assert other.post(f"/api/chat/jobs/{key}/background").json() == {"status": "pending"}
                assert not jobs(owner)[0]["background"]
                for path in ("stream", "send"):
                    assert owner.post("/api/chat/" + path, body).status_code == 409
                assert owner.post(f"/api/chat/jobs/{key}/background").json() == {"status": "running"}
            finally:
                release.set()
            events = [json.loads(line[6:]) for line in stream.result().text.splitlines() if line.startswith("data: ")]
        assert events[-1]["type"] == "done" and len(calls) == 1
        final, = jobs(owner)
        assert final["status"] == final["stage"] == "done" and final["background"]
        mid = final["message_id"]
        assert mid == events[-1]["messages"][-1]["id"]
        assert owner.get(f"/api/chat/messages/{mid}").json()["id"] == mid
        assert not jobs(other) and other.get(f"/api/chat/messages/{mid}").status_code == 404
        other.post(f"/api/chat/jobs/{key}/ack")
        assert jobs(owner) == [final]
        assert owner.post(f"/api/chat/requests/{key}/cancel").json() == {"status": "committed"}
        assert '"replayed": true' in owner.post("/api/chat/stream", body).text
        assert len(calls) == 1
        assert owner.post(f"/api/chat/jobs/{key}/ack").json() == {"status": "acknowledged"}
        owner.post(f"/api/chat/jobs/{key}/background")
        assert not jobs(owner)
    finally:
        other.close()


@pytest.mark.parametrize("stop", [True, False])
def test_late_worker_cannot_commit_after_stop_or_stale_lease(owner, monkeypatch, stop):
    body = payload()
    key = body["request_id"]
    entered, release, _ = pause_model(owner, monkeypatch)
    assert owner.post(f"/api/chat/jobs/{key}/background").json() == {"status": "pending"}
    assert not jobs(owner)
    with ThreadPoolExecutor() as pool:
        stream = pool.submit(owner.post, "/api/chat/stream", body)
        try:
            assert entered.wait(4) and jobs(owner)[0]["background"]
            if stop:
                assert owner.post(f"/api/chat/requests/{key}/cancel").json() == {"status": "cancelled"}
            else:
                with db.get_db() as conn:
                    conn.execute("UPDATE chat_jobs SET updated_at=1")
            state = "cancelled" if stop else "failed"
            assert jobs(owner)[0]["status"] == state
        finally:
            release.set()
        assert '"type": "error"' in stream.result().text
    assert jobs(owner)[0]["status"] == state
    with db.get_db() as conn:
        assert not conn.execute("SELECT id FROM tasks WHERE title_zh='核对交接单'").fetchone()
        assert not conn.execute("SELECT id FROM agent_messages WHERE content_zh=?", (body["message"],)).fetchone()
        conn.execute("UPDATE chat_jobs SET updated_at=1")
    assert not jobs(owner)


@pytest.mark.parametrize("broken_pipe", [True, False])
def test_lost_client_before_first_event_still_has_a_result(owner, monkeypatch, broken_pipe):
    body = payload()
    entered, release, calls = pause_model(owner, monkeypatch)
    async def send(message):
        if broken_pipe:
            raise BrokenPipeError()

    try:
        if broken_pipe:
            user = owner.get("/api/me").json()["user"]
            response = api.chat_stream(api.ChatSend(**body), {"user": user})
            with pytest.raises(ClientDisconnect):
                asyncio.run(response({"type": "http", "asgi": {"spec_version": "2.4"}}, None, send))
        else:
            # ASGI 2.3 (uvicorn) signals disconnect on receive, through the whole middleware stack.
            req = owner.c.build_request("POST", "/api/chat/stream", json=body, headers=owner.h())
            scope = {"type": "http", "asgi": {"spec_version": "2.3"}, "method": "POST", "path": req.url.path,
                     "headers": [(name.lower(), value) for name, value in req.headers.raw],
                     "query_string": b"", "client": ("127.0.0.1", 12345)}
            body_sent = False

            async def receive():
                nonlocal body_sent
                if not body_sent:
                    body_sent = True
                    return {"type": "http.request", "body": req.content}
                return {"type": "http.disconnect"}

            asyncio.run(api.app(scope, receive, send))
        assert entered.wait(4)
        assert jobs(owner)[0]["background"]
    finally:
        release.set()
    deadline = monotonic() + 5
    while monotonic() < deadline and jobs(owner)[0]["status"] == "running":
        sleep(0.02)
    result, = jobs(owner)
    assert result["status"] == "done" and result["message_id"] and len(calls) == 1
    with db.get_db() as conn:
        conn.execute("UPDATE agent_messages SET project_id=NULL, meta_json=? WHERE id=?",
                     ('{"scope_project":999999}', result["message_id"]))
    assert not jobs(owner)


def test_failed_result_never_exposes_exception_or_prompt(owner, monkeypatch, caplog):
    body = payload()
    key = body["request_id"]

    def fail(*args, **kwargs):
        kwargs["on_stage"]("secret-result")
        raise ValueError("private-exception")

    monkeypatch.setattr(api, "_finish_chat", fail)
    assert '"type": "error"' in owner.post("/api/chat/stream", body).text
    assert not jobs(owner)
    assert owner.post(f"/api/chat/jobs/{key}/background").json() == {"status": "failed"}
    failed, = jobs(owner)
    assert failed["status"] == "failed" and failed["message_id"] is None
    with db.get_db() as conn:
        stored = str(tuple(conn.execute("SELECT * FROM chat_jobs").fetchone()))
        for secret in ("secret-result", "private-exception", body["message"]):
            assert secret not in stored and secret not in str(failed) and secret not in caplog.text
    assert owner.post("/api/chat/stream", dict(body, message="a different task")).status_code == 409


def test_foreground_cancel_then_socket_disconnect_stays_quiet(owner, monkeypatch):
    entered, release, _ = pause_model(owner, monkeypatch)
    body = payload()
    key = body["request_id"]
    with ThreadPoolExecutor() as pool:
        stream = pool.submit(owner.post, "/api/chat/stream", body)
        try:
            assert entered.wait(4)
            assert owner.post(f"/api/chat/requests/{key}/cancel").json() == {"status": "cancelled"}
            owner.post(f"/api/chat/jobs/{key}/background")
            assert jobs(owner) == []
        finally:
            release.set()
        assert '"type": "error"' in stream.result().text
    assert not jobs(owner)


def test_late_background_and_cancel_before_start(owner):
    body = payload()
    key = body["request_id"]
    assert '"type": "done"' in owner.post("/api/chat/stream", body).text
    assert not jobs(owner)
    assert owner.post(f"/api/chat/jobs/{key}/background").json() == {"status": "done"}
    assert jobs(owner)[0]["request_id"] == key
    other = payload()
    rid = other["request_id"]
    assert owner.post(f"/api/chat/jobs/{rid}/background").json() == {"status": "pending"}
    assert owner.post(f"/api/chat/requests/{rid}/cancel").json() == {"status": "cancelled"}
    assert owner.post("/api/chat/stream", other).status_code == 409
    assert [job["request_id"] for job in jobs(owner)] == [key]


def test_only_idempotent_non_temporary_unified_chat_is_tracked(owner):
    for extra in ({"temporary": True}, {"single_agent": False}, {"request_id": None}):
        assert owner.post("/api/chat/stream", {**payload(), **extra}).status_code == 200
    assert not jobs(owner)
    with db.get_db() as conn:
        assert not conn.execute("SELECT 1 FROM chat_jobs").fetchone()
    assert owner.post("/api/chat/jobs/no/background").status_code == 422
    assert owner.post("/api/chat/jobs/no/ack").status_code == 422
