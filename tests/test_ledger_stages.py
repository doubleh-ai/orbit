"""Purchase notes, itemization, pending allocations and estimate confirmation."""

import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier

import pytest
from test_debt_ledger import A, B, book, create, delete, ok
from test_ledger_edits import add, modify
from test_ledger_reports import preview, read, share
from test_v0171_coop_fixes import _setup

from server import db, heartbeat, ledger, workspace_tools


def test_ledger_reader_ships_with_matching_database_format():
    marker = Path(ledger.__file__).with_name("ORBIT_DB_COMPAT")
    assert marker.read_bytes() == f"{ledger.LEDGER_DB_FORMAT}\n".encode("ascii")


@pytest.fixture
def accounts(tmp_path, monkeypatch):
    monkeypatch.setattr(ledger, "_fetch_live_fx_to_cny", lambda: None)
    owner, editor, pid = _setup(tmp_path, monkeypatch)
    lid = next(b["id"] for b in ok(owner.get("/api/state"))["ledgers"] if b["project_id"] == pid)
    return owner, editor, pid, lid


def item(amount, category="dining", title="Personal receipt detail"):
    return {"amount": amount, "title": title, "category": category}


def trip(owner, pid):
    return ok(owner.get("/api/state"))["trip_expenses"][str(pid)]


def test_notes_are_member_only_including_the_original_public_api(accounts):
    owner, member, _, lid = accounts
    path = add(owner, lid, title="Groceries", note="Do not disclose this", amount=3.01,
               currency="USD", fx_rate_to_base=7.2, split_mode="shares", splits={A: 1, B: 2})
    first = ok(owner.get(path))
    assert ok(member.get(path))["note"] == first["note"]
    assert first["note"] == "Do not disclose this"
    assert modify(member, path, first["version"], note="Overwrite").status_code == 403
    before = book(owner, lid)
    token = ok(owner.patch(f"/api/ledgers/{lid}", {"share_enabled": True}))["share_token"]
    public = ok(owner.get(f"/api/public/ledger/{token}"))
    assert "note" not in public["entries"][0] and "Do not disclose" not in json.dumps(public)
    for key in ("", A, B):
        draft = preview(owner, lid, key)["report"]
        report = ok(read(owner, share(owner, lid, key)))["report"]
        assert report["entries"] == draft["entries"]
        assert "note" not in report["entries"][0] and "Do not disclose" not in json.dumps(report)
    edited = ok(modify(owner, path, first["version"], note="Keep receipt"))
    assert edited["note"] == ok(member.get(path))["note"] == "Keep receipt"
    clear = ok(modify(owner, path, edited["version"], note=""))
    assert clear["note"] == ""
    for key in set(first) - {"version", "note"}:
        assert clear[key] == first[key]
    after = book(owner, lid)
    for key in ("total_base", "participants", "by_category", "settlements"):
        assert after[key] == before[key]


