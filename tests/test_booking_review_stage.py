"""Isolated imports use actual image/PDF bytes, but no remote service."""
import base64
import io
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import pytest

from server import app, db as db_mod, resumable_upload, trip_hub
from test_binary_file_upload import put
from test_resumable_upload import _headers, _pdf, _send, _drop_response
from test_trip_booking_commit import flight, pair as pair
from test_v0171_coop_fixes import PNG_1PX


@pytest.fixture(autouse=True)
def local_only(monkeypatch):
    monkeypatch.setattr(app.llm, "try_live_booking_parse", lambda *args, **kw: None)
    monkeypatch.setattr(trip_hub, "_gdrive_opener", lambda *args: pytest.fail("unexpected Drive sync"))


def base(pid):
    return f"/api/trips/{pid}/ingest"


def stage(user, pid, *, key=None, shared=False):
    response = put(user, base(pid) + "/stage", base64.b64decode(PNG_1PX), key or uuid4().hex,
                   filename="ticket.png", mime_type="image/png", visibility="shared" if shared else "private")
    assert response.status_code == 201, response.text
    return response.json()["stage_id"]


def confirm(user, pid, sid, items, key):
    return user.post(base(pid) + "/commit-batch", {"request_id": key, "stage_id": sid, "items": items})


def cancel(user, pid, sid):
    return user.client.delete(base(pid) + "/stage/" + sid, headers={"X-Orbit-CSRF": user.csrf})


def counts(pid):
    with db_mod.get_db() as db:
        return tuple(db.execute(f"SELECT COUNT(*) FROM {table} WHERE project_id=?", (pid,)).fetchone()[0]
                     for table in ("trip_documents", "trip_items", "trip_import_receipts"))


def test_private_recognition_is_not_reported_to_another_traveler(pair, monkeypatch):
    host, editor, pid = pair
    uid = editor.get("/api/me").json()["user"]["id"]
    monkeypatch.setattr(app.llm, "try_live_booking_parse", lambda *args, **kw: {
        "model": "test", "drafts": [], "prompt_tokens": 9, "completion_tokens": 4,
    })
    parsed = editor.post(base(pid) + "/parse", {
        "text": "Private booking reference", "filename": "secret.pdf", "save_to_vault": False,
    })
    assert parsed.status_code == 200
    with db_mod.get_db() as db:
        first = db.execute("SELECT user_id,summary FROM llm_ledger WHERE model='test'").fetchone()
        assert first["user_id"] == uid
        assert "secret" not in first["summary"]


def test_unconfirmed_files_never_enter_vault_and_cancel_is_private(pair, tmp_path):
    host, editor, pid = pair
    key = uuid4().hex
    sid = stage(editor, pid, key=key, shared=True)
    assert stage(editor, pid, key=key, shared=True) == sid
    assert host.post(base(pid) + "/parse", {"stage_id": sid}).status_code == 410
    assert confirm(host, pid, sid, [], uuid4().hex).status_code == 410
    assert cancel(host, pid, sid).is_success
    parsed = editor.post(base(pid) + "/parse", {"stage_id": sid, "text": "Train to Tokyo"})
    assert parsed.status_code == 200 and parsed.json()["vault_doc"] is None
    assert parsed.json()["drafts"] == [] and parsed.json()["draft"] is None
    flight_text = "NH106 HND 00:30 → LAX 18:00 (-1)"
    recognized = editor.post(base(pid) + "/parse", {"stage_id": sid, "text": flight_text}).json()
    assert [d["badge"] for d in recognized["drafts"]] == ["NH106"]
    assert not host.get(f"/api/trips/{pid}/hub").json()["documents"]
    assert not editor.get(f"/api/trips/{pid}/hub").json()["documents"]
    assert counts(pid) == (0, 0, 0)
    assert not list(tmp_path.rglob("*.png"))
    assert cancel(editor, pid, sid).is_success
    assert confirm(editor, pid, sid, [], uuid4().hex).status_code == 410
    assert counts(pid) == (0, 0, 0)


