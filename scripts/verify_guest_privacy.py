"""Exercise a revocable, code-protected travel link with a real service worker."""
from contextlib import closing
import os
import secrets
from unittest.mock import patch

from playwright.sync_api import expect, sync_playwright

from ui_viewport_gate import _launch_browser, _start_ephemeral_orbit, _stop_ephemeral_orbit


def verify(owner, guest, base):
    auth = owner.request.post(base + "/api/auth/demo").json()
    headers = {"X-Orbit-CSRF": auth["csrf"]}
    trip = owner.request.post(base + "/api/projects", headers=headers, data={
        "name": "Lake trip", "domain": "trip", "destination": "Lake",
        "timezone": "Asia/Shanghai", "start_date": "2031-02-15", "end_date": "2031-02-19",
    })
    assert trip.ok, trip.status
    settings = f"{base}/api/trips/{trip.json()['id']}/coop"
    code = secrets.token_hex(3)
    access = owner.request.patch(settings, headers=headers, data={
        "enabled": True, "allow_write": True, "include_vault": True, "passcode": code,
    })
    assert access.ok, access.status
    token = access.json()["coop"]["token"]
    shared = base + "/api/public/trip-coop/" + token
    uploaded = guest.request.post(shared + "/documents", headers={"X-Orbit-Trip-Code": code}, data={
        "filename": "lake.png", "mime_type": "image/png", "guest_name": "Test visitor",
        "data_url": "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8DwHwAFgAI/ScL9WQAAAABJRU5ErkJggg==",
        "auto_parse": False, "auto_commit": False,
    })
    assert uploaded.ok, uploaded.status
    page = guest.new_page()
    page.set_default_timeout(6000)
    leaked, errors = [], []
    page.on("pageerror", lambda err: errors.append(type(err).__name__))
    page.on("request", lambda req: leaked.append(True) if "code=" in req.url or
            req.url.startswith((base + "/api/me", base + "/api/state")) else None)
    page.goto(base + "/?trip_coop=" + token)
    page.evaluate("navigator.serviceWorker.ready.then(()=>true)")
    page.reload()
    assert page.evaluate("!!navigator.serviceWorker.controller")
    form = page.locator(".guest-coop-lock-card")
    heading = page.locator(".guest-coop-shell h1")

    def unlock(key):
        form.locator("input").fill(key)
        form.locator("input").press("Enter")
        expect(heading).to_have_text("Lake trip")

    def wake():
        with page.expect_response(lambda res: res.url == shared):
            page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")

    unlock(code)
    page.get_by_role("tab", name="凭证网盘").click()
    card = page.locator(".trip-doc-card").first
    card.get_by_role("button", name="在线预览").click()
    img = page.locator(".trip-doc-preview-img")
    expect(img).to_be_visible()
    assert img.get_attribute("src").startswith("blob:")
    page.keyboard.press("Escape")
    with page.expect_download() as download:
        card.get_by_role("button", name="下载存根").click()
    assert download.value.path().read_bytes().startswith(b"\x89PNG")
    assert not leaked
    assert not page.evaluate("""async () => {
        for (const name of await caches.keys()) {
            const keys = await (await caches.open(name)).keys();
            if (keys.some(req => /trip[_-]coop|code=/.test(req.url))) return true;
        }
        return Object.keys(sessionStorage).some(key=>key.startsWith('orbit.trip_coop_code.'));
    }""")
    guest.set_offline(True)
    page.reload()
    expect(page.locator(".guest-coop-screen [role=alert]")).to_be_visible()
    expect(heading).to_have_count(0)
    guest.set_offline(False)
    expect(form).to_be_visible()
    unlock(code)
    new_code = secrets.token_hex(3)
    assert owner.request.patch(settings, headers=headers, data={"passcode": new_code}).ok
    wake()
    expect(form).to_be_visible()
    expect(heading).to_have_count(0)
    unlock(new_code)
    assert owner.request.patch(settings, headers=headers, data={"enabled": False}).ok
    wake()
    expect(page.locator(".guest-coop-screen [role=alert]")).to_be_visible()
    expect(heading).to_have_count(0)
    assert not errors, errors
    print(page.viewport_size["width"], "download, preview, cold start, changed code, revocation OK", flush=True)


def main():
    safe = {k: os.environ[k] for k in ("PATH", "LANG", "HOME", "TMPDIR") if k in os.environ}
    with patch.dict(os.environ, dict(safe, ORBIT_HEARTBEAT_SEC="0"), clear=True):
        base, proc, tmp = _start_ephemeral_orbit()
    try:
        with sync_playwright() as pw, closing(_launch_browser(pw)) as browser:
            for w, h in [(390, 844), (1440, 900)]:
                args = dict(locale="zh-CN", viewport={"width": w, "height": h},
                            is_mobile=w < 500, has_touch=w < 500, reduced_motion="reduce")
                with closing(browser.new_context()) as owner, closing(browser.new_context(**args)) as guest:
                    verify(owner, guest, base)
    finally:
        _stop_ephemeral_orbit(proc, tmp)


if __name__ == "__main__":
    main()
