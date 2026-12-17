"""Exercise account handoff, local drafts, and preference receipts on isolated data.

Run after building web/dist. Optional screenshots use ORBIT_SESSION_SHOTS.
"""
import os
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from playwright.sync_api import expect, sync_playwright

from ui_viewport_gate import _launch_browser, _start_ephemeral_orbit, _stop_ephemeral_orbit


def capture(page, name):
    if folder := os.getenv("ORBIT_SESSION_SHOTS"):
        root = Path(folder)
        root.mkdir(exist_ok=True, parents=True)
        page.screenshot(path=root / f"{name}-{page.viewport_size['width']}.png", animations="disabled")


def sign_out(page):
    if page.viewport_size["width"] < 640:
        page.locator(".topbar-more-btn").click()
        page.locator('[data-action="signout"]').click()
    else:
        page.locator('.rail button[aria-label="退出登录"],.rail button[aria-label="Sign out"]').click()


def skin_toggle(page):
    if page.viewport_size["width"] < 640:
        page.locator(".topbar-more-btn").click()
        page.locator('[data-action="skin"]').click()
    else:
        page.locator(".topbar .skin-btn").click()


def fail(route):
    route.fulfill(status=503, json={"detail": "test only"})


def load_draft(page, content):
    page.locator(".perch-stage").first.click()
    draft = page.locator(".dock-composer textarea")
    if content:
        draft.fill(content)
    expect(draft).to_have_value(content)
    page.locator(".dock-close-btn").click()
    expect(draft).to_be_hidden()


def account_flow(ctx, base, width):
    errors = []
    page = ctx.new_page()
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.set_default_timeout(6500)
    me = ctx.request.post(base + "/api/auth/register", data={
        "username": f"local{width}", "password": "test-pass-0427", "display_name": "Orbit QA", "locale": "zh",
    }).json()
    uid = me["user"]["id"]
    html = page.locator("html")
    state = "**/api/state"
    page.route(state, fail, times=1)
    page.goto(base + "/#agents")
    expect(page.locator(".session-recovery")).to_be_visible()
    expect(page.locator(".login-form")).to_have_count(0)
    capture(page, "unavailable")
    page.locator(".session-recovery button").click()
    expect(page.locator(".agent-section-list")).to_be_visible()
    print(width, "initial state failure + retry", flush=True)

    def profile():
        return ctx.request.get(base + "/api/me").json()["user"]

    prefs = "**/api/me/preferences"
    page.route(prefs, fail, times=1)
    skin_toggle(page)
    expect(page.locator(".toast")).to_contain_text("未能确认保存")
    expect(html).to_have_attribute("data-skin", "companion")
    assert profile()["skin"] == "companion"
    capture(page, "reverted")
    delayed = []
    page.route(prefs, lambda route: delayed.append(route), times=1)
    with page.expect_request(prefs):
        skin_toggle(page)
    expect(html).to_have_attribute("data-skin", "minimal")
    skin_toggle(page)
    expect(html).to_have_attribute("data-skin", "companion")
    with page.expect_response(lambda r: r.url.endswith("/api/me/preferences") and
                              r.request.post_data_json == {"skin": "companion"}):
        delayed.pop().continue_()
    page.reload()
    expect(page.locator(".agent-section-list")).to_be_visible()
    expect(html).to_have_attribute("data-skin", "companion")
    assert profile()["skin"] == "companion"
    page.locator(".agent-section-list").get_by_role("tab", name="时区与通知").click()
    page.get_by_role("tab", name="仅固定当前设备").click()
    page.get_by_role("tab", name="简约办公").click()
    page.get_by_role("tab", name="温润纸感").click()
    page.reload()
    expect(page.locator(".agent-section-list")).to_be_visible()
    expect(html).to_have_attribute("data-skin", "minimal")
    expect(html).to_have_attribute("data-minimal-tone", "stone")
    assert (profile()["skin"], profile()["minimal_tone"]) == ("companion", "graphite")
    page.locator(".agent-section-list").get_by_role("tab", name="时区与通知").click()
    page.get_by_role("tab", name="跟随账号多端同步").click()
    expect(html).to_have_attribute("data-skin", "companion")
    expect(html).to_have_attribute("data-minimal-tone", "graphite")
    print(width, "failed, consecutive, device-only and restore preferences", flush=True)

    # Another tab is already displaying this account, including a private draft.
    page.goto(base + "/#triage")
    page.reload()
    expect(page.locator(".today-page")).to_be_visible()
    other = ctx.new_page()
    other.goto(base + "/#triage")
    other.locator(".perch-stage").first.click()
    secret = "QA draft for the first account"
    other.locator(".dock-composer textarea").fill(secret)
    # Keep a private import in review in a third tab through the logout.
    review = ctx.new_page()
    review.goto(base + "/#triage")
    quick = review.locator(".today-heading-actions").get_by_role("button", name="快捷导入")
    quick.click()
    intake = review.locator(".input-capture")
    initial = "First account only · QA301"
    intake.locator("textarea").fill(initial)
    intake.get_by_role("button", name="核对收录位置").click()
    expect(intake.locator(".input-route")).to_be_visible()
    page.bring_to_front()
    page.reload()
    sign_out(page)
    confirm = page.locator(".session-actions .btn.danger")
    expect(confirm).to_be_visible()
    capture(page, "draft-warning")
    page.keyboard.press("Escape")
    expect(confirm).to_be_hidden()
    load_draft(page, secret)
    page.route("**/api/auth/logout", fail, times=1)
    sign_out(page)
    confirm.click()
    expect(page.locator(".session-detail[role=alert]")).to_contain_text("未能确认退出")
    capture(page, "signout-failure")
    assert profile()["id"] == uid
    page.keyboard.press("Escape")
    page.reload()
    load_draft(page, secret)
    print(width, "draft protected on cancel / sign-out 503 / reload", flush=True)
    sign_out(page)
    confirm.click()
    expect(page.locator(".login-demo-btn")).to_be_visible()
    expect(other.locator(".login-demo-btn")).to_be_visible()
    expect(other.locator(".dock-composer")).to_have_count(0)
    expect(review.locator(".login-demo-btn")).to_be_visible()
    expect(intake).to_have_count(0)
    assert ctx.request.get(base + "/api/me").status == 401
    assert not page.evaluate("""prefix => Object.keys(localStorage).some(k=>k.startsWith(prefix))""",
                             f"orbit.chat.draft.{uid}.")
    page.locator(".login-demo-btn").click()
    expect(page.locator(".today-page")).to_be_visible()
    assert profile()["id"] != uid
    load_draft(page, "")
    expect(other.locator(".session-recovery")).to_be_visible()
    other.locator(".session-recovery button").click()
    expect(other.locator(".today-page")).to_be_visible()
    load_draft(other, "")
    expect(review.locator(".session-recovery")).to_be_visible()
    review.locator(".session-recovery button").click()
    expect(review.locator(".today-page")).to_be_visible()
    expect(intake).to_have_count(0)
    quick.click()
    expect(intake.locator("textarea")).to_have_value("")
    expect(intake.locator(".input-route")).to_have_count(0)
    expect(intake).not_to_contain_text(initial)
    print(width, "quick import review cleared on sibling logout and different login", flush=True)
    assert not errors, errors
    print(width, "two tabs + sign-out + account switch", flush=True)


