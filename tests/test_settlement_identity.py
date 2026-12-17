"""Confirm the reviewed transfer once, and keep account handles out of shared views."""

import json
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from threading import Barrier

from test_debt_ledger import A, B, book, create, delete, entry, ok
from test_ledger_reports import preview
from test_ledger_stages import accounts  # noqa: F401

from server import db, timezones


def settlement(owner, lid, request_id, title="Settlement"):
    return dict(request_id=request_id, entry_type="settlement", amount=50, fx_rate_to_base=1,
                payer_key=B, beneficiaries=[A], title=title, split_mode="reimburse",
                settle_suggestion=True, settlement_version=book(owner, lid)["settlement_version"])


def test_withdrawing_a_payment_cannot_reactivate_the_old_confirmation(accounts):
    owner, editor, _, _ = accounts
    lid = create(owner, "shared")
    path = f"/api/ledgers/{lid}/entries"
    ok(entry(owner, lid, 50))
    reviewed = settlement(owner, lid, "record-the-payment")
    saved = ok(owner.post(path, reviewed))["id"]
    ok(delete(owner, f"{path}/{saved}"))
    # Another device still holds the previous page. Its amount and parties
    # look exactly right, but the transfer has already been withdrawn.
    assert owner.post(path, reviewed).status_code == 409
    assert editor.post(path, dict(reviewed, request_id="stale-payment-click")).status_code == 409
    assert len(book(owner, lid)["entries"]) == 1
    ok(editor.post(path, settlement(editor, lid, "review-again-now")))


def test_changed_identity_blocks_stale_payment_even_if_amount_and_keys_stay_identical(accounts):
    owner, _, _, lid = accounts
    path = f"/api/ledgers/{lid}/entries"
    ok(entry(owner, lid, 50))
    reviewed = settlement(owner, lid, "old-display-names")
    with db.get_db() as connection:
        connection.execute("UPDATE ledger_participants SET display_name='Sam' WHERE ledger_id=?", (lid,))
    assert owner.post(path, reviewed).status_code == 409
    assert len(book(owner, lid)["entries"]) == 1


def test_same_name_parallel_confirmations_and_lost_receipt_keep_the_original_pair(accounts):
    owner, editor, _, lid = accounts
    path = f"/api/ledgers/{lid}/entries"
    with db.get_db() as connection:
        connection.execute("UPDATE ledger_participants SET display_name='Sam' WHERE ledger_id=?", (lid,))
    ok(entry(owner, lid, 50))
    actions = [(actor, settlement(actor, lid, f"payment-from-device-{n}", "Sam -> Sam"))
               for n, actor in enumerate((owner, editor))]
    wait = Barrier(2)

    def submit(args):
        actor, body = args
        wait.wait()
        return actor.post(path, body)

    with ThreadPoolExecutor(max_workers=2) as pool:
        replies = list(pool.map(submit, actions))
    assert sorted(r.status_code for r in replies) == [201, 409]
    i = next(n for n, r in enumerate(replies) if r.status_code == 201)
    actor, body = actions[i]
    saved = ok(replies[i])["id"]
    assert ok(actor.post(path + "/receipt", body))["id"] == saved
    assert ok(actor.post(path, body))["id"] == saved
    current = book(owner, lid)
    assert not current["settlements"] and len(current["entries"]) == 2
    payment = ok(owner.get(f"{path}/{saved}"))
    assert payment["payer_key"] == B and payment["beneficiaries"] == [A]
    assert payment["title"] == {"zh": "结清转账", "en": "Settlement"}


