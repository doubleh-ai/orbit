"""Directed debt accounting through authenticated ledger, conversion, and trash APIs."""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest

from server import db as db_mod, ledger
from test_v0171_coop_fixes import _Actor, _setup


A, B = "mayademo", "jodemo"


@pytest.fixture
def people(tmp_path, monkeypatch):
    monkeypatch.setattr(ledger, "_fetch_live_fx_to_cny", lambda: None)
    maya, jo, _ = _setup(tmp_path, monkeypatch)
    return maya, jo


def create(owner, kind="debt", currency="CNY", role="editor"):
    response = owner.post("/api/ledgers", {"kind": kind, "name": "投影仪往来", "base_currency": currency})
    assert response.status_code == 201, response.text
    lid = response.json()["id"]
    add = owner.post(f"/api/ledgers/{lid}/participants", {"username": B, "role": role})
    assert add.status_code == 201, add.text
    return lid


def book(actor, lid):
    res = actor.get("/api/state")
    assert res.status_code == 200, res.text
    return next(row for row in res.json()["ledgers"] if row["id"] == lid)


def entry(actor, lid, amount, *, repay=False, **overrides):
    body = {"title": "还款" if repay else "垫付投影仪", "entry_type": "settlement" if repay else "expense",
            "currency": "CNY", "amount": amount, "payer_key": B if repay else A, "beneficiaries": [A if repay else B],
            "split_mode": "reimburse", **overrides}
    return actor.post(f"/api/ledgers/{lid}/entries", body)


def ok(response):
    assert response.status_code in (200, 201), response.text
    return response.json()


def delete(actor, path):
    return actor.client.delete(path, headers={"X-Orbit-CSRF": actor.csrf})


def summary(actor, lid, advanced, repaid, outstanding):
    snap = book(actor, lid)
    assert snap["kind"] == "debt"
    assert snap["debt_summary"] == {
        "advanced_base": advanced, "repaid_base": repaid, "outstanding_base": outstanding,
        "pairs": [{"debtor_key": B, "creditor_key": A, "advanced_base": advanced,
                   "repaid_base": repaid, "outstanding_base": outstanding}],
    }


def test_equipment_partial_full_cent_and_directed_permissions(people):
    maya, jo = people
    lid = create(maya)
    advance = ok(entry(maya, lid, 8421.36))
    ok(entry(jo, lid, 365, repay=True))
    for actor in people:
        summary(actor, lid, 8421.36, 365, 8056.36)
    for opts in ({"payer_key": A}, {"beneficiaries": [B]}, {"beneficiaries": [A, B]},
                 {"beneficiaries": []}, {"payer_key": "stranger"}, {"currency": "USD"},
                 {"split_mode": "equal"}, {"fx_rate_to_base": 2}):
        assert entry(jo, lid, 0.01, repay=True, **opts).status_code == 422
    assert entry(jo, lid, .001, repay=True).status_code == 422
    assert entry(jo, lid, 0, repay=True).status_code == 422
    assert entry(jo, lid, 8056.37, repay=True).status_code == 422
    assert entry(jo, lid, 1, repay=True, payer_key=A, beneficiaries=[B]).status_code == 422
    assert delete(jo, f"/api/ledgers/{lid}/entries/{advance['id']}").status_code == 403
    assert delete(maya, f"/api/ledgers/{lid}/entries/{advance['id']}").status_code in (409, 422)
    ok(entry(jo, lid, 8056.35, repay=True))
    summary(maya, lid, 8421.36, 8421.35, .01)
    ok(entry(jo, lid, .01, repay=True))
    summary(jo, lid, 8421.36, 8421.36, 0)
    assert entry(jo, lid, .01, repay=True).status_code == 422
    assert delete(maya, f"/api/ledgers/{lid}/participants/{B}").status_code == 409


