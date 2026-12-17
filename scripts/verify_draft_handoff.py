"""Check draft handoffs with disposable accounts, local Chrome and tiny synthetic files."""
from contextlib import closing
import json
import os
import re
from pathlib import Path
import tempfile

from playwright.sync_api import expect, sync_playwright

from verify_history_sync import register
from verify_restore_journey import MESSAGE, PNG
from verify_share_intake import SHARE
from verify_workspace_sync import ROOT, server


SEED = """uid=>new Promise((resolve,reject)=>{
  const r=indexedDB.open('orbit.private-input',1);
  r.onupgradeneeded=()=>r.result.createObjectStore('inbox',{keyPath:'id'});
  r.onsuccess=()=>{
    const db=r.result, tx=db.transaction('inbox','readwrite');
    const file=new File([Uint8Array.from(atob('%s'), c=>c.charCodeAt(0))],'demo.png',{type:'image/png'});
    tx.objectStore('inbox').put({uid,id:uid+':draft:fixture',text:'Private note',file,created:Date.now()});
    tx.oncomplete=()=>{db.close();resolve()};tx.onabort=()=>reject(tx.error);
  };
})""" % PNG
ABORT = """uid => {
    const put = IDBObjectStore.prototype.put;
    const dest = 'orbit.chat.draft.' + uid + '.router~input';
    window.interrupted = 0;
    IDBObjectStore.prototype.put = function(record, key) {
        const req = put.apply(this,arguments);
        if (this.name==='drafts' && key===dest && record.files.length && !window.interrupted) {
            window.interrupted++;
            this.transaction.abort();
        }
        return req;
    };
}"""
# IDB can remain available after localStorage stops accepting updates. No
# storage event is then delivered to the tab that will attempt the move.
FULL = """() => {
    const put = Storage.prototype.setItem;
    Storage.prototype.setItem = function(key) {
        if (key.startsWith('orbit.chat.draft.')) throw new DOMException('Full', 'QuotaExceededError');
        return put.apply(this,arguments);
    };
}"""
NO_DB = """{
    const open = IDBFactory.prototype.open;
    IDBFactory.prototype.open = function(name) {
        if (name==='orbit-chat-drafts') throw new DOMException('Unavailable', 'SecurityError');
        return open.apply(this,arguments);
    };
}"""
CLEARED = """async uid => {
    const prefix = 'orbit.chat.draft.'+uid+'.';
    if (Object.keys(localStorage).some(key => key.startsWith(prefix))) return false;
    const db = await new Promise((resolve,reject) => {
        const req = indexedDB.open('orbit-chat-drafts');
        req.onsuccess = () => resolve(req.result);
        req.onerror = () => reject(req.error);
    });
    const req = db.transaction('drafts').objectStore('drafts').getAllKeys();
    const keys = await new Promise(resolve => {req.onsuccess = () => resolve(req.result)});
    db.close();
    return keys.every(key => !key.startsWith(prefix));
}"""


