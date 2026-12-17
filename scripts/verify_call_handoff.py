"""Verify foreground call boundaries in a real, isolated Orbit build.

Run .venv/bin/python scripts/verify_call_handoff.py after building web/dist.
ORBIT_ACCEPTANCE_DIST selects a build. ORBIT_ACCEPTANCE_DIR keeps evidence.
No live audio, provider, external requests or publication. The local model saves
synthetic memories and prepares a preview. A second tab changes the last reply.
"""
from contextlib import closing
import json
import os
from pathlib import Path
import tempfile

from playwright.sync_api import expect, sync_playwright

from verify_history_sync import register
from verify_orbit_call import MOCKS, choose_call_draft
from verify_workspace_sync import ROOT, server


PROFILES = [
    (1440, 900, "zh", "light", "companion"),
    (390, 844, "zh", "dark", "minimal"),
    (1120, 860, "en", "dark", "minimal"),
    (430, 860, "en", "light", "companion"),
]

# Only the deliberately stalled availability request is synthetic. Its signal
# must actually abort. Finishing the deadline does not simulate a successful retry.
PROBE = """
localStorage.setItem('orbit.chat_web_search','0');
const fixture = window.fixture = {checks:0, cancelled:0, stall:false};
const originalFetch = window.fetch.bind(window);
window.fetch = (url, opts) => {
  if (String(url).endsWith('/api/orbit-call/config')) {
    fixture.checks++;
    if (fixture.stall) {
      fixture.stall=false;
      return new Promise((resolve,reject) => opts?.signal?.addEventListener('abort',()=>{
        fixture.cancelled++;
        reject(new DOMException('simulated stalled config', 'AbortError'));
      },{once:true}));
    }
  }
  return originalFetch(url,opts);
};
fixture.hide = hidden => {
  callMocks.hidden=hidden;
  document.dispatchEvent(new Event('visibilitychange'));
};
"""


