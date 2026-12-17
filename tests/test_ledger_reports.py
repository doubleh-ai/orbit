"""Full-history statement accounting and the independent read-only sharing boundary."""

import json

import pytest
from fastapi.testclient import TestClient
from test_debt_ledger import A, B, book, create, delete, entry, ok
from test_v0171_coop_fixes import _Actor, _setup

from server import db, ledger, security


@pytest.fixture
def actors(tmp_path, monkeypatch):
    monkeypatch.setattr(ledger, "_fetch_live_fx_to_cny", lambda: None)
    return _setup(tmp_path, monkeypatch)


def preview(actor, lid, key=""):
    return ok(actor.get(f"/api/ledgers/{lid}/report?member_key={key}"))


def share(actor, lid, key=""):
    reviewed = preview(actor, lid, key)
    response = actor.post(f"/api/ledgers/{lid}/report/share",
                          {"member_key": key, "preview_token": reviewed["preview_token"]})
    result = ok(response)
    assert result["shared_at"] >= reviewed["report"]["generated_at"]
    return result["token"]


def read(actor, token):
    anon = TestClient(actor.client.app)
    response = anon.post("/api/public/ledger-report", json={"token": token})
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["referrer-policy"] == "no-referrer"
    assert "noindex" in response.headers["x-robots-tag"]
    return response


def test_two_devices_cannot_settle_the_same_suggested_balance_twice(actors):
    maya, jo, _ = actors
    lid = create(maya, "shared")
    expense = {"request_id": "expense-retry-test"}
    assert ok(entry(maya, lid, 73, **expense)) == ok(entry(maya, lid, 73, **expense))
    assert entry(maya, lid, 74, **expense).status_code == 409
    action = {"repay": True, "settle_suggestion": True, "fx_rate_to_base": 1}
    receipt = {**action, "request_id": "suggestion-device-1"}
    assert ok(entry(maya, lid, 73, **receipt)) == ok(entry(maya, lid, 73, **receipt))
    assert entry(jo, lid, 73, **action, request_id="suggestion-device-2").status_code == 409
    assert not book(jo, lid)["settlements"]
    assert len(book(maya, lid)["entries"]) == 2


