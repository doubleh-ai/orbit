"""Exercise mixed attachment, dictation and call drafts in a disposable Orbit.

Use ORBIT_ACCEPTANCE_DIST for a test bundle and ORBIT_ACCEPTANCE_DIR for evidence.
Uploads, microphone, speech and chat responses are entirely synthetic.
"""
from contextlib import closing
import base64
import json
import os
from pathlib import Path
import tempfile
from urllib.parse import unquote, urlsplit

from playwright.sync_api import expect, sync_playwright

from verify_assistant_tools import PNG, choose_files, close_tools, open_tools
from verify_dictation_lifecycle import MOCK
from verify_history_sync import register
from verify_orbit_call import choose_call_draft
from verify_workspace_sync import ROOT, server


def pdf(name):
    return {"name": name + ".pdf", "mimeType": "application/pdf", "buffer": b"%PDF-1.4\n" + name.encode()}


def exercise(ctx, origin, width, case, output):
    uploads, sends, blocked, errors, held, images = [], [], [], [], [], []
    page = ctx.new_page()
    page.set_default_timeout(3500)
    page.add_init_script(MOCK)
    page.on("pageerror", lambda e: errors.append(str(e)))

    def intercept(route):
        req = route.request
        path = urlsplit(req.url).path
        if req.url.startswith(origin + "/"):
            if path == "/api/chat/attachments" and req.method == "PUT":
                meta = json.loads(unquote(req.headers["x-orbit-upload-meta"]))
                uploads.append((meta["filename"], req.headers["x-orbit-upload-id"]))
                if case == "images":
                    images.append((meta["mime_type"], req.post_data_buffer))
                if case == "auto-retry" and len(uploads) == 1:
                    return route.fulfill(status=503, headers={"Retry-After": "1"}, json={"detail": "temporary"})
                if case == "retry" and len(uploads) == 1:
                    return route.fulfill(status=422, json={"detail": "fixture error"})
                file_id = f"{len(uploads):032x}"
                result = dict(meta, id=file_id, url=f"{path}/{file_id}",
                              width=0, height=0, byte_size=len(req.post_data_buffer))
                if case in ("concurrent", "temporary", "reload") and len(uploads) == 1:
                    held.append((route, result))
                    return
                return route.fulfill(json=result)
            if case == "images" and path.startswith("/api/chat/attachments/") and req.method == "GET":
                mime, data = images[int(path.rsplit("/", 1)[1], 16) - 1]
                return route.fulfill(content_type=mime, body=data)
            if path == "/api/chat/stream":
                sends.append(req.post_data_json)
                if case == "retry" and len(sends) == 1:
                    return route.fulfill(status=503, json={"detail": "fixture"})
                packet = dict(type="done", messages=[], action_results=[],
                              engine={"mode": "local_planner", "label": {"en": "Demo", "zh": "演示"}})
                if case == "busy-paste" and len(sends) == 1:
                    held.append((route, packet))
                    return
                return route.fulfill(content_type="text/event-stream", body="data: " + json.dumps(packet) + "\n\n")
            if path.startswith("/api/chat/requests/") and req.method == "GET":
                return route.fulfill(json={"status": "missing"})
            if req.method == "GET" and not path.startswith("/api/audio"):
                return route.continue_()
        blocked.append((req.method, path))
        route.abort()

    ctx.route("**/*", intercept)
    mobile = width == 390
    area = page.locator(".dock-composer")
    field = area.locator("textarea")
    send = area.locator(".dock-send-circle")
    count = area.locator(".dock-attachments > li[data-state=done]")

    def press(btn):
        btn.tap() if mobile else btn.click()

    def capture(name):
        if output:
            page.screenshot(path=output / f"{width}-{case}-{name}.png", animations="disabled")

    def begin():
        press(area.locator(".dock-mic-btn"))
        page.evaluate("fixtureMic.grant()")
        expect(area.locator(".voice-rec-stop")).to_be_visible()

    def finish():
        press(area.locator(".voice-rec-stop"))
        for _ in range(80):
            if page.evaluate("fixtureMic.replies.length === 1"):
                return
            page.wait_for_timeout(20)
        raise AssertionError("No dictation request")

    def switch():
        press(page.locator(".conversation-choice"))
        press(page.locator("#conversation-picker [aria-pressed]"))

    def release():
        route, result = held.pop()
        route.fulfill(json=result)

    def submit(text, upload_numbers, *, temporary=False):
        ids = [f"{n:032x}" for n in upload_numbers]
        size = len(sends)
        press(send)
        if temporary:
            expect(field).to_have_value("")
        else:
            expect(send).to_be_hidden()
        page.wait_for_timeout(120)
        assert len(sends) == size + 1, sends
        sent = sends[-1]
        assert sent["message"] == text and sent.get("attachment_ids", []) == ids, sent
        assert bool(sent.get("temporary")) == temporary
        if temporary:
            assert not sent["web_search"] and "attachment_ids" not in sent and "page_context" not in sent

    try:
        page.goto(origin + "/#triage", wait_until="domcontentloaded")
        press(page.locator(".perch-stage:visible").first)
        expect(area.locator(".dock-mic-btn")).to_be_enabled()
        field.fill("typed")
        if case == "busy-paste":
            with page.expect_request("**/api/chat/stream"):
                press(send)
            expect(field).to_have_value("")
            field.fill("next")
            cancelled = field.evaluate("""el => {
              const data = new DataTransfer();
              data.setData("text/plain", "caption");
              data.items.add(new File(["%PDF-1.4"], "busy.pdf", {type:"application/pdf"}));
              const event = new ClipboardEvent("paste", {clipboardData:data, bubbles:true, cancelable:true});
              el.dispatchEvent(event);
              return event.defaultPrevented;
            }""")
            assert cancelled, "The browser would paste a caption without its file"
            expect(field).to_have_value("next")
            expect(page.get_by_text("本次粘贴未加入草稿" if mobile else "Nothing was pasted.").first).to_be_visible()
            if mobile:
                for draft, label in [("next", "blocked"), ("next\n" * 5, "multiline")]:
                    field.fill(draft)
                    page.wait_for_function("""() => {
                        const toast = document.querySelector('.toast');
                        const composer = document.querySelector('form.dock-composer');
                        return toast && composer && toast.getBoundingClientRect().bottom <= composer.getBoundingClientRect().top;
                    }""", timeout=1200)
                    capture(label)
                field.fill("next")
            else:
                capture("blocked")
            route, packet = held.pop()
            route.fulfill(content_type="text/event-stream", body="data: " + json.dumps(packet) + "\n\n")
            expect(send).to_be_enabled()
            assert not uploads and len(sends) == 1
            submit("next", [])
        elif case in ("overlay-record", "overlay-reply"):
            begin()
            if case == "overlay-reply":
                finish()
            review = open_tools(page).get_by_role("button", name="核对后收录" if mobile else "Review and file")
            expect(review).to_be_disabled()
            close_tools(page)
            today = page.locator(".today-heading-actions button").first
            if mobile:
                # The chat occupies the phone viewport. Exercise the same
                # overlay trigger without accessing the actual clipboard.
                today.evaluate("button => button.click()")
            else:
                press(today)
            editor = page.locator(".input-capture textarea")
            expect(editor).to_have_value("typed")
            expect(area.locator(".voice-rec-bar")).to_have_count(0)
            assert not page.evaluate("fixtureMic.stats().live")
            editor.fill("edited in import")
            page.evaluate("fixtureMic.reply()")
            expect(editor).to_have_value("edited in import")
            capture("import")
            press(page.locator(".scrim .icon-btn").first)
            expect(editor).to_be_hidden()
            expect(field).to_have_value("edited in import")
            assert not sends and not uploads
        elif case in ("record", "transcribing"):
            begin()
            if case == "transcribing":
                finish()
            choose_files(page, pdf("a"))
            expect(count).to_have_count(1)
            capture("before-enter")
            field.press("Enter")
            page.wait_for_timeout(100)
            assert not sends and area.locator(".voice-rec-bar").is_visible(), (sends, page.evaluate("fixtureMic.stats()"))
            if case == "record":
                finish()
            page.evaluate("fixtureMic.reply()")
            expect(field).to_have_value("typed QA812")
            submit("typed QA812", [1])
        elif case in ("concurrent", "reload"):
            with page.expect_request("**/api/chat/attachments"):
                choose_files(page, pdf("first"))
            expect(send).to_be_disabled()
            field.evaluate("""el => {
              const d = new DataTransfer();
              d.items.add(new File(["%PDF-1.4 second"], "second.pdf", {type:"application/pdf"}));
              el.dispatchEvent(new ClipboardEvent("paste", {clipboardData:d, bubbles:true, cancelable:true}));
            }""")
            field.press("Enter")
            assert not sends
            if case == "reload":
                # A stalled first upload must not prevent the second file from being saved locally.
                expect(area.locator(".dock-upload-job")).to_have_count(2, timeout=1500)
                expect(area.locator(".chat-destination [role=status]")).to_have_text(
                    "已自动暂存到本机" if mobile else "Autosaved on device")
                capture("queued")
                page.reload(wait_until="domcontentloaded")
                held.pop()[0].abort()
                if not area.is_visible():
                    press(page.locator(".perch-stage:visible").first)
                expect(area.locator(".dock-upload-job")).to_have_count(2)
                expect(send).to_be_disabled()
                assert len(uploads) == 1
                for n in ("first", "second"):
                    press(area.locator(f'.dock-upload-job[data-state=queued][aria-label*="{n}.pdf"] .upload-job-action'))
                expect(count).to_have_count(2)
                assert uploads[0] == uploads[1]
                submit("typed", [2, 3])
            else:
                release()
                expect(count).to_have_count(2, timeout=1500)
                submit("typed", [1, 2])
        elif case == "temporary":
            with page.expect_request("**/api/chat/attachments"):
                choose_files(page, pdf("private"))
            switch()
            expect(field).to_have_value("")
            field.fill("secret")
            release()
            expect(area.locator(".dock-attach-btn,.dock-mic-btn,.orbit-call-launch")).to_have_count(0)
            expect(count).to_have_count(0)
            submit("secret", [], temporary=True)
            switch()
            expect(field).to_have_value("typed")
            expect(count).to_have_count(1)
            begin()
            finish()
            switch()
            page.evaluate("fixtureMic.reply()")
            expect(field).to_have_value("")
            switch()
            expect(field).to_have_value("typed")
            submit("typed", [1])
        elif case == "long":
            choose_files(page, pdf("long"))
            expect(count).to_have_count(1)
            field.fill("a"*1998)
            begin()
            finish()
            page.evaluate("fixtureMic.reply()")
            expect(field).to_have_value("a"*1998 + " QA812")
            expect(send).to_be_disabled()
            field.press("Enter")
            field.fill("")
            page.keyboard.insert_text("x"*2020)
            capture("pasted")
            field.press("Enter")
            page.wait_for_timeout(120)
            assert not sends and len(field.input_value()) == 2020, (len(sends), len(field.input_value()))
            field.fill("shortened")
            submit("shortened", [1])
        elif case == "auto-retry":
            choose_files(page, {"name": "automatic.png", "mimeType": "image/png", "buffer": PNG})
            tile = area.locator(".dock-upload-job[data-state=retrying]")
            expect(tile.locator(".upload-ring[data-moving] .upload-ring-value")).to_be_visible()
            expect(tile.locator(".upload-job-x")).to_be_enabled()
            capture("automatic")
            expect(count).to_have_count(1)
            assert len(uploads) == 2 and uploads[0] == uploads[1], uploads
            assert not sends
            submit("typed", [2])
        elif case == "retry":
            choose_files(page, pdf("retry"))
            retry = area.locator(".dock-upload-job[data-state=failed] .upload-job-action")
            expect(retry).to_be_enabled()
            assert retry.locator("path.upload-ring-value").evaluate("""el => {
              const style = getComputedStyle(el);
              return style.strokeDasharray === "none" && style.getPropertyValue("--danger").trim() &&
                style.getPropertyValue("--ring-ink").trim() === style.getPropertyValue("--danger").trim();
            }"""), "Failed file needs a continuous red outline"
            capture("failed")
            expect(send).to_be_disabled()
            begin()
            finish()
            page.evaluate("fixtureMic.reply()")
            expect(field).to_have_value("typed QA812")
            field.press("Enter")
            assert not sends
            press(retry)
            expect(count).to_have_count(1)
            assert len(uploads) == 2 and uploads[0] == uploads[1], uploads
            with page.expect_response("**/api/chat/requests/*"):
                press(send)
            expect(field).to_have_value("typed QA812")
            expect(send).to_be_enabled()
            assert len(sends) == 1
            submit("typed QA812", [2])
            assert sends[0] == sends[1], sends
        elif case == "images":
            gif = base64.b64decode("R0lGODlhAQABAIAAAAAAAP///ywAAAAAAQABAAACAUwAOw==")
            choose_files(page, [{"name": "note.png", "mimeType": "image/png", "buffer": PNG},
                                {"name": "convert.gif", "mimeType": "image/gif", "buffer": gif}, pdf("ticket")])
            expect(count).to_have_count(3)
            # Concurrent conversions can post in either order. Verify each payload
            # against its own receipt, then check the outgoing selection order.
            order = [name for name, _ in uploads]
            assert sorted(order[:2]) == ["convert.jpg", "note.png"] and order[2:] == ["ticket.pdf"], order
            png, jpeg = order.index("note.png"), order.index("convert.jpg")
            assert images[png] == ("image/png", PNG)
            assert images[jpeg][0] == "image/jpeg" and images[jpeg][1].startswith(b"\xff\xd8")
            assert images[2] == ("application/pdf", pdf("ticket")["buffer"])
            thumbs = count.locator("img")
            expect(thumbs).to_have_count(2)
            for thumb in thumbs.all():
                expect(thumb).to_have_js_property("naturalWidth", 1)
            begin()
            finish()
            page.evaluate("fixtureMic.reply()")
            expect(field).to_have_value("typed QA812")
            capture("mixed")
            submit("typed QA812", [png + 1, jpeg + 1, 3])
        elif case == "call":
            choose_files(page, pdf("call"))
            expect(count).to_have_count(1)
            press(open_tools(page).locator(".orbit-call-launch"))
            call = page.locator(".orbit-call[open]")
            choose_call_draft(call, press)
            press(call.locator(".orbit-call-privacy button:not(.primary)"))
            page.evaluate("""() => {
              let rec=fixtureMic.fallback;rec.onstart();
              rec.onresult({resultIndex:0,results:[Object.assign([{transcript:"Kyoto"}],{isFinal:true})]});
            }""")
            expect(call.locator("textarea")).to_have_value("Kyoto")
            transfer = call.locator(".orbit-call-editor button.primary")
            capture("handoff")
            press(transfer)
            expect(field).to_have_value("typed\nKyoto")
            begin()
            finish()
            page.evaluate("fixtureMic.reply()")
            expect(field).to_have_value("typed\nKyoto QA812")
            assert not sends
            submit("typed\nKyoto QA812", [1])
        assert not (blocked or errors or held), (blocked, errors)
        assert not page.evaluate("fixtureMic.stats().live")
        print("PASS", width, case)
    except Exception:
        capture("failure")
        raise
    finally:
        if output:
            (output / f"{width}-{case}.json").write_text(json.dumps({
                "uploads": uploads, "sends": sends, "blocked": blocked, "errors": errors,
            }, ensure_ascii=False, indent=2))
        while held:
            held.pop()[0].abort()
        page.close()


