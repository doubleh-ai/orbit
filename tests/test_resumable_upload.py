import hashlib
import json
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import quote
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from server import agent_brain, app as app_mod, db as db_mod, resumable_upload, seed, trip_document_links, trip_hub
from test_v0140_trip_hub import make_flate_pdf
from test_v0171_coop_fixes import _setup


def _pdf(size=2 * resumable_upload.CHUNK_BYTES + 371):
    pdf = make_flate_pdf(["NH 960 | PVG -> KIX | 09:30-12:40"])
    return pdf.replace(b"%%EOF", b" " * (size - len(pdf)) + b"%%EOF")


def _headers(actor, raw, request_id, **metadata):
    options = {"filename": "札幌.pdf", "mime_type": "application/pdf", **metadata}
    return {
        "X-Orbit-CSRF": actor.csrf,
        "X-Orbit-Upload-Id": str(request_id),
        "X-Orbit-Upload-Meta": quote(json.dumps(options, ensure_ascii=False), safe=""),
        "X-Orbit-Upload-Size": str(len(raw)),
        "X-Orbit-Upload-SHA256": hashlib.sha256(raw).hexdigest(),
    }


def _offset_headers(headers, offset):
    return {**headers, "Content-Type": "application/octet-stream", "X-Orbit-Upload-Offset": str(offset)}


def _send(client, path, headers, raw, offset):
    return client.put(
        path, headers=_offset_headers(headers, offset), content=raw[offset:offset + resumable_upload.CHUNK_BYTES],
    )


def _payload(response):
    assert response.is_success, response.text
    assert "no-store" in response.headers.get("cache-control", "")
    return response.json()


def _drop_response(actor, method, path, headers, content=b""):
    """Run the handler to completion, then simulate a lost response before the caller sees it."""
    status_codes = []

    async def drop(scope, receive, send):
        async def discard(message):
            if message["type"] == "http.response.start":
                status_codes.append(message["status"])

        await app_mod.app(scope, receive, discard)
        raise ConnectionResetError("simulated upload response loss")

    client = TestClient(drop, cookies=actor.client.cookies)
    with pytest.raises(ConnectionResetError, match="simulated upload response loss"):
        client.request(method, path, headers=headers, content=content)
    assert len(status_codes) == 1 and 200 <= status_codes[0] < 300


@pytest.mark.parametrize("vault", [False, True])
def test_resume_sends_remaining_bytes_and_recovers_final_response(tmp_path, monkeypatch, vault):
    owner, peer, trip_id = _setup(tmp_path, monkeypatch)
    monkeypatch.setattr(app_mod.llm, "try_live_booking_parse", lambda *args, **kwargs: None)
    path = f"/api/trips/{trip_id}/documents/resumable" if vault else "/api/chat/attachments/resumable"
    metadata = {"visibility": "private"}
    if vault:
        metadata.update(auto_parse=True, auto_commit=True)
    raw = _pdf()
    request_id = uuid4()
    headers = _headers(owner, raw, request_id, **metadata)
    chunk = resumable_upload.CHUNK_BYTES

    assert _payload(owner.client.post(path, headers=headers))["offset"] == 0
    assert _payload(_send(owner.client, path, headers, raw, 0))["offset"] == chunk
    _drop_response(owner, "PUT", path, _offset_headers(headers, chunk), raw[chunk:2 * chunk])

    # Reopening with the same ID returns the already acknowledged offset without a body upload.
    offset = _payload(owner.client.post(path, headers=headers))["offset"]
    assert offset == 2 * chunk
    remaining_bytes = 0
    while offset < len(raw):
        remaining_bytes += len(raw[offset:offset + chunk])
        offset = _payload(_send(owner.client, path, headers, raw, offset))["offset"]
    assert remaining_bytes == 371 and offset == len(raw)

    _drop_response(owner, "POST", path + "/complete", headers)
    recovered = _payload(owner.client.post(path, headers=headers))
    assert recovered["offset"] == len(raw)
    result = recovered["result"]
    replay = _payload(owner.client.post(path + "/complete", headers=headers))["result"]
    entry = result["document"] if vault else result
    replay_entry = replay["document"] if vault else replay
    assert replay_entry["id"] == entry["id"]
    assert entry["byte_size"] == len(raw)
    url = entry["file_url"] if vault else entry["url"]
    assert owner.get(url).content == raw
    assert peer.get(url).status_code == 404

    with db_mod.get_db() as db:
        if vault:
            assert db.execute("SELECT COUNT(*) FROM trip_documents WHERE project_id=?", (trip_id,)).fetchone()[0] == 1
            assert result["committed_ids"] and replay["committed_ids"] == result["committed_ids"]
            assert db.execute("SELECT COUNT(*) FROM trip_items WHERE project_id=?", (trip_id,)).fetchone()[0] == len(result["committed_ids"])
        else:
            assert db.execute("SELECT COUNT(*) FROM chat_attachments WHERE upload_id=?", (request_id.hex,)).fetchone()[0] == 1
    changed = _headers(owner, raw, request_id, **{**metadata, "visibility": "shared"})
    assert owner.client.post(path, headers=changed).status_code == 409


