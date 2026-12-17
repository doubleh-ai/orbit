"""Gmail previews use synthetic responses and the real isolated session and grant store."""
import base64
from concurrent.futures import ThreadPoolExecutor
import json
import re
from threading import Event

import httpx
import pytest

from server import google_link as gl, google_workspace as gw
from server.db import get_db
from test_google_workspace import client, connect, oauth_devices  # noqa: F401


URL = "/api/google/mail"
VIEW = "a" * 32


def part(text, mime="text/plain", charset="utf-8", **extra):
    data = base64.urlsafe_b64encode(text.encode(charset)).decode().rstrip("=")
    return {"mimeType": mime, "headers": [{"name": "Content-Type", "value": f'{mime}; charset="{charset}"'}],
            "body": {"data": data}, **extra}


def authorize(reader):
    ctx = {"user": reader.get("/api/me").json()["user"], "csrf": reader.headers["X-Orbit-CSRF"]}
    with get_db() as db:
        gl.save(db, ctx, "mail", {"sub": "fixture", "email": "fixture@example.invalid"},
                {"access_token": "fixture", "expiry": gl.now() + 3600}, 0, False)


@pytest.fixture
def mail(oauth_devices, monkeypatch):
    reader, other = oauth_devices
    authorize(reader)
    source = {"rows": [{"id": "provider-one"}, {"id": "provider-two"}],
              "body": {"payload": part("QA812 changed to 13:40")}, "calls": []}

    def remote(method, url, params, **kw):
        assert method == "GET" and url.startswith(gw.MAIL)
        source["calls"].append((url, params))
        if url == gw.MAIL:
            reply = {"messages": source["rows"]}
        else:
            mid = url.split("/")[-1]
            if params["format"] == "metadata":
                reply = {"id": mid, "payload": {"headers": [
                    {"name": "Subject", "value": "=?UTF-8?B?6Iiq54+t5pS5562+?="},
                    {"name": "FROM", "value": "Example Airline <test@example.invalid>"},
                    {"name": "Received", "value": "unused-header"},
                ]}, "snippet": "private-snippet"}
            else:
                assert params["format"] == "full"
                reply = {"id": mid, **source["body"]}
        return json.dumps(reply).encode()

    monkeypatch.setattr(gl, "request", remote)
    return reader, other, source


def listing(device, **kwargs):
    return device.post(URL, json=kwargs).raise_for_status().json()


@pytest.fixture
def mail_http(oauth_devices, monkeypatch):
    """Exercise query encoding, HTTP failures and decoding with an isolated transport."""
    reader, _ = oauth_devices
    authorize(reader)
    replies, calls = [], []

    def send(request):
        assert request.method == "GET" and request.url.host == "gmail.googleapis.com"
        calls.append(request.url)
        reply = replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply

    with httpx.Client(transport=httpx.MockTransport(send)) as remote:
        monkeypatch.setattr(gl.httpx, "stream", remote.stream)
        yield reader, replies, calls


def test_disappeared_header_does_not_block_remaining_mail(mail_http):
    reader, replies, calls = mail_http
    replies.extend([
        httpx.Response(200, json={"messages": [{"id": "gone"}, {"id": "available"}]}),
        httpx.Response(404),
        httpx.Response(200, json={"id": "available", "payload": {"headers": [
            {"name": "Subject", "value": "QA812"},
        ]}}),
        httpx.Response(200, json={"id": "available", "payload": part("QA812 updated time")}),
        httpx.Response(404),
    ])
    result = listing(reader, view=VIEW)
    assert [row["subject"] for row in result["matches"]] == ["QA812"]
    assert len(calls) == 3 and calls[0].params["fields"] == "messages(id)"
    for url in calls[1:]:
        assert url.params["format"] == "metadata"
        assert url.params.get_list("metadataHeaders") == ["Subject", "From"]
    choice = {"view": VIEW, "message": result["matches"][0]["id"]}
    assert listing(reader, **choice)["text"] == "QA812 updated time"
    assert listing(reader, **choice, check=True)["valid"]
    # Losing the selected body must invalidate the selection, never open another message.
    assert reader.post(URL, json=choice).status_code == 409
    assert reader.post(URL, json={**choice, "check": True}).status_code == 409
    assert reader.post(URL, json=choice).status_code == 409
    assert len(calls) == 5 and all(url.path.endswith("/available") for url in calls[3:])


