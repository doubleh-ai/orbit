"""Exercise the actual UI defaults and inspect both private and public model inputs."""
import base64
import json

import pytest

from server import agent_brain, db, llm
from test_orbit_api import app, owner, register
from test_wave4_chat_multimodal import JPEG, _send, _sse, _upload


def planner(monkeypatch, *contexts):
    requests = []
    routing = iter(contexts)

    def complete(cfg, model, system, data, files, tokens, **kwargs):
        request = json.loads(data)
        web = kwargs["web_search"]
        requests.append((request, files, web))
        if "local_time" in request:
            assert not web and not files
            assert not {"history", "workspace", "page_context", "images"} & request.keys()
            context = next(routing)
            result = {"kind": "other", **({"context": context} if context else {})}
        elif request.get("reviewing_images"):
            assert not web and not {"workspace", "read_tools", "page_context"} & request.keys()
            result = {"reply": "已核对", "actions": [{"type": "create_task", "title": "From image"}],
                      "navigate_to": "trips", "open_ritual": "kickoff"}
        else:
            result = {"reply": "三个选项", "bullets": ["日历忙闲"], "citations": ["云盘", "邮件"]}
        return json.dumps(result), {"model": model, "prompt_tokens": 40, "completion_tokens": 10}

    monkeypatch.setenv("ORBIT_LLM_API_KEY", "fixture")
    monkeypatch.setattr(llm, "_chat_completion", complete)
    return requests


def send(client, message="", **kw):
    options = {"single_agent": True, "target": "navi", "web_search": True, **kw}
    return _send(client, message, **options)["messages"][-1]


@pytest.mark.parametrize("opening,online", [("你看看呢", True), ("", True), ("", False)])
def test_image_then_cross_cabin_followups_and_public_lookup(owner, monkeypatch, opening, online):
    calls = planner(monkeypatch, "conversation", "image", None)
    attachment = _upload(owner).json()
    first = send(owner, opening, reply_to_id=None, attachment_ids=[attachment["id"]], web_search=online)
    second = send(owner, "上面的这些都分别是干啥的？", reply_to_id=first["id"], cabin="life", web_search=online)
    question, files, web = calls[-1]
    assert not files and not web and calls[-2][0]["recent_images"] is True
    assert not {"workspace", "read_tools", "page_context"} & question.keys()
    prior, = question["history"]["recent_turns"]
    assert prior["images"]["count"] == 1 and prior["user"] == opening
    assert prior["replies"] == [{"seat": "navi", "text": "三个选项", "bullets": ["日历忙闲"],
                                  "citations": ["云盘", "邮件"]}]
    third = send(owner, "刚才不是给你发了一张图吗？", reply_to_id=second["id"], cabin="work", web_search=online)
    question, files, web = calls[-1]
    assert files == calls[0][1] and files and not web
    assert len(question["history"]["recent_turns"]) == 2
    assert not third["action"] and not third["meta"].get("ui_intents")
    assert not third["meta"].get("trip_archive_candidates") and not third["attachments"]
    assert attachment["id"] not in str(question)
    send(owner, "联网搜索杭州天气", reply_to_id=third["id"])
    query, files, web = calls[-1]
    assert web and not files and set(query) == {"language", "request", "seat"}
    assert not any(marker in str(query) for marker in ("云盘", "邮件", attachment["id"]))
    assert len(calls) == 7


def test_context_fallback_does_not_force_web_or_replay_files(owner, monkeypatch):
    calls = planner(monkeypatch, None, None, "conversation", None)
    first = send(owner, "给我推荐三款耳机", reply_to_id=None)
    send(owner, "第二个适合通勤吗？", reply_to_id=first["id"])
    question, files, web = calls[-1]
    assert not web and not files
    assert question["history"]["recent_turns"][0]["user"] == "给我推荐三款耳机"
    send(owner, "你提到的新闻选项是做什么的？")
    assert not calls[-1][2] and len(calls[-1][0]["history"]["recent_turns"]) == 2
    picture = send(owner, "示例", attachment_ids=[_upload(owner).json()["id"]])
    send(owner, "可以分别说明吗？", reply_to_id=picture["id"])
    assert not calls[-1][2] and not calls[-1][1]
    assert calls[-1][0]["history"]["recent_turns"][-1]["images"]["count"] == 1


