"""An expense must stay with the intended people across membership changes and retries."""

from test_debt_ledger import A, B, book, create, delete, entry, ok
from test_ledger_stages import accounts, trip  # noqa: F401


def member_ids(actor, lid):
    return {p["member_key"]: p["id"] for p in book(actor, lid)["participants"] if not p.get("historical")}


def test_trip_departure_revokes_receipts_and_excludes_old_members_from_new_splits(accounts):
    owner, member, pid, lid = accounts
    path = f"/api/ledgers/{lid}/entries"
    req = dict(request_id="expense-mixed-retry", title="Coffee", amount=20, payer_key=A, beneficiaries=[B])
    saved = ok(member.post(path, req))["id"]
    token = ok(owner.patch(f"/api/ledgers/{lid}", {"share_enabled": True, "share_allow_write": True}))["share_token"]
    public = "/api/public/ledger/" + token
    previous = ok(owner.get(public))
    reference, = previous["entries"][0]["beneficiaries"]
    ok(delete(owner, f"/api/projects/{pid}/members/{B}"))
    assert member.post(path + "/receipt", req).status_code == 404
    assert member.post(path, req).status_code == 404
    receipt = {"ledger_id": lid, "request_id": req["request_id"]}
    assert member.post("/api/creation-receipts/status", receipt).status_code == 404
    assert reference not in owner.get(public).text
    for key in (B, reference):
        result = owner.client.post(public + "/entries", json=dict(title="Expired", amount=12, payer_key=key))
        assert result.status_code == 422
    assert ok(owner.get(f"{path}/{saved}"))["owed"] == {B: 20}
    assert member_ids(owner, lid).keys() == {A}
    fresh = ok(owner.post(path, dict(title="Lunch", amount=80, payer_key=A)))
    assert ok(owner.get(f"{path}/{fresh['id']}"))["owed"] == {A: 80}
    for extra in (dict(payer_key=B), dict(beneficiaries=[B]), dict(split_mode="shares", splits={A: 1, B: 1})):
        assert owner.post(path, dict(title="Stale", amount=20, **extra)).status_code == 422
    assert len(book(owner, lid)["entries"]) == 2
    trip_path = f"/api/trips/{pid}/expenses"
    ok(owner.post(trip_path, dict(title="Water", amount=6, currency="CNY", category="other", payer=A)))
    assert trip(owner, pid)["owed_cny"] == {A: 86, B: 20}
    ok(owner.post(f"{path}/{saved}/refund", {"amount": 10}))
    assert trip(owner, pid)["owed_cny"] == {A: 86, B: 10}
    ok(owner.post(f"/api/projects/{pid}/members", {"username": B, "role": "editor"}))
    assert ok(member.post(path + "/receipt", req))["id"] == saved
    assert ok(member.post("/api/creation-receipts/status", receipt))["entry_id"] == saved
    assert trip(owner, pid)["owed_cny"] == {A: 86, B: 10}
    assert next(p for p in book(owner, lid)["participants"] if p["member_key"] == B)["owed_base"] == 10


def test_recreating_a_virtual_member_does_not_inherit_history_or_retarget_old_forms(accounts):
    owner, _, _, _ = accounts
    lid = create(owner, "shared")
    path = f"/api/ledgers/{lid}"
    guest = {"display_name": "guest"}
    old = ok(owner.post(path + "/participants", guest))["member_key"]
    req = dict(request_id="expense-receipt-legacy", title="Dinner", amount=91, payer_key=A, beneficiaries=[old])
    saved = ok(owner.post(path + "/entries", req))["id"]
    ok(delete(owner, path + "/participants/" + old))
    archived = ok(delete(owner, path))
    ok(owner.post(f"/api/trash/{archived['trash_id']}/restore"))
    new = ok(owner.post(path + "/participants", guest))["member_key"]
    assert new != old
    people = {p["member_key"]: p for p in book(owner, lid)["participants"]}
    assert people[old]["historical"] and people[old]["owed_base"] == 91
    assert people[new]["owed_base"] == 0
    assert ok(owner.post(path + "/entries/receipt", req))["id"] == saved
    assert ok(owner.post(path + "/entries", req))["id"] == saved
    assert owner.post(path + "/entries", dict(req, request_id="another-expense-attempt")).status_code == 422


def test_trashed_expense_keeps_guest_key_and_cannot_become_a_real_account(accounts):
    owner, other, _, _ = accounts
    lid = ok(owner.post("/api/ledgers", {"kind": "shared", "name": "Shared"}))["id"]
    path = f"/api/ledgers/{lid}"
    guest = {"display_name": B}
    assert ok(owner.post(path + "/participants", guest))["member_key"] == B
    saved = ok(entry(owner, lid, 15))["id"]
    archived = ok(delete(owner, f"{path}/entries/{saved}"))
    ok(delete(owner, path + "/participants/" + B))
    assert owner.post(path + "/participants", {"username": B}).status_code == 409
    assert ok(owner.post(path + "/participants", guest))["member_key"] != B
    ok(owner.post(f"/api/trash/{archived['trash_id']}/restore"))
    assert other.get(f"{path}/entries/{saved}").status_code == 404
    assert ok(owner.get(f"{path}/entries/{saved}"))["owed"] == {B: 15}


