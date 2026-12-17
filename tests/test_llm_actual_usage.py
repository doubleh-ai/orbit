"""Gateway receipts drive model diagnostics, per-turn budgets and the usage ledger."""

import io
import json
import urllib.error

import pytest

from server import db, llm, ops
from test_orbit_api import app, owner  # noqa: F401
from test_single_assistant import make_trip


ASTRA = "gpt-6.3-astra"
INTENT = {"kind": "other"}
ANSWER = {"reply": "This is a synthetic answer.", "actions": []}
TOKENS = {"prompt_tokens": 1000, "completion_tokens": 1000}


def _response(model, content=ANSWER):
    return {"model": model, "choices": [{"message": {"content": json.dumps(content)}}], "usage": TOKENS}


def _transport(monkeypatch, *responses, model=ASTRA):
    calls = []
    monkeypatch.setenv("ORBIT_LLM_PROVIDER", "openai-compatible")
    monkeypatch.setenv("ORBIT_LLM_API_KEY", "fixture")
    monkeypatch.setenv("ORBIT_LLM_BASE_URL", "https://fixture.invalid/v1")
    monkeypatch.setenv("ORBIT_LLM_MODEL", model)

    class SyntheticGateway:
        def open(self, request, *, timeout):
            assert request.full_url.startswith("https://fixture.invalid/v1/")
            assert len(calls) < len(responses), "Unexpected extra gateway request"
            result = responses[len(calls)]
            calls.append(json.loads(request.data))
            if isinstance(result, int):
                raise urllib.error.HTTPError(request.full_url, result, "fixture", {}, io.BytesIO())
            if isinstance(result, list):
                return io.BytesIO(b"".join(b"data: " + json.dumps(r).encode() + b"\n\n" for r in result))
            return io.BytesIO(json.dumps(result).encode())

    monkeypatch.setattr(ops, "build_llm_opener", lambda *_: SyntheticGateway())
    return calls


def _send(owner, **changes):
    body = {"message": "Show me the pending tasks.", "cabin": "work", "web_search": False,
            "single_agent": True, "target": "navi", **changes}
    return owner.post("/api/chat/send", body).raise_for_status().json()


def _costs(owner):
    uid = owner.get("/api/me").json()["user"]["id"]
    with db.get_db() as conn:
        return [tuple(row) for row in conn.execute(
            "SELECT model,cost_cny FROM llm_ledger WHERE user_id=? AND agent_slug='navi' ORDER BY id", (uid,)
        )]


def _settings(owner, **changes):
    agent = next(a for a in owner.get("/api/state").json()["agents"] if a["slug"] == "navi")
    assert owner.patch(f"/api/agents/{agent['id']}", changes).is_success


@pytest.mark.parametrize("requested,reported,source,rate,cost", [
    ("custom-primary", "alias/gpt-6.3-astra-2026-12-15", "reported", "model", 0.3456),
    ("custom-primary", "GPT 6.3 Astra", "reported", "model", 0.3456),
    (ASTRA, "custom-alias", "reported", "requested", 0.3456),
    (ASTRA, "gpt-mini", "reported", "model", 0.006),
    ("custom-primary", "unpriced-alias", "reported", "default", 0.005),
    ("custom-primary", "", "requested", "default", 0.005),
    (ASTRA, None, "requested", "requested", 0.3456),
    (ASTRA, "sk-fixture_not_a_model", "requested", "requested", 0.3456),
    (ASTRA, {"invalid": "model"}, "requested", "requested", 0.3456),
])
def test_returned_model_and_estimate_survive_receipt_reload(owner, monkeypatch, requested, reported, source, rate, cost):
    calls = _transport(monkeypatch, _response("gpt-mini", INTENT),
                       _response(reported, {**ANSWER, "model": "generated-name"}), model=requested)
    result = _send(owner)
    expected = reported if source == "reported" else requested
    engine = result["engine"]
    assert [c["model"] for c in calls] == [requested, requested]
    assert engine["requested_model"] == requested
    assert (engine["model"], engine["model_source"], engine["price_source"]) == (expected, source, rate)
    assert engine["reason"] == ""
    assert _costs(owner) == [("gpt-mini", 0.006), (expected, cost)]
    state = owner.get("/api/state").json()
    assert state["messages"][-1]["meta"]["engine"] == engine
    chat, intent = state["llm_ledger"][:2]
    assert (chat["model"], chat["requested_model"], chat["model_source"]) == (expected, requested, source)
    assert (intent["model"], intent["requested_model"], intent["model_source"]) == ("gpt-mini", requested, "reported")
    assert not chat["model_route"] and not intent["model_route"]


