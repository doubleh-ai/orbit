"""Check cold entries, interrupted routes, focus and PWA offline navigation on a disposable profile."""
import os
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from playwright.sync_api import expect, sync_playwright

from ui_viewport_gate import _launch_browser, _start_ephemeral_orbit, _stop_ephemeral_orbit


def capture(page, name):
    if folder := os.getenv("ORBIT_ACCEPTANCE_DIR"):
        root = Path(folder)
        root.mkdir(exist_ok=True, parents=True)
        page.screenshot(path=root / f"{name}-{page.viewport_size['width']}.png", animations="disabled")


def route_checks(ctx, base, width):
    page = ctx.new_page()
    page.set_default_timeout(6000)
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.goto(base)
    expect(page.locator(".login-demo-btn")).to_be_visible()
    assert not page.evaluate("""performance.getEntriesByType('resource')
        .some(e => /\\/(ReleaseNotesModal|TripsView|ScheduleView|AgentsView)-/.test(e.name))""")
    page.locator(".login-version-bar").click()
    expect(page.locator(".rn-modal")).to_be_visible()
    page.keyboard.press("Escape")
    expect(page.locator(".login-demo-btn")).to_be_visible()
    page.locator(".login-demo-btn").click()
    expect(page.locator(".today-page")).to_be_visible()
    # Force a fresh import without reusing the login page's release dialog.
    page.reload()
    expect(page.locator(".today-page")).to_be_visible()
    expect(page.locator(".rn-modal")).to_have_count(0)
    version = page.locator(".top-version-pill:visible, .rail-utility-release:visible").first
    version.focus()
    version.press("Enter")
    expect(page.locator(".rn-modal")).to_be_visible()
    expect(page.locator(".rn-body")).to_be_visible()
    expect(page.locator(".rn-modal")).to_be_focused()
    page.keyboard.press("Escape")
    expect(version).to_be_focused()
    expect(page.locator(".rail-release-dot,.top-version-dot")).to_have_count(0)

    # Navigation away during import must discard all late UI work.
    paused = []
    page.route("**/assets/ScheduleView-*.js", lambda route: paused.append(route))
    page.locator('[data-cabin="schedule"]:visible').first.click()
    expect(page.locator(".page-load-wait")).to_be_visible()
    page.locator('[data-cabin="triage"]:visible').first.click()
    expect(page.locator(".today-page")).to_be_visible()
    assert paused
    with page.expect_response("**/assets/ScheduleView-*.js"):
        for held in paused:
            held.continue_()
    expect(page.locator(".today-page")).to_be_visible()
    expect(page.locator(".schedule-toolbar")).to_have_count(0)
    page.locator('[data-cabin="schedule"]:visible').first.click()
    expect(page.locator(".schedule-toolbar")).to_be_visible()

    # A failed module download keeps navigation and other drafts alive.
    page.route("**/assets/TripsView-*.js", lambda route: route.abort())
    page.locator('[data-cabin="trips"]:visible').first.click()
    expect(page.locator(".page-load-error")).to_be_visible()
    capture(page, "retry")
    page.unroute("**/assets/TripsView-*.js")
    page.locator(".page-load-error button").first.click()
    expect(page.locator(".trip-head")).to_be_visible()
    capture(page, "recovered")
    assert not errors, errors
    print(width, "login, release focus, interrupted switch and retry OK", flush=True)


