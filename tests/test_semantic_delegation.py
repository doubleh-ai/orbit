"""Keep the typed planner behind the real chat, write transaction and readback checks."""

import json
from datetime import date, datetime, timedelta
from uuid import uuid4
from zoneinfo import ZoneInfo

import pytest

from server import agent_brain, db
from test_chat_delegation import gear, send
from test_orbit_api import app, owner  # noqa: F401
from test_workspace_tools import gateway


@pytest.fixture
def work(owner):
    state = gear(owner, "autopilot")
    day = (date.fromisoformat(state["today"]) + timedelta(days=1)).isoformat()
    pid = next(p["id"] for p in state["projects"] if p["domain"] == "work")
    with db.get_db() as conn:
        conn.execute("DELETE FROM schedule_blocks WHERE user_id=? AND date=?", (state["user"]["id"], day))
    return {"single_agent": True, "cabin": "work", "project_id": pid}, day


def records(include_chat=False):
    """Compare full rows so updates to existing items also fail the no-write tests."""
    tables = ["tasks", "schedule_blocks", "triage_items", "assistant_followups", "ledger_entries",
              "trip_expenses", "companion_memories"]
    if include_chat:
        tables.extend(["agent_messages", "chat_requests"])
    with db.get_db() as conn:
        return {table: [tuple(r) for r in conn.execute(f"SELECT * FROM {table} ORDER BY rowid")] for table in tables}


def schedule(day):
    return {"kind": "schedule", "title": "核对交接单", "date": day, "duration": 30,
            "earliest": "09:00", "latest": "12:00", "flexible": True, "shift": True}


def test_corrupt_link_before_readback_rolls_back_whole_request(owner, work, monkeypatch):
    args, day = work
    calls = gateway(monkeypatch, lambda *_: schedule(day))
    body = {**args, "message": "核对交接单，明早给这事儿留半小时，任务也帮我建上。", "request_id": uuid4().hex}
    before = records(include_chat=True)
    run = agent_brain.run_chat_plan
    corrupted = []

    def break_link(conn, *args, **kwargs):
        plan = run(conn, *args, **kwargs)
        task, slot = plan["results"]
        assert task["status"] == slot["status"] == "applied"
        assert conn.execute("UPDATE schedule_blocks SET task_id=NULL WHERE id=? AND task_id=?",
                            (slot["id"], task["id"])).rowcount == 1
        corrupted.append(slot["id"])
        return plan

    with monkeypatch.context() as patch:
        patch.setattr(agent_brain, "run_chat_plan", break_link)
        result = owner.post("/api/chat/send", body)
    assert len(corrupted) == 1 and result.status_code == 409
    assert "没有写入" in result.json()["detail"]
    assert records(include_chat=True) == before
    # The rolled-back request ID is reusable. A retry after success must reuse the receipt.
    retry = owner.post("/api/chat/send", body)
    assert retry.status_code == 200
    assert [r["status"] for r in retry.json()["action_results"]] == ["applied", "applied"]
    assert owner.post("/api/chat/send", body).json()["action_results"] == retry.json()["action_results"]
    assert len(calls) == 2


@pytest.mark.parametrize("change", [
    {"project_id": 1}, {"duration": True}, {"shift": "true"}, {"kind": "create_task"},
    {"date": "2031-02-29"}, {"duration": 181}, {"latest": "08:00"},
])
def test_invalid_model_write_does_not_fall_back_to_literal_commands(owner, work, monkeypatch, change):
    args, day = work
    calls = gateway(monkeypatch, lambda *_: {**schedule(day), **change})
    before = records()
    reply = send(owner, "创建任务：核对交接单，明天上午留半小时。", **args)
    assert len(calls) == 1 and not reply["action"] and not reply["action_results"]
    assert records() == before


@pytest.mark.parametrize("kind", ["refund_check", "refund_reminder"])
def test_conditional_refund_is_never_an_unconditional_reminder(owner, work, monkeypatch, kind):
    args, day = work
    spec = {"kind": kind}
    if kind == "refund_reminder":
        spec["remind_at"] = f"{day} 09:00"
    calls = gateway(monkeypatch, lambda *_: spec)
    before = records()
    reply = send(owner, "酒店那笔退款你帮我盯着，明早九点还没到账才提醒我。", **args)
    assert len(calls) == 1 and not reply["action"] and not reply["action_results"]
    assert reply["meta"]["delegation"] == "refund_check"
    assert "没有新建任务或提醒" in reply["content"]["zh"]
    assert records() == before


def test_explicit_refund_check_saves_only_a_private_reminder(owner, work, monkeypatch):
    args, day = work
    spec = {"kind": "refund_reminder", "remind_at": f"{day} 09:00"}
    calls = gateway(monkeypatch, lambda *_: spec)
    before = records()
    reply = send(owner, "明早九点提醒我自己核对酒店退款。", **args)
    assert len(calls) == 1 and reply["meta"]["delegation"] == "refund_reminder"
    assert "不会查询到账" in reply["content"]["zh"]
    after = records()
    assert [key for key in before if before[key] != after[key]] == ["triage_items"]
    with db.get_db() as conn:
        reminder, = conn.execute("SELECT title_zh, wake_at FROM triage_items WHERE kind='personal_reminder' "
                                 "AND status='snoozed'")
        when = datetime.fromtimestamp(reminder["wake_at"], ZoneInfo(calls[0]["timezone"]))
        assert reminder["title_zh"] == "核对酒店退款" and when.strftime("%Y-%m-%d %H:%M") == spec["remind_at"]


