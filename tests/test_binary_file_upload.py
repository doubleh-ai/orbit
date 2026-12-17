import base64
import hashlib
import json
import logging
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import quote
from uuid import uuid4

import pytest

from server import app as app_mod, db as db_mod
from test_v0140_trip_hub import make_flate_pdf
from test_v0171_coop_fixes import _setup


def test_proxy_trace_distinguishes_received_file_and_recognition(tmp_path, monkeypatch, caplog):
    user, _, trip = _setup(tmp_path, monkeypatch)
    trace = uuid4().hex
    metadata = {"filename": "private-booking.pdf", "mime_type": "application/pdf", "auto_parse": False}
    headers = {"X-Orbit-CSRF": user.csrf, "Content-Type": "application/octet-stream",
               "X-Orbit-Upload-Id": str(uuid4()), "X-Orbit-Upload-Trace": trace,
               "X-Orbit-Upload-Meta": quote(json.dumps(metadata), safe="")}
    raw = make_flate_pdf(["Private itinerary"])
    with caplog.at_level(logging.INFO, logger="uvicorn.error.upload"):
        res = user.client.put(f"/api/trips/{trip}/documents", headers=headers, content=raw)
        assert res.status_code == 201
        events = [r.getMessage() for r in caplog.records if r.name == "uvicorn.error.upload"]
        assert events == [f"orbit_upload request_id={trace} phase={p}" for p in
                          ("vault_file_received", "recognition_started", "recognition_finished", "vault_saved")]
        caplog.clear()
        headers.update({"X-Orbit-Upload-Trace": "private-booking.pdf", "X-Orbit-Upload-Id": str(uuid4())})
        assert user.client.put(f"/api/trips/{trip}/documents", headers=headers, content=raw).status_code == 201
        assert not any(r.name == "uvicorn.error.upload" for r in caplog.records)


def put(actor, path, raw, request_id, **metadata):
    encoded = json.dumps({"filename": "札幌.pdf", "mime_type": "application/pdf", **metadata}, ensure_ascii=False)
    return actor.client.put(path, content=raw, headers={
        "Content-Type": "application/octet-stream", "X-Orbit-CSRF": actor.csrf,
        "X-Orbit-Upload-Id": request_id, "X-Orbit-Upload-Meta": quote(encoded, safe=""),
    })


@pytest.mark.parametrize("vault", [True, False])
def test_pdf_at_limit_private_and_retry_safe(tmp_path, monkeypatch, vault):
    user, peer, trip = _setup(tmp_path, monkeypatch)
    path = f"/api/trips/{trip}/documents" if vault else "/api/chat/attachments"
    metadata = {"auto_parse": False, "visibility": "private"} if vault else {}
    request_id = str(uuid4())
    pdf = make_flate_pdf(["test booking"])
    limit = (15 if vault else 12) * 1024 * 1024
    pdf = pdf.replace(b"%%EOF", b" " * (limit - len(pdf)) + b"%%EOF")
    response = put(user, path, pdf, request_id, **metadata)
    assert response.status_code == 201, response.text
    entry = response.json()["document"] if vault else response.json()
    url = entry["file_url"] if vault else entry["url"]
    assert entry["byte_size"] == limit and user.get(url).content == pdf
    assert peer.get(url).status_code == 404
    retry = put(user, path, pdf, request_id, **metadata)
    assert retry.status_code == 201
    assert (retry.json()["document"] if vault else retry.json())["id"] == entry["id"]
    assert put(user, path, pdf, request_id, **{**metadata, "filename": "other.pdf"}).status_code == 409
    assert put(user, path, pdf + b" ", str(uuid4()), **metadata).status_code == 413
    assert put(user, path, b"not a PDF", str(uuid4()), **metadata).status_code == 422


def test_photo_receipt_only_confirms_the_same_private_upload(tmp_path, monkeypatch):
    user, peer, _ = _setup(tmp_path, monkeypatch)
    image = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=")
    path = "/api/chat/attachments"
    meta = dict(filename="image.png", mime_type="image/png", visibility="private")
    key = uuid4().hex

    def check(actor, digest=hashlib.sha256(image).hexdigest(), **extra):
        return actor.client.post(path + "/receipt", headers={
            "X-Orbit-CSRF": actor.csrf, "X-Orbit-Upload-Id": key,
            "X-Orbit-Upload-Meta": quote(json.dumps(meta), safe=""),
            "X-Orbit-Upload-Size": str(len(image)), "X-Orbit-Upload-SHA256": digest, **extra,
        })

    assert check(user).json() == {"result": None}
    saved = put(user, path, image, key, **meta)
    assert saved.status_code == 201
    assert check(user).json() == {"result": saved.json()}
    assert check(peer).json() == {"result": None}
    assert check(user, "0" * 64).status_code == 409
    assert check(user, **{"X-Orbit-Temporary": "1"}).status_code == 403
    assert check(user, **{"X-Orbit-Upload-Size": "0"}).status_code == 422
    assert put(user, path, image, key, **meta).json() == saved.json()


