"""A new action may repeat a title. A retry must never repeat the action."""

import sqlite3
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from uuid import uuid4

import pytest

from server import db
from test_orbit_api import app, owner, register  # noqa: F401


def example(owner, kind):
    state = owner.get("/api/state").json()
    user = state["user"]
    data = {"request_id": uuid4().hex, "title": "receipt " + uuid4().hex}
    if kind == "tasks":
        project = next(p for p in state["projects"] if p["domain"] == "work")
        return "/api/tasks", dict(data, project_id=project["id"])
    if kind == "trip_expenses":
        trip = next(p for p in state["projects"] if p["domain"] == "trip")
        return f"/api/trips/{trip['id']}/expenses", dict(
            data, amount=85, payer=user["username"], beneficiaries=[user["username"]])
    return "/api/schedule/blocks", dict(data, date=state["today"], start="08:00", end="08:30")


def check_count(kind, title, count):
    with db.get_db() as conn:
        assert conn.execute(f"SELECT count(*) FROM {kind} WHERE title_zh=?", (title,)).fetchone()[0] == count
        if kind == "trip_expenses":
            assert conn.execute(
                "SELECT count(*) FROM ledger_entries e JOIN trip_expenses t "
                "ON t.id=e.source_trip_expense_id WHERE t.title_zh=?", (title,)
            ).fetchone()[0] == count


KINDS = ("tasks", "trip_expenses", "schedule_blocks")


@pytest.mark.parametrize("kind", KINDS)
def test_concurrent_retry_and_deliberate_repeat(owner, kind):
    path, data = example(owner, kind)
    assert owner.post(path + "/receipt", data).json() == {"id": None}
    check_count(kind, data["title"], 0)
    barrier = Barrier(3)

    def post(_):
        barrier.wait(timeout=4)
        res = owner.post(path, data)
        assert res.status_code == 201, res.text
        return res.json()["id"]

    with ThreadPoolExecutor(max_workers=3) as pool:
        record, *copies = pool.map(post, range(3))
    assert copies == [record, record]
    check_count(kind, data["title"], 1)
    rev = owner.get("/api/state").json()["revision"]
    for url in [path + "/receipt", path]:
        assert owner.post(url, dict(reversed(list(data.items())))).json() == {"id": record}
        assert owner.post(url, dict(data, title="different")).status_code == 409
    assert owner.get("/api/state").json()["revision"] == rev
    with db.get_db() as conn:
        row = conn.execute("SELECT * FROM creation_receipts WHERE request_id=?", (data["request_id"],)).fetchone()
        assert row["record_id"] == record and data["title"] not in str(dict(row))
    assert owner.post(path, dict(data, request_id=uuid4().hex)).json()["id"] != record
    check_count(kind, data["title"], 2)


@pytest.mark.parametrize("kind", KINDS)
def test_delete_is_not_reversed_and_old_clients_are_not_collapsed(owner, kind):
    path, data = example(owner, kind)
    record = owner.post(path, data).json()["id"]
    with db.get_db() as conn:
        conn.execute(f"DELETE FROM {kind} WHERE id=?", (record,))
    assert owner.post(path + "/receipt", data).status_code == 409
    assert owner.post(path, data).status_code == 409
    check_count(kind, data["title"], 0)
    good = dict(data)
    good.pop("request_id")
    assert owner.post(path + "/receipt", good).status_code == 422
    assert owner.post(path, dict(good, request_id="bad")).status_code == 422
    ids = {owner.post(path, good).json()["id"] for _ in range(2)}
    assert len(ids) == 2


@pytest.mark.parametrize("kind", KINDS)
def test_rollback_if_receipt_cannot_be_recorded(owner, kind):
    path, data = example(owner, kind)
    with db.get_db() as conn:
        conn.execute("CREATE TRIGGER abort_receipt BEFORE INSERT ON creation_receipts "
                     "BEGIN SELECT RAISE(ABORT,'test failure'); END")
    with pytest.raises(sqlite3.IntegrityError, match="test failure"):
        owner.post(path, data)
    check_count(kind, data["title"], 0)
    assert owner.post(path + "/receipt", data).json() == {"id": None}
    with db.get_db() as conn:
        conn.execute("DROP TRIGGER abort_receipt")
    assert owner.post(path, data).status_code == 201
    check_count(kind, data["title"], 1)


