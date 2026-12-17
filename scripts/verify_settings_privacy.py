"""Verify subscription and hook privacy in both local snapshot writers.

Run .venv/bin/python scripts/verify_settings_privacy.py, optionally with ORBIT_ACCEPTANCE_DIST.
Only isolated local accounts are used. The clipboard is replaced before the app starts.
"""
from contextlib import closing
import os
from pathlib import Path
import tempfile
from urllib.parse import urlsplit

from playwright.sync_api import expect, sync_playwright

from verify_history_sync import register
from verify_workspace_sync import ROOT, server


# Return flags only. No subscription token, hook, CSRF value or response body in the log.
INSPECT = """async ([path, hook, uid]) => {
    const flags = [];
    for (const name of await caches.keys()) {
        const c = await caches.open(name);
        for (const req of await c.keys()) {
            const u = new URL(req.url);
            if (!['/api/me', '/api/state'].includes(u.pathname)) continue;
            const text = await (await c.match(req)).text();
            const data = JSON.parse(text);
            const key = u.pathname.slice(5) + (u.searchParams.has('schedule_date') ? '-dated' : '')
                + (u.searchParams.has('worker') ? '-worker' : '');
            flags.push({key, account: data.user?.id === uid,
                        feed: !!data.user?.ics_path || text.includes(path),
                        hook: !!data.channels?.some(c => c.webhook_url) || text.includes(hook)});
        }
    }
    return flags;
}"""


