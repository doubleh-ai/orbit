"""One editable expense across the private ledger and trip, including legacy rows."""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest

from server import db, heartbeat, seed
from test_v0171_coop_fixes import _setup

A, B = "mayademo", "jodemo"


@pytest.fixture
def group(tmp_path, monkeypatch):
    owner, member, pid = _setup(tmp_path, monkeypatch)
    state = owner.get("/api/state").json()
    lid = next(b["id"] for b in state["ledgers"] if b["project_id"] == pid)
    return owner, member, pid, lid


def read(response, status=200):
    assert response.status_code == status, response.text
    return response.json()


def modify(actor, path, version, **fields):
    return actor.patch(path, {"base_version": version, **fields})


def remove(actor, path):
    return actor.client.delete(path, headers={"X-Orbit-CSRF": actor.csrf})


def add(actor, lid, **fields):
    base = f"/api/ledgers/{lid}/entries"
    eid = read(actor.post(base, {"amount": 10.01, "title": "Fare", **fields}), 201)["id"]
    return f"{base}/{eid}"


def book(actor, lid):
    return next(b for b in read(actor.get("/api/state"))["ledgers"] if b["id"] == lid)


def test_edit_trip_and_ledger_in_place_with_original_currency_splits(group):
    owner, member, pid, lid = group
    trip_path = f"/api/trips/{pid}"
    tid = read(member.post(trip_path + "/expenses", {
        "payer": B, "amount": 10, "currency": "CNY", "title": "Train"}), 201)["id"]
    data = read(member.get("/api/state"))
    item, = data["trip_expenses"][str(pid)]["items"]
    assert item["ledger_id"] == lid and item["id"] == tid
    assert item["owed_cny"] == {A: 5, B: 5}
    path = f"/api/ledgers/{lid}/entries/{item['entry_id']}"
    detail = read(member.get(path))
    assert detail["can_edit"] and detail == book(member, lid)["entries"][0]
    changes = {"title": "Airport train", "payer_key": A, "amount": 10.01, "currency": "USD",
               "fx_rate_to_base": 7.5, "category": "transit", "note": "Private note", "spent_date": "2031-04-10",
               "split_mode": "exact", "splits": {A: 1.01, B: 9}}
    edited = read(modify(member, path, detail["version"], **changes))
    assert edited["owed"] == {A: 1.01, B: 9}
    assert edited["amount_base"] == 75.08 and edited["owed_base"] == {A: 7.58, B: 67.50}
    assert edited["version"] != detail["version"] and edited == read(owner.get(path))
    assert edited["id"] == detail["id"] and edited["created_at"] == detail["created_at"]
    assert modify(owner, path, detail["version"], amount=99).status_code == 409
    updated = read(modify(owner, path, edited["version"], title="Fast train"))
    assert updated["fx_rate_to_base"] == 7.5 and updated["owed"] == edited["owed"]
    data = read(member.get("/api/state"))["trip_expenses"][str(pid)]
    item, = data["items"]
    assert item["id"] == tid and item["entry_id"] == edited["id"] and item["can_delete"]
    assert item["payer"] == A and item["title"]["zh"] == "Fast train" and item["category"] == "transit"
    assert item["amount"] == 10.01 and item["currency"] == "USD" and item["amount_cny"] == 75.08
    assert item["owed_cny"] == data["owed_cny"] == edited["owed_base"]
    assert data["balance_cny"] == {A: 67.5, B: -67.5}
    token = read(owner.post(trip_path + "/expense-summary-share"))["share_path"].split("=")[1]
    public = owner.get("/api/public/trip-expense-summary/" + token)
    assert read(public)["total_cny"] == 75.08
    for private in ("Fast train", "Private note", "entry_id", "ledger_id", "version", "can_edit"):
        assert private not in public.text


def test_split_validation_and_member_access_are_authoritative(group):
    owner, member, pid, lid = group
    path = add(member, lid)
    detail = read(member.get(path))
    assert detail["owed"] == {A: 5, B: 5.01}
    version = detail["version"]
    assert member.patch(path, {"title": "Unversioned"}).status_code == 422
    for bad in ({"title": ""}, {"note": None}, {"amount": -1}, {"amount": 1.005},
                {"currency": "ZZZ"}, {"fx_rate_to_base": 2}, {"spent_date": "2031-02-29"},
                {"payer_key": "nobody"}, {"beneficiaries": [A, A]}, {"beneficiaries": ["nobody"]},
                {"created_by_user_id": 1}, {"entry_type": "settlement"}, {"refund_of": 1},
                {"split_mode": "shares", "splits": {A: 1.11111}}, {"split_mode": "shares", "splits": {A: 0}},
                {"split_mode": "exact", "splits": {A: 10}}, {"split_mode": "exact", "splits": {A: 10.01, B: -1}},
                {"split_mode": "shares", "splits": {A: 1}, "beneficiaries": [B]}):
        assert modify(member, path, version, **bad).status_code == 422, bad
    assert read(member.get(path)) == detail
    other = add(owner, lid)
    assert not read(member.get(other))["can_edit"]
    assert modify(member, other, version, title="Not mine").status_code == 403
    assert remove(owner, f"/api/projects/{pid}/members/{B}").status_code == 200
    assert member.get(path).status_code == 404
    assert modify(member, path, version, title="Revoked").status_code == 404
    read(owner.post(f"/api/projects/{pid}/members", {"username": B, "role": "viewer"}), 201)
    assert not read(member.get(path))["can_edit"]
    assert all(not i["can_delete"] for i in read(member.get("/api/state"))["trip_expenses"][str(pid)]["items"])
    assert not next(e for e in book(member, lid)["entries"] if e["id"] == detail["id"])["can_edit"]
    assert modify(member, path, version, title="Read only").status_code == 403


