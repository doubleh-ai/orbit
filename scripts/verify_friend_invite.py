"""Real browser invitation and removal with local fake identities and no OS clipboard."""
from contextlib import closing
import os
from pathlib import Path
import secrets
from unittest.mock import patch
from urllib.parse import urlsplit, parse_qs

from playwright.sync_api import expect, sync_playwright
from ui_viewport_gate import _launch_browser, _start_ephemeral_orbit, _stop_ephemeral_orbit


def verify(browser, base, width, height):
    def context():
        ctx = browser.new_context(viewport={"width": width, "height": height},
                                  is_mobile=width < 500, has_touch=width < 500,
                                  locale="zh-CN", service_workers="block", reduced_motion="reduce")
        ctx.route("**/*", lambda route: route.continue_() if route.request.url.startswith(base + "/") else route.abort())
        return ctx

    def capture(page, title):
        if folder := os.environ.get("ORBIT_ACCEPTANCE_DIR"):
            Path(folder).mkdir(parents=True, exist_ok=True)
            page.screenshot(path=str(Path(folder) / f"{title}-{width}.png"), animations="disabled")

    with closing(context()) as host, closing(context()) as guest:
        session = host.request.post(base + "/api/auth/demo")
        assert session.ok
        headers = {"X-Orbit-CSRF": session.json()["csrf"]}
        username = f"review{width}"
        label = f"旅伴 {width}"
        peer = guest.request.post(base + "/api/auth/register", data={
            "username": username, "display_name": "灯塔", "locale": "zh",
            "password": secrets.token_urlsafe(24), "timezone": "Asia/Shanghai"})
        assert peer.ok
        profile = host.request.post(base + "/api/connections/contacts", headers=headers, data={
            "display_name": label, "notes": "private hint", "handle": "@my-local-alias"})
        assert profile.ok
        cid = profile.json()["contact"]["id"]
        grant = host.request.put(base + "/api/delegation/grants/" + username, headers=headers,
                                 data={"schedule_detail_tier": "free_busy"})
        assert grant.ok
        page = host.new_page()
        guest_page = guest.new_page()
        errors = []
        for active in [page, guest_page]:
            active.set_default_timeout(6000)
            active.on("pageerror", lambda exc: errors.append(str(exc)))
        page.add_init_script("""Object.defineProperty(navigator, "clipboard", {value: {
            writeText: async text => { if (window.deny) throw Error("Unavailable"); window.copied = text }
        }});""")
        page.goto(base + "/#connections")
        card = page.locator(f'.conn-person-card[data-contact-id="{cid}"]')
        dialog = page.get_by_role("dialog")
        invite = card.get_by_role("button", name="邀请绑定账号")
        switch = page.locator(".conn-link-card").get_by_role("switch")
        invite.click()
        expect(dialog).to_contain_text(label)
        expect(dialog.get_by_role("checkbox")).not_to_be_checked()
        capture(page, "invite")
        dialog.get_by_role("button", name="复制绑定邀请").click()
        expect(dialog).to_have_count(0)
        link = page.evaluate("window.copied")
        query = parse_qs(urlsplit(link).query)
        assert link.startswith(base + "/?") and set(query) == {"friend", "bind"}
        guest_page.goto(link)
        expect(guest_page.locator(".guest-friend-bind-banner")).to_contain_text(label)
        expect(guest_page.locator("body")).not_to_contain_text("private hint")
        guest_page.get_by_role("button", name="确认连接为平台好友").click()
        guest_page.wait_for_url("**/#connections")
        expect(guest_page.locator(".conn-person-card").filter(has_text="@avery")).to_be_visible()
        page.reload()
        linked = page.locator('.conn-person-card[data-kind="friend"]').filter(has_text="@" + username)
        expect(linked).to_contain_text(label)
        guest_page.goto(link)
        expect(guest_page.locator(".guest-friend-card")).to_contain_text("已失效")
        linked.get_by_role("button", name="解除好友").click()
        expect(dialog.get_by_role("checkbox")).to_be_checked()
        capture(page, "disconnect")
        dialog.get_by_role("button", name="取消").click()
        expect(linked).to_be_visible()
        linked.get_by_role("button", name="解除好友").click()
        dialog.get_by_role("button", name="解除好友").click()
        expect(card).to_be_visible()
        state = host.request.get(base + "/api/state").json()
        assert all(g["username"] != username for g in state["delegation"]["grants"])
        assert any(p["id"] == cid and p["notes"] == "private hint" for p in state["connections"]["external_contacts"])
        page.evaluate("window.deny = true")
        invite.click()
        dialog.get_by_role("checkbox").check()
        dialog.get_by_role("button", name="复制绑定邀请").click()
        field = dialog.locator("input[readonly]")
        expect(field).to_be_visible()
        signup = field.input_value()
        assert set(parse_qs(urlsplit(signup).query)) == {"friend", "bind", "invite"}
        page.keyboard.press("Escape")
        guest_page.goto(signup)
        banner = guest_page.locator(".guest-friend-bind-banner")
        expect(banner).to_contain_text(label)
        guest_page.route("**/api/public/friend/**", lambda route: route.abort(), times=1)
        guest_page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
        expect(guest_page.get_by_role("alert")).to_be_visible()
        expect(banner).not_to_be_visible()
        guest_page.get_by_role("button", name="重新加载").click()
        expect(banner).to_be_visible()
        switch.click()
        dialog.get_by_role("button", name="停用加友链接").click()
        expect(switch).not_to_be_checked()
        invite.click()
        expect(dialog).to_have_count(0)
        page.reload()
        expect(switch).not_to_be_checked()
        switch.click()
        expect(switch).to_be_checked()
        guest_page.evaluate("window.dispatchEvent(new PageTransitionEvent('pageshow', {persisted:true}))")
        expect(guest_page.locator(".guest-friend-card")).to_contain_text("已失效")
        expect(banner).to_have_count(0)
        guest_page.goto(signup)
        expect(guest_page.locator(".guest-friend-card")).to_contain_text("已失效")
        assert not errors, errors
        print(f"{width}x{height} invitation, binding, private profile, removal, grant and link revocation passed")


if __name__ == "__main__":
    clean = {k: os.environ[k] for k in ("PATH", "LANG", "HOME", "TMPDIR") if k in os.environ}
    with patch.dict(os.environ, dict(clean, ORBIT_HEARTBEAT_SEC="0"), clear=True):
        origin, process, directory = _start_ephemeral_orbit()
    try:
        with sync_playwright() as pw, closing(_launch_browser(pw)) as chrome:
            for dimensions in [(390, 844), (1440, 900)]:
                verify(chrome, origin, *dimensions)
    finally:
        _stop_ephemeral_orbit(process, directory)