def test_trip_staging_requires_write_access_and_keeps_uploads_separate(tmp_path, monkeypatch):
    owner, peer, trip_id = _setup(tmp_path, monkeypatch)
    path = f"/api/trips/{trip_id}/documents/resumable"
    raw = _pdf()
    request_id = uuid4()
    owner_headers = _headers(owner, raw, request_id, auto_parse=False, visibility="private")
    peer_headers = _headers(peer, raw, request_id, auto_parse=False, visibility="shared")
    chunk = resumable_upload.CHUNK_BYTES

    assert TestClient(app_mod.app).post(path, headers=owner_headers).status_code == 401
    assert owner.client.post(path, headers={**owner_headers, "X-Orbit-CSRF": "invalid"}).status_code == 403
    assert _payload(owner.client.post(path, headers=owner_headers))["offset"] == 0
    assert _payload(_send(owner.client, path, owner_headers, raw, 0))["offset"] == chunk
    assert _payload(peer.client.post(path, headers=peer_headers))["offset"] == 0
    assert _payload(_send(peer.client, path, peer_headers, raw, 0))["offset"] == chunk
    assert _payload(_send(peer.client, path, peer_headers, raw, chunk))["offset"] == 2 * chunk
    assert _payload(owner.client.post(path, headers=owner_headers))["offset"] == chunk

    remove = owner.client.delete(f"/api/projects/{trip_id}/members/jodemo", headers={"X-Orbit-CSRF": owner.csrf})
    assert remove.is_success
    assert peer.client.post(path, headers=peer_headers).status_code == 404
    assert _send(peer.client, path, peer_headers, raw, 2 * chunk).status_code == 404
    assert peer.client.post(path + "/complete", headers=peer_headers).status_code == 404

    assert owner.post(f"/api/projects/{trip_id}/members", {"username": "jodemo", "role": "viewer"}).is_success
    assert peer.client.post(path, headers=peer_headers).status_code == 403
    assert _send(peer.client, path, peer_headers, raw, 2 * chunk).status_code == 403
    assert peer.client.post(path + "/complete", headers=peer_headers).status_code == 403
    assert _payload(owner.client.post(path, headers=owner_headers))["offset"] == chunk


