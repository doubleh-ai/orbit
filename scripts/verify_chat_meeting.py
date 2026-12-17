"""Send a chosen opening from Navi using only two disposable local accounts."""
from contextlib import closing
import os
from pathlib import Path
import tempfile

from playwright.sync_api import expect, sync_playwright

from verify_history_sync import register
from verify_workspace_sync import ROOT, server


def exercise(viewer, host, origin, width, lang, theme, skin):
    mobile = width < 500
    me = register(viewer, origin, "guest", lang)
    owner = register(host, origin, "rowan", lang)
    dual = width in (390, 1440)
    owner("me/preferences", "PATCH", home_timezone="Asia/Shanghai", theme=theme, skin=skin)
    me("me/preferences", "PATCH", home_timezone="America/Los_Angeles" if dual else "Asia/Shanghai",
       theme=theme, skin=skin)
    owner("delegation/grants/guest", "PUT", allow_view_schedule=True,
          allow_propose=True, schedule_detail_tier="free_busy")
    before = len(owner("state")["triage"])
    page = viewer.new_page()
    page.set_default_timeout(8000)
    errors, sent = [], []
    page.on("pageerror", lambda error: errors.append(str(error)))

    def observe(route):
        if not route.request.url.startswith(origin + "/"):
            return route.abort()
        if route.request.url.endswith("/meeting-proposal"):
            sent.append(route.request.post_data_json)
            response = route.fetch()
            if response.status == 201:
                # Commit really happened, but the connection closed before acknowledgement.
                return route.abort()
            return route.fulfill(response=response)
        return route.continue_()

    viewer.route("**/*", observe)
    press = lambda control: control.tap() if mobile else control.click()
    composer = page.locator(".dock-composer textarea")
    answer = page.locator(".meeting-offer").last
    times = answer.locator(".meeting-choices button")
    title = answer.locator(".meeting-compose input")
    submit = answer.locator(".meeting-compose button")
    output = os.getenv("ORBIT_ACCEPTANCE_DIR")

    def capture(step):
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
        assert answer.evaluate("el => el.scrollWidth <= el.clientWidth + 1")
        if output:
            Path(output).mkdir(parents=True, exist_ok=True)
            page.screenshot(path=f"{output}/{width}-{step}.png", animations="disabled")

    page.goto(origin + "/#triage")
    press(page.locator(".perch-stage:visible").first)
    composer.fill("@rowan 在 2042-04-10 09:00 有空吗？" if lang == "zh"
                  else "Is @rowan free at 09:00 on 2042-04-10?")
    press(page.locator(".dock-send-circle"))
    expect(times).to_have_count(3, timeout=12000)
    expect(times.first).to_contain_text("09:00–09:30")
    if dual:
        expect(times.first).to_contain_text("18:00–18:30")
    assert not sent
    capture("choices")
    press(times.first)
    expect(title).to_be_focused()
    expect(submit).to_be_disabled()
    topic = "周末骑行" if lang == "zh" else "Plan the weekend ride"
    title.fill(topic)
    expect(submit).to_contain_text("@rowan")
    capture("review")
    owner("schedule/blocks", "POST", title="Secret", date="2042-04-10", start="09:10", end="09:20")
    press(submit)
    expect(times.first).to_be_disabled()
    expect(title).to_have_value(topic)
    assert len(owner("state")["triage"]) == before and "Secret" not in answer.inner_text()
    press(times.nth(1))
    expect(title).to_have_value(topic)
    press(submit)
    expect(answer.locator(".meeting-result")).to_contain_text(topic)
    expect(answer).to_contain_text("09:30–10:00")
    assert sent == [{"slot_index": i, "title": topic} for i in (0, 1)]
    triage = owner("state")["triage"]
    assert len(triage) == before + 1 and topic in str(triage) and "09:30–10:00" in str(triage)
    capture("sent")
    page.reload()
    if not composer.is_visible():
        press(page.locator(".perch-stage:visible").first)
    expect(answer.locator(".meeting-result")).to_contain_text(topic)
    expect(times).to_have_count(0)
    assert not errors and len(sent) == 2, (errors, sent)
    status = answer.locator(".meeting-status")
    expect(status).to_have_attribute("data-status", "waiting")
    recipient = host.new_page()
    recipient.on("pageerror", lambda error: errors.append(str(error)))
    recipient.goto(origin + "/#triage")
    card, = [item for item in triage if item["kind"] == "delegated_schedule"]
    tid = card["id"]
    controls = recipient.locator(".today-decision-actions:has(.meeting-decline)")
    expect(controls).to_have_count(1)
    if not controls.is_visible():
        press(recipient.locator(f'[data-featured="{tid}"] [aria-controls="today-feature-details"]').first)
    expect(controls).to_be_visible()
    expect(recipient.locator(".meeting-reply-note")).to_contain_text("@guest")
    if output:
        recipient.screenshot(path=f"{output}/{width}-incoming.png", animations="disabled")
    assert controls.evaluate("el => el.scrollWidth <= el.clientWidth + 1")
    slots = recipient.locator(".meeting-times")
    expect(slots).to_contain_text("09:30–10:00")
    expect(slots.locator("strong")).to_have_count(2 if dual else 1)
    if dual:
        expect(slots).to_contain_text("18:30–19:00")
    more = controls.locator(".meeting-options")
    expect(controls.locator("button")).to_have_count(3)
    press(more)
    expect(controls.locator("button")).to_have_count(6)
    assert controls.evaluate("el => el.scrollWidth <= el.clientWidth + 1")
    press(more)
    expect(controls.locator("button")).to_have_count(3)
    with recipient.expect_response(origin + f"/api/triage/{tid}/decide") as response:
        press(controls.locator(".today-review" if dual else ".meeting-decline"))
    assert response.value.ok
    result = response.value.json()
    # No reload on the sender side. The explicit decision must reach the original chat via state sync.
    expect(status).to_have_attribute("data-status", "accepted" if dual else "declined", timeout=12000)
    capture("confirmed" if dual else "declined")
    if dual:
        mine = lambda: me("state?schedule_date=2042-04-09")["schedule"]
        assert not mine()
        lost = []

        def lose_add(route):
            saved = route.fetch()
            assert saved.ok
            lost.append(saved.json()["id"])
            route.abort()

        page.route("**/api/delegation/meetings/*/add", lose_add, times=1)
        press(status.locator("button"))
        added = "已加入我的日历" if lang == "zh" else "Saved to my calendar"
        expect(status).to_contain_text(added)
        block, = mine()
        assert lost == [block["id"]] and (block["start"], block["end"]) == ("18:30", "19:00")
        capture("saved")
        page.reload()
        if not composer.is_visible():
            press(page.locator(".perch-stage:visible").first)
        expect(status).to_contain_text(added)
        owner(f"schedule/blocks/{result['block_id']}", "PATCH", start="12:13", end="12:43")
        expect(status).to_have_attribute("data-status", "changed", timeout=12000)
        assert "12:13" not in answer.inner_text() and mine() == [block]
        press(status.locator("button"))
        expect(page).to_have_url(origin + "/#schedule")
        expect(composer).not_to_be_visible()
        expect(page.locator("main")).to_contain_text(topic)
    else:
        owner(f"trash/{result['trash_id']}/restore", "POST")
        expect(status).to_have_attribute("data-status", "waiting", timeout=12000)
        press(status.locator(".meeting-withdraw"))
        expect(status.locator("button")).to_have_count(2)
        press(status.locator("button").last)
        expect(status).to_have_attribute("data-status", "withdrawn")
        expect(controls).to_have_count(0, timeout=12000)
    assert not errors and len(sent) == 2, (errors, sent)
    print(width, lang, theme, skin, "conflict, lost send, refresh, live reply,",
          "lost add, changed, view calendar" if dual else "decline, undo, withdraw", "OK", flush=True)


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