@pytest.mark.parametrize("kind", ["tasks", "trip_expenses"])
def test_permissions_are_rechecked_and_receipts_are_private(app, owner, kind):
    path, data = example(owner, kind)
    pid = data["project_id"] if kind == "tasks" else int(path.split("/")[3])
    second = register(app, "another-editor")
    try:
        uid = second.get("/api/state").json()["user"]["id"]
        with db.get_db() as conn:
            conn.execute("INSERT INTO project_members VALUES(?,?,'editor',1)", (pid, uid))
        original = owner.post(path, data).json()["id"]
        ref = {"request_id": data["request_id"]}
        assert second.post(STATUS, ref).json() == {"status": "unknown"}
        assert second.post(path + "/receipt", data).json() == {"id": None}
        assert second.post(path, data).json()["id"] != original
        with db.get_db() as conn:
            conn.execute("UPDATE project_members SET role='viewer' WHERE project_id=? AND user_id=?", (pid, uid))
        assert second.post(STATUS, ref).status_code == 403
        for url in (path, path + "/receipt"):
            assert second.post(url, data).status_code == 403
        with db.get_db() as conn:
            conn.execute("DELETE FROM project_members WHERE project_id=? AND user_id=?", (pid, uid))
        assert second.post(STATUS, ref).status_code == 404
        for url in (path, path + "/receipt"):
            assert second.post(url, data).status_code == 404
        check_count(kind, data["title"], 2)
    finally:
        second.close()


def test_receipt_binds_action_and_target(owner):
    path, data = example(owner, "tasks")
    other = next(p["id"] for p in owner.get("/api/state").json()["projects"]
                 if p["domain"] == "work" and p["id"] != data["project_id"])
    record = owner.post(path, data).json()["id"]
    assert owner.post(path, dict(data, project_id=other)).status_code == 409
    schedule_path, block = example(owner, "schedule_blocks")
    assert owner.post(schedule_path, dict(block, request_id=data["request_id"])).status_code == 409
    with db.get_db() as conn:
        conn.execute("UPDATE tasks SET project_id=? WHERE id=?", (other, record))
    assert owner.post(path, data).status_code == 409
    check_count("tasks", data["title"], 1)


def test_private_ledger_receipt_and_late_retries_are_book_scoped(app, owner):
    state = owner.get("/api/state").json()
    book = next(b for b in state["ledgers"] if b["kind"] == "personal")
    trip = next(b for b in state["ledgers"] if b["kind"] == "trip")
    path = f"/api/ledgers/{book['id']}/entries"
    other = f"/api/ledgers/{trip['id']}/entries"
    payload = {
        "request_id": str(uuid4()), "title": "Lunch", "amount": 49.5,
        "payer_key": state["user"]["username"], "note": "A private note",
    }
    assert owner.post(path + "/receipt", payload).json() == {"id": None}
    first = owner.post(path, payload)
    assert first.status_code == 201, first.text
    rid = first.json()["id"]
    assert owner.post(path + "/receipt", payload).json() == {"id": rid}
    assert owner.post(path + "/receipt", dict(payload, note="changed")).status_code == 409
    assert owner.post(other + "/receipt", payload).json() == {"id": None}
    assert owner.post(other, payload).json()["id"] != rid
    outsider = register(app, "another-book-owner")
    try:
        assert outsider.post(path + "/receipt", payload).status_code == 404
    finally:
        outsider.close()
    with db.get_db() as conn:
        conn.execute("DELETE FROM ledger_entries WHERE id=?", (rid,))
    assert owner.post(path, payload).status_code == 409
    assert owner.post(path + "/receipt", payload).status_code == 409
    assert owner.post(path, dict(payload, request_id=str(uuid4()))).status_code == 201


STATUS = "/api/creation-receipts/status"