def test_partial_itemization_preserves_ledger_and_trip_totals_and_edits_in_place(accounts):
    owner, _, pid, lid = accounts
    request = {"stage": "itemizing", "amount": 300, "title": "Travel", "category": "shopping",
               "note": "Keep receipt", "request_id": "expense-retry-itemizing", "spent_date": "2030-12-11",
               "currency": "USD", "fx_rate_to_base": 7.23, "split_mode": "shares", "splits": {A: 1, B: 3}}
    path = add(owner, lid, **request)
    assert path == add(owner, lid, **request)
    assert owner.post(f"/api/ledgers/{lid}/entries", {**request, "stage": "posted"}).status_code == 409
    original = ok(owner.get(path))
    assert original["remaining"] == 300 and original["stage"] == "itemizing"
    assert not original["can_refund"] and owner.post(path + "/refund", {"amount": 1}).status_code == 409
    work = ok(modify(owner, path, original["version"], items=[item(120)]))
    assert work["remaining"] == 180 and work["stage"] == "itemizing" and work["owed"] == original["owed"]
    assert work["items"] == [item(120)] and work["amount_base"] == 2169
    assert work["category_base"] == {"shopping": 1301.4, "dining": 867.6}
    assert modify(owner, path, original["version"], items=[item(120)]).status_code == 409
    bad = modify(owner, path, work["version"], items=[item(120), item(182.23)])
    assert bad.status_code == 422 and "2.23" in bad.text
    assert ok(owner.get(path)) == work
    done = ok(modify(owner, path, work["version"], items=[item(120), item(180, "transit")]))
    assert done["stage"] == "posted" and done["remaining"] == 0 and done["can_refund"]
    assert done["note"] == request["note"] and done["spent_date"] == request["spent_date"]
    summary = book(owner, lid)
    assert len(summary["entries"]) == 1 and summary["total_base"] == 2169
    assert summary["by_category"] == {"dining": 867.6, "transit": 1301.4}
    actual = trip(owner, pid)
    line, = actual["items"]
    assert line["entry_id"] == done["id"] and actual["total_cny"] == 2169
    assert actual["owed_cny"] == done["owed_base"] == {A: 542.25, B: 1626.75}
    for key, portion in (("", 1), (A, .25), (B, .75)):
        report = ok(read(owner, share(owner, lid, key)))["report"]
        assert report["entry_count"] == 1 and report["totals"]["owed"] == 2169 * portion
        assert report["by_category"] == {k: round(v * portion, 2) for k, v in summary["by_category"].items()}
        assert "Personal receipt detail" not in json.dumps(report)
    for url in (f"/api/trips/{pid}/expenses.csv", f"/api/ledgers/{lid}/export.csv"):
        assert owner.get(url).text.count("Travel") == 1
    edited = ok(modify(owner, path, done["version"], items=[item(119.99), item(180, "transit")]))
    assert edited["stage"] == "itemizing" and edited["remaining"] == .01
    empty = ok(modify(owner, path, edited["version"], items=[]))
    assert empty["remaining"] == 300 and empty["stage"] == "itemizing" and empty["items"] == []
    assert trip(owner, pid)["items"][0]["id"] == line["id"]


def test_pending_is_paid_without_debt_until_allocation_confirmed(accounts):
    owner, _, pid, lid = accounts
    path = add(owner, lid, amount=300, stage="itemizing", items=[item(120)], allocation_pending=True)
    due = ok(owner.get(path))
    assert due["allocation_pending"] and due["beneficiaries"] == [] and due["owed"] == due["owed_base"] == {}
    assert not due["can_refund"] and owner.post(path + "/refund", {"amount": 50}).status_code == 409
    state = book(owner, lid)
    assert state["pending_base"] == state["total_base"] == 300 and state["settlements"] == []
    assert all(p["owed_base"] == p["net_base"] == 0 for p in state["participants"])
    assert next(p for p in state["participants"] if p["member_key"] == A)["paid_base"] == 300
    actual = trip(owner, pid)
    assert actual["total_cny"] == actual["paid_cny"][A] == actual["pending_cny"] == 300
    share_path = f"/api/trips/{pid}/expense-summary-share"
    draft = ok(owner.get(share_path))["preview"]
    token = ok(owner.post(share_path))["share_path"].split("=")[1]
    public_url = f"/api/public/trip-expense-summary/{token}"
    assert draft == ok(owner.get(public_url)) and draft["pending_cny"] == 300
    assert not actual["settlements"] and actual["balance_cny"] == actual["owed_cny"] == {A: 0, B: 0}
    assert not actual["items"][0]["beneficiaries"]
    for key in ("", A):
        report = ok(read(owner, share(owner, lid, key)))["report"]
        assert report["totals"]["pending"] == report["totals"]["paid"] == 300
        assert report["totals"]["net"] == report["by_currency"]["CNY"]["net"] == 0
        assert report["entries"][0]["allocation_pending"] and not report["entries"][0]["shares"]
        assert not report["settlements"]
        assert report["by_category"] == ({} if key else {"dining": 120, "other": 180})
    assert preview(owner, lid, B)["report"]["entries"] == []
    complete = ok(modify(owner, path, due["version"], items=[item(300)]))
    assert complete["stage"] == "posted" and complete["allocation_pending"]
    assert not book(owner, lid)["settlements"]
    confirmed = ok(modify(owner, path, complete["version"], allocation_pending=False, beneficiaries=[B]))
    assert confirmed["owed"] == {B: 300} and confirmed["stage"] == "posted"
    assert trip(owner, pid)["balance_cny"] == {A: 300, B: -300}
    assert "pending_cny" not in trip(owner, pid) and "pending_cny" not in ok(owner.get(public_url))
    assert book(owner, lid)["settlements"][0]["amount_base"] == 300