def test_parallel_chunks_and_finalize_are_idempotent(tmp_path, monkeypatch):
    owner, _, _ = _setup(tmp_path, monkeypatch)
    path = "/api/chat/attachments/resumable"
    chunk = resumable_upload.CHUNK_BYTES
    raw = _pdf(chunk + 371)
    request_id = uuid4()
    headers = _headers(owner, raw, request_id)
    assert _payload(owner.client.post(path, headers=headers))["offset"] == 0

    def first_chunk(_):
        return _payload(_send(owner.client, path, headers, raw, 0))["offset"]

    with ThreadPoolExecutor(2) as pool:
        assert list(pool.map(first_chunk, range(2))) == [chunk, chunk]

    changed_metadata = _headers(owner, raw, request_id, filename="different.pdf")
    assert owner.client.post(path, headers=changed_metadata).status_code == 409
    direct = path.removesuffix("/resumable")
    assert owner.client.put(direct, headers=_offset_headers(changed_metadata, 0), content=raw).status_code == 409
    assert owner.client.put(direct, headers=_offset_headers(headers, 0), content=raw).status_code == 409
    altered = b"X" + raw[1:chunk]
    assert owner.client.put(path, headers=_offset_headers(headers, 0), content=altered).status_code == 409
    assert _payload(_send(owner.client, path, headers, raw, chunk))["offset"] == len(raw)

    def finalize(_):
        return _payload(owner.client.post(path + "/complete", headers=headers))["result"]

    with ThreadPoolExecutor(2) as pool:
        first, second = list(pool.map(finalize, range(2)))
    assert first["id"] == second["id"]
    assert owner.get(first["url"]).content == raw
    assert _payload(owner.client.put(direct, headers=_offset_headers(headers, 0), content=raw))["id"] == first["id"]


@pytest.mark.parametrize("move", [False, True])
def test_completed_vault_retry_does_not_restore_removed_document(tmp_path, monkeypatch, move):
    owner, _, trip_id = _setup(tmp_path, monkeypatch)
    direct = f"/api/trips/{trip_id}/documents"
    path = direct + "/resumable"
    chunk = resumable_upload.CHUNK_BYTES
    raw = _pdf(chunk + 371)
    headers = _headers(owner, raw, uuid4(), auto_parse=False)
    assert _payload(owner.client.post(path, headers=headers))["offset"] == 0
    assert _payload(_send(owner.client, path, headers, raw, 0))["offset"] == chunk
    assert _payload(_send(owner.client, path, headers, raw, chunk))["offset"] == len(raw)
    document = _payload(owner.client.post(path + "/complete", headers=headers))["result"]["document"]
    if move:
        destination = owner.post("/api/projects", {
            "name": "Other trip", "domain": "trip", "timezone": "Asia/Tokyo",
            "start_date": "2031-04-10", "end_date": "2031-04-15",
        }).json()["id"]
        merged = owner.post(f"/api/trips/{destination}/merge", {"source_trip_id": trip_id, "delete_source": False})
        assert merged.is_success, merged.text
        assert owner.get(f"/api/trips/{destination}/documents/{document['id']}/file").content == raw
    else:
        assert owner.client.delete(f"{direct}/{document['id']}", headers=headers).is_success
    assert owner.client.post(path, headers=headers).status_code == 410
    assert owner.client.post(path + "/complete", headers=headers).status_code == 410
    assert owner.client.put(direct, headers=_offset_headers(headers, 0), content=raw).status_code == 410
    with db_mod.get_db() as db:
        assert db.execute("SELECT COUNT(*) FROM trip_documents WHERE project_id=?", (trip_id,)).fetchone()[0] == 0


def test_vault_failed_finalization_removes_uncommitted_original(tmp_path, monkeypatch):
    owner, _, trip_id = _setup(tmp_path, monkeypatch)
    path = f"/api/trips/{trip_id}/documents/resumable"
    chunk = resumable_upload.CHUNK_BYTES
    raw = _pdf(chunk + 371)
    headers = _headers(owner, raw, uuid4(), auto_parse=True, auto_commit=True)
    assert _payload(owner.client.post(path, headers=headers))["offset"] == 0
    assert _payload(_send(owner.client, path, headers, raw, 0))["offset"] == chunk
    assert _payload(_send(owner.client, path, headers, raw, chunk))["offset"] == len(raw)

    def fail_booking(*args, **kwargs):
        raise app_mod.HTTPException(409, "conflicting booking")

    with monkeypatch.context() as ctx:
        ctx.setattr(app_mod, "_record_booking", fail_booking)
        for _ in range(2):
            assert owner.client.post(path + "/complete", headers=headers).status_code == 409
        assert list((tmp_path / "data" / "trip_vault").rglob("*.pdf")) == []
    assert _payload(owner.client.post(path, headers=headers))["offset"] == len(raw)
    document = _payload(owner.client.post(path + "/complete", headers=headers))["result"]["document"]
    assert owner.get(document["file_url"]).content == raw


