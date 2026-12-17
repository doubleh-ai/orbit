"""Run the public calendar handoff in isolated Chrome against a local web build."""

from contextlib import ExitStack, closing
from datetime import date, datetime, time, timedelta
import os
from pathlib import Path
import secrets
from tempfile import TemporaryDirectory
from zoneinfo import ZoneInfo

from playwright.sync_api import expect, sync_playwright

from verify_workspace_sync import ROOT, server


def verify(browser, origin, width, height, lang):
    zh = lang == "zh"
    shanghai, la = ZoneInfo("Asia/Shanghai"), ZoneInfo("America/Los_Angeles")
    host_name = "小林" if zh else "Avery"
    guest_name = "小雨" if zh else "Taylor"
    agenda = "下周计划" if zh else "Next week's plan"
    note = "一起确认出行时间" if zh else "Confirm our travel dates"
    private_title = "Private family appointment"
    errors = []
    with ExitStack() as stack:
        def context():
            ctx = stack.enter_context(closing(browser.new_context(
                viewport={"width": width, "height": height}, is_mobile=width < 500, has_touch=width < 500,
                locale="zh-CN" if zh else "en-US", timezone_id=str(shanghai),
                service_workers="block", reduced_motion="reduce",
            )))
            ctx.route("**/*", lambda r: r.continue_() if r.request.url.startswith(origin + "/") else r.abort())
            ctx.set_default_timeout(8000)
            ctx.on("page", lambda p: p.on("pageerror", lambda e: errors.append(str(e))))
            return ctx

        host, guest = context(), context()
        reg = host.request.post(origin + "/api/auth/register", data={
            "username": f"calendar{width}", "password": secrets.token_urlsafe(20), "display_name": host_name,
            "timezone": str(shanghai), "locale": lang,
        })
        assert reg.ok, reg.status
        headers = {"X-Orbit-CSRF": reg.json()["csrf"]}

        def call(path, method="GET", body=None):
            reply = host.request.fetch(origin + "/api/" + path, method=method, headers=headers, data=body)
            assert reply.ok, (path, reply.status)
            return reply.json()

        state = call("state")
        today = date.fromisoformat(state["today"])
        monday = today + timedelta(days=7 - today.weekday())
        tuesday = monday + timedelta(days=1)
        token = call("delegation/settings", "PATCH", {
            "link_enabled": True, "schedule_detail_tier": "free_busy", "allow_view_schedule": True, "allow_propose": True,
        })["link_token"]
        url = origin + "/api/public/portal/" + token
        page = guest.new_page()
        page.goto(origin + "/?portal=" + token)
        panel = page.locator(".portal-main")
        heading = panel.locator(".portal-proposal")
        form = panel.locator("form")
        choice = form.locator(".portal-choice")
        name = form.locator('input[maxlength="40"]')
        title = form.locator('input[maxlength="120"]')
        details = form.locator('input[maxlength="240"]')
        submit = form.locator("button.primary")
        alert = panel.get_by_role("alert")

        def check_fields():
            for field, value in ((name, guest_name), (title, agenda), (details, note)):
                expect(field).to_have_value(value)

        def check_time(day, zone):
            start, end = [datetime.combine(day, time(hour), shanghai).astimezone(zone) for hour in (9, 10)]
            expect(form.locator("input[type=date]")).to_have_value(start.date().isoformat())
            for pos, when in enumerate((start, end)):
                expect(form.locator("input[type=time]").nth(pos)).to_have_value(when.strftime("%H:%M"))
            rows = choice.locator(":scope > div")
            expect(rows).to_have_count(2 if zone == la else 1)
            if zone == la:
                expect(rows.first).to_contain_text("洛杉矶" if zh else "Los Angeles")
                expect(rows.first).to_contain_text(f"{start:%Y-%m-%d} {start:%H:%M}–{end:%H:%M}")
            expect(rows.last).to_contain_text("上海" if zh else "Shanghai")
            expect(rows.last).to_contain_text(f"{day} 09:00–10:00")

        def select_first(day):
            card = panel.locator(f'.shared-day-card:has(time[datetime="{day}"])')
            chip = card.locator(".chip.pick").first
            chip.click()
            expect(chip).to_have_attribute("aria-pressed", "true")
            expect(heading).to_be_focused()
            expect(heading).to_be_in_viewport()

        def book_private(day):
            call("schedule/blocks", "POST", {
                "date": day.isoformat(), "title": private_title, "start": "09:00", "end": "10:00",
            })

        panel.get_by_role("button", name="下一周" if zh else "Next week").click()
        select_first(monday)
        check_time(monday, shanghai)
        name.fill(guest_name)
        title.fill(agenda)
        details.fill(note)
        panel.get_by_role("button", name="你的所在时区" if zh else "Your timezone").click()
        page.get_by_role("option", name="LAX").click()
        zone_label = panel.locator(".select-btn.inline .select-label").first
        expect(zone_label).to_contain_text("LAX")
        assert zone_label.evaluate("el => el.scrollWidth <= el.clientWidth + 1")
        check_time(monday, la)
        check_fields()
        heading.evaluate("el => el.scrollIntoView({block: 'start'})")
        expect(choice).to_be_in_viewport(ratio=1)
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
        assert choice.evaluate("el => el.scrollWidth <= el.clientWidth + 1")
        if folder := os.getenv("ORBIT_ACCEPTANCE_DIR"):
            Path(folder).mkdir(parents=True, exist_ok=True)
            page.screenshot(path=str(Path(folder) / f"{width}-choice.png"))

        # A previously free hour becomes busy while the visitor is typing.
        book_private(monday)
        with page.expect_response(lambda r: r.url.startswith(url + "?")) as refreshed, \
                page.expect_response(url + "/propose") as conflict:
            submit.click()
        assert conflict.value.status == 409 and conflict.value.json()["detail"] == "slot_changed"
        assert private_title not in conflict.value.text() and private_title not in refreshed.value.text()
        assert len(call("state")["triage"]) == len(state["triage"])
        expect(alert).to_contain_text("这个时段已不可选" if zh else "This slot is no longer available")
        expect(submit).to_be_disabled()
        expect(panel).not_to_contain_text(private_title)
        check_fields()
        alert.get_by_role("button").click()
        expect(panel.locator(".portal-weeks")).to_be_focused()
        select_first(tuesday)
        check_time(tuesday, la)
        check_fields()

        # Commit the request, but drop the network response before the visitor receives it.
        stored = []

        def lose_reply(route):
            saved = route.fetch()
            stored.append((route.request.post_data_json, saved.status, saved.json()))
            route.abort("failed")

        page.route(url + "/propose", lose_reply, times=1)
        submit.click()
        expect(alert).to_contain_text("暂时没收到回执" if zh else "No receipt yet")
        expect(heading).to_be_focused()
        check_fields()
        body, status, result = stored[0]
        assert status == 201 and body["request_id"] and body["require_free"]
        assert body["request_id"] != conflict.value.request.post_data_json["request_id"]
        with page.expect_response(url + "/propose") as retried:
            submit.click()
        assert retried.value.request.post_data_json == body
        assert retried.value.status == 201 and retried.value.json() == result
        expect(panel.locator(".notice[role=status]")).to_contain_text("已送达" if zh else "Delivered to")
        triage = call("state")["triage"]
        request_id = result["triage_id"]
        assert len(triage) == len(state["triage"]) + 1
        assert not next(item for item in triage if item["id"] == request_id)["stale"]

        # Owner-side confirmation must check the very same Shanghai interval once more.
        book_private(tuesday)
        owner = host.new_page()
        owner.goto(origin + "/#today")
        card = owner.locator(f"#today-item-{request_id}")
        expect(card).to_contain_text(agenda)
        expect(card.locator(".today-missed")).to_contain_text("如需改期" if zh else "Check a new time")
        expect(card.get_by_role("button", name="批准并排入日程" if zh else "Approve and schedule")).to_have_count(0)
        approve = host.request.post(origin + f"/api/triage/{request_id}/decide", headers=headers, data={"action": "approve"})
        assert approve.status == 409
        assert next(item for item in call("state")["triage"] if item["id"] == request_id)["stale"]

        call("delegation/settings", "PATCH", {"link_enabled": False})
        for restore in (True, False):
            with page.expect_response(lambda r: r.url.startswith(url)) as denied:
                if restore:
                    page.evaluate("window.dispatchEvent(new PageTransitionEvent('pageshow', { persisted: true }))")
                else:
                    page.reload()
            assert denied.value.status == 404
            expect(alert).to_contain_text("该访问链接不存在" if zh else "This portal link is unavailable")
            expect(panel.locator(".shared-day-card, form, .portal-proposal")).to_have_count(0)
            for secret in (host_name, private_title, agenda):
                assert secret not in denied.value.text()
                expect(panel).not_to_contain_text(secret)
        assert not errors, errors
        print(f"{width}x{height} {lang} passed dual dates, conflict, retry, stale approval and revocation")


if __name__ == "__main__":
    dist = Path(os.getenv("ORBIT_ACCEPTANCE_DIST", ROOT / "web" / "dist"))
    with TemporaryDirectory() as temp, server(dist, Path(temp)) as base, sync_playwright() as pw, \
            closing(pw.chromium.launch(channel="chrome", headless=True)) as browser:
        verify(browser, base, 390, 844, "zh")
        verify(browser, base, 1440, 900, "en")
