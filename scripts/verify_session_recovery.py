"""Exercise cookie changes outside Orbit in disposable Chrome and local accounts.

ORBIT_ACCEPTANCE_DIST may select a separate Vite build. No actual push delivery
or model call is required. The single test POST to chat must fail authentication.
"""
from contextlib import closing
import os
from pathlib import Path
import tempfile

from playwright.sync_api import expect, sync_playwright

from verify_workspace_sync import ROOT, server


def exercise(context, origin, width, worker):
    name = f"{width}{worker}"
    errors, attempts = [], []
    context.route("**/*", lambda route: route.continue_() if route.request.url.startswith(origin + "/") else route.abort())

    def account(prefix):
        register = context.request.post(origin + "/api/auth/register", data={
            "username": prefix + name, "password": "Session-QA-123", "locale": "zh",
        })
        assert register.ok, register.status
        return context.cookies(origin), register.json()["user"]["id"]

    second, second_id = account("second")
    first, first_id = account("first")
    page = context.new_page()
    page.set_default_timeout(7000)
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.on("response", lambda response: attempts.append(response.status)
            if response.url.endswith("/api/chat/stream") else None)
    page.goto(origin + "/#triage")
    today = page.locator(".today-page")
    recovery = page.locator(".session-recovery")
    draft = page.locator(".dock-composer textarea")
    secret = "Private synthetic first draft " + name
    expect(today).to_be_visible()
    if worker == "allow":
        page.evaluate("navigator.serviceWorker.ready.then(()=>true)")
        page.reload()
        expect(today).to_be_visible()
        assert page.evaluate("!!navigator.serviceWorker.controller")

    def composer(target, expected):
        editor = target.locator(".dock-composer textarea")
        if not editor.is_visible():
            target.locator(".perch-stage").first.click()
        expect(editor).to_have_value(expected)

    def probe(target):
        return target.evaluate("""() => new Promise(resolve => {
          const channel = new MessageChannel();
          channel.port1.onmessage = ev => resolve(ev.data);
          setTimeout(() => resolve('timeout'), 1200);
          navigator.serviceWorker.dispatchEvent(new MessageEvent('message', {
              data:{type:'ORBIT_NAV_PROBE'},ports:[channel.port2]
          }));
        })""")

    def check_second():
        expect(today).to_be_visible()
        assert probe(page) == second_id
        composer(page, "")
        assert secret not in context.request.get(origin + "/api/state").text()

    composer(page, "")
    draft.fill(secret)
    assert probe(page) == first_id
    page.wait_for_function("async () => !!(await caches.match('/api/me')) && !!(await caches.match('/api/state'))")
    # A browser going back online may receive no localStorage event for the
    # new session. It must close the old workspace, including the draft.
    context.set_offline(True)
    page.wait_for_function("!navigator.onLine")
    context.add_cookies(second)
    context.set_offline(False)
    expect(recovery).to_contain_text("登录状态已改变")
    expect(draft).to_have_count(0)
    assert probe(page) is None and attempts == []
    # With no worker, let Chrome load the public shell but fail private reads.
    if worker == "allow":
        context.set_offline(True)
    else:
        page.route("**/api/**", lambda route: route.abort())
    page.reload()
    expect(recovery).to_be_visible()
    expect(today).to_have_count(0)
    assert not page.evaluate("async () => !!(await caches.match('/api/me')) || !!(await caches.match('/api/state'))")
    if worker == "allow":
        context.set_offline(False)
    else:
        page.unroute("**/api/**")
    recovery.locator("button").click()
    check_second()
    print(name, "reconnect, blocked offline restore, one-click recovery, no replay", flush=True)

    # A new window may be first to notice the replacement. /me must finish
    # invalidating the previous session before the new window starts /state.
    context.add_cookies(first)
    other = context.new_page()
    other.goto(origin + "/#triage")
    expect(other.locator(".today-page")).to_be_visible()
    expect(recovery).to_contain_text("登录状态已改变")
    assert probe(page) is None and probe(other) == first_id
    composer(other, secret)
    other.close()
    recovery.locator("button").click()
    expect(today).to_be_visible()
    composer(page, secret)
    assert attempts == []
    print(name, "cross-tab invalidation + draft returned to its owner only", flush=True)

    # Simulate the interval before a visibility event: stale CSRF on streaming
    # writes must invalidate the whole tab without retrying as the next user.
    context.add_cookies(second)
    with page.expect_response("**/api/chat/stream") as reply:
        draft.press("Enter")
    assert reply.value.status == 403
    expect(recovery).to_contain_text("登录状态已改变")
    expect(draft).to_have_count(0)
    recovery.locator("button").click()
    check_second()
    assert attempts == [403] and not errors, (attempts, errors)
    print(name, "stale chat rejected, no new-user message, no automatic retry", flush=True)


if __name__ == "__main__":
    dist = Path(os.getenv("ORBIT_ACCEPTANCE_DIST", ROOT / "web/dist"))
    with tempfile.TemporaryDirectory() as tmp, server(dist, Path(tmp)) as origin, sync_playwright() as pw, closing(
            pw.chromium.launch(channel="chrome", headless=True)) as browser:
        for worker in ("block", "allow"):
            for w, h in ((1440, 900), (390, 844)):
                with closing(browser.new_context(viewport={"width": w, "height": h}, locale="zh-CN",
                             is_mobile=w < 500, has_touch=w < 500, reduced_motion="reduce",
                             service_workers=worker)) as ctx:
                    exercise(ctx, origin, w, worker)