@pytest.mark.parametrize("alias", ["astra 6.3", "6.3 Astra", "GPT-6.3 Astra", ASTRA])
def test_personal_astra_overrides_saved_sol_until_returning_to_inherit(owner, monkeypatch, alias):
    sol = "gpt-6.2-sol"
    calls = _transport(monkeypatch, _response(ASTRA, INTENT), _response(ASTRA), model="deployment-default")
    uid = owner.get("/api/me").json()["user"]["id"]
    with db.get_db() as conn:
        ops.set_setting(conn, "llm_model", sol)
        conn.execute("INSERT INTO llm_ledger(user_id, agent_slug, model, created_at) VALUES(?, 'navi', ?, 1)", (uid, sol))

    def settings():
        state = owner.get("/api/state").raise_for_status().json()
        return state["llm_gateway"], next(a for a in state["agents"] if a["slug"] == "navi")

    gateway, before = settings()
    assert (gateway["model_origin"], before["primary_model"], before["effective_model"]) == ("ops", "", sol)
    _settings(owner, fallback_model="backup", monthly_budget_cny=17.50)
    _settings(owner, primary_model=alias)
    gateway, after = settings()
    assert gateway["model"] == sol
    assert (after["primary_model"], after["effective_model"]) == (ASTRA, ASTRA)
    assert (after["fallback_model"], after["monthly_budget_cny"]) == ("backup", 17.50)
    _send(owner)
    assert [r["model"] for r in calls] == [ASTRA, ASTRA]
    chat, intent, old = owner.get("/api/state").json()["llm_ledger"][:3]
    assert [entry["model"] for entry in (chat, intent, old)] == [ASTRA, ASTRA, sol]
    assert [entry["model_source"] for entry in (chat, intent, old)] == ["reported", "reported", ""]
    assert old["requested_model"] == ""
    _settings(owner, primary_model="")
    assert settings()[1]["effective_model"] == sol
    with db.get_db() as conn:
        ops.set_setting(conn, "llm_model", "")
    gateway, agent = settings()
    assert (gateway["model_origin"], agent["effective_model"]) == ("environment", "deployment-default")
    monkeypatch.delenv("ORBIT_LLM_MODEL")
    gateway, agent = settings()
    assert (gateway["model_origin"], agent["effective_model"]) == ("default", ASTRA)


@pytest.mark.parametrize("scope", ["global", "agent"])
def test_classifier_at_cap_prevents_a_second_request_and_is_billed_once(owner, monkeypatch, scope):
    calls = _transport(monkeypatch, _response("unpriced-alias", INTENT))
    if scope == "global":
        monkeypatch.setenv("ORBIT_GLOBAL_BUDGET_CNY", "0.10")
    else:
        _settings(owner, monthly_budget_cny=0.1)
    args = {"request_id": "c" * 32}
    first = _send(owner, **args)
    assert first["engine"]["reason"] == f"{scope}_budget_cap"
    replay = _send(owner, **args)
    assert replay["messages"][-1]["id"] == first["messages"][-1]["id"]
    assert not first["action_results"]
    assert len(calls) == 1 and _costs(owner) == [("unpriced-alias", 0.3456)]


def test_read_budget_includes_intent_and_each_completed_read_once(owner, monkeypatch):
    calls = _transport(monkeypatch, _response(ASTRA, INTENT), _response(ASTRA, {"read": {"tool": "tasks"}}))
    _settings(owner, monthly_budget_cny=0.5)
    result = _send(owner)
    assert result["engine"]["reason"] == "agent_budget_cap" and not result["action_results"]
    assert len(calls) == 2 and _costs(owner) == [(ASTRA, 0.3456), (ASTRA, 0.3456)]


def test_intent_reservation_does_not_survive_reset_or_duplicate_the_written_cost(owner, monkeypatch):
    _transport(monkeypatch)
    uid = owner.get("/api/me").json()["user"]["id"]
    _settings(owner, monthly_budget_cny=0.5)
    usage = {"model": ASTRA, **TOKENS}
    with db.get_db() as conn:
        agent = conn.execute("SELECT * FROM personal_agents WHERE user_id=? AND slug='navi'", (uid,)).fetchone()
        llm.reserve_turn_usage(uid, usage)
        llm.record_chat_usage(conn, uid, "navi", "router", usage, "intent")
        assert llm._live_config(conn, uid, agent)
        llm.reserve_turn_usage(uid, usage)
        assert not llm._live_config(conn, uid, agent)
        llm.reset_call_diagnostic()
        assert llm._live_config(conn, uid, agent)
    assert _costs(owner) == [(ASTRA, 0.3456)]


