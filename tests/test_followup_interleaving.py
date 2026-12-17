"""Another session can commit a change while the first turn is awaiting intent."""

from contextlib import closing
from uuid import uuid4

import pytest

from server.db import get_db
from test_assistant_journeys import send, state
from test_followup_controls import change, pending
from test_followup_intent_safety import records
from test_orbit_api import Session, app, owner  # noqa: F401
from test_workspace_tools import gateway


@pytest.fixture
def phone(app, owner):
    with closing(Session(app)) as other:
        other.start(other.c.post("/api/auth/demo"))
        assert other.csrf != owner.csrf
        yield other


def interrupted_turn(owner, monkeypatch, message, intent, interrupt, **extra):
    # The second session commits *before* the classifier returns. The existing
    # check just before writing cannot detect this race by itself.
    snapshot = []

    def classify(payload, n):
        assert n == 1
        interrupt()
        snapshot.append(records())
        return intent

    calls = gateway(monkeypatch, classify)
    response = owner.post("/api/chat/send", {"message": message, "single_agent": True, **extra})
    assert len(calls) == len(snapshot) == 1
    assert response.status_code in (200, 409), response.text
    assert records() == snapshot[0]
    if response.is_success:
        reply = response.json()["messages"][-1]
        assert not reply["action_results"]
        assert all(text not in reply["content"]["zh"] for text in ("已停止跟进", "已暂停跟进", "已恢复跟进", "已改到"))


@pytest.mark.parametrize("fallback", [False, True], ids=["classified", "local-after-classifier"])
@pytest.mark.parametrize("race", ["insert", "empty", "edit", "recreate", "quoted"])
def test_stale_turn_cannot_cancel_a_new_or_revised_check(owner, phone, monkeypatch, fallback, race):
    if race != "empty":
        original = send(owner, "帮我跟进合同复核")
        item, = state(phone)["followups"]
    else:
        assert not state(phone)["followups"]

    def intervene():
        if race == "edit":
            changed = change(phone, item, "edit", note="手机已核对新版本")
            assert changed["version"] > item["version"]
        elif race == "recreate":
            change(phone, item, "cancel")
            send(phone, "帮我跟进合同复核")
            current, = [f for f in state(phone)["followups"] if f["status"] == "waiting"]
            assert current["id"] != item["id"] and current["title"] == item["title"]
        else:
            send(phone, "帮我跟进设备交接")
            assert any(f["title"]["zh"] == "设备交接" for f in state(phone)["followups"])

    named = race == "recreate"
    message = "取消合同复核的跟进" if named else "取消这个跟进"
    intent = {"kind": "followup_edit", "operation": "cancel", "operation_quote": "取消",
              **({"target": "合同复核"} if named else {"previous": True})}
    extra = {"reply_to_id": original["id"]} if race == "quoted" else {}
    interrupted_turn(owner, monkeypatch, message, {"kind": "other"} if fallback else intent, intervene, **extra)


def test_relative_time_change_cannot_jump_from_check_to_new_private_reminder(owner, phone, monkeypatch):
    send(owner, "帮我跟进合同复核")

    def intervene():
        send(phone, "明天上午九点提醒我给客户回电")
        reminder, = [r for r in state(phone)["snoozed"] if r["kind"] == "personal_reminder"]
        assert "09:00" in reminder["bullets"]["zh"][0]

    interrupted_turn(owner, monkeypatch, "改到明天下午三点", {"kind": "other"}, intervene)


def test_stale_named_reply_does_not_cancel_a_recreated_check(owner, phone, monkeypatch):
    original = send(owner, "帮我跟进合同复核")
    item, = state(phone)["followups"]
    change(phone, item, "cancel")
    send(phone, "帮我跟进合同复核")
    replacement, = [f for f in state(phone)["followups"] if f["status"] == "waiting"]
    assert replacement["id"] != item["id"]
    before = records()
    gateway(monkeypatch, lambda *_: {
        "kind": "followup_edit", "operation": "cancel", "operation_quote": "取消", "target": "合同复核",
    })
    response = owner.post("/api/chat/send", {
        "message": "取消合同复核的跟进", "single_agent": True, "reply_to_id": original["id"],
    })
    assert response.status_code in (200, 409)
    assert records() == before