def test_multi_currency_partial_refund_settlement_and_personal_scope(actors):
    maya, jo, _ = actors
    lid = create(maya, "shared")
    path = f"/api/ledgers/{lid}"
    third = ok(maya.post(f"{path}/participants", {"display_name": "Unrelated Person"}))["member_key"]
    dinner = ok(entry(maya, lid, 123.45, currency="USD", fx_rate_to_base=7.2, category="dining",
                      title="Dinner", note="private memo", split_mode="exact", splits={A: 90, B: 33.45},
                      beneficiaries=[A, B], spent_date="2020-01-01"))
    ok(maya.post(f"{path}/entries/{dinner['id']}/refund", {"amount": 24.69}))
    ok(entry(jo, lid, 30, repay=True, title="Partial settlement", spent_date="2030-03-04"))
    ok(entry(jo, lid, 40, payer_key=B, beneficiaries=[B], split_mode="equal", title="Food",
             category="groceries", spent_date="2031-01-01"))
    ok(entry(maya, lid, 99.99, currency="EUR", fx_rate_to_base=8, payer_key=third, beneficiaries=[third],
             title="Unrelated booking", category="stay", split_mode="equal", spent_date="2019-05-01"))
    report = ok(read(maya, share(maya, lid)))["report"]
    assert report["scope"] == "summary" and report["member_name"] is None and report["entry_count"] == 5
    assert report["start_date"] == "2019-05-01" and report["end_date"] == "2031-01-01"
    assert report["by_category"] == {"dining": 711.07, "groceries": 40, "stay": 799.92}
    assert report["totals"] == {"paid": 1728.76, "owed": 1728.76, "refunded": 177.77, "refund_share": 177.77,
                                "settled_out": 30, "settled_in": 30, "net": 0}
    assert report["by_currency"]["USD"] == {"paid": 123.45, "owed": 123.45, "refunded": 24.69,
                                              "refund_share": 24.69, "settled_out": 0, "settled_in": 0, "net": 0}
    assert report["settlements"] == [{"from_name": "J", "to_name": "maya", "amount_base": 162.67}]
    assert {p["name"]: p["net"] for p in report["people"]} == {
        p["display_name"]: p["net_base"] for p in book(maya, lid)["participants"]}
    owner = preview(maya, lid, A)["report"]
    assert owner["totals"] == {"paid": 888.84, "owed": 648, "refunded": 177.77, "refund_share": 129.60,
                               "settled_out": 0, "settled_in": 30, "net": 162.67}
    assert owner["by_category"] == {"dining": 518.4}
    purchase = next(row for row in owner["entries"] if row["entry_type"] == "expense")
    assert purchase["amount"] == 123.45 and purchase["shares"] == [{"name": "maya", "amount": 90, "amount_base": 648}]

    guest = ok(read(maya, share(maya, lid, B)))["report"]
    assert guest["scope"] == "member" and guest["member_name"] == "J" and guest["entry_count"] == 4
    assert guest["start_date"] == "2020-01-01" and guest["end_date"] == "2031-01-01"
    assert guest["by_category"] == {"dining": 192.67, "groceries": 40}
    assert guest["totals"] == {"paid": 40, "owed": 280.84, "refunded": 0, "refund_share": 48.17,
                               "settled_out": 30, "settled_in": 0, "net": -162.67}
    assert guest["people"] == [{"name": "J", **guest["totals"]}]
    assert guest["by_currency"]["USD"]["net"] == -26.76
    expense = next(row for row in guest["entries"] if row["title"]["zh"] == "Dinner")
    assert expense == {
        "spent_date": "2020-01-01", "title": {"zh": "Dinner", "en": "Dinner"}, "entry_type": "expense",
        "category": "dining", "currency": "USD", "fx_rate_to_base": 7.2, "payer_name": "maya", "split_method": "exact",
        "amount": 33.45, "amount_base": 240.84, "shares": [{"name": "J", "amount": 33.45, "amount_base": 240.84}],
    }
    refund = next(row for row in guest["entries"] if row["entry_type"] == "refund")
    assert (refund["amount"], refund["amount_base"]) == (6.69, 48.17)
    transfer = next(row for row in guest["entries"] if row["entry_type"] == "settlement")
    assert transfer["payer_name"] == "J" and transfer["shares"] == [{"name": "maya", "amount": 30, "amount_base": 30}]
    for hidden in ("Unrelated", third, "EUR", "stay", "123.45", "888.84", "177.77", "2019-05-01"):
        assert hidden not in json.dumps(guest)
    for hidden in (A, B, "private memo", "created_by", "version", "note", "key", '"id"', "user_id", "role",
                   "share_token", "refund_of", "monthly_budget", "preview_token", "beneficiaries", "splits"):
        assert hidden not in json.dumps([guest, report])


def test_all_history_including_older_than_state_and_rounding_of_repeated_refunds(actors):
    maya, _, _ = actors
    lid = create(maya, "shared")
    earliest = ok(entry(maya, lid, .03, currency="USD", fx_rate_to_base=7.3, split_mode="shares",
                        beneficiaries=[A, B], splits={A: 1, B: 1}, title="Oldest", spent_date="2014-01-01"))
    for previous in (0, .01, .02):
        ok(maya.post(f"/api/ledgers/{lid}/entries/{earliest['id']}/refund", {"amount": .01, "refunded": previous}))
    for member in (A, B, ""):
        statement = preview(maya, lid, member)["report"]
        assert statement["totals"]["net"] == statement["by_currency"]["USD"]["net"] == 0
        assert statement["totals"]["refund_share"] == statement["totals"]["owed"]
    with db.get_db() as conn:
        conn.executemany(
            """INSERT INTO ledger_entries(ledger_id,payer_key,amount,amount_base,title_zh,title_en,spent_date,created_at)
               VALUES(?,?,.02,.02,'Coffee','Coffee','2032-01-01',unixepoch())""", [(lid, A)] * 201)
    assert len(book(maya, lid)["entries"]) == 200
    result = ok(read(maya, share(maya, lid, A)))["report"]
    assert len(result["entries"]) == result["entry_count"] == 205
    assert result["entries"][-1]["title"]["en"] == "Oldest"
    assert result["totals"]["net"] == 2.01
    assert result["start_date"] == "2014-01-01" and result["end_date"] == "2032-01-01"


