"""Deliver simulated worker messages only to disposable, signed-in Orbit windows."""

from contextlib import closing
import os
from pathlib import Path
import tempfile

from playwright.sync_api import expect, sync_playwright

from verify_account_session import sign_out
from verify_history_sync import register
from verify_workspace_sync import ROOT, server


def exercise(ctx, origin, width):
    page = ctx.new_page()
    page.set_default_timeout(8000)
    errors = []
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    ctx.route("**/*", lambda route: route.continue_() if route.request.url.startswith(origin + "/") else route.abort())

    def probe():
        return page.evaluate("""() => new Promise(resolve => {
            const channel = new MessageChannel();
            channel.port1.onmessage = ev => resolve(ev.data);
            setTimeout(() => resolve('timeout'), 1500);
            navigator.serviceWorker.dispatchEvent(new MessageEvent("message", {
              data: {type:"ORBIT_NAV_PROBE"}, ports:[channel.port2]
            }));
        })""")

    def navigate(owner):
        page.evaluate("""owner => navigator.serviceWorker.dispatchEvent(new MessageEvent('message', {
            data:{type:'ORBIT_NAV',owner,url:'/#work'}
        }))""", owner)

    def start(index):
        request = register(ctx, origin, f"notice{index}x{width}", "zh")
        uid = request("state")["user"]["id"]
        page.goto(origin + "/#connections")
        expect(page.locator(".conn-mast-acts")).to_be_visible()
        assert probe() == uid
        return uid

    first = start(1)
    navigate(first)
    page.wait_for_url("**/#work")
    sign_out(page)
    expect(page.locator("input[name=username]")).to_be_visible()
    assert probe() is None
    page.goto("about:blank")
    second = start(2)
    assert first != second
    navigate(first)
    assert page.url.endswith("#connections")
    navigate(second)
    page.wait_for_url("**/#work")
    page.evaluate("localStorage.setItem('orbit.offline.account-epoch','changed')")
    assert probe() is None
    assert not errors, errors
    print(width, "current user accepted, previous user, signed-out tab and outdated epoch rejected", flush=True)


if __name__ == "__main__":
    dist = Path(os.getenv("ORBIT_ACCEPTANCE_DIST", ROOT / "web/dist"))
    with tempfile.TemporaryDirectory() as tmp, server(dist, Path(tmp)) as origin, sync_playwright() as pw, closing(
            pw.chromium.launch(channel="chrome", headless=True)) as browser:
        for width, height in ((1440, 900), (390, 844)):
            with closing(browser.new_context(viewport={"width":width, "height":height}, locale="zh-CN",
                         is_mobile=width < 500, has_touch=width < 500, reduced_motion="reduce",
                         service_workers="block")) as context:
                exercise(context, origin, width)
