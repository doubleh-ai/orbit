"""Regression for a trip membership revoked while the browser cannot save /api/state.

Run .venv/bin/python scripts/verify_trip_quota.py against a built web app.
ORBIT_ACCEPTANCE_DIST selects a different build. All Chrome data and accounts are isolated.
"""
from contextlib import closing
import os
from pathlib import Path
import tempfile

from playwright.sync_api import expect, sync_playwright

from verify_live_trip_schedule import setup
from verify_workspace_sync import ROOT, server


def exercise(reader, writer, origin, width):
    user, client, own, today, tomorrow, pid, members, item, other = setup(reader, writer, origin, width, "quota")
    page = reader.new_page()
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.set_default_timeout(10000)
    page.goto(origin + "/#schedule")
    page.evaluate("navigator.serviceWorker.ready.then(() => true)")
    page.reload()
    assert page.evaluate("!!navigator.serviceWorker.controller")

    def block(iid):
        return page.locator(f'.blk[data-block-id="-{iid}"] .blk-title-button')

    def press(button):
        button.tap() if width < 500 else button.click()

    def leaks(stage):
        # A private file can still be returned directly by an active worker
        # even when the current React tree no longer links to it.
        flags = page.evaluate("""async pid => {
            const canRead = path => fetch('/api/trips/' + pid + path, {cache:'no-store'}).then(r => r.ok, () => false);
            return {hub: await canRead('/hub'), file: await canRead('/documents/fixture/file')};
        }""", pid)
        flags["ticket"] = bool(block(item).count() or block(other).count())
        flags["trip"] = "Night journey" in page.locator("body").inner_text()
        print(width, stage, flags, flush=True)
        return flags

    expect(block(item)).to_contain_text("XX100")
    dates = page.locator(".schedule-date-control:visible > button")
    press(dates.last)
    expect(block(other)).to_contain_text("XX809")
    page.wait_for_function("""async ([today, tomorrow]) => {
        const cache = await caches.open("orbit-offline-data-v1");
        const base = await cache.match('/api/state');
        return base && (await base.json()).schedule_date === tomorrow &&
               !!await cache.match('/api/state?schedule_date=' + today);
    }""", arg=[str(today), str(tomorrow)])
    page.evaluate("""async pid => {
        const data = await caches.open("orbit-offline-data-v1");
        const files = await caches.open("orbit-offline-files-v1");
        await data.put('/api/trips/' + pid + '/hub', Response.json({project_id: pid}));
        await files.put('/api/trips/' + pid + '/documents/fixture/file', new Response('fixture'));
    }""", pid)
    reader.set_offline(True)
    press(dates.first)
    expect(block(item)).to_contain_text("XX100")
    warm = leaks("before revocation")
    assert warm["hub"] and warm["file"]
    press(dates.last)
    expect(block(other)).to_contain_text("XX809")
    with page.expect_response(lambda r: "/api/state" in r.url and r.ok and not r.headers.get("x-orbit-offline")):
        reader.set_offline(False)
    page.evaluate("""pid => {
        const put = Cache.prototype.put;
        window.failedRevocations = [];
        Cache.prototype.put = async function(request, value) {
            const url = new URL(request instanceof Request ? request.url : request, location.href);
            if (url.pathname === '/api/state' && !url.search) {
                const state = await value.clone().json();
                if (!state.projects.some(p => p.id === pid)) window.failedRevocations.push(state.revision);
                throw new DOMException('Test quota exceeded', 'QuotaExceededError');
            }
            return put.call(this, request, value);
        };
    }""", pid)
    own(f"{members}/{user}", "DELETE")
    state = client("state")
    assert all(project["id"] != pid for project in state["projects"])
    expect(block(other)).to_have_count(0, timeout=10000)
    page.wait_for_function("rev => failedRevocations.includes(rev)", arg=state["revision"])
    # Finish writes enrolled by the failed update before going offline.
    page.evaluate("navigator.locks.request('orbit-offline-data-v1', () => true)")
    retained = page.evaluate("""async pid => {
        const cache = await caches.open("orbit-offline-data-v1");
        const files = await caches.open("orbit-offline-files-v1");
        const base = await cache.match('/api/state');
        const dated = (await cache.keys()).filter(r => new URL(r.url).pathname === '/api/state' && new URL(r.url).search);
        return {workspace: !!base && (await base.json()).projects.some(p => p.id === pid),
                dated: dated.length, hub: !!await cache.match('/api/trips/' + pid + '/hub'),
                file: !!await files.match('/api/trips/' + pid + '/documents/fixture/file')};
    }""", pid)
    print(width, "revoked online, quota failure observed, cache retained", retained, flush=True)
    reader.set_offline(True)
    press(dates.first)
    page.wait_for_selector(".schedule-day-missing[aria-busy=false] strong, "
                           f'.blk[data-block-id="-{item}"] .blk-title-button')
    stale_day = leaks("offline previous day")
    page.reload()
    page.wait_for_selector(".session-recovery, .schedule-date-control:visible")
    restart = leaks("offline cold boot")
    reader.set_offline(False)
    page.reload()
    expect(page.locator(".schedule-date-control:visible")).to_be_visible()
    expect(page.locator("body")).not_to_contain_text("Night journey")
    expect(block(item)).to_have_count(0)
    expect(block(other)).to_have_count(0)
    return [f"{width} {stage}: {name}" for stage, flags in (("retained", retained), ("old day", stale_day), ("cold boot", restart))
            for name, present in flags.items() if present] + errors


if __name__ == "__main__":
    dist = Path(os.getenv("ORBIT_ACCEPTANCE_DIST", ROOT / "web/dist"))
    failures = []
    with tempfile.TemporaryDirectory() as tmp, server(dist, Path(tmp)) as origin, sync_playwright() as pw, closing(
            pw.chromium.launch(channel="chrome", headless=True, args=[
                "--disable-background-networking", "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1"
            ])) as browser:
        for width, height in ((1440, 900), (390, 844)):
            with closing(browser.new_context(viewport={"width": width, "height": height}, is_mobile=width < 500,
                         has_touch=width < 500, reduced_motion="reduce")) as reader, closing(browser.new_context()) as writer:
                failures.extend(exercise(reader, writer, origin, width))
    assert not failures, failures