def test_personal_categories_match_allocated_cost_even_when_payer_has_unallocated_items(accounts):
    owner, _, _, lid = accounts
    add(owner, lid, amount=300, category="dining", allocation_pending=True,
        items=[item(120), item(180, "transit")])
    add(owner, lid, amount=76, category="dining", beneficiaries=[A, B])
    personal = preview(owner, lid, A)["report"]
    assert personal["totals"]["paid"] == 376 and personal["totals"]["pending"] == 300
    assert personal["totals"]["owed"] == 38
    assert personal["by_category"] == {"dining": 38}
    assert preview(owner, lid, "")["report"]["by_category"] == {"dining": 196, "transit": 180}


def test_estimates_not_published_or_counted_and_concurrent_confirmation_is_single(accounts):
    owner, editor, pid, lid = accounts
    path = add(editor, lid, stage="estimate", title="Provisional taxi", note="Reservation number", amount=80,
               currency="USD", fx_rate_to_base=7.5, request_id="estimate-create-taxi")
    old = ok(owner.get(path))
    assert old["stage"] == "estimate" and not old["can_refund"] and not old["owed"]
    state = book(owner, lid)
    assert state["estimated_base"] == 600 and state["total_base"] == state["month_total_base"] == 0
    assert state["by_currency"] == state["by_category"] == {}
    assert not state["settlements"] and all(p["paid_base"] == p["owed_base"] == 0 for p in state["participants"])
    assert not trip(owner, pid)["items"]
    uid = ok(owner.get("/api/me"))["user"]["id"]
    with db.get_db() as conn:
        records, _ = workspace_tools.run_read(conn, uid, "en", {"ledger_id": lid}, {"tool": "ledger_entries"})
        assert not records["records"]
    assert owner.post(path + "/refund", {"amount": 1}).status_code == 409
    token = ok(owner.patch(f"/api/ledgers/{lid}", {"share_enabled": True}))["share_token"]
    public = ok(owner.get(f"/api/public/ledger/{token}"))
    assert not public["entries"] and "estimated_base" not in public
    for key in ("", A, B):
        assert ok(read(owner, share(owner, lid, key)))["report"]["entries"] == []
    for url in (f"/api/trips/{pid}/expenses.csv", f"/api/ledgers/{lid}/export.csv"):
        assert "Provisional taxi" not in owner.get(url).text
    barrier = Barrier(2)

    def confirm(actor):
        barrier.wait()
        return modify(actor, path, old["version"], stage="posted", amount=76, beneficiaries=[B])

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(confirm, (owner, editor)))
    assert sorted(r.status_code for r in results) == [200, 409]
    assert delete(owner, path).status_code == delete(owner, path + "?version=" + old["version"]).status_code == 409
    assert modify(owner, path, old["version"], stage="posted", amount=76).status_code == 409
    actual = ok(owner.get(path))
    assert actual["id"] == old["id"] and actual["note"] == old["note"]
    assert actual["stage"] == "posted" and actual["estimated_amount"] == 80 and actual["estimated_currency"] == "USD"
    assert modify(owner, path, actual["version"], stage="estimate").status_code == 422
    state = book(owner, lid)
    assert state["estimated_base"] == 0 and state["total_base"] == 570 and len(state["entries"]) == 1
    mirror, = trip(owner, pid)["items"]
    assert mirror["entry_id"] == old["id"] and mirror["amount_cny"] == 570
    published, = ok(owner.get(f"/api/public/ledger/{token}"))["entries"]
    assert not set(published) & {"note", "estimated_amount", "estimated_currency", "items"}