def offline_flow(ctx, base):
    # Use the actual service worker and cache, not a network mock.
    page = ctx.new_page()
    page.goto(base)
    page.locator(".login-demo-btn").click()
    expect(page.locator(".today-page")).to_be_visible()
    page.evaluate("navigator.serviceWorker.ready.then(()=>true)")
    page.reload()
    expect(page.locator(".today-page")).to_be_visible()
    assert page.evaluate("!!navigator.serviceWorker.controller")
    ctx.set_offline(True)
    page.reload()
    expect(page.locator(".today-page")).to_be_visible()
    sign_out(page)
    expect(page.locator(".session-detail[role=alert]")).to_be_visible()
    ctx.set_offline(False)
    page.locator(".session-actions .btn.primary").click()
    expect(page.locator(".login-demo-btn")).to_be_visible()
    assert ctx.request.get(base + "/api/me").status == 401
    ctx.set_offline(True)
    page.reload()
    expect(page.locator(".session-recovery")).to_be_visible()
    expect(page.locator(".today-page")).to_have_count(0)
    print("service worker offline reboot, interrupted sign-out, reconnect and cache purge", flush=True)


def main():
    env = {k: os.environ[k] for k in ("PATH", "LANG", "HOME", "TMPDIR") if k in os.environ}
    with patch.dict(os.environ, dict(env, ORBIT_HEARTBEAT_SEC="0"), clear=True):
        base, process, temp = _start_ephemeral_orbit()
    try:
        with sync_playwright() as pw, closing(_launch_browser(pw)) as browser:
            for width, height in [(1440, 900), (390, 844)]:
                with closing(browser.new_context(viewport={"width": width, "height": height}, has_touch=width < 500,
                            is_mobile=width < 500, service_workers="block", reduced_motion="reduce", locale="zh-CN")) as ctx:
                    account_flow(ctx, base, width)
            with closing(browser.new_context(locale="zh-CN", viewport={"width": 390, "height": 844})) as ctx:
                offline_flow(ctx, base)
    finally:
        _stop_ephemeral_orbit(process, temp)


if __name__ == "__main__":
    main()
