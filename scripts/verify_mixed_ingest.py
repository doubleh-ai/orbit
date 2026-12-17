"""Mixed Quick Import in local Chrome. Entirely synthetic microphone, clipboard, picker and inbox."""
from contextlib import closing
import json
import os
from pathlib import Path
import re
import tempfile

from playwright.sync_api import expect, sync_playwright

from verify_attachment_review import IMAGE, PDF, paste
from verify_dictation_lifecycle import MOCK
from verify_history_sync import register
from verify_workspace_sync import ROOT, server

INPUTS = r"""
Object.defineProperty(navigator, "clipboard", {value:{
  read:()=>new Promise(resolve=>{
    window.deliver = items => resolve(items.map(parts => ({
      types:Object.keys(parts), getType:async type=>new Blob([parts[type]], {type})
    })));
  })
}});
const readFile = File.prototype.text;
File.prototype.text = function() {
  if(this.name !== "deferred.json") return readFile.call(this);
  return new Promise(resolve=>{ window.restore = () => resolve(JSON.stringify({
    format:"orbit-private-draft-v1",text:"from backup",files:[]
  })); });
};
"""
SEED = """uid=>new Promise((resolve,reject)=>{
  const r=indexedDB.open('orbit.private-input',1);
  r.onupgradeneeded=()=>r.result.createObjectStore('inbox',{keyPath:'id'});
  r.onsuccess=()=>{
    const db=r.result, tx=db.transaction('inbox','readwrite');
    tx.objectStore('inbox').put({uid,id:uid+':draft:fixture',text:'PRIVATE MAIL',created:Date.now()});
    tx.oncomplete=()=>{db.close();resolve()};tx.onabort=()=>reject(tx.error);
  };
})"""


