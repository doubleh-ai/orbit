"""Verify exact trip account identity across invites, tickets, the schedule and the linked ledger.

Run .venv/bin/python scripts/verify_trip_identity.py [390,1440] after a web build.
ORBIT_ACCEPTANCE_DIST selects a local build. ORBIT_ACCEPTANCE_DIR saves screenshots.
No external requests. All accounts and records live in an ephemeral local Orbit.
"""

from contextlib import ExitStack, closing
from datetime import date, timedelta
import os
from pathlib import Path
import secrets
import sys
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit

from playwright.sync_api import expect, sync_playwright

from verify_workspace_sync import ROOT, server


SIZES = {390: 844, 1440: 900, 430: 860, 1120: 860}
HOST, FIRST, SECOND = "all", "river", "river-"
SPECIAL = ("__proto__", "constructor")


def exercise(stack, browser, origin, width):
    mobile = width < 500
    errors, accounts = [], {}

    def local(route):
        req = route.request
        if not req.url.startswith(origin + "/"):
            route.abort()
        elif urlsplit(req.url).path.endswith("/radar"):
            route.fulfill(json={"weather": [], "alerts": [], "timezone": "Asia/Shanghai",
                                "city": {"zh": "上海", "en": "Shanghai"}, "weather_source": "estimate"})
        else:
            route.continue_()

    for key in (HOST, FIRST, SECOND, *SPECIAL):
        ctx = stack.enter_context(closing(browser.new_context(
            viewport={"width": width, "height": SIZES[width]}, locale="zh-CN" if mobile else "en-US",
            is_mobile=mobile, has_touch=mobile, reduced_motion="reduce", service_workers="block")))
        ctx.route("**/*", local)
        res = ctx.request.post(origin + "/api/auth/register", data={
            "username": key, "display_name": "June" if key == HOST else "River",
            "locale": "zh" if mobile else "en", "password": secrets.token_urlsafe(24),
            "timezone": "Asia/Shanghai",
        })
        assert res.ok, res.status
        accounts[key] = ctx, {"X-Orbit-CSRF": res.json()["csrf"]}

    def api(path="state", user=HOST, method=None, **data):
        ctx, headers = accounts[user]
        res = ctx.request.fetch(origin + "/api/" + path, headers=headers, data=data or None,
                                method=method or ("POST" if data else "GET"))
        assert res.ok, (path, res.status)
        return res.json()

    def page(key, cabin):
        tab = accounts[key][0].new_page()
        tab.set_default_timeout(7000)
        tab.on("pageerror", lambda err: errors.append(str(err)))
        tab.on("response", lambda r: errors.append((r.url, r.status)) if r.status >= 400 else None)
        tab.goto(origin + "/#" + cabin)
        return tab

    def press(node):
        node.tap() if mobile else node.click()

    def capture(tab, label, node):
        box = node.bounding_box()
        assert box and -1 <= box["x"] and box["x"] + box["width"] <= width + 1, (label, box)
        if folder := os.getenv("ORBIT_ACCEPTANCE_DIR"):
            if mobile:
                tab.wait_for_timeout(260)  # Wait out Chrome's transient tap highlight.
            Path(folder).mkdir(parents=True, exist_ok=True)
            tab.screenshot(path=Path(folder) / f"{width}-{label}.png", animations="disabled")

    if width in (430, 1120):
        for key in accounts:
            api("me/preferences", user=key, method="PATCH", theme="dark", skin="minimal")
    for key in (FIRST, SECOND):
        api("connections/requests", username=key)
        request, = api(user=key)["connections"]["incoming_requests"]
        api(f"connections/requests/{request['id']}/decide", user=key, action="accept")
    today = api()["today"]
    tomorrow = (date.fromisoformat(today) + timedelta(days=1)).isoformat()
    pid = api("projects", name="River cruise", domain="trip", timezone="Asia/Shanghai",
              start_date=today, end_date=tomorrow)["id"]
    organizer = page(HOST, "trips")
    dialog = organizer.get_by_role("dialog")
    review = dialog.locator(".trip-track-review")
    for key in (FIRST, SECOND):
        press(organizer.get_by_role("button", name="添加同行人" if mobile else "Add Companion", exact=True).first)
        press(dialog.get_by_text("@" + key, exact=True))
        expect(review.locator("strong").last).to_have_text("River @" + key)
        expect(review.locator(".select-btn")).to_have_text("查看者" if mobile else "Viewer")
        if key == SECOND:
            capture(organizer, "invite", review)
        with organizer.expect_response(origin + f"/api/projects/{pid}/members") as saved:
            press(review.locator(".btn.primary"))
        reply = saved.value
        assert reply.request.post_data_json["username"] == key
        if reply.status != 201:
            expect(review.get_by_role("alert")).to_be_visible()
            capture(organizer, "invite-blocked", review)
            raise AssertionError((width, key, reply.status, reply.text()))
        expect(dialog).to_have_count(0)
    print(width, "both viewer invites saved", flush=True)
    # "all" is a real account, not the collective track. "constructor" and
    # "__proto__" must survive user-keyed maps and the exact-split form.
    for key in SPECIAL:
        api(f"projects/{pid}/members", username=key, role="viewer")
    badges = {HOST: "QA901", FIRST: "QA902", SECOND: "QA903"}
    legs = {}
    for n, (key, badge) in enumerate(badges.items()):
        legs[key] = api(f"trips/{pid}/items", title="Shanghai to Tokyo", badge=badge, kind="transit",
                        date=tomorrow, origin_tz="Asia/Shanghai", dest_tz="Asia/Tokyo",
                        start_time=f"{10 + 2*n}:10", end_time=f"{13 + 2*n}:40", travelers=[])["id"]
    organizer.reload()
    tracks = ".trip-track-tab:visible, .trip-phone-track:visible"

    def ticket(tab, key):
        return tab.locator(f'article.pass[data-trip-item-id="{legs[key]}"]')

    def label(key):
        return "June" if key == HOST else f"River · @{key}"

    def select_mine(tab, key):
        choices = tab.locator(tracks)
        expect(choices).to_have_count(len(accounts) + 1)
        title = ("只看我" if mobile else "My Track") + f" ({label(key)})"
        chosen = tab.get_by_title(title, exact=True).filter(visible=True)
        press(chosen)
        expect(chosen).to_have_attribute("aria-pressed", "true")
        if key == HOST:
            capture(tab, "personal-track", chosen)
        selected = tab.locator(
            '.trip-track-tab[aria-pressed=true]:visible, .trip-phone-track[aria-pressed=true]:visible')
        expect(selected).to_have_count(1)
        expect(tab.locator("article.pass")).to_have_count(1)
        own = ticket(tab, key)
        expect(own).to_contain_text(badges[key])
        own.evaluate("el => el.scrollIntoView({block:'center',behavior:'instant'})")
        capture(tab, "ticket-" + key, own)

    expect(organizer.locator("article.pass")).to_have_count(3)
    for key, iid in legs.items():
        card = ticket(organizer, key)
        press(card.locator(".pass-actions button:not(.trip-del-btn)"))
        choices = dialog.locator(".trip-traveler-picks")
        choice = choices.get_by_role("button", name=label(key), exact=True)
        press(choice)
        expect(choice).to_have_attribute("data-on", "true")
        expect(choices.locator('[data-on="true"]')).to_have_count(1)
        if key == SECOND:
            choice.scroll_into_view_if_needed()
            save = dialog.locator('button[type="submit"]')
            expect(save).to_be_in_viewport(ratio=1)
            initial = save.bounding_box()
            capture(organizer, "assign", choices)
            note = dialog.locator(".trip-edit-fields input").last
            note.focus()
            expect(note).to_be_in_viewport(ratio=1)
            assert abs(save.bounding_box()["y"] - initial["y"]) < 1
            assert note.bounding_box()["y"] + note.bounding_box()["height"] < initial["y"]
        with organizer.expect_response(origin + f"/api/trips/items/{iid}") as event:
            press(dialog.locator('button[type="submit"]'))
        assert event.value.ok and event.value.request.post_data_json["travelers"] == [key]
        expect(dialog).to_have_count(0)
        expect(card.locator(".trip-track-pill")).to_have_text(label(key))
    select_mine(organizer, HOST)
    print(width, "assigned three different tickets, owner", HOST, "sees their own ticket", flush=True)

    def book(state):
        return next(b for b in state["ledgers"] if b["project_id"] == pid)

    for key, iid in legs.items():
        state = api("state?schedule_date=" + tomorrow, user=key)
        assert {p["member_key"] for p in book(state)["participants"]} == set(accounts)
        assert {i["id"]: i["travelers"] for i in state["trip_items"] if i["project_id"] == pid} == {
            item: [who] for who, item in legs.items()}
        assert [b["trip_item_id"] for b in state["schedule"] if b.get("trip_item_id") in legs.values()] == [iid]
        calendar = page(key, "schedule")
        next_day = calendar.get_by_role("button", name="后一天" if mobile else "Next day", exact=True)
        press(next_day.filter(visible=True).first)
        block = calendar.locator(f'.blk[data-block-id="-{iid}"] .blk-title-button')
        expect(block).to_contain_text(badges[key])
        for other, item in legs.items():
            if other != key:
                expect(calendar.locator(f'.blk[data-block-id="-{item}"]')).to_have_count(0)
        if key != HOST:
            block.evaluate("el=>el.scrollIntoView({block:'center',behavior:'instant'})")
            capture(calendar, "schedule-" + key, block)
            press(block)
            jump = "在出行舱查看" if mobile else "Open in Trips"
            press(calendar.get_by_role("dialog").get_by_role("button", name=jump))
            expect(ticket(calendar, key)).to_be_focused()
            select_mine(calendar, key)
        calendar.close()
    print(width, "all three personal calendars and both viewers' tracks isolated", flush=True)

    ledger = page(HOST, "ledger")
    press(ledger.locator(".ledger-book-toolbar .entity-pill", has_text="River cruise"))
    form = ledger.locator("form.ledger-panel")
    form.locator(".ledger-form-grid input").first.fill("River tickets")
    form.locator("input[type=number]").first.fill("150")
    payer_label = ledger.get_by_text("付款人" if mobile else "Paid by", exact=True)
    payers = form.locator(".ledger-field").filter(has=payer_label)
    press(payers.get_by_role("button", name=label(SECOND), exact=True))
    press(form.get_by_role("button", name="按金额" if mobile else "Exact", exact=True))
    amounts = {k: (n + 1) * 10 for n, k in enumerate(accounts)}
    for key, amount in amounts.items():
        field = form.get_by_label(label(key), exact=True)
        expect(field).to_have_value("1")
        field.fill(str(amount))
    rows = form.locator(".ledger-split-inputs")
    rows.evaluate("el=>el.scrollIntoView({block:'center',behavior:'instant'})")
    capture(ledger, "ledger", rows)
    lid = book(api())["id"]
    with ledger.expect_response(origin + f"/api/ledgers/{lid}/entries") as saved:
        press(form.locator('button[type="submit"]'))
    assert saved.value.ok
    expect(ledger.locator(".ledger-entry-link", has_text="River tickets")).to_have_count(1)
    for key in accounts:
        state = api(user=key)
        entry, = book(state)["entries"]
        assert entry["payer_key"] == SECOND and entry["splits"] == amounts and entry["owed"] == amounts, entry
        assert state["trip_expenses"][str(pid)]["balance_cny"] == {
            who: (150 if who == SECOND else 0) - amount for who, amount in amounts.items()}
    print(width, "exact ledger splits and trip balances verified in all five accounts", flush=True)

    # A separate request changes the roster while the owner is editing. Explicitly
    # selecting every current person must not include future additions.
    organizer.reload()
    card = ticket(organizer, SECOND)
    press(card.locator(".pass-actions button:not(.trip-del-btn)"))
    picks = dialog.locator(".trip-traveler-picks")
    save = dialog.locator('button[type="submit"]')
    everyone = picks.get_by_role("button", name="全员同行" if mobile else "Everyone", exact=True)

    def person(key):
        return picks.get_by_role("button", name=label(key), exact=True)

    expect(person(SECOND)).to_have_attribute("aria-disabled", "true")
    for key in accounts:
        if key != SECOND:
            press(person(key))
    expect(picks.locator('[aria-pressed=true]')).to_have_count(len(accounts))
    expect(everyone).to_have_attribute("aria-pressed", "false")
    expect(save).to_be_enabled()
    api(f"trips/{pid}/companions", display_name="New traveler", require_new=True)
    organizer.evaluate("window.dispatchEvent(new Event('online'))")
    warning = dialog.get_by_text("同行名单已变" if mobile else "The traveler list changed")
    expect(warning).to_be_visible()
    expect(save).to_be_disabled()
    warning.evaluate("el=>el.scrollIntoView({block:'center',behavior:'instant'})")
    capture(organizer, "roster-changed", warning)
    press(everyone)
    expect(everyone).to_have_attribute("aria-pressed", "true")
    press(person(FIRST))
    press(person(SECOND))
    expect(everyone).to_have_attribute("aria-pressed", "false")
    expect(picks.locator('[aria-pressed=true]')).to_have_count(2)
    expect(save).to_be_enabled()
    state = api()
    current = next(p["members_version"] for p in state["projects"] if p["id"] == pid)
    assert next(t["travelers"] for t in state["trip_items"] if t["id"] == legs[SECOND]) == [SECOND]
    with organizer.expect_response(origin + f"/api/trips/items/{legs[SECOND]}") as event:
        press(save)
    assert event.value.ok and event.value.request.post_data_json.get("members_version") == current
    expect(dialog).to_have_count(0)
    assert set(next(t["travelers"] for t in api()["trip_items"] if t["id"] == legs[SECOND])) == {FIRST, SECOND}
    print(width, "explicit list, changed membership and deliberate resubmission passed", flush=True)
    assert not errors, errors


if __name__ == "__main__":
    dist = Path(os.getenv("ORBIT_ACCEPTANCE_DIST", ROOT / "web/dist"))
    with sync_playwright() as pw, closing(pw.chromium.launch(channel="chrome", headless=True)) as chrome:
        for size in map(int, (sys.argv[1] if len(sys.argv) > 1 else "390,1440").split(",")):
            with TemporaryDirectory() as tmp, server(dist, Path(tmp)) as base, ExitStack() as resources:
                exercise(resources, chrome, base, size)