def exercise(browser, origin, profile, case, folder, report):
    width, height, lang, theme, skin = profile
    phone = width < 500
    zh = lang == "zh"
    with closing(browser.new_context(
        viewport={"width": width, "height": height}, is_mobile=phone, has_touch=phone,
        reduced_motion="reduce", service_workers="block", locale=lang,
    )) as ctx:
        api = register(ctx, origin, f"call{width}{case}", lang)
        api("me/preferences", "PATCH", skin=skin, theme=theme)
        # about:blank has no mediaDevices before navigating to the isolated origin.
        ctx.add_init_script("if (location.origin === " + json.dumps(origin) + ") {" + MOCKS + PROBE + "}")
        ctx.set_default_timeout(5500)
        writes, errors = [], []

        def local(route):
            request = route.request
            url = request.url
            if not url.startswith(origin + "/"):
                errors.append("external request")
                return route.abort()
            path = url[len(origin):].split("?")[0]
            if request.method != "GET":
                if path.startswith(("/api/shared-skills", "/api/orbit-call", "/api/audio/")):
                    errors.append("unexpected write " + path)
                    return route.abort()
                if path == "/api/chat/stream":
                    writes.append(request.post_data_json.get("reply_to_id"))
            route.continue_()

        ctx.route("**/*", local)
        ctx.on("page", lambda p: p.on("pageerror", lambda err: errors.append(str(err))))

        def press(button):
            button.tap() if phone else button.click()

        def chat_page():
            p = ctx.new_page()
            p.goto(origin + ("/#work" if case == "removed" else "/#triage"), wait_until="domcontentloaded")
            if case == "removed":
                quick = p.locator(".proj-quick-add input")
                quick.fill("Task one")
                quick.press("Enter")
                press(p.locator(".work-task").filter(has_text="Task one").first)
                press(p.locator(".work-task-drawer").get_by_role("button", name="交给伙伴" if zh else "Ask about this task"))
                expect(p.locator(".chat-destination")).to_contain_text("Task one")
            else:
                press(p.locator(".perch-stage:visible").first)
            expect(p.locator(".dock-composer textarea")).to_be_editable()
            return p

        def save_memory(title):
            # Open a fresh tab on Today each time. A desktop receipt can move
            # its own tab to Settings, which legitimately changes reply scope.
            other = chat_page()
            other.locator(".dock-composer textarea").fill("记住：" + title + "：先核对车站，再从西侧门进入。")
            with other.expect_request("**/api/chat/stream") as request:
                press(other.locator(".dock-send-circle"))
            assert request.value.post_data_json["cabin"] == "triage"
            expect(other.locator(".dock-body .msg.agent").last).to_contain_text(title)
            expect(other.locator(".orbit-call-launch")).to_be_enabled()
            msg = api("state")["messages"][-1]
            assert msg["sender"] == "agent"
            other.close()
            return msg["id"]

        if case in ("text", "denied", "control"):
            old = save_memory("火车站取票指南")
        page = chat_page()
        launcher = page.locator(".orbit-call-launch:visible").first
        editor = page.locator(".dock-composer textarea")
        panel = page.locator("dialog.orbit-call")
        field = panel.locator("textarea")
        handoff = panel.locator(".orbit-call-editor .primary")
        start = panel.get_by_role("button", name="开始浏览器听写" if zh else "Start browser dictation")
        mute = panel.get_by_role("button", name="静音" if zh else "Mute", exact=True)
        retry = panel.locator(".orbit-call-retry")
        ev = page.evaluate

        def snap(step):
            if folder:
                page.screenshot(path=folder / (step + ".png"), animations="disabled")

        def layout():
            viewport = page.viewport_size
            for item in (panel, field, handoff):
                rect = item.bounding_box()
                assert rect and -1 <= rect["x"] and rect["x"] + rect["width"] <= viewport["width"] + 1
            assert panel.bounding_box()["height"] <= viewport["height"] + 1
            assert field.bounding_box()["width"] >= 140

        def open_call():
            expect(launcher).to_be_enabled()
            press(launcher)
            choose_call_draft(panel, press)
            expect(panel).to_be_visible()
            expect(start).to_be_visible()
            layout()
            assert ev("callMocks.recognitionStarts===0 && !callMocks.tracks.length")

        def start_listening():
            press(start)
            expect(mute).to_be_visible()

        try:
            if case in ("text", "denied", "control", "empty"):
                answers = page.locator(".dock-body .msg.agent")
                if case == "empty":
                    old = visible = None
                    assert not api("state")["messages"]
                    expect(answers).to_have_count(0)
                else:
                    expect(answers.last).to_contain_text("火车站取票指南")
                    visible = save_memory("机场换乘指南")
                    expect(answers.last).to_contain_text("机场换乘指南")
                expect(editor).to_have_value("")
                snap("current")
                message = "把上面这个加入到共享skill去，分享给大家"
                report.update(old=old, visible=visible)
                if case == "control":
                    editor.fill(message)
                else:
                    open_call()
                    if case == "empty":
                        field.fill(message)
                    if case in ("denied", "empty"):
                        # A new reply behind the panel must neither redirect a reference
                        # nor create one for someone who opened an empty conversation.
                        report["later"] = save_memory("下一次出行指南")
                        expect(answers.last).to_contain_text("下一次出行指南")
                    if case == "denied":
                        ev("callMocks.quiet=true")
                        press(start)
                        expect(panel).to_contain_text("麦克风不可用" if zh else "Microphone unavailable")
                    if case != "empty":
                        field.fill(message)
                    expect(field).to_have_value(message)
                    snap("call")
                    before = len(writes)
                    press(handoff)
                    expect(panel).to_be_hidden()
                    expect(editor).to_have_value(message)
                    assert len(writes) == before
                    report["focused"] = editor.evaluate("el => el === document.activeElement")
                    snap("handoff")
                with page.expect_request("**/api/chat/stream") as sent:
                    press(page.locator(".dock-send-circle"))
                report["reply"] = sent.value.post_data_json.get("reply_to_id", "omitted")
                if case == "empty":
                    # The API preserves a historical default for clients that omit the
                    # field entirely. Explicit null means there was no visible target.
                    expect(answers).to_have_count(2)
                    expect(answers.last).to_contain_text("还没有发布" if zh else "Nothing was published")
                    expect(page.locator(".shared-skill-dialog")).to_have_count(0)
                    snap("clarified")
                    assert report["reply"] is None, report
                else:
                    title = page.locator(".shared-skill-dialog input[required]").first
                    expect(title).to_be_visible()
                    report["preview"] = title.input_value()
                    snap("preview")
                    assert report["reply"] == visible and report["preview"] == "机场换乘指南", report
                assert report.get("focused", True), "Focus lost after moving to chat"
            elif case == "config":
                page.route(origin + "/api/orbit-call/config", lambda r: r.fulfill(
                    status=503, json={"detail": "must not be displayed"}), times=1)
                open_call()
                field.fill("keep this draft")
                expect(retry).to_be_visible()
                expect(panel).not_to_contain_text("must not be displayed")
                snap("503")
                ev("fixture.stall=true")
                press(retry)
                expect(retry).to_be_hidden()
                expect(retry).to_be_visible(timeout=11500)
                assert ev("fixture.cancelled") == 1
                expect(field).to_have_value("keep this draft")
                snap("timeout")
                with page.expect_response(origin + "/api/orbit-call/config") as result:
                    press(retry)
                assert result.value.ok
                expect(retry).to_be_hidden()
                expect(field).to_have_value("keep this draft")
                assert ev("fixture.checks===3 && !callMocks.recognitionStarts && !callMocks.tracks.length")
                snap("retried")
                page.keyboard.press("Escape")
                expect(panel).to_be_hidden()
                ev("fixture.stall=true")
                open_call()
                page.keyboard.press("Escape")
                expect(panel).to_be_hidden()
                report["cancelled"] = ev("fixture.cancelled")
                assert report["cancelled"] == 2 and not writes
            elif case == "keys":
                open_call()
                start_listening()
                field.fill("private text")
                for shortcut in ("Meta+k", "Control+k"):
                    field.press(shortcut)
                    expect(page.locator(".palette-in")).to_have_count(0)
                    expect(field).to_be_focused()
                    expect(field).to_have_value("private text")
                page.keyboard.press("Escape")
                expect(panel).to_be_hidden()
                expect(page.locator(".palette-in")).to_have_count(0)
                expect(editor).to_have_value("")
                assert ev("callMocks.recognitionAborts===1") and not writes
                snap("closed")
            elif case == "hide":
                open_call()
                start_listening()
                ev("() => {callMocks.recognizer.text('keep this',true);fixture.hide(true)}")
                ev("() => {callMocks.recognizer.text('discard this',true);fixture.hide(false)}")
                expect(panel).to_contain_text("麦克风已关闭" if zh else "Microphone off")
                expect(field).to_have_value("keep this")
                assert ev("callMocks.recognitionAborts===1 && callMocks.recognitionStarts===1")
                snap("background")
                start_listening()
                page.goto(origin + "/#schedule")
                expect(panel).to_be_hidden()
                assert ev("callMocks.recognitionAborts===2 && callMocks.recognitionStarts===2")
                assert not writes
            elif case == "removed":
                task_id = int(page.locator(".work-task").filter(has_text="Task one").first.get_attribute("data-task-id"))
                open_call()
                expect(panel.locator("header p")).to_contain_text("Task one")
                start_listening()
                field.fill("review task one details")
                assert api(f"tasks/{task_id}", "DELETE")["ok"]
                ev("window.dispatchEvent(new Event('focus'))")
                expect(panel.get_by_role("alert")).to_be_visible(timeout=8500)
                expect(field).to_have_value("review task one details")
                assert ev("callMocks.recognitionAborts===1")
                expect(mute).to_be_hidden()
                expect(start).to_be_hidden()
                expect(panel.get_by_role("button", name="填入聊天框" if zh else "Move to chat draft")).to_have_count(0)
                expect(panel.locator(".orbit-call-status")).to_have_count(0)
                snap("protected")
                copy = panel.get_by_role("button", name="复制文本" if zh else "Copy text")
                ev("Object.defineProperty(navigator,'clipboard',{configurable:true,value:{writeText:async()=>{throw Error()}}})")
                press(copy)
                expect(panel.locator(".orbit-call-editor [role=status]").last).to_contain_text("复制" if zh else "copy")
                assert field.evaluate("el=>el.selectionStart===0 && el.selectionEnd===el.value.length")
                ev("navigator.clipboard.writeText=async text=>fixture.copied=text")
                press(copy)
                assert ev("fixture.copied") == "review task one details"
                page.keyboard.press("Escape")
                expect(editor).to_have_value("")
                assert not writes
            elif case == "offline":
                open_call()
                start_listening()
                ev("callMocks.recognizer.text('keep this', true)")
                expect(field).to_have_value("keep this")
                ctx.set_offline(True)
                try:
                    expect(mute).to_be_hidden(timeout=2000)
                    assert ev("callMocks.recognitionAborts === 1")
                    ev("callMocks.recognizer.text('discard late text', true)")
                    expect(start).to_be_disabled()
                    expect(field).to_have_value("keep this")
                    expect(field).to_be_editable()
                    expect(handoff).to_be_enabled()
                    snap("offline")
                finally:
                    ctx.set_offline(False)
                expect(start).to_be_enabled(timeout=12000)
                assert ev("callMocks.recognitionStarts === 1")
                press(handoff)
                expect(editor).to_have_value("keep this")
                assert not writes
            elif case == "correction":
                open_call()
                field.fill("车费 1500 日元")
                change = panel.locator(".orbit-call-editor input")
                apply_change = panel.locator(".orbit-call-editor input + button")
                change.fill("改成 1300 日元")
                start_listening()
                expect(change).to_be_visible(timeout=1200)
                expect(change).to_have_value("改成 1300 日元")
                expect(handoff).to_be_disabled()
                field.fill("早餐 700 日元")
                expect(apply_change).to_be_disabled()
                expect(field).to_have_value("早餐 700 日元")
                snap("correction")
                press(panel.locator(".orbit-call-clear"))
                expect(field).to_have_value("早餐 700 日元")
                expect(handoff).to_be_enabled()
                press(handoff)
                expect(editor).to_have_value("早餐 700 日元")
                assert not writes
            elif case == "fold":
                open_call()
                start_listening()
                field.fill("text before fold")
                page.set_viewport_size({"width": 390, "height": 844})
                expect(page.locator(".app")).to_have_attribute("data-dock", "closed")
                expect(panel).to_be_visible()
                expect(field).to_have_value("text before fold")
                layout()
                snap("narrow")
                page.set_viewport_size({"width": width, "height": height})
                expect(page.locator(".app")).to_have_attribute("data-dock", "split")
                expect(field).to_have_value("text before fold")
                layout()
                snap("restored")
                press(handoff)
                expect(editor).to_have_value("text before fold")
                expect(editor).to_be_focused()
                assert ev("callMocks.recognitionAborts===1 && callMocks.recognitionStarts===1")
                assert not writes
            assert not errors, errors
        except Exception:
            snap("failure")
            raise


