"""A request to create one work task can exclude scheduling without lifting a veto."""
from uuid import uuid4

import pytest

from server import db
from test_chat_delegation import gear, send
from test_orbit_api import app, owner  # noqa: F401
from test_semantic_delegation import records, work  # noqa: F401
from test_workspace_tools import gateway


TITLE = "核对样品清单"
REQUEST = f"帮我在工作舱建个任务，标题就叫『{TITLE}』"
EXCLUSION = "先别排时间"


def intent(request=REQUEST, title=TITLE, exclusion=EXCLUSION):
    spec = {"kind": "task_only", "title": title, "request_quote": request}
    if exclusion:
        spec["no_schedule_quote"] = exclusion
    return spec


@pytest.mark.parametrize("mode", ["shadow", "copilot", "autopilot"])
@pytest.mark.parametrize("request_text,title,exclusion", [
    (REQUEST, TITLE, EXCLUSION),
    (REQUEST + "。", TITLE, ""),
    ("在工作舱添一个待办「整理合同」", "整理合同", "暂时不用安排日程"),
    ("Please add a task called 'Review samples'", "Review samples", "don't schedule it yet"),
])
def test_one_verified_task_or_shadow_only(owner, work, monkeypatch, mode, request_text, title, exclusion):
    args, _ = work
    gear(owner, mode)
    calls = gateway(monkeypatch, lambda *_: intent(request_text, title, exclusion))
    suffix = (", " + exclusion + "." if exclusion.isascii() else "，" + exclusion + "。")
    text = request_text + (suffix if exclusion else "")
    before = records()
    rid = uuid4().hex
    reply = send(owner, text, request_id=rid, **args)
    assert send(owner, text, request_id=rid, **args)["id"] == reply["id"]
    assert len(calls) == 1 and reply["meta"]["delegation"] == "task_only"
    result, = reply["action_results"]
    assert result["status"] == ("observed" if mode == "shadow" else "applied")
    after = records()
    if mode == "shadow":
        assert before == after and not reply["action"]
        return
    with db.get_db() as conn:
        row, = conn.execute("SELECT project_id,title_zh,due_date,status FROM tasks WHERE id=?", (result["id"],))
        assert tuple(row) == (args["project_id"], title, "", "backlog")
    created = after["tasks"].pop()
    assert created[0] == result["id"] and after == before


@pytest.mark.parametrize("text,change", [
    ("不要" + REQUEST + "，" + EXCLUSION, {}),
    (REQUEST + "，" + EXCLUSION + "，等我确认后再建", {}),
    ("如果可以，" + REQUEST + "，" + EXCLUSION, {}),
    ("只是举例：" + REQUEST + "，" + EXCLUSION, {}),
    ("“" + REQUEST + "”，" + EXCLUSION, {}),
    (REQUEST + "，" + EXCLUSION + "，给小明付款", {}),
    (REQUEST + "，" + EXCLUSION + "，再加个任务订票", {}),
    (REQUEST + "，" + EXCLUSION + "，明天截止", {}),
    (REQUEST + "，先别排时间也别建任务", {"no_schedule_quote": "先别排时间也别建任务"}),
    (REQUEST + "，" + EXCLUSION, {"title": "另一个任务"}),
    (REQUEST + "，" + EXCLUSION, {"project_id": 5}),
    (REQUEST + "，" + EXCLUSION, {"no_schedule_quote": "先别排明天的时间"}),
    (REQUEST + "，" + EXCLUSION, {"request_quote": REQUEST + "，" + EXCLUSION}),
    (REQUEST + "，" + EXCLUSION, {"request_quote": TITLE}),
    (REQUEST.replace(TITLE, TITLE + "，先别执行") + "，" + EXCLUSION,
     {"request_quote": REQUEST.replace(TITLE, TITLE + "，先别执行"), "title": TITLE + "，先别执行"}),
])
def test_classifier_cannot_remove_veto_or_invent_scope(owner, work, monkeypatch, text, change):
    args, _ = work
    calls = gateway(monkeypatch, lambda *_: {**intent(), **change})
    before = records()
    reply = send(owner, text, **args)
    assert len(calls) == 1 and not reply["action"] and not reply["action_results"]
    assert records() == before


@pytest.mark.parametrize("text", [
    "先别" + REQUEST, REQUEST + "，等我同意", REQUEST + "，先只做预览", REQUEST + "？",
    "“" + REQUEST + "”", "仅举例：" + REQUEST, "如果有空，" + REQUEST,
    REQUEST + "，并给同事转账", REQUEST + "，帮我记一笔 20 元的车费",
    REQUEST + "，再建个任务买票", REQUEST + "，明天截止", "查看工作舱任务" + TITLE,
    "Please do not create a task called " + TITLE,
    "Example: add a task called " + TITLE, "Create a task called " + TITLE + " only after approval",
])
def test_even_a_verbatim_quote_is_not_authority_for_vetoed_or_mixed_work(owner, work, monkeypatch, text):
    args, _ = work
    calls = gateway(monkeypatch, lambda *_: intent(text))
    before = records()
    reply = send(owner, text + "，" + EXCLUSION, **args)
    assert len(calls) == 1 and not reply["action"] and not reply["action_results"]
    assert records() == before


def test_delegation_rechecks_write_access_after_classification(owner, work, monkeypatch):
    args, _ = work
    uid = owner.get("/api/state").json()["user"]["id"]

    def downgrade(*_):
        with db.get_db() as conn:
            conn.execute("UPDATE project_members SET role='viewer' WHERE project_id=? AND user_id=?",
                         (args["project_id"], uid))
        return intent()

    calls = gateway(monkeypatch, downgrade)
    before = records()
    reply = owner.post("/api/chat/send", {**args, "message": REQUEST + "，" + EXCLUSION})
    assert len(calls) == 1 and reply.status_code == 403
    assert records() == before


def test_task_only_cannot_write_in_trip(owner, monkeypatch):
    state = gear(owner, "autopilot")
    trip = next(p["id"] for p in state["projects"] if p["domain"] == "trip")
    gateway(monkeypatch, lambda *_: intent())
    before = records()
    reply = send(owner, REQUEST + "，" + EXCLUSION, single_agent=True, cabin="trips", project_id=trip)
    assert reply["meta"]["delegation"] == "clarify" and records() == before
