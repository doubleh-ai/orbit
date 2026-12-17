"""Rapid day switching must leave the latest failed day retryable in local Chrome."""

from contextlib import closing
from datetime import date, timedelta
import os
from pathlib import Path
import tempfile

from playwright.sync_api import expect, sync_playwright

from verify_history_sync import register
from verify_page_loading import capture
from verify_workspace_sync import ROOT, server


def exercise(ctx, origin, width):
    mobile = width < 500
    api = register(ctx, origin, f"days{width}", "zh" if mobile else "en")
    today = date.fromisoformat(api("state")["today"])
    first, second = (today + timedelta(days=i) for i in (1, 2))
    for day, title in ((first, "Earlier day"), (second, "Selected day")):
        api("schedule/blocks", "POST", title=title, date=day.isoformat(), start="09:00", end="10:00")

    page = ctx.new_page()
    page.set_default_timeout(6000)
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.goto(origin + "/#schedule")
    timeline = page.locator(".tl-wrap")
    expect(timeline).to_be_visible()
    next_day = page.locator(".schedule-date-control:visible > button").last
    selected = page.locator(".schedule-date-handle:visible")
    missing = page.locator(".schedule-day-missing")
    retry = missing.get_by_role("button", name="重试" if mobile else "Retry", exact=True)
    reconnect = page.get_by_role("button", name="重新连接" if mobile else "Reconnect", exact=True)

    def press(button):
        button.tap() if mobile else button.click()

    def check_retry():
        expect(selected).to_contain_text(f"{second:%m-%d}")
        expect(missing).to_contain_text(second.isoformat())
        expect(missing).to_have_attribute("aria-busy", "false")
        expect(timeline).to_have_count(0)
        expect(retry).to_be_enabled()
        expect(reconnect).to_be_visible()

    # Hold a successful response for B. C fails before the browser receives B.
    url_b = origin + f"/api/state?schedule_date={first}"
    url_c = origin + f"/api/state?schedule_date={second}"
    held = []
    page.route(url_b, lambda route: held.append(route), times=1)
    page.route(url_c, lambda route: route.fulfill(status=503, json={"detail": "busy"}))
    with page.expect_request(url_b):
        press(next_day)
    expect(missing).to_have_attribute("aria-busy", "true")
    reply = held[0].fetch()
    assert reply.ok and reply.json()["schedule_date"] == first.isoformat()
    with page.expect_response(url_c):
        press(next_day)
    check_retry()
    with page.expect_response(url_b) as delayed:
        held[0].fulfill(response=reply)
    delayed.value.finished()
    # Let the late response and any resulting render finish before checking C.
    page.evaluate("() => new Promise(done => requestAnimationFrame(() => requestAnimationFrame(done)))")
    capture(page, "late-day")
    check_retry()

    # A second failure should still give feedback without losing the retry action.
    with page.expect_response(url_c):
        press(retry)
    expect(missing).to_contain_text("仍未收到" if mobile else "still hasn’t synced")
    check_retry()
    if not mobile:
        expect(retry).to_be_focused()
    page.unroute(url_c)
    with page.expect_response(url_c) as fresh:
        press(retry)
    assert fresh.value.ok and fresh.value.json()["schedule_date"] == second.isoformat()
    expect(timeline).to_contain_text("Selected day")
    expect(timeline).not_to_contain_text("Earlier day")
    expect(selected).to_contain_text(f"{second:%m-%d}")
    expect(missing).to_have_count(0)
    expect(reconnect).to_have_count(0)
    assert not errors, errors
    capture(page, "day-retried")
    print(width, "PASS late B cannot hide retry for C, selected day recovered", flush=True)


if __name__ == "__main__":
    dist = Path(os.getenv("ORBIT_ACCEPTANCE_DIST", ROOT / "web/dist"))
    with tempfile.TemporaryDirectory() as tmp, server(dist, Path(tmp)) as origin, sync_playwright() as pw, closing(
            pw.chromium.launch(channel="chrome", headless=True)) as browser:
        for width, height in ((1440, 900), (390, 844), (1120, 860), (430, 860)):
            with closing(browser.new_context(viewport={"width": width, "height": height}, is_mobile=width < 500,
                         has_touch=width < 500, service_workers="block", reduced_motion="reduce")) as ctx:
                ctx.route("**/*", lambda r: r.continue_() if r.request.url.startswith(origin + "/") else r.abort())
                exercise(ctx, origin, width)
