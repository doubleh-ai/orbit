"""The login device preference applies to raw file requests too, across tabs."""
from contextlib import closing
import os
from pathlib import Path
import re
import tempfile

from playwright.sync_api import expect, sync_playwright

from verify_upload_recovery import MIB, PENDING, make_flate_pdf
from verify_workspace_sync import ROOT, server


def exercise(ctx, origin, width):
    uploads, errors = [], []
    page = ctx.new_page()
    page.set_default_timeout(7000)
    page.on("pageerror", lambda err: errors.append(str(err)))

    def guard(route):
        req = route.request
        if not req.url.startswith(origin + "/"):
            return route.abort()
        if "x-orbit-upload-id" in req.headers:
            uploads.append((req.method, req.headers["x-orbit-upload-id"], req.headers.get("x-orbit-upload-offset")))
        route.continue_()

    ctx.route("**/*", guard)
    page.goto(origin)
    page.locator(".login-device input").check()
    page.locator(".login-demo-btn").click()
    expect(page.locator(".login-form")).to_have_count(0)
    assert page.evaluate("localStorage.getItem('orbit.device.no-cache')") == "1"
    page.goto(origin + "/#trips")
    vault = page.get_by_role("tab", name=re.compile("凭证网盘|存根|Stub Vault", re.I)).first
    vault.click()
    hint = re.compile("临时设备已停用文件上传|Uploads are off on shared devices")
    expect(page.get_by_text(hint).first).to_be_visible()
    expect(page.locator(".trip-vault-dropzone input")).to_have_count(0)
    expect(page.get_by_role("button", name=re.compile("离线缓存|Save Trip Offline|Cache Offline"))).to_have_count(0)
    page.locator(".trip-journey-actions").get_by_role("button", name=re.compile("导入|Import")).first.click()
    form = page.locator(".trip-import-form")
    expect(form.get_by_text(hint)).to_be_visible()
    expect(form.locator("input[type=file]")).to_have_count(0)
    text = form.locator("textarea").first
    expect(text).to_be_editable()
    accepted = text.evaluate("""el => {
        const data = new DataTransfer();
        data.items.add(new File(['sample'], 'Receipt.pdf', {type:'application/pdf'}));
        return el.dispatchEvent(new ClipboardEvent('paste', {clipboardData:data, bubbles:true, cancelable:true}));
    }""")
    assert not accepted
    expect(form.locator(".import-shot-bar")).to_have_count(0)
    if folder := os.getenv("ORBIT_ACCEPTANCE_DIR"):
        page.screenshot(path=Path(folder) / f"temporary-{width}.png", animations="disabled")
    with page.expect_response("**/ingest/parse") as pending:
        form.locator(".chips .pick").first.click()
    response = pending.value
    assert response.ok, response.status
    assert response.request.headers["x-orbit-temporary"] == "1"
    assert not response.request.post_data_json.get("stage_id")
    assert not uploads and not page.evaluate(PENDING), uploads
    page.locator(".modal .modal-hd button").click()
    page.goto(origin + "/#agents")
    page.locator(".agent-section-list .seg button").nth(1).click()
    panel = page.locator(".pwa-offline-actions")
    expect(panel).to_contain_text("临时设备不保存离线副本")
    expect(panel.locator("button")).to_have_count(0)
    assert not errors, errors
    print(f"{width}: temporary device blocked drop zone, picker and pasted file, allowed text preview")


