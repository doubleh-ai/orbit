"""Recovery must preserve ledger row identity, allocations and balances."""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest

from test_debt_ledger import A, B, book, create, delete, entry, ok
from test_ledger_edits import add
from test_ledger_reports import preview
from test_ledger_stages import accounts, trip
from test_v0171_coop_fixes import _Actor

from server import app as app_mod, db


def restore_path(owner, path):
    tid = ok(delete(owner, path))["trash_id"]
    return f"/api/trash/{tid}/restore"


def test_trip_expense_keeps_original_id_across_ledger_delete(accounts):
    owner, _, pid, lid = accounts
    body = {"payer": A, "title": "Transfer", "amount": 2300, "currency": "JPY", "request_id": "trip-expense-request-0001"}
    endpoint = f"/api/trips/{pid}/expenses"
    eid = ok(owner.post(endpoint, body))["id"]
    purchase, = book(owner, lid)["entries"]
    path = f"/api/ledgers/{lid}/entries/{purchase['id']}"
    undo = restore_path(owner, path)
    assert not trip(owner, pid)["items"]
    ok(owner.post(undo))
    restored, = trip(owner, pid)["items"]
    assert restored["id"] == eid
    assert ok(owner.post(endpoint + "/receipt", body)) == {"id": eid}
    assert ok(owner.post(endpoint, body))["id"] == eid
    assert len(book(owner, lid)["entries"]) == 1
    assert owner.post(undo).status_code == 404


@pytest.mark.parametrize("whole_trip", [False, True])
def test_restore_whole_book_then_separately_trashed_refund(accounts, whole_trip):
    owner, editor, pid, lid = accounts
    if not whole_trip:
        lid = create(owner, "shared")
    body = {"amount": 1, "currency": "USD", "fx_rate_to_base": 7.32,
            "title": "Subscription", "request_id": "external-entry-0001"}
    endpoint = f"/api/ledgers/{lid}/entries"
    eid = ok(owner.post(endpoint, body))["id"]
    refund = ok(owner.post(f"{endpoint}/{eid}/refund", {"amount": .2}))["id"]
    undo = restore_path(owner, f"{endpoint}/{refund}")
    outer = f"/api/projects/{pid}" if whole_trip else f"/api/ledgers/{lid}"
    ok(owner.post(restore_path(owner, outer)))
    assert editor.get(f"{endpoint}/{eid}").status_code == 404
    assert ok(owner.post(endpoint, body))["id"] == eid
    assert ok(owner.post(endpoint + "/receipt", body))["id"] == eid
    ok(owner.post(undo))
    group = book(owner, lid)
    assert {e["id"] for e in group["entries"]} == {eid, refund}
    assert group["total_base"] == 5.86
    if whole_trip:
        assert trip(owner, pid)["total_cny"] == 5.86


def test_restore_settlement_cannot_reverse_replacement_settlement(accounts):
    owner, editor, pid, lid = accounts
    ok(entry(owner, lid, 25))
    opts = {"repay": True, "settle_suggestion": True, "fx_rate_to_base": 1}
    lid_url = f"/api/ledgers/{lid}/entries"
    first = ok(entry(owner, lid, 25, **opts))["id"]
    undo = restore_path(owner, f"{lid_url}/{first}")
    second = ok(entry(editor, lid, 25, **opts))["id"]
    assert not book(owner, lid)["settlements"]
    assert owner.post(undo).status_code == 409
    assert not book(owner, lid)["settlements"]
    assert not trip(owner, pid)["settlements"]
    ok(delete(owner, f"{lid_url}/{second}"))
    ok(owner.post(undo))
    assert not book(owner, lid)["settlements"]
    assert owner.post(undo).status_code == 404