def test_disappeared_headers_require_refresh_but_empty_search_is_valid(mail_http):
    reader, replies, calls = mail_http
    replies.extend([
        httpx.Response(200, json={"messages": [{"id": "gone"}, {"id": "gone"}]}),
        httpx.Response(404),
        httpx.Response(200, json={}),
    ])
    assert reader.post(URL, json={"view": VIEW}).status_code == 409
    assert listing(reader, view=VIEW)["matches"] == []
    assert len(calls) == 3 and not replies


def test_empty_partial_list_response_is_not_a_gateway_failure(mail_http):
    reader, replies, calls = mail_http
    replies.extend([
        httpx.Response(204),
        httpx.Response(200, content=b""),
        httpx.Response(200, json={"messages": [{"id": "available"}]}),
        httpx.Response(204),
    ])
    assert listing(reader, view=VIEW)["matches"] == []
    # A truncated response or missing metadata must never count as a successful empty search.
    assert reader.post(URL, json={"view": VIEW}).status_code == 502
    assert reader.post(URL, json={"view": VIEW}).status_code == 502
    assert len(calls) == 4


@pytest.mark.parametrize("status,expected", [(401, 403), (403, 403), (429, 429)])
def test_header_failure_is_not_a_partial_success(mail_http, status, expected):
    reader, replies, calls = mail_http
    replies.extend([
        httpx.Response(200, json={"messages": [{"id": "one"}, {"id": "two"}]}),
        httpx.Response(200, json={"id": "one", "payload": {"headers": []}}),
        httpx.Response(status),
    ])
    response = reader.post(URL, json={"view": VIEW})
    assert response.status_code == expected and "matches" not in response.json()
    assert len(calls) == 3


def test_older_trip_is_explicit_one_header_then_one_selected_body(mail_http):
    reader, replies, calls = mail_http
    replies.extend([
        httpx.Response(204),
        httpx.Response(200, json={"messages": [{"id": "first"}, {"id": "second"}]}),
        httpx.Response(200, json={"id": "first", "payload": {"headers": []}}),
        httpx.Response(200, json={"id": "first", "payload": part("Flight change")}),
    ])
    assert listing(reader, view=VIEW)["matches"] == []
    assert len(calls) == 1 and "newer_than:30d" in calls[0].params["q"]
    older = listing(reader, view=VIEW, older_trip=True)
    assert len(calls) == 3 and len(older["matches"]) == 1
    assert calls[1].params["maxResults"] == "1"
    assert "older_than:30d" in calls[1].params["q"] and "subject:flight" in calls[1].params["q"]
    assert calls[2].params["format"] == "metadata"
    selected = {"view": VIEW, "message": older["matches"][0]["id"]}
    assert reader.post(URL, json={**selected, "older_trip": True}).status_code == 422
    assert listing(reader, **selected)["text"] == "Flight change"
    assert len(calls) == 4 and calls[-1].path.endswith("/first")


def test_revocation_during_missing_last_header_never_publishes_the_first(mail, monkeypatch):
    reader, other, _ = mail
    remote = gl.request

    def replaced(method, url, **kw):
        if url.endswith("/provider-two"):
            authorize(other)
            raise gl.GoogleUnavailable(404)
        return remote(method, url, **kw)

    monkeypatch.setattr(gl, "request", replaced)
    response = reader.post(URL, json={"view": VIEW})
    assert response.status_code == 403 and "matches" not in response.json()


@pytest.mark.parametrize("stage,reason", [
    ("list", 404), ("metadata", 400), ("metadata", 503),
    ("metadata", "timeout"), ("list", "decode"), ("open", 500),
])
def test_mail_provider_diagnostic_has_no_request_or_content(mail_http, caplog, stage, reason):
    reader, replies, _ = mail_http
    body = {"view": VIEW}
    if stage != "list":
        replies.append(httpx.Response(200, json={"messages": [{"id": "private-id"}]}))
    if stage == "open":
        replies.append(httpx.Response(200, json={"id": "private-id", "payload": {"headers": []}}))
        body["message"] = listing(reader, view=VIEW)["matches"][0]["id"]
    replies.append(httpx.ReadTimeout("private-data") if reason == "timeout" else
                   httpx.Response(200 if reason == "decode" else reason, text="private-data"))
    response = reader.post(URL, json=body)
    assert response.status_code == 502 and not replies
    assert f"gmail stage={stage} reason={reason}" in caplog.text
    for value in ("private-id", "private-data", "newer_than", "Bearer", "fixture@example.invalid"):
        assert value not in caplog.text and value not in response.text