def switch_device(ctx, origin):
    """Hold a real receipt, change the device in a second tab, then re-select on a trusted device."""
    assert ctx.request.post(origin + "/api/auth/demo").ok
    ctx.route("**/*", lambda r: r.continue_() if r.request.url.startswith(origin + "/") else r.abort())
    page = ctx.new_page()
    page.set_default_timeout(7000)
    prefs = ctx.new_page()
    prefs.goto(origin + "/api/health")
    original = make_flate_pdf(["Synthetic baggage confirmation"])
    payload = {"name": "example.pdf", "mimeType": "application/pdf",
               "buffer": original.replace(b"%%EOF", b" " * (3 * MIB - len(original)) + b"%%EOF")}
    held, attempts = [], []

    def intercept(route):
        req = route.request
        attempts.append((req.method, req.headers["x-orbit-upload-id"], req.headers.get("x-orbit-upload-offset")))
        if len(attempts) == 2:
            response = route.fetch()
            assert response.ok and response.json()["offset"] == MIB
            held.append((route, response))
        else:
            route.continue_()

    def select():
        page.get_by_role("tab", name=re.compile("凭证网盘|存根")).first.click()
        page.locator(".trip-vault-dropzone input").set_input_files(payload)
        page.get_by_role("button", name="确认上传").click()

    page.route("**/documents/resumable", intercept)
    page.goto(origin + "/#trips")
    select()
    for _ in range(100):
        if held:
            break
        page.wait_for_timeout(80)
    assert held
    prefs.evaluate("localStorage.setItem('orbit.device.no-cache','1')")
    expect(page.get_by_text(re.compile("临时设备已停用文件上传")).first).to_be_visible()
    held[0][0].fulfill(response=held[0][1])
    page.wait_for_timeout(550)
    assert len(attempts) == 2
    prefs.evaluate("localStorage.setItem('orbit.device.no-cache','0')")
    expect(page.locator(".trip-vault-dropzone input")).to_have_count(1)
    page.reload()
    with page.expect_response("**/documents/resumable/complete") as completed:
        select()
    assert completed.value.ok
    page.wait_for_function("() => !(" + PENDING + ").length")
    assert len({a[1] for a in attempts}) == 1
    assert [int(a[2]) for a in attempts if a[0] == "PUT"] == [0, MIB, 2 * MIB]
    print("storage switch stopped the in-flight tab, explicit reselect resumed without duplicate bytes")


def storage_full(ctx, origin):
    ctx.route("**/*", lambda r: r.continue_() if r.request.url.startswith(origin + "/") else r.abort())
    page = ctx.new_page()
    page.goto(origin)
    toggle = page.locator(".login-device input")
    expect(toggle).to_be_visible()
    page.evaluate("""() => {
      const write = Storage.prototype.setItem;
      Storage.prototype.setItem = function(key, value) {
        if (key === 'orbit.device.no-cache') throw new DOMException('Full', 'QuotaExceededError');
        write.call(this, key, value);
      };
    }""")
    toggle.check()
    page.locator(".login-demo-btn").click()
    expect(page.locator(".login-form")).to_have_count(0)
    page.goto(origin + "/#trips")
    page.get_by_role("tab", name=re.compile("凭证网盘|存根")).first.click()
    expect(page.get_by_text(re.compile("临时设备已停用文件上传")).first).to_be_visible()
    expect(page.locator(".trip-vault-dropzone input")).to_have_count(0)
    print("storage quota exhausted: shared-device selection kept for this page")


def main():
    with tempfile.TemporaryDirectory() as temp, server(ROOT / "web/dist", Path(temp)) as origin, \
            sync_playwright() as pw, closing(pw.chromium.launch(channel="chrome", headless=True, args=[
                "--disable-background-networking", "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1"
            ])) as browser:
        for width, height in [(1440, 900), (390, 844)]:
            with closing(browser.new_context(locale="zh-CN", service_workers="block", is_mobile=width < 600,
                         has_touch=width < 600, viewport={"width": width, "height": height})) as ctx:
                exercise(ctx, origin, width)
        with closing(browser.new_context(locale="zh-CN", service_workers="block")) as ctx:
            switch_device(ctx, origin)
        with closing(browser.new_context(locale="zh-CN", service_workers="block")) as ctx:
            storage_full(ctx, origin)


if __name__ == "__main__":
    main()
