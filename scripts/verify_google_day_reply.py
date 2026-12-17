"""Private Google day reads from real bilingual Navi turns on a disposable local demo server."""
from contextlib import closing
import os
from pathlib import Path
import tempfile
from urllib.parse import urlsplit

from playwright.sync_api import expect, sync_playwright

from verify_history_sync import register
from verify_workspace_sync import ROOT, server


def verify(ctx, origin, width, zh):
    mobile = width < 500
    api = register(ctx, origin, f"preview{width}", "zh" if zh else "en")
    api("me/preferences", "PATCH", home_timezone="Asia/Shanghai", theme="light" if mobile else "dark",
        skin="minimal" if width in (390, 1120) else "companion")
    errors, queries, updates = [], [], []

    def local(route):
        if not route.request.url.startswith(origin + "/"):
            errors.append("outbound")
            return route.abort()
        route.continue_()

    ctx.route("**/*", local)
    page = ctx.new_page()
    page.set_default_timeout(7500)
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    page.add_init_script("""window.clip=[];
        Object.defineProperty(navigator, 'clipboard', {value: {writeText: async text => clip.push(text)}});
        Object.defineProperty(document, 'hidden', {get:()=>!!window.background});
        window.visibility=value=>{window.background=value;document.dispatchEvent(new Event('visibilitychange'));};
    """)
    day_url = origin + "/api/google/day"
    page.on("request", lambda r: queries.append(r.post_data_json) if r.url == day_url else None)
    page.on("request", lambda r: updates.append(1) if urlsplit(r.url).path == "/api/state" else None)
    page.goto(origin + "/#triage")
    events = page.locator('.google-day-reply[data-kind="events"]').last
    busy = page.locator('.google-day-reply[data-kind="busy"]').last
    picker = page.locator(".perch-stage:visible").first
    title = "Kyoto · review"
    settings = page.locator(".orbit-google")
    mode = page.locator(".conversation-choice")

    def press(control):
        control.tap() if mobile else control.click()

    def ask(text, panel):
        page.locator(".dock-composer textarea").fill(text)
        press(page.locator(".dock-send-circle"))
        expect(panel.locator(".google-day-toggle")).to_have_attribute("aria-expanded", "false", timeout=12000)
        expect(page.locator(".dock-stop-btn")).to_be_hidden()

    def toggle(panel):
        press(panel.locator(".google-day-toggle"))

    def capture(panel, stage):
        panel.evaluate("el=>el.scrollIntoView({block:'center'})")
        expect(panel).to_be_in_viewport(ratio=.95)
        assert panel.evaluate("""el => el.scrollWidth <= el.clientWidth+1 &&
          [...el.querySelectorAll("button,li,bdi")].every(item=>{
            const b=item.getBoundingClientRect();
            return b.left>=0 && b.right<=innerWidth+1 && (item.tagName!=='BUTTON' ||
              ((innerWidth>500 || b.height>=44) && item.contains(document.elementFromPoint(b.x+b.width/2,b.y+b.height/2))));
          })""")
        if folder := os.getenv("ORBIT_ACCEPTANCE_DIR"):
            Path(folder).mkdir(exist_ok=True, parents=True)
            page.screenshot(path=Path(folder) / f"google-day-{width}-{stage}.png", animations="disabled")

    def restricted():
        expect(events.locator("[role=alert]")).to_contain_text("日程详情" if zh else "Event details")
        expect(events).not_to_contain_text(title)

    press(picker)
    ask("2035-01-09 Google 有什么会议？" if zh else "Show my Google Calendar for 2035-01-09", events)
    query = {"day": "2035-01-09", "zone": "Asia/Shanghai", "details": True}
    assert api("state")["messages"][-1]["meta"]["google_day"] == query
    assert not queries
    toggle(events)
    restricted()
    capture(events, "grant")
    press(events.get_by_role("button", name="Google 设置" if zh else "Google settings"))
    expect(settings.locator("[data-kind=events]")).to_have_attribute("aria-pressed", "true")
    press(settings.locator(".og-pane button.primary"))
    expect(settings.locator(".og-pane input[type=date]")).to_be_visible()
    page.goto(origin + "/#triage")
    page.reload()
    press(picker)
    expect(events).to_be_visible()
    assert not queries
    page.route(day_url, lambda r: r.fulfill(status=503, json={"detail": "private-upstream-error"}), times=1)
    toggle(events)
    expect(events.locator("[role=alert]")).to_be_visible()
    expect(events).not_to_contain_text("private-upstream-error")
    press(events.get_by_role("button", name="重试" if zh else "Retry"))
    expect(events).to_contain_text(title)
    expect(events).to_contain_text("19:00 – 19:30")
    def current(kind):
        return next(g["revision"] for g in api("google/status")["grants"] if g["kind"] == kind)
    assert queries == [dict(query, private_preview=True, revision=current("events"))] * 2
    capture(events, "events")
    press(events.locator("..").locator(".answer-copy"))
    assert page.evaluate("clip.length===1 && clip[0].includes('2035-01-09') && !clip[0].includes('Kyoto')")
    assert title not in str(api("state")["messages"])
    assert page.evaluate("""async title=>{
        if (JSON.stringify([localStorage,sessionStorage]).includes(title)) return false;
        for(const key of await caches.keys()){
          const cache=await caches.open(key);
          for(const req of await cache.keys()){
            if(req.url.includes('/api/google/'))return false;
            if(req.url.includes('/api/state') && (await (await cache.match(req)).text()).includes(title))return false;
          }
        }
        return true;
    }""", title)
    page.evaluate("visibility(true)")
    expect(events.locator("li")).to_have_count(0)
    page.evaluate("visibility(false)")
    expect(events.locator("button")).to_have_attribute("aria-expanded", "false")
    assert len(queries) == 2

    # A previous-day start and a meeting spanning midnight use the requested time zone.
    samples = [
        {"title": "Long" * 16, "start": "2035-01-09T15:30:00Z", "end": "2035-01-09T17:00:00Z"},
        {"title": "", "start": "2035-01-09", "end": "2035-01-10"},
        {"title": "Overnight", "start": "2035-01-08T14:00:00Z", "end": "2035-01-08T18:00:00Z"},
    ]
    page.route(day_url, lambda r: r.fulfill(json={"events": samples}), times=1)
    toggle(events)
    rows = events.locator("li")
    expect(rows.first).to_contain_text("全天" if zh else "All day")
    expect(rows.nth(1)).to_contain_text("2035-01-08 22:00 – 02:00")
    expect(rows.last).to_contain_text("23:30 – 2035-01-10 01:00")
    capture(events, "overnight")
    toggle(events)
    page.route(day_url, lambda r: r.fulfill(json={"events": []}), times=1)
    toggle(events)
    expect(events).to_contain_text("未找到日程" if zh else "No events found")
    toggle(events)
    held = []
    page.route(day_url, lambda r: held.append((r, r.fetch())), times=1)
    with page.expect_request(day_url):
        toggle(events)
    expect(events.locator("[role=status]")).to_be_visible()
    press(page.locator(".dock-close-btn"))
    expect(events).to_have_count(0)
    route, response = held.pop()
    route.fulfill(response=response)
    press(picker)
    expect(events.locator("button")).to_have_attribute("aria-expanded", "false")
    assert len(queries) == 5
    toggle(events)
    expect(events).to_contain_text(title)
    press(mode)
    press(page.locator("#conversation-picker button").first)
    expect(events).to_have_count(0)
    press(page.locator(".dock-composer .today-text-link").first)
    expect(events.locator("button")).to_have_attribute("aria-expanded", "false")

    # A second tab pauses the grant while the first is still displaying its preview.
    toggle(events)
    expect(events).to_contain_text(title)
    other = ctx.new_page()
    other.add_init_script("""sessionStorage.setItem("orbit.google.open","1");
      sessionStorage.setItem("orbit.google.kind","events");sessionStorage.setItem("orbit.focus_agents_tab","time");""")
    other.goto(origin + "/#agents")
    other_panel = other.locator(".orbit-google")
    with other.expect_request("**/api/state*"):
        press(other_panel.get_by_role("button", name="暂停" if zh else "Pause", exact=True))
    restricted()
    other.close()
    toggle(events)

    api("google/begin", "POST", kind="busy", demo=True)
    ask("2035-01-09 Google 日历忙闲" if zh else "Show my Google Calendar availability for 2035-01-09", busy)
    n = len(queries)
    start = len(updates)
    toggle(busy)
    expect(busy).to_contain_text("19:00 – 19:30")
    expect(busy).not_to_contain_text(title)
    capture(busy, "busy")
    assert queries[n:] == [dict(query, details=False, private_preview=True, revision=current("busy"))] and len(updates) > start
    page.reload()
    press(picker)
    expect(busy.locator("button")).to_have_attribute("aria-expanded", "false")
    assert len(queries) == n + 1

    # A successful busy check in the connection panel also has to refresh the workspace.
    press(page.locator(".dock-close-btn"))
    page.evaluate("""sessionStorage.setItem("orbit.google.open","1");
      sessionStorage.setItem("orbit.google.kind","busy");sessionStorage.setItem("orbit.focus_agents_tab","time");""")
    page.goto(origin + "/#agents")
    expect(settings.locator("[data-kind=busy]")).to_have_attribute("aria-pressed", "true")
    with page.expect_request("**/api/state*"):
        press(settings.get_by_role("button", name="检查这一天" if zh else "Check this day"))
    expect(settings.locator(".og-pane")).to_contain_text("19:30")
    assert len(queries) == n + 2

    press(picker)
    toggle(busy)
    expect(busy).to_contain_text("19:30")
    if width == 390:
        # No cross-tab signal from another device. Revalidation must fail closed without rereading.
        api("google/manage", "POST", kind="busy", action="pause")
        expect(busy.locator("[role=alert]")).to_contain_text("日历忙闲", timeout=15000)
        expect(busy).not_to_contain_text("19:30")
        assert len(queries) == n + 3
        api("google/manage", "POST", kind="busy", action="resume")
        press(busy.get_by_role("button", name="重试"))
        expect(busy).to_contain_text("19:30")

    # Offline dismissal is immediate. Reconnection cannot read the day again by itself.
    prior = len(queries)
    ctx.set_offline(True)
    try:
        expect(busy.locator("li")).to_have_count(0)
        expect(busy.locator(".google-day-toggle")).to_have_attribute("aria-expanded", "false")
    finally:
        ctx.set_offline(False)
    expect(busy.locator(".google-day-toggle")).to_be_enabled()
    assert len(queries) == prior

    # An old response cannot refresh the five-minute window or claim the day is empty.
    page.route(day_url, lambda r: r.fulfill(json={"checked": 1, "intervals": []}), times=1)
    toggle(busy)
    expect(busy.locator("[role=alert]")).to_be_visible()
    expect(busy.locator("[role=status]")).to_have_count(0)
    press(busy.get_by_role("button", name="重试" if zh else "Retry"))
    expect(busy).to_contain_text("19:30")

    # Another account takes over the shared browser session.
    register(ctx, origin, f"replacement{width}", "en")
    replacement = ctx.new_page()
    replacement.goto(origin + "/#triage")
    expect(replacement.locator(".today-page")).to_be_visible()
    expect(page.locator(".google-day-reply")).to_have_count(0)
    expect(page.locator("body")).not_to_contain_text("19:30")
    assert not errors, errors
    print(width, "demo chat, grants, click-only, privacy, retry, dates, pause, availability refresh, switch passed", flush=True)


def main():
    dist = Path(os.getenv("ORBIT_ACCEPTANCE_DIST", ROOT / "web/dist"))
    with tempfile.TemporaryDirectory() as tmp, server(dist, Path(tmp)) as origin, sync_playwright() as pw, \
            closing(pw.chromium.launch(channel="chrome", headless=True)) as browser:
        for width, height, zh in [(390, 844, True), (1440, 900, False), (430, 860, False), (1120, 860, True)]:
            with closing(browser.new_context(viewport={"width": width, "height": height}, has_touch=width < 500,
                    is_mobile=width < 500, service_workers="block", reduced_motion="reduce",
                    locale="zh-CN" if zh else "en-US", timezone_id="America/Los_Angeles")) as ctx:
                verify(ctx, origin, width, zh)


if __name__ == "__main__":
    main()