def check(ctx, origin, width, lang, theme, case):
    mobile, zh = width < 500, lang == "zh"
    name = f"transfer{width}{case}"
    api = register(ctx, origin, name, lang)
    api("me/preferences", "PATCH", skin="companion" if mobile else "minimal", theme=theme)
    uid = api("state")["user"]["id"]
    errors, writes = [], []

    def local(route):
        req = route.request
        if not req.url.startswith(origin + "/"):
            return route.abort()
        if req.method == "POST" and req.url.startswith(origin + "/api/") and not req.url.startswith(origin + "/api/auth/"):
            writes.append(req.url.removeprefix(origin).split("?")[0])
            return route.abort()
        route.continue_()

    ctx.route("**/*", local)
    if case == "text":
        ctx.add_init_script(NO_DB)
    if case == "temporary":
        ctx.add_init_script("localStorage.setItem('orbit.device.no-cache','1')")
    page = ctx.new_page()
    ctx.set_default_timeout(7000)
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.goto(origin + "/#triage")
    panel = page.locator(".input-capture")
    text = panel.locator("textarea")
    file = panel.locator(".import-shot-meta strong")
    move = panel.get_by_role("button", name="在今天的聊天中继续" if zh else "Continue in Today chat", exact=True)
    chat = page.locator(".dock-composer")
    other_text = "Updated in the other window"
    saved = "已自动暂存到本机" if zh else "Autosaved on device"

    def press(button):
        button.tap() if mobile else button.click()

    def start(tab):
        press(tab.locator(".today-heading-actions .btn"))
        expect(tab.locator(".input-capture textarea")).to_be_editable()

    def snap(stage):
        warn = panel.get_by_role("alert")
        rect = warn.bounding_box()
        assert rect and rect["width"] > 140 and rect["x"] >= -1 and rect["x"] + rect["width"] <= width + 1
        assert panel.evaluate("el=>el.scrollWidth<=el.clientWidth+1")
        if out := os.getenv("ORBIT_ACCEPTANCE_DIR"):
            Path(out).mkdir(parents=True, exist_ok=True)
            warn.scroll_into_view_if_needed()
            page.screenshot(path=Path(out) / f"{width}-{lang}-{stage}.png", animations="disabled")

    def restore(tab):
        box = tab.locator(".input-capture")
        press(box.locator(".private-inbox summary"))
        row = box.locator(".private-inbox-item").filter(has_text="demo.png")
        expect(row).to_have_count(1)
        press(row.locator("button").first)
        expect(box.locator(".import-shot-meta strong")).to_have_text("demo.png")

    if case == "temporary":
        expect(page.locator(".today-page")).to_be_visible()
        for _ in range(100):
            if page.evaluate("!!navigator.serviceWorker.controller"):
                break
            page.wait_for_timeout(100)
        assert page.evaluate("!!navigator.serviceWorker.controller")
        with page.expect_navigation(wait_until="domcontentloaded"):
            page.evaluate(SHARE, {"text": MESSAGE, "files": [], "hold": False})
        expect(text).to_have_value(MESSAGE)
        expect(panel.locator("input[type=file]")).to_have_count(0)
    elif case == "inbox":
        page.evaluate(SEED, uid)
        page.evaluate(ABORT, uid)
        start(page)
        restore(page)
        expect(panel).to_contain_text("草稿未完整保存" if zh else "Draft not fully saved")
        expect(move).to_be_disabled()
        assert page.evaluate("window.interrupted") == 1
        press(panel.get_by_role("button", name="重试保存" if zh else "Retry saving", exact=True))
        expect(panel).to_contain_text(saved)
        expect(move).to_be_enabled()
    else:
        start(page)
        files = [] if case == "text" else [{"name": "demo.png", "type": "image/png", "data": PNG}]
        backup = {"format": "orbit-private-draft-v1", "text": MESSAGE, "files": files}
        panel.locator('input[accept*="json"]').set_input_files({
            "name": "draft.json", "mimeType": "application/json", "buffer": json.dumps(backup).encode(),
        })
        expect(text).to_have_value(MESSAGE)
        expect(panel).to_contain_text(saved)
        if files:
            expect(file).to_have_text("demo.png")
    if case == "abort":
        page.evaluate(ABORT, uid)
        press(move)
        expect(panel.get_by_role("alert")).to_contain_text("原稿已保留" if zh else "original is still here")
        assert page.evaluate("window.interrupted") == 1
        expect(text).to_have_value(MESSAGE)
        expect(move).to_be_enabled()
        snap("aborted")
        page.reload()
        start(page)
        expect(text).to_have_value("")
        expect(file).to_have_count(0)
        restore(page)
        expect(text).to_have_value(MESSAGE)
    if case in ("source", "target"):
        other = ctx.new_page()
        other.on("pageerror", lambda error: errors.append(str(error)))
        other.goto(origin + "/#triage")
        start(other)
        if case == "source":
            restore(other)
        other.evaluate(FULL)
        other.locator(".input-capture textarea").fill(other_text)
        expect(other.locator(".input-capture")).to_contain_text(saved)
        expect(text).to_have_value(MESSAGE)
        press(move)
        expect(panel.get_by_role("alert")).to_contain_text("其他窗口" if zh else "another window")
        expect(text).to_have_value(other_text if case == "source" else MESSAGE)
        if case == "target":
            expect(move).to_be_disabled()
        snap(case)
        other.close()
        page.reload()
        start(page)
        expect(text).to_have_value(other_text if case == "target" else "")
        restore(page)
        expect(text).to_have_value(other_text if case == "source" else MESSAGE)
    else:
        press(move)
        note = "Private note" if case == "inbox" else MESSAGE
        expect(chat.locator("textarea")).to_have_value(note)
        if case in ("abort", "inbox"):
            expect(chat.locator(".dock-upload-job[data-state=queued]")).to_have_attribute("aria-label", re.compile(r"demo\.png"))
        page.reload()
        start(page)
        expect(text).to_have_value("" if case == "temporary" else note)
        expect(panel.locator(".private-inbox-item")).to_have_count(0)
        if case in ("abort", "inbox"):
            expect(file).to_have_text("demo.png")
        if case == "abort":
            with page.expect_download() as download:
                press(panel.get_by_role("button", name="下载草稿备份" if zh else "Download draft backup", exact=True))
            assert json.loads(download.value.path().read_bytes()) == backup
            page.keyboard.press("Escape")
            if mobile:
                press(page.locator(".topbar-more-btn"))
                press(page.locator('[data-action="signout"]'))
            else:
                press(page.locator(".rail-foot button"))
            press(page.locator(".session-actions .danger"))
            expect(page.locator(".login-demo-btn")).to_be_visible()
            assert page.evaluate(CLEARED, uid)
            register(ctx, origin, name+"b", lang)
            page.reload()
            start(page)
            expect(text).to_have_value("")
            expect(panel.locator(".private-inbox-item,.import-shot-meta")).to_have_count(0)
            assert page.evaluate(CLEARED, uid)
    assert not errors and not writes, (errors, writes)
    print(width, lang, theme, case, "passed", flush=True)


def main():
    dist = Path(os.getenv("ORBIT_ACCEPTANCE_DIST", ROOT / "web/dist"))
    with sync_playwright() as pw, closing(pw.chromium.launch(
        channel="chrome", args=["--disable-background-networking",
                                "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1"],
    )) as browser:
        for width, height, lang, theme in [(1440, 900, "en", "dark"), (390, 844, "zh", "light"),
                                           (430, 860, "en", "light"), (1120, 860, "zh", "dark")]:
            with tempfile.TemporaryDirectory() as temp, server(dist, Path(temp)) as origin:
                for case in ["inbox", "abort", "target", "source", "text", "temporary"]:
                    with closing(browser.new_context(
                        viewport={"width": width, "height": height}, locale=lang, has_touch=width < 500,
                        reduced_motion="reduce", is_mobile=width < 500,
                        service_workers="allow" if case == "temporary" else "block",
                    )) as ctx:
                        check(ctx, origin, width, lang, theme, case)


if __name__ == "__main__":
    main()