def main():
    dist = Path(os.getenv("ORBIT_ACCEPTANCE_DIST", ROOT / "web/dist"))
    if not (dist / "index.html").is_file():
        raise SystemExit(f"No built Orbit found in {dist}")
    output = Path(os.environ["ORBIT_ACCEPTANCE_DIR"]) if os.getenv("ORBIT_ACCEPTANCE_DIR") else None
    if output:
        output.mkdir(parents=True, exist_ok=True)
    failures = []
    with tempfile.TemporaryDirectory(dir=output) as tmp, server(dist, Path(tmp)) as host, sync_playwright() as pw:
        with closing(pw.chromium.launch(channel="chrome", args=[
            "--disable-background-networking", "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1",
        ])) as browser:
            for w, h in ((1440, 900), (390, 844)):
                with closing(browser.new_context()) as setup:
                    register(setup, host, f"mixed{w}", "zh" if w == 390 else "en")
                    state = setup.storage_state()
                for case in ("busy-paste", "overlay-record", "overlay-reply", "record", "transcribing",
                             "concurrent", "reload", "long", "retry", "auto-retry", "temporary", "images", "call"):
                    with closing(browser.new_context(viewport={"width": w, "height": h}, storage_state=state,
                            locale="zh-CN" if w == 390 else "en-US", service_workers="block",
                            has_touch=w == 390, is_mobile=w == 390, reduced_motion="reduce")) as ctx:
                        try:
                            exercise(ctx, host, w, case, output)
                        except Exception as e:
                            print("FAIL", w, case, str(e)[:350])
                            failures.append((w, case))
    assert not failures, failures


if __name__ == "__main__":
    main()
