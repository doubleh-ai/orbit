"""Collaboration links are smaller than member ledgers, including when totals are large."""
import json

from fastapi.testclient import TestClient

from server import db
from test_guest_ledger_receipt import CHECK, PIN, REQUEST, app, owner, shared, submit  # noqa: F401


def setup_link(owner):
    path, url = shared(owner)
    lid = int(path.rsplit("/", 1)[-1])
    owner.patch(path, {"monthly_budget": 1234567}).raise_for_status()
    with db.get_db() as conn:
        conn.execute("UPDATE ledger_participants SET display_name='Atlas' WHERE ledger_id=?", (lid,))
        key = conn.execute("SELECT member_key FROM ledger_participants WHERE ledger_id=?", (lid,)).fetchone()[0]
    return path, url, lid, key


def test_guest_only_sees_ledger_fields_and_own_receipt_after_unlock(app, owner):
    path, url, _, account = setup_link(owner)
    guest = TestClient(app)
    assert guest.get(url).json() == {"locked": True}
    owner.post(path + "/entries", {"title": "Meal", "amount": 45, "note": "private",
                                    "payer_key": account, "split_mode": "exact", "splits": {account: 45}}).raise_for_status()
    entry_id = submit(owner, url)
    response = guest.get(url, headers=PIN)
    assert response.status_code == 200 and "no-store" in response.headers["cache-control"]
    public = response.json()
    assert set(public) == {"locked", "name", "kind", "base_currency", "total_base", "participants",
                           "entries", "share_allow_write", "fx_rates", "truncated"}
    assert all(set(p) == {"member_key", "display_name", "net_base", "is_virtual"} for p in public["participants"])
    assert all(set(e) == {"id", "title", "spent_date", "entry_type", "payer_name", "payer_key", "amount", "currency",
                          "amount_base", "allocation_pending", "split_mode", "beneficiaries", "splits"}
               for e in public["entries"])
    key = next(p["member_key"] for p in public["participants"] if p["display_name"] == "Atlas")
    actual = next(e for e in public["entries"] if e["title"]["zh"] == "Meal")
    assert actual["payer_name"] == "Atlas" and actual["payer_key"] == key
    assert actual["beneficiaries"] == [key] and actual["splits"] == {key: 45}
    assert not public["truncated"] and public["total_base"] == 67
    for secret in (account, "private", "monthly_budget", url.split("/")[-1], REQUEST):
        assert secret not in response.text
    proof = guest.get(url, headers={**PIN, **CHECK}).json()
    assert proof["confirmed_entry_id"] == entry_id
    assert [e["created_by_label"] for e in proof["entries"] if "created_by_label" in e] == ["Visitor"]


def test_guest_split_references_work_for_parse_and_expire_with_link(app, owner):
    path, url, _, account = setup_link(owner)
    guest = TestClient(app)
    draft = guest.post(url + "/parse", headers=PIN, json={"text": "for Atlas only, taxi 24"}).json()["draft"]
    assert account not in json.dumps(draft)
    key = guest.get(url, headers=PIN).json()["participants"][0]["member_key"]
    assert draft["beneficiaries"] == [key] and key != account
    data = {"title": "Taxi", "amount": 24, "guest_name": "Visitor", "beneficiaries": [key],
            "splits": {key: 24}, "split_mode": "exact", "request_id": REQUEST}
    first = guest.post(url + "/entries", headers=PIN, json=data)
    assert first.status_code == 201
    assert guest.post(url + "/entries", headers=PIN, json=data).json() == first.json()
    saved = owner.get(path + "/entries/" + str(first.json()["id"])).json()
    assert saved["beneficiaries"] == [account] and saved["splits"] == {account: 24}
    owner.patch(path, {"share_enabled": False}).raise_for_status()
    new_token = owner.patch(path, {"share_enabled": True, "share_allow_write": True}).json()["share_token"]
    new_url = "/api/public/ledger/" + new_token
    assert guest.get(new_url, headers=PIN).json()["participants"][0]["member_key"] != key
    assert guest.post(new_url + "/entries", headers=PIN, json=data).status_code == 422
    assert guest.get(new_url, headers=PIN).json()["total_base"] == 24


def test_new_guest_name_is_not_an_account_key_or_another_visitors_receipt(app, owner):
    _, url, _, account = setup_link(owner)
    guest = TestClient(app)
    original = guest.get(url, headers=PIN).json()["participants"][0]["member_key"]

    def post(key, name, request):
        response = guest.post(url + "/entries", headers=PIN, json={
            "title": "Bus", "amount": 12, "payer_key": key, "guest_name": name, "request_id": "guest-" + request})
        assert response.status_code == 201
        rows = guest.get(url, headers=PIN).json()["entries"]
        return next(e["payer_key"] for e in rows if e["id"] == response.json()["id"])

    # Fresh forms send the display name as the initial payer. A confirmed
    # payer comes back as a link-local reference, even if its slug = its name.
    first = post("kai", "kai", "first-guest-001")
    assert first != original and post("kai", "kai", "first-guest-001") == first
    assert post(first, "kai", "first-guest-002") == first
    assert post("kai", "kai", "second-guest-01") != first
    assert post(account, account, "another-guest-1") != original
    assert len(guest.get(url, headers=PIN).json()["participants"]) == 4
    invalid = guest.post(url + "/entries", headers=PIN, json={
        "title": "Cafe", "amount": 9, "payer_key": "unknown", "guest_name": "kai"})
    assert invalid.status_code == 422