def test_entry_check_skips_public_lookup_if_intent_used_remaining_budget(owner, monkeypatch):
    pid = make_trip(owner)
    calls = _transport(monkeypatch, _response(ASTRA, {"kind": "entry", "official": True}))
    _settings(owner, monthly_budget_cny=0.1)
    result = _send(owner, web_search=True, cabin="trips", project_id=pid,
                   message="请查官方模板，用订单整理入境卡。")
    text = result["messages"][-1]["content"]["zh"]
    assert "未能核实" in text and "HX718" in text
    assert result["engine"]["reason"] == "agent_budget_cap"
    assert len(calls) == 1 and _costs(owner) == [(ASTRA, 0.3456)]


def test_successful_backup_persists_reason_without_charging_failed_attempts(owner, monkeypatch):
    _settings(owner, fallback_model="custom-backup")
    calls = _transport(monkeypatch, _response(ASTRA, INTENT), 503, _response("alias/backup"))
    result = _send(owner)
    assert [c["model"] for c in calls] == [ASTRA, ASTRA, "custom-backup"]
    engine = result["engine"]
    assert (engine["mode"], engine["reason"]) == ("live_gateway", "fallback_model")
    assert (engine["requested_model"], engine["model"]) == ("custom-backup", "alias/backup")
    chat, intent = owner.get("/api/state").json()["llm_ledger"][:2]
    assert (chat["requested_model"], chat["model_route"], intent["model_route"]) == ("custom-backup", "fallback", "")
    assert owner.get("/api/state").json()["messages"][-1]["meta"]["engine"] == engine
    assert _costs(owner) == [(ASTRA, 0.3456), ("alias/backup", 0.005)]


def test_vision_route_is_distinct_from_the_selected_chat_model(owner, monkeypatch):
    from test_wave4_chat_multimodal import _upload
    calls = _transport(monkeypatch, _response("image-latest"))
    with db.get_db() as conn:
        ops.set_setting(conn, "llm_vision_model", "custom-vision")
    attachment = _upload(owner).raise_for_status().json()
    _send(owner, message="Describe the image.", attachment_ids=[attachment["id"]])
    assert [call["model"] for call in calls] == ["custom-vision"]
    state = owner.get("/api/state").json()
    assert state["llm_gateway"]["model"] == ASTRA
    row = state["llm_ledger"][0]
    assert (row["model_route"], row["requested_model"], row["model"]) == ("vision", "custom-vision", "image-latest")


@pytest.mark.parametrize("web", [False, True])
def test_stream_keeps_wire_model_when_usage_arrives_later(monkeypatch, web):
    name = "alias/gpt-6.3-astra-2026-12-01"
    if web:
        frames = [
            {"type": "response.created", "response": {"model": name}},
            {"type": "response.output_text.delta", "delta": json.dumps(ANSWER)},
            {"type": "response.completed", "response": {"usage": TOKENS}},
        ]
    else:
        frames = [{"model": name, "choices": [{"delta": {"content": json.dumps(ANSWER)}}]}, {"usage": TOKENS}]
    calls = _transport(monkeypatch, frames, model="custom-primary")
    cfg = ops.get_llm_config()
    content, usage = llm._chat_completion(cfg, cfg["model"], "fixture", "{}", None, 200,
                                           web_search=web, on_delta=lambda _: None)
    assert len(calls) == 1 and json.loads(content) == ANSWER
    assert usage["model"] == llm.last_call_diagnostic()["model"] == name
    assert (usage["prompt_tokens"], usage["completion_tokens"]) == (1000, 1000)


@pytest.mark.parametrize("text,public", [
    ("查一下这笔泰铢入账时锁定的汇率。", False),
    ("我之前那笔消费用的汇率是多少？", False),
    ("别去查今日汇率，给我这笔的锁定汇率。", False),
    ("Use the exchange rate locked at the time of booking.", False),
    ("Use the booked FX rate, not today's market rate.", False),
    ("查现在的泰铢汇率。", True),
    ("比较这笔的锁定汇率和今日汇率。", True),
    ("Compare the booked exchange rate against today's market rate.", True),
])
def test_booked_fx_stays_private_unless_market_lookup_requested(text, public):
    assert llm._use_chat_web(text, {}, "navi", True) is public
    assert not llm._use_chat_web(text, {}, "navi", False)


def test_original_rate_and_continuation_use_local_records(owner, monkeypatch):
    question = "查一下这笔泰铢入账时锁定的汇率。"
    calls = _transport(monkeypatch, _response(ASTRA, INTENT), _response(ASTRA))
    _send(owner, web_search=True, message=question, cabin="ledger")
    assert len(calls) == 2 and all("tools" not in call for call in calls)
    assert "workspace" in json.loads(calls[-1]["messages"][-1]["content"])
    history = {"recent_turns": [{"user": question}]}
    assert not llm._use_chat_web("另一笔呢", history, "navi", True)
    assert llm._use_chat_web("今天的实时汇率呢？", history, "navi", True)