def test_list_only_six_headers_open_one_message_and_never_store_content(mail):
    reader, other, source = mail
    source["rows"] = [{"id": f"provider-{n}"} for n in range(9)]
    result = listing(reader, view=VIEW)
    assert len(result["matches"]) == 6
    assert len(source["calls"]) == 7
    query = source["calls"][0][1]
    assert "newer_than:30d" in query["q"] and query["maxResults"] == 6 and query["fields"] == "messages(id)"
    for _, params in source["calls"][1:]:
        assert params == {"format": "metadata", "metadataHeaders": ["Subject", "From"], "fields": "id,payload/headers"}
    row = result["matches"][4]
    assert row["subject"] == "航班改签" and row["from"].startswith("Example Airline")
    assert all(value not in str(result) for value in ("provider-", "unused-header", "private-snippet", "QA812"))
    choice = {"message": row["id"]}
    assert other.post(URL, json=choice).status_code == 409
    assert reader.post(URL, json={"message": "provider-4"}).status_code == 403
    opened = reader.post(URL, json=choice)
    assert opened.json() == {"text": "QA812 changed to 13:40", "expires": result["expires"]}
    assert opened.headers["cache-control"] == "no-store"
    assert listing(reader, **choice, check=True) == {"valid": True, "expires": result["expires"]}
    assert source["calls"][7:] == [(gw.MAIL + "/provider-4", {"format": "full", "fields": "id,payload,snippet"})]
    with get_db() as db:
        grant = db.execute("SELECT * FROM google_grants WHERE kind='mail'").fetchone()
        rows = db.execute("SELECT * FROM google_cache WHERE generation=?", (grant["generation"],)).fetchall()
        assert len(rows) == 1 and "provider-4" not in rows[0]["value"]
        saved = gl.unseal(rows[0]["value"], False)
        assert set(saved) == {"choices", "expires", "opened"}
        assert saved["opened"] == gl.digest(row["id"])
        assert saved["expires"] == result["expires"]
        assert list(saved["choices"]) == [gl.digest(match["id"]) for match in result["matches"]]
        assert list(saved["choices"].values()) == [f"provider-{n}" for n in range(6)]
        assert all(match["id"] not in str(saved) for match in result["matches"])


def test_only_the_last_successfully_opened_message_can_be_saved(mail):
    reader, _, source = mail
    result = listing(reader, view=VIEW)
    first, second = ({"message": row["id"]} for row in result["matches"])

    def check(choice, valid):
        before = len(source["calls"])
        response = reader.post(URL, json={**choice, "check": True})
        if valid:
            # Older clients infer the view from the ticket and expect this exact response.
            assert response.raise_for_status().json() == {"valid": True, "expires": result["expires"]}
        else:
            assert response.status_code == 409 and "source_key" not in response.text
        assert len(source["calls"]) == before

    check(first, False)
    listing(reader, **first)
    check(first, True)
    check(second, False)
    listing(reader, **second)
    check(first, False)
    check(second, True)
    source["body"] = {"payload": part("", body={"attachmentId": "not-a-body"})}
    assert reader.post(URL, json=first).status_code == 502
    check(first, False)
    check(second, False)


@pytest.mark.parametrize("same_message", [False, True])
def test_new_body_request_invalidates_previous_check_and_supersedes_late_reply(mail, monkeypatch, same_message):
    reader, _, _ = mail
    first, second = ({"message": row["id"], "view": VIEW} for row in listing(reader, view=VIEW)["matches"])
    listing(reader, **first)
    assert listing(reader, **first, check=True)["valid"]
    remote = gl.request
    entered, release = Event(), Event()

    def delayed(*args, **kwargs):
        if kwargs["params"].get("format") == "full" and not entered.is_set():
            entered.set()
            assert release.wait(5)
        return remote(*args, **kwargs)

    monkeypatch.setattr(gl, "request", delayed)
    with ThreadPoolExecutor(max_workers=1) as pool:
        pending = pool.submit(reader.post, URL, json=second)
        try:
            assert entered.wait(5)
            for choice in (first, second):
                assert reader.post(URL, json={**choice, "check": True}).status_code == 409
            newest = second if same_message else first
            assert listing(reader, **newest)["text"].startswith("QA812")
        finally:
            release.set()
        late = pending.result(timeout=5)
    assert late.status_code == 409 and "QA812" not in late.text
    assert listing(reader, **newest, check=True)["valid"]
    older = first if same_message else second
    assert reader.post(URL, json={**older, "check": True}).status_code == 409