def test_standalone_book_concurrent_edits_and_currency_change(group):
    owner, member, _, _ = group
    lid = read(owner.post("/api/ledgers", {"name": "Kitchen", "kind": "household", "base_currency": "USD"}), 201)["id"]
    read(owner.post(f"/api/ledgers/{lid}/participants", {"username": B, "role": "editor"}), 201)
    path = add(member, lid, currency="EUR", fx_rate_to_base=2)
    version = read(owner.get(path))["version"]
    barrier = Barrier(2)

    def concurrent(actor):
        barrier.wait()
        return modify(actor, path, version, amount=12, split_mode="shares", splits={A: 1, B: 3})

    with ThreadPoolExecutor(max_workers=2) as pool:
        pair = list(pool.map(concurrent, [owner, member]))
    assert sorted(r.status_code for r in pair) == [200, 409]
    detail = read(owner.get(path))
    assert detail["owed"] == {A: 3, B: 9} and detail["owed_base"] == {A: 6, B: 18}
    updated = read(modify(member, path, detail["version"], currency="USD", split_mode="reimburse", beneficiaries=[A]))
    assert updated["fx_rate_to_base"] == 1 and updated["amount_base"] == 12
    assert updated["owed"] == {A: 12} and not updated["splits"] and updated["payer_key"] == B
    unchanged = read(modify(member, path, updated["version"], title=updated["title"]["zh"]))
    assert unchanged["version"] != updated["version"]
    read(owner.post(f"/api/ledgers/{lid}/participants", {"display_name": "Third"}), 201)
    assert modify(member, path, unchanged["version"], title="Stale roster").status_code == 409


def test_refunds_preserve_cents_and_disable_edit_for_both_sides(group):
    owner, _, pid, lid = group
    path = add(owner, lid, amount=0.03, currency="USD", fx_rate_to_base=2.33)
    old = read(owner.get(path))
    for value in (0, 0.01, 0.02):
        read(owner.post(path + "/refund", {"amount": 0.01, "refunded": value}), 201)
    summary = book(owner, lid)
    assert summary["total_base"] == 0 and not summary["settlements"]
    assert all(p["owed_base"] == p["paid_base"] == 0 for p in summary["participants"])
    for entry in summary["entries"]:
        assert not entry["can_edit"]
        assert modify(owner, f"/api/ledgers/{lid}/entries/{entry['id']}", entry["version"], amount=20).status_code == 409
    assert modify(owner, path, old["version"], title="Stale").status_code == 409
    trip = read(owner.get("/api/state"))["trip_expenses"][str(pid)]
    assert trip["owed_cny"] == trip["balance_cny"] == {A: 0, B: 0}
    assert all(not i["can_delete"] for i in trip["items"])


def test_debt_and_settlements_are_read_only(group):
    owner, _, _, trip_lid = group
    lid = read(owner.post("/api/ledgers", {"name": "Advances", "kind": "debt"}), 201)["id"]
    read(owner.post(f"/api/ledgers/{lid}/participants", {"username": B}), 201)
    advance = add(owner, lid, split_mode="reimburse", beneficiaries=[B])
    payment = add(owner, trip_lid, entry_type="settlement", beneficiaries=[B])
    for path in (advance, payment):
        data = read(owner.get(path))
        assert not data["can_edit"] and data["owed"] == {B: 10.01}
        assert modify(owner, path, data["version"], amount=99).status_code == 409


def test_backfill_legacy_trip_and_read_beyond_first_page(group):
    owner, _, pid, lid = group
    uid = read(owner.get("/api/me"))["user"]["id"]
    with db.get_db() as conn:
        tid = seed.add_trip_expense(conn, pid, A, 9, "CNY", "stay", "旧住宿", "Old stay", user_id=uid)
    item, = read(owner.get("/api/state"))["trip_expenses"][str(pid)]["items"]
    assert item["id"] == tid and item["entry_id"] and item["ledger_id"] == lid
    with db.get_db() as conn:
        conn.executemany(
            "INSERT INTO ledger_entries(ledger_id,payer_key,amount,amount_base,title_zh,title_en,spent_date,created_at)"
            " VALUES(?,?,1,1,?,?,'2040-01-01',0)", [(lid, A, str(i), str(i)) for i in range(201)],
        )
    assert item["entry_id"] not in {e["id"] for e in book(owner, lid)["entries"]}
    path = f"/api/ledgers/{lid}/entries/{item['entry_id']}"
    old = read(owner.get(path))
    updated = read(modify(owner, path, old["version"], amount=18))
    assert updated["title"] == {"zh": "旧住宿", "en": "Old stay"}
    assert updated["owed"] == {A: 9, B: 9}
    with db.get_db() as conn:
        conn.execute("DELETE FROM trip_expenses WHERE id=?", (tid,))
    assert modify(owner, path, updated["version"], amount=15).status_code == 409
    assert read(owner.get(path)) == updated