def test_viewer_and_nonmember_cannot_write_or_preview_conversion(people):
    maya, jo = people
    lid = create(maya, role="viewer")
    ok(entry(maya, lid, 100))
    outsider = _Actor(maya.client.app, "outsideuser", "Outsider")
    for actor, expected in [(jo, 403), (outsider, 404)]:
        assert entry(actor, lid, 10, repay=True).status_code == expected
        assert actor.get(f"/api/ledgers/{lid}/conversion-entries").status_code in (403, 404)
        assert actor.post(f"/api/ledgers/{lid}/debt-conversion", {"entries": []}).status_code in (403, 404)
    assert not any(r["id"] == lid for r in outsider.get("/api/state").json()["ledgers"])
    summary(jo, lid, 100, 0, 100)


def test_debt_to_shared_preserves_transactions_and_balances(people):
    maya, jo = people
    lid = create(maya)
    ok(entry(maya, lid, 100))
    ok(entry(jo, lid, 30, repay=True))
    before = book(maya, lid)
    path = f"/api/ledgers/{lid}/shared-conversion"
    assert jo.post(path).status_code == 403
    assert book(maya, lid)["kind"] == "debt"
    ok(maya.post(path))
    after = book(maya, lid)
    assert after["kind"] == "shared"
    assert [(e["id"], e["amount_base"], e["payer_key"], e["beneficiaries"], e["entry_type"]) for e in after["entries"]] == [
        (e["id"], e["amount_base"], e["payer_key"], e["beneficiaries"], e["entry_type"]) for e in before["entries"]]
    assert {p["member_key"]: p["net_base"] for p in after["participants"]} == {p["member_key"]: p["net_base"] for p in before["participants"]}
    assert maya.post(path).status_code == 409


def test_all_supported_base_currencies_and_history_beyond_display_limit(people):
    maya, jo = people
    for currency in ledger.SUPPORTED_CURRENCIES:
        lid = create(maya, currency=currency)
        ok(entry(maya, lid, 12.34, currency=currency))
        ok(entry(jo, lid, 2.33, repay=True, currency=currency))
        summary(jo, lid, 12.34, 2.33, 10.01)
    lid = create(maya)
    first = ok(entry(maya, lid, 100, spent_date="2020-01-01"))["id"]
    # Seed a long existing history using exactly the shape persisted by the write endpoint.
    # The oldest advance lies outside the 200 visible entries but still covers repayments.
    with db_mod.get_db() as db:
        row = dict(db.execute("SELECT * FROM ledger_entries WHERE id=?", (first,)).fetchone())
        del row["id"]
        row.update(amount=.01, amount_base=.01, spent_date="2031-04-01")
        db.executemany(f"INSERT INTO ledger_entries({','.join(row)}) VALUES({','.join('?' for _ in row)})",
                       [tuple(row.values())] * 201)
    ok(entry(jo, lid, 102, repay=True))
    summary(maya, lid, 102.01, 102, .01)
    listing = book(maya, lid)["entries"]
    assert len(listing) == 200 and first not in {e["id"] for e in listing}
    assert len(ok(maya.get(f"/api/ledgers/{lid}/conversion-entries"))["entries"]) == 203


def test_concurrent_repayments_cannot_both_spend_same_balance(people):
    maya, jo = people
    lid = create(maya)
    ok(entry(maya, lid, .01))
    gate = Barrier(2)
    def settle(actor):
        gate.wait(timeout=5)
        return entry(actor, lid, .01, repay=True).status_code
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(settle, people)) == [201, 422]
    summary(jo, lid, .01, .01, 0)