def test_removing_nonpayer_preserves_history_but_excludes_them_from_new_splits(accounts):
    owner, former, _, _ = accounts
    lid = create(owner, "shared")
    pending = add(owner, lid, amount=300, stage="itemizing", beneficiaries=[B], items=[item(120)])
    legacy = add(owner, lid, amount=90)
    with db.get_db() as conn:
        conn.execute("UPDATE ledger_entries SET beneficiaries_json='[]' WHERE id=?", (legacy.split("/")[-1],))
    link = share(owner, lid, B)
    ok(delete(owner, f"/api/ledgers/{lid}/participants/{B}"))
    assert former.get(pending).status_code in (403, 404)
    assert read(owner, link).status_code == 404
    row = ok(owner.get(pending))
    assert row["owed"] == {B: 300} and ok(owner.get(legacy))["owed"] == {A: 45, B: 45}
    assert ok(modify(owner, pending, row["version"], items=[item(120), item(180)]))["owed"] == {B: 300}
    assert ok(owner.get(add(owner, lid, amount=20)))["owed"] == {A: 20}
    historical = next(p for p in book(owner, lid)["participants"] if p["member_key"] == B)
    assert historical["historical"] and historical["user_id"] is None and historical["owed_base"] == 345
    endpoint = f"/api/ledgers/{lid}/entries"
    assert owner.post(endpoint, {"amount": 20, "title": "Stale", "beneficiaries": [B]}).status_code == 422
    transfer = {"amount": 345, "title": "Final transfer", "entry_type": "settlement", "split_mode": "reimburse",
                "payer_key": B, "beneficiaries": [A], "settle_suggestion": True, "fx_rate_to_base": 1}
    ok(owner.post(endpoint, transfer))
    assert not book(owner, lid)["settlements"]
    assert owner.post(endpoint, transfer).status_code == 409
    assert former.get(pending).status_code in (403, 404)
    ok(owner.post(f"/api/ledgers/{lid}/participants", {"username": B}))
    assert ok(former.get(pending))["owed"] == {B: 300}
    assert read(owner, link).status_code == 404


def test_estimate_edit_cancel_restoration_then_confirm_total_only(accounts):
    owner, _, pid, lid = accounts
    path = add(owner, lid, stage="estimate", amount=90, note="Find receipt")
    old = ok(owner.get(path))
    updated = ok(modify(owner, path, old["version"], amount=80))
    assert book(owner, lid)["estimated_base"] == 80
    assert delete(owner, path + "?version=" + old["version"]).status_code == 409
    lost = ok(delete(owner, path + "?version=" + updated["version"]))
    assert not book(owner, lid)["entries"] and not trip(owner, pid)["items"]
    ok(owner.post(f"/api/trash/{lost['trash_id']}/restore"))
    assert not trip(owner, pid)["items"]
    confirmed = ok(modify(owner, path, ok(owner.get(path))["version"], stage="itemizing", amount=76,
                          allocation_pending=True))
    assert confirmed["estimated_amount"] == 80 and confirmed["remaining"] == 76 and confirmed["note"] == "Find receipt"
    assert trip(owner, pid)["total_cny"] == 76 and not trip(owner, pid)["settlements"]
    uid = ok(owner.get("/api/me"))["user"]["id"]
    with db.get_db() as conn, pytest.raises(ValueError, match="expense changed"):
        heartbeat.reverse_run_action(conn, uid, {"kind": "delete_ledger_entry", "entry_id": confirmed["id"]})


