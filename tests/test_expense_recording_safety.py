"""Exercise confirmation against isolated ledger and private reminder storage."""

import json

import pytest

from server import ledger
from test_expense_intent import execute, pending, reminders, sample  # noqa: F401
from test_expense_mixed import card, choose, send
from test_orbit_api import app, register  # noqa: F401


def guest(s, name, book=None):
    response = s.client.post(f"/api/ledgers/{book or s.book}/participants", {"display_name": name})
    assert response.status_code == 201
    return response.json()["member_key"]


@pytest.mark.parametrize("price", ["1，200.56", "１，２００．５６", "1,200.56"])
def test_transcribed_grouped_amount_preserves_the_whole_number(sample, price):
    s = sample
    send(s, f"早餐{price}元，两人分，先待记。", "b")
    draft = card(s)
    assert draft["expense"]["amount"] == 1200.56 and draft["expense"]["label"] == "早餐"
    assert "CNY 600.28" in draft["choices"][0]["label"]["zh"]


@pytest.mark.parametrize("price", ["7 8 元", "负300日元", "− 300日元", "38元5角", "1，20元"])
def test_partial_or_negative_voice_amount_is_not_saved_as_a_positive_charge(sample, price):
    s = sample
    reply = send(s, f"车费{price}，两人分，先待记。", "c")
    assert "金额" in reply["content"]["zh"]
    assert not s.conn.execute("SELECT 1 FROM assistant_followups WHERE kind='expense'").fetchone()
    assert not s.conn.execute("SELECT 1 FROM ledger_entries").fetchone()


@pytest.mark.parametrize("count", ["102", "1.2", "一百二", "1 2", "-2"])
def test_invalid_headcount_never_matches_a_two_person_book_by_its_last_digit(sample, count):
    s = sample
    reply = send(s, f"车费120元，{count}个人分，先待记。", "f")
    assert "分摊人数" in reply["content"]["zh"]
    assert not s.conn.execute("SELECT 1 FROM assistant_followups WHERE kind='expense'").fetchone()


def test_private_reminder_before_a_price_is_not_in_the_shared_title(sample):
    s = sample
    send(s, "明早8点提醒我联系酒店然后记车费80元，两人分，先待记。", "d")
    draft = card(s)
    assert "联系酒店" not in draft["expense"]["label"]
    assert choose(s, draft, draft["choices"][0]["value"]).json()["status"] == "done"
    entry, = s.conn.execute("SELECT * FROM ledger_entries")
    assert "联系酒店" not in str(dict(entry))
    assert "联系酒店" in reminders(s)[0][0]


def test_named_payer_has_the_same_identity_when_also_sharing(sample):
    s = sample
    a, b, other = [guest(s, name) for name in ("Lin", "Lin", "Mo")]
    send(s, "Lin paid 1200 JPY, split between Lin and Mo.", "a")
    draft = card(s)
    assert len(draft["choices"]) == 2
    _, payload = pending(s)
    assert {(p["payer"], tuple(p["beneficiaries"])) for p in payload["selections"].values()} == {
        (a, (a, other)), (b, (b, other)),
    }
    selected, = [c for c in draft["choices"] if f"@{b}" in c["label"]["zh"]]
    assert choose(s, draft, selected["value"]).json()["status"] == "done"
    entry, = s.conn.execute("SELECT * FROM ledger_entries")
    assert entry["payer_key"] == b and json.loads(entry["beneficiaries_json"]) == [b, other]


@pytest.mark.parametrize("alias,member", [("Lin_2", "lin_2_2"), ("@Lin_2", "lin_2")])
def test_name_and_generated_handle_never_select_each_other(sample, alias, member):
    s = sample
    for name in ("Lin", "Lin", "Lin_2"):
        guest(s, name)
    send(s, f"I paid 1200 JPY for a ride, split with {alias}.", "e")
    draft = card(s)
    choice, = draft["choices"]
    assert choose(s, draft, choice["value"]).json()["status"] == "done"
    entry, = s.conn.execute("SELECT * FROM ledger_entries")
    assert json.loads(entry["beneficiaries_json"]) == [s.user["username"], member]


def test_member_display_name_cannot_copy_another_choice_label(sample):
    s = sample
    guest(s, "旅伴甲")
    guest(s, "旅伴甲 (@旅伴甲)")
    execute(s, {**s.initial, "headcount": 2})
    s.conn.commit()
    draft = card(s)
    for lang in ("zh", "en"):
        assert len({c["label"][lang] for c in draft["choices"]}) == 3


