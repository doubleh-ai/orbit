"""Check same-name calendar grants and recipient switching in a temporary local Orbit."""

from contextlib import ExitStack, closing
import os
from pathlib import Path
import secrets
from unittest.mock import patch

from playwright.sync_api import expect, sync_playwright

from ui_viewport_gate import _launch_browser, _start_ephemeral_orbit, _stop_ephemeral_orbit


def verify(browser, base, width, height):
    with ExitStack() as stack:
        clients = {}
        errors = []
        owner, first, second = [f"qa{name}{width}" for name in ("host", "north", "south")]
        for name in (owner, first, second):
            ctx = stack.enter_context(closing(browser.new_context(
                viewport={"width": width, "height": height}, is_mobile=width < 500, has_touch=width < 500,
                reduced_motion="reduce", service_workers="block", locale="zh-CN")))
            auth = ctx.request.post(base + "/api/auth/register", data={
                "username": name, "display_name": "林晓", "password": secrets.token_urlsafe(24),
                "timezone": "Asia/Shanghai", "locale": "zh",
            })
            assert auth.ok, auth.status
            ctx.route("**/*", lambda route: route.continue_() if route.request.url.startswith(base + "/") else route.abort())
            clients[name] = (ctx, {"X-Orbit-CSRF": auth.json()["csrf"]})

        def call(who, path, method="GET", body=None, expected=200):
            ctx, headers = clients[who]
            result = ctx.request.fetch(base + "/api/" + path, method=method, headers=headers, data=body)
            assert result.status == expected, (method, path, result.status)
            return result.json()

        def page_for(who):
            page = clients[who][0].new_page()
            page.on("pageerror", lambda err: errors.append(str(err)))
            page.set_default_timeout(7000)
            return page

        def capture(page, label):
            if folder := os.environ.get("ORBIT_ACCEPTANCE_DIR"):
                Path(folder).mkdir(parents=True, exist_ok=True)
                page.screenshot(path=str(Path(folder) / f"contact-{width}-{label}.png"), animations="disabled")

        def calendar(page, tab):
            page.goto(base + "/#schedule")
            page.locator('button[aria-controls="calendar-tools"]:visible').click()
            page.locator("#calendar-tools").get_by_role("button", name=tab).click()
            return page.locator(".delegation-drawer")

        def center(control):
            control.evaluate("""el => {
                el.scrollIntoView({block: 'center', behavior: 'instant'});
                return new Promise(done => requestAnimationFrame(() => requestAnimationFrame(done)));
            }""")

        def pick(control, username):
            center(control)
            control.click()
            page.get_by_role("option", name="@" + username).click()
            expect(control).to_contain_text("@" + username)

        def schedule(viewer, peer, expected=200):
            return call(viewer, f"delegation/peers/{peer}/schedule", expected=expected)

        for peer in (first, second):
            call(peer, "schedule/blocks", "POST", {"title": "ONLY-" + peer, "start": "09:00", "end": "09:45"}, 201)
            call(peer, "delegation/grants/" + owner, "PUT", {"schedule_detail_tier": "full"})
        page = page_for(owner)
        proposals = []
        page.on("request", lambda r: proposals.append(r.url) if r.url.endswith("/propose") else None)
        drawer = calendar(page, "他人行程")
        expect(drawer).to_contain_text("ONLY-" + first)
        title = drawer.locator('form input[maxlength="120"]')
        note = drawer.locator('form input[maxlength="240"]')
        title.fill("仅给北方联系人")
        note.fill("专属备忘")
        selector = drawer.get_by_role("button", name="选择成员日程")
        expect(selector).to_contain_text("@" + first)

        # Delay a genuine first recipient response until after switching recipients.
        held = []
        url = base + f"/api/delegation/peers/{first}/schedule?start_date=*"
        page.route(url, lambda route: held.append((route, route.fetch())), times=1)
        with page.expect_request(url):
            drawer.get_by_role("button", name="下一周").click()
        center(selector)
        selector.click()
        options = page.get_by_role("option")
        expect(options).to_have_count(2)
        for peer in (first, second):
            expect(page.get_by_role("option", name="@" + peer)).to_contain_text("林晓")
        capture(page, "options")
        page.get_by_role("option", name="@" + second).click()
        expect(drawer).to_contain_text("ONLY-" + second)
        route, old_response = held.pop()
        assert old_response.ok and old_response.json()["host"]["username"] == first
        if route.request.failure:
            # The picker now cancels obsolete reads before mounting the next member.
            assert route.request.failure == "net::ERR_ABORTED", route.request.failure
            route.fulfill(response=old_response)
        else:
            with page.expect_event("requestfinished", predicate=lambda r: r.url == old_response.url):
                route.fulfill(response=old_response)
        center(title)
        expect(drawer).to_contain_text("ONLY-" + second)
        expect(drawer).not_to_contain_text("@" + first)
        expect(title).to_have_value("")
        expect(note).to_have_value("")
        expect(drawer.locator("form button.primary")).to_be_disabled()
        capture(page, "proposal")
        title.fill("不要发送的草稿")
        call(second, "delegation/grants/" + owner, "DELETE")
        schedule(owner, second, 403)
        expect(drawer).not_to_contain_text("ONLY-" + second, timeout=10000)
        expect(selector).to_have_text("选择成员日程")
        expect(title).to_have_count(0)
        pick(selector, first)
        expect(drawer).to_contain_text("ONLY-" + first)
        expect(title).to_have_value("")
        # A downgrade must replace an open calendar, including its draft and write controls.
        call(first, "delegation/grants/" + owner, "PUT", {"schedule_detail_tier": "free_busy", "allow_propose": False})
        expect(drawer).to_contain_text("仅闲忙", timeout=10000)
        expect(drawer).not_to_contain_text("ONLY-" + first)
        expect(title).to_have_count(0)
        assert "ONLY-" + first not in str(schedule(owner, first))
        call(first, "delegation/grants/" + owner, "DELETE")
        expect(drawer).to_contain_text("目前还没有成员", timeout=10000)
        schedule(owner, first, 403)
        assert not proposals, proposals

        # Grant in the opposite direction. Unsaved full access must never follow the picker.
        secret = "PRIVATE-" + owner
        call(owner, "schedule/blocks", "POST", {"title": secret, "start": "10:00", "end": "11:00"}, 201)
        page.reload()
        drawer = calendar(page, "协作与权限")
        recipient = drawer.get_by_role("button", name="选择成员", exact=True)
        save = drawer.get_by_role("button", name="保存授权")
        pane = drawer.locator(".delegation-pane").last
        full = pane.get_by_role("tab", name="完整日程标题")
        busy = pane.get_by_role("tab", name="仅闲忙")
        trips = pane.locator("input[type=checkbox]").nth(1)

        def change_grant(button, who, method):
            center(button)
            url = base + "/api/delegation/grants/" + who
            with page.expect_response(lambda r: r.url.split("?")[0] == url and r.request.method == method) as received:
                button.click()
            assert received.value.ok and received.value.request.method == method
            if method == "DELETE":
                assert "?base_version=" in received.value.url

        expect(save).to_be_disabled()
        pick(recipient, first)
        full.click()
        trips.check()
        expect(trips).to_be_checked()
        pick(recipient, second)
        expect(busy).to_have_attribute("aria-selected", "true")
        expect(trips).not_to_be_checked()
        full.click()
        change_grant(save, second, "PUT")
        assert secret in str(schedule(second, owner))
        schedule(first, owner, 403)
        page.reload()
        calendar(page, "协作与权限")
        expect(save).to_be_disabled()
        pick(recipient, second)
        expect(full).to_have_attribute("aria-selected", "true")
        pick(recipient, first)
        expect(busy).to_have_attribute("aria-selected", "true")
        change_grant(save, first, "PUT")
        masked = schedule(first, owner)
        assert masked["permissions"]["schedule_detail_tier"] == "free_busy" and secret not in str(masked)
        revoke = drawer.get_by_role("button", name="撤销 林晓 @" + second)
        keep = drawer.get_by_role("button", name="撤销 林晓 @" + first)
        expect(keep).to_be_visible()
        center(revoke)
        capture(page, "grants")
        change_grant(revoke, second, "DELETE")
        expect(revoke).to_have_count(0)
        page.reload()
        calendar(page, "协作与权限")
        expect(keep).to_be_visible()
        expect(revoke).to_have_count(0)
        schedule(second, owner, 403)
        assert schedule(first, owner)["permissions"] == masked["permissions"]
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
        assert not errors, errors
        print(f"{width}x{height}: calendar access, same names, draft reset, stale reply, downgrade and revoke passed")


if __name__ == "__main__":
    clean = {k: os.environ[k] for k in ("PATH", "LANG", "HOME", "TMPDIR") if k in os.environ}
    with patch.dict(os.environ, dict(clean, PYTHONDONTWRITEBYTECODE="1", ORBIT_HEARTBEAT_SEC="0"), clear=True):
        origin, process, directory = _start_ephemeral_orbit()
    try:
        with sync_playwright() as pw, closing(_launch_browser(pw)) as chrome:
            for dimensions in [(390, 844), (1440, 900)]:
                verify(chrome, origin, *dimensions)
    finally:
        _stop_ephemeral_orbit(process, directory)