def main():
    dist = Path(os.getenv("ORBIT_ACCEPTANCE_DIST", ROOT / "web/dist"))
    output = os.getenv("ORBIT_ACCEPTANCE_DIR")
    failures = []
    with sync_playwright() as pw, closing(pw.chromium.launch(channel="chrome", headless=True, args=[
        "--disable-background-networking", "--disable-notifications",
        "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1",
    ])) as browser:
        # Keep independent accounts below the normal registration limit on each test server.
        groups = (("control", "text", "denied", "empty"), ("keys", "hide", "config", "fold", "correction", "offline", "removed"))
        for profile in PROFILES:
            width, _, lang, _, _ = profile
            for cases in groups:
                with tempfile.TemporaryDirectory() as tmp, server(dist, Path(tmp)) as origin:
                    for case in cases:
                        if case == "fold" and width < 500:
                            continue
                        tag = f"{width}-{lang}-{case}"
                        folder = Path(output) / tag if output else None
                        if folder:
                            folder.mkdir(exist_ok=True, parents=True)
                        report = {"case": tag}
                        try:
                            exercise(browser, origin, profile, case, folder, report)
                            report["ok"] = True
                        except Exception as exc:
                            report.update(ok=False, reason=str(exc).split("\n")[0][:180] or type(exc).__name__)
                            failures.append(tag)
                        print(json.dumps(report, ensure_ascii=False), flush=True)
    assert not failures, failures


if __name__ == "__main__":
    main()
