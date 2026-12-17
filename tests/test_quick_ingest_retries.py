"""A lost response must not create a second quick task, voucher or itinerary."""
import hashlib
import json
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest
from fastapi import HTTPException, Response

from server import app, db as db_mod
from test_trip_document_visibility import pdf
from test_trip_notifications import add_trip, add_user, database as database


KEY = "shortcut-retry-012345"


@pytest.fixture
def shortcut(monkeypatch):
    with db_mod.get_db() as db:
        uid = add_user(db, "visitor", push=False)
        token = app._get_or_create_ingest_token(db, uid)
    request = SimpleNamespace(headers={"authorization": f"Bearer {token}"})
    sent, parsed = [], []

    def parse(*args, **kwargs):
        parsed.append(1)
        return [{"kind": "activity", "day_index": 1, "title_zh": name}
                for name in ("Visit the park", "Visit the museum")], None, ""

    def ingest(target, text="Private plan", key=KEY, **kwargs):
        body = app.QuickIngestReq(target=target, text=text, request_id=key, **kwargs)
        return app.pwa_quick_ingest(body, request)

    monkeypatch.setattr(app, "_parse_trip_file_or_text", parse)
    monkeypatch.setattr(app.notify, "dispatch_notification", lambda *a, **kw: sent.append(1))
    return uid, ingest, sent, parsed


@pytest.mark.parametrize("kind", ["task", "booking"])
def test_concurrent_retry_and_changed_payload(shortcut, kind):
    _, ingest, sent, parsed = shortcut
    with ThreadPoolExecutor(max_workers=2) as pool:
        first, retry = pool.map(ingest, [kind, kind])
    assert first == retry == ingest(kind)
    for changed in ({"text": "Different plan"}, {"target": "task" if kind == "booking" else "booking"}):
        with pytest.raises(HTTPException) as error:
            ingest(**{"target": kind, **changed})
        assert error.value.status_code == 409
    assert len(sent) == 1
    assert len(parsed) == (1 if kind == "booking" else 0)
    with db_mod.get_db() as db:
        assert db.execute("SELECT count(*) FROM projects").fetchone()[0] == (kind == "booking")
        assert db.execute("SELECT count(*) FROM tasks").fetchone()[0] == (kind == "task")
        assert db.execute("SELECT count(*) FROM trip_items").fetchone()[0] == (2 if kind == "booking" else 0)
        receipt = db.execute("SELECT * FROM creation_receipts WHERE request_id=?", (KEY,)).fetchone()
        assert "Private plan" not in str(tuple(receipt)) and "Visit" not in str(tuple(receipt))


def test_auto_task_cannot_be_reclassified_as_expense_on_retry(shortcut):
    uid, ingest, sent, _ = shortcut
    first = ingest("auto", text="Dinner JPY 2400")
    assert first["kind"] == "task"
    with db_mod.get_db() as db:
        add_trip(db, uid)
    assert ingest("auto", text="Dinner JPY 2400") == first
    with db_mod.get_db() as db:
        assert not db.execute("SELECT 1 FROM trip_expenses").fetchone()
    assert len(sent) == 1


def test_task_review_is_read_only_and_does_not_consume_gesture(shortcut):
    uid, ingest, sent, _ = shortcut
    assert ingest("auto", review_tasks=True)["review_task"] is True
    with db_mod.get_db() as db:
        assert not db.execute("SELECT 1 FROM tasks").fetchone()
        assert not db.execute("SELECT 1 FROM creation_receipts").fetchone()
    saved = ingest("task")
    assert saved == ingest("task")
    assert len(sent) == 1


def test_failed_batch_does_not_consume_gesture_or_leave_file(shortcut, monkeypatch, tmp_path):
    _, ingest, sent, parsed = shortcut
    original = app._record_booking

    def fail_second(*args, **kwargs):
        if kwargs["used_ids"]:
            raise HTTPException(422, "second leg needs review")
        return original(*args, **kwargs)

    upload = {"filename": "ticket.pdf", "image_data_url": "data:application/pdf;base64," + pdf("pass")}
    with monkeypatch.context() as patch:
        patch.setattr(app, "_record_booking", fail_second)
        with pytest.raises(HTTPException) as error:
            ingest("booking", **upload)
        assert error.value.status_code == 422
    with db_mod.get_db() as db:
        for table in ("projects", "trip_items", "trip_documents", "creation_receipts"):
            assert not db.execute(f"SELECT 1 FROM {table}").fetchone()
    assert not list(tmp_path.rglob("*.pdf"))
    assert ingest("booking", **upload) == ingest("booking", **upload)
    assert len(sent) == 1 and len(parsed) == 2


