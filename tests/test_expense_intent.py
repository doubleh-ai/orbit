"""Business-level checks for a normalized model plan. No prompts or gateway needed."""
import json
from datetime import datetime, timedelta
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

from server import db, expense_intent, personal_requests
from server.app import ChatSend
from test_orbit_api import app, register  # noqa: F401


@pytest.fixture
def sample(app):
    with_user = register(app, "draft-owner")
    try:
        state = with_user.get("/api/state").json()
        book = state["ledgers"][0]["id"]
        assert with_user.post(f"/api/ledgers/{book}/participants", {"display_name": "旅伴甲"}).status_code == 201
        user = state["user"]
        zone = ZoneInfo(user["home_timezone"])
        day = (datetime.now(zone) + timedelta(days=2)).date()
        with db.get_db() as conn:
            initial = {"kind": "expense", "title": "打车费", "amount": 760, "currency": "THB",
                       "reminder_title": "联系酒店", "remind_at": f"{day} 08:00"}
            yield SimpleNamespace(client=with_user, conn=conn, user=user, book=book, day=day, zone=zone, initial=initial,
                                  turn=SimpleNamespace(page={}, domain="work", lead="navi"))
    finally:
        with_user.close()


def execute(s, spec, ref=None, *, gear="autopilot", **kwargs):
    body = ChatSend(single_agent=True, expense_ref=ref, message="演示", **kwargs)
    origin = s.conn.execute(
        "INSERT INTO agent_messages(user_id,mode,sender_kind,content_zh,content_en,created_at) "
        "VALUES(?,'router','user','演示','demo',unixepoch())", (s.user["id"],),
    ).lastrowid
    return expense_intent.execute(s.conn, s.user, body, s.turn, spec, origin, gear)


def pending(s):
    row, = s.conn.execute("SELECT * FROM assistant_followups WHERE kind='expense' AND status='waiting'")
    return {"id": row["id"], "version": row["version"]}, json.loads(row["payload"])


def reminders(s):
    return [(r[0], datetime.fromtimestamp(r[1], s.zone).strftime("%H:%M")) for r in s.conn.execute(
        "SELECT title_zh,wake_at FROM triage_items WHERE kind='personal_reminder' ORDER BY id"
    )]


def untouched(s):
    assert not s.conn.execute("SELECT 1 FROM assistant_followups").fetchone()
    assert not reminders(s)


@pytest.mark.parametrize("gear", ["copilot", "autopilot"])
@pytest.mark.parametrize("change", [{"delay_minutes": 90}, {"reminder_time": "09:30"}])
def test_relative_or_absolute_correction_preserves_one_draft_and_reminder(sample, change, gear):
    s = sample
    zh, en = execute(s, s.initial, gear=gear)
    assert "THB 760" in zh and "08:00" in zh and "Not posted" in en
    ref, _ = pending(s)
    channel = s.conn.execute("SELECT scope FROM assistant_followups").fetchone()[0]
    other = personal_requests.Reminder("联系同事", datetime.combine(s.day, datetime.min.time(), s.zone))
    personal_requests.set_reminder(s.conn, s.user, other, gear, channel=channel, origin=777)
    zh, en = execute(s, {"kind": "expense_edit", "headcount": 2, **change}, ref, gear=gear)
    assert "2 人分摊" in zh and "09:30" in zh and "09:30" in en
    current, saved = pending(s)
    assert current == {"id": ref["id"], "version": 2}
    assert saved["amount"] == 760 and saved["currency"] == "THB" and saved["headcount"] == 2
    assert [v["value"] for v in saved["choices"]] == [f"all-{s.book}"]
    assert "旅伴甲" in saved["choices"][0]["label"]["zh"]
    assert reminders(s) == [("联系酒店", "09:30"), ("联系同事", "00:00")]
    assert not s.conn.execute("SELECT 1 FROM ledger_entries").fetchone()
    assert not s.conn.execute("SELECT 1 FROM direct_notification_queue").fetchone()
    # A second device must not be able to replay an earlier relative adjustment.
    execute(s, {"kind": "expense_edit", "delay_minutes": 90, "amount": 99}, ref)
    assert pending(s) == (current, saved) and reminders(s)[0][1] == "09:30"
    execute(s, {"kind": "expense_edit", "amount": 750.25, "currency": None}, current)
    latest, corrected = pending(s)
    assert "THB 750.25" in corrected["title"]["zh"] and corrected["headcount"] == 2
    execute(s, {"kind": "expense_edit", "delay_minutes": -15}, latest)
    assert pending(s)[0]["version"] == 4 and reminders(s)[0][1] == "09:15"


