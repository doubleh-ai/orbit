"""A closed window must not turn checking an import into a second confirmation."""
import time
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from server import app, db as db_mod, trip_document_links, trip_hub
from test_booking_review_stage import base, confirm, counts, local_only as local_only, stage
from test_trip_booking_commit import pair as pair


STATUS = "/api/creation-receipts/status"
ROOM = {"kind": "stay", "title_zh": "湖边旅店", "title_en": "Lake hotel", "day_index": 2}


def status(user, pid, key):
    response = user.post(STATUS, {"trip_id": pid, "request_id": key})
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "private, no-store"
    return response.json()


def recent(user, pid):
    response = user.get(base(pid) + "/recent")
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "private, no-store"
    return response.json()["imports"]


def test_unknown_is_read_only_and_independent_of_ledger_and_other_trips(pair):
    owner, _, pid = pair
    key = uuid4().hex
    missing = {"status": "unknown"}
    assert status(owner, pid, key) == missing
    assert recent(owner, pid) == []
    assert counts(pid) == (0, 0, 0)
    body = {"request_id": key, "items": [ROOM]}
    assert owner.post(base(pid) + "/commit-batch", body).status_code == 201
    assert owner.post(STATUS, {"request_id": key}).json() == missing
    assert owner.post(STATUS, {"request_id": key, "trip_id": pid, "ledger_id": pid}).status_code == 422
    other = owner.post("/api/projects", {"domain": "trip", "name": "Other", "timezone": "UTC"}).json()["id"]
    assert status(owner, other, key) == missing
    assert recent(owner, other) == []
    assert counts(pid) == (0, 1, 1)


@pytest.mark.parametrize("items", [[], [ROOM, {**ROOM, "title_zh": "另一个房间"}]])
def test_fresh_device_finds_only_its_own_import(pair, items):
    host, editor, pid = pair
    key, sid = uuid4().hex, stage(editor, pid)
    saved = confirm(editor, pid, sid, items, key).json()
    assert status(host, pid, key) == {"status": "unknown"}
    assert recent(host, pid) == []
    result = status(editor, pid, key)
    assert 0 < result["saved_at"] <= int(time.time())
    assert result == {
        "status": "saved", "kind": "booking", "project_id": pid, "id": pid, "saved_at": result["saved_at"],
        "title": {"zh": "春季同行样例", "en": "春季同行样例"}, **saved,
    }
    label = {"zh": "湖边旅店", "en": "Lake hotel"} if items else {"zh": "ticket.png", "en": "ticket.png"}
    other = TestClient(app.app)
    url = base(pid) + "/recent"
    assert other.get(url).status_code == 401
    login = other.post("/api/auth/login", json={"username": "jodemo", "password": "orbit-password-123"})
    assert login.status_code == 200
    assert other.get(url).json() == {"imports": [{**result, "label": label}]}
    assert other.get(url, headers={"X-Orbit-CSRF": host.csrf}).status_code == 409
    assert other.get(url, headers={"X-Orbit-Temporary": "1"}).json() == {"imports": []}
    assert other.post(STATUS, json={"trip_id": pid, "request_id": key},
                      headers={"X-Orbit-Temporary": "1", "X-Orbit-CSRF": login.json()["csrf"]}).json() == {
        "status": "unavailable",
    }
    assert confirm(editor, pid, sid, items, key).json() == saved
    assert counts(pid) == (1, len(items), 1)


@pytest.mark.parametrize("change", ["removed-leg", "detached", "removed-file", "viewer", "revoked"])
def test_check_never_returns_a_partial_or_inaccessible_confirmation(pair, change):
    _, editor, pid = pair
    key, sid = uuid4().hex, stage(editor, pid)
    items = [ROOM, {**ROOM, "day_index": 3}]
    saved = confirm(editor, pid, sid, items, key).json()
    with db_mod.get_db() as db:
        if change == "removed-leg":
            db.execute("DELETE FROM trip_items WHERE id=?", (saved["ids"][1],))
        elif change == "detached":
            trip_document_links.replace_items(db, pid, saved["document_id"], saved["ids"][:1])
        elif change == "removed-file":
            db.execute("DELETE FROM trip_documents WHERE id=?", (saved["document_id"],))
        elif change == "viewer":
            db.execute("UPDATE project_members SET role='viewer' WHERE project_id=? AND role='editor'", (pid,))
        else:
            db.execute("DELETE FROM project_members WHERE project_id=? AND role='editor'", (pid,))
    before = counts(pid)
    if change in ("viewer", "revoked"):
        code = 403 if change == "viewer" else 404
        assert editor.post(STATUS, {"trip_id": pid, "request_id": key}).status_code == code
        assert editor.get(base(pid) + "/recent").status_code == code
    else:
        assert status(editor, pid, key) == {"status": "removed"}
        assert recent(editor, pid) == []
        assert confirm(editor, pid, sid, items, key).status_code == 409
    assert counts(pid) == before


def test_withdrawn_access_to_saved_vault_original_hides_associated_receipt(pair):
    host, editor, pid = pair
    key = uuid4().hex
    doc = confirm(host, pid, stage(host, pid, shared=True), [], uuid4().hex).json()["document_id"]
    items = [ROOM, {**ROOM, "day_index": 3, "vault_doc_id": doc}]
    body = {"request_id": key, "items": items}
    ids = editor.post(base(pid) + "/commit-batch", body).json()["ids"]
    assert status(editor, pid, key)["ids"] == ids
    assert len(recent(editor, pid)) == 1
    assert host.patch(f"/api/trips/{pid}/documents/{doc}", {"visibility": "private"}).is_success
    assert status(editor, pid, key) == {"status": "unavailable"}
    assert recent(editor, pid) == []


