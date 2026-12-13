import json
import logging
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import quote
from uuid import uuid4

import pytest

from server import db as db_mod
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
