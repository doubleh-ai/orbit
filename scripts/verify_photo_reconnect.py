"""Crash or take the tab offline after server commit, before it consumes the photo receipts.

Isolated Orbit, real Chrome PUTs, receipt lookups and chat server. No external model.
Run with PYTHONPATH=scripts .venv/bin/python ... and optional ORBIT_ACCEPTANCE_DIST.
"""
from contextlib import closing
import json
import os
from pathlib import Path
import tempfile
from urllib.parse import unquote, urlsplit

from playwright.sync_api import expect, sync_playwright

from verify_photo_receipt import HOLD, choose_files, register, ROOT, server


def exercise(ctx, origin, width, lang, mode):
    api = register(ctx, origin, "photoreconnect", lang)
    api("me/preferences", "PATCH", skin="minimal" if width > 500 else "companion",
        theme="dark" if width > 500 else "light")
    errors, puts, probes, sent = [], [], [], []
    page = ctx.new_page()
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.set_default_timeout(6000)
    stage = "initial"
    byte_meter = []
    page.expose_function("__recordOrbitPut", lambda value: byte_meter.append(value))
    # Count the actual PUT Blob body, independently of the returned file size.
    page.add_init_script("""
        const xhrOpen = XMLHttpRequest.prototype.open;
        const xhrSend = XMLHttpRequest.prototype.send;
        XMLHttpRequest.prototype.open = function(method, url, ...args) {
            this.meterPut = method === 'PUT' && new URL(url, location.href).pathname === '/api/chat/attachments';
            return xhrOpen.call(this, method, url, ...args);
        };
        XMLHttpRequest.prototype.send = function(body) {
            if (this.meterPut) window.__recordOrbitPut(body.size);
            return xhrSend.apply(this, arguments);
        };
    """)

    def watch(route):
        req = route.request
        if not req.url.startswith(origin+"/"):
            errors.append("external request blocked")
            return route.abort()
        if req.url == origin+"/api/chat/stream" and req.method == "POST":
            sent.append(req.post_data_json)
        return route.continue_()

    def received(response):
        req = response.request
        path = urlsplit(req.url).path
        if (req.method,path) not in [("PUT","/api/chat/attachments"),("POST","/api/chat/attachments/receipt")]:
            return
        name = json.loads(unquote(req.headers["x-orbit-upload-meta"]))["filename"]
        uid = req.headers["x-orbit-upload-id"]
        if req.method == "PUT":
            assert response.ok, (name, response.status)
            data = response.json()
            puts.append((stage, name, uid, data["id"], data["byte_size"]))
        else:
            assert not req.post_data_buffer
            result = response.json().get("result") if response.ok else None
            probes.append((stage, name, uid, response.status, result and result["id"]))

    def wait(expression):
        for _ in range(160):
            if page.evaluate(expression):
                return
            page.wait_for_timeout(25)
        raise AssertionError((expression, puts, probes, errors))
    page.on("response",received)
    ctx.route("**/*", watch)
    page.goto(origin+"/#triage")
    page.evaluate("() => {" + HOLD + "}")
    press = lambda b: b.tap() if width < 500 else b.click()
    area = page.locator(".dock-composer")
    field, send = area.locator("textarea"), area.locator(".dock-send-circle")
    tiles = area.locator(".attachment-tile")
    press(page.locator(".perch-stage:visible").first)
    expect(field).to_be_editable()
    caption = "帮我挑一张合照" if lang == "zh" else "Which photo would you pick?"
    field.fill(caption)
    names = ["devon", "bluegold", "ginger"]
    choose_files(page, [{"name": n + ".png", "mimeType": "image/png",
                         "buffer": (ROOT / f"web/public/avatars/cats/bust_matte_{n}.png").read_bytes()} for n in names])
    names = [n+".png" for n in names]
    wait("window.landed.length===2")
    expect(tiles.last).to_have_attribute("data-state","queued")
    expect(area.locator(".chat-destination [role=status][title]")).to_be_attached()
    assert len(puts) == 2 and not sent and not probes, (puts,sent,probes,errors)
    if mode == "armed":
        press(send)
        expect(area.locator(".dock-stop-btn")).to_be_visible()
    if mode != "refresh":
        ctx.set_offline(True)
        wait("!navigator.onLine")
        expect(area.locator('.attachment-tile[data-state="failed"]')).to_have_count(2)
        ctx.set_offline(False)
        wait("navigator.onLine")
    stage = "after"
    if mode not in ("reconnect", "armed", "retry-tile"):
        page.reload(wait_until="domcontentloaded")
        if not field.is_visible():
            press(page.locator(".perch-stage:visible").first)
    expect(field).to_have_value(caption)
    expect(tiles).to_have_count(3)
    expect(send).to_be_enabled()
    page.wait_for_timeout(230)
    assert not sent and len(puts) == 2, (sent,puts)
    if mode == "retry-tile":
        press(tiles.first.locator(".upload-job-action"))
        expect(tiles.first).to_have_attribute("data-state","done")
        expect(tiles.nth(1)).to_have_attribute("data-state","failed")
        expect(tiles.last).to_have_attribute("data-state","queued")
        assert not sent, sent
    press(send)
    expect(tiles).to_have_count(0, timeout=15000)
    expect(field).to_have_value("")
    expect(area.locator(".dock-stop-btn")).to_be_hidden(timeout=10000)
    for _ in range(80):
        saved = [m for m in api("state")["messages"] if m["sender"]=="user"]
        if saved:
            break
        page.wait_for_timeout(50)
    assert not page.evaluate("() => Object.keys(localStorage).some(k => k.startsWith('orbit.upload.pending.'))")
    expect(area.get_by_text("大文件中断" if lang == "zh" else "If a large upload")).to_have_count(0)
    by_name = {}
    for _,name,uid,aid,size in puts:
        assert by_name.setdefault(name,(uid,aid,size)) == (uid,aid,size), puts
    expected = [by_name[name][1] for name in names]
    assert not errors and len(sent)==1 and len(saved)==1, (errors,sent,saved)
    assert sent[0]["attachment_ids"]==expected and sent[0]["message"]==caption
    assert saved[0]["content"][lang]==caption and [a["id"] for a in saved[0]["attachments"]]==expected
    assert sorted(byte_meter)==sorted(p[-1] for p in puts), (byte_meter, puts)
    duplicate_bytes = sum(p[-1] for p in puts) - sum(v[-1] for v in by_name.values())
    correct = duplicate_bytes == 0 and len(puts)==3 and sorted((p[2],p[-1]) for p in probes)==sorted((p[2],p[3]) for p in puts[:2])
    print(json.dumps(dict(width=width,mode=mode,puts=len(puts),put_bytes=sum(p[-1] for p in puts),
            unique_bytes=sum(v[-1] for v in by_name.values()),retransmitted_bytes=duplicate_bytes,
            body_sizes=byte_meter, put_sequence=[p[1] for p in puts],receipt_checks=len(probes),receipt_hits=sum(bool(p[-1]) for p in probes),
            names_in_saved_order=names,sends=len(sent),saved=len(saved),passed=correct)),flush=True)
    return correct


def main():
    dist = Path(os.environ.get("ORBIT_ACCEPTANCE_DIST", ROOT/"web/dist"))
    failures = []
    with sync_playwright() as pw, closing(pw.chromium.launch(channel="chrome", headless=True, args=[
            "--disable-background-networking", "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1"])) as browser:
        for width,height,lang in ((390,844,"zh"),(1440,900,"en")):
            for mode in ("offline-refresh","refresh","reconnect","armed","retry-tile"):
                with tempfile.TemporaryDirectory() as temp, server(dist,Path(temp)) as origin, closing(browser.new_context(
                        viewport={"width":width,"height":height},is_mobile=width<500,has_touch=width<500,
                        service_workers="block",locale=lang,reduced_motion="reduce")) as ctx:
                    if not exercise(ctx,origin,width,lang,mode):
                        failures.append((width,mode))
    assert not failures, failures


if __name__ == "__main__":
    main()