def exercise(ctx, origin, width, worker):
    label = f"{width} SW={worker}"
    api = register(ctx, origin, f"privacy{width}{int(worker)}", "zh")
    channel = next(c for c in api("state")["channels"] if c["label"] == "WeCom")
    hook = "https://example.invalid/never-deliver"
    api(f"channels/{channel['id']}", "PATCH", webhook_url=hook)
    live = api("state")
    user = live["user"]
    path = user["ics_path"]
    assert path.endswith(".ics") and api("me")["user"]["ics_path"] == path
    assert any(c["webhook_url"] == hook for c in live["channels"])
    errors, failures, attempts = [], [], []

    def guard(route):
        url = route.request.url
        if not url.startswith(origin + "/"):
            return route.abort()
        if urlsplit(url).path.startswith(("/api/notifications/test-briefing", "/api/pwa/push/")):
            attempts.append(True)
            return route.abort()
        return route.continue_()

    def check(ok, message):
        print(label, "PASS" if ok else "FAIL", message, flush=True)
        if not ok:
            failures.append((label, message))

    ctx.route("**/*", guard)
    ctx.set_default_timeout(8000)
    ctx.add_init_script("""window.writes = [];
        Object.defineProperty(navigator, "clipboard", {
            value: {writeText: async text => window.writes.push(text)}
        });
        document.execCommand = () => false;
    """)
    page = ctx.new_page()
    page.on("pageerror", lambda _: errors.append(True))
    # Upgrade a dormant dated snapshot without opening that date.
    page.goto(origin + "/api/health")
    page.evaluate("""async ([path,hook,id]) => {
        const cache = await caches.open("orbit-offline-data-v1");
        const data = {user: {id, ics_path:path}, channels:[{webhook_url:hook}], marker:"preserved"};
        await cache.put("/api/state?schedule_date=2023-04-08", Response.json(data));
    }""", [path, hook, user["id"]])
    page.goto(origin + "/#schedule")
    next_day = page.locator(".schedule-date-control:visible > button").last
    expect(next_day).to_be_visible()
    if worker:
        assert page.evaluate("""Promise.race([navigator.serviceWorker.ready.then(() => true),
            new Promise(resolve => setTimeout(() => resolve(false), 8000))])""")
        page.reload()
        expect(next_day).to_be_visible()
    assert page.evaluate("!!navigator.serviceWorker.controller") == worker

    def press(button):
        button.tap() if width < 500 else button.click()

    with page.expect_response(lambda res: "/api/state?schedule_date=" in res.url and res.ok):
        press(next_day)
    page.evaluate("location.hash = 'agents'")
    tab = page.locator(".agent-section-list .seg button").nth(1)
    zones = page.locator(".settings-zones")
    show = zones.locator("button[aria-expanded]").last
    copy = show.locator("..").locator("button").first
    field = zones.locator("input[readonly]")
    channel_row = page.locator(".settings-channel").filter(has_text="WeCom")

    def open_time():
        press(tab)
        expect(zones).to_be_visible()

    def online(stage):
        expect(copy).to_be_enabled(timeout=10000)
        if not field.is_visible():
            press(show)
        expect(field).to_be_visible()
        page.evaluate("window.writes = []")
        press(copy)
        check(field.input_value() == origin + path and page.evaluate(
            "path => writes.length === 1 && writes[0] === location.origin + path", path),
            f"{stage} live feed revealed and copied")
        page.evaluate("window.writes = []")

    def offline(stage):
        expect(zones.locator(".select-btn").first).to_be_disabled()
        check(not field.is_visible(), f"{stage} feed hidden")
        if show.is_enabled() and not field.is_visible():
            press(show)
        if copy.is_enabled():
            press(copy)
        check(show.is_disabled() and copy.is_disabled() and not field.is_visible(),
              f"{stage} reveal and copy locked")
        check(page.evaluate("writes.length === 0"), f"{stage} no clipboard write")
        check(channel_row.locator("button").is_disabled(), f"{stage} hook editor locked")

    def inspect(stage):
        flags = page.evaluate(INSPECT, [path, hook, user["id"]])
        expected = {"state", "me", "state-dated"}
        if worker:
            expected.update({"state-dated-worker", "me-worker"})
        check(expected <= {item["key"] for item in flags} and all(item["account"] for item in flags),
              f"{stage} user and plain/dated state snapshots exist")
        for key in ("feed", "hook"):
            leaks = sorted(item["key"] for item in flags if item[key])
            check(not leaks, f"{stage} {key} present in {leaks}")

    open_time()
    online("online")
    if worker:
        # These raw reads bypass the page's API wrapper. A second writer cannot
        # overwrite this evidence even when it also saves the base state.
        assert page.evaluate("""async ([path,hook]) => {
            const me = await (await fetch('/api/me?worker=1')).json();
            const state = await (await fetch('/api/state?schedule_date=2030-01-01&worker=1')).json();
            return me.user.ics_path === path && state.user.ics_path === path &&
                state.channels.some(c => c.webhook_url === hook);
        }""", [path, hook])
    check(page.evaluate("""async () => {
        const cache = await caches.open("orbit-offline-data-v1");
        const hit = await cache.match("/api/state?schedule_date=2023-04-08");
        const data = hit && await hit.json();
        return data?.marker === "preserved" && !data?.user?.ics_path && !data?.channels?.[0]?.webhook_url;
    }"""), "pre-upgrade dated snapshot retained without links")
    inspect("written")
    ctx.set_offline(True)
    offline("disconnect")
    if worker:
        page.reload()
        open_time()
        offline("offline reboot")
    inspect("offline")
    ctx.set_offline(False)
    online("reconnected")
    press(channel_row.locator("button"))
    check(channel_row.locator(".webhook-in").input_value() == hook, "reconnected hook restored")
    check(not errors and not attempts, "no page errors or notification attempts")
    return failures


def main():
    dist = Path(os.getenv("ORBIT_ACCEPTANCE_DIST", ROOT / "web/dist"))
    failures = []
    with tempfile.TemporaryDirectory() as tmp, server(dist, Path(tmp)) as origin, sync_playwright() as pw:
        with closing(pw.chromium.launch(channel="chrome", args=[
            "--disable-background-networking", "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1"
        ])) as browser:
            for width, height in [(1440, 900), (390, 844)]:
                for worker in [False, True]:
                    with closing(browser.new_context(
                        viewport={"width": width, "height": height}, has_touch=width < 500,
                        is_mobile=width < 500, service_workers="allow" if worker else "block",
                        reduced_motion="reduce", locale="zh-CN"
                    )) as ctx:
                        failures.extend(exercise(ctx, origin, width, worker))
    assert not failures, f"{len(failures)} privacy checks failed"


if __name__ == "__main__":
    main()
