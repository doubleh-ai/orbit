"""Read-only Ops checks. A reachable provider does not imply a successful user flow."""

import json
import time
from concurrent.futures import ThreadPoolExecutor, wait

import httpx

from . import google_link, orbit_call

_GOOGLE = {
    "token": google_link.TOKEN,
    "identity": google_link.USER,
    "calendar": "https://www.googleapis.com/discovery/v1/apis/calendar/v3/rest",
    "drive": "https://www.googleapis.com/discovery/v1/apis/drive/v3/rest",
    "gmail": "https://gmail.googleapis.com/$discovery/rest?version=v1",
    "sheets": "https://sheets.googleapis.com/$discovery/rest?version=v4",
}
_VERSIONS = {"calendar": "v3", "drive": "v3", "gmail": "v1", "sheets": "v4"}
_MODELS = {
    "model": orbit_call._MODEL,
    "transcription": orbit_call._session("en")["audio"]["input"]["transcription"]["model"],
}
_POOL = ThreadPoolExecutor(max_workers=6, thread_name_prefix="orbit-integration")
_DEADLINE = 12


def _matches(name: str, response: httpx.Response, data: bytes) -> bool:
    # GET never exchanges a token. Google rejects this method and requires a
    # bearer token for userinfo. A proxy's generic error page proves neither.
    if name == "token":
        server = response.headers.get("server", "").lower()
        return (server in {"esf", "scaffolding on httpserver2", "gse"}
                or b"www.google.com/images/errors/" in data
                or b"//www.google.com/" in data and b"/token" in data)
    challenge = response.headers.get("www-authenticate", "").lower()
    if name == "identity" and challenge.startswith('bearer realm="https://accounts.google.com/"'):
        return True
    if response.headers.get("content-type", "").split(";")[0].strip().lower() != "application/json":
        return False
    body = json.loads(data)
    if not isinstance(body, dict):
        return False
    if name == "identity":
        error = body.get("error")
        return (error in ("invalid_request", "invalid_token")
                or isinstance(error, dict) and error.get("code") == 401
                and error.get("status") == "UNAUTHENTICATED"
                and "https://developers.google.com/" in str(error.get("message", "")))
    if "error" in body:
        return False
    if name in _MODELS:
        return body.get("object") == "model" and body.get("id") == _MODELS[name]
    return (body.get("kind") == "discovery#restDescription"
            and body.get("name") == name and body.get("version") == _VERSIONS[name])


def _check(name: str, key: str, deadline: float) -> bool:
    if time.monotonic() >= deadline:
        return False
    headers = {"Accept-Encoding": "identity"}
    if name in _MODELS:
        url = "https://api.openai.com/v1/models/" + _MODELS[name]
        headers["Authorization"] = "Bearer " + key
    else:
        url = _GOOGLE[name]
    expected = {"token": (404, 405), "identity": (401,)}.get(name, (200,))
    limit = 2_000_000 if name in _VERSIONS else 32_768
    try:
        # Use the same environment proxies as the application. Separate clients
        # prevent cross-request cookies, and no redirect can receive the key.
        with httpx.stream("GET", url, headers=headers, follow_redirects=False,
                          trust_env=True, timeout=6) as response:
            if response.status_code not in expected:
                return False
            if response.headers.get("content-encoding", "identity").lower() != "identity":
                return False
            if int(response.headers.get("content-length", "0")) > limit:
                return False
            data = bytearray()
            for chunk in response.iter_bytes():
                if time.monotonic() >= deadline or len(data) + len(chunk) > limit:
                    return False
                data.extend(chunk)
            return _matches(name, response, data)
    except (httpx.HTTPError, OSError, ValueError, RecursionError, ImportError):
        # Keep provider text, proxy configuration and exception details private.
        return False


def probe(service: str, api_key: str = "") -> dict:
    """Return only time and per-endpoint flags. Never open a call or access user data."""
    if service not in ("google", "voice"):
        raise ValueError("Unknown integration")
    names = _MODELS if service == "voice" else _GOOGLE
    items = dict.fromkeys(names, False)
    key = api_key if service == "voice" else ""
    if service == "google" or (key and key.isascii() and key.isprintable() and " " not in key):
        deadline = time.monotonic() + _DEADLINE
        jobs = {_POOL.submit(_check, name, key, deadline): name for name in names}
        done, pending = wait(jobs, timeout=_DEADLINE)
        for job in pending:
            job.cancel()
        for job in done:
            if job.exception() is None:
                items[jobs[job]] = job.result()
    return {"at": int(time.time()), "ok": all(items.values()), "items": items}
