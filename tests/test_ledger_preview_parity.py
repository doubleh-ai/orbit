"""A member's state is a projection of the full ledger, including its edit and settlement versions."""

import json

import pytest

from server import app, db, ledger
from test_debt_ledger import A, B, create, entry, ok
from test_ledger_history import add, fill
from test_v0171_coop_fixes import _setup


@pytest.fixture
def people(tmp_path, monkeypatch):
    monkeypatch.setattr(ledger, "_fetch_live_fx_to_cny", lambda: None)
    owner, peer, _ = _setup(tmp_path, monkeypatch)
    monkeypatch.setattr(app, "_today", lambda user: "2024-02-29")
    return owner, peer


def check(actor, lid):
    snapshot = ok(actor.get("/api/state"))
    uid = snapshot["user"]["id"]
    today = snapshot["today"]
    actual = next(b for b in snapshot["ledgers"] if b["id"] == lid)
    with db.get_db() as conn:
        row = ledger.member_book(conn, lid, uid)
        full = app._ledger_summary(conn, row, uid, today)
        preview = app._ledger_summary(conn, row, uid, today, preview_limit=200)
    visible = [e for i, e in enumerate(full["entries"])
               if i < 200 or e["stage"] != "posted" or e["allocation_pending"]]
    expected = {**full, "entries": visible}
    reread = ok(actor.get("/api/state"))
    repeated = next(b for b in reread["ledgers"] if b["id"] == lid)
    for result in (preview, actual, repeated):
        assert result.keys() == expected.keys()
        for name, value in expected.items():
            assert result[name] == value, name
    return full


@pytest.mark.parametrize("cents,expected", [(201, 10.1), (215, 10.8)])
def test_budget_rounds_half_up_regardless_of_payment_count(people, cents, expected):
    owner, _ = people
    for count, amount in [(cents, .01), (1, cents / 100)]:
        lid = create(owner, kind="shared")
        with db.get_db() as conn:
            conn.execute("UPDATE ledgers SET monthly_budget=20 WHERE id=?", (lid,))
            for _ in range(count):
                add(conn, lid, amount=amount, amount_base=amount)
        full = check(owner, lid)
        assert full["month_total_base"] == cents / 100
        assert full["budget_pct"] == expected


def test_create_and_edit_budget_require_whole_cents_or_zero(people):
    owner, _ = people
    lid = create(owner, kind="shared")
    path = f"/api/ledgers/{lid}"
    ok(owner.patch(path, {"monthly_budget": .01}))
    for budget in [1e-30, .009, 1.001]:
        changes = {"monthly_budget": budget}
        assert owner.post("/api/ledgers", {"name": "Sub-cent", **changes}).status_code == 422
        assert owner.patch(path, changes).status_code == 422
    assert check(owner, lid)["monthly_budget"] == .01
    ok(owner.patch(path, {"monthly_budget": 0}))
    assert check(owner, lid)["monthly_budget"] == 0


def test_legacy_tiny_budget_does_not_break_state(people):
    owner, _ = people
    lid = create(owner, kind="shared")
    with db.get_db() as conn:
        fill(conn, lid, 210)
        conn.execute("UPDATE ledgers SET monthly_budget=500 WHERE id=?", (lid,))
    assert check(owner, lid)["budget_pct"] == 42
    # A pre-validation budget can still be stored in an existing database.
    # It must be safe on a warm read with a nonzero expense this month.
    with db.get_db() as conn:
        conn.execute("UPDATE ledgers SET monthly_budget=? WHERE id=?", (1e-30, lid))
    old = check(owner, lid)
    assert old["month_total_base"] == 210
    assert old["monthly_budget"] == 0
    assert old["budget_pct"] == 0