def test_debt_both_directions_and_unrelated_debts_are_independent(actors):
    maya, jo, _ = actors
    lid = create(maya)
    third = ok(maya.post(f"/api/ledgers/{lid}/participants", {"display_name": "Hidden"}))["member_key"]
    ok(entry(maya, lid, 150))
    ok(entry(jo, lid, 50, repay=True))
    ok(entry(jo, lid, 40, payer_key=B, beneficiaries=[A]))
    ok(entry(maya, lid, 20, repay=True, payer_key=A, beneficiaries=[B]))
    ok(entry(maya, lid, 500, payer_key=A, beneficiaries=[third], title="Other loan"))
    result = ok(read(maya, share(maya, lid, B)))["report"]
    assert result["kind"] == "debt"
    assert result["totals"] == {"paid": 40, "owed": 150, "refunded": 0, "refund_share": 0,
                                "settled_out": 50, "settled_in": 20, "net": -80}
    assert result["entry_count"] == 4 and "Hidden" not in json.dumps(result) and "Other loan" not in json.dumps(result)
    assert {(item["from_name"], item["to_name"], item["amount_base"]) for item in result["settlements"]} == {
        ("J", "maya", 100), ("maya", "J", 20)}
    assert all(len(item["shares"]) == 1 for item in result["entries"])
    full = ok(read(maya, share(maya, lid)))["report"]
    state = book(maya, lid)
    expected = state["debt_summary"]
    assert full["totals"]["paid"] == expected["advanced_base"] == 690
    assert full["totals"]["settled_in"] == expected["repaid_base"] == 70
    assert sum(s["amount_base"] for s in full["settlements"]) == expected["outstanding_base"] == 620
    names = {p["member_key"]: p["display_name"] for p in state["participants"]}
    for statement, target in ((full, ""), (result, B), (preview(maya, lid, A)["report"], A)):
        assert statement["settlements"] == [
            {"from_name": names[pair["debtor_key"]], "to_name": names[pair["creditor_key"]],
             "amount_base": pair["outstanding_base"]}
            for pair in expected["pairs"]
            if not target or target in (pair["debtor_key"], pair["creditor_key"])
        ]


@pytest.mark.parametrize("role", ["editor", "viewer"])
def test_only_owner_can_issue_or_revoke_even_if_book_accepts_guest_writes(actors, role):
    maya, jo, _ = actors
    lid = create(maya, "shared", role=role)
    path = f"/api/ledgers/{lid}/report"
    viewer = preview(jo, lid)
    assert viewer["can_share"] is False and viewer["shared_at"] is None and viewer["preview_token"] == ""
    assert viewer["report"]["entry_count"] == 0 and viewer["report"]["start_date"] == ""
    assert maya.get(f"{path}?member_key=unknown").status_code == 404
    outsider = _Actor(maya.client.app, "notamember", "Outsider")
    assert outsider.get(path).status_code == 404
    assert TestClient(maya.client.app).get(path).status_code == 401
    link = share(maya, lid)
    payload = {"preview_token": preview(maya, lid)["preview_token"]}
    assert maya.client.post(f"{path}/share", json=payload).status_code == 403
    assert jo.post(f"{path}/share", {"preview_token": viewer["preview_token"]}).status_code == 403
    for actor, status in ((jo, 403), (outsider, 404)):
        assert actor.post(f"{path}/share", payload).status_code == status
        assert delete(actor, f"{path}/share").status_code == status
    assert preview(jo, lid)["shared_at"] is None and preview(maya, lid)["shared_at"] is not None
    old = ok(maya.patch(f"/api/ledgers/{lid}", {"share_enabled": True, "share_allow_write": True}))["share_token"]
    assert read(maya, old).status_code == 404
    guest = TestClient(maya.client.app)
    assert guest.get(f"/api/public/ledger/{link}").status_code == 404
    assert guest.post(f"/api/public/ledger/{link}/entries", json={"title": "blocked", "amount": 5}).status_code == 404
    assert guest.post("/api/public/ledger-report", json={"token": link, "member_key": A}).status_code == 422
    assert read(maya, link).status_code == 200
    with db.get_db() as conn:
        stored = conn.execute("SELECT * FROM ledger_report_shares WHERE ledger_id=?", (lid,)).fetchone()
        assert stored["token_hash"] == security.token_hash(link) and link not in str(tuple(stored))


