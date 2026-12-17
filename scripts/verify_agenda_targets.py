"""Probe both ends of Today agenda actions in isolated Chrome, with and without Navi."""

from contextlib import closing
import os
from pathlib import Path
import tempfile
from urllib.parse import urlsplit

from playwright.sync_api import expect, sync_playwright
from verify_workspace_sync import ROOT, server


CASES = [
    *((w, h, "zh", "companion") for w, h in
      [(1440, 900), (1120, 860), (1280, 800), (1536, 860), (974, 885), (390, 844)]),
    (1440, 900, "zh", "minimal"), (1280, 800, "en", "companion"), (390, 844, "en", "minimal"),
]

POINTS = """row => ['small','svg'].map(tag => {
  const r = row.querySelector(tag).getBoundingClientRect();
  const x = r.x+r.width/2, y = r.y+r.height/2, node = document.elementFromPoint(x,y);
  return {tag, x, y, hit:row.contains(node) ? 'row' : node?.closest('.companion-perch')
    ? 'perch' : node?.closest('button,nav,header')?.className || 'offscreen'};
})"""


def check(ctx, origin, width, height, lang, skin):
    user = ctx.request.post(origin + "/api/auth/demo").json()
    assert ctx.request.patch(origin + "/api/me/preferences", headers={"X-Orbit-CSRF": user["csrf"]},
                             data={"locale": lang, "skin": skin, "theme": "light"}).ok
    errors = []

    def local_only(route):
        if not route.request.url.startswith(origin + "/"):
            return route.abort()
        if urlsplit(route.request.url).path == "/api/state":
            response = route.fetch()
            data = response.json()
            # Keep the demo morning appointments available on evening runs.
            data["timezones"]["home"]["local_time"] = "08:00"
            return route.fulfill(response=response, json=data)
        route.continue_()

    page = ctx.new_page()
    page.set_default_timeout(4500)
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    page.route("**/*", local_only)
    page.goto(origin + "/#triage", wait_until="domcontentloaded")
    rows = page.locator(".today-agenda-row")
    expect(rows).to_have_count(2)
    launcher = page.locator(".perch-stage:visible").first
    expect(launcher).to_be_visible()
    scroller = page.locator(".main-scroll")
    prefix = f"{width}x{height} {lang} {skin}"
    for phase in ("initial", "scrolled", "closed"):
        if phase == "scrolled":
            scroller.evaluate("el => el.scrollTop = el.scrollHeight")
        elif phase == "closed":
            scroller.evaluate("el => el.scrollTop = 0")
            launcher.click()
            page.locator(".dock-close-btn").click()
            expect(launcher).to_be_visible()
        page.evaluate("() => new Promise(ok => requestAnimationFrame(() => requestAnimationFrame(ok)))")
        for i in range(2):
            row = rows.nth(i)
            if row.evaluate("""el => {
                const r=el.getBoundingClientRect(), c=el.closest('.main-scroll').getBoundingClientRect();
                const y = r.top + r.height / 2;
                return y < c.top || y >= c.bottom;
            }"""):
                row.evaluate("el => el.scrollIntoView({block:'center', behavior:'instant'})")
                page.evaluate("() => new Promise(ok => requestAnimationFrame(() => requestAnimationFrame(ok)))")
            for point in row.evaluate(POINTS):
                if point["hit"] != "row":
                    errors.append(f"{phase} row{i+1} {point['tag']} ({point['x']:.0f},{point['y']:.0f}) → {point['hit']}")
    if not errors:
        row = rows.last
        title = row.locator("span").inner_text()
        tip = row.evaluate(POINTS)[1]
        click = page.touchscreen.tap if width < 500 else page.mouse.click
        click(tip["x"], tip["y"])
        page.wait_for_url("**/#schedule")
        expect(page.locator(".blk-title-button:focus")).to_contain_text(title)
    print(prefix, "FAIL " + " | ".join(errors) if errors else "PASS 12 targets and calendar focus", flush=True)
    return len(errors)


if __name__ == "__main__":
    dist = Path(os.getenv("ORBIT_ACCEPTANCE_DIST", ROOT / "web/dist"))
    with tempfile.TemporaryDirectory() as tmp, server(dist, Path(tmp)) as base, sync_playwright() as pw, closing(
            pw.chromium.launch(channel="chrome", headless=True)) as browser:
        failed = 0
        for w, h, lang, skin in CASES:
            with closing(browser.new_context(viewport={"width": w, "height": h}, is_mobile=w < 500,
                         has_touch=w < 500, service_workers="block", reduced_motion="reduce")) as ctx:
                failed += check(ctx, base, w, h, lang, skin)
        assert not failed, f"{failed} blocked agenda targets or page errors"