def test_explicit_view_cannot_open_or_validate_another_tabs_choice(mail):
    reader, _, source = mail
    first, second = ({"message": listing(reader, view=view)["matches"][0]["id"], "view": view}
                     for view in (VIEW, "b" * 32))
    for choice in (first, second):
        listing(reader, **choice)
    source["calls"].clear()
    for check in (False, True):
        reply = reader.post(URL, json={**first, "view": second["view"], "check": check})
        assert reply.status_code == 409 and "source_key" not in reply.text and "QA812" not in reply.text
    for choice in (first, second):
        assert listing(reader, **choice, check=True)["valid"]
    assert not source["calls"]


def test_source_key_tracks_the_same_provider_message_across_lists_tabs_sessions_and_reauthorization(mail):
    reader, other, source = mail

    def open_and_check(device, view, index=0):
        result = listing(device, view=view)
        choice = {"message": result["matches"][index]["id"], "view": view}
        # The two messages have identical bodies and headers but distinct provider IDs.
        assert listing(device, **choice) == {"text": "QA812 changed to 13:40", "expires": result["expires"]}
        before = len(source["calls"])
        checked = listing(device, **choice, check=True)
        assert len(source["calls"]) == before
        key = checked["source_key"]
        assert re.fullmatch("[0-9a-f]{64}", key)
        assert checked == {"valid": True, "expires": result["expires"], "source_key": key}
        return key

    original = open_and_check(reader, VIEW)
    assert open_and_check(reader, VIEW, 1) != original
    assert open_and_check(reader, VIEW) == original
    assert open_and_check(reader, "b" * 32) == original
    assert open_and_check(other, VIEW) == original
    authorize(other)
    assert open_and_check(reader, VIEW) == original


def test_refresh_invalidates_only_that_view_and_old_tickets_expire_without_network(mail, monkeypatch):
    reader, _, source = mail
    at = gl.now()
    monkeypatch.setattr(gl, "now", lambda: at)
    old = listing(reader, view=VIEW)
    assert old["expires"] == at + 600
    other = listing(reader, view="b" * 32)
    latest = listing(reader, view=VIEW)
    assert "QA812" in listing(reader, message=other["matches"][1]["id"])["text"]
    assert "QA812" in listing(reader, message=latest["matches"][0]["id"])["text"]
    source["calls"].clear()
    for check in (False, True):
        assert reader.post(URL, json={"message": old["matches"][0]["id"], "check": check}).status_code == 409
    assert reader.post(URL, json={"revision": "0" * 24}).status_code == 409
    at += 600
    for check in (False, True):
        assert reader.post(URL, json={"message": latest["matches"][0]["id"], "check": check}).status_code == 409
    assert not source["calls"]


def test_late_search_cannot_load_more_headers_or_replace_newer_choices(mail, monkeypatch):
    reader, _, source = mail
    remote = gl.request
    entered, release = Event(), Event()

    def delayed(method, url, **kwargs):
        if url == gw.MAIL and not entered.is_set():
            entered.set()
            assert release.wait(5)
            return b'{"messages":[{"id":"superseded"}]}'
        return remote(method, url, **kwargs)

    monkeypatch.setattr(gl, "request", delayed)
    with ThreadPoolExecutor(max_workers=1) as pool:
        pending = pool.submit(reader.post, URL, json={"view": VIEW})
        try:
            assert entered.wait(5)
            newest = listing(reader, view=VIEW)
        finally:
            release.set()
        assert pending.result(timeout=5).status_code == 409
    assert listing(reader, message=newest["matches"][0]["id"])["text"].startswith("QA812")
    assert all("superseded" not in url for url, _ in source["calls"])


@pytest.mark.parametrize("change", ["refresh", "pause", "expiry", "logout"])
def test_recheck_before_returning_inflight_private_body(mail, monkeypatch, change):
    reader, other, source = mail
    at = gl.now()
    monkeypatch.setattr(gl, "now", lambda: at)
    choice = {"message": listing(reader)["matches"][0]["id"]}
    remote = gl.request
    entered, release = Event(), Event()

    def delayed(*args, **kwargs):
        if kwargs["params"].get("format") == "full":
            entered.set()
            assert release.wait(5)
        return remote(*args, **kwargs)

    monkeypatch.setattr(gl, "request", delayed)
    with ThreadPoolExecutor(max_workers=1) as pool:
        pending = pool.submit(reader.post, URL, json=choice)
        try:
            assert entered.wait(5)
            if change == "refresh":
                listing(reader)
            elif change == "pause":
                for action in ("pause", "resume"):
                    other.post("/api/google/manage", json={"kind": "mail", "action": action}).raise_for_status()
            elif change == "logout":
                reader.post("/api/auth/logout").raise_for_status()
            else:
                at += 600
        finally:
            release.set()
        reply = pending.result(timeout=5)
    assert reply.status_code in (403, 409) and "QA812" not in reply.text
    source["calls"].clear()
    assert reader.post(URL, json={**choice, "check": True}).status_code in (401, 403, 409)
    assert not source["calls"]


