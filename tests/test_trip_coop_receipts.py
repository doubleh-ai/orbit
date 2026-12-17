"""Public trip writes must be recoverable without retaining guest content or access codes."""

import base64
from concurrent.futures import ThreadPoolExecutor
import json
import logging
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from server import app, db as db_mod, security
from test_resumable_upload import _drop_response
from test_v0140_trip_hub import make_flate_pdf
from test_v0171_coop_fixes import PNG_1PX, _setup

REQUEST = "guest-T4_5678901"
FILE = {"filename": "ticket.png", "mime_type": "image/png", "data_url": "data:image/png;base64," + PNG_1PX,
        "auto_parse": False, "guest_name": "DemoGuest", "request_id": REQUEST}
ITEM = {"title": "Tea break", "start_time": "11:00", "guest_name": "DemoGuest", "request_id": REQUEST}
TODO = {"title": "Pack coat", "stage": "pre_trip", "guest_name": "DemoGuest", "request_id": REQUEST}


@pytest.fixture
def coop(tmp_path, monkeypatch):
    def unexpected(*args, **kwargs):
        pytest.fail("No external service should be used")

    monkeypatch.setattr("server.notification_http.post", unexpected)
    monkeypatch.setattr(app, "_parse_trip_file_or_text", unexpected)
    owner, _, pid = _setup(tmp_path, monkeypatch)
    guest = TestClient(app.app)

    def configure(**settings):
        result = owner.patch(f"/api/trips/{pid}/coop", settings)
        assert result.status_code == 200, result.text
        return result.json()["coop"]["token"]

    token = configure(enabled=True, allow_write=True, include_vault=True, include_memo=True)
    return pid, configure, guest, f"/api/public/trip-coop/{token}"


def test_guest_pdf_trace_only_reports_completed_phases(coop, caplog):
    _, configure, guest, path = coop
    payload = dict(FILE, filename="private-ticket.pdf", mime_type="application/pdf",
                   data_url="data:application/pdf;base64," + base64.b64encode(make_flate_pdf(["Private ticket"])).decode())

    def upload(trace, status, *phases):
        caplog.clear()
        with caplog.at_level(logging.INFO, logger="uvicorn.error.upload"):
            res = guest.post(path + "/documents", headers={"X-Orbit-Upload-Trace": trace}, json=payload)
        assert res.status_code == status
        assert [r.getMessage() for r in caplog.records if r.name == "uvicorn.error.upload"] == [
            f"orbit_upload request_id={trace} phase={phase}" for phase in phases
        ]
        return res.json()

    first = upload("a" * 32, 201, "vault_file_received", "recognition_started", "recognition_finished", "vault_saved")
    retry = upload("b" * 32, 201, "receipt_found")
    assert retry["replayed"] and retry["document"]["id"] == first["document"]["id"]
    upload(payload["filename"], 201)
    configure(enabled=True, allow_write=True, include_vault=False)
    upload("c" * 32, 403)


@pytest.mark.parametrize(("endpoint", "payload", "table"), [
    ("items", ITEM, "trip_items"), ("todos", TODO, "trip_todos"), ("documents", FILE, "trip_documents"),
])
def test_guest_parallel_retry_returns_same_id_and_refuses_reuse(coop, endpoint, payload, table):
    pid, configure, guest, base = coop
    url = f"{base}/{endpoint}"

    def post(body):
        return guest.post(url, json=body)

    def object_id(result):
        assert result.status_code == 201, result.text
        data = result.json()
        return (data.get("document") or data.get("todo") or data)["id"]

    for invalid in ("bad", "x" * 65, "x" * 16 + "!", " " + REQUEST):
        assert post({**payload, "request_id": invalid}).status_code == 422
    with ThreadPoolExecutor(max_workers=3) as pool:
        results = list(pool.map(post, [payload] * 3))
    object_ids = {object_id(result) for result in results}
    assert len(object_ids) == 1
    check = {"X-Orbit-Check-Request": REQUEST}
    assert guest.get(base, headers=check).json()["confirmed"] == {"request_id": REQUEST, "kind": endpoint}
    assert "confirmed" not in guest.get(base).json()
    assert "confirmed" not in guest.get(base, headers={"X-Orbit-Check-Request": "z" * 32}).json()
    assert sum(bool(r.json().get("replayed")) for r in results) == 2
    db_mod.init_db()
    assert object_id(post(payload)) in object_ids
    assert post({**payload, "guest_name": "SomeoneElse"}).status_code == 409
    other = guest.post(f"{base}/todos", json=TODO) if endpoint != "todos" else guest.post(f"{base}/items", json=ITEM)
    assert other.status_code == 409

    with db_mod.get_db() as db:
        receipt, = db.execute("SELECT * FROM trip_coop_receipts WHERE project_id=?", (pid,))
        assert receipt["link_hash"] == security.token_hash(base.rsplit("/", 1)[1])
        assert "DemoGuest" not in str(dict(receipt))
        assert db.execute(f"SELECT count(*) FROM {table} WHERE project_id=?", (pid,)).fetchone()[0] == 1
        db.execute(f"DELETE FROM {table} WHERE project_id=?", (pid,))
    assert post(payload).status_code == 409
    with db_mod.get_db() as db:
        assert not db.execute(f"SELECT 1 FROM {table} WHERE project_id=?", (pid,)).fetchone()
        db.execute("DELETE FROM projects WHERE id=?", (pid,))
        assert not db.execute("SELECT 1 FROM trip_coop_receipts WHERE project_id=?", (pid,)).fetchone()