def test_confirmation_is_atomic_and_retryable_without_staged_bytes(pair, tmp_path):
    host, editor, pid = pair
    key, sid = uuid4().hex, stage(editor, pid)
    items = [{"kind": "activity", "title_zh": "Tea"}, {"kind": "activity", "title_zh": "Concert"}]
    assert confirm(editor, pid, sid, [items[0], flight(end_time="08:30")], key).status_code == 422
    assert counts(pid) == (0, 0, 0)
    assert not list(tmp_path.rglob("*.png"))
    with ThreadPoolExecutor(max_workers=2) as pool:
        first, second = pool.map(lambda _: confirm(editor, pid, sid, items, key), range(2))
    assert first.status_code == second.status_code == 201
    assert first.json() == second.json()
    assert counts(pid) == (1, 2, 1)
    saved = first.json()
    assert len(saved["ids"]) == 2 and saved["document_id"]
    assert cancel(editor, pid, sid).is_success
    assert confirm(editor, pid, sid, items, key).json() == saved
    assert confirm(editor, pid, sid, items[:1], key).status_code == 409
    assert confirm(editor, pid, sid, items, uuid4().hex).status_code == 410
    assert not host.get(f"/api/trips/{pid}/hub").json()["documents"]
    with db_mod.get_db() as db:
        db.execute("DELETE FROM trip_items WHERE id=?", (saved["ids"][1],))
    assert confirm(editor, pid, sid, items, key).status_code == 409
    assert counts(pid) == (1, 1, 1)


def test_pdf_resume_lost_completion_and_explicit_file_only_confirmation(pair):
    host, editor, pid = pair
    raw = _pdf()
    path = base(pid) + "/stage/resumable"
    headers = _headers(editor, raw, uuid4(), visibility="shared")
    assert editor.client.post(path, headers=headers).json() == {"offset": 0}
    for offset in range(0, len(raw), resumable_upload.CHUNK_BYTES):
        assert _send(editor.client, path, headers, raw, offset).is_success
        assert editor.client.post(path, headers=headers).json()["offset"] == min(
            offset + resumable_upload.CHUNK_BYTES, len(raw))
    _drop_response(editor, "POST", path + "/complete", headers)
    sid = editor.client.post(path, headers=headers).json()["result"]["stage_id"]
    assert editor.post(base(pid) + "/parse", {"stage_id": sid}).status_code == 200
    assert counts(pid) == (0, 0, 0)
    saved = confirm(editor, pid, sid, [], uuid4().hex)
    assert saved.status_code == 201 and saved.json()["ids"] == []
    assert counts(pid) == (1, 0, 1)
    file = host.get(f"/api/trips/{pid}/documents/{saved.json()['document_id']}/file")
    assert file.content == raw


def test_direct_retry_after_interrupted_resume_uses_verified_bytes(pair):
    _, editor, pid = pair
    key = uuid4()
    path = base(pid) + "/stage"
    raw = _pdf()
    headers = _headers(editor, raw, key)
    assert editor.client.post(path + "/resumable", headers=headers).is_success
    # All chunks arrived, but the resumable completion and digest check never ran.
    corrupt = raw[:-10] + b"x" * 10
    for offset in range(0, len(raw), resumable_upload.CHUNK_BYTES):
        assert _send(editor.client, path + "/resumable", headers, corrupt, offset).is_success
    direct = editor.client.put(path, content=raw, headers={**headers, "Content-Type": "application/octet-stream"})
    assert direct.status_code == 201
    saved = confirm(editor, pid, direct.json()["stage_id"], [], uuid4().hex)
    assert saved.status_code == 201
    file = editor.get(f"/api/trips/{pid}/documents/{saved.json()['document_id']}/file")
    assert file.content == raw


def test_cancellation_during_recognition_never_revives_the_file(pair, monkeypatch):
    _, editor, pid = pair
    sid = stage(editor, pid)

    def cancel_during_parse(*args, **kw):
        assert cancel(editor, pid, sid).is_success
        return None

    monkeypatch.setattr(app.llm, "try_live_booking_parse", cancel_during_parse)
    assert editor.post(base(pid) + "/parse", {"stage_id": sid}).status_code == 410
    assert confirm(editor, pid, sid, [], uuid4().hex).status_code == 410
    assert counts(pid) == (0, 0, 0)


@pytest.mark.parametrize("change,expected", [
    ("expiry", 410), ("downgrade", 403), ("membership", 412), ("external", 412), ("timezone", 412),
])
def test_review_cannot_publish_after_scope_changes(pair, change, expected):
    _, editor, pid = pair
    sid = stage(editor, pid, shared=True)
    parsed = editor.post(base(pid) + "/parse", {"stage_id": sid}).json()
    assert parsed["drafts"] == [] and parsed["draft"] is None
    with db_mod.get_db() as db:
        if change == "expiry":
            resumable_upload.expire_staging(now=2**40)
        elif change == "downgrade":
            db.execute("UPDATE project_members SET role='viewer' WHERE project_id=? AND role='editor'", (pid,))
        elif change == "membership":
            from test_trip_notifications import add_user
            db.execute("INSERT INTO project_members VALUES(?,?,'viewer',1)", (pid, add_user(db, "third", push=False)))
        elif change == "external":
            db.execute("UPDATE projects SET coop_enabled=1 WHERE id=?", (pid,))
        else:
            db.execute("UPDATE projects SET timezone='UTC' WHERE id=?", (pid,))
    assert confirm(editor, pid, sid, [], uuid4().hex).status_code == expected
    assert editor.post(base(pid) + "/parse", {"stage_id": sid}).status_code == expected
    assert counts(pid) == (0, 0, 0)


