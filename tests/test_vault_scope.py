"""A reviewed trip audience must still be current when an original is published."""

import base64
import json
from uuid import uuid4

import pytest

from server import app as app_mod, db as db_mod, trip_hub
from test_binary_file_upload import put
from test_resumable_upload import _headers, _pdf, _send
from test_trip_document_visibility import chat_file, visible
from test_v0171_coop_fixes import PNG_1PX, _setup


@pytest.fixture()
def pair(tmp_path, monkeypatch):
    return _setup(tmp_path, monkeypatch)


def members(actor, pid):
    return next(p["members_version"] for p in actor.get("/api/state").json()["projects"] if p["id"] == pid)


def hub(actor, pid):
    return actor.get(f"/api/trips/{pid}/hub").json()


def options(actor, pid, visibility="shared"):
    return dict(filename="ticket.png", mime_type="image/png", visibility=visibility, auto_parse=False,
                members_version=members(actor, pid), vault_scope=hub(actor, pid)["vault_scope"][visibility])


def upload(actor, pid, metadata, request_id=None):
    return put(actor, f"/api/trips/{pid}/documents", base64.b64decode(PNG_1PX), request_id or uuid4().hex, **metadata)


def check_stale(response):
    assert response.status_code == 409, response.text
    assert response.json()["detail"] == "trip sharing changed"


def open_link(host, pid, include_vault=True):
    response = host.patch(f"/api/trips/{pid}/coop", {"enabled": True, "include_vault": include_vault})
    assert response.is_success, response.text
    return "/api/public/trip-coop/" + response.json()["coop"]["token"] + "/documents/"


def test_link_enabled_with_same_members_requires_review_for_each_new_shared_write(pair):
    host, user, pid = pair
    old = options(user, pid)
    assert old["vault_scope"] == hub(user, pid)["vault_scope"]["shared"]
    doc = upload(user, pid, options(user, pid, "private")).json()["document"]
    patch_path = f"/api/trips/{pid}/documents/{doc['id']}"
    attachment = chat_file(user, "receipt.pdf")
    archive_path = f"/api/chat/attachments/{attachment['id']}/archive-to-trip"
    public_file = open_link(host, pid) + doc["id"] + "/file"
    assert members(user, pid) == old["members_version"]
    change = {k: old[k] for k in ("visibility", "members_version", "vault_scope")}
    check_stale(upload(user, pid, old))
    check_stale(user.patch(patch_path, change))
    check_stale(user.post(archive_path, {"project_id": pid, **change}))
    assert host.get(public_file).status_code == 404
    assert visible(host, pid) == {}
    assert visible(user, pid)["ticket.png"]["visibility"] == "private"
    assert "receipt.pdf" not in visible(user, pid)

    reviewed = {**change, "vault_scope": hub(user, pid)["vault_scope"]["shared"]}
    assert user.patch(patch_path, reviewed).status_code == 200
    assert host.get(public_file).status_code == 200
    assert user.post(archive_path, {"project_id": pid, **reviewed}).status_code == 201
    assert set(visible(host, pid)) == {"ticket.png", "receipt.pdf"}
    # Restricting visibility must remain possible even from the old view.
    assert user.patch(patch_path, {**change, "visibility": "private"}).status_code == 200
    assert host.get(public_file).status_code == 404


def test_drive_destination_is_bound_only_for_shared_files_and_receipts_do_not_republish(pair, monkeypatch):
    host, user, pid = pair
    sent = []

    def fake_drive(db, owner, row, **kwargs):
        sent.append((row["id"], trip_hub.get_gdrive_config_public(db, owner)["folder_id"]))
        db.execute("UPDATE trip_documents SET gdrive_file_id='mock-file' WHERE id=?", (row["id"],))
        current = db.execute("SELECT * FROM trip_documents WHERE id=?", (row["id"],)).fetchone()
        return trip_hub.serialize_document(current, db=db)

    def change_folder(folder):
        response = host.client.put("/api/trips/gdrive/config", headers={"X-Orbit-CSRF": host.csrf}, json={
            "auth_mode": "access_token", "access_token": "local-test-only", "folder_input": folder, "auto_sync": True,
        })
        assert response.is_success, response.text

    monkeypatch.setattr(trip_hub, "sync_doc_to_gdrive", fake_drive)
    old = options(user, pid)
    private = options(user, pid, "private")
    change_folder("FirstFolder000123")
    assert members(user, pid) == old["members_version"]
    assert hub(user, pid)["vault_auto_sync"] is True
    assert hub(user, pid)["vault_scope"]["private"] == private["vault_scope"]
    check_stale(upload(user, pid, old))
    first = options(user, pid)
    change_folder("NextFolder000123")
    check_stale(upload(user, pid, first))
    assert sent == [] and visible(user, pid) == {}
    reviewed = options(user, pid)
    rid = uuid4().hex
    doc = upload(user, pid, reviewed, rid).json()["document"]
    assert sent == [(doc["id"], "NextFolder000123")]
    change_folder("LastFolder000123")
    path = f"/api/trips/{pid}/documents/{doc['id']}"
    assert user.patch(path, {"visibility": "private"}).status_code == 200
    replay = upload(user, pid, reviewed, rid).json()["document"]
    assert (replay["id"], replay["visibility"]) == (doc["id"], "private")
    assert visible(host, pid) == {} and len(hub(user, pid)["documents"]) == 1
    assert sent == [(doc["id"], "NextFolder000123")]