def test_two_devices_repaying_same_partial_balance_check_receipt_first(people):
    maya, jo = people
    lid = create(maya)
    ok(entry(maya, lid, 100))
    ids = {p["member_key"]: p["id"] for p in book(maya, lid)["participants"]}
    context = {"payer_id": ids[B], "recipient_id": ids[A], "advanced_base": 100, "repaid_base": 0}
    barrier = Barrier(2)

    def repay(i):
        barrier.wait(timeout=5)
        return entry(people[i], lid, 10, repay=True, debt_context=context, request_id=f"partial-payment-{i}")

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(repay, range(2)))
    statuses = [r.status_code for r in results]
    assert sorted(statuses) == [201, 409]
    i = statuses.index(201)
    replay = entry(people[i], lid, 10, repay=True, debt_context=context, request_id=f"partial-payment-{i}")
    assert ok(replay)["id"] == results[i].json()["id"]
    updated = {**context, "repaid_base": 10}
    assert entry(people[i], lid, 10, repay=True, debt_context=updated, request_id=f"partial-payment-{i}").status_code == 409
    assert entry(jo, lid, 90.01, repay=True, debt_context=updated).status_code == 422
    ok(entry(jo, lid, 10, repay=True, debt_context=updated))
    summary(maya, lid, 100, 20, 80)
    # Equal net outstanding can hide a new advance and repayment.
    ok(entry(maya, lid, 20))
    assert entry(jo, lid, 10, repay=True, debt_context=context).status_code == 409
    summary(maya, lid, 120, 20, 100)


def test_late_settlement_cannot_pay_the_next_equal_amount(people, monkeypatch):
    from server import app
    monkeypatch.setattr(app, "_STATE_PREVIEW", 1)
    maya, jo = people
    lid = create(maya, kind="shared")
    ok(entry(maya, lid, 23))
    ok(entry(maya, lid, 35))
    before = book(jo, lid)
    assert len(before["entries"]) == 1
    action = {"repay": True, "settle_suggestion": True, "fx_rate_to_base": 1,
              "settlement_version": before["settlement_version"]}
    original = ok(entry(jo, lid, 58, request_id="paid-first-round", **action))
    ok(entry(maya, lid, 58))
    after = book(maya, lid)
    assert after["settlements"] == before["settlements"]
    assert after["settlement_version"] != before["settlement_version"]
    # A lost response may be retried, but a stale click on a second device cannot
    # pay the new obligation, even though the suggestion looks identical.
    assert ok(entry(jo, lid, 58, request_id="paid-first-round", **action)) == original
    assert entry(maya, lid, 58, request_id="late-first-round", **action).status_code == 409
    assert book(jo, lid)["settlement_version"] == after["settlement_version"]
    action["settlement_version"] = after["settlement_version"]
    assert entry(jo, lid, 58, request_id="paid-first-round", **action).status_code == 409
    ok(entry(maya, lid, 58, request_id="paid-next-round-1", **action))
    assert not book(maya, lid)["settlements"]


def test_debt_checks_are_directional_and_cannot_target_a_different_book_type(people):
    maya, jo = people
    lid = create(maya)
    ids = {p["member_key"]: p["id"] for p in book(maya, lid)["participants"]}
    context = {"payer_id": ids[A], "recipient_id": ids[B], "advanced_base": 0, "repaid_base": 0}
    ok(entry(jo, lid, 40, payer_key=B, beneficiaries=[A]))
    assert entry(maya, lid, 5, debt_context={**context, "payer_id": ids[A] + 10}).status_code == 409
    ok(entry(maya, lid, 5, debt_context=context))
    ok(maya.post(f"/api/ledgers/{lid}/shared-conversion"))
    assert entry(maya, lid, 5, debt_context={**context, "advanced_base": 5}).status_code == 409
    assert entry(jo, lid, 4, repay=True, debt_context={**context, "payer_id": ids[B],
                 "recipient_id": ids[A], "advanced_base": 5}).status_code == 409
    assert len(book(jo, lid)["entries"]) == 2


