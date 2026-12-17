"""Race two isolated Orbit tabs. No notification, external hook or real account is used.

ORBIT_ACCEPTANCE_DIST selects the client. ORBIT_ACCEPTANCE_DIR enables local evidence.
"""
from contextlib import closing
import os
from pathlib import Path
import tempfile
from urllib.parse import urlsplit

from playwright.sync_api import expect, sync_playwright

from verify_account_session import sign_out
from verify_history_sync import register
from verify_workspace_sync import ROOT, server


def exercise(ctx, origin, width):
    mobile = width < 500
    locale = "zh" if mobile else "en"
    api = register(ctx, origin, f"pref{width}", locale)
    api("me/preferences", "PATCH", skin="companion" if mobile else "minimal",
        theme="light" if mobile else "dark", focus_dnd=True)
    root = origin + "/api/"
    policy = root + "notifications/policy"
    pref = root + "me/preferences"
    errors, failures, attempts = [], [], []

    def local(route):
        url = route.request.url
        if not url.startswith(origin + "/") or "/api/pwa/push/" in url:
            return route.abort()
        if urlsplit(url).path == "/api/notifications/test-briefing":
            attempts.append("briefing")
            return route.abort()
        return route.continue_()

    ctx.route("**/*", local)
    ctx.set_default_timeout(7500)
    first, peer = ctx.new_page(), ctx.new_page()
    for page in (first, peer):
        page.on("pageerror", lambda e: errors.append(str(e)))

    def check(ok, message):
        print(width, "PASS" if ok else "FAIL", message, flush=True)
        if not ok:
            failures.append(message)

    def capture(tag, control):
        control.evaluate("el => el.scrollIntoView({block:'center',behavior:'instant'})")
        if directory := os.getenv("ORBIT_ACCEPTANCE_DIR"):
            path = Path(directory)
            path.mkdir(exist_ok=True, parents=True)
            first.screenshot(path=path / f"{width}-{tag}.png", animations="disabled")

    def press(control):
        control.tap() if mobile else control.click()

    def toggle(control):
        press(control.locator("..")) if mobile else control.press("Space")

    def select(page, control, choice):
        press(control)
        options = page.get_by_role("option")
        press(options.nth(choice) if isinstance(choice, int) else options.filter(has_text=choice))

    def open_time(page):
        page.goto(origin + "/#agents")
        press(page.locator(".agent-section-list .seg button").nth(1))
        expect(page.locator(".settings-zones")).to_be_visible()

    def hold(page, url, action):
        held = []
        page.route(url, lambda route: held.append(route), times=1)
        with page.expect_request(url):
            action()
        assert len(held) == 1
        return held[0]

    def release(page, route, response=None):
        with page.expect_response(route.request.url) as completed:
            if response is None:
                route.continue_()
            else:
                route.fulfill(response=response)
        return completed.value.status

    # Start from the same policy. Save the independent edit from Today first,
    # then finish the original Settings request. Exercise the reverse order too.
    open_time(first)
    peer.goto(origin + "/#triage")
    press(peer.get_by_role("button", name="今天的偏好" if mobile else "Today preferences"))
    fold = peer.locator(".today-preferences .today-fold").first
    press(fold.locator("summary"))
    channels = first.locator(".channels-card")
    summary = channels.locator(".channel-policy input").nth(1)
    focus = channels.locator(".channel-policy input").first
    urgent = channels.locator(".channel-policy button")
    other_urgent = fold.locator(".select-btn")
    other_summary = fold.locator("input")
    held = hold(first, policy, lambda: toggle(summary))
    select(peer, other_urgent, 1)
    expect(other_urgent).to_contain_text("出行" if mobile else "travel")
    assert release(first, held) == 200
    expect(summary).to_be_checked()
    expect(other_summary).to_be_checked(timeout=9000)
    result = api("state")["notification_policy"]
    check(result == {"summary_only": True, "urgent": "travel"},
          f"Settings summary preserves Today exception {result}")
    capture("settings", urgent)
    press(other_urgent)
    quiet_option = peer.get_by_role("option").nth(2)
    quiet_label = quiet_option.inner_text()
    held = hold(peer, policy, lambda: press(quiet_option))
    toggle(summary)
    expect(summary).not_to_be_checked()
    assert release(peer, held) == 200
    expect(other_urgent).to_contain_text(quiet_label)
    result = api("state")["notification_policy"]
    check(result == {"summary_only": False, "urgent": "none"},
          f"Today exception preserves Settings summary {result}")
    open_time(peer)

    # Reject once, then retry. A held secondary-zone write must not undo a DND
    # change on another device or promote the failed draft to a saved setting.
    first.route(pref, lambda route: route.fulfill(status=503, json={"detail": "unavailable"}), times=1)
    toggle(focus)
    expect(channels.get_by_role("alert")).to_be_visible()
    check(focus.is_checked() and api("state")["user"]["focus_dnd"], "failed DND keeps last state and shows an alert")
    capture("dnd-failure", focus)
    home = first.locator(".settings-zones .select-btn").first
    secondary = first.locator(".settings-zones .select-btn").nth(1)
    other_home = peer.locator(".settings-zones .select-btn").first
    other_focus = peer.locator(".channel-policy input").first
    held = hold(first, pref, lambda: select(first, secondary, "Europe/Paris"))
    toggle(other_focus)
    expect(other_focus).not_to_be_checked()
    assert release(first, held) == 200
    expect(secondary).to_contain_text("Europe/Paris")
    expect(focus).not_to_be_checked()
    state = api("state")["user"]
    check(state["secondary_timezone"] == "Europe/Paris" and not state["focus_dnd"],
          "independent secondary zone and DND changes survive")
    held = hold(first, pref, lambda: select(first, home, "Asia/Tokyo"))
    select(peer, other_home, "America/New_York")
    expect(other_home).to_contain_text("America/New_York")
    status = release(first, held)
    zone = api("state")["user"]["home_timezone"]
    expect(home).to_contain_text(zone, timeout=9000)
    check(status == 412 and zone == "America/New_York",
          f"stale home zone rejected and control refreshed HTTP={status} zone={zone}")
    if status == 412:
        expect(first.locator(".toast:visible,.settings-zones [role=alert]:visible").first).to_be_visible()
    capture("zone-conflict", home)

    # Both tabs of the same account edit a clean, synthetic hook. No
    # test-briefing call can leave the browser even if a regression fires one.
    def channel():
        return next(c for c in api("state")["channels"] if c["label"] == "WeCom")

    hook = root + "channels/" + str(channel()["id"])
    row = channels.locator(".settings-channel").filter(has_text="WeCom")
    row2 = peer.locator(".settings-channel").filter(has_text="WeCom")
    draft = row.locator(".webhook-in")
    old = "https://example.invalid/earlier"
    latest = "https://example.invalid/current"
    press(row.locator("button"))
    draft.fill(old)
    held = hold(first, hook, lambda: press(row.locator("button.primary")))
    press(row2.locator("button"))
    row2.locator(".webhook-in").fill(latest)
    press(row2.locator("button.primary"))
    expect(row2.locator(".webhook-in")).to_be_hidden()
    status = release(first, held)
    expect(channels).to_have_attribute("aria-busy", "false")
    check(status == 412 and channel()["webhook_url"] == latest, f"stale channel editor rejected HTTP={status}")
    check(row.get_by_role("alert").is_visible() and draft.is_visible() and draft.input_value() == old
          and row.locator("button.primary").is_disabled() and channels.locator("button").first.is_disabled(),
          "conflict is visible and disables stale save and briefing")
    capture("hook-conflict", row)
    if draft.is_visible():
        press(row.locator("form button").first)
    held = hold(first, hook, lambda: toggle(row.locator("input[role=switch]")))
    press(row2.locator("button"))
    row2.locator(".webhook-in").fill("")
    press(row2.locator("button.primary"))
    expect(row2.locator(".webhook-in")).to_be_hidden()
    status = release(first, held)
    expect(channels).to_have_attribute("aria-busy", "false")
    saved = channel()
    if status == 412:
        expect(channels.get_by_role("alert").first).to_be_visible()
    check(status == 412 and saved["enabled"] and not saved["webhook_url"]
          and row.locator("input[role=switch]").is_checked(), f"stale switch rejected HTTP={status}")
    check(not attempts, "no briefing attempted")

    # Deliver A's already committed theme receipt after B changes language and
    # the workspace has picked it up. A whole-user replacement regresses here.
    def appearance(page, key):
        if mobile:
            press(page.locator(".topbar-more-btn"))
            press(page.locator(f'.topbar-more-item[data-action="{key}"]'))
        else:
            press(page.locator(".icon-btn.topbar-desk-ctl" if key == "theme" else ".top-pill.lang.topbar-desk-ctl"))

    held = hold(first, pref, lambda: appearance(first, "theme"))
    receipt = held.fetch()
    assert receipt.ok
    appearance(peer, "lang")
    expected = "en" if mobile else "zh-CN"
    expect(first.locator("html")).to_have_attribute("lang", expected, timeout=10000)
    assert release(first, held, receipt) == 200
    first.evaluate("() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)))")
    shown = first.locator("html").get_attribute("lang")
    check(shown == expected, f"delayed theme response preserves peer language {shown}, expected {expected}")
    capture("late-receipt", home)
    first.reload()
    press(first.locator(".agent-section-list .seg button").nth(1))
    expect(first.locator("html")).to_have_attribute("lang", expected)
    expect(home).to_contain_text(zone)
    expect(secondary).to_contain_text("Europe/Paris")
    expect(focus).not_to_be_checked()
    check(first.locator("html").evaluate("e => e.classList.contains('dark')") == mobile,
          "theme restored after reload")

    # Repeat with two edits to the *same* field. By the time A receives its
    # receipt, a newer state snapshot has already been applied from tab B.
    held = hold(first, pref, lambda: appearance(first, "theme"))
    receipt = held.fetch()
    assert receipt.ok
    expect(peer.locator("html.dark")).to_have_count(int(not mobile), timeout=10000)
    with peer.expect_response(pref) as applied:
        appearance(peer, "theme")
    assert applied.value.ok and applied.value.json()["user"]["theme"] == ("dark" if mobile else "light")
    # A changed zone is visible proof that A observed a workspace refresh
    # newer than B's save, regardless of how many earlier polls were in flight.
    select(peer, peer.locator(".settings-zones .select-btn").nth(1), "Europe/London")
    expect(secondary).to_contain_text("Europe/London", timeout=10000)
    assert release(first, held, receipt) == 200
    first.evaluate("() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)))")
    check(first.locator("html.dark").count() == int(mobile),
          "late theme receipt cannot replace a more recent theme change")
    capture("same-field", home)

    # Keep a real successful response on the wire until the browser is signed
    # into a different synthetic account. The old response must have no effect.
    prior = api("state")["user"]["id"]
    held = hold(first, pref, lambda: select(first, secondary, "Asia/Seoul"))
    receipt = held.fetch()
    assert receipt.ok
    sign_out(peer)
    expect(first.locator(".login-demo-btn")).to_be_visible()
    press(first.locator(".login-demo-btn"))
    expect(first.locator(".agent-section-list")).to_be_visible()
    press(first.locator(".agent-section-list .seg button").nth(1))
    new_user = ctx.request.get(root + "state").json()["user"]
    assert new_user["id"] != prior and new_user["secondary_timezone"] != "Asia/Seoul"
    expect(secondary).to_contain_text(new_user["secondary_timezone"])
    assert release(first, held, receipt) == 200
    first.evaluate("() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)))")
    check(new_user["secondary_timezone"] in secondary.inner_text()
          and ctx.request.get(root + "state").json()["user"]["id"] == new_user["id"],
          "receipt arriving after a second account signs in cannot restore the prior account")
    assert not errors, errors
    return failures


if __name__ == "__main__":
    dist = Path(os.getenv("ORBIT_ACCEPTANCE_DIST", ROOT / "web/dist"))
    failures = []
    with tempfile.TemporaryDirectory() as tmp, server(dist, Path(tmp)) as origin, sync_playwright() as pw, closing(
            pw.chromium.launch(channel="chrome", headless=True)) as browser:
        for w, h in ((1440, 900), (390, 844)):
            with closing(browser.new_context(viewport={"width": w, "height": h}, is_mobile=w < 500,
                         has_touch=w < 500, reduced_motion="reduce", service_workers="block")) as context:
                failures.extend(exercise(context, origin, w))
    assert not failures, failures
