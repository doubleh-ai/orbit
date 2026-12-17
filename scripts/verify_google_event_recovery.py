"""Recover lost Calendar replies across two isolated Chrome sessions on one demo grant.

Run against web/dist or ORBIT_ACCEPTANCE_DIST. Set ORBIT_ACCEPTANCE_DIR for screenshots.
"""
from contextlib import ExitStack, closing
import json
import os
from pathlib import Path
import sqlite3
import tempfile

from playwright.sync_api import expect, sync_playwright

from ui_viewport_gate import GEOMETRIC_AUDIT_JS
from verify_work_actions import STYLES, capture
from verify_workspace_sync import ROOT, server


def exercise(browser, origin, database, devices, lang, theme, skin):
    zh = lang == "zh"
    title = "湖边散步" if zh else "Lakeside walk"
    api = origin + "/api/google/"
    event, confirm, receipt = api + "event", api + "confirm", api + "receipt/calendar/"
    previews, writes, reads, errors = [], [], [], []
    dropped = set()
    expected_conflicts = set()

    def local(route):
        if not route.request.url.startswith(origin + "/"):
            errors.append("outbound request")
            return route.abort()
        route.continue_()

    def monitor(request):
        if request.url == event:
            assert request.method == "POST"
            previews.append(request.post_data_json)
        elif request.url == confirm:
            assert request.method == "POST" and request.post_data_json["kind"] == "calendar"
            writes.append(request.post_data_json["ticket"])
        elif request.url.startswith(receipt):
            reads.append((request.method, request.url.removeprefix(receipt)))
        elif request.url == event + "/check":
            errors.append("Unexpected provider lookup for a demo receipt")

    def console(message):
        if message.type == "error" and not (message.location.get("url") in dropped
                                            and message.text.startswith("Failed to load resource:")):
            errors.append(message.text)

    def lose_reply(route):
        # The real demo handler must have finished saving before the client loses the response.
        response = route.fetch()
        assert response.ok and response.json()["status"] == "done"
        dropped.add(route.request.url)
        route.abort("failed")

    def saved():
        with closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)) as db:
            rows = db.execute("""SELECT name,value FROM google_cache JOIN google_grants USING(generation)
                WHERE demo=1 AND kind='calendar' AND (name LIKE 'confirm/%' OR name LIKE 'event-write/%')""")
            tickets, markers = set(), []
            for name, value in rows:
                record = json.loads(value)
                if name.startswith("event-write/"):
                    assert record["status"] == "done" and title not in value and "2035-05-06" not in value
                    markers.append(record["ticket"])
                elif record["status"] == "done":
                    tickets.add(name.split("/")[-1])
            assert len(markers) == len(tickets) and set(markers) == tickets
            return tickets

    def button(page, cn, en):
        return page.locator(".og-pane").get_by_role("button", name=cn if zh else en, exact=True)

    def press(target):
        target.tap() if target.page.viewport_size["width"] < 500 else target.click()

    def calendar(page):
        card = page.locator(".orbit-google")
        press(card.locator(".og-summary"))
        press(card.locator("[data-kind=calendar]"))
        expect(card.locator("[data-kind=calendar]")).to_have_attribute("aria-pressed", "true")
        assert page.evaluate("document.documentElement.dataset.skin") == skin
        assert page.evaluate("document.documentElement.classList.contains('dark')") == (theme == "dark")

    def refs(page):
        return page.evaluate("""title => {
            const pending = key => key.startsWith("orbit.google.pending.");
            if (Object.keys(localStorage).some(pending) ||
                [localStorage,sessionStorage].some(s => Object.values(s).some(v => v.includes(title) ||
                        v.includes("2035-05-06")))) {
                throw Error("Private calendar data persisted");
            }
            return Object.fromEntries(Object.entries(sessionStorage).filter(([key]) => pending(key)));
        }""", title)

    def status(page, result, stage):
        panel = page.locator(".og-change")
        expect(panel).to_have_attribute("data-status", result)
        expect(button(page, "确认写入", "Confirm write")).to_have_count(0)
        expect(button(page, "重试本次写入", "Retry this change")).to_have_count(0)
        expect(panel.locator("button").first).to_be_enabled()
        if result != "unknown":
            expect(panel.locator("button")).to_have_count(1)
            expect(button(page, "关闭", "Close")).to_be_enabled()
            assert not refs(page)
        if result == "done":
            expect(panel).to_contain_text("已写入" if zh else "Saved")
        elif result == "unknown":
            expect(button(page, "查询原操作", "Check receipt")).to_be_enabled()
            expect(panel).to_contain_text("暂时无法确认是否写入日历" if zh else "Calendar write not yet verified")
            expect(panel).to_contain_text("不会再次写入" if zh else "It won’t add it again")
        else:
            expect(panel).to_contain_text(title)
            expect(panel).to_contain_text("本次未重复添加" if zh else "No duplicate was added")
        panel.evaluate("el=>el.scrollIntoView({block:'center'})")
        expect(panel).to_be_in_viewport(ratio=.98)
        audit = page.evaluate(GEOMETRIC_AUDIT_JS)
        for key in ("docOverflowPx", "viewportClip", "cardClip", "crushedText", "wrappedPills",
                    "misalignedSelects", "dockOverlap"):
            assert not audit[key], (stage, key, audit[key])
        width = page.viewport_size["width"]
        bounds = panel.bounding_box()
        assert bounds and bounds["x"] >= 0 and bounds["x"] + bounds["width"] <= width + 1
        assert panel.evaluate("""el => el.scrollWidth <= el.clientWidth + 1 &&
            [...el.querySelectorAll("button")].every(button => {
                const b = button.getBoundingClientRect();
                return (innerWidth > 500 || b.height >= 44) &&
                    button.contains(document.elementFromPoint(b.x+b.width/2,b.y+b.height/2));
            })"""), stage
        capture(page, f"calendar-{width}-{lang}-{theme}-{skin}", stage)

    def close(page):
        # Chrome groups a fast tap on the newly positioned Close button with
        # the previous Check receipt tap. Orbit intentionally ignores double taps.
        if page.viewport_size["width"] < 500:
            page.wait_for_timeout(550)
        press(button(page, "关闭", "Close"))
        expect(page.locator(".og-pane input:not([type])")).to_be_enabled()
        assert not refs(page)

    def plan(page, end="09:30", duplicate=False):
        page.locator(".og-pane input:not([type])").fill(title)
        dates = page.locator(".og-pane input[type=datetime-local]")
        dates.first.fill("2035-05-06T09:00")
        dates.last.fill("2035-05-06T" + end)
        silent = end in {"09:45", "10:00"}
        toggle = page.locator(".og-silent input")
        expect(toggle).not_to_be_checked()
        if silent:
            press(page.locator(".og-silent"))
            expect(toggle).to_be_checked()
            capture(page, f"calendar-{page.viewport_size['width']}-{lang}-{theme}-{skin}", "reminders")
        with page.expect_response(event) as planned:
            press(button(page, "预览改动", "Preview change"))
        assert planned.value.ok
        result = planned.value.json()
        panel = page.locator(".og-change")
        expect(panel).to_contain_text(title)
        expect(panel).to_contain_text(f"09:00 – {end}")
        expect(panel).to_contain_text("Asia/Shanghai · UTC+8")
        assert (result["preview"].get("reminders") == "none") == silent
        expect(panel.get_by_text("本次不使用 Google 日历提醒" if zh else
                                 "No Google Calendar reminders for this event")).to_have_count(int(silent))
        if duplicate:
            assert result["receipt"] == {"status": "duplicate"}
            status(page, "duplicate", "duplicate-preview")
            return
        expect(button(page, "确认写入", "Confirm write")).to_be_enabled()
        assert not refs(page)
        return result["ticket"]

    def check_feedback(page):
        feedback = page.locator('.og-pane [role=status]').filter(has_text="5 分钟" if zh else "5 minutes")
        expect(feedback).to_be_in_viewport(ratio=.98)
        expect(page.locator(".og-change")).to_have_count(0)
        expect(page.locator(".og-pane input:not([type])")).to_have_value(title)
        # Sticky settings tabs can obscure the last line even with a 100%
        # intersection ratio. Check the actual hit targets before any scroll.
        for element in (feedback, button(page, "预览改动", "Preview change")):
            hidden = element.evaluate("""el => {
                const b = el.getBoundingClientRect(), x = b.x + b.width / 2;
                return [b.top + 2, b.top + b.height / 2, b.bottom - 2]
                    .filter(y => !el.contains(document.elementFromPoint(x, y)));
            }""")
            assert not hidden, (page.viewport_size, "obscured at y", hidden)
        assert not refs(page) and saved() == {a, c, d}

    def interrupted(page):
        page.route(confirm, lose_reply, times=1)
        page.route(receipt + "*", lose_reply, times=1)
        press(button(page, "确认写入", "Confirm write"))
        status(page, "unknown", "unknown")

    with ExitStack() as stack:
        pages, sessions = [], []
        for width, height in devices:
            ctx = stack.enter_context(closing(browser.new_context(
                viewport={"width": width, "height": height}, is_mobile=width < 500, has_touch=width < 500,
                locale="zh-CN" if zh else "en-US", timezone_id="Asia/Shanghai",
                reduced_motion="reduce", service_workers="block",
            )))
            ctx.route("**/*", local)
            login = ctx.request.post(origin + "/api/auth/demo")
            assert login.ok
            sessions.append(login.json())
            if not pages:
                headers = {"X-Orbit-CSRF": login.json()["csrf"]}
                assert ctx.request.patch(origin + "/api/me/preferences", headers=headers,
                                         data=dict(locale=lang, theme=theme, skin=skin)).ok
                grant = ctx.request.post(api + "begin", headers=headers,
                                         data=dict(kind="calendar", demo=True, lifetime="ongoing"))
                assert grant.ok and grant.json()["demo"]
            page = ctx.new_page()
            page.set_default_timeout(7000)
            page.on("pageerror", lambda err: errors.append(str(err)))
            page.on("console", console)
            page.on("request", monitor)
            page.on("response", lambda r: errors.append(r.status) if r.status >= 400
                    and not (r.status == 409 and (
                        (r.url == confirm and r.request.post_data_json["ticket"] in expected_conflicts)
                        or (r.url.startswith(receipt) and r.url.removeprefix(receipt) in expected_conflicts)))
                    else None)
            page.add_init_script("sessionStorage.setItem('orbit.focus_agents_tab','time')")
            page.goto(origin + "/#agents")
            calendar(page)
            pages.append(page)
        assert sessions[0]["user"]["id"] == sessions[1]["user"]["id"]
        assert sessions[0]["csrf"] != sessions[1]["csrf"]
        first, other = pages
        a, b = plan(first), plan(other)
        assert a != b and previews[0] == previews[1] and not writes and not saved()

        # One lost POST reply must resolve via a GET of the same session's ticket.
        first.route(confirm, lose_reply, times=1)
        press(button(first, "确认写入", "Confirm write"))
        status(first, "done", "recovered")
        close(first)
        assert writes == [a] and reads == [("GET", a)] and saved() == {a}

        # An earlier preview on another device must not produce a second done receipt.
        with other.expect_response(confirm) as stale:
            press(button(other, "确认写入", "Confirm write"))
        assert stale.value.ok and stale.value.json() == {"status": "duplicate"}
        status(other, "duplicate", "duplicate-confirm")
        close(other)
        other.reload()
        calendar(other)
        plan(other, duplicate=True)
        close(other)
        assert len(previews) == 3 and previews[2] == previews[0]
        assert writes == [a, b] and reads == [("GET", a)] and saved() == {a}

        # Changing the end time is intentional. Lose both responses, then recover on reload.
        c = plan(first, "09:45")
        interrupted(first)
        user = sessions[0]["user"]["id"]
        reference = {f"orbit.google.pending.{user}.calendar": previews[-1]["revision"] + "." + c}
        assert refs(first) == reference and not refs(other)
        first.reload()
        calendar(first)
        status(first, "unknown", "after-refresh")
        assert refs(first) == reference and reads == [("GET", a), ("GET", c)]
        press(button(first, "查询原操作", "Check receipt"))
        status(first, "done", "verified")
        close(first)
        assert writes == [a, b, c] and reads == [("GET", a), ("GET", c), ("GET", c)]
        assert saved() == {a, c}

        # The device preference must suppress even an opaque reference on a shared device.
        other.evaluate("localStorage.setItem('orbit.device.no-cache','1')")
        other.reload()
        calendar(other)
        d = plan(other, "10:00")
        interrupted(other)
        assert not refs(other)
        other.reload()
        calendar(other)
        expect(other.locator(".og-pane input:not([type])")).to_be_enabled()
        expect(other.locator(".og-change")).to_have_count(0)
        assert not refs(other)
        assert len(previews) == 5 and writes == [a, b, c, d]
        assert reads == [("GET", a), ("GET", c), ("GET", c), ("GET", d)]
        assert saved() == {a, c, d} and not errors, errors
        # A recent write from a disconnected grant can still be settling.
        # Exercise the UI without creating a second event or reviving an old ticket.
        for page in pages:
            ref = plan(page, "10:15")
            expected_conflicts.add(ref)
            dropped.add(confirm)
            page.route(confirm, lambda route: route.fulfill(status=409, json={"detail": "google_event_pending"}), times=1)
            press(button(page, "确认写入", "Confirm write"))
            check_feedback(page)
            capture(page, f"calendar-{page.viewport_size['width']}-{lang}-{theme}-{skin}", "pending-reconnect")
        assert len(previews) == 7 and len(writes) == 6 and set(writes[-2:]) == expected_conflicts
        assert len(reads) == 4 and not errors, errors
        # If the rejection itself is lost, checking the local receipt must
        # retire the same preview and keep the typed title for a fresh one.
        for page, reason in zip(pages, ("google_calendar_pending", "google_event_pending")):
            ref = plan(page, "10:30")
            expected_conflicts.add(ref)
            dropped.add(receipt + ref)
            page.route(confirm, lambda route: route.abort("failed"), times=1)
            page.route(receipt + ref, lambda route: route.fulfill(status=409, json={"detail": reason}), times=1)
            press(button(page, "确认写入", "Confirm write"))
            check_feedback(page)
            assert reads[-1] == ("GET", ref)
        assert len(previews) == 9 and len(writes) == 8 and set(writes[-4:]) == expected_conflicts
        assert len(reads) == 6 and not errors, errors
        print(devices, lang, theme, skin, "5 normal previews, 4 confirmations, 4 receipt reads, 3 distinct saves, 4 blocked replays (2 lost replies) OK",
              flush=True)


if __name__ == "__main__":
    dist = Path(os.getenv("ORBIT_ACCEPTANCE_DIST", ROOT / "web/dist"))
    with sync_playwright() as pw, closing(
        pw.chromium.launch(channel="chrome", args=["--disable-background-networking",
                                                    "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1"])
    ) as chrome:
        for index, style in enumerate(STYLES):
            for pair in (((390, 844), (1440, 900)), ((1120, 860), (430, 860))):
                # Reauthorizing the same account retains its duplicate guards.
                with tempfile.TemporaryDirectory() as temp, server(dist, Path(temp)) as base:
                    exercise(chrome, base, Path(temp) / "db/orbit.db", pair[::-1] if index % 2 else pair, *style)