def test_previews_are_bound_to_scope_and_snapshots_rotate_and_revoke_independently(actors):
    maya, jo, _ = actors
    lid = create(maya, "shared")
    path = f"/api/ledgers/{lid}/report/share"
    ok(entry(maya, lid, 30))
    reviewed = preview(maya, lid, B)
    body = {"member_key": B, "preview_token": reviewed["preview_token"]}
    assert maya.post(path, {**body, "member_key": ""}).status_code == 409
    same_title = create(maya, "shared")
    ok(entry(maya, same_title, 30))
    assert maya.post(f"/api/ledgers/{same_title}/report/share", body).status_code == 409
    assert maya.post(path, {**body, "report": {"total": 1}}).status_code == 422
    first = ok(maya.post(path, body))
    expected = {**reviewed["report"], "generated_at": first["shared_at"]}
    full = share(maya, lid)
    ok(entry(jo, lid, 100, title="Future record"))
    assert maya.post(path, body).status_code == 409
    assert ok(read(maya, first["token"])) == {"report": expected}
    assert ok(read(maya, full))["report"]["entry_count"] == 1
    replacement = share(maya, lid, B)
    assert first["token"] != replacement and read(maya, first["token"]).status_code == 404
    assert ok(read(maya, replacement))["report"]["entry_count"] == 2
    ok(delete(maya, f"{path}?member_key={B}"))
    assert read(maya, replacement).status_code == 404 and preview(maya, lid, B)["shared_at"] is None
    assert read(maya, full).status_code == 200
    ok(delete(maya, path))
    assert read(maya, full).status_code == 404


def test_account_aliases_and_removal_retire_all_links_permanently(actors):
    maya, jo, _ = actors
    lid = create(maya, "shared")
    with db.get_db() as conn:
        conn.execute("UPDATE ledger_participants SET display_name=member_key WHERE ledger_id=?", (lid,))
    ok(entry(maya, lid, 25))
    ok(entry(jo, lid, 20, repay=True, title=f"{B} -> {A}"))
    links = [share(maya, lid, key) for key in ("", A, B)]
    review = preview(maya, lid, B)
    text = read(maya, links[0]).text
    assert A not in text and B not in text and "#2 -> #1" in text
    ok(delete(maya, f"/api/ledgers/{lid}/participants/{B}"))
    ok(maya.post(f"/api/ledgers/{lid}/participants", {"username": B}))
    assert all(read(maya, token).status_code == 404 for token in links)
    assert maya.post(f"/api/ledgers/{lid}/report/share", {
        "member_key": B, "preview_token": review["preview_token"],
    }).status_code == 409
    latest = share(maya, lid)
    item = ok(delete(maya, f"/api/ledgers/{lid}"))
    assert read(maya, latest).status_code == 404
    ok(maya.post(f"/api/trash/{item['trash_id']}/restore"))
    assert read(maya, latest).status_code == 404


def test_trip_linked_report_and_project_membership_boundaries(actors):
    maya, jo, trip = actors
    lid = next(b["id"] for b in ok(maya.get("/api/state"))["ledgers"] if b["project_id"] == trip)
    ok(maya.post(f"/api/trips/{trip}/expenses", {
        "payer": A, "amount": 4200, "currency": "JPY", "category": "dining",
        "title": "Trip dinner", "beneficiaries": [A, B],
    }))
    linked = preview(jo, lid, B)["report"]
    assert linked["kind"] == "trip" and linked["by_currency"]["JPY"]["owed"] == 2100
    assert linked["totals"]["net"] == next(p["net_base"] for p in book(maya, lid)["participants"] if p["member_key"] == B)
    token = share(maya, lid, B)
    companion = ok(maya.post(f"/api/trips/{trip}/companions", {"display_name": "Anna"}))["companion"]["username"]
    assert read(maya, token).status_code == 200
    ok(delete(maya, f"/api/trips/{trip}/companions/{companion}"))
    assert read(maya, token).status_code == 404
    links = [share(maya, lid, key) for key in ("", B)]
    reviewed = preview(maya, lid, B)
    ok(delete(maya, f"/api/projects/{trip}/members/{B}"))
    assert jo.get(f"/api/ledgers/{lid}/report").status_code == 404
    assert all(read(maya, token).status_code == 404 for token in links)
    assert maya.post(f"/api/ledgers/{lid}/report/share", {
        "member_key": B, "preview_token": reviewed["preview_token"],
    }).status_code == 409


