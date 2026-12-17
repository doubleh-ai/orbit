"""One private, unambiguous follow-up at a time, through the chat write transaction."""

import pytest

from server import db, followups
from test_assistant_journeys import send, state
from test_orbit_api import app, owner  # noqa: F401
from test_workspace_tools import gateway


def records():
    with db.get_db() as conn:
        return {table: [tuple(r) for r in conn.execute(f"SELECT * FROM {table} ORDER BY rowid")]
                for table in ("assistant_followups", "triage_items")}


def items(owner):
    return {r["title"]["zh"]: r for r in state(owner)["followups"]}


def test_plain_chat_one_named_target_or_no_change(owner):
    send(owner, "帮我跟进酒店退款")
    send(owner, "帮我跟进机票退款")
    before = records()
    for message in (
        "不要取消酒店退款的跟进", "跟进酒店退款别暂停", "暂停东京酒店退款的跟进",
        "酒店退款跟进别调整到明天下午三点", "暂停酒店退款的跟进，明早九点提醒我核对",
        "帮我跟进酒店退款，要是款回来了就告诉我", "酒店退款要是已到账，明早九点提醒我核对",
        "帮我跟进酒店退款和机票退款", "帮我跟进本月合同，明早九点再处理",
        "取消机票退款跟进，酒店退款改到明早九点",
    ):
        send(owner, message)
        assert records() == before, message
    send(owner, "帮我跟进东京酒店退款")
    send(owner, "暂停东京酒店退款的跟进")
    assert {k: v["status"] for k, v in items(owner).items()} == {
        "酒店退款": "waiting", "机票退款": "waiting", "东京酒店退款": "paused",
    }
    send(owner, "恢复这个跟进，改到明天下午三点")
    resumed = items(owner)["东京酒店退款"]
    assert resumed["status"] == "waiting" and "15:00" in resumed["detail"]["zh"]
    send(owner, "取消这个跟进")
    assert items(owner)["东京酒店退款"]["status"] == "cancelled"


def test_gateway_can_pause_resume_and_stop_only_the_right_item(owner, monkeypatch):
    send(owner, "帮我跟进合同复核")
    send(owner, "帮我跟进合同复核附件")
    intent = {"kind": "followup_edit", "operation": "pause", "target": "合同复核", "operation_quote": "先搁一搁"}
    calls = gateway(monkeypatch, lambda *_: intent)
    message = "合同复核附件那件事先搁一搁，暂时不用催了。"
    before = records()
    send(owner, message, single_agent=True)
    assert records() == before
    intent.update(target="合同复核附件")
    send(owner, message, single_agent=True)
    assert items(owner)["合同复核附件"]["status"] == "paused"
    intent.update(operation="resume", time_quote="明天下午三点", operation_quote="重新开始盯")
    send(owner, "合同复核附件从明天下午三点重新开始盯", single_agent=True)
    assert "15:00" in items(owner)["合同复核附件"]["detail"]["zh"]
    intent.update(operation="move", operation_quote="改到", time_quote="后天上午十点")
    send(owner, "帮我把合同复核附件的跟进改到后天上午十点。", single_agent=True)
    assert "10:00" in items(owner)["合同复核附件"]["detail"]["zh"]
    intent = {"kind": "followup_edit", "operation": "cancel", "operation_quote": "停掉", "target": "合同复核附件"}
    send(owner, "合同复核附件这条跟进可以停掉了。", single_agent=True)
    rows = items(owner)
    assert len(calls) == 5 and rows["合同复核附件"]["status"] == "cancelled"
    assert rows["合同复核"]["version"] == 1


@pytest.mark.parametrize("also_literal", [False, True])
def test_conversational_suffix_cannot_shadow_a_real_title(owner, monkeypatch, also_literal):
    send(owner, "帮我跟进合同复核")
    send(owner, "帮我跟进合同复核附件")
    if also_literal:
        send(owner, "帮我跟进合同复核附件那件事")
    before = records()
    gateway(monkeypatch, lambda *_: {
        "kind": "followup_edit", "operation": "pause", "operation_quote": "先搁一搁", "target": "合同复核附件那件事",
    })
    send(owner, "合同复核附件那件事先搁一搁，暂时不用催了。", single_agent=True)
    if also_literal:
        assert records() == before
    else:
        rows = items(owner)
        assert rows["合同复核附件"]["status"] == "paused" and rows["合同复核"]["version"] == 1