def test_legacy_transfer_and_confirmed_guest_receipt_use_only_public_labels(accounts):
    owner, _, _, _ = accounts
    lid = create(owner, "shared")
    path = f"/api/ledgers/{lid}"
    token = ok(owner.patch(path, {"share_enabled": True, "share_allow_write": True}))["share_token"]
    link = "/api/public/ledger/" + token
    ok(entry(owner, lid, 50, title=f"@{A} food @{B}"))
    ok(delete(owner, path + "/participants/" + B))
    body = settlement(owner, lid, "former-member-legacy", f"{B} -> maya")
    saved = ok(owner.post(path + "/entries", body))["id"]
    # Simulate a transfer persisted by the earlier client. Its receipt digest
    # must still match, and a read must never rewrite old records.
    with db.get_db() as connection:
        connection.execute("UPDATE ledger_entries SET title_zh=?,title_en=? WHERE id=?",
                           (body["title"], body["title"], saved))
    assert ok(owner.post(path + "/entries", body))["id"] == saved
    assert ok(owner.post(path + "/entries/receipt", body))["id"] == saved
    assert B not in json.dumps(preview(owner, lid)["report"])
    guest = dict(request_id="guest-name-check-1", title=f"Bus @{A}", amount=3, guest_name=A, payer_key=A)
    first = ok(owner.client.post(link + "/entries", json=guest))["id"]
    receipt = ok(owner.client.get(link, headers={"X-Orbit-Check-Request": guest["request_id"]}))
    assert receipt["confirmed_entry_id"] == first
    assert all(k not in json.dumps(receipt).lower() for k in (A, B))
    assert ok(owner.client.post(link + "/entries", json=guest))["id"] == first
    assert owner.client.post(link + "/entries", json=dict(guest, amount=4)).status_code == 409
    assert "confirmed_entry_id" not in ok(owner.client.get(link, headers={"X-Orbit-Check-Request": "unrelated-request-1"}))
    assert ok(owner.get(path + f"/entries/{saved}"))["title"]["zh"] == body["title"]


def test_guest_default_day_follows_trip_or_owner_and_survives_retry(accounts, monkeypatch):
    owner, _, _, trip = accounts
    ok(owner.patch("/api/me/preferences", {"home_timezone": "Asia/Shanghai"}))
    shared = create(owner, "shared")
    instant = datetime(2031, 4, 10, 15, 30, tzinfo=UTC)
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return instant.astimezone(tz)

    monkeypatch.setattr("server.app.datetime", Clock)
    monkeypatch.setattr(timezones, "datetime", Clock)
    links = {}
    for lid, expected in ((trip, "2031-04-11"), (shared, "2031-04-10")):
        token = ok(owner.patch(f"/api/ledgers/{lid}", {"share_enabled": True, "share_allow_write": True}))["share_token"]
        path = "/api/public/ledger/" + token
        draft = ok(owner.client.post(path + "/parse", json={"text": "咖啡 25元"}))["draft"]
        assert draft["spent_date"] == expected
        guest = dict(request_id="guest-day-first-request", guest_name="Kai", payer_key="Kai",
                     title="Coffee", amount=25)
        saved = ok(owner.client.post(path + "/entries", json=guest))["id"]
        links[lid] = path, guest, saved
        assert ok(owner.get(path))["entries"][0]["spent_date"] == expected
    instant = datetime(2031, 4, 10, 16, 30, tzinfo=UTC)
    path, guest, saved = links[shared]
    assert ok(owner.client.post(path + "/entries", json=guest))["id"] == saved
    first, = ok(owner.get(path))["entries"]
    assert first["spent_date"] == "2031-04-10"
    assert ok(owner.client.post(path + "/parse", json={"text": "咖啡 25元"}))["draft"]["spent_date"] == "2031-04-11"
    ok(owner.client.post(path + "/entries", json=dict(guest, request_id="guest-day-new-request")))
    ok(owner.client.post(path + "/entries", json=dict(guest, spent_date="2031-04-08", request_id="guest-day-old-request")))
    assert [e["spent_date"] for e in ok(owner.get(path))["entries"]] == ["2031-04-11", "2031-04-10", "2031-04-08"]


