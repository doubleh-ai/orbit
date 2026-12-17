"""Two isolated Chrome profiles and local Orbit, with no linked services or remote model.

Run .venv/bin/python scripts/verify_family_day.py after building the web app.
ORBIT_ACCEPTANCE_DIR saves screenshots and a JSONL action log. ORBIT_FAMILY_CASES can
select e.g. 390-zh-light,1440-en-dark. Every run gets a fresh disposable database.
The chat shortcut is the measured route. Two manual controls are saved separately.
"""
from contextlib import ExitStack, closing
from datetime import date, timedelta
import json
import os
from pathlib import Path
import secrets
import tempfile
from urllib.parse import urlsplit

from playwright.sync_api import expect, sync_playwright

from verify_workspace_sync import ROOT, server


def exercise(browser, dist, folder, case, *, manual=False):
    size, lang, theme = case.split("-")
    width = int(size)
    height = {390: 844, 430: 860, 1120: 860, 1440: 900}[width]
    mobile, zh = width < 500, lang == "zh"
    out = folder / case
    out.mkdir(parents=True, exist_ok=True)
    errors, tabs, proposals = [], {}, []
    reads, offers = [], []
    shortcut_label = "查看 @rowan 的共享日程" if zh else "View @rowan’s shared calendar"
    shared_path = "/api/delegation/peers/rowan/schedule"
    family = "接孩子去钢琴课 QL71" if zh else "School pickup for piano QL71"
    project = "工作周会 QA72" if zh else "Work review QA72"
    private = "陪家人复诊 XK73" if zh else "Family appointment XK73"
    change = "家人临时接送 XK74" if zh else "Emergency pickup XK74"
    meeting = "接口评审 QA75" if zh else "Interface review QA75"
    with ExitStack() as stack:
        journal = stack.enter_context((out / "actions.jsonl").open("w", encoding="utf-8"))
        temp = stack.enter_context(tempfile.TemporaryDirectory())
        origin = stack.enter_context(server(dist, Path(temp)))

        def log(action, **data):
            line = json.dumps({"action": action, **data}, ensure_ascii=False)
            print(case, line, flush=True)
            print(line, file=journal, flush=True)

        log("setup", route="manual" if manual else "chat", viewport=[width, height], chrome=browser.version, language=lang, theme=theme,
            local_only=True, synthetic_users=True, services="local engine, no API keys, no heartbeat",
            fixtures="appearance and common project membership via local API", simulated="one 503 shared calendar read")

        def gate(route):
            if route.request.url.startswith(origin + "/"):
                route.continue_()
            else:
                route.abort()
                errors.append("non-local request blocked")

        def tab(who):
            ctx = stack.enter_context(closing(browser.new_context(
                viewport={"width": width, "height": height}, is_mobile=mobile, has_touch=mobile,
                locale="zh-CN" if zh else "en-US", timezone_id="Asia/Shanghai",
                reduced_motion="reduce", service_workers="block")))
            ctx.route("**/*", gate)
            page = ctx.new_page()
            tabs[page] = who
            page.set_default_timeout(8000)
            page.on("pageerror", lambda exc: errors.append(str(exc)))
            def observe(req):
                path = urlsplit(req.url).path
                if path.endswith(("/propose", "/meeting-proposal")):
                    proposals.append(req.url)
                if who == "Avery" and path.startswith("/api/delegation/peers/") and path.endswith("/schedule"):
                    reads.append(path)

            page.on("request", observe)
            page.on("framenavigated", lambda f: log("navigate", actor=who, cabin=urlsplit(f.url).fragment)
                    if f == page.main_frame else None)
            page.goto(origin)
            expect(page.locator(".login-demo-btn")).to_be_visible()
            theme_button = page.locator(".login-pill-seg").last.locator("button").nth(int(theme == "dark"))
            if theme_button.get_attribute("aria-pressed") != "true":
                press(theme_button)
            return page

        def snap(page, name, focus=None):
            if focus is not None:
                center(focus)
            page.wait_for_timeout(180)
            page.screenshot(path=out / f"{name}.png", animations="disabled")
            log("screenshot", actor=tabs[page], file=name + ".png")
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")

        def center(el):
            el.evaluate("el => el.scrollIntoView({block:'center',behavior:'instant'})")

        def press(el):
            expect(el).to_be_visible()
            center(el)
            box = el.bounding_box()
            label = el.get_attribute("aria-label") or el.inner_text() or el.get_attribute("class")
            log("tap" if mobile else "click", actor=tabs[el.page], label=label, box=box)
            assert box and box["x"] >= -1 and box["x"] + box["width"] <= width + 1, box
            el.tap() if mobile else el.click()

        def fill(el, label, value):
            log("fill", actor=tabs[el.page], field=label, value="(synthetic, omitted)" if label == "password" else value)
            el.fill(value)
            expect(el).to_have_value(value)

        def state(page, day=None):
            result = page.context.request.get(origin + "/api/state" + ("?schedule_date=" + day if day else ""))
            assert result.ok
            return result.json()

        def setup(page, submit, path):
            with page.expect_response(origin + "/api/auth/" + path) as auth:
                press(submit)
            assert auth.value.ok
            expect(page.locator(".today-page")).to_be_visible()
            headers = {"X-Orbit-CSRF": auth.value.json()["csrf"]}
            result = page.context.request.patch(origin + "/api/me/preferences", headers=headers,
                                                data={"locale": lang, "theme": theme, "skin": "companion"})
            assert result.ok, result.status
            page.reload()
            expect(page.locator(".today-page")).to_be_visible()
            return headers

        def cabin(page, name):
            press(page.locator(f'button[data-cabin="{name}"]:visible').first)
            expect(page.locator(".personal-calendar" if name == "schedule" else ".today-page")).to_be_visible()

        def add(page, title, start, end):
            press(page.locator(".calendar-actions .primary:visible").first)
            form = page.locator(".calendar-new")
            for key, value in (("title", title), ("date", day), ("start", start), ("end", end)):
                fill(form.locator(f"input[name={key}]"), key, value)
            with page.expect_response(origin + "/api/schedule/blocks") as response:
                press(form.locator(".primary"))
            assert response.value.status == 201
            expect(form).to_be_hidden()
            block = page.locator(f'.blk[data-block-id="{response.value.json()["id"]}"]')
            expect(block).to_be_visible()
            return block

        def drawer(page, access):
            tools = page.locator('button[aria-controls="calendar-tools"]:visible')
            if tools.get_attribute("aria-expanded") != "true":
                press(tools)
            label = ("协作与权限" if zh else "Sharing & Access") if access else ("他人行程" if zh else "Shared Schedules")
            button = page.locator("#calendar-tools").get_by_role("button", name=label)
            if button.get_attribute("aria-expanded") != "true":
                press(button)
            return page.locator(".delegation-drawer")

        def ask(text, expected, label, *, keep_open=False):
            press(me.locator(".perch-stage:visible").first)
            field = me.locator(".dock-composer textarea")
            fill(field, "Navi", text)
            replies = me.locator(".dock-body .msg.agent")
            count = replies.count()
            press(me.locator(".dock-send-circle"))
            expect(replies.nth(count)).to_contain_text(expected, timeout=12000)
            expect(me.locator(".dock-stop-btn")).to_be_hidden()
            reply = replies.last.inner_text()
            log("reply", text=reply)
            assert all(secret not in reply for secret in ("QL71", "QA72", "XK73", "XK74"))
            assert not state(me)["messages"][-1].get("action")
            snap(me, label, replies.last)
            if label in {"05-first", "09-recomputed"}:
                offers.append(replies.last.get_attribute("data-message-id"))
            if label == "12-personal":
                # Verify both previously active cards are still mounted and no longer actionable.
                assert len(set(offers)) == 2 and all(offers)
                for message_id in offers:
                    old = me.locator(f'.msg.agent[data-message-id="{message_id}"]')
                    expect(old).to_have_count(1)
                    expect(old.locator(".meeting-offer")).to_have_count(0)
                expect(me.get_by_role("button", name=shortcut_label, exact=True)).to_have_count(0)
            if not keep_open:
                press(me.locator(".dock-back-btn:visible, .dock-close-btn:visible").first)
                expect(field).to_be_hidden()
            return reply

        try:
            me = tab("Avery")
            snap(me, "01-login")
            headers = setup(me, me.locator(".login-demo-btn"), "demo")
            initial = state(me)
            assert initial["user"]["username"] == "avery"
            # The demo deliberately reserves Friday afternoons. Test conflict recovery
            # on an otherwise available afternoon without overriding that preference.
            tomorrow = date.fromisoformat(initial["today"]) + timedelta(days=1)
            day = str(tomorrow + timedelta(days=1) if tomorrow.weekday() == 4 else tomorrow)
            peer = tab("Rowan")
            press(peer.locator(".login-mode-link"))
            for key, value in (("username", "rowan"), ("display", "Rowan"), ("password", secrets.token_urlsafe(20))):
                fill(peer.locator(f".login-form input[name={key}]"), key, value)
            setup(peer, peer.locator(".login-submit"), "register")
            pid = next(p["id"] for p in initial["projects"] if p["slug"] == "orbit-launch")
            shared = me.context.request.post(origin + f"/api/projects/{pid}/members", headers=headers,
                                             data={"username": "rowan", "role": "editor"})
            assert shared.ok, shared.status
            cabin(me, "schedule")
            home = add(me, family, "15:00", "15:30")
            work = add(me, project, "15:15", "15:45")
            for block in (home, work):
                expect(block).to_have_attribute("data-conflict", "true")
            snap(me, "02-conflict", home)
            cabin(peer, "schedule")
            add(peer, private, "15:45", "16:15")
            access = drawer(peer, True)
            press(access.get_by_role("button", name="选择成员" if zh else "Select member", exact=True))
            press(peer.get_by_role("option", name="@avery"))
            pane = access.locator(".delegation-pane").last
            snap(peer, "03-busy-only", pane)
            with peer.expect_response(origin + "/api/delegation/grants/avery") as grant:
                press(pane.locator(".primary"))
            assert grant.value.ok and grant.value.request.post_data_json["schedule_detail_tier"] == "free_busy"
            query = f"@rowan 在 {day} 15:00 有空吗？" if zh else f"Is @rowan free at 15:00 on {day}?"
            group = f"@alex 和 @rowan 在 {day} 15:00 都有空吗？" if zh else f"Are @alex and @rowan free at 15:00 on {day}?"
            choice = ask(group, "指定一位" if zh else "specify one contact", "04-multiple")
            assert "@rowan" in choice and "@alex" in choice and "→" not in choice
            scope = "双方 Orbit 日历" if zh else "both Orbit calendars"
            first = ask(query, scope, "05-first", keep_open=not manual)
            assert "16:15–16:45" in first and "15:45–16:15" not in first
            assert not proposals
            shared_url = origin + shared_path
            assert {"alex", "rowan"} <= {p["username"] for p in state(me)["delegation"]["shared_with_me"]}
            peers = me.locator(".delegation-drawer")
            picker = peers.get_by_role("button", name="选择成员日程" if zh else "Choose teammate")
            if manual:
                drawer(me, False)
                press(picker)
                target = me.get_by_role("option", name="@rowan")
            else:
                assert not reads, reads
                target = me.locator(".dock-body .msg.agent").last.get_by_role("button", name=shortcut_label, exact=True)
                expect(target).to_be_enabled()
                center(target)
                expect(target).to_be_in_viewport(ratio=0.99)
                assert target.evaluate("el => el.scrollWidth <= el.clientWidth + 1")
            # Install before pressing the card. Include a start_date only when the UI requested one.
            me.route(lambda url: url.split("?")[0] == shared_url,
                     lambda route: route.fulfill(status=503, json={"detail": "synthetic outage"}), times=1)
            with me.expect_response(lambda r: r.url.split("?")[0] == shared_url) as failed:
                press(target)
            assert failed.value.status == 503
            expect(me.locator(".dock-composer textarea")).to_be_hidden()
            expect(picker).to_contain_text("@rowan")
            if not manual:
                assert reads == [shared_path], reads
            log("calendar-entry", status=503, peer="rowan", reads=reads)
            retry = peers.get_by_role("button", name="重试" if zh else "Retry", exact=True)
            expect(retry).to_be_visible()
            expect(peers.locator(".shared-week-grid")).to_have_count(0)
            expect(peers.locator("form .primary")).to_be_disabled()
            snap(me, "06-failed-read", retry)
            with me.expect_response(failed.value.url) as response:
                press(retry)
            assert response.value.status == 200 and not proposals
            payload = response.value.json()
            assert payload["host"]["username"] == "rowan"
            if manual and date.fromisoformat(day).weekday() == 0:
                with me.expect_response(shared_url + "?start_date=*") as response:
                    press(peers.get_by_role("button", name="下一周" if zh else "Next week"))
                payload = response.value.json()
            report = next(r for r in payload["days"] if r["date"] == day)
            assert payload["permissions"]["schedule_detail_tier"] == "free_busy"
            assert "XK73" not in str(payload) and "15:45" in str(report)
            busy = peers.locator(f'.shared-day-card:has(time[datetime="{day}"])')
            expect(busy).to_contain_text("15:45")
            if not manual:
                expect(busy).to_have_attribute("data-target-day", "true")
                expect(busy).to_be_in_viewport()
                assert "grant_version=" in response.value.url
                log("target-day", date=day, recipient=payload["host"]["username"], start=payload["start_date"])
            expect(peers).not_to_contain_text("XK73")
            log("retry-succeeded", status=response.value.status, occupied=report["blocks"])
            snap(me, "07-busy", busy)

            form = peers.locator("form")
            fill(form.locator('input[type="text"][maxlength="120"]'), "meeting", meeting)
            if manual:
                fill(form.locator('input[type="date"]'), "date", day)
            else:
                expect(form.locator('input[type="date"]')).to_have_value(day)
                expect(form.locator('input[type="time"]').first).to_have_value("")
                expect(form.locator('input[type="time"]').last).to_have_value("")
                expect(form.locator("button.primary")).to_be_disabled()
            fill(form.locator('input[type="time"]').first, "start", "16:15")
            fill(form.locator('input[type="time"]').last, "end", "16:45")
            snap(me, "08-proposal", form)
            with me.expect_response(origin + "/api/delegation/peers/rowan/propose") as submitted:
                press(form.locator("button.primary"))
            assert submitted.value.status == 201 and len(proposals) == 1
            body = submitted.value.request.post_data_json
            assert (body["date"], body["start"], body["end"]) == (day, "16:15", "16:45")
            tid = submitted.value.json()["triage_id"]
            log("proposal", status=201, triage_id=tid, recipient="Rowan")
            original = next(i for i in state(peer)["triage"] if i["id"] == tid)
            assert meeting in str(original) and not original.get("stale")
            assert all(key not in str(original) for key in ("QL71", "QA72"))
            assert meeting not in str(state(peer, day)["schedule"])

            add(peer, change, "16:15", "16:45")
            expect(busy).to_contain_text("16:45", timeout=12000)
            expect(peers).not_to_contain_text("XK74")
            updated = ask(query, scope, "09-recomputed")
            assert "16:45–17:15" in updated and "16:15–16:45" not in updated
            expect(picker).to_contain_text("@rowan")
            fill(form.locator('input[maxlength="120"]'), "unsent draft", "Hold draft QA76")
            access = drawer(peer, True)
            with peer.expect_response(origin + "/api/delegation/grants/avery?*") as withdrawn:
                press(access.get_by_role("button", name="@avery"))
            assert withdrawn.value.status == 200
            expect(peers.locator("form")).to_have_count(0, timeout=12000)
            expect(peers.locator(".shared-week-grid")).to_have_count(0)
            expect(picker).not_to_contain_text("@rowan")
            expect(picker).not_to_contain_text("@alex")
            assert me.context.request.get(shared_url).status == 403
            snap(me, "10-revoked", picker)

            cabin(peer, "triage")
            card = peer.locator(f"#today-item-{tid}")
            expect(card).to_contain_text(meeting)
            expect(card.locator(".today-missed")).to_contain_text("原时段已有安排" if zh else "no longer free")
            expect(card.locator(".today-review, .today-reschedule")).to_have_count(0)
            press(card.locator(".today-old-plan summary"))
            expect(card.locator(".today-old-plan")).to_contain_text("16:15")
            snap(peer, "11-original-conflict", card)
            with peer.expect_response(origin + f"/api/triage/{tid}/decide") as decision:
                press(card.get_by_role("button", name="忽略" if zh else "Dismiss", exact=True))
            assert decision.value.ok and decision.value.request.post_data_json["action"] == "dismiss"
            expect(card).to_have_count(0)

            own = ask(query, "仅为我的 Orbit" if zh else "my Orbit calendar only", "12-personal")
            assert "15:45–16:15" in own and scope not in own
            assert len(proposals) == 1 and not errors, (proposals, errors)
            for page, keys in ((me, ("QL71", "QA72")), (peer, ("XK73", "XK74"))):
                final = state(page, day)
                assert all(k in str(final["schedule"]) for k in keys)
                assert "QA75" not in str(final["schedule"]) and "QA76" not in str(final["triage"])
                assert all(t["id"] != tid for t in final["triage"])

            # Explicitly resolve only the work conflict after all read-only suggestions.
            expect(work).to_have_attribute("data-conflict", "true")
            press(work.locator(".blk-title-button"))
            later = me.locator(".schedule-block-later")
            snap(me, "13-work-later", later)
            # The mobile user loses the reply after the PATCH was saved.
            # Checking the resulting time must not shift it another 30 min.
            move_url = origin + "/api/schedule/blocks/*?expected_version=*"
            attempts = []

            def deliver_move(route):
                assert route.request.method == "PATCH"
                response = route.fetch()
                attempts.append(response.status)
                if mobile:
                    route.abort("failed")
                else:
                    route.fulfill(response=response)

            me.route(move_url, deliver_move)
            press(later)
            expect(later).to_be_hidden()
            assert attempts == [200], attempts
            expect(work).to_have_attribute("title", project + " (15:45–16:15)")
            expect(home).to_have_attribute("title", family + " (15:00–15:30)")
            expect(me.locator(".calendar-conflict")).to_have_count(0)
            after = [(r["start"], r["end"]) for r in state(me, day)["schedule"] if r["track"] == "human"]
            assert sorted(after) == [("15:00", "15:30"), ("15:45", "16:15")], after
            snap(me, "14-resolved", home)
            if not manual:
                assert set(reads) == {shared_path}, reads
            log("pass", moved_work_only=True, proposals=len(proposals), stale_decision="dismiss",
                shared="16:15", changed="16:45", private_only="15:45", errors=errors)
        except Exception as exc:
            log("failure", reason=str(exc), errors=errors)
            for page, who in tabs.items():
                page.screenshot(path=out / f"failure-{who}.png", animations="disabled")
                (out / f"failure-{who}.txt").write_text(page.locator("body").inner_text(), encoding="utf-8")
            raise


if __name__ == "__main__":
    dist = Path(os.environ.get("ORBIT_ACCEPTANCE_DIST", ROOT / "web/dist"))
    folder = Path(os.environ.get("ORBIT_ACCEPTANCE_DIR") or tempfile.mkdtemp(prefix="orbit-family-"))
    cases = os.environ.get("ORBIT_FAMILY_CASES") or "390-zh-light,1440-en-dark"
    with sync_playwright() as pw, closing(pw.chromium.launch(channel="chrome", headless=True)) as browser:
        for case in cases.split(","):
            exercise(browser, dist, folder, case)
            if case in {"390-zh-light", "1440-en-dark"}:
                exercise(browser, dist, folder / "manual", case, manual=True)