def run(ctx, origin, width):
    mobile = width == 390
    client = register(ctx, origin, f"mixed{width}", "zh" if mobile else "en")
    client("me/preferences", "PATCH", skin="companion" if mobile else "minimal", theme="light" if mobile else "dark")
    uid = client("state")["user"]["id"]
    ctx.add_init_script(MOCK + INPUTS)
    ctx.set_default_timeout(4500)
    output = os.getenv("ORBIT_ACCEPTANCE_DIR")
    if output:
        Path(output).mkdir(parents=True, exist_ok=True)
    results, errors, writes = {}, [], []

    def guard(route):
        req = route.request
        if not req.url.startswith(origin + "/"):
            return route.abort()
        if req.method == "POST" and any(s in req.url for s in ("/api/audio", "/api/chat/", "/parse", "/upload", "/quick-ingest")):
            writes.append(req.url)
            return route.abort()
        route.continue_()

    ctx.route("**/*", guard)
    page = ctx.new_page()
    page.on("pageerror", lambda error: errors.append(str(error)))
    ev = page.evaluate

    def check(title, good):
        results[title] = bool(good)
        print(width, title, "PASS" if good else "FAIL", flush=True)

    def press(el):
        el.tap() if mobile else el.click()

    def snap(label):
        if output:
            page.screenshot(path=Path(output) / f"{width}-{label}.png", animations="disabled")

    page.goto(origin + "/#triage", wait_until="domcontentloaded")
    ev(SEED, uid)
    press(page.locator(".today-heading-actions button").first)
    panel = page.locator(".input-capture")
    field = panel.locator("textarea").first
    mic = panel.locator(".ledger-voice-btn")
    stop = panel.locator(".voice-rec-stop")
    cancel = panel.locator(".voice-rec-cancel")
    clip = panel.get_by_role("button", name=re.compile("读取剪贴板|Paste clipboard"))
    chat = panel.get_by_role("button", name=re.compile("在今天的聊天中继续|Continue in Today chat"))
    new = panel.get_by_role("button", name=re.compile("新建草稿|New draft"))
    camera = panel.locator('input[capture]')
    gallery = panel.locator('input[accept*="application/pdf"]')
    backup = panel.locator('input[accept*="json"]')
    photo = panel.locator(".import-shot-bar")
    mail = panel.locator(".private-inbox-item").filter(has_text="PRIVATE MAIL").locator("button").first

    def finish_recording():
        press(stop)
        for _ in range(30):
            if ev("fixtureMic.replies.length"):
                return
            page.wait_for_timeout(30)
        raise AssertionError("Synthetic transcription not reached")

    def clear():
        if photo.count():
            press(photo.locator("button"))
        field.fill("")

    expect(field).to_be_enabled()
    press(panel.locator(".private-inbox summary"))
    press(mic)
    check("permission-pending", all(x.is_disabled() for x in (mail, camera, gallery, backup, clip)))
    ev("fixtureMic.grant()")
    finish_recording()
    if mail.is_enabled():
        press(mail)
    ev("fixtureMic.reply()")
    expect(mic).to_be_enabled()
    check("late-transcript-isolated", field.input_value() == "QA812")
    snap("transcript")
    clear()
    page.wait_for_timeout(100)
    if mail.count():
        press(mail)
        expect(field).to_have_value("PRIVATE MAIL")
        clear()
    page.wait_for_timeout(100)
    check("clearing-edit-preserves-private-original", mail.count() == 1)

    press(clip)
    press(mic)
    ev("fixtureMic.grant()")
    expect(cancel).to_be_visible()
    check("recording-blocks-other-inputs", all(x.is_disabled() for x in (camera, gallery, backup, clip, chat)))
    ev("deliver([{'text/plain':'old private copy'}])")
    page.wait_for_timeout(60)
    check("clipboard-grant-during-recording", field.input_value() == "")
    check("disabled-camera-style", camera.evaluate("el=>Number(getComputedStyle(el.parentNode).opacity) < 1"))
    field.fill("typing")
    check("draft-switch-blocked", new.is_disabled())
    paste(field, IMAGE)
    snap("recording")
    check("no-recording-paste", photo.count() == 0)
    press(cancel)
    expect(mic).to_be_enabled()
    check("cancel-recovers-controls", all(x.is_enabled() for x in (backup, clip, new, chat)) and field.input_value() == "typing")
    clear()
    press(clip)
    press(mic)
    ev("fixtureMic.grant()")
    expect(stop).to_be_visible()
    press(cancel)
    expect(mic).to_be_enabled()
    ev("deliver([{'text/plain':'old private copy'}])")
    page.wait_for_timeout(80)
    check("late-clipboard-ignored", field.input_value() == "")

    field.fill("typed")
    press(clip)
    ev("deliver([{'image/png':'test', 'text/plain':'caption', 'text/html':'<p>caption</p>'}])")
    page.wait_for_timeout(110)
    check("clipboard-text-once-plus-image", field.input_value() == "typed\ncaption" and photo.count() == 1)
    before = field.input_value()
    press(clip)
    ev("deliver([{'text/plain':'second'},{'image/png':'other'}])")
    page.wait_for_timeout(100)
    check("reject-second-file-atomically", before == field.input_value() and photo.count() == 1)
    clear()
    field.fill("abc")
    field.evaluate("el=>el.setSelectionRange(1,2)")
    paste(field, PDF, text="description")
    check("keyboard-paste-caption", field.input_value() == "adescriptionc" and photo.count() == 1)
    clear()

    paste(field, text="x" * 6001)
    check("long-paste-preserved", len(field.input_value()) == 6001 and chat.is_disabled()
          and panel.get_by_text(re.compile("6,000")).count() == 1)
    clear()
    backup.set_input_files({"name":"deferred.json", "mimeType":"application/json", "buffer":b"{}"})
    field.fill("latest edit")
    ev("restore()")
    page.wait_for_timeout(110)
    check("backup-cannot-switch-draft-after-edit", field.input_value() == "latest edit")
    field.fill("typed")
    press(mic)
    ev("fixtureMic.grant()")
    finish_recording()
    field.fill("edited")
    ev("fixtureMic.reply()")
    expect(field).to_have_value("edited\nQA812")
    expect(gallery).to_be_enabled()
    gallery.evaluate("el=>{window.oldPicker=el}")
    camera.set_input_files(IMAGE)
    expect(photo).to_have_count(1)
    press(new)
    expect(field).to_have_value("")
    field.fill("next draft")
    ev("""() => {const data=new DataTransfer();
       data.items.add(new File(["x"],"stale.png",{type:"image/png"}));
       oldPicker.files=data.files;oldPicker.dispatchEvent(new Event("change",{bubbles:true}));}""")
    check("stale-chooser-isolated", photo.count() == 0 and field.input_value() == "next draft")
    clear()
    if not panel.locator(".private-inbox[open]").count():
        press(panel.locator(".private-inbox summary"))
    prior = panel.locator(".private-inbox-item").filter(has_text=re.compile("edited|private-receipt"))
    press(prior.locator("button").first)
    expect(field).to_have_value("edited\nQA812")
    expect(photo).to_have_count(1)
    check("original-draft-restores-chat", chat.is_enabled())
    if chat.is_enabled():
        press(chat)
        expect(page.locator(".dock-composer textarea").first).to_have_value("edited\nQA812")
        expect(page.locator(".dock-upload-job")).to_have_count(1)
        expect(page.locator(".dock-upload-job[data-state=queued]")).to_have_attribute(
            "aria-label", re.compile(re.escape(IMAGE["name"])))
        snap("chat")
    check("local-only", not writes and not errors and not ev("fixtureMic.stats().live"))
    if output:
        (Path(output) / f"{width}.json").write_text(json.dumps(dict(results=results, errors=errors, writes=writes), indent=2))
    return [key for key, passed in results.items() if not passed]


if __name__ == "__main__":
    dist = Path(os.getenv("ORBIT_ACCEPTANCE_DIST", ROOT / "web/dist")).resolve()
    failures = {}
    with tempfile.TemporaryDirectory() as tmp, server(dist, Path(tmp)) as origin, sync_playwright() as pw:
        with closing(pw.chromium.launch(channel="chrome", args=[
            "--disable-background-networking", "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1",
        ])) as browser:
            for width, height in [(1440, 900), (390, 844)]:
                with closing(browser.new_context(
                    viewport={"width": width, "height": height}, is_mobile=width < 500, has_touch=width < 500,
                    service_workers="block", reduced_motion="reduce", locale="zh-CN" if width < 500 else "en-US",
                )) as ctx:
                    failures[width] = run(ctx, origin, width)
    assert not any(failures.values()), failures