@pytest.mark.parametrize(("endpoint", "payload"), [("items", ITEM), ("todos", TODO), ("documents", FILE)])
def test_guest_replay_checks_current_link_permissions_first(coop, endpoint, payload):
    _, configure, guest, base = coop
    url = f"{base}/{endpoint}"
    _drop_response(SimpleNamespace(client=guest), "POST", url, {"Content-Type": "application/json"},
                   json.dumps(payload).encode())
    configure(allow_write=False)
    assert guest.post(url, json=payload).status_code == 403
    configure(allow_write=True, passcode="654321")
    assert guest.post(url, json=payload).status_code == 401
    assert guest.post(url, json=payload, headers={"X-Orbit-Trip-Code": "654321"}).json()["replayed"]
    configure(clear_passcode=True, include_memo=False, include_vault=False)
    if endpoint != "items":
        assert guest.post(url, json=payload).status_code == 403
    token = configure(include_memo=True, include_vault=True, rotate_token=True)
    assert guest.post(url, json=payload).status_code == 404
    fresh = guest.post(f"/api/public/trip-coop/{token}/{endpoint}", json=payload)
    assert fresh.status_code == 201 and not fresh.json().get("replayed")


def test_guest_receipt_covers_file_bytes_and_current_voucher_access(coop):
    _, configure, guest, base = coop

    def upload(label):
        data = base64.b64encode(make_flate_pdf([label])).decode()
        return guest.post(base + "/documents", json={**FILE, "filename": "confirmation.pdf",
                          "mime_type": "application/pdf", "data_url": "data:application/pdf;base64," + data})

    doc = upload("Flight 1").json()["document"]
    assert upload("Flight 2").status_code == 409
    payload = {**ITEM, "request_id": "A" * 32, "vault_doc_id": doc["id"]}
    assert guest.post(base + "/items", json=payload).status_code == 201
    configure(include_vault=False)
    assert "confirmed" not in guest.get(base, headers={"X-Orbit-Check-Request": REQUEST}).json()
    assert guest.post(base + "/items", json=payload).status_code == 404


@pytest.mark.parametrize(("endpoint", "payload"), [("items", ITEM), ("todos", TODO)])
def test_intentionally_repeated_titles_and_legacy_requests_stay_distinct(coop, endpoint, payload):
    _, _, guest, base = coop
    original = {k: v for k, v in payload.items() if k != "request_id"}
    ids = set()
    for body in (original, original, payload, {**payload, "request_id": "B" * 64}):
        result = guest.post(f"{base}/{endpoint}", json=body)
        assert result.status_code == 201, result.text
        ids.add((result.json().get("todo") or result.json())["id"])
    assert len(ids) == 4


def test_guest_receipt_skips_recognition_and_preserves_linked_items(coop, monkeypatch):
    pid, _, guest, base = coop
    calls = []

    def parse(*args, **kwargs):
        calls.append(True)
        return [{"kind": "activity", "title_zh": "Museum visit", "day_index": 1}], {}, ""

    monkeypatch.setattr(app, "_parse_trip_file_or_text", parse)
    payload = {**FILE, "auto_parse": True, "auto_commit": True}
    url = base + "/documents"
    with ThreadPoolExecutor(max_workers=3) as pool:
        responses = list(pool.map(lambda _: guest.post(url, json=payload), range(3)))
    assert all(r.status_code == 201 for r in responses)
    assert len(calls) == 1
    iid, = responses[0].json()["committed_ids"]
    doc_id = responses[0].json()["document"]["id"]
    for result in responses:
        data = result.json()
        assert data["document"]["id"] == doc_id and data["document"]["trip_item_ids"] == [iid]
        assert data["document"]["file_url"] == f"{url}/{doc_id}/file"
        assert data["committed_ids"] == [iid]
        assert bool(data["drafts"]) == (not data.get("replayed"))
    assert guest.post(url, json={**payload, "auto_commit": False}).status_code == 409
    with db_mod.get_db() as db:
        db.execute("UPDATE trip_documents SET visibility='private' WHERE project_id=?", (pid,))
    assert guest.post(url, json=payload).status_code == 409
    with db_mod.get_db() as db:
        db.execute("UPDATE trip_documents SET visibility='shared' WHERE project_id=?", (pid,))
        db.execute("DELETE FROM trip_items WHERE id=?", (iid,))
    assert "confirmed" not in guest.get(base, headers={"X-Orbit-Check-Request": REQUEST}).json()
    assert guest.post(url, json=payload).status_code == 409
    assert len(calls) == 1


def test_guest_access_change_during_recognition_never_publishes(coop, monkeypatch):
    pid, configure, guest, base = coop

    def parse(*args, **kwargs):
        configure(include_vault=False)
        return [], {}, ""

    monkeypatch.setattr(app, "_parse_trip_file_or_text", parse)
    result = guest.post(base + "/documents", json={**FILE, "auto_parse": True})
    assert result.status_code == 403
    with db_mod.get_db() as db:
        assert not db.execute("SELECT 1 FROM trip_coop_receipts WHERE project_id=?", (pid,)).fetchone()
        assert not db.execute("SELECT 1 FROM trip_documents WHERE project_id=?", (pid,)).fetchone()


def test_guest_confirmation_requires_a_readable_original(coop, tmp_path):
    pid, _, guest, base = coop
    url = base + "/documents"
    doc = guest.post(url, json=FILE).json()["document"]
    next(tmp_path.rglob(f"{doc['id']}.png")).unlink()
    assert "confirmed" not in guest.get(base, headers={"X-Orbit-Check-Request": REQUEST}).json()
    for key in (REQUEST, "x" * 32):
        assert guest.post(url, json={**FILE, "request_id": key}).status_code == 409
    with db_mod.get_db() as db:
        assert db.execute("SELECT COUNT(*) FROM trip_coop_receipts WHERE project_id=?", (pid,)).fetchone()[0] == 1
