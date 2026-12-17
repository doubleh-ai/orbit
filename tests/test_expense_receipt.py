"""An explicit edit addresses one private card, never a new chat or posted expense."""
import json

import pytest

from test_expense_intent import sample, execute, pending, reminders  # noqa: F401
from test_orbit_api import app, register  # noqa: F401


def cards(s):
    return [item for item in s.client.get("/api/state").json()["followups"] if item["kind"] == "expense"]


def test_offline_chat_and_form_share_the_same_reminder_and_revision(sample):
    s = sample

    def send(text, item=None):
        ref = item and {"id": item["id"], "version": item["version"]}
        response = s.client.post("/api/chat/send", {"message": text, "single_agent": True, "expense_ref": ref})
        assert response.status_code == 200, response.text
        row, = cards(s)
        return row

    first = send("车费1500日元，两人分，先待记，明早8点提醒我联系酒店。")
    assert first["expense"]["reminder"]["at"].endswith("T08:00")
    second = send("改成1300日元。", first)
    assert second["expense"]["amount"] == 1300 and second["id"] == first["id"]
    third = send("改成九点半，车费两个人分。", second)
    assert third["expense"]["reminder"]["at"].endswith("T09:30")
    assert third["expense"]["last_message_id"] > second["expense"]["last_message_id"]
    assert third["version"] == 3
    result = s.client.post(f"/api/followups/{first['id']}/expense", {
        "version": third["version"], "remind_at": f"{s.day}T11:00", "amount": 76.5, "currency": "CNY",
    })
    assert result.status_code == 200 and result.json()["expense"]["reminder"]["at"].endswith("T11:00")
    assert reminders(s) == [("联系酒店", "11:00")]


def test_in_place_edit_preserves_message_anchor_and_records_only_after_confirmation(sample):
    s = sample
    execute(s, s.initial)
    ref, _ = pending(s)
    execute(s, {"kind": "expense_edit", "participant_names": ["小周"]}, ref)
    s.conn.commit()
    item, = cards(s)
    draft = item["expense"]
    assert draft["last_message_id"] > draft["origin"]
    assert not item["choices"] and draft["needs_members"] and "旅伴甲" not in str(draft)
    assert draft["reminder"]["at"] == f"{s.day}T08:00"
    url = f"/api/followups/{ref['id']}"
    change = {"version": item["version"], "amount": 48.75, "currency": "CNY", "participant_names": ["旅伴甲"],
              "headcount": 2, "remind_at": f"{s.day}T09:30"}
    result = s.client.post(url + "/expense", change)
    assert result.status_code == 200, result.text
    current, = cards(s)
    assert current == result.json()
    assert current["expense"]["last_message_id"] == draft["last_message_id"]
    assert current["expense"]["reminder"]["at"] == f"{s.day}T09:30"
    assert current["expense"]["amount"] == 48.75 and current["expense"]["currency"] == "CNY"
    assert current["version"] == 3 and current["id"] == item["id"] and current["status"] == "waiting"
    choice, = current["choices"]
    assert "旅伴甲" in choice["label"]["zh"]
    assert s.client.post(url + "/expense", change).status_code == 409
    assert reminders(s) == [("联系酒店", "09:30")]
    assert not s.conn.execute("SELECT 1 FROM ledger_entries").fetchone()
    assert not s.conn.execute("SELECT 1 FROM direct_notification_queue").fetchone()
    assert s.conn.execute("SELECT COUNT(*) FROM agent_messages").fetchone()[0] == 2
    record = {"version": current["version"], "choice": choice["value"]}
    recorded = s.client.post(url, record).json()
    assert recorded["status"] == "done" and recorded["expense"]["reminder"] == current["expense"]["reminder"]
    assert s.client.post(url + "/expense", {"version": 4, "amount": 88}).status_code == 409
    row, = s.conn.execute("SELECT * FROM ledger_entries")
    assert row["amount"] == 48.75 and row["currency"] == "CNY"
    assert json.loads(row["beneficiaries_json"]) == [s.user["username"], "旅伴甲"]


def test_direct_edit_with_multiple_drafts_is_scoped_and_never_assumes_names(sample, app):
    s = sample
    execute(s, {**s.initial, "participant_names": ["小周"]})
    execute(s, {"kind": "expense", "amount": 8, "currency": "JPY"})
    s.conn.commit()
    other, first = cards(s)
    url = f"/api/followups/{first['id']}/expense"
    visitor = register(app, "draft-neighbor")
    try:
        assert visitor.post(url, {"version": 1, "amount": 12}).status_code == 409
        assert visitor.get(url).status_code == 404
        assert s.client.get(url).json() == first
    finally:
        visitor.close()
    changed = s.client.post(url, {"version": 1, "amount": 12, "headcount": 2}).json()
    assert changed["expense"]["participant_names"] == ["小周"] and not changed["choices"]
    changed = s.client.post(url, {"version": 2, "headcount": 2, "participant_names": []}).json()
    assert "旅伴甲" in changed["choices"][0]["label"]["zh"]
    assert other in cards(s) and not s.conn.execute("SELECT 1 FROM ledger_entries").fetchone()


