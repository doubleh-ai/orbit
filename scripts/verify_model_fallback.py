"""Check per-reply model notices in Chrome using synthetic SSE and a throwaway database.

Run .venv/bin/python scripts/verify_model_fallback.py after building web/dist.
ORBIT_ACCEPTANCE_DIST selects a build. ORBIT_ACCEPTANCE_DIR keeps screenshots.
"""
from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import tempfile

from playwright.sync_api import expect, sync_playwright

from ui_viewport_gate import GEOMETRIC_AUDIT_JS
from verify_chat_reading import STREAM
from verify_history_sync import register
from verify_work_actions import STYLES, VIEWS, capture
from verify_workspace_sync import ROOT, server


PRIMARY = {"mode": "live_gateway", "provider": "demo", "label": {"zh": "模型在线", "en": "Model online"},
           "model": "demo-primary", "model_source": "reported", "reason": ""}
BACKUP = {**PRIMARY, "requested_model": "demo-backup", "model": "demo-backup-2026", "reason": "fallback_model"}
UNVERIFIED = {**BACKUP, "model_source": "requested", "model": BACKUP["requested_model"]}
LOCAL = {"mode": "gateway_error", "provider": "demo", "label": {"zh": "连接异常", "en": "Gateway issue"},
         "reason": "timeout"}