def test_vault_rechecks_session_before_publishing_original(tmp_path, monkeypatch):
    owner, _, trip_id = _setup(tmp_path, monkeypatch)
    path = f"/api/trips/{trip_id}/documents/resumable"
    chunk = resumable_upload.CHUNK_BYTES
    raw = _pdf(chunk + 371)
    headers = _headers(owner, raw, uuid4())
    assert _payload(owner.client.post(path, headers=headers))["offset"] == 0
    assert _payload(_send(owner.client, path, headers, raw, 0))["offset"] == chunk
    assert _payload(_send(owner.client, path, headers, raw, chunk))["offset"] == len(raw)
    original_parser = app_mod._parse_trip_file_or_text

    def deactivate_uploader(*args, **kwargs):
        with db_mod.get_db() as db:
            db.execute("UPDATE users SET is_active=0 WHERE username='mayademo'")
        return original_parser(*args, **kwargs)

    monkeypatch.setattr(app_mod, "_parse_trip_file_or_text", deactivate_uploader)
    assert owner.client.post(path + "/complete", headers=headers).status_code == 401
    with db_mod.get_db() as db:
        assert db.execute("SELECT COUNT(*) FROM trip_documents WHERE project_id=?", (trip_id,)).fetchone()[0] == 0


@pytest.mark.parametrize("visibility", ["shared", "private"])
def test_resumable_vault_finalizes_once_with_configured_services_and_initial_visibility(tmp_path, monkeypatch, visibility):
    owner, peer, trip_id = _setup(tmp_path, monkeypatch)
    parses, backups = [], []

    def parse(db, uid, agent, **kwargs):
        parses.append(kwargs["text"])
        return None

    def sync(db, uid, row):
        backups.append(row["id"])
        return trip_hub.serialize_document(row, db=db)

    monkeypatch.setattr(app_mod.llm, "try_live_booking_parse", parse)
    monkeypatch.setattr(trip_hub, "sync_doc_to_gdrive", sync)
    monkeypatch.setattr(trip_hub, "get_gdrive_config_public", lambda db, uid: {"configured": True, "auto_sync": True})
    path = f"/api/trips/{trip_id}/documents/resumable"
    chunk = resumable_upload.CHUNK_BYTES
    raw = _pdf(chunk + 371)
    assert owner.patch("/api/me/preferences", {"trip_document_visibility": visibility}).is_success
    headers = _headers(owner, raw, uuid4(), auto_parse=True, auto_commit=True)

    assert _payload(owner.client.post(path, headers=headers))["offset"] == 0
    assert _payload(_send(owner.client, path, headers, raw, 0))["offset"] == chunk
    assert owner.patch("/api/me/preferences", {"trip_document_visibility": "shared"}).is_success
    assert _payload(owner.client.post(path, headers=headers))["offset"] == chunk
    assert _payload(_send(owner.client, path, headers, raw, chunk))["offset"] == len(raw)
    assert parses == backups == []
    result = _payload(owner.client.post(path + "/complete", headers=headers))["result"]
    assert result["committed_ids"]
    document = result["document"]
    replay = _payload(owner.client.post(path + "/complete", headers=headers))["result"]
    assert replay["document"]["id"] == document["id"]
    assert len(parses) == 1 and "NH 960" in parses[0]
    assert backups == ([document["id"]] if visibility == "shared" else [])
    assert document["visibility"] == visibility
    if visibility == "private":
        assert peer.get(document["file_url"]).status_code == 404
    else:
        assert peer.get(document["file_url"]).content == raw