def test_guest_names_are_distinguishable_and_a_handwritten_transfer_keeps_its_title(accounts):
    owner, _, _, lid = accounts
    base = f"/api/ledgers/{lid}"
    token = ok(owner.patch(base, {"share_enabled": True, "share_allow_write": True}))["share_token"]
    link = "/api/public/ledger/" + token
    manual = ok(entry(owner, lid, 50, repay=True, spent_date="2031-04-10", title="Station -> Airport"))["id"]
    for index in (1, 2):
        guest = dict(request_id=f"visitor-payment-{index}", guest_name="Sam", payer_key="Sam",
                     amount=5, spent_date="2031-04-10", title="Sam brought lunch")
        ok(owner.client.post(link + "/entries", json=guest))
    shared = ok(owner.get(link))
    preview_data = book(owner, lid)["guest_preview"]
    assert preview_data == {"name": shared["name"], "count": 3,
                            "members": [p["display_name"] for p in shared["participants"]]}
    left, right, stored = shared["entries"]
    assert stored["id"] == manual and stored["title"]["zh"] == "Station -> Airport"
    assert left["payer_key"] != right["payer_key"] and left["payer_name"] != right["payer_name"]
    assert left["title"]["zh"] == right["title"]["zh"] == "Sam brought lunch"
    assert left["payer_name"] == "Sam (2)"
    draft = ok(owner.client.post(link + "/parse", json={"text": "帮Sam (2)付了车费20块"}))["draft"]
    assert draft["amount"] == 20 and draft["beneficiaries"] == [left["payer_key"]]
    ok(entry(owner, lid, 3, title="Bus for @sam_2"))
    assert "sam_2" not in json.dumps(ok(owner.get(link))).lower()


def test_owner_previews_only_guest_visible_labels_before_sharing(accounts):
    owner, editor, _, lid = accounts
    path = f"/api/ledgers/{lid}"
    ok(owner.post(path + "/entries", {"title": "Private estimate", "note": "Secret", "stage": "estimate",
                                     "payer_key": A, "amount": 90}))
    ok(entry(owner, lid, 12, note="Secret"))
    private = book(owner, lid)
    assert not private["share_enabled"]
    assert "guest_preview" not in book(editor, lid)
    token = ok(owner.patch(path, {"share_enabled": True}))["share_token"]
    visible = ok(owner.get("/api/public/ledger/" + token))
    shown = private["guest_preview"]
    assert shown == {"name": visible["name"], "count": 1,
                     "members": [p["display_name"] for p in visible["participants"]]}
    assert not any(s in json.dumps(shown) for s in (A, B, "Private estimate", "Secret", token))


def test_guest_receipt_never_rebinds_to_another_payer_after_edit_or_removal(accounts):
    owner, _, _, lid = accounts
    base = f"/api/ledgers/{lid}"
    token = ok(owner.patch(base, {"share_enabled": True, "share_allow_write": True}))["share_token"]
    link = "/api/public/ledger/" + token
    payload = dict(title=f"Coffee @{A}", guest_name="Sam", payer_key="Sam", amount=12)
    first = dict(payload, request_id="visitor-receipt-01")
    second = dict(payload, request_id="visitor-receipt-02")

    def checks(body):
        return ok(owner.client.get(link, headers={"X-Orbit-Check-Request": body["request_id"]}))

    def save(body):
        return ok(owner.client.post(link + "/entries", json=body))

    left, right = save(first), save(second)
    assert left["confirmed_payer_key"] != right["confirmed_payer_key"]
    assert "confirmed_payer_key" not in ok(owner.get(link))
    for body, result in ((first, left), (second, right)):
        snapshot = checks(body)
        ref = result["confirmed_payer_key"]
        assert ref.startswith("g:") and ref == snapshot["confirmed_payer_key"]
        assert ref == next(e["payer_key"] for e in snapshot["entries"] if e["id"] == result["id"])
        assert A not in json.dumps(snapshot) and "sam_2" not in json.dumps(snapshot)
    other = ok(owner.get(f"{base}/entries/{right['id']}"))["payer_key"]
    path = f"{base}/entries/{left['id']}"
    ok(owner.patch(path, {"base_version": ok(owner.get(path))["version"], "payer_key": other}))
    assert checks(first)["confirmed_entry_id"] == left["id"]
    assert "confirmed_payer_key" not in checks(first) and "confirmed_payer_key" not in save(first)
    assert checks(second)["confirmed_payer_key"] == right["confirmed_payer_key"]
    ok(delete(owner, f"{base}/participants/{other}"))
    assert checks(second)["confirmed_entry_id"] == right["id"]
    assert "confirmed_payer_key" not in checks(second) and "confirmed_payer_key" not in save(second)