def test_foreign_refund_delete_and_restore_recompute_residual_cents(accounts):
    owner, _, pid, lid = accounts
    path = add(owner, lid, amount=.03, currency="USD", fx_rate_to_base=7.33)
    first, second, _ = [ok(owner.post(path + "/refund", {"amount": .01, "refunded": amount}))["id"]
                        for amount in (0, .01, .02)]
    assert book(owner, lid)["total_base"] == 0
    undo = restore_path(owner, f"/api/ledgers/{lid}/entries/{second}")
    # USD 0.02 returned against 0.03 that cost CNY 0.22. Credit 0.15, leave 0.07.
    assert book(owner, lid)["total_base"] == .07
    assert trip(owner, pid)["total_cny"] == .07
    totals = preview(owner, lid)["report"]["totals"]
    assert totals["paid"] == totals["owed"] == .22
    assert totals["refunded"] == totals["refund_share"] == .15
    other = restore_path(owner, f"/api/ledgers/{lid}/entries/{first}")
    assert book(owner, lid)["total_base"] == .15
    ok(owner.post(undo))
    assert book(owner, lid)["total_base"] == .07
    ok(owner.post(other))
    assert book(owner, lid)["total_base"] == 0 and not book(owner, lid)["settlements"]
    assert trip(owner, pid)["total_cny"] == 0


def test_readding_deleted_refund_after_another_partial_refund(accounts):
    owner, _, pid, lid = accounts
    path = add(owner, lid, amount=.02, currency="USD", fx_rate_to_base=7.5)
    first = ok(owner.post(path + "/refund", {"amount": .01}))["id"]
    undo = restore_path(owner, f"/api/ledgers/{lid}/entries/{first}")
    ok(owner.post(path + "/refund", {"amount": .01}))
    ok(owner.post(undo))
    assert book(owner, lid)["total_base"] == 0
    assert trip(owner, pid)["total_cny"] == 0
    assert not book(owner, lid)["settlements"]


def test_late_guest_replay_never_restores_a_duplicate(accounts):
    owner, _, pid, lid = accounts
    prefix = f"/api/ledgers/{lid}"
    token = ok(owner.patch(prefix, {"share_enabled": True, "share_allow_write": True}))["share_token"]
    payload = {"payer_key": A, "amount": 43, "title": "Bus", "request_id": "guest-ticket-once"}
    endpoint = "/api/public/ledger/" + token + "/entries"
    first = ok(owner.client.post(endpoint, json=payload))["id"]
    undo = restore_path(owner, f"{prefix}/entries/{first}")
    second = ok(owner.client.post(endpoint, json=payload))["id"]
    assert owner.post(undo).status_code == 409
    assert [row["id"] for row in book(owner, lid)["entries"]] == [second]
    assert len(trip(owner, pid)["items"]) == 1


def test_guest_assigned_payer_is_not_the_creator(accounts):
    owner, editor, pid, lid = accounts
    prefix = f"/api/ledgers/{lid}"
    token = ok(owner.patch(prefix, {"share_enabled": True, "share_allow_write": True}))["share_token"]
    payload = {"payer_key": B, "amount": 43, "title": "Bus", "guest_name": "Guest"}
    row = ok(owner.client.post("/api/public/ledger/" + token + "/entries", json=payload))["id"]
    linked, = trip(editor, pid)["items"]
    assert delete(editor, f"{prefix}/entries/{row}").status_code == 403
    assert delete(editor, f"/api/trips/{pid}/expenses/{linked['id']}").status_code in (403, 404)
    assert not linked["can_delete"]
    assert [e["id"] for e in book(owner, lid)["entries"]] == [row]


@pytest.mark.parametrize("source", ["ledger", "trip"])
def test_recovering_implicit_trip_shares_does_not_charge_newcomers(accounts, source):
    owner, _, pid, lid = accounts
    _Actor(app_mod.app, "newperson", "New")
    endpoint = f"/api/trips/{pid}/expenses"
    eid = ok(owner.post(endpoint, {"payer": A, "title": "Room", "amount": 20, "currency": "CNY"}))["id"]
    prior, = book(owner, lid)["entries"]
    assert prior["owed_base"] == {A: 10, B: 10}
    path = f"/api/ledgers/{lid}/entries/{prior['id']}" if source == "ledger" else f"{endpoint}/{eid}"
    restore = restore_path(owner, path)
    ok(owner.post(f"/api/projects/{pid}/members", {"username": "newperson", "role": "editor"}))
    book(owner, lid)
    ok(owner.post(restore))
    recovered, = book(owner, lid)["entries"]
    assert recovered["owed_base"] == prior["owed_base"]
    assert trip(owner, pid)["owed_cny"] == {A: 10, B: 10, "newperson": 0}