@pytest.mark.parametrize("remove", ["purge", "expire", "missing"])
def test_review_retains_upload_order_and_does_not_substitute_another_image(owner, monkeypatch, remove):
    calls = planner(monkeypatch, "image", "image")
    first = _upload(owner).json()
    second = _upload(owner, "image/jpeg", JPEG, "photo.jpg").json()
    pinned = send(owner, "合成截图", attachment_ids=[first["id"], second["id"]])
    send(owner, "另一个标签页", attachment_ids=[_upload(owner).json()["id"]])
    with db.get_db() as conn:
        if remove == "missing":
            agent_brain.remove_chat_attachment(owner.get("/api/me").json()["user"]["id"], first["id"], "png")
        else:
            col = "created_at" if remove == "expire" else "purged_at"
            conn.execute(f"UPDATE chat_attachments SET {col}=1 WHERE id=?", (first["id"],))
    send(owner, "再仔细看这几张，右边写的什么？", reply_to_id=pinned["id"])
    question, files, web = calls[-1]
    assert not web and files == ["data:image/jpeg;base64," + base64.b64encode(JPEG).decode()]
    assert question["history"]["recent_turns"][-1]["images"]["inputs"] == [None, 1]
    assert "另一个标签页" not in str(question)
    with db.get_db() as conn:
        conn.execute("UPDATE chat_attachments SET purged_at=1 WHERE id=?", (second["id"],))
    send(owner, "What was the bottom option?", reply_to_id=pinned["id"])
    question, files, web = calls[-1]
    assert not web and not files
    assert question["history"]["recent_turns"][-1]["images"]["inputs"] == [None, None]
    assert "三个选项" in str(question)


def test_no_cross_account_draft_or_temporary_replay(owner, app, monkeypatch):
    other = register(app, "private-reader")
    try:
        calls = planner(monkeypatch, "image", "image")
        reply = send(owner, "对话隔离样例", attachment_ids=[_upload(owner).json()["id"]])
        send(owner, "重新看图", temporary=True)
        assert len(calls) == 1
        for client, anchor in ((owner, None), (other, reply["id"])):
            send(client, "图片的细节呢？", reply_to_id=anchor)
            question, files, web = calls[-1]
            assert not web and not files and not calls[-2][0].get("recent_images")
            assert not question["history"]["recent_turns"] and "对话隔离样例" not in str(question)
    finally:
        other.close()


@pytest.mark.parametrize("phase", ["intent", "answer"])
def test_recheck_image_project_across_cabins_before_model_and_save(owner, monkeypatch, phase):
    project = owner.post("/api/projects", {"name": "Image permission test"}).json()["id"]
    calls = planner(monkeypatch, "image")
    first = send(owner, "Ticket details", project_id=project, cabin="work",
                 attachment_ids=[_upload(owner).json()["id"]])
    complete = llm._chat_completion

    def revoke(*args, **kwargs):
        result = complete(*args, **kwargs)
        if ("local_time" in calls[-1][0]) == (phase == "intent"):
            with db.get_db() as conn:
                conn.execute("DELETE FROM projects WHERE id=?", (project,))
        return result

    monkeypatch.setattr(llm, "_chat_completion", revoke)
    response = owner.post("/api/chat/send", {
        "single_agent": True, "message": "What is shown at the bottom?", "reply_to_id": first["id"],
        "cabin": "life", "web_search": True,
    })
    assert response.status_code == 409
    assert len(calls) == (2 if phase == "intent" else 3)
    assert "已核对" not in str(owner.get("/api/state").json()["messages"])


def test_text_only_gateway_still_receives_known_details(owner, monkeypatch):
    calls = planner(monkeypatch, "image")
    first = send(owner, "看一下", attachment_ids=[_upload(owner).json()["id"]])
    monkeypatch.setenv("ORBIT_LLM_MODEL", "text-only")
    send(owner, "What did the original screenshot say?", reply_to_id=first["id"])
    request, files, web = calls[-1]
    assert not web and not files
    assert request["history"]["recent_turns"][-1]["images"]["inputs"] == [None]
    assert "日历忙闲" in str(request)


def test_old_gateway_list_reaches_stream_and_saved_body(owner, monkeypatch):
    calls = planner(monkeypatch, "conversation")
    first = send(owner, "上面几项", attachment_ids=[_upload(owner).json()["id"]])
    complete = llm._chat_completion
    items = ["日历忙闲用于找空档", "文件用于选择资料", "邮件用于看改签", "手动分享只处理单封邮件"]

    def partial(*args, **kwargs):
        result = complete(*args, **kwargs)
        if "local_time" in calls[-1][0]:
            return result
        prefix = "四个选项分别是"
        kwargs["on_delta"](prefix)
        return json.dumps({"reply": prefix, "bullets": items}), result[1]

    monkeypatch.setattr(llm, "_chat_completion", partial)
    events = _sse(owner.post("/api/chat/stream", {
        "single_agent": True, "web_search": True, "message": "分别解释一下", "reply_to_id": first["id"],
    }))
    message = events[-1]["messages"][-1]
    visible = "".join(event["text"] for event in events if event["type"] == "delta")
    saved = owner.get("/api/state").json()["messages"][-1]
    assert visible == message["content"]["zh"] == saved["content"]["zh"]
    assert all(visible.count(item) == 1 for item in items) and not saved["meta"]["bullets"]


