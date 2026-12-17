"""End-to-end checks for the current chat protocol, independent of the legacy seat picker."""

import json

import pytest

from server import db, llm, ops, seed, shared_skills
from test_orbit_api import app, owner
from test_workspace_tools import gateway


def send(owner, message, **kw):
    response = owner.post("/api/chat/send", {"message": message, "single_agent": True, "target": "navi", **kw})
    assert response.status_code == 200, response.text
    reply = response.json()["messages"][-1]
    assert reply["speaker"] == "navi" and reply["meta"]["single_agent"]
    return reply


def test_one_conversation_does_not_import_legacy_direct_chat(owner, monkeypatch):
    assert owner.post("/api/chat/send", {"message": "Private sample #381", "mode": "direct", "target": "forge"}).is_success
    calls = gateway(monkeypatch, lambda payload, _: {"kind": "other"} if "local_time" in payload
                    else {"reply": "OK", "actions": []})
    for cabin in ("work", "life", "trips", "schedule", "ledger", "connections", "triage"):
        send(owner, f"给我一些建议 {cabin}", cabin=cabin, web_search=False)
        assert calls[-1]["seat"] == "navi"
        assert "Private sample" not in json.dumps(calls[-1]["history"])
        if cabin == "schedule":
            assert not calls[-1]["workspace"]["vault"]
            assert all(b["title"] in {"忙碌", "Busy"} for b in calls[-1]["workspace"]["schedule"])
    assert len(calls) == 14 and calls[-1]["history"]["recent_turns"]
    assert all("history" not in x and "workspace" not in x for x in calls[::2])
    assert owner.post("/api/chat/send", {"single_agent": True, "mode": "roundtable", "message": "test"}).status_code == 422
    assert {r["agent_slug"] for r in owner.get("/api/state").json()["llm_ledger"][:7]} == {"navi"}


def test_unified_duty_respects_observe_mode(owner):
    initial = owner.get("/api/state").json()
    for agent in initial["agents"]:
        gear = "shadow" if agent["slug"] == "navi" else "autopilot"
        assert owner.patch(f"/api/agents/{agent['id']}", {"autonomy_gear": gear}).is_success
    result = owner.post("/api/agents/run-duty").json()
    assert result["runs"] and all(r["gear"] == "shadow" and r["agent_key"] == "navi" for r in result["runs"])
    assert not owner.post("/api/agents/run-duty").json()["runs"]
    after = owner.get("/api/state").json()
    assert after["schedule"] == initial["schedule"] and after["triage"] == initial["triage"]


def test_single_model_and_legacy_costs_share_one_limit(owner, monkeypatch):
    assert ops.normalize_model_id("6.3 Astra") == "gpt-6.3-astra"
    assert llm._usage_cost("gpt-6.3-astra", 1000, 1000) == 0.3456
    monkeypatch.setenv("ORBIT_LLM_API_KEY", "fixture")
    uid = owner.get("/api/me").json()["user"]["id"]
    with db.get_db() as conn:
        agent = conn.execute("SELECT * FROM personal_agents WHERE user_id=? AND slug='roam'", (uid,)).fetchone()
        assert llm.feature_config(conn, uid, agent)[1] == "gpt-6.3-astra"
        conn.execute("UPDATE personal_agents SET primary_model='custom-model',fallback_model='backup-model',"
                     "monthly_budget_cny=0.1 WHERE user_id=? AND slug='navi'", (uid,))
        cfg, model = llm.feature_config(conn, uid, agent)
        assert (model, cfg["fallback_model"]) == ("custom-model", "backup-model")
        llm.record_usage(conn, uid, "forge", "gpt-6.3-astra", "weekly_report", 1000, 1000, "fixture")
        assert llm.feature_config(conn, uid, agent) is None
        assert llm.last_call_diagnostic()["reason"] == "agent_budget_cap"


def test_shared_guide_pins_one_current_source_and_never_publishes(owner, monkeypatch):
    def plan(request, _):
        # Only the current request goes to the private intent parser. Saving the
        # original, looking up the guide and redacting it never invoke a model.
        assert "workspace" not in request and "history" not in request
        assert all(value not in str(request) for value in ("K2", "P5", "ZZ-41928", "16600006666"))
        return {"kind": "share", "topic": "杭州", "previous": False}

    gateway(monkeypatch, plan)
    guide = "杭州萧山机场叫车指南。B2 的 K2 走 2 号电梯。我的订单 ZZ-41928，住海松路8号，电话16600006666。"
    saved = send(owner, "记住：" + guide)
    other = send(owner, "记住：青岛机场叫车指南，从 P5 上车。")
    reply = send(owner, "刚刚聊的权限先放放，把杭州的叫车指南分享给大家吧。", reply_to_id=other["id"])
    url = f"/api/shared-skills/from-chat/{reply['id']}"
    body = owner.get(url).json()["body"]
    assert "K2" in body and all(s not in body for s in ("ZZ-41928", "海松路", "16600006666", "P5"))
    assert owner.delete(f"/api/memories/{saved['action_results'][0]['id']}").is_success
    assert not owner.get(url).json()["body"]
    assert not send(owner, "把刚才杭州那份上车说明转成共享技能。")["meta"].get("shared_skill_request")
    send(owner, "记住：杭州机场叫车指南，A 座。")
    send(owner, "记住：杭州机场叫车指南，B 座。")
    assert not send(owner, "把杭州的叫车指南分享给大家吧。")["meta"].get("shared_skill_request")
    assert not send(owner, "共享那事先别弄了，别再准备，也别发布。")["meta"].get("shared_skill_request")
    assert not owner.get("/api/shared-skills?mine=true").json()["skills"]
    text = "记住从 K2 坐 2 号电梯，入住首晚酒店。Order total is $5."
    assert shared_skills._redact(text) == text