@pytest.mark.parametrize("vault", [False, True])
def test_stage_enforces_limits_and_finalization_checks_digest(tmp_path, monkeypatch, vault):
    owner, _, trip_id = _setup(tmp_path, monkeypatch)
    path = f"/api/trips/{trip_id}/documents/resumable" if vault else "/api/chat/attachments/resumable"
    chunk = resumable_upload.CHUNK_BYTES
    raw = _pdf(chunk + 371)
    monkeypatch.setattr(resumable_upload, "MAX_USER_STAGING_BYTES", len(raw))
    request_id = uuid4()
    invalid = _headers(owner, raw, request_id, filename="file.png", mime_type="image/png")
    image_limit = trip_hub.MAX_VAULT_IMAGE_BYTES if vault else agent_brain.MAX_ATTACHMENT_BYTES
    assert owner.client.post(path, headers={**invalid, "X-Orbit-Upload-Size": str(image_limit + 1)}).status_code == 413
    headers = _headers(owner, raw, request_id)
    assert _payload(owner.client.post(path, headers=headers))["offset"] == 0
    assert owner.client.post(path, headers={**headers, "X-Orbit-Upload-Size": str(len(raw) + 1)}).status_code == 409
    assert owner.client.post(path, headers={**headers, "X-Orbit-Upload-SHA256": "0" * 64}).status_code == 409
    assert owner.client.put(path, headers=_offset_headers(headers, 0), content=raw).status_code == 413
    assert _send(owner.client, path, headers, raw[:chunk - 1], 0).status_code == 422
    assert _send(owner.client, path, headers, b"X" + raw[1:], 0).status_code == 422
    # A rejected prefix must not reserve our only slot for the next 24 hours.
    request_id = uuid4()
    headers = _headers(owner, raw, request_id)
    assert _payload(owner.client.post(path, headers=headers))["offset"] == 0
    assert _payload(_send(owner.client, path, headers, raw, 0))["offset"] == chunk

    altered = raw[:chunk] + b"X" + raw[chunk + 1:]
    assert _payload(_send(owner.client, path, headers, altered, chunk))["offset"] == len(raw)
    assert owner.client.post(path + "/complete", headers=headers).status_code == 422
    with db_mod.get_db() as db:
        if vault:
            assert db.execute("SELECT COUNT(*) FROM trip_documents WHERE project_id=?", (trip_id,)).fetchone()[0] == 0
        else:
            assert db.execute("SELECT COUNT(*) FROM chat_attachments WHERE upload_id=?", (request_id.hex,)).fetchone()[0] == 0

    # Reopening after a bad digest must start clean, not try to finalize the bad bytes forever.
    assert _payload(owner.client.post(path, headers=headers))["offset"] == 0
    assert _payload(_send(owner.client, path, headers, raw, 0))["offset"] == chunk
    assert _payload(_send(owner.client, path, headers, raw, chunk))["offset"] == len(raw)
    assert _payload(owner.client.post(path + "/complete", headers=headers))["result"]