def test_planner_only_receives_redacted_instruction_and_context_flags(owner, work, monkeypatch):
    args, day = work
    calls = gateway(monkeypatch, lambda *_: {"kind": "refund_check"})
    previous = send(owner, "帮我看看上次蓝屋旅店的退款。", **args)
    send(owner, "查查酒店退款，订单号 AB3029，邮箱 test@example.org，电话 13800138000。", **args,
         reply_to_id=previous["id"], page_context={"project_id": args["project_id"]})
    assert len(calls) == 2
    request = calls[-1]
    assert set(request) == {"request", "timezone", "local_time", "pending_expense_reference", "cabin"}
    assert request["request"] == "查查酒店退款，[…]，邮箱 […]，电话 […]。"
    assert request["cabin"] == "work" and request["pending_expense_reference"] is False
    assert request["timezone"] == owner.get("/api/state").json()["user"]["home_timezone"]
    assert request["local_time"].split()[0] == (date.fromisoformat(day) - timedelta(days=1)).isoformat()


def test_stream_reports_intent_then_checks_before_applied_receipt(owner, work, monkeypatch):
    args, day = work
    calls = gateway(monkeypatch, lambda *_: schedule(day))
    result = owner.post("/api/chat/stream", {**args, "message": "明早抽半小时核对交接单，顺手列个待办。"})
    assert result.status_code == 200 and len(calls) == 1
    events = [json.loads(line[6:]) for line in result.text.splitlines() if line.startswith("data: ")]
    stages = [e["type"] for e in events]
    assert "error" not in stages and stages[-1] == "done"
    assert [s for s in stages if s in ("understanding", "checking_records", "done")] == [
        "understanding", "checking_records", "done",
    ]
    task, slot = events[-1]["action_results"]
    assert task["status"] == slot["status"] == "applied"
    with db.get_db() as conn:
        row = conn.execute("SELECT task_id, date, start_time, end_time FROM schedule_blocks WHERE id=?",
                           (slot["id"],)).fetchone()
        assert tuple(row) == (task["id"], day, "09:00", "09:30")


def test_question_inside_private_reminder_is_part_of_its_title(owner, work, monkeypatch):
    _, day = work
    title = "问旅店能否提前入住"
    spec = {"kind": "expense", "title": "车费", "amount": 76, "currency": "CNY",
            "remind_at": f"{day} 09:00", "reminder_title": title}
    calls = gateway(monkeypatch, lambda *_: spec)
    before = records()
    reply = send(owner, "车费七十六元先放待记，明早九点提醒我问旅店能否提前入住。", single_agent=True)
    assert len(calls) == 1 and reply["meta"]["delegation"] == "expense"
    assert title in reply["content"]["zh"] and "未入账" in reply["content"]["zh"]
    wake = int(datetime.fromisoformat(spec["remind_at"]).replace(tzinfo=ZoneInfo(calls[0]["timezone"])).timestamp())
    with db.get_db() as conn:
        draft, = conn.execute("SELECT origin, payload FROM assistant_followups WHERE kind='expense' AND status='waiting'")
        reminder, = conn.execute("SELECT id, title_zh, wake_at, payload_json FROM triage_items "
                                 "WHERE kind='personal_reminder' AND status='snoozed'")
        assert json.loads(reminder["payload_json"])["origin"] == draft["origin"]
        payload = json.loads(draft["payload"])
        assert payload["amount"] == 76 and payload["currency"] == "CNY"
        assert payload["reminder"] == [reminder["id"], wake, title]
        assert (reminder["title_zh"], reminder["wake_at"]) == (title, wake)
    after = records()
    for table in ("tasks", "schedule_blocks", "ledger_entries", "trip_expenses"):
        assert after[table] == before[table]


def test_model_cannot_hide_a_veto_inside_the_reminder_title(owner, work, monkeypatch):
    _, day = work
    title = "问旅店能否提前入住，先别执行"
    spec = {"kind": "expense", "title": "车费", "amount": 76, "currency": "CNY",
            "remind_at": f"{day} 09:00", "reminder_title": title}
    calls = gateway(monkeypatch, lambda *_: spec)
    before = records()
    reply = send(owner, f"车费七十六元先放待记，明早九点提醒我{title}。", single_agent=True)
    assert len(calls) == 1 and reply["meta"]["delegation"] == "clarify"
    assert records() == before


@pytest.mark.parametrize("names", [["另一个人"], [5], "小周", ["小周", "小周"], []])
def test_planner_cannot_invent_a_named_split(owner, monkeypatch, names):
    gateway(monkeypatch, lambda *_: {"kind": "expense", "title": "出租车", "amount": 30,
                                    "currency": "CNY", "headcount": 2, "participant_names": names})
    before = records()
    reply = send(owner, "出租车三十元，我和小周平摊，先存草稿。", single_agent=True)
    assert not reply["action_results"]
    assert records() == before