def exercise(ctx, base, db, width, lang, theme, skin):
    label = f"fallback-{width}-{lang}-{theme}-{skin}"
    zh = lang == "zh"
    api = register(ctx, base, f"demo{width}", lang)
    api("me/preferences", "PATCH", theme=theme, skin=skin)
    uid = api("state")["user"]["id"]
    errors = []

    def fixture(question, answer, engine, direct=False):
        target, mode = ("forge", "direct") if direct else ("navi", "router")
        meta = {"direct_target": target} if direct else {"single_agent": True}
        with db:
            for role, content in (("user", question), ("agent", answer)):
                data = {**meta, "engine": engine} if role == "agent" else meta
                db.execute("""INSERT INTO agent_messages
                    (user_id,mode,sender_kind,speaker_slug,content_zh,content_en,meta_json,created_at)
                    VALUES(?,?,?,?,?,?,?,unixepoch())""",
                    (uid, mode, role, target, content, content, json.dumps(data)))
        return api("state")["messages"][-2:]

    def local(route):
        url = route.request.url
        if not url.startswith(base + "/") or "/api/chat/stream" in url:
            errors.append("Unexpected network request")
            return route.abort()
        if url.startswith(base + "/api/state"):
            response = route.fetch()
            state = response.json()
            state["llm_gateway"] = PRIMARY
            return route.fulfill(response=response, json=state)
        route.continue_()

    def press(control):
        control.tap() if width < 500 else control.click()

    def message(mid):
        return page.locator(f'.dock-body .msg.agent[data-message-id="{mid}"]')

    def send(question, answer, engine):
        composer.fill(question)
        press(page.locator(".dock-send-circle"))
        expect(page.locator(".dock-stop-btn")).to_be_visible()
        page.evaluate("text => emit({type:'delta', seat:'navi', text})", answer)
        messages = fixture(question, answer, engine)
        page.evaluate("packet => emit(packet)", {"type": "done", "messages": messages,
                                                "action_results": [], "engine": engine})
        expect(page.locator(".dock-stop-btn")).to_be_hidden()
        reply = message(messages[-1]["id"])
        expect(reply.locator(".msg-prose")).to_have_text(answer)
        return reply

    def snap(reply, step):
        note = reply.locator(".chat-fallback")
        note.evaluate("el => el.scrollIntoView({block:'center',behavior:'instant'})")
        expect(note).to_be_in_viewport(ratio=.98)
        box = note.bounding_box()
        assert box and box["width"] >= 140 and -1 <= box["x"] <= width - box["width"] + 1
        assert note.evaluate("""el => {
            const area = el.closest('.dock-body').getBoundingClientRect();
            const box = el.getBoundingClientRect();
            return box.left >= area.left - 1 && box.right <= area.right + 1 &&
              box.top >= area.top - 1 && box.bottom <= area.bottom + 1 && el.scrollWidth <= el.clientWidth + 1;
        }"""), step
        metrics = page.evaluate(GEOMETRIC_AUDIT_JS)
        for key in ("docOverflowPx", "viewportClip", "cardClip", "crushedText", "wrappedPills",
                    "misalignedSelects", "dockOverlap"):
            assert not metrics[key], (step, key, metrics[key])
        capture(page, label, step)

    historical = "demo-archive-" + "x" * 60
    archive = fixture("备份放在哪？" if zh else "Where should the backup go?",
                      "留在本机。" if zh else "Keep it on this device.",
                      {**BACKUP, "model": historical}, direct=True)
    ctx.route("**/*", local)
    page = ctx.new_page()
    page.add_init_script(STREAM)
    page.set_default_timeout(8000)
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.on("console", lambda msg: errors.append(msg.text) if msg.type == "error" else None)
    page.on("response", lambda r: errors.append((r.status, r.url)) if r.status >= 400 else None)
    page.goto(base + "/#triage")
    launcher = page.locator(".perch-stage:visible").first
    press(launcher)
    expect(page.locator("html")).to_have_attribute("data-skin", skin)
    assert page.evaluate("document.documentElement.classList.contains('dark')") == (theme == "dark")
    composer = page.locator(".dock-composer textarea")
    answer = "先核对时间和地点，再确认交接人。" if zh else "Check the time and location, then confirm who will take over."
    backup = send("交接前要确认什么？" if zh else "What should I check before handover?", answer, BACKUP)
    note = backup.locator(".chat-fallback")
    expect(note).to_contain_text("主模型不可用" if zh else "Primary unavailable")
    expect(note).to_contain_text(BACKUP["model"])
    expect(note).not_to_contain_text("本地引擎" if zh else "local planner")
    expect(page.locator(".conversation-local,dialog[open]")).to_have_count(0)
    snap(backup, "live")
    press(backup.locator(".answer-copy"))
    assert page.evaluate("window.copied") == answer

    normal = send("还需要什么？" if zh else "Anything else?", "留一份副本。" if zh else "Keep a copy.", PRIMARY)
    expect(normal.locator(".chat-fallback")).to_have_count(0)
    expect(note).to_contain_text(BACKUP["model"])
    draft = send("谁来复核？" if zh else "Who should review it?", "请交接双方复核。" if zh else
                 "Ask both parties to review it.", UNVERIFIED)
    expect(draft.locator(".chat-fallback")).to_contain_text("实际型号未核实" if zh else "Actual model unverified")
    expect(draft.locator(".chat-fallback")).to_contain_text(UNVERIFIED["model"])
    snap(draft, "unverified")
    local_reply = send("整理成清单。" if zh else "Make a checklist.", "确认时间、地点和交接人。" if zh else
                       "Confirm the time, location and contact.", LOCAL)
    expect(local_reply.locator(".chat-fallback")).to_contain_text("本地引擎" if zh else "local planner")
    expect(local_reply.locator(".chat-fallback")).to_contain_text("超时" if zh else "timed out")

    page.reload()
    press(launcher)
    expect(note).to_contain_text(BACKUP["model"])
    expect(normal.locator(".chat-fallback")).to_have_count(0)
    expect(page.locator(".dock-body .chat-fallback")).to_have_count(3)
    expect(page.locator(".conversation-local")).to_have_count(0)
    snap(backup, "reloaded")
    press(page.locator(".conversation-choice"))
    press(page.locator(".conversation-archive summary"))
    press(page.locator(".conversation-archive button"))
    past = message(archive[-1]["id"])
    expect(past.locator(".chat-fallback")).to_contain_text(historical)
    expect(composer).to_have_count(0)
    expect(backup).to_have_count(0)
    snap(past, "archive")
    press(page.locator(".conversation-choice"))
    press(page.locator("#conversation-picker button").first)
    expect(composer).to_be_editable()
    expect(past).to_have_count(0)
    expect(note).to_contain_text(BACKUP["model"])
    assert not errors, errors
    print(label, "reported model, recovery, unverified model, local fallback, reload and archive OK", flush=True)


if __name__ == "__main__":
    dist = Path(os.getenv("ORBIT_ACCEPTANCE_DIST", ROOT / "web/dist"))
    with sync_playwright() as pw, closing(pw.chromium.launch(channel="chrome", args=[
        "--disable-background-networking", "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1",
    ])) as browser:
        for lang, theme, skin in STYLES:
            with tempfile.TemporaryDirectory() as tmp, server(dist, Path(tmp)) as base, closing(
                sqlite3.connect(Path(tmp) / "db/orbit.db")
            ) as db:
                for width, height in VIEWS:
                    with closing(browser.new_context(
                        viewport={"width": width, "height": height}, is_mobile=width < 500,
                        has_touch=width < 500, locale="zh-CN" if lang == "zh" else "en-US",
                        service_workers="block", reduced_motion="reduce",
                    )) as ctx:
                        exercise(ctx, base, db, width, lang, theme, skin)