@pytest.mark.parametrize("gear", ["copilot", "autopilot"])
def test_named_companion_cannot_be_replaced_by_headcount(sample, gear):
    s = sample
    zh, _ = execute(s, {**s.initial, "headcount": 2, "participant_names": ["小周"]}, gear=gear)
    assert "小周" in zh and "未能唯一匹配" in zh and "未入账" in zh
    ref, saved = pending(s)
    assert saved["needs_members"] and not saved["choices"]
    assert reminders(s) == [("联系酒店", "08:00")]
    s.conn.commit()
    url = f"/api/followups/{ref['id']}"
    assert s.client.post(url, {"choice": f"all-{s.book}", "version": ref["version"]}).status_code == 422
    execute(s, {"kind": "expense_edit", "amount": 730, "headcount": 2, "delay_minutes": 60}, ref, gear=gear)
    ref, saved = pending(s)
    assert not saved["choices"] and saved["participant_names"] == ["小周"]
    assert reminders(s) == [("联系酒店", "09:00")]
    execute(s, {"kind": "expense_edit", "participant_names": ["旅伴甲"]}, ref, gear=gear)
    ref, saved = pending(s)
    option, = saved["choices"]
    assert "旅伴甲" in option["label"]["zh"] and "小周" not in option["label"]["zh"]
    assert not s.conn.execute("SELECT 1 FROM ledger_entries").fetchone()


@pytest.mark.parametrize("gear", ["copilot", "autopilot"])
def test_confirmation_checks_display_name_not_just_key_and_count(sample, gear):
    s = sample
    s.conn.execute("UPDATE ledger_participants SET display_name='小周' WHERE ledger_id=? AND is_virtual=1", (s.book,))
    execute(s, {**s.initial, "participant_names": ["小周"]}, gear=gear)
    ref, saved = pending(s)
    option, = saved["choices"]
    assert saved["headcount"] == 2 and "小周" in option["label"]["zh"]
    assert not s.conn.execute("SELECT 1 FROM ledger_entries").fetchone()
    url = f"/api/followups/{ref['id']}"
    choice = {"version": ref["version"], "choice": option["value"]}
    s.conn.execute("UPDATE ledger_participants SET display_name='小刘' WHERE ledger_id=? AND is_virtual=1", (s.book,))
    s.conn.commit()
    assert s.client.post(url, choice).status_code == 409
    assert not s.conn.execute("SELECT 1 FROM ledger_entries").fetchone()
    s.conn.execute("UPDATE ledger_participants SET display_name='小周' WHERE ledger_id=? AND is_virtual=1", (s.book,))
    s.conn.commit()
    assert s.client.post(url, choice).json()["status"] == "done"
    entry, = s.conn.execute("SELECT * FROM ledger_entries")
    assert json.loads(entry["beneficiaries_json"]) == [s.user["username"], "旅伴甲"]


def test_named_split_requires_exact_unambiguous_group(sample):
    s = sample
    assert s.client.post(f"/api/ledgers/{s.book}/participants", {"display_name": "小周"}).status_code == 201
    execute(s, {**s.initial, "headcount": 3, "participant_names": ["小周"]})
    ref, saved = pending(s)
    assert not saved["choices"]
    execute(s, {"kind": "expense_edit", "headcount": 2}, ref)
    ref, saved = pending(s)
    option, = saved["choices"]
    assert saved["selections"][option["value"]]["beneficiaries"] == [s.user["username"], "小周"]
    assert "旅伴甲" not in option["label"]["zh"]


