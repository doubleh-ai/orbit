"""Flight queries use synthetic itinerary data and an in-process gateway transport."""

import io
import json
import urllib.error
from datetime import UTC, datetime
from uuid import uuid4

import pytest

from server import app as app_mod, db, llm, ops
from test_chat_trip_progress import _flight
from test_v0171_coop_fixes import _setup


def _send(actor, text, **context):
    response = actor.post("/api/chat/send", {"message": text, "cabin": "work", **context})
    assert response.status_code == 200, response.text
    message = response.json()["messages"][-1]
    assert message["action"] is None
    return message


def _flight_gateway(monkeypatch, *, completed=True, cited=True, service_day="2031-04-10", unsupported=False, status="landed",
                    board=None):
    calls = []
    monkeypatch.setenv("ORBIT_LLM_API_KEY", "synthetic-key")
    monkeypatch.setenv("ORBIT_LLM_PROVIDER", "openai-compatible")

    class FlightClock(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2031, 4, 10, 9, tzinfo=UTC).astimezone(tz)

    monkeypatch.setattr(llm, "datetime", FlightClock)

    class Transport:
        def open(self, request, **kwargs):
            assert request.full_url.endswith("/responses")
            payload = json.loads(request.data)
            calls.append(payload)
            assert payload["tool_choice"] == "required"
            assert json.loads(payload["input"]) == {"flight_number": "MM578", "departure_date": "2031-04-10"}
            assert "separate search" in payload["instructions"]
            if unsupported:
                raise urllib.error.HTTPError(request.full_url, 404, "fixture unsupported", {}, None)
            source = "https://airport.example/arrivals/2031-04-10/MM578"
            result = {"flight_number": "MM578", "departure_date": service_day, "status": status,
                      "event_time": "2031-04-10T17:45:00+09:00", "source_url": source,
                      "citations": ["Invented | https://invented.example/"]}
            if board:
                source += "?Type=Arrival&gate=A%20B&gate=C&flag&utm_source=ai#flight"
                result.update(board=board, event_time=None, source_url=source, source_updated_at="2031-04-10T08:48:00Z")
            annotations = [{"type": "url_citation", "title": "Airport arrivals", "url": source}] if cited else []
            output = [{"type": "web_search_call", "status": "completed"}] if completed else []
            output.append({"type": "message", "content": [{"type": "output_text", "text": json.dumps(result),
                                                              "annotations": annotations}]})
            response = {"output": output, "usage": {"input_tokens": 21, "output_tokens": 15}}
            if payload.get("stream"):
                frames = [{"type": "response.web_search_call.searching"},
                          {"type": "response.output_text.delta", "delta": "unverified fragment"},
                          {"type": "response.completed", "response": response}]
                return io.BytesIO("".join(f"data: {json.dumps(frame)}\n\n" for frame in frames).encode())
            return io.BytesIO(json.dumps(response).encode())

    monkeypatch.setattr(ops, "build_llm_opener", lambda *_: Transport())
    return calls


def test_delayed_arrival_has_local_times_and_an_exact_persisted_source(tmp_path, monkeypatch):
    maya, _, _ = _setup(tmp_path, monkeypatch)

    def classify(*args, **kwargs):
        assert kwargs["web_search"] is False
        return json.dumps({"kind": "flight_status", "previous": False, "offline": False}), None

    monkeypatch.setattr(llm, "_chat_completion", classify)
    board = {"number": "MM 578", "airport": "NRT", "direction": "arrival",
             "scheduled": "2031-04-10T17:45+09:00", "revised": "2031-04-10T19:00+09:00"}
    calls = _flight_gateway(monkeypatch, status="delayed", board=board)
    req = uuid4().hex
    reply = _send(maya, "帮我看看 2031 年 4 月 10 日 MM578 是不是延误了？", request_id=req, single_agent=True)
    assert "预计抵达 19:00，比原定 17:45 晚 75 分钟" in reply["content"]["zh"]
    assert "更新 17:48 · 查询 18:00（NRT · UTC+09:00）" in reply["content"]["zh"]
    assert "Estimated arrival at 19:00" in reply["content"]["en"]
    assert "已落地" not in reply["content"]["zh"]
    with db.get_db() as conn:
        meta = json.loads(conn.execute("SELECT meta_json FROM agent_messages WHERE id=?", (reply["id"],)).fetchone()[0])
    assert meta["flight_board"] == reply["meta"]["flight_board"] == dict(board, number="MM578")
    assert meta["citations"] == ["Airport arrivals | https://airport.example/arrivals/2031-04-10/MM578"
                                 "?Type=Arrival&gate=A%20B&gate=C&flag#flight"]
    assert maya.get("/api/chat/requests/" + req).status_code == 200 and len(calls) == 1