def test_debt_conversion_settlements_and_public_writes_cannot_create_placeholders(accounts):
    owner, _, _, _ = accounts
    debt = create(owner)
    lid = create(owner, "shared")
    url = f"/api/ledgers/{lid}"
    token = ok(owner.patch(url, {"share_enabled": True, "share_allow_write": True}))["share_token"]
    plain = {"payer_key": A, "amount": 30, "title": "Pending", "beneficiaries": [B], "split_mode": "reimburse"}
    for fields in ({"stage": "estimate"}, {"stage": "itemizing"}, {"allocation_pending": True}, {"items": [item(30)]}):
        payload = {**plain, **fields}
        assert owner.post(f"/api/ledgers/{debt}/entries", payload).status_code == 422
        assert owner.post(url + "/entries", {**payload, "entry_type": "settlement"}).status_code == 422
        assert owner.post(f"/api/public/ledger/{token}/entries", payload).status_code == 422
    for bad in ({"stage": "draft"}, {"stage": "estimate", "items": [item(10)]},
                {"stage": "estimate", "allocation_pending": True}, {"stage": "itemizing", "amount": .005},
                {"stage": "estimate", "spent_date": "2026-02-29"}, {"items": [item(.001)]}, {"items": [item(0)]},
                {"items": [item(30.01)]}, {"items": [item(3, title="  ")]}, {"items": [item(5, "invalid")]},
                {"items": [item(.01)] * 101}, {"estimated_amount": 2}, {"remaining": 4}):
        assert owner.post(url + "/entries", {**plain, **bad}).status_code == 422, bad
    assert book(owner, lid)["entries"] == []
    path = add(owner, lid, amount=20, stage="estimate")
    record = ok(owner.get(path))
    change = {"entries": [{"entry_id": record["id"], "entry_type": "expense", "counterparty_key": B}]}
    assert owner.post(url + "/debt-conversion", change).status_code == 422
    assert book(owner, lid)["kind"] == "shared"


def test_unfinished_entries_are_reachable_in_history_and_survive_whole_trip_restore(accounts):
    owner, _, pid, lid = accounts
    old_date = "2014-01-01"
    add(owner, lid, amount=80, stage="estimate", spent_date=old_date, note="Unconfirmed")
    add(owner, lid, amount=100, stage="itemizing", items=[item(60)], spent_date=old_date)
    add(owner, lid, amount=50, allocation_pending=True, spent_date=old_date)
    with db.get_db() as conn:
        conn.executemany(
            "INSERT INTO ledger_entries(ledger_id,payer_key,amount,amount_base,title_zh,title_en,spent_date,created_at)"
            " VALUES(?,?,1,1,?,?,'2031-01-01',0)", [(lid, A, str(i), str(i)) for i in range(201)],
        )
    for restored in (False, True):
        state = book(owner, lid)
        assert state["total_base"] == 351 and state["estimated_base"] == 80 and state["pending_base"] == 50
        old = [e for e in state["entries"] if e["spent_date"] == old_date]
        assert len(old) == 3 and next(e for e in old if e["stage"] == "estimate")["note"] == "Unconfirmed"
        assert next(e for e in old if e["stage"] == "itemizing")["remaining"] == 40
        assert len(trip(owner, pid)["items"]) == 2 and trip(owner, pid)["pending_cny"] == 50
        assert preview(owner, lid)["report"]["entry_count"] == 203
        if not restored:
            removed = ok(delete(owner, f"/api/projects/{pid}"))
            ok(owner.post(f"/api/trash/{removed['trash_id']}/restore"))