@pytest.mark.parametrize("content,expected", [
    ("**日历忙闲**\n显示有无空档。", "**日历忙闲**\n显示有无空档。"),
    ('{"reply":"日历忙闲\n显示有无空档。","actions":null}', "日历忙闲\n显示有无空档。"),
    ('{"bullets":["仅看忙闲","选择文件"],"navigate_to":"work"}', "- 仅看忙闲\n- 选择文件"),
    ('{"read":{"tool":"tasks"}}', None), ('{"reply":"截断', None), ("", None), (None, None),
])
def test_read_only_image_answer_never_degrades_into_workspace_digest(owner, monkeypatch, content, expected):
    calls = planner(monkeypatch, "image", "image")
    first = send(owner, "你看看呢", attachment_ids=[_upload(owner).json()["id"]])
    complete = llm._chat_completion

    def vision(*args, **kwargs):
        result = complete(*args, **kwargs)
        if "local_time" in calls[-1][0]:
            return result
        assert calls[-1][0]["reviewing_images"] and calls[-1][1] == calls[0][1]
        if kwargs.get("on_delta"):
            kwargs["on_delta"]("未经验证的流式片段")
        return None if content is None else (content, result[1])

    monkeypatch.setattr(llm, "_chat_completion", vision)
    options = {"message": "上面的这些都分别是干啥的？", "reply_to_id": first["id"],
               "single_agent": True, "web_search": True, "cabin": "work"}
    sync = owner.post("/api/chat/send", options).json()["messages"][-1]
    events = _sse(owner.post("/api/chat/stream", options))
    streamed = events[-1]["messages"][-1]
    visible = "".join(event["text"] for event in events if event["type"] == "delta")
    assert visible == streamed["content"]["zh"] == sync["content"]["zh"]
    assert visible == (expected or "之前的图片收到了。这次没能核对完，请稍后重试。")
    assert not streamed["action"] and not streamed["meta"].get("ui_intents")
    assert len(calls) == 5


def test_new_questions_do_not_reuse_a_previous_screenshot(owner, monkeypatch):
    calls = planner(monkeypatch, None, None, "image")
    first = send(owner, "你看看呢", attachment_ids=[_upload(owner).json()["id"]])
    second = send(owner, "待评审是什么意思", reply_to_id=first["id"], cabin="work")
    assert calls[-2][0]["latest_turn_has_images"] is True
    assert not calls[-1][1] and not calls[-1][2] and "workspace" in calls[-1][0]
    third = send(owner, "里程碑可以修改吗？我没看到", reply_to_id=second["id"], cabin="work")
    assert calls[-2][0]["latest_turn_has_images"] is False
    assert not calls[-1][1] and not calls[-1][2] and "workspace" in calls[-1][0]
    send(owner, "回到之前那张截图，左边还有什么？", reply_to_id=third["id"])
    assert calls[-2][0]["recent_images"] and not calls[-2][0]["latest_turn_has_images"]
    assert calls[-1][1] == calls[0][1] and "workspace" not in calls[-1][0]


def test_long_lists_preserve_photo_through_two_replies(owner, monkeypatch):
    calls = planner(monkeypatch, "conversation", "image")
    first = send(owner, "看图", attachment_ids=[_upload(owner).json()["id"]])
    second = send(owner, "逐条说明", reply_to_id=first["id"])
    with db.get_db() as conn:
        conn.execute("UPDATE agent_messages SET content_zh=?,meta_json=? WHERE id IN (?,?)",
                     ("详" * 800, json.dumps({"bullets": ["要点" * 80] * 4, "citations": ["名称" * 80] * 5}),
                      first["id"], second["id"]))
    send(owner, "右下方还有什么？", reply_to_id=second["id"])
    question, files, web = calls[-1]
    assert not web and files == calls[0][1] and len(question["history"]["recent_turns"]) == 2
    assert agent_brain._json_size(question["history"]) <= 7200
