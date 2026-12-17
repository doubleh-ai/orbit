"""Exercise both shared calendars in an isolated Orbit after building the web app."""

import os
import secrets
from contextlib import ExitStack, closing
from datetime import date, datetime, time, timedelta
from pathlib import Path
from unittest.mock import patch
from zoneinfo import ZoneInfo

from playwright.sync_api import expect, sync_playwright

from ui_viewport_gate import _launch_browser, _start_ephemeral_orbit, _stop_ephemeral_orbit


def verify(browser, origin, width, height):
    shanghai = ZoneInfo("Asia/Shanghai")
    la = ZoneInfo("America/Los_Angeles")
    errors = []
    with ExitStack() as stack:
        def context():
            ctx = stack.enter_context(closing(browser.new_context(
                viewport={"width": width, "height": height}, is_mobile=width < 500, has_touch=width < 500,
                locale="zh-CN", service_workers="block", reduced_motion="reduce",
            )))
            ctx.route("**/*", lambda r: r.continue_() if r.request.url.startswith(origin + "/") else r.abort())
            ctx.set_default_timeout(8000)
            ctx.on("page", lambda p: p.on("pageerror", lambda e: errors.append(str(e))))
            return ctx

        def register(ctx, name, zone):
            result = ctx.request.post(origin + "/api/auth/register", data={
                "username": name, "password": secrets.token_urlsafe(20), "display_name": name,
                "timezone": str(zone), "locale": "zh",
            })
            assert result.ok, result.status
            return {"X-Orbit-CSRF": result.json()["csrf"]}

        host, peer, guest = context(), context(), context()
        headers = register(host, f"host{width}", shanghai)
        register(peer, f"peer{width}", la)

        def call(path, method="GET", body=None):
            reply = host.request.fetch(origin + "/api/" + path, method=method, headers=headers, data=body)
            assert reply.ok, (path, reply.status)
            return reply.json()

        def drawer(page, tab):
            page.goto(origin + "/#schedule")
            page.locator('button[aria-controls="calendar-tools"]:visible').click()
            page.locator("#calendar-tools").get_by_role("button", name=tab).click()
            return page.locator(".delegation-drawer")

        today = date.fromisoformat(call("state")["today"])
        monday = today + timedelta(days=7 - today.weekday())
        sunday = monday - timedelta(days=1)
        # The same block is on Monday in Shanghai but spans two local dates in LA.
        midnight = datetime.combine(monday, time(), la).astimezone(shanghai)
        call("schedule/blocks", "POST", {
            "date": monday.isoformat(), "title": "Private meeting",
            "start": (midnight - timedelta(minutes=30)).strftime("%H:%M"),
            "end": (midnight + timedelta(minutes=30)).strftime("%H:%M"),
        })
        token = call("delegation/settings", "PATCH", {"link_enabled": True})["link_token"]
        call(f"delegation/grants/peer{width}", "PUT", {"allow_view_schedule": True, "allow_propose": True})
        for viewer in (peer, guest):
            page = viewer.new_page()
            if viewer is peer:
                panel = drawer(page, "他人行程")
            else:
                page.goto(origin + "/?portal=" + token)
                panel = page.locator(".portal-main")
                picker = panel.get_by_role("button", name="你的所在时区")
                picker.click()
                page.get_by_role("option", name="LAX").click()
                expect(picker).to_contain_text("LAX")
            with page.expect_response(lambda r: "start_date=" in r.url and r.request.method == "GET") as response:
                panel.get_by_role("button", name="下一周").click()
            data = response.value.json()
            assert data["viewer_tz"] == str(la) and data["start_date"] == monday.isoformat()
            day = panel.locator(".shared-day-card").first
            busy = day.locator(".shared-block").last
            expect(busy).to_contain_text(sunday.strftime("%m-%d 23:30"))
            expect(busy).to_contain_text(monday.strftime("%m-%d 00:30"))
            expect(day).not_to_contain_text("Private meeting")
            chip = day.locator(".chip.pick").first
            expect(chip).to_contain_text(sunday.strftime("%m-%d"))
            slot = data["days"][0]["free_slots"][0]
            chip.click()
            form = panel.locator("form")
            expect(form.locator("input[type=date]")).to_have_value(sunday.isoformat())
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
            assert panel.locator(".shared-day-card").evaluate_all("els => els.every(e => e.scrollWidth <= e.clientWidth + 1)")
            if folder := os.getenv("ORBIT_ACCEPTANCE_DIR"):
                Path(folder).mkdir(parents=True, exist_ok=True)
                label = "peer" if viewer is peer else "guest"
                panel.locator(".shared-week-grid").screenshot(path=str(Path(folder) / f"calendar-{width}-{label}.png"))

            if viewer is guest:
                form.locator('input[maxlength="40"]').fill("Guest")
            title = form.locator('input[maxlength="120"]')
            title.fill("Agenda")
            # Convert an invalid 23:30–00:30 host range without assuming the current DST offset.
            host_start = datetime.combine(sunday, time(23, 30), shanghai)
            for i in range(2):
                wall = (host_start + timedelta(hours=i)).astimezone(la)
                form.locator("input[type=time]").nth(i).fill(wall.strftime("%H:%M"))
            submit = form.get_by_role("button", name="发送给对方确认")
            with page.expect_response(lambda r: r.url.endswith("/propose")) as result:
                submit.click()
            assert result.value.status == 422
            expect(page.locator("body")).to_contain_text("午夜")
            expect(title).to_have_value("Agenda")
            chip.click()
            with page.expect_response(lambda r: r.url.endswith("/propose")) as result:
                submit.click()
            assert result.value.status == 201
            tid = result.value.json()["triage_id"]
            saved = call(f"triage/{tid}/decide", "POST", {"action": "approve"})
            assert (saved["date"], saved["start"], saved["end"]) == (monday.isoformat(), slot["start"], slot["end"])

        page = host.new_page()
        access = drawer(page, "协作与权限")
        enabled = access.get_by_role("checkbox", name="开启专属链接")
        enabled.click()
        expect(enabled).not_to_be_checked()
        expect(page.locator("body")).to_contain_text("原链接已失效")
        enabled.click()
        expect(enabled).to_be_checked()
        expect(access.locator(".copy-row code")).not_to_contain_text(token)
        assert guest.request.get(origin + "/api/public/portal/" + token).status == 404
        assert not errors, errors
        print(f"{width}x{height} passed for guest and peer dates, approval, retries and old-link revocation")


if __name__ == "__main__":
    env = {k: os.environ[k] for k in ("PATH", "LANG", "HOME", "TMPDIR") if k in os.environ}
    with patch.dict(os.environ, dict(env, PYTHONDONTWRITEBYTECODE="1", ORBIT_HEARTBEAT_SEC="0"), clear=True):
        base, process, directory = _start_ephemeral_orbit()
    try:
        with sync_playwright() as pw, closing(_launch_browser(pw)) as chrome:
            for size in [(1440, 900), (1120, 860), (430, 860), (390, 844)]:
                verify(chrome, base, *size)
    finally:
        _stop_ephemeral_orbit(process, directory)