def test_trip_delete_restore_and_agent_undo_use_the_edited_snapshot(group):
    owner, _, pid, lid = group
    uid = read(owner.get("/api/me"))["user"]["id"]
    path = add(owner, lid)
    before = read(owner.get(path))
    edited = read(modify(owner, path, before["version"], currency="USD", fx_rate_to_base=7.5,
                         note="Confirm this date", spent_date="2031-04-15",
                         split_mode="shares", splits={A: 3, B: 7}))
    tid = read(owner.get("/api/state"))["trip_expenses"][str(pid)]["items"][0]["id"]
    with db.get_db() as conn:
        for action in ({"kind": "delete_ledger_entry", "entry_id": edited["id"]},
                       {"kind": "delete_trip_expense", "expense_id": tid}):
            with pytest.raises(ValueError, match="expense changed"):
                heartbeat.reverse_run_action(conn, uid, action)
    assert "2031-04-15" in owner.get(f"/api/trips/{pid}/expenses.csv").text
    deleted = read(remove(owner, f"/api/trips/{pid}/expenses/{tid}"))
    assert owner.get(path).status_code == 404
    read(owner.post(f"/api/trash/{deleted['trash_id']}/restore"))
    assert read(owner.get(path)) == edited
    assert len(book(owner, lid)["entries"]) == 1
    refund = read(owner.post(path + "/refund", {"amount": 1}), 201)
    deleted = read(remove(owner, f"/api/ledgers/{lid}/entries/{refund['id']}"))
    read(modify(owner, path, read(owner.get(path))["version"], payer_key=B))
    assert owner.post(f"/api/trash/{deleted['trash_id']}/restore").status_code == 409


def test_ledger_guest_allocations_match_trip_without_exposing_internal_keys(group):
    owner, _, pid, lid = group
    base = f"/api/ledgers/{lid}"
    guest = read(owner.post(base + "/participants", {"display_name": "Private Guest"}), 201)["member_key"]
    path = add(owner, lid)
    data = read(owner.get(path))
    edited = read(modify(owner, path, data["version"], beneficiaries=[A, guest], amount=12))
    summary = read(owner.get("/api/state"))["trip_expenses"][str(pid)]
    assert summary["items"][0]["owed_cny"] == edited["owed_base"] == {A: 6, guest: 6}
    token = read(owner.post(f"/api/trips/{pid}/expense-summary-share"))["share_path"].split("=")[1]
    public = owner.get("/api/public/trip-expense-summary/" + token)
    assert guest not in public.text and "Private Guest" not in public.text
    assert sorted(p["owed_cny"] for p in read(public)["people"]) == [0, 6, 6]
    shared = read(owner.patch(base, {"share_enabled": True}))
    token = shared["share_token"]
    public_entry, = read(owner.get(f"/api/public/ledger/{token}"))["entries"]
    assert not set(public_entry) & {"version", "can_edit", "owed", "owed_base"}


def test_pre_edit_schema_and_malformed_legacy_splits_are_recoverable(group):
    owner, _, _, lid = group
    path = add(owner, lid)
    eid = int(path.rsplit("/", 1)[1])
    with db.get_db() as conn:
        conn.execute("ALTER TABLE ledger_entries DROP COLUMN edit_revision")
        conn.execute("UPDATE ledger_entries SET split_mode='shares',splits_json=?,beneficiaries_json=? WHERE id=?",
                     ('{"mayademo": true}', 'null', eid))
    db.init_db()
    db.init_db()
    old = read(owner.get(path))
    assert old["id"] == eid and old["can_edit"] and old["owed"] == {A: 5, B: 5.01}
    updated = read(modify(owner, path, old["version"], split_mode="equal", beneficiaries=[B]))
    assert updated["id"] == eid and updated["owed"] == {B: 10.01}


def test_creation_and_edits_use_same_amount_checks_and_fx_rounding(group):
    owner, _, _, lid = group
    path = f"/api/ledgers/{lid}/entries"
    data = {"title": "Airport", "currency": "USD", "amount": 10.01, "fx_rate_to_base": 7.5,
            "beneficiaries": [A, B], "split_mode": "exact"}
    for split in ({A: 5}, {A: 1, B: 2}, {A: 1.001, B: 9.009}):
        assert owner.post(path, {**data, "splits": split}).status_code == 422
    created = read(owner.post(path, {**data, "splits": {A: 1.01, B: 9}}), 201)
    assert created["amount_base"] == 75.08
    detail = read(owner.get(f"{path}/{created['id']}"))
    assert detail["owed"] == {A: 1.01, B: 9} and sum(detail["owed_base"].values()) == 75.08
