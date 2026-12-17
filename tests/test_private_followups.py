"""Private corrections and follow-ups only, using the isolated demo database."""

import json
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from server import db, followups, seed
from test_assistant_journeys import expense_ref, send, state
from test_orbit_api import app, owner  # noqa: F401,F811


def work_page(owner):
    work = next(p["id"] for p in state(owner)["projects"] if p["domain"] == "work")
    with db.get_db() as conn:
        task = seed.add_task(conn, work, "合同复核", "Contract review")
    return {"cabin": "work", "project_id": work, "page_context": {"project_id": work, "task_id": task}}


def test_refund_never_attaches_to_open_contract_or_promises_a_payment_feed(owner):
    page = work_page(owner)
    for text in ("帮我跟进酒店退款，如果周五还没退再告诉我。", "帮我跟进酒店退款，如果周五还没退再提醒我。",
                 "帮我跟进酒店退款，暂时不要执行。", "先别跟进酒店退款", "帮我跟进酒店退款，别明天提醒我。"):
        answer = send(owner, text, **page)
        assert not answer["action"] and not answer["action_results"]
        if "如果" in text:
            assert "没有能核实退款到账的来源" in answer["content"]["zh"]
        assert not state(owner)["followups"]
        with db.get_db() as conn:
            assert not conn.execute("SELECT 1 FROM triage_items WHERE kind IN ('followup','personal_reminder')").fetchone()

    send(owner, "帮我跟进酒店退款。", **page)
    send(owner, "帮我跟进酒店退款", **page)
    (item,) = state(owner)["followups"]
    assert "自行核对" in item["detail"]["zh"]
    with db.get_db() as conn:
        payload = json.loads(conn.execute("SELECT payload FROM assistant_followups WHERE id=?", (item["id"],)).fetchone()[0])
        assert "task" not in payload and "project" not in payload
        conn.execute("UPDATE tasks SET status='done' WHERE id=?", (page["page_context"]["task_id"],))
    assert state(owner)["followups"][0]["status"] == "waiting"
    send(owner, "酒店退款跟进改到明天下午三点。", **page)
    (item,) = state(owner)["followups"]
    assert "15:00" in item["detail"]["zh"] and item["version"] == 2
    send(owner, "暂停酒店退款的跟进", **page)
    assert state(owner)["followups"][0]["status"] == "paused"


def test_one_manual_reminder_and_no_speculative_followup(owner):
    for _ in range(2):
        send(owner, "帮我跟进酒店退款，明早9点提醒我自己核对退款到账。")
    snapshot = state(owner)
    assert not snapshot["followups"]
    (row,) = [r for r in snapshot["snoozed"] if r["kind"] == "personal_reminder"]
    assert row["title"]["zh"] == "自己核对退款到账"


def test_immediate_edits_and_scoped_check_cancellation(owner):
    page = work_page(owner)
    send(owner, "帮我跟进酒店退款", **page)
    (item,) = state(owner)["followups"]
    send(owner, "改到明天下午三点", **page)
    (edited,) = state(owner)["followups"]
    assert "15:00" in edited["detail"]["zh"] and edited["id"] == item["id"]
    send(owner, "等一下，这个跟进算了，不用查了。", **page)
    assert state(owner)["followups"][0]["status"] == "cancelled"


def test_task_check_still_follows_task_completion_only_when_named(owner):
    page = work_page(owner)
    send(owner, "帮我跟进这个任务", **page)
    (item,) = state(owner)["followups"]
    assert item["title"]["zh"] == "合同复核"
    with db.get_db() as conn:
        conn.execute("UPDATE tasks SET status='done' WHERE id=?", (page["page_context"]["task_id"],))
        conn.execute("UPDATE assistant_followups SET check_at=1")
        assert followups.due(conn)
        assert not conn.execute("SELECT 1 FROM triage_items WHERE kind='followup'").fetchone()
    assert state(owner)["followups"][0]["status"] == "done"


@pytest.mark.parametrize("first,correction,price,time,people", [
    ("车费1500日元，明早8点提醒我联系酒店，先放待记。", "改成9点，别发消息给酒店。", "JPY 1500", "09:00", None),
    ("车费1500日元，两人分，先待记，明早8点提醒我联系酒店。", "改成3个人分。", "JPY 1500", "08:00", 3),
    ("车费1500日元，明早8点提醒我联系酒店，先记在草稿。", "改成1300日元。", "JPY 1300", "08:00", None),
    ("车费80元，先放待记，明早7点提醒我联系酒店，发消息给同行。", "实际是76元。别发消息，只保留自己的提醒。",
     "CNY 76", "07:00", None),
    ("车费760泰铢待记，明早8点提醒我联系酒店。", "改成九点半，车费两个人分。", "THB 760", "09:30", 2),
])
@pytest.mark.parametrize("separate", [True, False])
def test_correct_expense_and_private_reminder_independently(owner, first, correction, price, time, people, separate):
    initial = state(owner)
    if separate:
        send(owner, first)
        pending, = state(owner)["followups"]
        send(owner, correction, expense_ref=expense_ref(pending))
    else:
        send(owner, first + " " + correction)
    snapshot = state(owner)
    pending, = snapshot["followups"]
    assert pending["kind"] == "expense" and pending["status"] == "waiting"
    assert price in pending["title"]["zh"]
    if people:
        assert f"{people} 人分摊" in pending["detail"]["zh"]
    assert [b["entries"] for b in initial["ledgers"]] == [b["entries"] for b in snapshot["ledgers"]]
    with db.get_db() as conn:
        row, = conn.execute("SELECT * FROM triage_items WHERE kind='personal_reminder'").fetchall()
        assert row["status"] == "snoozed" and row["title_zh"] == "联系酒店"
        assert datetime.fromtimestamp(row["wake_at"], ZoneInfo(snapshot["user"]["home_timezone"])).strftime("%H:%M") == time
        assert not conn.execute("SELECT 1 FROM direct_notification_queue").fetchone()


def test_actual_fare_only_changes_a_current_draft(owner):
    send(owner, "车费80元，先放待记。")
    draft, = state(owner)["followups"]
    send(owner, "实际车费是76元，记到个人账本", expense_ref=expense_ref(draft))
    updated, = state(owner)["followups"]
    assert updated["id"] == draft["id"] and "CNY 76" in updated["title"]["zh"]
    send(owner, "改成80泰铢", expense_ref=expense_ref(draft))
    assert state(owner)["followups"] == [updated]
    send(owner, "改成80泰铢", expense_ref=expense_ref(updated))
    latest, = state(owner)["followups"]
    assert "THB 80" in latest["title"]["zh"] and latest["status"] == "waiting"
