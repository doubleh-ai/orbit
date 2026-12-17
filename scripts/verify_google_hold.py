"""Verify the closed Google UI against an isolated demo with synthetic local grants."""
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

from playwright.sync_api import expect, sync_playwright

from ui_viewport_gate import _launch_browser
from verify_workspace_sync import ROOT, server


def verify(ctx, base, width, lang, theme, skin):
    auth = ctx.request.post(base + "/api/auth/demo").json()
    assert ctx.request.patch(base + "/api/me/preferences", headers={"X-Orbit-CSRF": auth["csrf"]},
                             data={"locale": lang, "theme": theme, "skin": skin}).ok
    google = base + "/api/google/"
    status = ctx.request.get(google + "status").json()
    assert status["demo"] and not status["grants"]
    status.update(configured=True, picker=True)
    unexpected, mutations, errors = [], [], []

    def guard(route):
        req = route.request
        if req.url == google + "status" and req.method == "GET":
            return route.fulfill(json=status)
        if req.url == google + "manage" and req.method == "POST":
            mutations.append(req.post_data_json)
            status.update(grants=[], email="")
            return route.fulfill(json={"ok": True})
        if not req.url.startswith(base + "/") or req.url.startswith(google):
            unexpected.append((req.method, req.url.split("?")[0]))
            return route.abort()
        route.continue_()

    ctx.route("**/*", guard)
    page = ctx.new_page()
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    page.on("popup", lambda _: errors.append("unexpected popup"))
    page.set_default_timeout(8000)
    mobile, zh = width < 500, lang == "zh"
    card = page.get_by_test_id("google-connections")
    row = card.locator(".og-summary")
    revoke = card.get_by_role("button", name="断开整个账号" if zh else "Disconnect account")

    def press(node):
        node.tap() if mobile else node.click()

    def closed():
        expect(row).to_be_visible()
        expect(row).to_be_disabled()
        expect(row).to_have_css("cursor", "default")
        expect(row).to_contain_text("暂未开放" if zh else "Not available yet")
        expect(row.locator("svg")).to_have_count(1)
        expect(card.locator(".og-nav, .og-grid, .og-pane")).to_have_count(0)
        expect(page).to_have_url(base + "/#agents")
        assert card.evaluate("el => el.scrollWidth <= el.clientWidth + 1")
        assert not page.evaluate("() => ['kind','result','open'].some(k => sessionStorage.getItem('orbit.google.'+k))")

    page.add_init_script("""{
        sessionStorage.setItem('orbit.google.kind','files');
        sessionStorage.setItem('orbit.google.open','1');
        sessionStorage.setItem('orbit.google.result','google_connected');
    }""")
    page.goto(base + "/#agents?google=busy")
    closed()
    expect(revoke).to_have_count(0)
    box = row.bounding_box()
    assert box and box["x"] >= 0 and box["x"] + box["width"] <= width + 1
    center = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2
    (page.touchscreen.tap if mobile else page.mouse.click)(*center)
    row.evaluate("el => { el.focus(); el.click(); }")
    expect(row).not_to_be_focused()
    closed()

    status.update(email="sample@example.invalid", grants=[{
        "kind": "busy", "paused": 0, "until": 0, "last_used": 0, "session": False, "revision": "a" * 24,
    }])
    for section in ("events", "calendar", "files", "mail"):
        page.goto(base + "/#agents?google=" + section)
        closed()
        page.reload()
        closed()
        expect(revoke).to_be_enabled()
    zones = page.locator(".settings-zones")
    expect(zones.locator(".select-btn").first).to_be_enabled()
    press(zones.locator(".btn.ghost[aria-expanded]"))
    expect(zones.locator("input[readonly]")).to_be_visible()
    press(revoke)
    press(card.get_by_role("button", name="取消" if zh else "Cancel"))
    assert not mutations and not unexpected
    press(revoke)
    press(card.get_by_role("button", name="确认断开并清除缓存" if zh else "Disconnect and clear cache"))
    expect(revoke).to_have_count(0)
    expect(card).to_contain_text("已断开 Google" if zh else "Google disconnected")
    assert mutations == [{"action": "disconnect", "revision": status["access_revision"]}]

    page.goto(base + "/#triage")
    press(page.locator(".today-heading-actions .btn"))
    expect(page.locator("[data-google-kind]")).to_have_count(0)
    expect(page.locator(".input-capture textarea.area")).to_be_editable()
    press(page.get_by_role("button", name="手动分享单封邮件" if zh else "Paste a single message"))
    paste = page.locator(".og-mail-review textarea")
    paste.fill("Example receipt")
    expect(paste).to_have_value("Example receipt")
    page.keyboard.press("Escape")
    expect(page.locator(".input-capture textarea.area")).to_be_editable()
    page.keyboard.press("Escape")
    press(page.locator(".cmd-btn"))
    page.locator(".palette-in input").fill("google")
    expect(page.locator(".palette-row").filter(has_text="Google 连接" if zh else "Google connections")).to_have_count(0)
    page.keyboard.press("Escape")

    press(page.locator(".perch-stage:visible").first)
    page.locator(".dock-composer textarea").fill(
        "2035-01-09 Google 有什么会议？" if zh else "Show my Google Calendar for 2035-01-09")
    press(page.locator(".dock-send-circle"))
    expect(page.locator(".msg.agent").last).to_contain_text(
        "Google 日历暂未开放" if zh else "Google Calendar is unavailable", timeout=15000)
    expect(page.locator(".google-day-toggle")).to_have_count(0)
    assert not errors and not unexpected and len(mutations) == 1, (errors, unexpected, mutations)
    print(width, lang, theme, skin, "5 links, grants, revoke, ICS, import, search and Navi passed", flush=True)


def main():
    with TemporaryDirectory(prefix="orbit-google-hold-") as tmp, server(ROOT / "web/dist", Path(tmp)) as base:
        with sync_playwright() as pw, closing(_launch_browser(pw)) as browser:
            for width, height, lang, theme, skin in (
                (1440, 900, "zh", "light", "companion"), (390, 844, "en", "dark", "minimal"),
                (1120, 860, "en", "light", "minimal"), (430, 860, "zh", "dark", "companion"),
            ):
                with closing(browser.new_context(viewport={"width": width, "height": height},
                             is_mobile=width < 500, has_touch=width < 500, service_workers="block",
                             reduced_motion="reduce", locale=lang)) as ctx:
                    verify(ctx, base, width, lang, theme, skin)


if __name__ == "__main__":
    main()