def test_partial_expiry_releases_staging_reservation(tmp_path, monkeypatch):
    owner, peer, trip_id = _setup(tmp_path, monkeypatch)
    path = "/api/chat/attachments/resumable"
    vault_path = f"/api/trips/{trip_id}/documents/resumable"
    chunk = resumable_upload.CHUNK_BYTES
    raw = _pdf(chunk + 371)
    first_id = uuid4()
    first = _headers(owner, raw, first_id)
    second = _headers(owner, raw, uuid4(), auto_parse=False)
    peer_headers = _headers(peer, raw, first_id)
    monkeypatch.setattr(resumable_upload, "MAX_USER_STAGING_BYTES", 2 * len(raw) - 1)

    assert _payload(owner.client.post(path, headers=first))["offset"] == 0
    assert _payload(_send(owner.client, path, first, raw, 0))["offset"] == chunk
    capped = owner.client.post(vault_path, headers=second)
    assert capped.status_code == 429 and capped.headers.get("retry-after")
    assert _payload(peer.client.post(path, headers=peer_headers))["offset"] == 0

    resumable_upload.expire_staging(now=int(resumable_upload.time.time()) + resumable_upload.STAGING_TTL_SECONDS + 1)
    assert _payload(owner.client.post(vault_path, headers=second))["offset"] == 0
    assert _send(owner.client, path, first, raw, chunk).status_code == 404
    assert owner.client.post(path + "/complete", headers=first).status_code == 404
    with db_mod.get_db() as db:
        assert db.execute("SELECT COUNT(*) FROM chat_attachments WHERE upload_id=?", (first_id.hex,)).fetchone()[0] == 0


@pytest.mark.parametrize("vault", [False, True])
def test_upload_receipt_cannot_confirm_a_missing_original(tmp_path, monkeypatch, vault):
    owner, peer, trip = _setup(tmp_path, monkeypatch)
    path = f"/api/trips/{trip}/documents" if vault else "/api/chat/attachments"
    raw = _pdf(resumable_upload.CHUNK_BYTES + 371)
    options = {"auto_parse": False, "visibility": "private"} if vault else {"visibility": "private"}
    headers = _headers(owner, raw, uuid4(), **options)
    result = _payload(owner.client.put(path, headers=_offset_headers(headers, 0), content=raw))
    entry = result["document"] if vault else result
    url = entry["file_url"] if vault else entry["url"]
    assert owner.get(url).content == raw
    next(tmp_path.rglob(f"{entry['id']}.pdf")).unlink()  # Simulate a database-only restore.

    assert owner.client.post(path + "/resumable", headers=headers).status_code == 410
    assert owner.client.post(path + "/resumable/complete", headers=headers).status_code == 410
    assert owner.client.put(path, headers=_offset_headers(headers, 0), content=raw).status_code == 410

    # A new gesture can still hit the same unavailable vault row via content deduplication.
    fresh = _headers(owner, raw, uuid4(), **options)
    retry = owner.client.put(path, headers=_offset_headers(fresh, 0), content=raw)
    if vault:
        assert retry.status_code == 409
        with db_mod.get_db() as db:
            assert db.execute("SELECT COUNT(*) FROM trip_upload_receipts WHERE project_id=?", (trip,)).fetchone()[0] == 1
    else:
        url = _payload(retry)["url"]
        assert owner.get(url).content == raw
        assert peer.get(url).status_code == 404


@pytest.mark.parametrize("explicit", [False, True])
def test_upload_receipt_cannot_reconfirm_unlinked_bookings(tmp_path, monkeypatch, explicit):
    owner, _, trip = _setup(tmp_path, monkeypatch)
    monkeypatch.setattr(app_mod.llm, "try_live_booking_parse", lambda *args, **kwargs: None)
    path = f"/api/trips/{trip}/documents"
    raw = _pdf(resumable_upload.CHUNK_BYTES + 371)
    if explicit:
        with db_mod.get_db() as db:
            item = seed.add_trip_item(db, trip, "activity", "Demo", "Demo", day=1)
        options = {"auto_parse": False, "trip_item_ids": [item]}
    else:
        options = {"auto_parse": True, "auto_commit": True}
    headers = _headers(owner, raw, uuid4(), **options)
    result = _payload(owner.client.put(path, headers=_offset_headers(headers, 0), content=raw))
    assert result["document"]["trip_item_ids"]
    with db_mod.get_db() as db:
        trip_document_links.replace_items(db, trip, result["document"]["id"], [])
    assert owner.client.post(path + "/resumable", headers=headers).status_code == 409
    assert owner.client.put(path, headers=_offset_headers(headers, 0), content=raw).status_code == 409