def share_checks(ctx, base):
    page = ctx.new_page()
    owner = ctx.request.post(base + "/api/auth/demo").json()["user"]["id"]
    page.goto(base)
    expect(page.locator(".today-page")).to_be_visible()
    page.evaluate("""async () => {
        await Promise.race([navigator.serviceWorker.ready,
            new Promise((_,reject)=>setTimeout(()=>reject(new Error("worker")),8000))]);
    }""")
    page.reload()
    expect(page.locator(".today-page")).to_be_visible()
    deliveries = page.evaluate("""async () => {
        const sent = [];
        for (const text of ['first-share', 'second-share', 'protected-share']) {
            const data = new FormData();
            data.set("text", text);
            const reply = await fetch("/share-target", {method: "POST", body: data});
            const url = new URL(reply.url);
            if (url.origin !== location.origin || !url.searchParams.has("delivery")) throw Error("redirect");
            const path = "/__orbit_share_inbox__?delivery=" + url.searchParams.get("delivery");
            const cache = await caches.open("orbit-offline-data-v1");
            if (!await cache.match(path)) throw Error("missing inbox entry");
            sent.push({url: reply.url, path});
        }
        return sent;
    }""")

    def receive(record, account):
        return page.evaluate("""async ([path,owner]) => {
            const res = await fetch(path, {headers: {"X-Orbit-Share-Owner": String(owner)}});
            return res.status === 200 ? (await res.json()).text : res.status;
        }""", [record["path"], account])

    assert receive(deliveries[1], owner) == "second-share"
    assert receive(deliveries[1], owner) == 204
    assert receive(deliveries[2], owner + 1) == 204
    page.goto(deliveries[0]["url"])
    expect(page.locator(".input-capture textarea")).to_have_value("first-share")
    assert "delivery=" not in page.url and "shared=" not in page.url
    assert receive(deliveries[0], owner) == 204
    print("separate, single-use share targets, account isolation and exact preview OK", flush=True)


def offline_checks(ctx, base):
    page = ctx.new_page()
    assert ctx.request.post(base + "/api/auth/demo").ok
    page.goto(base)
    expect(page.locator(".today-page")).to_be_visible()
    for _ in range(100):
        if page.evaluate("!!navigator.serviceWorker.controller"):
            break
        page.wait_for_timeout(100)
    else:
        raise AssertionError("Service worker never took control")
    missing = page.evaluate("""async () => {
        const manifest = document.querySelector('meta[name="orbit-pages"]').content.split(' ');
        if (!manifest.some(url=>url.includes('TripsView-'))) throw new Error("Missing manifest");
        const shell = await caches.open((await caches.keys()).find(k=>k.startsWith('orbit-shell-')));
        const assets = new Set((await shell.keys()).map(r=>new URL(r.url).pathname));
        return manifest.filter(url=>!assets.has(url));
    }""")
    assert not missing, missing
    page.reload()
    expect(page.locator(".today-page")).to_be_visible()
    ctx.set_offline(True)
    page.reload()
    expect(page.locator(".today-page")).to_be_visible()
    expect(page.locator(".today-sync")).to_be_visible()
    for cabin, selector in (("trips", ".trip-head"), ("schedule", ".schedule-toolbar"), ("agents", ".agent-section-list")):
        page.evaluate("c => {location.hash = c}", cabin)
        expect(page.locator(selector)).to_be_visible()
        expect(page.locator(".page-load-error")).to_have_count(0)
    page.reload()
    expect(page.locator(".agent-section-list")).to_be_visible()
    print("service worker offline reload, never-opened trips, schedule and settings OK", flush=True)


def main():
    env = {k: os.environ[k] for k in ("PATH", "LANG", "HOME", "TMPDIR") if k in os.environ}
    with patch.dict(os.environ, dict(env, ORBIT_HEARTBEAT_SEC="0"), clear=True):
        base, process, temp = _start_ephemeral_orbit()
    try:
        with sync_playwright() as pw, closing(_launch_browser(pw)) as browser:
            for width, height in [(1440, 900), (390, 844)]:
                with closing(browser.new_context(viewport={"width": width, "height": height},
                            is_mobile=width < 500, has_touch=width < 500, service_workers="block",
                            reduced_motion="reduce", locale="zh-CN")) as ctx:
                    route_checks(ctx, base, width)
            with closing(browser.new_context(locale="zh-CN", viewport={"width": 390, "height": 844})) as ctx:
                offline_checks(ctx, base)
            with closing(browser.new_context(locale="zh-CN", viewport={"width": 390, "height": 844})) as ctx:
                share_checks(ctx, base)
    finally:
        _stop_ephemeral_orbit(process, temp)


if __name__ == "__main__":
    main()
