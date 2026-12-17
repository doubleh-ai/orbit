"""Exercise Google shortcuts from Today and global search on an isolated demo. No external network or user profile."""

import os
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from playwright.sync_api import expect, sync_playwright

from ui_viewport_gate import _launch_browser, _start_ephemeral_orbit, _stop_ephemeral_orbit


def verify(ctx, base, width, lang):
    auth = ctx.request.post(base + "/api/auth/demo").json()
    headers = {"X-Orbit-CSRF": auth["csrf"]}
    assert ctx.request.patch(base + "/api/me/preferences", headers=headers, data={
        "locale": lang, "theme": "light" if lang == "zh" else "dark",
        "skin": "minimal" if width in (1440, 430) else "companion",
    }).ok
    page = ctx.new_page()
    errors, unexpected = [], []
    page.on("pageerror", lambda e: errors.append(str(e)))
    api = base + "/api/google/"
    status = api + "status"

    def guard(route):
        req = route.request
        if not req.url.startswith(base + "/") or (
            req.url.startswith(api) and (req.method != "GET" or req.url != status)
        ):
            unexpected.append((req.method, req.url.split("?")[0]))
            return route.abort()
        route.continue_()

    ctx.route("**/*", guard)
    page.set_default_timeout(6000)
    page.add_init_script("""{
      const remove = Storage.prototype.removeItem;
      Storage.prototype.removeItem = function(k) {
        if (String(k).startsWith('orbit.google.')) throw new Error('disabled');
        return remove.call(this,k);
      };
    }""")
    page.goto(base + "/#triage", wait_until="domcontentloaded")
    quick = page.locator(".today-heading-actions .btn")
    choices = page.locator(".input-capture .import-sources")
    card = page.locator(".orbit-google")
    search = page.locator(".cmd-btn")
    field = page.locator(".palette-in input")
    labels = {"mail": "Gmail", "busy": "日历忙闲" if lang == "zh" else "Calendar availability", "files": "Drive"}

    def press(locator):
        locator.tap() if width < 500 else locator.click()

    def opened(kind, retry=False):
        selected = card.locator(f".og-nav [data-kind={kind}][aria-pressed=true]")
        expect(selected).to_be_focused()
        expect(selected).to_be_in_viewport(ratio=0.95)
        if retry:
            expect(card.get_by_role("alert")).to_be_visible()
            expect(card).not_to_contain_text("not for display")
            page.unroute(status)
            press(card.get_by_role("button", name="重新检查连接" if lang == "zh" else "Check connection again"))
        expect(card.get_by_role("button", name="使用示例" if lang == "zh" else "Try sample")).to_be_visible()
        expect(selected).to_be_visible()
        assert card.evaluate("el => el.scrollWidth <= el.clientWidth + 1")

    def palette(kind):
        press(search)
        expect(field).to_be_focused()
        field.fill(labels[kind])
        return page.locator(".palette-row").filter(has_text=labels[kind]).filter(
            has_text="Google 连接" if lang == "zh" else "Google connections")

    for i, kind in enumerate(labels):
        if i:
            page.goto(base + "/#triage")
        press(quick)
        expect(choices.locator("button")).to_have_count(3)
        assert choices.evaluate("el => el.scrollWidth <= el.clientWidth + 1")
        if i == 0:
            draft = page.locator(".input-capture textarea.area")
            draft.fill("private unsent draft")
            expect(choices).to_have_count(0)
            draft.fill("")
            if folder := os.getenv("ORBIT_ACCEPTANCE_DIR"):
                Path(folder).mkdir(parents=True, exist_ok=True)
                page.screenshot(path=Path(folder) / f"{width}-{lang}.png", animations="disabled")
            page.route(status, lambda r: r.fulfill(status=503, json={"detail": "not for display"}))
        press(choices.locator(f"[data-google-kind={kind}]"))
        opened(kind, retry=i == 0)
        # No hash change on the settings page. Each jump must still be consumed.
        other = list(labels)[(i+1) % len(labels)]
        press(palette(other))
        opened(other)

    page.evaluate("localStorage.setItem('orbit.device.no-cache', '1')")
    page.goto(base + "/#triage")
    press(quick)
    expect(page.locator(".input-capture textarea.area")).to_be_visible()
    expect(choices).to_have_count(0)
    page.keyboard.press("Escape")
    expect(palette("mail")).to_have_count(0)
    assert not unexpected and not errors, (unexpected, errors)
    assert ctx.request.get(status).json()["grants"] == []
    print(width, lang, "3 imports, 3 same-page jumps, retry, temporary device, no grants", flush=True)


def main():
    env = {k: os.environ[k] for k in ("PATH", "LANG", "HOME", "TMPDIR") if k in os.environ}
    with patch.dict(os.environ, dict(env, ORBIT_HEARTBEAT_SEC="0"), clear=True):
        base, process, temp = _start_ephemeral_orbit()
    try:
        with sync_playwright() as pw, closing(_launch_browser(pw)) as browser:
            for width, height, lang in [(1440, 900, "zh"), (390, 844, "zh"), (430, 860, "en"), (1120, 860, "en")]:
                with closing(browser.new_context(viewport={"width": width, "height": height},
                            is_mobile=width < 500, has_touch=width < 500, service_workers="block",
                            reduced_motion="reduce", locale=lang)) as ctx:
                    verify(ctx, base, width, lang)
    finally:
        _stop_ephemeral_orbit(process, temp)


if __name__ == "__main__":
    main()