def test_existing_public_surfaces_cannot_read_report_tokens_or_revision_fields(actors):
    maya, _, trip = actors
    lid = next(b["id"] for b in ok(maya.get("/api/state"))["ledgers"] if b["project_id"] == trip)
    ok(entry(maya, lid, 90, title="Detail in statement", note="Private memo"))
    base = f"/api/ledgers/{lid}"
    collaboration = ok(maya.patch(base, {"share_enabled": True}))["share_token"]
    summary = ok(maya.post(f"/api/trips/{trip}/expense-summary-share"))["share_path"].split("=")[1]
    guest = TestClient(maya.client.app)
    endpoints = (f"/api/public/ledger/{collaboration}", f"/api/public/trip-expense-summary/{summary}")
    before = [ok(guest.get(path)) for path in endpoints]
    token = share(maya, lid, B)
    digest = preview(maya, lid, B)["preview_token"]
    assert guest.get(f"/api/public/trip-expense-summary/{token}").status_code == 404
    assert read(maya, summary).status_code == 404
    after = [ok(guest.get(path)) for path in endpoints]
    for payload in (before[0], after[0]):
        payload["fx_rates"].pop("updated_at")  # The fallback rate's timestamp is sampled on each request.
    assert before == after
    assert set(after[1]) == {"title", "people", "total_cny", "settlements"}
    assert "Detail in statement" not in json.dumps(after[1])
    private = {"version", "edit_revision", "can_edit", "owed", "owed_base", "request_digest", "request_id"}
    assert all(not (private & row.keys()) for row in after[0]["entries"])
    for secret in (token, digest, security.token_hash(token), "report_json", "preview_token", "shared_at"):
        assert secret not in json.dumps(after)
    ok(delete(maya, f"{base}/report/share?member_key={B}"))
    assert read(maya, token).status_code == 404
    assert all(guest.get(path).status_code == 200 for path in endpoints)


def test_optional_nicknames_only_change_the_reviewed_projection(actors):
    maya, jo, _ = actors
    lid = create(maya, "shared")
    ok(entry(maya, lid, 40))
    path = f"/api/ledgers/{lid}/report"
    body = {"member_key": B, "public_names": {A: "Papa", B: "Joey"}}
    draft = ok(maya.post(f"{path}/preview", body))
    assert draft["report"]["member_name"] == "Joey"
    assert draft["report"]["entries"][0]["payer_name"] == "Papa"
    body["preview_token"] = draft["preview_token"]
    assert maya.post(f"{path}/share", {**body, "public_names": {B: "New"}}).status_code == 409
    assert jo.post(f"{path}/share", body).status_code == 403
    token = ok(maya.post(f"{path}/share", body))["token"]
    public = ok(read(maya, token))["report"]
    assert public["member_name"] == "Joey" and public["settlements"][0]["to_name"] == "Papa"
    assert "public_names" not in public and preview(maya, lid, B)["report"]["member_name"] == "J"
    assert maya.post(f"{path}/preview", {"public_names": {A: B}}).status_code == 422