def test_untrusted_gateway_cannot_guess_or_overrule_user(owner, monkeypatch):
    send(owner, "帮我跟进酒店退款")
    send(owner, "帮我跟进机票退款")
    before = records()
    intent = {"kind": "followup_edit", "operation": "cancel", "target": "酒店退款"}
    gateway(monkeypatch, lambda *_: intent)
    for message in (
        "取消东京酒店退款的跟进", "取消机票退款的跟进", "暂停酒店退款的跟进", "先别取消酒店退款",
        "不要停止酒店退款的跟进", "要是到了再取消酒店退款的跟进", "取消酒店退款和机票退款的跟进",
        "酒店退款可以取消吗？", "取消酒店退款的跟进，哦不，还是暂停吧",
    ):
        send(owner, message, single_agent=True)
        assert records() == before, message
    intent.update(operation="move", time_quote="明早九点")
    send(owner, "酒店退款跟进改到明早九点或十点", single_agent=True)
    assert records() == before
    intent = {"kind": "followup_edit", "operation": "pause", "target": "酒店退款", "operation_quote": "先搁一搁"}
    for message in (
        "东京酒店退款那件事先搁一搁，暂时不用催了。",
        "酒店退款别先搁一搁，暂时不用催了。", "酒店退款先搁一搁，不要暂停。",
        "酒店退款先搁一搁，机票退款暂时不用催了。",
    ):
        send(owner, message, single_agent=True)
        assert records() == before, message
    intent = {"kind": "refund_reminder", "remind_at": "2030-10-10 18:00"}
    send(owner, "酒店退款到账后，明早九点提醒我核对", single_agent=True)
    send(owner, "酒店退款帮我留意一下", single_agent=True)
    send(owner, "明早九点提醒我自己核对退款", single_agent=True)
    assert records() == before


def test_intervening_turn_invalidates_immediate_reference(owner, monkeypatch):
    send(owner, "帮我跟进设备交接")
    before = records()
    commit = followups.commit

    def interrupted(conn, user, body, turn, plan, origin, *args):
        # Simulate a newer change of target between planning and transaction start.
        conn.execute("UPDATE assistant_followups SET origin=? WHERE kind='check'", (origin,))
        return commit(conn, user, body, turn, plan, origin, *args)

    monkeypatch.setattr(followups, "commit", interrupted)
    response = owner.post("/api/chat/send", {"message": "暂停这个跟进"})
    assert response.status_code == 409
    assert records() == before


@pytest.mark.parametrize("message, operation, quote, previous", [
    pytest.param("酒店退款先暂停", "cancel", "暂停", False, id="pause-not-cancel"),
    pytest.param("酒店退款暂时先搁一搁", "cancel", "先搁一搁", False, id="temporary-not-cancel"),
    pytest.param("酒店退款附件先搁一搁", "pause", "先搁一搁", False, id="truncated-target"),
    pytest.param("酒店退款等客服确认后再取消", "cancel", "取消", False, id="after-confirmation"),
    pytest.param("酒店退款有回复就暂停", "pause", "暂停", False, id="upon-reply"),
    pytest.param("酒店退款和接机都先搁一搁", "pause", "先搁一搁", False, id="second-unknown-target"),
    pytest.param("酒店退款先暂停，明早九点提醒我取快递", "pause", "暂停", False, id="mixed-reminder"),
    pytest.param("酒店退款改到明早九点，晚点十点也行", "move", "改到", False, id="two-clocks"),
    pytest.param("酒店退款改到东京时间明早九点", "move", "改到", False, id="timezone-omitted"),
    pytest.param("酒店退款先暂停，明天继续", "pause", "暂停", False, id="resume-omitted"),
    pytest.param("酒店退款无需暂停", "pause", "暂停", False, id="unnecessary"),
    pytest.param("酒店退款没说要暂停", "pause", "暂停", False, id="negation"),
    pytest.param("酒店退款被暂停了", "pause", "暂停", False, id="reported-state"),
    pytest.param("酒店退款改到明天下午三点后再取消", "cancel", "取消", False, id="deferred-cancel"),
    pytest.param("把接机改到明早九点", "move", "改到", True, id="previous-wrong-target"),
    pytest.param("把我的火车票改到明早九点", "move", "改到", True, id="previous-unknown-target"),
    pytest.param("这个跟进等老板点头再取消", "cancel", "取消", True, id="previous-conditional"),
])
def test_gateway_must_preserve_full_command(owner, monkeypatch, message, operation, quote, previous):
    send(owner, "帮我跟进酒店退款")
    send(owner, "帮我跟进机票退款")
    before = records()
    intent = {"kind": "followup_edit", "operation": operation, "operation_quote": quote}
    intent.update({"previous": True} if previous else {"target": "酒店退款"})
    if operation == "move":
        intent["time_quote"] = "明早九点"
    gateway(monkeypatch, lambda *_: intent)
    send(owner, message, single_agent=True)
    assert records() == before, message