def test_external_original_cannot_default_to_shared_trip_or_invent_flight(pair):
    _, editor, pid = pair
    token = editor.get("/api/pwa/status").json()["ingest_token"]
    payload = {"image_data_url": "data:image/png;base64," + PNG_1PX,
               "filename": "NH959 KIX 14:10 to PVG 16:00.png", "request_id": uuid4().hex}

    def send(**extra):
        return editor.client.post("/api/pwa/quick-ingest", headers={"Authorization": f"Bearer {token}"},
                                  json={**payload, **extra})

    assert send().status_code == 422
    assert counts(pid) == (0, 0, 0)
    explicit = send(trip_id=pid, visibility="private")
    assert explicit.status_code == 201
    assert explicit.json()["ids"] == [] and explicit.json()["document_id"]
    assert counts(pid) == (1, 0, 0)


def configure_drive(host, **options):
    owner = host.get("/api/me").json()["user"]["id"]
    settings = dict(auth_mode="access_token", access_token="test-only", folder_input="example-folder",
                    folder_name="Example", auto_sync=True)
    with db_mod.get_db() as db:
        trip_hub.save_gdrive_config(db, owner, **{**settings, **options})


@pytest.mark.parametrize("change", [
    {"folder_input": "changed-folder"}, {"access_token": "another-test-token"}, {"auto_sync": False},
])
def test_shared_review_requires_unchanged_drive_destination(pair, change):
    host, editor, pid = pair
    configure_drive(host)
    shared, private = stage(editor, pid, shared=True), stage(editor, pid)
    configure_drive(host, **change)
    assert confirm(editor, pid, shared, [], uuid4().hex).status_code == 412
    assert counts(pid) == (0, 0, 0)
    assert confirm(editor, pid, private, [], uuid4().hex).is_success


@pytest.mark.parametrize("outcome", ["ok", "offline", "disabled", "changed-before-send"])
def test_drive_only_after_shared_confirmation_committed_once(pair, monkeypatch, outcome):
    host, editor, pid = pair
    configure_drive(host, auto_sync=outcome != "disabled")
    sent = []

    class FakeDrive:
        def open(self, request, timeout):
            # A second connection must see the committed original and can write.
            with db_mod.get_db() as db:
                db.execute("BEGIN IMMEDIATE")
                row = db.execute("SELECT id FROM trip_documents WHERE project_id=? AND visibility='shared'",
                                 (pid,)).fetchone()
                sent.append(row["id"])
            assert b"example-folder" in request.data
            if outcome == "offline":
                raise OSError("simulated offline")
            return io.BytesIO(b'{"id":"test-file"}')

    monkeypatch.setattr(trip_hub, "_gdrive_opener", lambda _: FakeDrive())
    if outcome == "changed-before-send":
        sync = trip_hub.sync_doc_to_gdrive

        def redirect(*args, **kwargs):
            configure_drive(host, folder_input="changed-folder")
            return sync(*args, **kwargs)

        monkeypatch.setattr(trip_hub, "sync_doc_to_gdrive", redirect)
    assert cancel(editor, pid, stage(editor, pid, shared=True)).is_success
    sid, key = stage(editor, pid, shared=True), uuid4().hex
    assert editor.post(base(pid) + "/parse", {"stage_id": sid}).is_success
    assert confirm(editor, pid, sid, [flight(end_time="08:30")], key).status_code == 422
    assert sent == []
    first = confirm(editor, pid, sid, [], key)
    assert first.status_code == 201
    assert confirm(editor, pid, sid, [], key).json() == first.json()
    assert sent == ([first.json()["document_id"]] if outcome in ("ok", "offline") else [])
    with db_mod.get_db() as db:
        synced = db.execute("SELECT gdrive_file_id FROM trip_documents WHERE project_id=?", (pid,)).fetchone()[0]
        assert synced == ("test-file" if outcome == "ok" else "")