def test_conversion_uses_owner_classifications_and_locked_historical_fx(people):
    maya, jo = people
    lid = create(maya, kind="shared")
    old = book(maya, lid)
    assert old["kind"] == "shared" and "debt_summary" not in old
    # Titles deliberately describe the opposite role; only the owner's explicit choices determine direction.
    advance = ok(entry(maya, lid, 100, currency="USD", fx_rate_to_base=7.25, split_mode="equal",
                       beneficiaries=[A, B], title="我已经还款"))["id"]
    repayment = ok(entry(jo, lid, 25, payer_key=B, beneficiaries=[A, B], split_mode="equal",
                         title="垫付款（旧标签）"))["id"]
    path = f"/api/ledgers/{lid}/debt-conversion"
    classifications = [{"entry_id": advance, "entry_type": "expense", "counterparty_key": B},
                       {"entry_id": repayment, "entry_type": "settlement", "counterparty_key": A}]
    assert jo.get(f"/api/ledgers/{lid}/conversion-entries").status_code == 403
    assert jo.post(path, {"entries": classifications}).status_code == 403
    assert maya.post(path, {"entries": classifications[:1]}).status_code == 422
    assert maya.post(path, {"entries": [classifications[0], classifications[0]]}).status_code == 422
    assert maya.post(path, {"entries": [{**classifications[0], "counterparty_key": A}, classifications[1]]}).status_code == 422
    preview = ok(maya.post(path, {"entries": classifications}))
    assert not preview["converted"] and preview["debt_summary"]["outstanding_base"] == 700
    assert book(jo, lid)["kind"] == "shared"
    assert maya.post(path, {"entries": classifications, "confirm": True}).status_code == 409
    assert jo.post(path, {"entries": classifications, "confirm": True, "preview_token": preview["preview_token"]}).status_code == 403
    extra = ok(entry(jo, lid, 5, payer_key=B, beneficiaries=[A], title="同伴新录入"))["id"]
    stale = {"entries": classifications, "confirm": True, "preview_token": preview["preview_token"]}
    assert maya.post(path, stale).status_code == 409
    assert book(jo, lid)["kind"] == "shared"
    classifications.append({"entry_id": extra, "entry_type": "settlement", "counterparty_key": A})
    assert maya.post(path, stale).status_code == 409
    refreshed = ok(maya.post(path, {"entries": classifications}))
    ready = {"entries": classifications, "confirm": True, "preview_token": refreshed["preview_token"]}
    assert ok(maya.post(path, ready))["converted"]
    assert maya.post(path, ready).status_code == 409
    summary(jo, lid, 725, 30, 695)
    historical = {r["id"]:r for r in book(maya, lid)["entries"]}
    assert set(historical) == {advance, repayment, extra}
    assert historical[advance]["title"]["zh"] == "我已经还款"
    assert historical[advance]["currency"] == "USD" and historical[advance]["amount"] == 100
    assert historical[advance]["amount_base"] == 725 and historical[advance]["fx_rate_to_base"] == 7.25
    assert entry(maya, lid, 5, currency="USD").status_code == 422


def test_revoked_editor_cannot_restore_deleted_advance(people):
    maya, jo = people
    lid = create(maya)
    row = ok(entry(jo, lid, 100))["id"]
    removed = ok(delete(jo, f"/api/ledgers/{lid}/entries/{row}"))["trash_id"]
    ok(delete(maya, f"/api/ledgers/{lid}/participants/{B}"))
    attempt = jo.post(f"/api/trash/{removed}/restore")
    assert attempt.status_code in (403, 404, 409, 422), attempt.text
    assert book(maya, lid)["debt_summary"]["outstanding_base"] == 0