def test_resumable_completion_rechecks_guest_access_and_recovers_completed_receipt(pair):
    host, user, pid = pair
    open_link(host, pid, include_vault=False)
    path = f"/api/trips/{pid}/documents/resumable"
    raw = _pdf()

    def stage():
        meta = {**options(user, pid), "filename": "ticket.pdf", "mime_type": "application/pdf"}
        headers = _headers(user, raw, uuid4(), **meta)
        assert user.client.post(path, headers=headers).json()["offset"] == 0
        offset = 0
        while offset < len(raw):
            previous = offset
            offset = _send(user.client, path, headers, raw, offset).json()["offset"]
            assert previous < offset <= len(raw)
        return headers

    headers = stage()
    open_link(host, pid, include_vault=True)
    check_stale(user.client.post(path + "/complete", headers=headers))
    assert visible(host, pid) == {} and visible(user, pid) == {}
    headers = stage()
    saved = user.client.post(path + "/complete", headers=headers).json()["result"]["document"]
    open_link(host, pid, include_vault=False)
    for suffix in ("", "/complete"):
        replay = user.client.post(path + suffix, headers=headers).json()["result"]["document"]
        assert replay["id"] == saved["id"]
    assert len(hub(user, pid)["documents"]) == 1


@pytest.mark.parametrize("visibility", ["shared", "private"])
def test_change_during_recognition_aborts_before_document_or_itinerary_commit(pair, monkeypatch, visibility):
    host, user, pid = pair
    meta = {**options(user, pid, visibility), "auto_parse": True, "auto_commit": True}

    def change_audience(*args, **kwargs):
        with db_mod.get_db() as db:
            db.execute("UPDATE projects SET coop_enabled=1, coop_include_vault=1 WHERE id=?", (pid,))
        return [{"kind": "hotel", "title_zh": "Hotel"}], {}, ""

    monkeypatch.setattr(app_mod, "_parse_trip_file_or_text", change_audience)
    check_stale(upload(user, pid, meta))
    assert visible(host, pid) == {} and visible(user, pid) == {}
    with db_mod.get_db() as db:
        assert not db.execute("SELECT 1 FROM trip_upload_receipts WHERE project_id=?", (pid,)).fetchone()
        assert not db.execute("SELECT 1 FROM trip_items WHERE project_id=?", (pid,)).fetchone()


def test_legacy_upload_digest_and_retry_without_scope(pair):
    host, user, pid = pair
    meta = dict(filename="prior.png", mime_type="image/png", auto_parse=False, visibility="shared")
    signed = json.loads(app_mod.TripVaultMetadata(**meta).receipt_metadata())
    assert "vault_scope" not in signed and "members_version" not in signed
    rid = uuid4().hex
    doc = upload(user, pid, meta, rid).json()["document"]
    open_link(host, pid)
    assert upload(user, pid, meta, rid).json()["document"]["id"] == doc["id"]
    assert len(hub(user, pid)["documents"]) == 1


def test_manual_backup_only_sends_pending_originals_in_review(pair, monkeypatch):
    host, user, pid = pair
    trip = f"/api/trips/{pid}"
    review = options(user, pid)
    ids = [upload(user, pid, {**review, "filename": name + ".png"}).json()["document"]["id"]
           for name in ("one", "two", "three")]
    opened = open_link(host, pid)
    old = {"vault_scope": review["vault_scope"]}
    sent = []

    def send(db, owner, row, **kwargs):
        sent.append(row["id"])
        db.execute("UPDATE trip_documents SET gdrive_file_id='done' WHERE id=?", (row["id"],))
        # A second file becomes private while the first receipt is being saved.
        other = next(i for i in ids[:2] if i != row["id"])
        db.execute("UPDATE trip_documents SET visibility='private' WHERE id=?", (other,))

    monkeypatch.setattr(trip_hub, "sync_doc_to_gdrive", send)
    check_stale(user.post(f"{trip}/gdrive/sync-all", old))
    check_stale(user.post(f"{trip}/documents/{ids[0]}/sync-gdrive", old))
    assert not sent
    fresh = {"vault_scope": hub(user, pid)["vault_scope"]["shared"], "document_ids": ids[:2]}
    assert user.post(f"{trip}/gdrive/sync-all", fresh).json()["synced"] == 1
    assert len(sent) == 1 and sent[0] in ids[:2]
    other = next(i for i in ids[:2] if i != sent[0])
    assert host.get(opened + other + "/file").status_code == 404
    assert user.post(f"{trip}/documents/{sent[0]}/sync-gdrive", fresh).is_success
    assert len(sent) == 1
