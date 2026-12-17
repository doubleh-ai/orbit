"""The reviewed statement, live ledger and linked trip must agree down to a cent."""

from test_debt_ledger import A, B, book, delete, entry, ok
from test_ledger_reports import preview, read, share
from test_ledger_stages import accounts, item, trip  # noqa: F401

from server.debt import cents


def test_trip_and_reviewed_statement_recommend_the_same_transfers(accounts):
    owner, _, pid, lid = accounts
    people = f"/api/ledgers/{lid}/participants"
    c, d = [ok(owner.post(people, {"display_name": name}))["member_key"] for name in ("Chris", "Dex")]
    ok(entry(owner, lid, 10.01, payer_key=A, beneficiaries=[d]))
    ok(entry(owner, lid, 30, payer_key=c, beneficiaries=[B]))
    ok(entry(owner, lid, .02, repay=True, payer_key=B, beneficiaries=[c]))

    def compare():
        current = book(owner, lid)
        actual = trip(owner, pid)
        assert actual["balance_cny"] == {p["member_key"]: p["net_base"] for p in current["participants"]}
        expected = [(s["from_key"], s["to_key"], s["amount_base"]) for s in current["settlements"]]
        assert [(s["from_user"], s["to_user"], s["amount_cny"]) for s in actual["settlements"]] == expected
        report = preview(owner, lid)["report"]
        aliases = {p["member_key"]: r["name"] for p, r in zip(current["participants"], report["people"])}
        assert [(s["from_name"], s["to_name"], s["amount_base"]) for s in report["settlements"]] == [
            (aliases[payer], aliases[recipient], amount) for payer, recipient, amount in expected]
        return expected

    assert compare() == [(B, c, 29.98), (d, A, 10.01)]
    # Equal balances must also have deterministic counterparties after a roster reorder.
    ok(entry(owner, lid, 19.97, repay=True, payer_key=B, beneficiaries=[c]))
    tie = compare()
    members = f"/api/projects/{pid}/members"
    ok(delete(owner, members + "/" + B))
    assert compare() == tie
    ok(owner.post(members, {"username": B, "role": "editor"}))
    assert compare() == tie


def test_half_cent_refund_reconciles_member_summary_trip_and_restored_history(accounts):
    owner, _, pid, lid = accounts
    root = f"/api/ledgers/{lid}/entries"
    eid = ok(entry(owner, lid, 1, currency="USD", fx_rate_to_base=7.25, category="dining"))["id"]
    endpoint = f"{root}/{eid}/refund"
    first = ok(owner.post(endpoint, {"amount": .50}))["id"]

    def check(credit, remaining):
        current = book(owner, lid)
        assert current["total_base"] == remaining
        assert trip(owner, pid)["balance_cny"] == {A: remaining, B: -remaining}
        for person in ("", A, B):
            report = preview(owner, lid, person)["report"]
            totals = report["totals"]
            assert totals["refunded"] == (0 if person == B else credit)
            assert totals["refund_share"] == (0 if person == A else credit)
            assert totals["net"] == {"": 0, A: remaining, B: -remaining}[person]
            assert sum(report["by_category"].values()) == (0 if person == A else remaining)

    check(3.63, 3.62)
    token = share(owner, lid, B)
    ok(owner.post(endpoint, {"amount": .50, "refunded": .50}))
    check(7.25, 0)
    removed = ok(delete(owner, f"{root}/{first}"))
    check(3.63, 3.62)
    ok(owner.post(f"/api/trash/{removed['trash_id']}/restore"))
    check(7.25, 0)
    # The originally reviewed snapshot is immutable.
    public = ok(read(owner, token))["report"]
    assert public["totals"]["net"] == -3.62 and public["by_currency"]["USD"]["net"] == -.50


def test_member_reports_reconcile_to_locked_categories_and_currencies_after_multiple_refunds(accounts):
    owner, _, pid, lid = accounts
    base = f"/api/ledgers/{lid}"
    guest = ok(owner.post(base + "/participants", {"display_name": "Cora"}))["member_key"]
    for payer, amount, currency, rate in [(A, 11, "JPY", .046), (B, .03, "USD", 7.25), (guest, .45, "KRW", .005)]:
        eid = ok(owner.post(base + "/entries", {
            "title": "Ticket", "payer_key": payer, "amount": amount, "currency": currency,
            "fx_rate_to_base": rate, "split_mode": "shares", "splits": {A: 2, B: 3, guest: 4},
            "items": [item(.01), item(round(amount - .01, 2), category="transit")],
        }))["id"]
        for previous in (0, .01):
            ok(owner.post(f"{base}/entries/{eid}/refund", {"amount": .01, "refunded": previous}))
    summary = preview(owner, lid)["report"]
    personal = {key: preview(owner, lid, key)["report"] for key in (A, B, guest)}
    balances = trip(owner, pid)["balance_cny"]
    for key, report in personal.items():
        assert report["totals"]["net"] == balances[key]
    for category, amount in summary["by_category"].items():
        assert cents(amount) == sum(cents(r["by_category"].get(category, 0)) for r in personal.values())
    for currency, columns in summary["by_currency"].items():
        for field, amount in columns.items():
            assert cents(amount) == sum(cents(r["by_currency"].get(currency, {}).get(field, 0)) for r in personal.values())