def test_concurrent_vault_retries_commit_booking_only_once(tmp_path, monkeypatch):
    user, _, trip = _setup(tmp_path, monkeypatch)
    pdf = make_flate_pdf(["NH 960 | PVG -> KIX | 09:30-12:40"])
    request_id = str(uuid4())
    def upload():
        result = put(user, f"/api/trips/{trip}/documents", pdf, request_id, auto_parse=True, auto_commit=True)
        assert result.status_code == 201, result.text
        return result.json()

    with ThreadPoolExecutor(2) as pool:
        first, second = list(pool.map(lambda _: upload(), range(2)))
    assert first["document"]["id"] == second["document"]["id"]
    assert first["committed_ids"] and first["committed_ids"] == second["committed_ids"]
    with db_mod.get_db() as db:
        assert db.execute("SELECT COUNT(*) FROM trip_items WHERE project_id=?", (trip,)).fetchone()[0] == len(first["committed_ids"])


@pytest.mark.parametrize("vault", [True, False])
@pytest.mark.parametrize("legacy", [False, True])
def test_direct_upload_does_not_publish_after_logout(tmp_path, monkeypatch, vault, legacy):
    """A small PUT can outlive the tab that started it, just like a chunked upload."""
    user, _, trip = _setup(tmp_path, monkeypatch)
    request_id = uuid4()
    path = f"/api/trips/{trip}/documents" if vault else "/api/chat/attachments"
    raw = make_flate_pdf(["NH 960 | PVG -> KIX | 09:30-12:40"])
    metadata = {"auto_parse": True, "auto_commit": True} if vault else {}
    if vault:
        target, method = app_mod, "_parse_trip_file_or_text"
    else:
        target, method = app_mod.agent_brain, "verify_attachment_bytes"
    original = getattr(target, method)

    def finish_after_logout(*args, **kwargs):
        value = original(*args, **kwargs)
        assert user.post("/api/auth/logout").is_success
        return value

    monkeypatch.setattr(target, method, finish_after_logout)
    if legacy:
        encoded = base64.b64encode(raw).decode()
        contents = {"data_url": "data:application/pdf;base64," + encoded} if vault else {"data_base64": encoded}
        result = user.post(path, {"filename": "ticket.pdf", "mime_type": "application/pdf", **metadata, **contents})
    else:
        result = put(user, path, raw, str(request_id), **metadata)
    assert result.status_code == 401
    with db_mod.get_db() as db:
        assert not db.execute("SELECT 1 FROM resumable_upload_receipts WHERE request_id=?", (request_id.hex,)).fetchone()
        assert not db.execute("SELECT 1 FROM chat_attachments").fetchone()
        assert not db.execute("SELECT 1 FROM trip_documents WHERE project_id=?", (trip,)).fetchone()
        assert not db.execute("SELECT 1 FROM trip_items WHERE project_id=?", (trip,)).fetchone()


@pytest.mark.parametrize("target", ["documents", "ingest/stage", "attachments"])
def test_logout_during_upload_body_stops_recognition_and_storage(tmp_path, monkeypatch, target):
    user, _, trip = _setup(tmp_path, monkeypatch)
    path = "/api/chat/attachments" if target == "attachments" else f"/api/trips/{trip}/{target}"
    original = app_mod.resumable_upload.read_binary

    async def delayed_body(*args, **kwargs):
        assert user.post("/api/auth/logout").is_success
        return await original(*args, **kwargs)

    monkeypatch.setattr(app_mod.resumable_upload, "read_binary", delayed_body)
    monkeypatch.setattr(app_mod, "_parse_trip_file_or_text", lambda *a, **kw: pytest.fail("unexpected recognition"))
    result = put(user, path, make_flate_pdf(["ticket"]), uuid4().hex)
    assert result.status_code == 401
    with db_mod.get_db() as db:
        assert not db.execute("SELECT 1 FROM resumable_upload_receipts").fetchone()
        assert not db.execute("SELECT 1 FROM chat_attachments").fetchone()
        assert not db.execute("SELECT 1 FROM trip_documents WHERE project_id=?", (trip,)).fetchone()
    assert not (tmp_path / "data" / ".resumable-uploads" / "staging.sqlite3").exists()