def test_duplicate_names_never_default_to_the_first_person(sample):
    s = sample
    assert s.client.post(f"/api/ledgers/{s.book}/participants", {"display_name": "旅伴甲"}).status_code == 201
    execute(s, {**s.initial, "participant_names": ["旅伴甲"]})
    ref, saved = pending(s)
    assert saved["needs_members"] and not saved["choices"]
    execute(s, {"kind": "expense_edit", "participant_names": ["@旅伴甲"]}, ref)
    ref, saved = pending(s)
    option, = saved["choices"]
    assert "@旅伴甲" in option["label"]["zh"]
    assert saved["selections"][option["value"]]["beneficiaries"] == [s.user["username"], "旅伴甲"]


def test_roster_change_during_save_rolls_back_split_and_reminder(sample):
    s = sample
    s.conn.execute("CREATE TRIGGER rename_after_draft AFTER INSERT ON assistant_followups BEGIN "
                   "UPDATE ledger_participants SET display_name='小周' WHERE is_virtual=1; END")
    zh, _ = execute(s, {**s.initial, "participant_names": ["旅伴甲"]})
    assert "撤回" in zh
    untouched(s)


@pytest.mark.parametrize("changes", [
    {"headcount": 80}, {"amount": True}, {"currency": "XX"}, {"payer_id": 11}, {"amount": None},
    {"participant_names": "小周"}, {"participant_names": [42]},
    {"reminder_title": ""}, {"remind_at": None}, {"remind_at": "2000-01-01 08:00"},
    {"remind_at": "2030-02-30 12:00"}, {"amount": 0.001}, {"amount": float("inf")},
])
def test_invalid_plan_never_partially_saves(sample, changes):
    zh, _ = execute(sample, {**sample.initial, **changes})
    assert "没有改动" in zh
    untouched(sample)


def test_read_only_gear_temporary_and_inaccessible_book(sample):
    execute(sample, sample.initial, gear="shadow")
    execute(sample, sample.initial, temporary=True)
    sample.turn.page = {"ledger_id": 999999}
    execute(sample, sample.initial)
    untouched(sample)


def test_no_stale_ambiguous_cross_scope_or_unrelated_reminder_edit(sample):
    s = sample
    execute(s, s.initial)
    ref, before = pending(s)
    changes = {"kind": "expense_edit", "headcount": 2, "reminder_time": "11:30"}
    execute(s, changes)
    execute(s, changes, ref, cabin="work")
    assert pending(s) == (ref, before)
    s.conn.execute("UPDATE triage_items SET wake_at=wake_at+900 WHERE kind='personal_reminder'")
    execute(s, changes, ref)
    assert pending(s) == (ref, before) and reminders(s)[0][1] == "08:15"
    execute(s, {"kind": "expense", "amount": 99, "currency": "CNY"})
    execute(s, {"kind": "expense_edit", "amount": 3}, ref)
    assert [r[0] for r in s.conn.execute("SELECT version FROM assistant_followups")] == [1, 1]


def test_roster_changed_after_preview_blocks_edit(sample):
    s = sample
    execute(s, s.initial)
    ref, before = pending(s)
    s.conn.execute("DELETE FROM ledger_participants WHERE ledger_id=? AND is_virtual=1", (s.book,))
    execute(s, {"kind": "expense_edit", "amount": 123, "delay_minutes": 15}, ref)
    assert pending(s) == (ref, before) and reminders(s)[0][1] == "08:00"


def test_unverified_write_rolls_back_draft_and_reminder(sample):
    s = sample
    s.conn.execute("CREATE TEMP TRIGGER suppress_insert BEFORE INSERT ON assistant_followups "
                   "BEGIN SELECT RAISE(IGNORE); END")
    zh, _ = execute(s, s.initial)
    assert "撤回" in zh
    untouched(s)
    s.conn.execute("DROP TRIGGER suppress_insert")
    execute(s, s.initial)
    ref, before = pending(s)
    s.conn.execute("CREATE TEMP TRIGGER suppress_edit BEFORE UPDATE ON assistant_followups "
                   "BEGIN SELECT RAISE(IGNORE); END")
    zh, _ = execute(s, {"kind": "expense_edit", "delay_minutes": 90, "headcount": 2}, ref)
    assert "撤回" in zh
    assert pending(s) == (ref, before) and reminders(s)[0][1] == "08:00"