def test_refund_receipt_and_parent_restore_survive_a_late_retry(accounts):
    owner, _, pid, lid = accounts
    body = {"request_id": "refund-recovery-test", "amount": 1.25}
    path = add(owner, lid, amount=3, currency="USD", fx_rate_to_base=7.2)
    original = ok(owner.post(path + "/refund", body))
    undo = restore_path(owner, f"/api/ledgers/{lid}/entries/{original['id']}")
    assert owner.post(path + "/refund", body).status_code == 409
    parent = restore_path(owner, path)
    assert owner.post(undo).status_code == 409
    ok(owner.post(parent))
    ok(owner.post(undo))
    ok(owner.post(restore_path(owner, f"/api/projects/{pid}")))
    assert ok(owner.post(path + "/refund/receipt", body)) == original
    assert ok(owner.post(path + "/refund", body)) == original
    assert len(book(owner, lid)["entries"]) == len(trip(owner, pid)["items"]) == 2


@pytest.mark.parametrize("kind", ["shared", "debt"])
def test_only_one_repayment_can_win_a_concurrent_restore(accounts, kind):
    owner, member, _, _ = accounts
    lid = create(owner, kind)
    ok(entry(owner, lid, 18.34))
    opts = {"repay": True, "fx_rate_to_base": 1, "settle_suggestion": kind != "debt"}
    pay = ok(entry(owner, lid, 18.34, **opts))["id"]
    restore = restore_path(owner, f"/api/ledgers/{lid}/entries/{pay}")
    barrier = Barrier(2)

    def submit(replacing):
        barrier.wait(timeout=5)
        result = entry(member, lid, 18.34, **opts) if replacing else owner.post(restore)
        return result.status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        replacement, recovery = pool.map(submit, (True, False))
    assert (replacement, recovery) in ((201, 409), (409, 200), (422, 200))
    current = book(owner, lid)
    assert len(current["entries"]) == 2 and not current["settlements"]
    if kind == "debt":
        assert current["debt_summary"]["outstanding_base"] == 0


def test_manual_transfer_can_be_restored_even_without_a_suggested_balance(accounts):
    owner, _, _, lid = accounts
    pay = ok(entry(owner, lid, 25, repay=True))["id"]
    before = book(owner, lid)
    undo = restore_path(owner, f"/api/ledgers/{lid}/entries/{pay}")
    ok(owner.post(undo))
    assert book(owner, lid)["settlements"] == before["settlements"]


def test_older_snapshot_missing_trip_mirror_preserves_both_ids(accounts):
    owner, _, pid, lid = accounts
    path = add(owner, lid, amount=45, beneficiaries=[B])
    before, = trip(owner, pid)["items"]
    undo = restore_path(owner, path)
    with db.get_db() as conn:
        conn.execute("UPDATE trash_items SET payload_json=json_remove(payload_json, '$.trip_expense') "
                     "WHERE entity_kind='ledger_entry'")
    ok(owner.post(undo))
    assert trip(owner, pid)["items"] == [before]


def test_stale_trip_delete_rejected_even_beyond_ledger_preview(accounts):
    owner, _, pid, lid = accounts
    path = add(owner, lid, amount=86)
    with db.get_db() as conn:
        conn.executemany(
            "INSERT INTO ledger_entries(ledger_id,payer_key,amount,amount_base,title_zh,title_en,spent_date,created_at)"
            " VALUES(?,?,1,1,?,?,'2040-01-01',0)", [(lid, A, str(i), str(i)) for i in range(201)],
        )
    before, = trip(owner, pid)["items"]
    assert before["entry_id"] not in {e["id"] for e in book(owner, lid)["entries"]}
    old = ok(owner.get(path))
    changed = ok(owner.patch(path, {"base_version": old["version"], "amount": 91}))
    endpoint = f"/api/trips/{pid}/expenses/{before['id']}?version="
    assert delete(owner, endpoint + before["delete_version"]).status_code == 409
    assert delete(owner, path + "?version=" + old["version"]).status_code == 409
    assert ok(owner.get(path)) == changed
    after, = trip(owner, pid)["items"]
    assert after["delete_version"] != before["delete_version"]
    undo = restore_path(owner, endpoint + after["delete_version"])
    assert not trip(owner, pid)["items"]
    ok(owner.post(undo))
    assert trip(owner, pid)["items"] == [after]