def test_demo_revocation_blocks_save_validation_and_new_grant_has_no_old_selections(client):
    connect(client, "mail")
    revision = client.get("/api/google/status").json()["grants"][0]["revision"]
    eligible = listing(client, view=VIEW, revision=revision)
    token = next(row["id"] for row in eligible["matches"] if "QA812" in row["subject"])
    assert "QA812" in listing(client, message=token, revision=revision)["text"]
    client.post("/api/google/manage", json={"action": "disconnect"}).raise_for_status()
    assert client.post(URL, json={"message": token, "check": True}).status_code == 403
    connect(client, "mail")
    assert client.post(URL, json={"message": token}).status_code == 409
    assert client.post(URL, json={"view": VIEW, "revision": revision}).status_code == 409


def test_html_only_nested_mail_omits_attachments_hidden_text_and_remote_links(mail):
    reader, _, source = mail
    source["body"] = {"snippet": "short hint", "payload": {"mimeType": "multipart/mixed", "parts": [
        part("attached", filename="notes.txt"),
        part("attachment", headers=[{"name": "Content-Disposition", "value": "attachment"}]),
        {"mimeType": "message/rfc822", "parts": [part("nested mail")]},
        {"mimeType": "multipart/related", "parts": [
            part('<head><title>header</title></head><style>css</style><script>alert(1)</script>'
                 '<div style="display:none">hidden</div><img src="https://example.invalid/tracker">'
                 '<p>航班改签</p><table><tr><td>QA812</td><td>15:40 &rarr; 17:10</td></tr></table>'
                 '<a href="https://example.invalid/private">查看订单</a>', "text/html", "gb18030"),
            {"mimeType": "image/png", "body": {"attachmentId": "never-download"}},
        ]},
    ]}}
    token = listing(reader)["matches"][1]["id"]
    assert listing(reader, message=token)["text"] == "航班改签\nQA812 15:40 → 17:10\n查看订单"
    assert len(source["calls"]) == 4


def test_prefer_plain_text_and_mark_fallback_or_truncation(mail):
    reader, _, source = mail
    token = listing(reader)["matches"][0]["id"]
    source["body"] = {"payload": {"mimeType": "multipart/alternative", "parts": [
        part("<p>HTML</p>", "text/html"), part("出発変更 15:40 → 17:10", charset="shift_jis")]}}
    assert listing(reader, message=token)["text"] == "出発変更 15:40 → 17:10"
    source["body"] = {"payload": part("x" * 12345)}
    long = listing(reader, message=token)
    assert len(long["text"]) == 12000 and long["excerpt"]
    source["body"] = {"payload": part("", body={"data": "!!!"}), "snippet": "partial"}
    fallback = listing(reader, message=token)
    assert fallback["text"] == "partial" and fallback["excerpt"]
    source["body"] = {"payload": part("", body={"attachmentId": "never-download"})}
    assert reader.post(URL, json={"message": token}).status_code == 502
    source["body"] = {"id": "not-selected", "payload": part("other email")}
    wrong = reader.post(URL, json={"message": token})
    assert wrong.status_code == 409 and "other email" not in wrong.text


def test_replaced_grant_not_refreshed_between_selection_and_access(mail, monkeypatch):
    reader, _, source = mail
    token = listing(reader, view=VIEW)["matches"][0]["id"]
    source["calls"].clear()
    access = gw.access

    def replace(ctx, kind, *args):
        with get_db() as db:
            gl.save(db, ctx, "mail", {"sub": "fixture", "email": "fixture@example.invalid"},
                    {"access_token": "new", "refresh_token": "fixture", "expiry": gl.now() - 1}, 0, False)
        return access(ctx, kind, *args)

    monkeypatch.setattr(gw, "access", replace)
    monkeypatch.setattr(gl, "exchange", lambda **kw: pytest.fail("stale click refreshed a new grant"))
    assert reader.post(URL, json={"message": token, "view": VIEW}).status_code == 409
    assert not source["calls"]
