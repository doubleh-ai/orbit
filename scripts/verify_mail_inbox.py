"""Check two-tab Gmail imports and flight handoff using disposable demo accounts.

Use web/dist or ORBIT_ACCEPTANCE_DIST. Set ORBIT_ACCEPTANCE_DIR to retain screenshots.
"""
from contextlib import closing
import os
from pathlib import Path
import tempfile
import time

from playwright.sync_api import expect, sync_playwright

from ui_viewport_gate import GEOMETRIC_AUDIT_JS
from verify_history_sync import register
from verify_work_actions import STYLES, VIEWS, capture, visible_controls
from verify_workspace_sync import ROOT, server


def inbox(page):
    return page.evaluate("""async () => {
        if (!(await indexedDB.databases()).some(d => d.name === "orbit.private-input")) return [];
        return new Promise((resolve, reject) => {
            const open = indexedDB.open("orbit.private-input", 1);
            open.onerror = reject;
            open.onsuccess = () => {
                const db = open.result;
                const rows = db.transaction("inbox").objectStore("inbox").getAll();
                rows.onerror = reject;
                rows.onsuccess = () => resolve(rows.result.filter(r => r.id.includes(":draft:")));
                db.close();
            };
        });
    }""")


def exercise(ctx, origin, width, lang, theme, skin):
    zh, mobile = lang == "zh", width < 500
    label = f"mail-{width}-{lang}-{theme}-{skin}"
    repeated = ("这份草稿已在本机收件箱，未重复保存。" if zh else
                "Already in the inbox on this device. No duplicate saved.")
    api = register(ctx, origin, "mailcheck", lang)
    api("me/preferences", "PATCH", theme=theme, skin=skin)
    trip = api("projects", "POST", name="January · Osaka", domain="trip", timezone="Asia/Tokyo",
               destination="Osaka", start_date="2035-01-09", end_date="2035-01-13")["id"]
    people = [api(f"trips/{trip}/companions", "POST", display_name="林晓",
                  handle=h)["companion"]["username"] for h in ("north", "south")]
    dates = ["2035-01-09", "2035-01-12"]
    legs = [api(f"trips/{trip}/items", "POST", title="PVG → KIX", badge="QA812", kind="transit",
                date=date, day_index=day, start_time="23:00", end_time="03:20", day_offset=1,
                origin_tz="Asia/Shanghai", dest_tz="Asia/Tokyo", travelers=people)["id"]
            for date, day in zip(dates, (1, 4))]
    assert api("google/begin", "POST", kind="mail", demo=True)["demo"]
    mail = origin + "/api/google/mail"
    errors, failures, requests = [], [], []

    def local(route):
        req = route.request
        if not req.url.startswith(origin + "/"):
            errors.append("outbound request")
            return route.abort()
        path = req.url.removeprefix(origin)
        if req.method != "GET" and path.startswith(("/api/chat", "/api/trips", "/api/ledgers",
                                                   "/api/notifications", "/api/google/confirm", "/api/pwa/quick-ingest")):
            errors.append(path)
            return route.abort()
        route.continue_()

    def console(message):
        if message.type == "error" and not (message.location.get("url") == mail and
                                            message.text.startswith("Failed to load resource:")):
            errors.append(message.text)

    def press(target):
        target.tap() if mobile else target.click()

    def snap(target, stage):
        page = target.page
        target.evaluate("el => el.scrollIntoView({block:'center'})")
        expect(target).to_be_in_viewport(ratio=.98)
        bounds = target.bounding_box()
        assert bounds and bounds["x"] >= -1 and bounds["x"] + bounds["width"] <= width + 1, (stage, bounds)
        assert target.evaluate("el => el.scrollWidth <= el.clientWidth + 1"), stage
        visible_controls(target.locator("button:visible"))
        audit = page.evaluate(GEOMETRIC_AUDIT_JS)
        for key in ("docOverflowPx", "viewportClip", "cardClip", "crushedText", "wrappedPills",
                    "misalignedSelects", "dockOverlap"):
            assert not audit[key], (stage, key, audit[key])
        capture(page, label, stage)

    def tab():
        page = ctx.new_page()
        page.set_default_timeout(7000)
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        page.on("console", console)
        page.on("request", lambda r: requests.append(r.post_data_json) if r.url == mail else None)
        page.on("response", lambda r: failures.append((r.url, r.status)) if r.status >= 400 else None)
        page.add_init_script("""sessionStorage.setItem("orbit.google.open","1");
            sessionStorage.setItem("orbit.google.kind","mail");sessionStorage.setItem("orbit.focus_agents_tab","time");""")
        page.goto(origin + "/#agents")
        expect(page.get_by_role("button", name="查找航班邮件" if zh else "Find flight messages", exact=True)).to_be_enabled()
        assert page.evaluate("document.documentElement.dataset.skin") == skin
        assert page.evaluate("document.documentElement.classList.contains('dark')") == (theme == "dark")
        return page

    def review(page):
        return page.locator(".og-mail-review")

    def save(page):
        return review(page).get_by_role("button", name="确认并暂存" if zh else "Confirm and save")

    def approve(page, leg, who):
        panel = review(page)
        press(panel.locator(f'.og-mail-options input[value="{legs[leg]}"]'))
        expect(save(page)).to_be_disabled()
        press(panel.locator(f'.og-mail-travelers input[value="{who}"]'))
        expect(panel.locator(".og-mail-action")).to_contain_text("@"+who)
        expect(save(page)).to_be_enabled()

    def prepare(page, leg=0, who="north"):
        press(page.get_by_role("button", name="查找航班邮件" if zh else "Find flight messages", exact=True))
        row = page.locator(".og-mail").filter(has_text="QA812").first
        expect(row).to_be_enabled()
        with page.expect_response(mail) as selected:
            press(row)
        assert selected.value.ok
        expect(review(page).locator("textarea")).to_be_editable()
        approve(page, leg, who)
        return selected.value.request.post_data_json["message"]

    def saved(page):
        receipt = review(page).get_by_role("status")
        expect(receipt).to_be_visible()
        expect(review(page).locator("button[data-open-mail]")).to_be_enabled()
        expect(save(page)).to_have_count(0)
        return receipt.inner_text()

    def saved_choices(page, choices):
        rows = inbox(page)
        assert len(rows) == len(choices)
        assert len({row["id"] for row in rows}) == len(rows)
        actual = set()
        for row in rows:
            info = row["mail"]
            assert row["tripId"] == trip and row["text"] == original
            assert info["source"] == "gmail" and not info["edited"] and not info["excerpt"]
            flight = info["flight"]
            assert flight["version"] and flight["badge"] == "QA812"
            leg = legs.index(flight["itemId"])
            assert flight["date"] == dates[leg] and len(flight["travelers"]) == 1
            actual.add((leg, flight["travelers"][0]))
        assert actual == set(choices)
        return rows

    def handoff(page, leg, who, stage):
        panel = page.locator(".mail-inbox-review")
        for part in ("QA812", dates[leg], "@" + who):
            expect(panel).to_contain_text(part)
        expect(panel).not_to_contain_text("@south" if who == "north" else "@north")
        expect(panel.locator(".mail-original-flight")).to_be_enabled()
        snap(panel, stage)
        return panel

    def open_flight(page, button, leg):
        # ReviewedFlight checks the live state and then the local draft, bounded
        # together by 16s. Start the 5s focus assertion only after those checks.
        start = time.monotonic()
        deadline = start + 17
        with page.expect_event("requestfinished", predicate=lambda r: r.url == origin + "/api/state",
                               timeout=17000) as verified:
            press(button)
        workspace = time.monotonic()
        response = verified.value.response()
        assert response and response.ok, (label, "flight verification", response and response.status)
        expect(page.locator(".mail-original-flight:disabled")).to_have_count(
            0, timeout=max(1, int((deadline - workspace) * 1000)))
        checked = time.monotonic()
        if checked - start > 2:
            print(label, f"slow flight check: workspace {workspace-start:.2f}s, "
                  f"remaining checks {checked-workspace:.2f}s", flush=True)
        expect(page.locator(".mail-linked-flight [role=alert]")).to_have_count(0)
        target = page.locator(f'[data-trip-item-id="{legs[leg]}"]').first
        expect(target).to_be_focused()
        expect(target).to_be_in_viewport(ratio=.9)
        capture(page, label, f"flight-{leg}")

    ctx.route("**/*", local)
    first = tab()
    # A failed search cannot ask the user to reselect a nonexistent message.
    picker = first.locator(".og-mail-picker")
    def unavailable(route):
        route.fulfill(status=502, json={"detail": "google_unavailable"})
    first.route(mail, unavailable, times=1)
    press(picker.locator(".btn.primary"))
    expect(picker.get_by_role("alert")).to_contain_text("邮件列表" if zh else "Gmail list")
    expect(picker.locator(".og-mail")).to_have_count(0)
    snap(picker, "failed-search")
    press(picker.get_by_role("button", name="重新查找航班邮件" if zh else "Retry flight search"))
    row = picker.locator(".og-mail").filter(has_text="QA812").first
    expect(row).to_be_enabled()
    assert len(requests) == 2 and all("message" not in r for r in requests)
    first.route(mail, unavailable, times=1)
    press(row)
    expect(picker.get_by_role("alert")).to_contain_text("这封邮件" if zh else "this message")
    expect(row).to_be_enabled()
    press(row)
    expect(review(first).locator("textarea")).to_be_editable()
    assert len(requests) == 4 and requests[2]["message"] == requests[3]["message"] and not inbox(first)
    expect(picker.get_by_role("alert")).to_have_count(0)
    # Expiration during a slow open must win over the resulting abort error.
    def short_list(route):
        response = route.fetch()
        assert response.ok
        route.fulfill(response=response, json={**response.json(), "expires": time.time()+1.5})
    first.route(mail, short_list, times=1)
    with first.expect_response(mail):
        press(picker.get_by_role("button", name="查找航班邮件" if zh else "Find flight messages", exact=True))
    expect(review(first)).to_have_count(0)
    expect(row).to_be_enabled()
    held = []
    first.route(mail, lambda route: held.append(route), times=1)
    press(row)
    expect(picker.locator(".og-mail")).to_have_count(0)
    expect(picker.locator(".btn.primary")).to_be_enabled()
    assert len(held) == 1
    held[0].abort()
    expect(picker.get_by_role("alert")).to_contain_text("失效" if zh else "expired")
    assert not inbox(first)
    first.reload()
    # An old selection is invalid even if the other device already resumed the grant.
    for resume, code in ((False, 403), (True, 409)):
        token = prepare(first)
        api("google/manage", "POST", kind="mail", action="pause")
        if resume:
            api("google/manage", "POST", kind="mail", action="resume")
        with first.expect_response(mail) as refused:
            press(save(first))
        assert refused.value.status == code and requests[-1]["message"] == token and requests[-1]["check"]
        expect(review(first)).to_have_count(0)
        assert not inbox(first)
        if not resume:
            api("google/manage", "POST", kind="mail", action="resume")
        first.reload()

    # Both tabs must reach the final permission check before either can save.
    other = tab()
    a, b = prepare(first), prepare(other)
    assert a != b
    original = review(first).locator("textarea").input_value()
    expect(review(other).locator("textarea")).to_have_value(original)
    held = []
    for page in (first, other):
        page.route(mail, lambda route: held.append(route), times=1)
        with page.expect_request(mail):
            press(save(page))
    for _ in range(100):
        if len(held) == 2:
            break
        other.wait_for_timeout(20)
    assert len(held) == 2 and not inbox(first)
    assert all(r.request.post_data_json["check"] for r in held)
    assert {r.request.post_data_json["message"] for r in held} == {a, b}
    replies = [r.fetch() for r in held]
    assert all(r.ok and r.json()["valid"] for r in replies)
    source = replies[0].json()["source_key"]
    assert len(source) == 64 and replies[1].json()["source_key"] == source
    for route, reply in zip(held, replies):
        route.fulfill(response=reply)
    assert [saved(first), saved(other)].count(repeated) == 1
    single = saved_choices(first, [(0, "north")])
    assert all(token not in str(single) for token in (a, b, source))

    # A new search issues another selection token, but must not replace the first draft.
    first.reload()
    again = prepare(first)
    assert again not in (a, b)
    press(save(first))
    assert saved(first) == repeated and inbox(first) == single
    snap(review(first).locator(".og-banner"), "duplicate")
    open_flight(other, review(other).get_by_role("button", name="打开原航段" if zh else "Open original flight"), 0)

    # Same name and flight number, but different date or passenger.
    for leg, who in ((1, "north"), (0, "south")):
        prepare(first, leg, who)
        press(save(first))
        assert saved(first) != repeated
    rows = saved_choices(first, [(0, "north"), (1, "north"), (0, "south")])

    # Open the middle draft from the inbox, not the most recent match by badge.
    other.goto(origin + "/#agents")
    other.reload()
    press(other.locator(".pwa-card").get_by_role("button", name="快捷导入" if zh else "Quick Import", exact=True))
    press(other.locator(".private-inbox summary"))
    items = other.locator(".private-inbox-item[data-mail]")
    expect(items).to_have_count(3)
    item = items.nth(1)
    snap(item, "inbox")
    press(item.get_by_role("button", name="继续整理" if zh else "Review", exact=True))
    panel = handoff(other, 1, "north", "reopened")
    open_flight(other, panel.locator(".mail-original-flight"), 1)

    # The direct link must follow this receipt, even after the other tab opened a different draft.
    press(review(first).locator("button[data-open-mail]"))
    panel = handoff(first, 0, "south", "direct")
    api(f"trips/items/{legs[0]}", "PATCH", end_time="04:30")
    expect(panel.locator(".mail-stale")).to_be_visible(timeout=12000)
    expect(panel.locator(".mail-original-flight:enabled")).to_have_count(0)
    snap(panel, "stale")
    assert inbox(first) == rows

    # An identical paste is an independent local source. It must not touch Gmail.
    other.goto(origin + "/#agents")
    other.reload()
    previous = list(requests)
    assert sum(bool(r.get("check")) for r in previous) == 7
    press(other.locator(".og-nav [data-kind=paste]"))
    review(other).locator("textarea").fill(original)
    approve(other, 1, "north")
    press(save(other))
    assert saved(other) != repeated and requests == previous
    after = inbox(other)
    assert len(after) == 4 and all(row in after for row in rows)
    pasted = next(row for row in after if row["mail"]["source"] == "paste")
    assert pasted["text"] == original and pasted["tripId"] == trip
    assert pasted["mail"]["flight"]["itemId"] == legs[1]
    assert pasted["mail"]["flight"]["travelers"] == ["north"]
    assert failures == [(mail, 502), (mail, 502), (mail, 403), (mail, 409)], failures
    assert not errors, errors
    print(label, "two tabs, rescan, distinct passengers and dates, exact and stale flights, permissions OK", flush=True)


if __name__ == "__main__":
    dist = Path(os.getenv("ORBIT_ACCEPTANCE_DIST", ROOT / "web/dist"))
    with sync_playwright() as pw, closing(
        pw.chromium.launch(channel="chrome", args=["--disable-background-networking",
                                                    "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1"])
    ) as chrome:
        for lang, theme, skin in STYLES:
            for width, height in VIEWS:
                with tempfile.TemporaryDirectory() as temp, server(dist, Path(temp)) as base, closing(
                    chrome.new_context(viewport={"width": width, "height": height},
                                       is_mobile=width < 500, has_touch=width < 500,
                                       locale="zh-CN" if lang == "zh" else "en-US", timezone_id="Asia/Shanghai",
                                       reduced_motion="reduce", service_workers="block")
                ) as context:
                    exercise(context, base, width, lang, theme, skin)