def test_published_board_time_is_visible_but_never_an_actual_arrival(tmp_path, monkeypatch):
    maya, _, _ = _setup(tmp_path, monkeypatch)
    board = {"number": "MM578", "airport": "NRT", "direction": "arrival",
             "scheduled": "2031-04-10T18:45+09:00", "revised": None}
    _flight_gateway(monkeypatch, status="scheduled", board=board)
    reply = _send(maya, "查下 2031-04-10 MM578 航班动态")["content"]
    assert "计划抵达 18:45" in reply["zh"] and "已落地" not in reply["zh"]
    assert "Scheduled arrival at 18:45" in reply["en"] and "landed" not in reply["en"]


def test_departure_does_not_answer_whether_the_flight_has_landed(tmp_path, monkeypatch):
    maya, _, pid = _setup(tmp_path, monkeypatch)
    _flight(maya, pid, "mayademo", "MM578", "08:00", "12:00")
    _flight_gateway(monkeypatch, status="departed")
    reply = _send(maya, "MM578 到了吗？查下航班状态。", project_id=pid)["content"]
    assert "已起飞" in reply["zh"] and "尚未核实落地" in reply["zh"]
    assert "departed" in reply["en"] and "Landing has not been verified" in reply["en"]


def test_flight_followups_route_and_search_only_public_fields(tmp_path, monkeypatch):
    maya, _, pid = _setup(tmp_path, monkeypatch)
    _flight(maya, pid, "mayademo", "MM578", "08:00", "12:00")
    calls = _flight_gateway(monkeypatch)
    prompts = ("请核实 MM578 航班状态。PNR: AB123，乘客 Synthetic Mark，电话 18800001234。",
               "这么延后吗？我听说刚落地", "刷新一下我的航班时间，已经确认是延误了", "你自己查一下吧")
    for index, prompt in enumerate(prompts):
        message = _send(maya, prompt, **({"project_id": pid} if index == 0 else {}))
        assert message["speaker"] == "roam"
        zh = message["content"]["zh"]
        assert "已落地 2031-04-10 17:45+09:00" in zh and "Orbit 行程计划" in zh
        assert "2031-04-10 09:00+00:00" in zh and "公开状态可能滞后" in zh
        assert any("https://airport.example/" in citation for citation in message["meta"]["citations"])
        assert not any("invented" in citation for citation in message["meta"]["citations"])
    assert len(calls) == 4
    assert all(value not in str(calls) for value in ("Synthetic Mark", "AB123", "18800001234", "mayademo"))


@pytest.mark.parametrize("gateway_result", [{"completed": False}, {"cited": False},
                                             {"service_day": "2031-04-09"}, {"unsupported": True}])
def test_public_flight_claim_needs_completed_search_matching_date_and_tool_citation(tmp_path, monkeypatch, gateway_result):
    maya, _, _ = _setup(tmp_path, monkeypatch)
    calls = _flight_gateway(monkeypatch, **gateway_result)
    message = _send(maya, "查一下 2031-04-10 MM578 航班状态，听说刚落地")
    zh = message["content"]["zh"]
    assert "实际状态尚未核实" in zh and "用户提供的信息" in zh and "已落地" not in zh
    if gateway_result.get("completed") is False or gateway_result.get("unsupported"):
        assert "未能完成公开检索" in zh
        assert not message["meta"]["citations"]
    assert len(calls) == 1