@pytest.mark.parametrize("target", ["documents", "ingest/stage", "attachments"])
def test_direct_receipt_after_interruption(tmp_path, monkeypatch, caplog, target):
    actor, peer, trip = _setup(tmp_path, monkeypatch)
    stage = target == "ingest/stage"
    chat = target == "attachments"
    path = "/api/chat/attachments" if chat else f"/api/trips/{trip}/{target}"
    scope = 0 if chat else -trip if stage else trip
    uid = actor.get("/api/state").json()["user"]["id"]
    key, trace = uuid4().hex, uuid4().hex
    metadata = {"filename": "hotel.pdf", "mime_type": "application/pdf", "visibility": "private"}
    if target == "documents":
        metadata.update(auto_parse=True, auto_commit=True)
    raw = make_flate_pdf(["NH 960 | PVG -> KIX | 09:30-12:40"])
    headers = {
        "X-Orbit-CSRF": actor.csrf, "X-Orbit-Upload-Id": key, "X-Orbit-Upload-Trace": trace,
        "X-Orbit-Upload-Meta": quote(json.dumps(metadata), safe=""),
        "X-Orbit-Upload-Size": str(len(raw)), "X-Orbit-Upload-SHA256": hashlib.sha256(raw).hexdigest(),
    }

    def check(user=actor, **extra):
        return user.client.post(path + "/receipt", headers={**headers, "X-Orbit-CSRF": user.csrf, **extra})

    assert check().json() == {"result": None}
    assert not (app_mod.resumable_upload._staging_dir() / "staging.sqlite3").exists()
    with app_mod.resumable_upload.upload_lock((uid, scope, key)):
        assert check().json() == {"result": None, "processing": True}
    assert check(**{"X-Orbit-Upload-Size": "0"}).status_code == 422
    assert check(**{"X-Orbit-Temporary": "1"}).status_code == 403
    assert check(**{"X-Orbit-CSRF": ""}).status_code == 403

    caplog.set_level(logging.INFO, logger="uvicorn.error.upload")
    uploaded = actor.client.put(path, content=raw, headers={**headers, "Content-Type": "application/octet-stream"})
    assert uploaded.status_code == 201, uploaded.text
    first = uploaded.json()
    checked = check()
    assert checked.status_code == 200 and checked.headers["cache-control"] == "no-store"
    result = checked.json()["result"]
    if stage:
        assert result == first
        preview = actor.client.post(f"/api/trips/{trip}/ingest/parse", json=result,
                                    headers={"X-Orbit-CSRF": actor.csrf, "X-Orbit-Upload-Trace": trace})
        assert preview.is_success, preview.text
        assert preview.json()["drafts"]
        events = [r.getMessage() for r in caplog.records if r.name == "uvicorn.error.upload"]
        assert events == [f"orbit_upload request_id={trace} phase={phase}" for phase in (
            "booking_file_received", "booking_staged", "receipt_found", "recognition_started", "recognition_finished",
        )]
    elif chat:
        assert result == first
    else:
        assert result["document"]["id"] == first["document"]["id"]
        assert first["committed_ids"] and result["committed_ids"] == first["committed_ids"]
    assert check(peer).json() == {"result": None}
    assert check(**{"X-Orbit-Upload-SHA256": "1" * 64}).status_code == 409
    assert check(**{"X-Orbit-Upload-Meta": quote(json.dumps({**metadata, "filename": "new.pdf"}))}).status_code == 409
    assert check().json()["result"] == result
    if stage:
        removed = actor.client.delete(path + "/" + result["stage_id"], headers={"X-Orbit-CSRF": actor.csrf})
        assert removed.is_success
        assert check().json() == {"result": None}
    with db_mod.get_db() as db:
        assert db.execute("SELECT COUNT(*) FROM trip_documents WHERE project_id=?", (trip,)).fetchone()[0] == int(target == "documents")
        assert db.execute("SELECT COUNT(*) FROM trip_items WHERE project_id=?", (trip,)).fetchone()[0] == len(first.get("committed_ids", []))