@pytest.mark.parametrize("change", ["missing", "truncated"])
def test_database_row_alone_does_not_prove_a_voucher_is_available(pair, change):
    _, editor, pid = pair
    key, sid = uuid4().hex, stage(editor, pid)
    doc_id = confirm(editor, pid, sid, [], key).json()["document_id"]
    with db_mod.get_db() as db:
        row = db.execute("SELECT * FROM trip_documents WHERE id=?", (doc_id,)).fetchone()
        raw, path = trip_hub.read_vault_document_bytes(row)
    if change == "missing":
        path.unlink()
    else:
        path.write_bytes(raw[:-1])
    assert status(editor, pid, key) == {"status": "unavailable"}
    assert recent(editor, pid) == []
    assert confirm(editor, pid, sid, [], key).status_code == 409
    assert confirm(editor, pid, stage(editor, pid), [ROOM], uuid4().hex).status_code == 409
    assert counts(pid) == (1, 0, 1)
    path.write_bytes(raw)
    assert status(editor, pid, key)["document_id"] == doc_id


def test_recent_limit_applies_after_validation_and_replay_does_not_reorder(pair):
    host, _, pid = pair
    batches = [{"request_id": uuid4().hex, "items": [{**ROOM, "title_zh": f"Hotel {i}"}]} for i in range(8)]
    path = base(pid) + "/commit-batch"
    ids = [host.post(path, batch).json()["ids"][0] for batch in batches]
    now = int(time.time())
    with db_mod.get_db() as db:
        db.execute("UPDATE trip_import_receipts SET saved_at=? WHERE project_id=?", (now, pid))
        db.execute("UPDATE trip_import_receipts SET saved_at=? WHERE request_id=?",
                   (now - 8 * 86400, batches[5]["request_id"]))
        db.execute("DELETE FROM trip_items WHERE id=?", (ids[6],))
        db.execute("UPDATE trip_items SET title_zh='New name' WHERE id=?", (ids[7],))
    assert host.post(path, batches[0]).json()["ids"] == ids[:1]
    results = recent(host, pid)
    assert [row["ids"] for row in results] == [[ids[i]] for i in (7, 4, 3, 2, 1)]
    assert results[0]["label"]["zh"] == "New name"
    assert status(host, pid, batches[5]["request_id"])["status"] == "saved"
    assert counts(pid) == (0, 7, 8)


def test_migration_preserves_two_legacy_shapes_without_guessing_recency(pair):
    host, _, pid = pair
    plain, attached, sid = uuid4().hex, uuid4().hex, stage(host, pid)
    path = base(pid) + "/commit-batch"
    batch = {"request_id": plain, "items": [ROOM]}
    ids = host.post(path, batch).json()["ids"]
    file_only = confirm(host, pid, sid, [], attached).json()
    with db_mod.get_db() as db:
        db.execute("DROP INDEX trip_import_recent")
        db.execute("ALTER TABLE trip_import_receipts DROP COLUMN saved_at")
        db.execute("ALTER TABLE trip_import_receipts DROP COLUMN source_documents")
    db_mod.init_db()
    assert recent(host, pid) == []
    assert status(host, pid, plain)["ids"] == ids
    assert status(host, pid, attached)["document_id"] == file_only["document_id"]
    assert host.post(path, batch).json() == {"ids": ids}
    assert confirm(host, pid, sid, [], attached).json() == file_only
    assert recent(host, pid) == []


@pytest.mark.parametrize("change", ["member", "public-pass", "guest", "timezone"])
def test_text_confirmation_cannot_publish_to_a_new_audience_but_can_read_old_receipt(pair, change):
    owner, _, pid = pair
    version = owner.post(base(pid) + "/parse", {"text": "Lake hotel"}).json()["audience_version"]
    path = base(pid) + "/commit-batch"
    batch = {"request_id": uuid4().hex, "items": [ROOM], "audience_version": version}
    saved = owner.post(path, batch)
    assert saved.status_code == 201
    if change == "public-pass":
        assert owner.post(f"/api/trips/{pid}/share", {"include_details": True}).is_success
    else:
        with db_mod.get_db() as db:
            if change == "member":
                db.execute("DELETE FROM project_members WHERE project_id=? AND role='editor'", (pid,))
            elif change == "guest":
                db.execute("UPDATE projects SET coop_enabled=1 WHERE id=?", (pid,))
            else:
                db.execute("UPDATE projects SET timezone='UTC' WHERE id=?", (pid,))
    assert owner.post(path, batch).json() == saved.json()
    other = {**batch, "request_id": uuid4().hex}
    assert owner.post(path, other).status_code == 412
    assert counts(pid) == (0, 1, 1)
    assert status(owner, pid, other["request_id"]) == {"status": "unknown"}
    other["audience_version"] = owner.post(base(pid) + "/parse", {"text": "Lake hotel"}).json()["audience_version"]
    assert owner.post(path, other).status_code == 201


def test_change_during_parsing_does_not_issue_a_new_audience_token(pair, monkeypatch):
    owner, _, pid = pair

    def changed(*args, **kwargs):
        with db_mod.get_db() as db:
            db.execute("UPDATE projects SET coop_enabled=1 WHERE id=?", (pid,))
        return [], {}, ""

    monkeypatch.setattr(app, "_parse_trip_file_or_text", changed)
    assert owner.post(base(pid) + "/parse", {"text": "Lake hotel"}).status_code == 412
    assert counts(pid) == (0, 0, 0)