def test_whole_trip_restore_does_not_reassign_the_departed_users_share(accounts):
    owner, former, pid, lid = accounts
    saved = ok(entry(owner, lid, 32))["id"]
    archived = ok(delete(owner, f"/api/projects/{pid}"))
    ok(owner.post(f"/api/trash/{archived['trash_id']}/restore"))
    assert former.get(f"/api/ledgers/{lid}/entries/{saved}").status_code == 404
    assert member_ids(owner, lid).keys() == {A}
    assert trip(owner, pid)["owed_cny"] == {A: 0, B: 32}
    assert ok(owner.post(f"/api/ledgers/{lid}/participants", {"display_name": B}))["member_key"] != B
    ok(owner.post(f"/api/projects/{pid}/members", {"username": B, "role": "editor"}))
    assert ok(former.get(f"/api/ledgers/{lid}/entries/{saved}"))["owed"] == {B: 32}


def test_inflight_membership_snapshot_only_blocks_uncommitted_writes(accounts):
    owner, _, _, _ = accounts
    lid = create(owner, "shared")
    path = f"/api/ledgers/{lid}"
    ids = member_ids(owner, lid)
    req = dict(request_id="expense-first-confirm", title="Coffee", amount=20, payer_key=A,
               beneficiaries=[B], participant_ids=ids)
    saved = ok(owner.post(path + "/entries", req))["id"]
    ok(delete(owner, path + "/participants/" + B))
    ok(owner.post(path + "/participants", {"username": B}))
    current = member_ids(owner, lid)
    assert current[B] != ids[B]
    assert ok(owner.post(path + "/entries/receipt", req))["id"] == saved
    assert ok(owner.post(path + "/entries", req))["id"] == saved
    assert owner.post(path + "/entries", dict(req, participant_ids=current)).status_code == 409
    fresh = dict(req, request_id="expense-next-confirm")
    result = owner.post(path + "/entries", fresh)
    assert result.status_code == 409 and result.json()["detail"] == "ledger participants changed"
    assert len(book(owner, lid)["entries"]) == 1
    ok(owner.post(path + "/entries", dict(fresh, participant_ids=current)))
    assert next(p for p in book(owner, lid)["participants"] if p["member_key"] == B)["owed_base"] == 40


def test_manual_shared_settlement_never_substitutes_an_unknown_person(accounts):
    owner, _, _, _ = accounts
    lid = create(owner, "shared")
    for extra in (dict(payer_key="gone"), dict(beneficiaries=["gone"]), dict(beneficiaries=[B]),
                  dict(beneficiaries=[]), dict(beneficiaries=[A, B])):
        assert entry(owner, lid, 20, repay=True, **extra).status_code == 422
    assert not book(owner, lid)["entries"]
    ok(entry(owner, lid, 20, repay=True))


def test_same_name_without_history_keeps_no_record_but_invalidates_an_open_form(accounts):
    owner, _, _, _ = accounts
    lid = create(owner, "shared")
    path = f"/api/ledgers/{lid}"
    guest = {"display_name": "Guest"}
    key = ok(owner.post(path + "/participants", guest))["member_key"]
    ids = member_ids(owner, lid)
    ok(delete(owner, path + "/participants/" + key))
    assert ok(owner.post(path + "/participants", guest))["member_key"] == key
    assert member_ids(owner, lid)[key] != ids[key]
    for people in ([], [key]):
        payload = dict(title="Check", amount=50, payer_key=A, participant_ids=ids, beneficiaries=people)
        assert owner.post(path + "/entries", payload).status_code == 409
    assert not book(owner, lid)["entries"]


def test_external_traveler_does_not_remain_an_active_payer_or_reassign_old_trips(accounts):
    owner, _, pid, lid = accounts
    companions = f"/api/trips/{pid}/companions"
    path = f"/api/ledgers/{lid}"
    guest = {"display_name": "Chris"}
    old = ok(owner.post(companions, guest))["companion"]["username"]
    assert delete(owner, path + "/participants/" + old).status_code == 409
    assert delete(owner, path + "/participants/" + B).status_code == 409
    ok(entry(owner, lid, 36, beneficiaries=[old]))
    ok(delete(owner, companions + "/" + old))
    assert member_ids(owner, lid).keys() == {A, B}
    assert entry(owner, lid, 1, payer_key=old).status_code == 422
    ok(owner.post(path + "/entries", dict(title="Water", amount=6)))
    new = ok(owner.post(companions, guest))["companion"]["username"]
    assert new != old
    assert member_ids(owner, lid).keys() == {A, B, new}
    assert trip(owner, pid)["owed_cny"] == {A: 3, B: 3, old: 36, new: 0}