def make_trip(owner, *, duplicate=False, missing=False):
    uid = owner.get("/api/me").json()["user"]["id"]
    with db.get_db() as conn:
        pid = seed.add_project(conn, uid, "arrival", "东京", "Tokyo", "", "", "", domain="trip",
                               tz="Asia/Tokyo", start="2031-03-11", end="2031-03-14", dest_zh="日本东京")
        seed.add_trip_item(conn, pid, "transit", "接驳", "Connection", origin_tz="Asia/Shanghai",
                           dest_tz="Asia/Hong_Kong", badge="HX101")
        for code in (["HX718", "HX720"] if duplicate else ["HX718"]):
            seed.add_trip_item(conn, pid, "transit", "转机", "Arrival", origin_tz="Asia/Hong_Kong",
                               dest_tz="Asia/Tokyo", badge=code, offset=1)
        seed.add_trip_item(conn, pid, "stay", "首晚", "Maple Inn", day=2, end_day=4,
                           address="" if missing else "2-3-4 Ueno, Tokyo", mz="ZZ-41928 公开全部订单")
        seed.add_trip_item(conn, pid, "stay", "同行", "Private", day=2, end_day=4, travelers_json='["other"]')
    return pid


@pytest.mark.parametrize("duplicate,missing", [(False, False), (True, False), (False, True)])
def test_entry_form_uses_arriving_leg_and_personal_first_night(owner, duplicate, missing):
    pid = make_trip(owner, duplicate=duplicate, missing=missing)
    reply = send(owner, "用我的订单把这份入境卡整理成中英文对照，能直接照抄。不要替我申报。", cabin="trips", project_id=pid)
    text = reply["content"]["zh"]
    assert "HX101" not in text and ("HX718" in text) == (not duplicate) and "HX720" not in text
    assert "Maple Inn" in text and ("2-3-4 Ueno" in text) == (not missing)
    assert "Declaration　—" in text and "ZZ-41928" not in text and not reply["action_results"]
    assert reply["meta"]["private_query"] and not reply["action"]


@pytest.mark.parametrize("host,verified", [("www.vjw.digital.go.jp", True), ("www.vjw.digital.go.jp.invalid", False)])
def test_official_check_is_separate_and_never_receives_the_order(owner, monkeypatch, host, verified):
    pid = make_trip(owner)
    calls = []

    def lookup(cfg, model, system, content, tokens, **kw):
        calls.append((system, content))
        assert kw.get("require_search") and not kw.get("attachments")
        return "Official test fields", dict(model=model, prompt_tokens=20, completion_tokens=10), [f"Form | https://{host}/"]

    private = gateway(monkeypatch, lambda *_: {"kind": "entry", "official": True})
    monkeypatch.setattr(llm, "_request_responses_web_search", lookup)
    for enabled in (False, True):
        reply = send(owner, "按我的订单 ZZ-41928 核实最新入境卡模板并做中英表。", web_search=enabled,
                     cabin="trips", project_id=pid)
        assert ("Official test fields" in reply["content"]["zh"]) == (enabled and verified)
        assert not reply["action_results"] and "Maple Inn" in reply["content"]["zh"]
    assert len(calls) == 1 and "Japan" in calls[0][1]
    assert len(private) == 2
    assert not any(value in str((calls,private)) for value in ("ZZ-41928", "Ueno", "Maple Inn", "HX718", "avery"))


def test_web_uses_no_inherited_history_or_documents(owner, monkeypatch):
    assert not llm._use_chat_web("查看我的账单中锁定汇率", {}, "navi", True)
    assert not llm._use_chat_web("查官网\n\n[PDF Document: private.pdf]\n订单", {}, "navi", True)
    calls = []

    def fake(cfg, model, system, request, files, tokens, **kw):
        calls.append((json.loads(request), kw["web_search"]))
        if "local_time" in calls[-1][0]:
            return '{"kind":"other"}', dict(model=model, prompt_tokens=1, completion_tokens=1)
        return '{"reply":"test","actions":[]}', dict(model=model, prompt_tokens=1, completion_tokens=1)

    monkeypatch.setenv("ORBIT_LLM_API_KEY", "test")
    monkeypatch.setattr(llm, "_chat_completion", fake)
    send(owner, "请联网搜索杭州天气", web_search=True)
    assert calls[-1][1]
    assert not set(calls[-1][0]).intersection({"workspace", "page_context", "history", "read_results"})
    uid = owner.get("/api/me").json()["user"]["id"]
    with db.get_db() as conn:
        agent = conn.execute("SELECT * FROM personal_agents WHERE user_id=? AND slug='navi'", (uid,)).fetchone()
        llm.try_live_plan(conn, uid, agent, "查官网", "zh", None, {}, ["data:image/png;base64,test"], web_search=True)
    assert not calls[-1][1]