def test_ordinary_book_rounds_each_split_and_invalidates_hidden_replacements(people, monkeypatch):
    owner, peer = people
    lid = create(owner, kind="shared")
    ray = ok(owner.post(f"/api/ledgers/{lid}/participants", {"display_name": "Ray"}))["member_key"]
    # Current writes persist a sorted list even for an equal split with everyone.
    recipients = json.dumps(sorted([A, B, ray]))
    with db.get_db() as conn:
        conn.execute("UPDATE ledgers SET monthly_budget=50 WHERE id=?", (lid,))
        old = add(conn, lid, spent_date="2023-12-31", amount=.01, amount_base=.01)
        for _ in range(1024):
            add(conn, lid, amount=.01, amount_base=.01, beneficiaries_json=recipients)
    before = check(peer, lid)
    # Tied remainders go to the same first key on every payment.
    owed = {p["member_key"]: p["owed_base"] for p in before["participants"]}
    assert owed[min(owed)] == 10.25
    assert before["month_total_base"] == 10.24
    with db.get_db() as conn:
        conn.execute("DELETE FROM ledger_entries WHERE id=?", (old,))
        add(conn, lid, spent_date="2023-12-31", amount=.01, amount_base=.01)
    replaced = check(peer, lid)
    assert replaced["entries"][:200] == before["entries"][:200]
    assert replaced["participants"] == before["participants"]
    assert replaced["settlements"] == before["settlements"]
    assert replaced["settlement_version"] != before["settlement_version"]
    monkeypatch.setattr(app, "_today", lambda user: "2023-12-31")
    previous_month = check(peer, lid)
    assert previous_month["month_total_base"] == .01
    assert previous_month["history_version"] == replaced["history_version"]
    assert previous_month["settlement_version"] == replaced["settlement_version"]
    payment = dict(repay=True, settle_suggestion=True, fx_rate_to_base=1)
    assert entry(peer, lid, 10.25, **payment, settlement_version=before["settlement_version"]).status_code == 409
    ok(entry(peer, lid, 10.25, **payment, settlement_version=previous_month["settlement_version"]))
    assert check(peer, lid)["settlements"] == []


def test_role_changes_recheck_entry_rights_and_membership(people):
    owner, peer = people
    lid = create(owner, kind="shared")
    uid = ok(peer.get("/api/state"))["user"]["id"]
    with db.get_db() as conn:
        fill(conn, lid, 204)
        add(conn, lid, payer_key=B, created_by_user_id=uid)
    editor = check(peer, lid)
    assert editor["entries"][0]["can_edit"]
    with db.get_db() as conn:
        conn.execute("UPDATE ledger_participants SET role='viewer' WHERE ledger_id=? AND user_id=?", (lid, uid))
    viewer = check(peer, lid)
    assert viewer["history_version"] != editor["history_version"]
    assert not viewer["entries"][0]["can_edit"]
    with db.get_db() as conn:
        ledger.freeze_implicit_shares(conn, lid)
        conn.execute("DELETE FROM ledger_participants WHERE ledger_id=? AND user_id=?", (lid, uid))
    assert all(b["id"] != lid for b in ok(peer.get("/api/state"))["ledgers"])
    remaining = check(owner, lid)
    assert [p["member_key"] for p in remaining["participants"] if p.get("historical")] == [B]


def test_hidden_splits_historical_people_and_private_exceptions(people):
    owner, peer = people
    lid = create(owner, kind="shared", role="viewer")
    third = ok(owner.post(f"/api/ledgers/{lid}/participants", {"display_name": "Lin"}))["member_key"]
    with db.get_db() as conn:
        uid = conn.execute("SELECT owner_id FROM ledgers WHERE id=?", (lid,)).fetchone()[0]
        conn.execute("UPDATE ledgers SET monthly_budget=500,share_enabled=1 WHERE id=?", (lid,))
        add(conn, lid, spent_date="", amount=2.03, amount_base=2.03, payer_key="old",
            beneficiaries_json=json.dumps(["old", B, "alumni"]))
        add(conn, lid, spent_date="2024-01-31", split_mode="reimburse", payer_key=B)
        add(conn, lid, spent_date="2024-02-01", entry_type="settlement", amount=.03, amount_base=.03,
            payer_key=third, beneficiaries_json=json.dumps([A]))
        add(conn, lid, spent_date="2024-02-01", amount=3.07, amount_base=22.41, fx_rate_to_base=7.3,
            currency="USD", split_mode="shares", splits_json=json.dumps({A: .5555, B: 2, third: 3}),
            items_json='[{"category":"dining","amount":1.01},{"category":"tickets","amount":2.06}]')
        add(conn, lid, spent_date="2024-02-01", amount=3.07, amount_base=.13, fx_rate_to_base=.042,
            currency="JPY", split_mode="exact", splits_json=json.dumps({A: 1, B: .01, third: 2.06}))
        for stage, pending in [("estimate", 0), ("itemizing", 0), ("itemizing", 1), ("posted", 1)]:
            add(conn, lid, stage=stage, allocation_pending=pending, created_by_user_id=uid,
                note=f"private {stage}/{pending}", category="transit",
                items_json='[{"category":"tickets","amount":0.75}]' if stage == "itemizing" else "[]")
        fill(conn, lid, 215)
    full = check(owner, lid)
    assert full["entry_count"] == 224 and full["posted_count"] == 223
    assert full["pending_base"] == 2 and full["estimated_base"] == 1
    assert [p["member_key"] for p in full["participants"] if p.get("historical")] == ["old", "alumni"]
    assert full["entries"][0]["beneficiaries"] == [A, B, third]
    assert full["share_token"] and full["settlement_version"]
    other = check(peer, lid)
    assert not other["share_token"] and not any(e["can_edit"] for e in other["entries"])
    assert other["history_version"] != full["history_version"]