def test_public_guest_cannot_record_payments_or_private_notes(app, owner):
    path, url, _, _ = setup_link(owner)
    owner.post(path + "/participants", {"display_name": "Rider"}).raise_for_status()
    guest = TestClient(app)
    a, b = (p["member_key"] for p in guest.get(url, headers=PIN).json()["participants"])
    base = {"title": "Ticket", "amount": 10, "payer_key": a, "beneficiaries": [b], "split_mode": "reimburse"}
    for change in ({"entry_type": "settlement"}, {"entry_type": "refund"}, {"amount": -10},
                   {"stage": "estimate"}, {"note": "Private"}, {"allocation_pending": True}):
        assert guest.post(url + "/entries", headers=PIN, json={**base, **change}).status_code == 422
    assert not guest.get(url, headers=PIN).json()["entries"]
    result = guest.post(url + "/entries", headers=PIN, json=base)
    assert result.status_code == 201
    item = guest.get(url, headers=PIN).json()["entries"][0]
    assert item["payer_key"] == a and item["beneficiaries"] == [b]


def test_hidden_original_is_not_republished_by_visible_refund(app, owner):
    path, url, lid, account = setup_link(owner)
    raw = owner.post(path + "/entries", {"title": "Old rail ticket", "amount": 100, "spent_date": "2019-12-10",
                                          "payer_key": account})
    raw.raise_for_status()
    original = raw.json()["id"]
    owner.post(f"{path}/entries/{original}/refund", {"amount": 30}).raise_for_status()
    guest = TestClient(app)
    before = guest.get(url, headers=PIN).json()
    assert before["entries"][0]["refund_of"] == original and not before["truncated"]
    with db.get_db() as conn:
        conn.executemany(
            "INSERT INTO ledger_entries(ledger_id,payer_key,amount,amount_base,title_zh,title_en,spent_date,created_at)"
            " VALUES(?,?,1,1,'餐饮','Dinner','2020-01-01',?)", [(lid, account, n) for n in range(199)])
        conn.executemany(
            "INSERT INTO ledger_entries(ledger_id,payer_key,amount,amount_base,title_zh,title_en,spent_date,created_at,stage)"
            " VALUES(?,?,999,999,'私人估算','Hidden estimate','2099-12-31',?,'estimate')", [(lid, account, n) for n in range(12)])
    after = guest.get(url, headers=PIN).json()
    assert after["truncated"] and len(after["entries"]) == 200
    assert after["total_base"] == 269 and "Old rail ticket" not in json.dumps(after)
    assert after["entries"][0]["title"] == {"zh": "退款", "en": "Refund"}
    assert "refund_of" not in after["entries"][0] and "Hidden estimate" not in json.dumps(after)
    assert all(e["id"] != original for e in after["entries"])


def test_debt_pairs_and_payments_use_the_same_link_references(app, owner):
    lid = owner.post("/api/ledgers", {"name": "Loan", "kind": "debt"}).json()["id"]
    path = f"/api/ledgers/{lid}"
    with db.get_db() as conn:
        conn.execute("UPDATE ledger_participants SET display_name='Atlas' WHERE ledger_id=?", (lid,))
        a = conn.execute("SELECT member_key FROM ledger_participants WHERE ledger_id=?", (lid,)).fetchone()[0]
    b = owner.post(path + "/participants", {"display_name": "River"}).json()["member_key"]
    for kind, amount, payer, recipient in (("expense", 20, a, b), ("settlement", 5, b, a)):
        owner.post(path + "/entries", {"title": "Dinner", "amount": amount, "payer_key": payer, "note": "private",
                                       "entry_type": kind, "beneficiaries": [recipient], "split_mode": "reimburse"}).raise_for_status()
    token = owner.patch(path, {"share_enabled": True}).json()["share_token"]
    result = TestClient(app).get("/api/public/ledger/" + token)
    assert "private" not in result.text and a not in result.text
    guest = result.json()
    pair, = guest["debt_summary"]["pairs"]
    payer, recipient = [p["member_key"] for p in guest["participants"]]
    assert pair["outstanding_base"] == 15 and pair["creditor_key"] == payer and pair["debtor_key"] == recipient
    assert guest["entries"][0]["payer_key"] == recipient and guest["entries"][0]["beneficiaries"] == [payer]
    assert not guest["share_allow_write"]