@pytest.mark.parametrize("change", ["deleted", "moved"])
def test_private_task_cannot_be_recreated_or_followed(shortcut, change):
    uid, ingest, sent, _ = shortcut
    first = ingest("task")

    def status(user):
        return app.creation_status(app.ReceiptStatus(request_id=KEY), Response(), {"user": {"id": user}})

    assert status(uid) == {"status": "saved", "kind": "task", "id": first["id"],
                           "title": {"zh": "Private plan", "en": "Private plan"}}
    with db_mod.get_db() as db:
        outsider = add_user(db, "other", push=False)
        if change == "deleted":
            db.execute("DELETE FROM tasks WHERE id=?", (first["id"],))
        else:
            db.execute("UPDATE tasks SET project_id=? WHERE id=?", (add_trip(db, uid), first["id"]))
    assert status(outsider) == {"status": "unknown"}
    assert status(uid) == {"status": "removed"}
    with pytest.raises(HTTPException) as error:
        ingest("task")
    assert error.value.status_code == 409
    assert len(sent) == 1


def test_expense_digest_is_compatible_with_pre_review_shortcuts(shortcut):
    uid, ingest, sent, _ = shortcut
    with db_mod.get_db() as db:
        pid = add_trip(db, uid)
    text = "Taxi CNY 28.50"
    result = ingest("expense", trip_id=pid, text=text)
    old_payload = dict(target="expense", trip_id=pid, text=text, image_data_url="", filename="",
                       review_bookings=False, review_expenses=False, visibility=None)
    digest = hashlib.sha256(json.dumps(["expense", pid, old_payload], sort_keys=True, separators=(",", ":")).encode())
    with db_mod.get_db() as db:
        assert db.execute("SELECT digest FROM creation_receipts WHERE request_id=?", (KEY,)).fetchone()[0] == digest.hexdigest()
    assert ingest("expense", trip_id=pid, text=text) == result
    assert len(sent) == 1


@pytest.mark.parametrize("change", ["new-default", "partial", "document", "missing-file", "trip", "viewer", "removed"])
def test_booking_retry_stays_bound_to_original_trip(shortcut, change, tmp_path):
    uid, ingest, sent, parsed = shortcut
    shared = change in ("viewer", "removed")
    with db_mod.get_db() as db:
        host = add_user(db, "owner", push=False)
        pid = add_trip(db, host, uid) if shared else add_trip(db, uid)
    upload = {"filename": "ticket.pdf", "image_data_url": "data:application/pdf;base64," + pdf("pass")}
    if shared:
        upload["trip_id"] = pid
    first = ingest("booking", **upload)
    assert first["trip_id"] == pid and len(first["ids"]) == 2 and first["document_id"]
    with db_mod.get_db() as db:
        other = add_trip(db, uid) if shared else add_trip(db, host, uid)
        if change == "partial":
            db.execute("DELETE FROM trip_items WHERE id=?", (first["ids"][-1],))
        elif change == "document":
            db.execute("DELETE FROM trip_documents WHERE id=?", (first["document_id"],))
        elif change == "missing-file":
            next(tmp_path.rglob(f"{first['document_id']}.pdf")).unlink()
        elif change == "trip":
            db.execute("DELETE FROM projects WHERE id=?", (pid,))
        elif change == "viewer":
            db.execute("UPDATE project_members SET role='viewer' WHERE project_id=? AND user_id=?", (pid, uid))
        elif change == "removed":
            db.execute("DELETE FROM project_members WHERE project_id=? AND user_id=?", (pid, uid))
    if change == "new-default":
        assert ingest("booking", **upload) == first
    else:
        with pytest.raises(HTTPException) as error:
            ingest("booking", **upload)
        assert error.value.status_code in (403, 404, 409, 410)
    with db_mod.get_db() as db:
        assert not db.execute("SELECT 1 FROM trip_items WHERE project_id=?", (other,)).fetchone()
        assert not db.execute("SELECT 1 FROM trip_documents WHERE project_id=?", (other,)).fetchone()
    assert len(sent) == len(parsed) == 1


@pytest.mark.parametrize("kind", ["task", "booking"])
def test_old_shortcuts_and_separate_gestures_still_work(shortcut, kind):
    _, ingest, sent, _ = shortcut
    assert ingest(kind, key=None) != ingest(kind, key=None)
    assert ingest(kind) != ingest(kind, key="second-shortcut-retry")
    assert len(sent) == 4