def test_offline_flight_lookup_never_calls_gateway_and_preserves_plan(tmp_path, monkeypatch):
    maya, _, pid = _setup(tmp_path, monkeypatch)
    _flight(maya, pid, "mayademo", "MM578", "08:00", "12:00")
    calls = _flight_gateway(monkeypatch)
    for prompt, context in (("查一下 MM578 航班动态", {"web_search": False, "project_id": pid}),
                            ("这么延后吗？我听说刚落地", {}),
                            ("你自己查一下吧，别联网", {"web_search": True}),
                            ("刷新一下我的航班时间，不要联网", {"web_search": True})):
        message = _send(maya, prompt, **context)
        zh = message["content"]["zh"]
        assert "离线处理" in zh and "Orbit 行程计划" in zh and "实际状态尚未核实" in zh
    assert calls == []


def test_explicit_opt_out_survives_browser_default_until_explicit_reopen(tmp_path, monkeypatch):
    maya, _, _ = _setup(tmp_path, monkeypatch)
    calls = _flight_gateway(monkeypatch)
    for text in ("查 MM578 2031-04-10 航班状态，不要联网", "再查一下", "现在落地了吗？", "不可以联网查一下"):
        answer = _send(maya, text, web_search=True)
        assert "离线处理" in answer["content"]["zh"]
    assert not calls
    assert "已落地" in _send(maya, "现在可以联网了，再查一下", web_search=True)["content"]["zh"]
    assert len(calls) == 1
    assert "离线处理" in _send(maya, "联网查一下", web_search=False)["content"]["zh"]
    assert len(calls) == 1


def test_short_date_followups_replace_service_day_without_reusing_invalid_dates(tmp_path, monkeypatch):
    maya, _, pid = _setup(tmp_path, monkeypatch)
    _flight(maya, pid, "mayademo", "MM578", "08:00", "12:00")
    monkeypatch.setattr(app_mod, "_today", lambda *_: "2029-12-30")
    calls = []

    def lookup(_db, _uid, _agent, number, day, **_kwargs):
        calls.append((number, day.isoformat()))

    monkeypatch.setattr(llm, "try_live_flight_status", lookup)
    for text, expected in (("查 MM578 2031-04-10 航班状态", "2031-04-10"), ("4月11日", "2031-04-11"),
                           ("换成4月12日呢", "2031-04-12"), ("明天呢？", "2029-12-31"), ("那后天呢？", "2030-01-01")):
        answer = _send(maya, text, web_search=True)
        assert "MM578 " + expected in answer["content"]["zh"]
        assert calls[-1] == ("MM578", expected)
    assert "请提供" in _send(maya, "换成2月31日呢", web_search=True)["content"]["zh"]
    assert "请提供" in _send(maya, "再查一下", web_search=True)["content"]["zh"]
    assert len(calls) == 5


def _revoke_flight(pid, *, reassign=False):
    with db.get_db() as conn:
        if reassign:
            conn.execute("UPDATE trip_items SET travelers_json=? WHERE project_id=?", (json.dumps(["mayademo"]), pid))
        else:
            conn.execute("DELETE FROM project_members WHERE project_id=? AND user_id="
                         "(SELECT id FROM users WHERE username='jodemo')", (pid,))


@pytest.mark.parametrize("reassign", [False, True])
def test_work_chat_inferred_leg_keeps_trip_access_checks_on_history_replay_and_followup(tmp_path, monkeypatch, reassign):
    maya, jo, pid = _setup(tmp_path, monkeypatch)
    _flight(maya, pid, "jodemo", "MM578", "08:00", "12:00")
    calls = _flight_gateway(monkeypatch)
    payload = {"message": "查下 MM578 航班动态", "cabin": "work", "web_search": True, "request_id": uuid4().hex}
    result = jo.post("/api/chat/send", payload).json()
    first = result["messages"][-1]
    assert "Orbit 行程计划" in first["content"]["zh"]
    assert jo.get("/api/chat/requests/" + payload["request_id"]).status_code == 200
    second = _send(jo, "换成4月11日呢", web_search=False)
    assert "MM578 2031-04-11" in second["content"]["zh"]
    _revoke_flight(pid, reassign=reassign)
    for message in (first, second):
        assert jo.get(f"/api/chat/messages/{message['id']}").status_code == 403
    assert "MM578" not in str(jo.get("/api/state").json()["messages"])
    assert jo.get("/api/chat/requests/" + payload["request_id"]).status_code == 403
    assert jo.post("/api/chat/send", payload).status_code == 403
    assert jo.post("/api/chat/stream", payload).status_code == 403
    for question in ("再查一下", "明天呢？"):
        answer = _send(jo, question, web_search=True)
        assert "请重新提供航班号" in answer["content"]["zh"] and "MM578" not in str(answer)
    assert len(calls) == 1


