"""Verify explicit offline saves in Chrome under storage pressure, using isolated accounts."""
from contextlib import closing
import os
from pathlib import Path
import re
import tempfile

from playwright.sync_api import expect, sync_playwright

from verify_live_trip_schedule import setup
from verify_trip_access import PNG
from verify_workspace_sync import ROOT, server


def exercise(ctx, writer, origin, width):
    mobile = width < 500
    _, client, _, _, _, pid, *_ = setup(ctx, writer, origin, width, "save")
    client("me/preferences", "PATCH", locale="zh")
    doc = client(f"trips/{pid}/documents", "POST", filename="Ticket.png", mime_type="image/png",
                 auto_parse=False, visibility="private", data_url="data:image/png;base64," + PNG)["document"]
    page = ctx.new_page()
    page.set_default_timeout(8500)
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.add_init_script("""{
        const put = Cache.prototype.put;
        window.refuse = "";
        Cache.prototype.put = async function(req, res) {
            const u = new URL(req instanceof Request ? req.url : req, location.href);
            if (window.refuse && u.pathname.endsWith(window.refuse) && !u.search)
                throw new DOMException("Full", "QuotaExceededError");
            return put.call(this, req, res);
        };
    }""")

    def press(control):
        control.tap() if mobile else control.click()

    def capture(name):
        if folder := os.getenv("ORBIT_ACCEPTANCE_DIR"):
            page.screenshot(path=Path(folder) / f"{name}-{width}.png", animations="disabled")

    toast = page.locator(".toast")
    def attempt(control, refusal, stage, expected):
        expect(toast).to_have_count(0, timeout=8500)
        page.evaluate("v => window.refuse = v", refusal)
        press(control)
        expect(toast).to_be_visible()
        text = toast.inner_text()
        print(width, stage, text, flush=True)
        capture(stage)
        if expected not in text:
            errors.append((stage, text))
    page.goto(origin + "/#trips")
    press(page.get_by_role("tab", name=re.compile("凭证网盘|存根")).first)
    one = page.get_by_role("button", name="离线缓存", exact=True)
    pack = page.get_by_role("button", name="离线缓存本行程", exact=True).last
    attempt(one, "/file", "one-full", "未能保存")
    expect(one).to_be_enabled()
    attempt(pack, "/file", "trip-full", "未能保存")
    expect(one).to_be_enabled()
    attempt(pack, "/hub", "trip-meta-full", "未能保存")
    expect(one).to_be_enabled()
    # Restore the trip list after the failed write, then verify the file itself.
    page.reload()
    expect(one).to_be_visible()
    attempt(one, "", "one-retry", "已缓存至本机")
    expect(one).to_have_count(0)
    assert page.evaluate("async url => !!await (await caches.open('orbit-offline-files-v1')).match(url)", doc["file_url"])
    page.goto(origin + "/#agents")
    press(page.locator(".agent-section-list .seg button").nth(1))
    all_trips = page.get_by_role("button", name="一键缓存全部行程与 PDF")
    attempt(all_trips, "/api/state", "all-full", "未能保存")
    expect(page.get_by_text("工作区快照已就绪", exact=True)).to_have_count(0)
    attempt(all_trips, "", "all-retry", "已离线缓存全部")
    expect(page.get_by_text("工作区快照已就绪", exact=True)).to_be_visible()
    return errors


if __name__ == "__main__":
    dist = Path(os.getenv("ORBIT_ACCEPTANCE_DIST", ROOT / "web/dist"))
    failures = []
    with tempfile.TemporaryDirectory() as tmp, server(dist, Path(tmp)) as origin, sync_playwright() as pw, closing(
            pw.chromium.launch(channel="chrome", headless=True)) as browser:
        for width, height in ((390, 844), (1440, 900)):
            with closing(browser.new_context(viewport={"width": width, "height": height}, is_mobile=width < 500,
                         has_touch=width < 500, service_workers="block", reduced_motion="reduce")) as ctx, closing(
                         browser.new_context()) as writer:
                ctx.route("**/*", lambda r: r.continue_() if r.request.url.startswith(origin + "/") else r.abort())
                failures.extend(exercise(ctx, writer, origin, width))
    assert not failures, failures
