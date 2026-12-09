"""Tests for v0.7.2 live Web Search via OpenAI Responses API & fallback behavior."""

from __future__ import annotations

import io
import json
import urllib.error

import test_orbit_api as orbit_api

from server import llm, ops

app = orbit_api.app
owner = orbit_api.owner


def _sse_bytes(events: list[dict]) -> bytes:
    chunks = []
    for ev in events:
        chunks.append(f"event: {ev['type']}\n".encode())
        chunks.append(f"data: {json.dumps(ev, ensure_ascii=False)}\n\n".encode())
    return b"".join(chunks)


def _mock_gateway(monkeypatch, handler):
    calls: list[dict] = []
    monkeypatch.setenv("ORBIT_LLM_PROVIDER", "openai-compatible")
    monkeypatch.setenv("ORBIT_LLM_API_KEY", "fixture-web-search-key")
    monkeypatch.setenv("ORBIT_LLM_MODEL", "gpt-6.2-sol")
    monkeypatch.delenv("ORBIT_LLM_BASE_URL", raising=False)

    class Gateway:
        def open(self, request, *, timeout):
            payload = json.loads(request.data)
            calls.append({"url": request.full_url, "timeout": timeout, "payload": payload})
            return handler(request.full_url, payload)

    monkeypatch.setattr(ops, "build_llm_opener", lambda *_: Gateway())
    return calls


def test_should_use_web_search_heuristics():
    assert llm.should_use_web_search("12月14日札幌天气预报和MM578航班动态") is True
    assert llm.should_use_web_search("What is pending?") is False
    assert llm.should_use_web_search("你好") is False
    assert llm.should_use_web_search("帮我查一下新千岁风险？", slug="scout") is True
    assert llm.should_use_web_search("最新汇率是多少？") is True


def test_clean_citation_url_strips_tracking():
    cleaned = llm._clean_citation_url("https://www.jma.go.jp/bosai/forecast/?area=016000&utm_source=openai&utm_medium=web")
    assert cleaned == "https://www.jma.go.jp/bosai/forecast/?area=016000"


def test_responses_web_search_streams_stage_citations_and_usage(owner, monkeypatch):
    def handler(url, payload):
        assert url.endswith("/responses")
        assert payload["tools"] == [{"type": "web_search"}]
        assert "text" not in payload
        assert payload["stream"] is True
        body_json = json.dumps({
            "reply": "新千岁机场12月14日预计小雪，MM578目前计划正点起飞。",
            "reply_kind": "grounded_qa",
            "citations": ["JMA Forecast"],
            "actions": [],
        }, ensure_ascii=False)
        part1 = body_json[:30]
        part2 = body_json[30:]
        events = [
            {"type": "response.web_search_call.in_progress"},
            {"type": "response.web_search_call.searching"},
            {"type": "response.output_text.delta", "delta": part1},
            {"type": "response.output_text.delta", "delta": part2},
            {
                "type": "response.completed",
                "response": {
                    "usage": {"input_tokens": 210, "output_tokens": 55},
                    "output": [
                        {
                            "type": "message",
                            "content": [
                                {
                                    "type": "output_text",
                                    "text": body_json,
                                    "annotations": [
                                        {
                                            "type": "url_citation",
                                            "title": "Japan Meteorological Agency",
                                            "url": "https://www.jma.go.jp/bosai/forecast/?utm_source=openai",
                                        }
                                    ],
                                }
                            ],
                        }
                    ],
                },
            },
        ]
        return io.BytesIO(_sse_bytes(events))

    calls = _mock_gateway(monkeypatch, handler)
    resp = owner.post("/api/chat/stream", {"message": "查一下12月14日新千岁天气和MM578航班动态", "web_search": True})
    assert resp.status_code == 200
    frames = [json.loads(line[6:]) for line in resp.text.splitlines() if line.startswith("data: ")]
    types = [f["type"] for f in frames]
    assert "web_searching" in types
    assert "delta" in types
    assert "done" in types
    done = next(f for f in frames if f["type"] == "done")
    reply = done["messages"][-1]
    assert "新千岁机场12月14日" in reply["content"]["zh"]
    citations = reply["meta"]["citations"]
    assert any("https://www.jma.go.jp/bosai/forecast/" in c and "utm_source" not in c for c in citations)
    assert len(calls) == 1


def test_responses_plain_prose_fallback_works_without_json(owner, monkeypatch):
    def handler(url, payload):
        assert url.endswith("/responses")
        assert payload.get("stream") is not True
        prose = "日本气象厅预报显示12月14日札幌新千岁有阵雪，建议提前出发。"
        return io.BytesIO(json.dumps({
            "usage": {"input_tokens": 120, "output_tokens": 35},
            "output": [{"type": "message", "content": [{"type": "output_text", "text": prose, "annotations": []}]}],
        }, ensure_ascii=False).encode())

    _mock_gateway(monkeypatch, handler)
    resp = owner.post("/api/chat/send", {"message": "明天札幌会下大雪吗？", "web_search": True})
    assert resp.status_code == 200
    data = resp.json()
    assert data["engine"]["mode"] == "live_gateway"
    assert "阵雪" in data["messages"][-1]["content"]["zh"]


def test_responses_404_falls_back_to_chat_completions(owner, monkeypatch):
    def handler(url, payload):
        if url.endswith("/responses"):
            raise urllib.error.HTTPError(url, 404, "Not Found", {}, io.BytesIO(b"not found"))
        assert url.endswith("/chat/completions")
        return io.BytesIO(json.dumps({
            "choices": [{"message": {"content": json.dumps({"reply": "Fallback answer from chat completions.", "actions": []})}}],
            "usage": {"prompt_tokens": 80, "completion_tokens": 20},
        }).encode())

    calls = _mock_gateway(monkeypatch, handler)
    resp = owner.post("/api/chat/send", {"message": "最新汇率是多少？", "web_search": True})
    assert resp.status_code == 200
    data = resp.json()
    assert data["messages"][-1]["content"]["en"] == "Fallback answer from chat completions."
    assert len(calls) == 2
    assert calls[0]["url"].endswith("/responses")
    assert calls[1]["url"].endswith("/chat/completions")