def test_itemization_uses_locked_fx_and_rounds_categories_and_refunds_to_exact_cents(accounts):
    owner, _, pid, lid = accounts
    path = add(owner, lid, amount=.03, stage="itemizing", currency="USD", fx_rate_to_base=7.3,
               items=[item(.01), item(.01, "transit"), item(.01, "shopping")])
    actual = ok(owner.get(path))
    assert actual["stage"] == "posted" and actual["amount_base"] == .22
    assert sum(round(c * 100) for c in actual["category_base"].values()) == 22
    assert actual["category_base"] == preview(owner, lid)["report"]["by_category"]
    personal = [preview(owner, lid, person)["report"] for person in (A, B)]
    for category, value in actual["category_base"].items():
        assert sum(round(p["by_category"].get(category, 0) * 100) for p in personal) == round(value * 100)
    for previous in (0, .01, .02):
        ok(owner.post(path + "/refund", {"amount": .01, "refunded": previous}))
    assert trip(owner, pid)["total_cny"] == book(owner, lid)["total_base"] == 0
    for key in ("", A, B):
        report = preview(owner, lid, key)["report"]
        assert report["totals"]["net"] == 0 and not any(report["by_category"].values())

    single = add(owner, lid, amount=5, category="other", items=[item(5, "tickets")])
    ok(owner.post(single + "/refund", {"amount": 5}))
    for key in ("", A, B):
        assert not any(preview(owner, lid, key)["report"]["by_category"].values())


def new_trip(actor):
    pid = ok(actor.post("/api/projects", {
        "name": "Personal trip", "domain": "trip", "timezone": "Asia/Tokyo",
        "start_date": "2031-04-10", "end_date": "2031-04-15",
    }))["id"]
    return pid, next(b["id"] for b in ok(actor.get("/api/state"))["ledgers"] if b["project_id"] == pid)


def test_merge_protects_private_details_and_keeps_the_same_entries_for_existing_readers(accounts):
    owner, editor, pid, lid = accounts
    source, original = new_trip(editor)
    estimated = ok(editor.get(add(editor, original, stage="estimate", amount=80, note="Do not share")))
    payment = ok(editor.get(add(editor, original, stage="itemizing", items=[item(120)], amount=300,
                                    currency="USD", fx_rate_to_base=7.32, allocation_pending=True)))
    url = f"/api/trips/{pid}/merge"
    body = {"source_trip_id": source}
    denied = editor.post(url, body)
    assert denied.status_code == 409 and "new trip members" in denied.text
    assert not book(owner, lid)["entries"] and not trip(owner, pid)["items"]
    assert book(editor, original)["estimated_base"] == 80 and trip(editor, source)["pending_cny"] == 2196
    ok(editor.post(f"/api/projects/{source}/members", {"username": A, "role": "viewer"}))
    merged = ok(editor.post(url, body))
    for after_restore in (False, True):
        state = book(owner, lid)
        assert state["estimated_base"] == 80 and state["pending_base"] == state["total_base"] == 2196
        entries = {e["id"]: e for e in state["entries"]}
        assert entries[estimated["id"]]["note"] == "Do not share" and len(entries) == 2
        for field in ("items", "amount", "remaining", "amount_base", "fx_rate_to_base", "stage"):
            assert entries[payment["id"]][field] == payment[field]
        mirror, = trip(owner, pid)["items"]
        assert mirror["entry_id"] == payment["id"]
        report = preview(owner, lid)["report"]
        assert report["entry_count"] == 1 and "Do not share" not in json.dumps(report)
        if not after_restore:
            ok(editor.post(f"/api/trash/{merged['trash_id']}/restore"))
    assert trip(editor, source)["items"] == []


def test_merge_regular_private_payment_never_charges_new_members(accounts):
    owner, editor, pid, lid = accounts
    source, original = new_trip(editor)
    before = ok(editor.get(add(editor, original, amount=10, currency="USD", fx_rate_to_base=7.32)))
    ok(editor.post(f"/api/trips/{pid}/merge", {"source_trip_id": source}))
    entry, = book(owner, lid)["entries"]
    assert entry["id"] == before["id"] and entry["owed_base"] == before["owed_base"] == {B: 73.2}
    actual = trip(owner, pid)
    assert actual["owed_cny"] == {A: 0, B: 73.2} and not actual["settlements"]