def test_read_only_debt_share_even_after_conversion_and_for_existing_links(people):
    a, b = people
    direct = create(a)
    assert not book(a, direct)["share_allow_write"]
    assert a.patch(f"/api/ledgers/{direct}", {"share_allow_write": True}).status_code == 422
    lid = create(a, kind="shared")
    token = ok(a.patch(f"/api/ledgers/{lid}", {"share_enabled": True, "share_allow_write": True}))["share_token"]
    base = f"/api/public/ledger/{token}"
    assert a.client.get(base).json()["share_allow_write"]
    path = f"/api/ledgers/{lid}/debt-conversion"
    preview = ok(a.post(path, {"entries": []}))
    ok(a.post(path, {"entries": [], "confirm": True, "preview_token": preview["preview_token"]}))
    assert not a.client.get(base).json()["share_allow_write"]
    # An old persisted token can still have its pre-conversion share flag.
    with db_mod.get_db() as db:
        db.execute("UPDATE ledgers SET share_allow_write=1 WHERE id=?", (lid,))
    assert not a.client.get(base).json()["share_allow_write"]
    assert a.client.post(base + "/parse", json={"text": "一元钱"}).status_code == 403
    assert a.client.post(base + "/entries", json={"title": "垫付", "payer_key": A, "beneficiaries": [B], "amount": .01,
                                                 "split_mode": "reimburse"}).status_code == 403
    assert book(b, lid)["debt_summary"]["outstanding_base"] == 0


def test_restoring_checks_saved_base_currency_and_original_participants(people):
    a, b = people
    lid = create(a)
    ident = ok(entry(a, lid, 725))["id"]
    tid = ok(delete(a, f"/api/ledgers/{lid}/entries/{ident}"))["trash_id"]
    ok(a.patch(f"/api/ledgers/{lid}", {"base_currency": "USD"}))
    restore = f"/api/trash/{tid}/restore"
    assert a.post(restore).status_code == 409
    assert book(a, lid)["debt_summary"]["outstanding_base"] == 0
    ok(a.patch(f"/api/ledgers/{lid}", {"base_currency": "CNY"}))
    ok(delete(a, f"/api/ledgers/{lid}/participants/{B}"))
    assert a.post(restore).status_code == 409
    ok(a.post(f"/api/ledgers/{lid}/participants", {"username": B, "role": "editor"}))
    ok(a.post(restore))
    summary(b, lid, 725, 0, 725)


def test_shared_conversion_preserves_original_base_and_signed_pairs_to_the_cent(people):
    a, b = people
    lid = create(a, kind="shared")
    row = ok(entry(a, lid, 100, currency="USD", fx_rate_to_base=7.25))["id"]
    assert a.patch(f"/api/ledgers/{lid}", {"base_currency": "USD"}).status_code == 409
    op = f"/api/ledgers/{lid}/debt-conversion"
    classes = {"entries": [{"entry_id": row, "entry_type": "expense", "counterparty_key": B}]}
    preview = ok(a.post(op, classes))
    ok(a.post(op, {**classes, "confirm": True, "preview_token": preview["preview_token"]}))
    ok(entry(b, lid, 724.99, repay=True))
    c = ok(a.post(f"/api/ledgers/{lid}/participants", {"display_name": "C"}))["member_key"]
    ok(entry(a, lid, .01, payer_key=c, beneficiaries=[A]))
    snap = book(a, lid)
    assert {(s["from_key"], s["to_key"], s["amount_base"]) for s in snap["settlements"]} == {(B,A,.01),(A,c,.01)}
    assert snap["debt_summary"]["outstanding_base"] == .02


def test_agent_checks_debt_currency_and_amount_before_normalizing(people):
    from server import agent_brain
    a, _ = people
    lid = create(a)
    body = {"type": "add_ledger_expense", "ledger_id": lid, "entry_type": "expense", "payer_key": A,
            "beneficiaries": [B], "amount": .01, "currency": "CNY", "title": "垫付"}
    with db_mod.get_db() as db:
        uid = db.execute("SELECT id FROM users WHERE username=?", (A,)).fetchone()[0]
        assert agent_brain.guard_action(db, uid, body, None)["amount"] == .01
        for extra in ({"amount": .019}, {"amount": True}, {"currency":"ZZZ"}, {"currency":""},
                      {"beneficiaries":[B, None]}):
            assert agent_brain.guard_action(db, uid, {**body, **extra}, None) is None