@pytest.mark.parametrize("kind", KINDS)
def test_reopen_by_opaque_id(owner, kind):
    path, data = example(owner, kind)
    ref = {"request_id": data["request_id"]}
    assert owner.post(STATUS, ref).json() == {"status": "unknown"}
    rid = owner.post(path, data).json()["id"]
    rev = owner.get("/api/state").json()["revision"]
    response = owner.post(STATUS, ref)
    assert "no-store" in response.headers["Cache-Control"]
    restored = response.json()
    assert restored["id"] == rid and restored["status"] == "saved"
    assert restored["title"]["zh"] == data["title"]
    if kind == "schedule_blocks":
        assert restored["date"] == data["date"]
    elif kind == "tasks":
        assert restored["domain"] == "work" and restored["project_id"] == data["project_id"]
    else:
        assert restored["ledger_id"] and restored["entry_id"]
    assert owner.get("/api/state").json()["revision"] == rev
    with db.get_db() as conn:
        conn.execute(f"DELETE FROM {kind} WHERE id=?", (rid,))
    assert owner.post(STATUS, ref).json() == {"status": "removed"}


def test_new_book_retry_recovers_only_the_owners_book(app, owner):
    path = "/api/ledgers"
    ref = {"request_id": uuid4().hex}
    data = dict(ref, name="Weekend", base_currency="CAD", monthly_budget=125.55)
    assert owner.post(path + "/receipt", data).json() == {"id": None}
    barrier = Barrier(3)

    def create(_):
        barrier.wait(timeout=4)
        response = owner.post(path, data)
        assert response.status_code == 201
        return response.json()["id"]

    with ThreadPoolExecutor(max_workers=3) as pool:
        ids = list(pool.map(create, range(3)))
    assert len(set(ids)) == 1
    lid = ids[0]
    assert owner.post(path + "/receipt", data).json() == {"id": lid}
    assert owner.post(path, dict(data, monthly_budget=20)).status_code == 409
    assert owner.post(STATUS, ref).json() == {
        "status": "saved", "kind": "book", "id": lid, "ledger_id": lid,
        "title": {"zh": "Weekend", "en": "Weekend"},
    }
    books = [b for b in owner.get("/api/state").json()["ledgers"] if b["name"]["en"] == "Weekend"]
    assert len(books) == 1 and books[0]["monthly_budget"] == 125.55
    outsider = register(app, "separate-books")
    try:
        assert outsider.post(STATUS, ref).json() == {"status": "unknown"}
        assert outsider.post(path + "/receipt", data).json() == {"id": None}
        assert outsider.post(path, data).json()["id"] != lid
    finally:
        outsider.close()
    with db.get_db() as conn:
        conn.execute("DELETE FROM ledgers WHERE id=?", (lid,))
    assert owner.post(STATUS, ref).json() == {"status": "removed"}
    assert owner.post(path, data).status_code == 409
    assert owner.post(path, dict(data, request_id=uuid4().hex)).json()["id"] != lid


def test_reload_ledger_and_refund_do_not_expose_note_or_replay(owner):
    state = owner.get("/api/state").json()
    book = next(b for b in state["ledgers"] if b["kind"] == "personal")
    path = f"/api/ledgers/{book['id']}/entries"
    ref = {"request_id": str(uuid4())}
    rid = owner.post(path, dict(ref, title="Lunch", amount=49.5,
                     payer_key=state["user"]["username"], note="private memo")).json()["id"]
    assert owner.post(STATUS, ref).json() == {"status": "unknown"}
    check = owner.post(STATUS, dict(ref, ledger_id=book["id"]))
    assert "private memo" not in check.text and check.json()["entry_id"] == rid
    refund = {"request_id": str(uuid4())}
    result = owner.post(f"{path}/{rid}/refund", dict(refund, amount=8, refunded=0))
    assert result.status_code == 201, result.text
    check = owner.post(STATUS, refund).json()
    assert check["kind"] == "refund" and check["ledger_id"] == book["id"]
    assert check["entry_id"] == result.json()["id"]
    assert owner.post(STATUS, dict(refund, ledger_id=2**60)).status_code == 422
