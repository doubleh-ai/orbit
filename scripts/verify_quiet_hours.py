"""Exercise quiet hours and changed notification targets. Loopback-only disposable accounts."""

from contextlib import closing
import os
from pathlib import Path
import tempfile

from playwright.sync_api import expect, sync_playwright

from verify_history_sync import register
from verify_work_actions import VIEWS, capture
from verify_workspace_sync import ROOT, server


def exercise(ctx, origin, width, lang):
    label = f"{width}-{lang}"
    api = register(ctx, origin, f"quiet{width}{lang}", lang)
    zh = lang == "zh"
    minimal = zh == (width in (390, 1440))
    api("me/preferences", "PATCH", theme="light" if zh else "dark",
        skin="minimal" if minimal else "companion", home_timezone="Asia/Shanghai", quiet_hours="23:00-08:00")
    errors = []
    page = ctx.new_page()
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.route("**/*", lambda r: r.continue_() if r.request.url.startswith(origin + "/") else r.abort())
    page.set_default_timeout(6500)
    page.goto(origin + "/#agents")
    tabs = page.locator(".agent-section-list .seg button")
    tabs.nth(1).click()
    summary = page.locator(".quiet-summary")
    editor = page.locator(".quiet-editor")
    active = editor.get_by_role("switch")
    start, end = [editor.locator('input[type=time]').nth(i) for i in (0, 1)]
    save = editor.locator("button.primary")
    alert = editor.get_by_role("alert")
    next_day = "次日" if zh else "next day"
    path = origin + "/api/me/preferences"

    def state():
        return api("state")["user"]

    def inspect(step):
        assert not page.locator("html,.modal,.quiet-times,.quiet-times label,.quiet-editor,.quiet-summary").evaluate_all(
            "els => els.filter(e=> e.clientWidth && e.scrollWidth > e.clientWidth + 1).map(e=>e.className)")
        for element in [start, end, save]:
            box = element.bounding_box()
            assert box and box["x"] >= 0 and box["x"] + box["width"] <= width and box["height"] >= 39, box
        capture(page, label, step)

    expect(summary).to_contain_text(next_day)
    summary.evaluate("el => el.scrollIntoView({block:'center'})")
    capture(page, label, "summary")
    summary.click()
    expect(active).to_be_checked()
    expect(start).to_have_value("23:00")
    start.fill("08:00")
    expect(save).to_be_disabled()
    expect(alert).to_be_visible()
    start.fill("22:15")
    end.fill("06:45")
    expect(editor).to_contain_text(next_day)
    inspect("overnight")
    page.keyboard.press("Escape")
    expect(editor).to_be_hidden()
    expect(summary).to_be_focused()
    assert state()["quiet_hours"] == "23:00-08:00"

    summary.click()
    start.fill("22:15")
    end.fill("06:45")
    page.route(path, lambda r: r.fulfill(status=503, json={"detail": "test"}), times=1)
    save.click()
    expect(alert).to_be_visible()
    expect(end).to_have_value("06:45")
    expect(save).to_be_enabled()
    assert state()["quiet_hours"] == "23:00-08:00"
    save.click()
    expect(editor).to_be_hidden()
    assert state()["quiet_hours"] == "22:15-06:45"
    page.reload()
    tabs.nth(1).click()
    expect(summary).to_contain_text("06:45")
    summary.click()
    start.fill("12:00")
    end.fill("13:30")
    expect(editor).not_to_contain_text(next_day)

    def change_zone(route):
        api("me/preferences", "PATCH", home_timezone="Asia/Tokyo")
        route.continue_()

    page.route(path, change_zone, times=1)
    with page.expect_response(path) as conflict:
        save.click()
    assert conflict.value.status == 412
    expect(alert).to_contain_text("Asia/Tokyo")
    expect(start).to_be_disabled()
    assert state()["quiet_hours"] == "22:15-06:45"
    inspect("conflict")
    editor.locator("button.primary").click()
    expect(start).to_have_value("12:00")
    expect(end).to_have_value("13:30")
    expect(start).to_be_enabled()
    assert state()["quiet_hours"] == "22:15-06:45"
    save.click()
    expect(summary).to_contain_text("13:30")
    assert state()["quiet_hours"] == "12:00-13:30"
    summary.click()
    active.press("Space")
    expect(start).to_be_hidden()
    save.click()
    expect(summary).to_contain_text("已关闭" if zh else "Off")
    assert state()["quiet_hours"] == ""
    summary.click()
    active.press("Space")
    expect(start).to_have_value("23:00")

    def lose_receipt(route):
        assert route.fetch().ok
        route.abort()

    page.route(path, lose_receipt, times=1)
    save.click()
    expect(editor.get_by_role("status")).to_be_visible()
    expect(editor.locator('button[type=submit]')).to_have_count(0)
    assert state()["quiet_hours"] == "23:00-08:00"
    page.keyboard.press("Escape")
    expect(summary).to_contain_text("23:00")
    # Force a route change between the click and the server guard. No hooks or devices.
    assert not any(c["webhook_url"] for c in api("state")["channels"])
    test_path = origin + "/api/notifications/test-briefing"
    def change_policy(route):
        api("notifications/policy", "PATCH", summary_only=True)
        route.continue_()
    page.route(test_path, change_policy, times=1)
    channels = page.locator(".channels-card")
    with page.expect_response(test_path) as denied:
        channels.locator("button").first.click()
    assert denied.value.status == 412
    expect(channels.get_by_role("alert")).to_contain_text("未发送" if zh else "Nothing was sent")
    assert not api("state")["notification_logs"]
    assert not errors, errors
    print(label, "passed", flush=True)


if __name__ == "__main__":
    dist = Path(os.getenv("ORBIT_ACCEPTANCE_DIST", ROOT / "web/dist"))
    with tempfile.TemporaryDirectory() as tmp, server(dist, Path(tmp)) as origin, sync_playwright() as pw, closing(
            pw.chromium.launch(channel="chrome", headless=True)) as browser:
        for width, height in VIEWS:
            for language in ("zh", "en"):
                with closing(browser.new_context(viewport={"width": width, "height": height}, locale=language,
                             is_mobile=width < 500, has_touch=width < 500, reduced_motion="reduce",
                             service_workers="block")) as context:
                    try:
                        exercise(context, origin, width, language)
                    except Exception:
                        capture(context.pages[-1], f"{width}-{language}", "failed")
                        raise
