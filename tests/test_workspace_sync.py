"""Authenticated idle stream behavior with a synthetic clock, never a real server."""
import asyncio
import json
from types import SimpleNamespace

from starlette.requests import Request

from server import app as orbit, config
from test_orbit_api import app, owner  # noqa: F401


def test_stream_heartbeat_and_session_expiry(owner, monkeypatch):
    uid = owner.get("/api/me").json()["user"]["id"]
    name = config.SESSION_COOKIE
    cookie = owner.c.cookies[name]
    request = Request({"type": "http", "method": "GET",
                       "headers": [(b"cookie", f"{name}={cookie}".encode())]})

    async def connected():
        return False

    monotonic = 0

    async def advance(seconds):
        nonlocal monotonic
        monotonic += seconds

    async def inspect():
        response = await orbit.events(request, {"user": {"id": uid}})
        assert response.headers["x-accel-buffering"] == "no"
        frames = response.body_iterator
        first = json.loads((await anext(frames)).removeprefix("data: "))
        assert first["heartbeat"] and monotonic == 0
        assert first == json.loads((await anext(frames)).removeprefix("data: "))
        assert monotonic == 20
        orbit.bump()
        assert json.loads((await anext(frames)).removeprefix("data: "))["revision"] != first["revision"]
        assert monotonic == 22
        assert owner.post("/api/auth/logout").status_code == 200
        assert await anext(frames, None) is None
        assert monotonic == 40

    with monkeypatch.context() as isolated:
        isolated.setattr(request, "is_disconnected", connected)
        isolated.setattr(orbit, "time", SimpleNamespace(monotonic=lambda: monotonic, time=orbit.time.time))
        isolated.setattr(orbit, "asyncio", SimpleNamespace(sleep=advance, to_thread=asyncio.to_thread))
        asyncio.run(inspect())