def test_revoke_inferred_trip_during_public_lookup_blocks_commit(tmp_path, monkeypatch):
    maya, jo, pid = _setup(tmp_path, monkeypatch)
    _flight(maya, pid, "jodemo", "MM578", "08:00", "12:00")

    def revoke(*_args, **_kwargs):
        _revoke_flight(pid)

    monkeypatch.setattr(llm, "try_live_flight_status", revoke)
    request_id = uuid4().hex
    response = jo.post("/api/chat/send", {"message": "查下 MM578 航班动态", "cabin": "work", "request_id": request_id})
    assert response.status_code == 403 and "MM578" not in response.text
    assert jo.get("/api/chat/requests/" + request_id).json() == {"status": "missing"}
    with db.get_db() as conn:
        assert not conn.execute("SELECT 1 FROM agent_messages WHERE content_zh LIKE '%MM578%'").fetchone()


def test_stream_can_verify_completed_search_without_streaming_raw_model_text(tmp_path, monkeypatch):
    maya, _, pid = _setup(tmp_path, monkeypatch)
    _flight(maya, pid, "mayademo", "MM578", "08:00", "12:00")
    calls = _flight_gateway(monkeypatch)
    response = maya.post("/api/chat/stream", {"message": "MM578 航班状态", "project_id": pid})
    assert response.status_code == 200 and calls[0]["stream"]
    events = [json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: ")]
    text = "".join(event["text"] for event in events if event["type"] == "delta")
    assert "已落地 2031-04-10 17:45+09:00" in text and "unverified fragment" not in response.text


def test_stream_keeps_unverified_model_text_off_the_wire_and_reads_legacy_user_context(tmp_path, monkeypatch):
    maya, _, pid = _setup(tmp_path, monkeypatch)
    _flight(maya, pid, "mayademo", "MM578", "08:00", "12:00")
    with monkeypatch.context() as local_only:
        local_only.setattr(llm, "_live_config", lambda *_args, **_kwargs: None)
        message = _send(maya, "MM578 航班状态", project_id=pid)
        _send(maya, "这么延后吗？我听说刚落地", project_id=pid)
        _send(maya, "刷新一下我的航班时间，已经确认是延误了", project_id=pid)
    # Emulate turns persisted before flight-reference metadata was available.
    with db.get_db() as conn:
        conn.execute("UPDATE agent_messages SET meta_json='{}' WHERE id>=?", (message["id"] - 1,))
    calls = _flight_gateway(monkeypatch, completed=False)
    response = maya.post("/api/chat/stream", {"message": "你自己查一下吧", "cabin": "work"})
    assert response.status_code == 200
    events = [json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: ")]
    assert events[0]["seat"] == "roam"
    text = "".join(event["text"] for event in events if event["type"] == "delta")
    assert "MM578" in text and "实际状态尚未核实" in text and "17:45" not in text
    assert len(calls) == 1


def test_no_model_still_uses_compound_workspace_evidence(tmp_path, monkeypatch):
    maya, _, _ = _setup(tmp_path, monkeypatch)
    monkeypatch.setattr(llm, "_live_config", lambda *_args, **_kwargs: None)
    message = _send(maya, "请六席伙伴梳理今天的待确认、日程、任务、行程、习惯和需要核实的信息")
    zh = message["content"]["zh"]
    assert "工作区快照" in zh and "没有可引用的公开查证结果" in zh
    assert all(f"{name} ·" in zh for name in ("Navi", "Tempo", "Forge", "Roam", "Iggy", "Scout"))
    assert len(message["meta"]["citations"]) >= 4
