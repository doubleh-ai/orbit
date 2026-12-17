"""A conflict after sending. Two signed-in users on disposable Orbit accounts."""
from contextlib import closing
import os
from pathlib import Path
import tempfile

from playwright.sync_api import expect, sync_playwright

from verify_history_sync import register
from verify_workspace_sync import ROOT, server


def exercise(viewer, host, origin, width, lang, theme, skin):
    output = os.getenv("ORBIT_ACCEPTANCE_DIR")
    zh = lang == "zh"
    owner = register(host, origin, "rowan", lang)
    sender = register(viewer, origin, "guest", lang)
    owner("me/preferences", "PATCH", home_timezone="Asia/Shanghai", theme=theme, skin=skin)
    sender("me/preferences", "PATCH", home_timezone="America/Los_Angeles", theme=theme, skin=skin)
    owner("delegation/grants/guest", "PUT", allow_view_schedule=True, allow_propose=True, schedule_detail_tier="free_busy")
    errors, writes, checks = [], [], []
    page, recipient = viewer.new_page(), host.new_page()
    for tab in (page, recipient):
        tab.on("pageerror", lambda error: errors.append(str(error)))
        tab.set_default_timeout(9000)
        tab.on("request", lambda req: checks.append(req.url) if req.url.endswith("/meeting-result") else None)

    def lose(route):
        response = route.fetch()
        assert response.ok, response.text()
        writes.append(route.request.url)
        route.abort()

    def press(control):
        control.tap() if width < 500 else control.click()

    def capture(tab, control, step):
        expect(control).to_be_visible()
        assert control.evaluate("el => el.scrollWidth <= el.clientWidth + 1")
        assert tab.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
        if output:
            tab.screenshot(path=f"{output}/{width}-{step}.png", animations="disabled")

    def cards():
        return [item for item in owner("state")["triage"] if item.get("meeting_reply")]

    def reveal(tid):
        controls = recipient.locator(".today-decision-actions:has(.meeting-decline)")
        expect(controls).to_have_count(1, timeout=12000)
        if not controls.is_visible():
            press(recipient.locator(f'[data-featured="{tid}"] [aria-controls="today-feature-details"]').first)
        expect(controls).to_be_visible()
        return controls

    day = "2042-04-10"
    topic = "周末骑行" if zh else "Weekend bike ride"
    page.goto(origin + "/#triage")
    press(page.locator(".perch-stage:visible").first)
    field = page.locator(".dock-composer textarea")
    field.fill("@rowan 在 2042-04-10 09:00 有空吗？" if zh else "Is @rowan free at 09:00 on 2042-04-10?")
    press(page.locator(".dock-send-circle"))
    answer = page.locator(".meeting-offer").last
    press(answer.locator(".meeting-choices button").first)
    answer.locator(".meeting-compose input").fill(topic)
    press(answer.locator(".meeting-compose button"))
    status = answer.locator(".meeting-status")
    expect(status).to_have_attribute("data-status", "waiting")
    original, = cards()
    owner("schedule/blocks", "POST", title="Private", date=day, start="09:10", end="10:00")
    recipient.goto(origin + "/#triage")
    controls = reveal(original["id"])
    expect(recipient.locator(".meeting-times")).to_contain_text("18:00–18:30")
    expect(recipient.locator(".meeting-times")).to_contain_text("09:00–09:30")
    capture(recipient, controls, "conflict")
    recipient.route("**/api/triage/*/decide", lose)
    press(controls.locator(".meeting-change"))
    expect(status).to_have_attribute("data-status", "reschedule", timeout=12000)
    expect(recipient.locator(".meeting-change")).to_have_count(0)
    assert not cards()
    today = viewer.new_page()
    today.goto(origin + "/#triage")
    requests = today.locator(".meeting-requests")
    expect(requests).to_contain_text(topic)
    press(requests.locator(".meeting-replace"))
    other = requests.locator(".meeting-alternatives")
    expect(other.locator(".meeting-choices button")).to_have_count(3)
    press(other.locator(".meeting-choices button").first)
    bounds = [button.bounding_box() for button in other.locator("button").all()]
    assert len(bounds) == 5
    for i, box in enumerate(bounds):
        assert box and box["height"] >= (44 if width < 500 else 36)
        assert 0 <= box["x"] and box["x"] + box["width"] <= width
        for other_box in bounds[:i]:
            assert any(box[axis] + box[size] <= other_box[axis] + 1 or other_box[axis] + other_box[size] <= box[axis] + 1
                       for axis, size in [("x", "width"), ("y", "height")])
    other.locator("input").fill("2042-04-11")
    expect(other.locator(".meeting-choices button").first).to_contain_text("09:00–09:30")
    press(other.locator(".meeting-submit button").first)
    today.close()
    assert not cards()
    press(status.locator(".meeting-replace"))
    buttons = status.locator(".meeting-choices button")
    expect(buttons.first).to_contain_text("10:00–10:30")
    press(buttons.first)
    submit = status.locator(".meeting-submit button").last
    expect(submit).to_contain_text("@rowan")
    assert not cards()
    owner("schedule/blocks", "POST", title="Private", date=day, start="10:00", end="10:30")
    press(submit)
    expect(status.locator('[role="alert"]')).to_be_visible()
    expect(buttons.first).to_contain_text("10:30–11:00")
    assert not cards() and "Private" not in answer.inner_text()
    press(buttons.first)
    capture(page, answer, "review")
    page.route("**/api/delegation/meetings/*/replace", lose, times=1)
    press(submit)
    expect(status).to_have_attribute("data-status", "waiting", timeout=12000)
    expect(answer).to_contain_text("10:30–11:00")
    expect(answer).to_contain_text("19:30–20:00")
    expect(answer).not_to_contain_text("09:00–09:30")
    page.reload()
    if not field.is_visible():
        press(page.locator(".perch-stage:visible").first)
    expect(answer).to_contain_text("10:30–11:00")
    fresh, = cards()
    assert original["id"] != fresh["id"] and fresh["meeting_reply"]["title"] == topic
    controls = reveal(fresh["id"])
    expect(recipient.locator(".meeting-times")).to_contain_text("10:30–11:00")
    press(controls.locator(".today-review"))
    expect(recipient.locator(".today-slot-receipt")).to_be_visible()
    expect(status).to_have_attribute("data-status", "accepted", timeout=12000)
    assert not sender("state?schedule_date=2042-04-09")["schedule"]
    press(status.locator("button"))
    expect(status).to_contain_text("已加入我的日历" if zh else "Saved to my calendar")
    mine, = sender("state?schedule_date=2042-04-09")["schedule"]
    assert mine["start"] == "19:30" and not cards()
    capture(page, answer, "confirmed")
    assert not errors and len(writes) == 3 and len(checks) == 2, (errors, writes, checks)
    print(width, lang, skin, theme, "conflict, both dates, cancel, recheck, 3 lost receipts, one replacement, one calendar copy OK", flush=True)


def main():
    dist = Path(os.getenv("ORBIT_ACCEPTANCE_DIST", ROOT / "web/dist"))
    with sync_playwright() as pw, closing(pw.chromium.launch(channel="chrome", headless=True,
            args=["--disable-background-networking", "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1"])) as browser:
        for width, height, lang, theme, skin in ((390, 844, "zh", "light", "companion"),
                (1440, 900, "en", "dark", "minimal"), (430, 860, "en", "dark", "companion"),
                (1120, 860, "zh", "light", "minimal")):
            with tempfile.TemporaryDirectory() as temp, server(dist, Path(temp)) as origin, closing(browser.new_context(
                    viewport={"width": width, "height": height}, is_mobile=width < 500, has_touch=width < 500,
                    service_workers="block", locale=lang, reduced_motion="reduce")) as viewer, closing(browser.new_context(
                    viewport={"width": width, "height": height}, is_mobile=width < 500, has_touch=width < 500,
                    service_workers="block", locale=lang, reduced_motion="reduce")) as host:
                exercise(viewer, host, origin, width, lang, theme, skin)


if __name__ == "__main__":
    main()