def test_foreign_refund_groups_cross_window_in_both_directions(people):
    owner, _ = people
    lid = create(owner, kind="shared")
    with db.get_db() as conn:
        common = dict(currency="USD", fx_rate_to_base=7.3, category="shopping",
                      beneficiaries_json=json.dumps([A, B, "former"]))
        items = '[{"category":"dining","amount":0.01},{"category":"transit","amount":0.02}]'
        # Refund order is given by insertion ID even if spend dates are edited later.
        for original_day, refund_days in [("2024-01-01", ["2024-02-20", "2024-01-02", "2024-02-22"]),
                                          ("2024-02-28", ["2024-01-01", "2024-01-02"]),
                                          ("2023-12-01", ["2023-12-02", "2023-12-03", "2023-12-04"])]:
            oid = add(conn, lid, **common, spent_date=original_day, amount=.03, amount_base=.22, items_json=items)
            for day, base in zip(refund_days, [-.07, -.07, -.08]):
                add(conn, lid, **common, spent_date=day, amount=-.01, amount_base=base, refund_of=oid)
        fill(conn, lid, 211)
    full = check(owner, lid)
    assert full["entries"][0]["refunded"] == .02
    assert full["by_currency"]["USD"] == .01
    assert full["total_base"] == 211.08
    assert full["month_total_base"] == 211.07


def test_old_edit_move_delete_and_roster_changes_refresh_state(people):
    owner, peer = people
    lid = create(owner, kind="shared")
    with db.get_db() as conn:
        old = add(conn, lid, spent_date="2024-01-31")
        fill(conn, lid, 199)
    initial = check(owner, lid)
    assert initial["entry_count"] == 200
    with db.get_db() as conn:
        fill(conn, lid, 1)
    previous = check(owner, lid)
    for change in ["UPDATE ledger_entries SET amount=1.03,amount_base=1.03,category='tickets' WHERE id=?",
                   "UPDATE ledger_entries SET note='changed' WHERE id=?",
                   "UPDATE ledger_entries SET stage='estimate' WHERE id=?",
                   "UPDATE ledger_entries SET stage='posted',spent_date='2024-02-28' WHERE id=?",
                   "UPDATE ledger_entries SET spent_date='2024-01-31' WHERE id=?",
                   "DELETE FROM ledger_entries WHERE id=?"]:
        with db.get_db() as conn:
            conn.execute(change, (old,))
        current = check(owner, lid)
        assert current["history_version"] != previous["history_version"]
        previous = current
    assert previous["entry_count"] == 200
    with db.get_db() as conn:
        fill(conn, lid, 10)
    before = check(peer, lid)
    ok(owner.post(f"/api/ledgers/{lid}/participants", {"display_name": "Ray"}))
    after = check(peer, lid)
    assert before["history_version"] != after["history_version"]
    assert before["settlement_version"] != after["settlement_version"]


def test_directional_debt_repayments_depend_on_hidden_advances(people):
    owner, peer = people
    lid = create(owner)
    with db.get_db() as conn:
        for payer, recipient, amount, day, kind in [
            (A, B, 125, "2024-01-01", "expense"), (B, A, 12.03, "2024-01-01", "expense"),
            (A, B, 12.03, "2024-02-28", "settlement"), (B, A, 124.99, "2024-02-26", "settlement"),
        ]:
            add(conn, lid, entry_type=kind, payer_key=payer, amount=amount, amount_base=amount,
                spent_date=day, split_mode="reimburse", beneficiaries_json=json.dumps([recipient]))
        for _ in range(203):
            add(conn, lid, split_mode="reimburse", beneficiaries_json=json.dumps([B]))
    full = check(peer, lid)
    assert full["debt_summary"]["outstanding_base"] == 203.01
    assert len(full["settlements"]) == 1
    assert "settlement_version" not in full