def test_resnoozed_private_reminder_keeps_the_other_devices_time(owner, phone, monkeypatch):
    send(owner, "明天上午九点提醒我给客户回电")
    reminder, = [r for r in state(phone)["snoozed"] if r["kind"] == "personal_reminder"]
    later = reminder["wake_at"] + 3600

    def intervene():
        # Use Today rather than inserting a chat turn: both the ID and origin stay the same.
        url = f"/api/triage/{reminder['id']}"
        phone.post(f"{url}/wake").raise_for_status()
        phone.post(f"{url}/decide", {"action": "snooze", "wake_at": later}).raise_for_status()
        current = next(r for r in state(phone)["snoozed"] if r["id"] == reminder["id"])
        assert current["wake_at"] == later

    interrupted_turn(owner, monkeypatch, "改到明天下午三点", {"kind": "other"}, intervene)


@pytest.mark.parametrize("operation", ["move", "resume"])
def test_home_timezone_change_invalidates_a_pending_clock_edit(owner, phone, monkeypatch, operation):
    send(owner, "帮我跟进合同复核")
    if operation == "resume":
        item, = state(phone)["followups"]
        change(phone, item, "pause")
        message = "恢复这个跟进，改到明天下午三点"
    else:
        message = "这个跟进改到明天下午三点"
    intent = {"kind": "followup_edit", "operation": operation, "previous": True,
              "operation_quote": "恢复" if operation == "resume" else "改到", "time_quote": "明天下午三点"}

    def intervene():
        phone.patch("/api/me/preferences", {"home_timezone": "America/Toronto"}).raise_for_status()

    interrupted_turn(owner, monkeypatch, message, intent, intervene)


def test_ignored_pause_rolls_back_the_notice_and_creates_no_success_receipt(owner, monkeypatch):
    item, _ = pending(owner)
    assert item["notice_id"]
    with get_db() as conn:
        conn.execute("CREATE TRIGGER ignore_pause BEFORE UPDATE OF status ON assistant_followups "
                     "WHEN NEW.kind='check' AND NEW.status='paused' BEGIN SELECT RAISE(IGNORE); END")
        message_count = conn.execute("SELECT count(*) FROM agent_messages").fetchone()[0]
    before = records()
    request = uuid4().hex
    gateway(monkeypatch, lambda *_: {
        "kind": "followup_edit", "operation": "pause", "operation_quote": "暂停", "previous": True,
    })
    response = owner.post("/api/chat/send", {
        "message": "暂停这个跟进", "single_agent": True, "request_id": request,
    })
    assert response.status_code == 409
    assert records() == before
    assert owner.get(f"/api/chat/requests/{request}").json()["status"] == "missing"
    with get_db() as conn:
        assert conn.execute("SELECT count(*) FROM agent_messages").fetchone()[0] == message_count


def test_unrelated_edit_does_not_block_a_named_check(owner, phone, monkeypatch):
    send(owner, "帮我跟进合同复核")
    adjacent = send(owner, "帮我跟进设备交接")
    other = next(f for f in state(phone)["followups"] if f["title"]["zh"] == "设备交接")

    def classify(payload, n):
        assert n == 1
        change(phone, other, "edit", note="已通知同事")
        return {"kind": "followup_edit", "operation": "pause", "target": "合同复核", "operation_quote": "暂停"}

    gateway(monkeypatch, classify)
    send(owner, "暂停合同复核的跟进", single_agent=True, reply_to_id=adjacent["id"])
    rows = {f["title"]["zh"]: f for f in state(phone)["followups"]}
    assert rows["合同复核"]["status"] == "paused"
    assert rows["设备交接"]["status"] == "waiting" and rows["设备交接"]["note"] == "已通知同事"


def test_no_visible_answer_cannot_pause_another_tabs_latest_check(owner, phone, monkeypatch):
    send(phone, "帮我跟进合同复核")
    gateway(monkeypatch, lambda *_: {
        "kind": "followup_edit", "operation": "pause", "operation_quote": "暂停", "previous": True,
    })
    send(owner, "暂停这个跟进", single_agent=True, reply_to_id=None)
    assert {f["title"]["zh"]: f["status"] for f in state(phone)["followups"]} == {"合同复核": "waiting"}


@pytest.mark.parametrize("reference", ["这个", "这条", "上一条"], ids=["this", "this-item", "previous-item"])
def test_unchanged_previous_turn_still_allows_the_requested_edit(owner, phone, monkeypatch, reference):
    send(phone, "帮我跟进合同复核")
    send(owner, "帮我跟进设备交接")
    gateway(monkeypatch, lambda *_: {
        "kind": "followup_edit", "operation": "pause", "operation_quote": "暂停", "previous": True,
    })
    send(owner, f"暂停{reference}跟进", single_agent=True)
    assert {f["title"]["zh"]: f["status"] for f in state(phone)["followups"]} == {
        "设备交接": "paused", "合同复核": "waiting",
    }
