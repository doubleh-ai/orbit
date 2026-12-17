"""A delayed chat receipt must not erase a newer, identical caption after reload."""
from contextlib import closing
import json
import os
from pathlib import Path
import tempfile

from playwright.sync_api import expect, sync_playwright

from verify_assistant_tools import PNG, choose_files
from verify_history_sync import register
from verify_photo_receipt import HOLD
from verify_upload_recovery import make_flate_pdf
from verify_workspace_sync import ROOT, server


def stored(page, key):
    return page.evaluate("""key => new Promise((resolve,reject) => {
        const open=indexedDB.open("orbit-chat-drafts");
        open.onerror=()=>reject(open.error);
        open.onsuccess=()=>{
            const db=open.result;
            const tx=db.transaction("drafts", "readonly");
            const store=tx.objectStore("drafts");
            const text=store.get(key);
            const photos=store.get(key+"~input");
            tx.onabort=()=>reject(tx.error);
            tx.oncomplete=()=>{
                db.close();
                resolve({version:text.result?.version, text:text.result?.text, files:photos.result?.files.length});
            };
        };
    })""", key)


def exercise(ctx, origin, width, mode):
    api = register(ctx, origin, f"twice{width}{mode}", "zh")
    key = f"orbit.chat.draft.{api('state')['user']['id']}.router"
    page = ctx.new_page()
    page.set_default_timeout(6500)
    held, reads, posts, uploads, errors, probes = [], [], [], [], [], []
    stalled = mode == "stall"
    if stalled:
        # Advance the two silence deadlines without making the server or the
        # UI believe that the request has failed or been cancelled.
        page.add_init_script("""
            const schedule = window.setTimeout.bind(window);
            window.setTimeout = (fn, ms, ...args) => schedule(fn, ms === 36000 ? 2500 : ms, ...args);
            const timeout = AbortSignal.timeout.bind(AbortSignal);
            AbortSignal.timeout = ms => timeout(ms === 15000 ? 1400 : ms);
        """)
    page.on("pageerror", lambda error: errors.append(str(error)))

    def intercept(route):
        req = route.request
        if not req.url.startswith(origin + "/"):
            errors.append("unexpected external request")
            return route.abort()
        if req.url.endswith("/api/chat/attachments") and req.method == "PUT":
            uploads.append(req.headers["x-orbit-upload-id"])
        if req.url.endswith("/api/chat/attachments/receipt"):
            assert req.method == "POST" and not req.post_data_buffer
            probes.append(req.headers["x-orbit-upload-id"])
        if req.url.endswith("/api/chat/stream") and req.method == "POST":
            posts.append(req.post_data_json["request_id"])
            # Commit to the local database before the page gets its response.
            response = route.fetch()
            assert response.ok
            held.append(route)
            return
        if "/api/chat/requests/" in req.url and req.method == "GET":
            reads.append(req.url.rsplit("/", 1)[-1])
            if stalled and len(reads) == 1:
                held.append(route)
                return
        return route.continue_()

    def press(el):
        el.tap() if width < 500 else el.click()

    ctx.route("**/*", intercept)
    page.goto(origin + "/#triage", wait_until="domcontentloaded")
    perch = page.locator(".perch-stage:visible").first
    press(perch)
    area = page.locator(".dock-composer")
    field = area.locator("textarea")
    caption = "请读这份文件"
    if stalled:
        page.evaluate("() => {" + HOLD + "}")
        choose_files(page, [{"name": "receipt.pdf", "mimeType": "application/pdf",
                            "buffer": make_flate_pdf(["Synthetic ticket"])}])
    else:
        choose_files(page, [{"name": "receipt.png", "mimeType": "image/png", "buffer": PNG}])
    expect(area.locator("li[data-state=done]")).to_have_count(1)
    field.fill(caption)
    expect(area.locator(".chat-destination [role=status][title]")).to_be_attached()
    prior = stored(page, key)
    assert prior["text"] == caption and prior["files"] == 1, prior
    press(area.locator(".dock-send-circle"))
    for _ in range(240):
        if held:
            break
        page.wait_for_timeout(25)
    assert held
    expect(field).to_have_value("")
    expected = {"same": caption, "diff": "下一条草稿", "none": "", "stall": "下一条草稿"}[mode]
    if expected:
        field.fill(expected)
    before = stored(page, key)
    assert before["text"] == (expected or caption) and before["files"] == 1, before
    assert (before["version"] > prior["version"]) == bool(expected)
    assert page.evaluate("Object.keys(sessionStorage).some(k=>k.startsWith('orbit.chat.retry.'))")
    if stalled:
        retry = page.get_by_role("button", name="查询发送结果", exact=True)
        expect(retry).to_be_enabled()
        assert reads == posts and probes == uploads
        expect(field).to_have_value(expected)
        press(retry)
    else:
        page.reload(wait_until="domcontentloaded")
        held[0].abort()
        if not field.is_visible():
            press(perch)
    expect(field).to_be_editable()
    for _ in range(240):
        if not page.evaluate("Object.keys(sessionStorage).some(k=>k.startsWith('orbit.chat.retry.'))"):
            break
        page.wait_for_timeout(25)
    else:
        raise AssertionError("Chat receipt was not reconciled")
    expect(area.locator("ul.dock-attachments li")).to_have_count(0)
    after = stored(page, key)
    visible = field.input_value()
    messages = [m for m in api("state")["messages"] if m["sender"] == "user" and caption == m["content"]["zh"]]
    assert not errors and len(uploads) == len(posts) == len(messages) == 1
    assert reads == posts * (2 if stalled else 1), reads
    assert len(messages[0]["attachments"]) == 1 and after["files"] == 0
    result = {
        "width": width, "mode": mode, "newer_draft_before": before["version"] > prior["version"],
        "uploads": len(uploads), "upload_checks": len(probes), "post": len(posts), "receipt": len(reads), "messages": len(messages),
        "submitted_photos_left": after["files"], "stored_text_ok": after["text"] == expected,
        "editor_text_ok": visible == expected,
        "version_ok": after["version"] == before["version"] if expected else after["version"] > before["version"],
    }
    result["ok"] = all(result[k] for k in ("stored_text_ok", "editor_text_ok", "version_ok"))
    return result


def main():
    dist = Path(os.getenv("ORBIT_ACCEPTANCE_DIST", ROOT / "web/dist"))
    rows = []
    with sync_playwright() as pw, closing(pw.chromium.launch(channel="chrome", headless=True, args=[
            "--disable-background-networking", "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1"])) as browser:
        for width, height in ((390, 844), (1440, 900)):
            for mode in ("stall", "same", "diff", "none"):
                with tempfile.TemporaryDirectory() as tmp, server(dist, Path(tmp)) as origin, closing(browser.new_context(
                        viewport={"width": width, "height": height}, is_mobile=width < 500, has_touch=width < 500,
                        service_workers="block", reduced_motion="reduce")) as ctx:
                    result = exercise(ctx, origin, width, mode)
                    print(json.dumps(result), flush=True)
                    rows.append(result)
    failures = [(r["width"], r["mode"]) for r in rows if not r["ok"]]
    assert len(rows) == 8 and not failures, failures


if __name__ == "__main__":
    main()