def test_same_name_books_stay_distinct_after_correction_and_confirmation(sample):
    s = sample
    ids = []
    for _ in range(2):
        book = s.client.post("/api/ledgers", {"name": "旅行", "kind": "shared"}).json()["id"]
        ids.append(book)
        guest(s, "Mo", book)
    execute(s, {**s.initial, "participant_names": ["Mo"]})
    s.conn.commit()
    draft = card(s)
    updated = s.client.post(f"/api/followups/{draft['id']}/expense",
                            {"version": 1, "headcount": 2, "amount": 11.01}).json()
    for row in (draft, updated):
        assert len(row["choices"]) == 2
        for lang in ("zh", "en"):
            assert len({c["label"][lang] for c in row["choices"]}) == 2
    choice, = [c for c in updated["choices"] if f"#{book}" in c["label"]["zh"]]
    done = choose(s, updated, choice["value"]).json()
    assert done["status"] == "done" and done["ledger_id"] == ids[1]
    saved, = s.conn.execute("SELECT * FROM ledger_entries")
    assert saved["ledger_id"] == ids[1] and saved["amount"] == 11.01
    assert saved["amount_base"] == ledger.converted_amount(11.01, saved["fx_rate_to_base"])
    assert reminders(s) == [("联系酒店", "08:00")]


def test_changed_book_currency_requires_review_and_keeps_reminder(sample):
    s = sample
    execute(s, {**s.initial, "headcount": 2})
    s.conn.commit()
    draft = card(s)
    choice, = draft["choices"]
    assert s.client.patch(f"/api/ledgers/{s.book}", {"base_currency": "USD"}).status_code == 200
    assert card(s)["choices"] == []
    assert choose(s, draft, choice["value"]).status_code == 409
    assert choose(s, draft, "cancel").json()["status"] == "cancelled"
    assert not s.conn.execute("SELECT 1 FROM ledger_entries").fetchone()
    assert reminders(s) == [("联系酒店", "08:00")]


def test_revoked_editor_cannot_use_an_old_button_or_share_the_reminder(sample, app):
    s = sample
    owner = register(app, "other-owner")
    try:
        book = owner.post("/api/ledgers", {"name": "共有", "kind": "shared"}).json()["id"]
        invited = owner.post(f"/api/ledgers/{book}/participants",
                             {"username": s.user["username"], "role": "editor"})
        assert invited.status_code == 201
        s.turn.page = {"ledger_id": book}
        execute(s, {**s.initial, "headcount": 2})
        s.conn.commit()
        draft = card(s)
        choice, = draft["choices"]
        s.conn.execute("UPDATE ledger_participants SET role='viewer' WHERE ledger_id=? AND user_id=?",
                       (book, s.user["id"]))
        s.conn.commit()
        assert not card(s)["choices"]
        assert choose(s, draft, choice["value"]).status_code == 409
        assert "联系酒店" not in str(owner.get("/api/state").json())
        assert not s.conn.execute("SELECT 1 FROM ledger_entries").fetchone()
        assert choose(s, draft, "cancel").json()["status"] == "cancelled"
        assert reminders(s) == [("联系酒店", "08:00")]
    finally:
        owner.close()


def test_existing_drafts_are_still_editable_without_new_currency_snapshot(sample):
    s = sample
    execute(s, {**s.initial, "headcount": 2})
    ref, _ = pending(s)
    s.conn.execute("UPDATE assistant_followups SET payload=json_remove(payload,'$.book_currencies','$.number_books') "
                   "WHERE id=?", (ref["id"],))
    s.conn.commit()
    result = s.client.post(f"/api/followups/{ref['id']}/expense", {"version": 1, "amount": 20})
    assert result.status_code == 200
    draft = result.json()
    choice, = draft["choices"]
    done = choose(s, draft, choice["value"]).json()
    assert done["status"] == "done"
    entry, = s.conn.execute("SELECT * FROM ledger_entries")
    assert entry["amount"] == 20 and done["expense"]["entry_id"] == entry["id"]
    assert card(s)["expense"]["entry_id"] == entry["id"]


@pytest.mark.parametrize("fault", [
    "amount_base=9999", "fx_rate_to_base=7", "title_en='Wrong'", "splits_json='{\"mo\":1}'",
    "ignore_completion",
])
def test_unverified_entry_or_completion_is_rolled_back_and_retryable(sample, fault):
    s = sample
    execute(s, {**s.initial, "headcount": 2})
    ref, original = pending(s)
    choice, = original["choices"]
    if fault == "ignore_completion":
        s.conn.execute("CREATE TRIGGER fault BEFORE UPDATE ON assistant_followups "
                       "WHEN NEW.kind='expense' AND NEW.status='done' BEGIN SELECT RAISE(IGNORE); END")
    else:
        s.conn.execute("CREATE TRIGGER fault AFTER INSERT ON ledger_entries BEGIN "
                       f"UPDATE ledger_entries SET {fault} WHERE id=NEW.id; END")
    s.conn.commit()
    assert choose(s, ref, choice["value"]).status_code == 409
    assert pending(s) == (ref, original)
    assert not s.conn.execute("SELECT 1 FROM ledger_entries").fetchone()
    s.conn.execute("DROP TRIGGER fault")
    s.conn.commit()
    done = choose(s, ref, choice["value"]).json()
    assert done["status"] == "done"
    assert choose(s, ref, choice["value"]).status_code == 409
    entry, = s.conn.execute("SELECT * FROM ledger_entries")
    assert entry["amount"] == 760 and entry["currency"] == "THB"
    assert entry["title_zh"] == entry["title_en"] == s.initial["title"]
    assert reminders(s) == [("联系酒店", "08:00")]
    assert not s.conn.execute("SELECT 1 FROM direct_notification_queue").fetchone()