def test_owner_purchase_context_is_separate_and_personal_titles_redact_other_members(actors):
    maya, jo, _ = actors
    lid = create(maya, "shared")
    ledger_url = f"/api/ledgers/{lid}"
    path = f"{ledger_url}/report"
    third = ok(maya.post(f"{ledger_url}/participants", {"display_name": "陈小海"}))["member_key"]
    ok(entry(maya, lid, 175, beneficiaries=[A, B, third], split_mode="shares", splits={A: 2, B: 1, third: 4},
             title="与陈小海吃饭"))
    ok(entry(maya, lid, 29, beneficiaries=[A], title="Unrelated outing"))
    default = preview(maya, lid, B)
    assert "purchase_context" not in default
    assert default["report"]["entries"][0]["title"] == {"zh": "与…吃饭", "en": "与…吃饭"}
    assert default["report"]["entries"][0]["split_method"] == "shares"
    assert default["report"]["entries"][0]["shares"] == [{"name": "J", "amount": 25, "amount_base": 25}]
    assert default["report"]["entry_count"] == 1

    body = {"member_key": B, "include_purchase_context": True}
    assert jo.post(f"{path}/preview", body).status_code == 403
    detailed = ok(maya.post(f"{path}/preview", body))
    assert detailed["purchase_context"] == [{"index": 0, "amount": 175, "amount_base": 175, "count": 3,
                                             "own_weight": 1, "total_weight": 7}]
    assert detailed["preview_token"] == default["preview_token"]
    assert detailed["report"]["entries"] == default["report"]["entries"]

    assert maya.post(f"{path}/share", {**body, "preview_token": detailed["preview_token"]}).status_code == 422
    token = share(maya, lid, B)
    public = ok(read(maya, token))["report"]
    # Epoch seconds can contain the purchase amount by coincidence.
    assert isinstance(public["generated_at"], int) and public["generated_at"] > 0
    content = json.dumps({k: v for k, v in public.items() if k != "generated_at"}, ensure_ascii=False)
    for hidden in ("purchase_context", "陈小海", third, "175", "Unrelated outing", "weight"):
        assert hidden not in content
    full = preview(maya, lid)["report"]
    assert {row["name"]: row["weight"] for row in full["entries"][1]["shares"]} == {"maya": 2, "J": 1, "陈小海": 4}

    # The original snapshot shape stays valid and immutable after the live book changes.
    public.pop("settlements_partial")
    for row in public["entries"]:
        row.pop("split_method")
    with db.get_db() as conn:
        conn.execute("UPDATE ledger_report_shares SET report_json=? WHERE token_hash=?",
                     (json.dumps(public), security.token_hash(token)))
    ok(entry(maya, lid, 10, title="New entry after snapshot"))
    assert ok(read(maya, token)) == {"report": public}


def test_personal_suggestions_do_not_disclose_indirect_settlement_parties(actors):
    maya, _, _ = actors
    lid = create(maya, "shared")
    third = ok(maya.post(f"/api/ledgers/{lid}/participants", {"display_name": "Hidden Creditor"}))["member_key"]
    ok(entry(maya, lid, 40))
    ok(entry(maya, lid, 100, payer_key=third, beneficiaries=[A], title="Unrelated advance"))

    full = preview(maya, lid)["report"]
    assert {s["to_name"] for s in full["settlements"]} == {"Hidden Creditor"}
    public = ok(read(maya, share(maya, lid, B)))["report"]
    assert public["totals"]["net"] == -40
    assert public["settlements"] == [] and public["settlements_partial"] is True
    assert "Hidden Creditor" not in json.dumps(public)