def test_no_adoption_of_an_existing_unrelated_reminder(sample):
    s = sample
    channel = json.dumps(["router", "", "triage", None, None])
    original = personal_requests.Reminder("联系酒店", datetime.fromisoformat(s.initial["remind_at"]).replace(tzinfo=s.zone))
    personal_requests.set_reminder(s.conn, s.user, original, "copilot", channel=channel, origin=777)
    zh, _ = execute(s, s.initial)
    assert "撤回" in zh
    assert not s.conn.execute("SELECT 1 FROM assistant_followups").fetchone()
    assert reminders(s) == [("联系酒店", "08:00")]


def test_confirmation_verifies_actual_split_before_success(sample):
    s = sample
    execute(s, {**s.initial, "headcount": 2})
    ref, saved = pending(s)
    url = f"/api/followups/{ref['id']}"
    choice = {"version": ref["version"], "choice": saved["choices"][0]["value"]}
    # Act like a storage bug that accidentally turned the expense into an unallocated purchase.
    s.conn.execute("CREATE TRIGGER corrupt_split AFTER INSERT ON ledger_entries BEGIN "
                   "UPDATE ledger_entries SET beneficiaries_json='[]' WHERE id=NEW.id; END")
    s.conn.commit()
    assert s.client.post(url, choice).status_code == 409
    assert not s.conn.execute("SELECT 1 FROM ledger_entries").fetchone()
    assert pending(s) == (ref, saved)
    s.conn.execute("DROP TRIGGER corrupt_split")
    s.conn.commit()
    assert s.client.post(url, choice).json()["status"] == "done"
    assert s.client.post(url, choice).status_code == 409
    entry, = s.conn.execute("SELECT * FROM ledger_entries")
    assert entry["amount"] == 760 and entry["currency"] == "THB"
    assert entry["payer_key"] == s.user["username"]
    assert json.loads(entry["beneficiaries_json"]) == [s.user["username"], "旅伴甲"]


def test_typed_route_receipt_and_replay_are_bound_to_the_same_draft(sample, monkeypatch):
    from server import delegation

    s = sample
    plans = iter([s.initial, {"kind": "expense_edit", "delay_minutes": 90, "headcount": 2}])
    monkeypatch.setattr(delegation, "resolve", lambda *args: (next(plans), None))

    def post(request_id, message, **kwargs):
        response = s.client.post("/api/chat/send", {
            "message": message, "request_id": request_id, "single_agent": True, **kwargs,
        })
        assert response.status_code == 200, response.text
        answer = response.json()["messages"][-1]
        assert not answer["action_results"]
        return answer

    def unrelated():
        return {table: s.conn.execute(f"SELECT * FROM {table} ORDER BY id").fetchall()
                for table in ("tasks", "schedule_blocks", "ledger_entries", "direct_notification_queue")}

    before = unrelated()
    first = post("1" * 32, "刚才打车花了七百六十泰铢先存个草稿，后天八点叫我联系酒店。")
    ref, draft = pending(s)
    assert draft["amount"] == 760 and "THB 760" in first["content"]["zh"]
    args = {"expense_ref": ref, "reply_to_id": first["id"]}
    correction = "我跟同伴分摊打车钱，给酒店打电话的事往后挪一个半小时。"
    updated = post("2" * 32, correction, **args)
    assert "09:30" in updated["content"]["zh"]
    assert post("2" * 32, correction, **args)["id"] == updated["id"]
    assert reminders(s) == [("联系酒店", "09:30")]
    current, payload = pending(s)
    assert current == {"id": ref["id"], "version": 2}
    assert (payload["amount"], payload["currency"], payload["headcount"]) == (760, "THB", 2)
    assert unrelated() == before
