"""Reviewed text through local chat, state and ledger APIs. No model or microphone."""
import pytest

from test_expense_intent import sample, reminders  # noqa: F401
from test_orbit_api import app  # noqa: F401


def send(s, message, key, draft=None):
    body = {"message": message, "single_agent": True, "request_id": key * 32}
    if draft:
        body["expense_ref"] = {k: draft[k] for k in ("id", "version")}
    response = s.client.post("/api/chat/send", body)
    assert response.status_code == 200, response.text
    return response.json()["messages"][-1]


def card(s):
    row, = [item for item in s.client.get("/api/state").json()["followups"] if item["kind"] == "expense"]
    return row


def choose(s, draft, choice):
    return s.client.post(f"/api/followups/{draft['id']}", {"choice": choice, "version": draft["version"]})


def test_mixed_correction_and_confirmation_match_ledger_cents_and_retries(sample):
    s = sample
    assert s.client.post(f"/api/ledgers/{s.book}/participants", {"display_name": "旅伴乙"}).status_code == 201
    message = "车费12345678.99日元，三人分，先待记，明早8点提醒我联系酒店。"
    sent = send(s, message, "a")
    assert "JPY 12345678.99" in sent["content"]["zh"]
    assert send(s, message, "a")["id"] == sent["id"]
    first = card(s)
    change = "改成10.01元。"
    revised = send(s, change, "b", first)
    assert send(s, change, "b", first)["id"] == revised["id"]
    draft = card(s)
    assert draft["version"] == 2 and draft["expense"]["currency"] == "CNY"
    option, = draft["choices"]
    assert choose(s, first, option["value"]).status_code == 409
    assert choose(s, draft, option["value"]).status_code == 200
    assert choose(s, draft, option["value"]).status_code == 409
    entry, = s.client.get("/api/state").json()["ledgers"][0]["entries"]
    assert (entry["amount"], entry["currency"]) == (10.01, "CNY")
    assert sorted(entry["owed"].values()) == [3.33, 3.34, 3.34]
    for name, amount in entry["owed"].items():
        for label in option["label"].values():
            assert f"{name} CNY {amount:.2f}" in label
    assert reminders(s) == [("联系酒店", "08:00")]
    assert not s.conn.execute("SELECT 1 FROM direct_notification_queue").fetchone()


@pytest.mark.parametrize("change", ["rename", "replace"])
def test_same_name_pair_requires_original_identity_even_after_retry_or_cancellation(sample, change):
    s = sample
    assert s.client.post(f"/api/ledgers/{s.book}/participants", {"display_name": "旅伴甲"}).status_code == 201
    send(s, "车费1500日元，先待记，明早8点提醒我联系酒店。", "c")
    draft = card(s)
    a, b = [c for c in draft["choices"] if c["value"].startswith("pair")]
    for lang in ("zh", "en"):
        assert "@旅伴甲" in a["label"][lang] and "@旅伴甲_2" in b["label"][lang]
    if change == "rename":
        s.conn.execute("UPDATE ledger_participants SET display_name='新人' WHERE member_key='旅伴甲_2'")
    else:
        s.conn.execute("DELETE FROM ledger_participants WHERE member_key='旅伴甲_2'")
        s.conn.commit()
        assert s.client.post(f"/api/ledgers/{s.book}/participants", {"display_name": "旅伴甲"}).status_code == 201
    s.conn.commit()
    assert not card(s)["choices"]
    assert choose(s, draft, b["value"]).status_code == 409
    assert s.client.post(f"/api/followups/{draft['id']}/expense",
                         {"version": draft["version"], "amount": 200}).status_code == 409
    assert choose(s, draft, "cancel").json()["status"] == "cancelled"
    assert choose(s, draft, b["value"]).status_code == 409
    assert not s.conn.execute("SELECT 1 FROM ledger_entries").fetchone()
    assert reminders(s) == [("联系酒店", "08:00")]


def test_reject_out_of_range_grouped_amount_and_legacy_oversized_confirmation(sample):
    s = sample
    reply = send(s, "车费1,200,000,000元，两人分，先待记。", "d")
    assert "金额" in reply["content"]["zh"]
    assert not s.conn.execute("SELECT 1 FROM assistant_followups WHERE kind='expense'").fetchone()
    send(s, "车费80元，两人分，先待记。", "e")
    row = card(s)
    s.conn.execute("UPDATE assistant_followups SET payload=json_set(payload,'$.amount',1200000000) WHERE id=?",
                   (row["id"],))
    s.conn.commit()
    assert card(s)["choices"] == []
    assert choose(s, row, row["choices"][0]["value"]).status_code == 409
    assert not s.conn.execute("SELECT 1 FROM ledger_entries").fetchone()


def test_legacy_draft_without_identity_snapshot_needs_review_for_shared_posting(sample):
    s = sample
    send(s, "车费80元，先待记。", "f")
    original = card(s)
    s.conn.execute("UPDATE assistant_followups SET payload=json_remove(payload,'$.roster_versions') WHERE id=?",
                   (original["id"],))
    s.conn.commit()
    own, = card(s)["choices"]
    assert own["value"] == f"me-{s.book}"
    assert choose(s, original, f"all-{s.book}").status_code == 409
    assert choose(s, original, own["value"]).status_code == 200
