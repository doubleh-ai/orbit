"""A refund retry acknowledges the original record without issuing another credit."""

from concurrent.futures import ThreadPoolExecutor
import sqlite3
from threading import Barrier
from uuid import uuid4

import pytest

from server import db
from test_ledger_edits import add, book, group, modify, read, remove  # noqa: F401


def payload(user, entry):
    original = read(user.get(entry))
    return {"amount": 1.25, "refunded": original["refunded"], "request_id": uuid4().hex,
            "base_version": original["version"]}


def test_matching_retry_and_new_equal_partial_credit(group):
    owner, _, pid, ledger_id = group
    entry = add(owner, ledger_id)
    path = entry + "/refund"
    data = payload(owner, entry)
    assert read(owner.post(path + "/receipt", data)) == {"id": None}
    assert len(book(owner, ledger_id)["entries"]) == 1

    barrier = Barrier(3)

    def post(_):
        barrier.wait(timeout=5)
        return read(owner.post(path, data), 201)

    with ThreadPoolExecutor(max_workers=3) as pool:
        first, *others = pool.map(post, range(3))
    assert others == [first, first]
    assert first["refunded"] == 1.25
    assert len(read(owner.get("/api/state"))["trip_expenses"][str(pid)]["items"]) == 2
    # Equal amounts are legitimate when the user reviews the new balance and submits again.
    second = read(owner.post(path, payload(owner, entry)), 201)
    assert second["refunded"] == 2.50 and first["id"] != second["id"]
    different = add(owner, ledger_id) + "/refund"
    revision = read(owner.get("/api/state"))["revision"]
    for suffix in ("/receipt", ""):
        assert read(owner.post(path + suffix, data), 200 if suffix else 201) == first
        for change in ({"amount": 2}, {"refunded": 2.50}, {"base_version": "a" * 64}):
            assert owner.post(path + suffix, dict(data, **change)).status_code == 409
        assert owner.post(different + suffix, data).status_code == 409
    assert read(owner.get("/api/state"))["revision"] == revision
    assert read(owner.get(entry))["refunded"] == 2.50


def test_stale_refund_cannot_apply_to_changed_expense_or_shares(group):
    owner, _, _, ledger_id = group
    entry = add(owner, ledger_id)
    path = entry + "/refund"
    for change in ({"amount": 8.20}, {"payer_key": "jodemo"}):
        data = payload(owner, entry)
        read(modify(owner, entry, data["base_version"], **change))
        assert owner.post(path, data).status_code == 409
        assert read(owner.post(path + "/receipt", data)) == {"id": None}
    assert read(owner.get(entry))["refunded"] == 0
    assert owner.post(path + "/receipt", {"amount": 1}).status_code == 422
    assert owner.post(path, {"amount": 1, "request_id": "bad"}).status_code == 422
    assert owner.post(path, {"amount": 1, "base_version": "bad"}).status_code == 422
    # Older clients without either optional field keep the existing balance check.
    assert owner.post(path, {"amount": 1}).status_code == 201
    assert owner.post(path, {"amount": 1}).status_code == 409


def test_distinct_refunds_from_two_tabs_cannot_both_use_the_old_balance(group):
    owner, _, _, ledger_id = group
    entry = add(owner, ledger_id)
    path = entry + "/refund"
    first = payload(owner, entry)
    second = dict(first, request_id=uuid4().hex)
    barrier = Barrier(2)

    def post(body):
        barrier.wait(timeout=5)
        return owner.post(path, body).status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(post, [first, second])) == [201, 409]
    assert read(owner.get(entry))["refunded"] == 1.25
    checks = [read(owner.post(path + "/receipt", b)) for b in (first, second)]
    assert sum(c["id"] is not None for c in checks) == 1


def test_no_replay_after_deletion_then_restore_reuses_the_same_receipt(group):
    owner, _, _, ledger_id = group
    entry = add(owner, ledger_id)
    path = entry + "/refund"
    data = payload(owner, entry)
    first = read(owner.post(path, data), 201)
    deleted = read(remove(owner, f"/api/ledgers/{ledger_id}/entries/{first['id']}"))
    for suffix in ("/receipt", ""):
        result = owner.post(path + suffix, data)
        assert result.status_code == 409 and result.json()["detail"] == "record moved or removed"
    assert read(owner.get(entry))["refunded"] == 0
    read(owner.post(f"/api/trash/{deleted['trash_id']}/restore"))
    assert read(owner.post(path + "/receipt", data)) == first
    assert read(owner.post(path, data), 201) == first
    assert read(owner.get(entry))["refunded"] == 1.25


def test_lookup_rechecks_creation_rights_and_cannot_cross_accounts(group):
    owner, member, pid, ledger_id = group
    only_owner = add(owner, ledger_id)
    entry = add(member, ledger_id)
    path = entry + "/refund"
    data = payload(member, entry)
    read(member.post(path, data), 201)
    assert read(owner.post(path + "/receipt", data)) == {"id": None}
    for suffix in ("/receipt", ""):
        assert member.post(only_owner + "/refund" + suffix, data).status_code == 403
    uid = read(member.get("/api/me"))["user"]["id"]
    with db.get_db() as conn:
        conn.execute("UPDATE project_members SET role='viewer' WHERE project_id=? AND user_id=?", (pid, uid))
        conn.execute("UPDATE ledger_participants SET role='viewer' WHERE ledger_id=? AND user_id=?", (ledger_id, uid))
    for suffix in ("/receipt", ""):
        assert member.post(path + suffix, data).status_code == 403


def test_refund_and_trip_mirror_roll_back_if_receipt_fails(group):
    owner, _, pid, ledger_id = group
    entry = add(owner, ledger_id)
    data = payload(owner, entry)
    with db.get_db() as conn:
        conn.execute("CREATE TRIGGER refuse_receipt BEFORE INSERT ON creation_receipts "
                     "BEGIN SELECT RAISE(ABORT, 'receipt failed'); END")
    with pytest.raises(sqlite3.IntegrityError, match="receipt failed"):
        owner.post(entry + "/refund", data)
    assert read(owner.post(entry + "/refund/receipt", data)) == {"id": None}
    assert len(book(owner, ledger_id)["entries"]) == 1
    assert len(read(owner.get("/api/state"))["trip_expenses"][str(pid)]["items"]) == 1
