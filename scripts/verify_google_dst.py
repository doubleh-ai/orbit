"""Google Calendar fold and gap labels, using local demo grants and synthetic day replies."""
from contextlib import closing
from datetime import datetime
import os
from pathlib import Path
import tempfile

from playwright.sync_api import expect, sync_playwright

from verify_history_sync import register
from verify_workspace_sync import ROOT, server


def verify(ctx, origin, width, zh):
    mobile = width < 500
    zone = "America/New_York"
    api = register(ctx, origin, f"fold{width}", "zh" if zh else "en")
    api("me/preferences", "PATCH", home_timezone=zone, theme="light" if zh else "dark",
        skin="minimal" if width in (390, 1120) else "companion")
    for kind in ("events", "busy"):
        api("google/begin", "POST", kind=kind, demo=True)

    # Test both equal-looking meetings and a 30-minute interval ending at an earlier wall time.
    hours = {
        "2026-11-01": [
            ("01:20-04:00", "01:25-04:00", "01:20 – 01:25 UTC-4"),
            ("01:45-04:00", "01:15-05:00", "01:45 UTC-4 – 01:15 UTC-5"),
            ("01:20-05:00", "01:25-05:00", "01:20 – 01:25 UTC-5"),
            ("10:15-05:00", "10:45-05:00", "10:15 – 10:45"),
        ],
        "2026-03-08": [("01:45-05:00", "03:15-04:00", "01:45 UTC-5 – 03:15 UTC-4")],
    }
    errors = []

    def local(route):
        if not route.request.url.startswith(origin + "/"):
            errors.append("outbound")
            return route.abort()
        if route.request.url != origin + "/api/google/day":
            return route.continue_()
        data = route.request.post_data_json
        day = data["day"]
        assert data["zone"] == zone
        clocks = [(day + "T" + a, day + "T" + b) for a, b, _ in hours[day]]
        if data["details"]:
            route.fulfill(json={"events": [{"start": a, "end": b, "title": "Review"}
                                            for a, b in reversed(clocks)]})
        else:
            route.fulfill(json={"intervals": [[int(datetime.fromisoformat(t).timestamp()) for t in pair]
                                               for pair in clocks]})

    ctx.route("**/*", local)
    page = ctx.new_page()
    page.set_default_timeout(7500)
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.add_init_script("""sessionStorage.setItem("orbit.google.open","1");
        sessionStorage.setItem("orbit.google.kind","busy");sessionStorage.setItem("orbit.focus_agents_tab","time");""")

    def press(control):
        control.tap() if mobile else control.click()

    def check(panel, day, name):
        expect(panel.locator(".tnum")).to_have_text([row[2] for row in hours[day]])
        panel.evaluate("el=>el.scrollIntoView({block:'center'})")
        expect(panel).to_be_in_viewport(ratio=.95)
        assert panel.evaluate("""el => [...el.querySelectorAll('.tnum')].every(item => {
          const b=item.getBoundingClientRect();
          return b.left>=0 && b.right<=innerWidth+1 && item.scrollWidth<=item.clientWidth+1;
        })""")
        if out := os.getenv("ORBIT_ACCEPTANCE_DIR"):
            Path(out).mkdir(parents=True, exist_ok=True)
            page.screenshot(path=Path(out) / f"google-dst-{width}-{name}.png", animations="disabled")

    page.goto(origin + "/#agents")
    settings = page.locator(".orbit-google .og-pane")
    for day in hours:
        settings.locator("input[type=date]").fill(day)
        press(settings.get_by_role("button", name="检查这一天" if zh else "Check this day"))
        check(settings.locator(".og-banner"), day, day)
    press(page.locator(".perch-stage:visible").first)
    page.locator(".dock-composer textarea").fill("2026-11-01 Google 有什么会议？" if zh
                                                else "Show my Google Calendar for 2026-11-01")
    press(page.locator(".dock-send-circle"))
    panel = page.locator('.google-day-reply[data-kind="events"]').last
    press(panel.locator(".google-day-toggle"))
    check(panel, "2026-11-01", "events")
    assert not errors, errors
    print(width, "Google day offsets in settings and Navi passed", flush=True)


if __name__ == "__main__":
    dist = Path(os.getenv("ORBIT_ACCEPTANCE_DIST", ROOT / "web/dist"))
    with tempfile.TemporaryDirectory() as tmp, server(dist, Path(tmp)) as origin, sync_playwright() as pw, \
            closing(pw.chromium.launch(channel="chrome", headless=True)) as browser:
        for width, height, zh in [(390, 844, True), (1440, 900, False), (430, 860, False), (1120, 860, True)]:
            with closing(browser.new_context(viewport={"width": width, "height": height}, has_touch=width < 500,
                    is_mobile=width < 500, service_workers="block", reduced_motion="reduce",
                    locale="zh-CN" if zh else "en-US", timezone_id="America/Los_Angeles")) as ctx:
                verify(ctx, origin, width, zh)