@pytest.mark.parametrize("invalid", [
    {"remind_at": "2000-01-01T10:00"}, {"amount": True}, {"headcount": 0}, {"participant_names": []},
    {"currency": "AAA"}, {"choice": "all-1"}, {"ledger_id": 1}, {"reminder_id": 1}, {"amount": 1.123},
])
def test_expense_card_rejects_invalid_changes_atomically(sample, invalid):
    s = sample
    execute(s, s.initial)
    ref, before = pending(s)
    s.conn.commit()
    body = {"version": 1, "amount": 40, **invalid}
    assert s.client.post(f"/api/followups/{ref['id']}/expense", body).status_code == 422
    assert pending(s) == (ref, before) and reminders(s) == [("联系酒店", "08:00")]


def test_no_overwrite_of_changed_reminder_or_member(sample):
    s = sample
    execute(s, {**s.initial, "headcount": 2})
    ref, before = pending(s)
    url = f"/api/followups/{ref['id']}/expense"
    s.conn.execute("UPDATE triage_items SET wake_at=wake_at+600 WHERE kind='personal_reminder'")
    s.conn.commit()
    assert "reminder" not in cards(s)[0]["expense"]
    assert s.client.post(url, {"version": 1, "amount": 53, "remind_at": f"{s.day}T09:00"}).status_code == 409
    assert pending(s) == (ref, before) and reminders(s) == [("联系酒店", "08:10")]
    s.conn.execute("UPDATE ledger_participants SET display_name='新名字' WHERE is_virtual=1")
    s.conn.commit()
    assert s.client.post(url, {"version": 1, "amount": 53}).status_code == 409
    assert pending(s) == (ref, before)


@pytest.mark.parametrize("mode", ["typed", "form", "offline"])
def test_expense_change_updates_existing_snooze_without_resetting_its_wake_time(sample, mode):
    from server import followups
    import time

    s = sample
    execute(s, {**s.initial, "headcount": 2})
    ref, _ = pending(s)
    s.conn.execute("UPDATE assistant_followups SET check_at=unixepoch()-60 WHERE id=?", (ref["id"],))
    assert followups.due(s.conn, s.user["id"])
    notice = s.conn.execute("SELECT notified FROM assistant_followups WHERE id=?", (ref["id"],)).fetchone()[0]
    wake = int(time.time()) + 3600
    s.conn.execute("UPDATE triage_items SET status='snoozed',wake_at=? WHERE id=?", (wake, notice))
    ref, _ = pending(s)
    s.conn.commit()
    if mode == "typed":
        execute(s, {"kind": "expense_edit", "amount": 1040.56}, ref)
        s.conn.commit()
    elif mode == "form":
        assert s.client.post(f"/api/followups/{ref['id']}/expense", {"version": ref["version"], "amount": 1040.56}).status_code == 200
    else:
        assert s.client.post("/api/chat/send", {
            "message": "改成1，040.56泰铢。", "single_agent": True, "expense_ref": ref,
        }).status_code == 200
    current = s.client.get(f"/api/followups/{ref['id']}/expense").json()
    assert current["expense"]["amount"] == 1040.56
    assert current["version"] == ref["version"] + 1
    assert s.conn.execute("SELECT notified FROM assistant_followups WHERE id=?", (ref["id"],)).fetchone()[0] == notice
    row = s.conn.execute("SELECT * FROM triage_items WHERE id=?", (notice,)).fetchone()
    assert row["status"] == "snoozed" and row["wake_at"] == wake
    assert all("1040.56" in row[k] and "760" not in row[k] for k in ("title_zh", "title_en"))
    assert reminders(s) == [("联系酒店", "08:00")]


def test_private_reminder_is_independent_of_expense_cancellation_and_stale_edits(sample):
    s = sample
    execute(s, s.initial)
    ref, _ = pending(s)
    execute(s, {"kind": "expense_edit", "amount": 16}, ref)
    current, payload = pending(s)
    for invalid_ref in (None, ref, {**current, "id": current["id"] + 1}):
        execute(s, {"kind": "expense_cancel"}, invalid_ref)
        assert pending(s) == (current, payload)
    execute(s, {"kind": "expense_cancel", "remind_at": "2000-01-01 12:00"}, current)
    execute(s, {"kind": "expense_cancel"}, current, cabin="ledger")
    assert pending(s) == (current, payload)
    before = s.conn.execute("SELECT * FROM triage_items WHERE kind='personal_reminder'").fetchall()
    assert before and "保留" in execute(s, {"kind": "expense_cancel"}, current)[0]
    s.conn.commit()
    row = s.client.get(f"/api/followups/{current['id']}/expense").json()
    assert row["status"] == "cancelled" and row["version"] == current["version"] + 1
    assert row["expense"]["reminder"]["title"] == "联系酒店"
    assert "entry_id" not in row["expense"]
    assert s.conn.execute("SELECT * FROM triage_items WHERE kind='personal_reminder'").fetchall() == before
    assert not s.conn.execute("SELECT 1 FROM ledger_entries").fetchone()


def test_reminder_never_inherits_a_separate_charge_or_loses_its_own_price(sample):
    from server.personal_requests import reminder

    for text, expected in (
        ("明早8点提醒我联系酒店然后记车费80元，两人分，先待记。", "联系酒店"),
        ("明早8点提醒我付车费80元。", "付车费80元"),
        ("明早8点提醒我去酒店然后记下房号。", "去酒店然后记下房号"),
        ("明早8点提醒我去前台然后记下房号302。", "去前台然后记下房号302"),
    ):
        assert reminder(text, sample.zone.key).title == expected
    assert reminder("17号8点提醒我去酒店。", sample.zone.key).when is None