def test_owner_can_reconcile_payer_and_member_without_publishing_private_split_basis(actors):
    maya, jo, trip = actors
    lid = next(b["id"] for b in ok(maya.get("/api/state"))["ledgers"] if b["project_id"] == trip)
    base = f"/api/ledgers/{lid}"
    path = base + "/report"
    # Distinct accounts can share a display name. Compare by member key, never by label.
    names = {A: "Sam", B: "Sam"}
    dinner = ok(entry(maya, lid, 5, split_mode="equal", beneficiaries=[A, B], title="Dinner", note="Private memo"))
    edit = f"{base}/entries/{dinner['id']}"
    rev = ok(maya.get(edit))["version"]
    old = preview(maya, lid, B)["preview_token"]
    fixed = ok(maya.patch(edit, {"base_version": rev, "currency": "USD", "fx_rate_to_base": 7.5,
                                 "amount": 10.01, "split_mode": "shares", "splits": {A: .1, B: .2}}))
    assert maya.post(path + "/share", {"member_key": B, "preview_token": old}).status_code == 409
    ok(maya.post(edit + "/refund", {"amount": 1.01}))
    ok(entry(maya, lid, 12, title="Advance", split_mode="shares", splits={B: 2}))
    ok(entry(maya, lid, 999, title="Tentative", stage="estimate"))
    ok(entry(maya, lid, 24, title="Unallocated", allocation_pending=True))
    ok(entry(maya, lid, 21, title="Itemizing", stage="itemizing", split_mode="equal", beneficiaries=[A, B]))
    ok(entry(jo, lid, 1, title="Repayment", repay=True))
    whole = preview(maya, lid)["report"]
    people = {person["name"]: person["net"] for person in whole["people"]}
    for key, name, weight, paid in ((A, "Sam", .1, True), (B, "Sam (2)", .2, False)):
        params = {"member_key": key, "public_names": names}
        detailed = ok(maya.post(path + "/preview", {**params, "include_purchase_context": True}))
        report = detailed["report"]
        assert report["member_name"] == name
        assert report["totals"]["net"] == people["maya" if paid else "J"]
        assert report["totals"].get("pending", 0) == (24 if paid else 0)
        context = {report["entries"][row["index"]]["title"]["en"]: row for row in detailed["purchase_context"]}
        assert set(context) == {"Dinner", "Advance", "Itemizing"}
        assert context["Advance"]["own_weight"] == (0 if paid else 2)
        assert context["Advance"]["count"] == 1
        assert context["Itemizing"]["count"] == 2 and "total_weight" not in context["Itemizing"]
        dinner = context["Dinner"]
        assert dinner["count"] == 2 and dinner["amount"] == 10.01 and dinner["amount_base"] == 75.08
        assert dinner["own_weight"] == weight and dinner["total_weight"] == .3
        charge = report["entries"][dinner["index"]]
        assert charge["split_method"] == "shares"
        assert charge["shares"] == [{"name": name, "amount": fixed["owed"][key], "amount_base": fixed["owed_base"][key]}]
        token = ok(maya.post(path + "/share", {**params, "preview_token": detailed["preview_token"]}))["token"]
        public = ok(read(maya, token))["report"]
        assert public["entries"] == report["entries"]
        for private in ("Private memo", "Tentative", "purchase_context", "weight", A, B):
            assert private not in json.dumps(public)
        if not paid:
            assert "10.01" not in json.dumps(public) and "75.08" not in json.dumps(public)
        ok(delete(maya, path + "/share?member_key=" + key))
        assert read(maya, token).status_code == 404


def test_account_handles_inside_labels_never_reach_a_statement(actors):
    maya, _, _ = actors
    lid = create(maya, "shared")
    with db.get_db() as conn:
        conn.execute("UPDATE ledger_participants SET display_name=? WHERE ledger_id=? AND member_key=?",
                     (f"Alex (@{A})", lid, A))
    ok(entry(maya, lid, 10, title=f"Taxi · Alex (@{A})"))
    for key in ("", B):
        public = ok(read(maya, share(maya, lid, key)))["report"]
        assert A not in json.dumps(public) and public["entries"][0]["payer_name"] == "#1"
    bad = {"member_key": B, "public_names": {B: f"Traveler @{A.upper()}"}}
    assert maya.post(f"/api/ledgers/{lid}/report/preview", bad).status_code == 422


def test_trip_and_ledger_lock_the_same_half_cent_and_reject_inconsistent_new_amounts(actors, monkeypatch):
    maya, _, trip = actors
    lid = next(b["id"] for b in ok(maya.get("/api/state"))["ledgers"] if b["project_id"] == trip)
    trip_path = f"/api/trips/{trip}/expenses"
    monkeypatch.setattr(ledger, "default_fx_to_cny", lambda: {"CNY": 1, "USD": 7.22})
    data = {"payer": A, "title": "Fare", "amount": .25, "currency": "USD", "beneficiaries": [A, B]}
    ok(maya.post(trip_path, data))
    ok(entry(maya, lid, .25, currency="USD", fx_rate_to_base=7.22, split_mode="equal", beneficiaries=[A, B]))
    # 0.25 × 7.22 = 1.805. The original and base currency round independently.
    for key, expected in (("", 3.62), (A, 1.80), (B, 1.82)):
        report = preview(maya, lid, key)["report"]
        assert report["totals"]["owed"] == expected
        first, second = report["entries"]
        assert first["shares"] == second["shares"]
    assert maya.post(trip_path, {**data, "amount": 1.005}).status_code == 422
    assert entry(maya, lid, 1.005, currency="USD", fx_rate_to_base=7.22).status_code == 422
    assert entry(maya, lid, 33, currency="CNY", fx_rate_to_base=2).status_code == 422
    assert preview(maya, lid)["report"]["entry_count"] == 2
