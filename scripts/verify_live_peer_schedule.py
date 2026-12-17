"""Two local Orbit sessions: live calendar privacy, stale slots and permission races.

Run .venv/bin/python scripts/verify_live_peer_schedule.py after a web build.
Optional ORBIT_ACCEPTANCE_DIST selects the build and ORBIT_ACCEPTANCE_DIR saves evidence.
"""

from contextlib import closing
from datetime import date, timedelta
import os
from pathlib import Path
import secrets
import tempfile

from playwright.sync_api import expect, sync_playwright

from verify_history_sync import register
from verify_workspace_sync import ROOT, server


def exercise(reader, writer, origin, width):
    mobile = width < 500
    locale = "zh" if mobile else "en"
    owner, viewer = f"organizer{width}", f"colleague{width}"
    own = register(writer, origin, owner, locale)
    see = register(reader, origin, viewer, locale)
    for api in (own, see):
        api("me/preferences", "PATCH", skin="minimal" if mobile else "companion", theme="light" if mobile else "dark")
    today = date.fromisoformat(own("state")["today"])
    monday = today + timedelta(days=7 - today.weekday())
    grant = "delegation/grants/" + viewer
    own(grant, "PUT", allow_view_schedule=True, schedule_detail_tier="full", allow_propose=True)
    own("schedule/blocks", "POST", title="Early appointment", date=str(monday), start="09:00", end="10:00")
    errors, writes = [], []
    page = reader.new_page()
    control = writer.new_page()
    for tab in (page, control):
        tab.set_default_timeout(9000)
        tab.on("pageerror", lambda err: errors.append(str(err)))
    page.on("request", lambda r: writes.append(r.post_data_json) if r.url.endswith("/propose") else None)

    def press(el):
        el.tap() if mobile else el.click()

    def center(el):
        el.evaluate("el => el.scrollIntoView({block: 'center', behavior: 'instant'})")

    def capture(tab, label):
        assert tab.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
        if folder := os.getenv("ORBIT_ACCEPTANCE_DIR"):
            Path(folder).mkdir(parents=True, exist_ok=True)
            tab.screenshot(path=Path(folder) / f"peers-{width}-{label}.png")

    def open_drawer(tab, name):
        tab.goto(origin + "/#schedule")
        press(tab.locator('button[aria-controls="calendar-tools"]:visible'))
        press(tab.locator("#calendar-tools").get_by_role("button", name=name))
        return tab.locator(".delegation-drawer")

    drawer = open_drawer(page, "他人行程" if mobile else "Shared Schedules")
    schedule_path = origin + f"/api/delegation/peers/{owner}/schedule?start_date=*"
    with page.expect_response(schedule_path) as response:
        press(drawer.get_by_role("button", name="下一周" if mobile else "Next week"))
    day = response.value.json()["days"][0]
    assert day["date"] == str(monday)
    first_slot = day["free_slots"][0]
    chip = drawer.locator(".shared-day-card").first.locator("button.chip.pick").first
    form = drawer.locator("form")
    title = form.locator('input[maxlength="120"]')
    submit = form.locator("button.primary")
    center(chip)
    capture(page, "picker")
    height = chip.bounding_box()["height"]
    press(chip)
    expect(form.locator('input[type="date"]')).to_have_value(str(monday))
    expect(form.locator('input[type="time"]').first).to_have_value(first_slot["viewer_start"])
    expect(title).to_be_focused()
    if mobile and height < 44:
        errors.append(f"only {height}px hit target")
    if not title.evaluate("el => el.getBoundingClientRect().bottom < innerHeight - 110"):
        errors.append("slot selection does not reveal the form")
    title.fill("Quarterly planning")
    capture(page, "draft")

    def outage(route):
        if drawer.locator(".shared-week-grid").count() or submit.is_enabled():
            errors.append("previous calendar or enabled draft during refresh")
        route.fulfill(status=503, json={"detail": "temporary outage"})

    page.route(schedule_path, outage, times=1)
    with page.expect_response(schedule_path):
        own("schedule/blocks", "POST", title="Personal errand", date=str(monday),
            start=first_slot["start"], end=first_slot["end"])
    expect(drawer.locator(".shared-week-grid")).to_have_count(0)
    capture(page, "failed")
    print(width, "refresh checks", errors, flush=True)
    retry = drawer.get_by_role("button", name="重试" if mobile else "Retry", exact=True)
    expect(retry).to_be_visible()
    expect(submit).to_be_disabled()
    press(retry)
    expect(drawer).to_contain_text("Personal errand")
    expect(title).to_have_value("Quarterly planning")
    expect(submit).to_be_disabled()
    center(form)
    capture(page, "changed")
    assert not writes

    # Another change between the last read and the request reaching the server.
    press(chip)
    expect(submit).to_be_enabled()
    proposed = origin + f"/api/delegation/peers/{owner}/propose"

    def occupy(route):
        body = route.request.post_data_json
        assert body.get("require_free") is True and body["grant_version"] and body["request_id"]
        own("schedule/blocks", "POST", title="Private call", date=body["date"],
            start=body["start"], end=body["end"])
        route.continue_()

    page.route(proposed, occupy, times=1)
    with page.expect_response(proposed) as response:
        press(submit)
    assert response.value.status == 409 and response.value.json()["detail"] == "slot_changed"
    expect(drawer).to_contain_text("Private call", timeout=10000)
    expect(title).to_have_value("Quarterly planning")
    expect(submit).to_be_disabled()
    tools = page.locator('button[aria-controls="calendar-tools"]:visible')

    def reopen():
        press(tools)
        press(page.locator("#calendar-tools").get_by_role("button", name="他人行程" if mobile else "Shared Schedules"))
        expect(drawer).to_contain_text("Private call")
        expect(title).to_have_value("Quarterly planning")

    # A definitive conflict must not be described as an unknown receipt.
    press(tools)
    reopen()
    expect(form).not_to_contain_text("没有收到发送回执" if mobile else "No confirmation")
    expect(submit).to_be_disabled()
    press(chip)
    # Simulate a lost acknowledgement after the server already accepted the
    # proposal. Retrying the unchanged draft must recover that exact receipt.
    saved = []

    def lose_reply(route):
        accepted = route.fetch()
        assert accepted.status == 201
        saved.append(accepted.json()["triage_id"])
        route.fulfill(status=503, json={"detail": "reply unavailable"})

    page.route(proposed, lose_reply, times=1)
    with page.expect_response(proposed) as response:
        press(submit)
    assert response.value.status == 503
    expect(submit).to_be_enabled()
    page.evaluate("location.hash='work'")
    expect(drawer).to_have_count(0)
    page.evaluate("location.hash='schedule'")
    reopen()
    expect(form).to_contain_text("没有收到发送回执" if mobile else "No confirmation")
    capture(page, "recovered")
    expect(title).to_have_value("Quarterly planning")
    with page.expect_response(proposed) as response:
        press(submit)
    assert response.value.status == 201 and len(writes) == 3
    assert saved == [response.value.json()["triage_id"]]
    assert writes[0]["request_id"] != writes[1]["request_id"] == writes[2]["request_id"]
    expect(title).to_have_value("")
    assert sum("Quarterly planning" in str(item) for item in own("state")["triage"]) == 1

    expect(drawer.locator(".sent-meetings")).to_contain_text("Quarterly planning")
    # A permission downgrade must also remove a proposal being composed.
    title.fill("Do not send")
    page.evaluate("""() => {
      let hidden = false;
      Object.defineProperty(document, 'hidden', {get: () => hidden, configurable: true});
      window.setHidden = value => {
        hidden = value;
        document.dispatchEvent(new Event('visibilitychange'));
      };
    }""")
    # A background tab has no live stream. On return even the first frame
    # must exclude the old data until the current grant is checked.
    def suspend():
        page.evaluate("setHidden(true)")
        expect(drawer.locator(".shared-week-grid, form, .sent-meetings")).to_have_count(0)

    suspend()
    with page.expect_response(schedule_path) as refreshed:
        page.evaluate("setHidden(false)")
    assert refreshed.value.ok and "grant_version=" in refreshed.value.url
    expect(title).to_have_value("Do not send")
    expect(submit).to_be_enabled()
    suspend()
    pending = []
    holding = True
    page.route("**/api/state*", lambda route: pending.append(route) if holding else route.continue_())
    own(grant, "PUT", allow_view_schedule=True, schedule_detail_tier="free_busy", allow_propose=False)
    with page.expect_response(schedule_path) as stale:
        page.evaluate("setHidden(false)")
    assert stale.value.status == 409
    expect(drawer.locator(".shared-week-grid, form, .sent-meetings")).to_have_count(0)
    assert pending
    holding = False
    for route in pending:
        route.continue_()
    expect(drawer).to_contain_text("仅闲忙" if mobile else "Free/Busy", timeout=10000)
    page.unroute("**/api/state*")
    expect(drawer).not_to_contain_text("Personal errand")
    expect(title).to_have_count(0)
    expect(drawer.locator(".sent-meetings")).to_have_count(0)
    center(drawer.locator(".shared-week-grid"))
    capture(page, "downgraded")

    # Revoke in another window while editing the same member's permissions.
    access = open_drawer(control, "协作与权限" if mobile else "Sharing & Access")
    picker = access.get_by_role("button", name="选择成员" if mobile else "Select member", exact=True)
    center(picker)
    press(picker)
    press(control.get_by_role("option", name="@" + viewer))
    pane = access.locator(".delegation-pane").last
    press(pane.get_by_role("tab", name="完整日程标题" if mobile else "Full details"))
    save = pane.get_by_role("button", name="保存授权" if mobile else "Grant access")
    expect(save).to_be_enabled()
    own(grant, "DELETE")
    expect(drawer).to_contain_text("目前还没有成员" if mobile else "No teammates", timeout=10000)
    expect(save).to_be_disabled(timeout=10000)
    expect(picker).not_to_contain_text(viewer)
    center(pane)
    capture(control, "revoked")
    assert reader.request.get(origin + f"/api/delegation/peers/{owner}/schedule").status == 403
    # Stop the original permission write in flight. The other window grants
    # busy-only access before it reaches Orbit, then revokes during an update.
    grant_url = origin + "/api/" + grant

    def race_permission(route):
        assert route.request.post_data_json["base_version"] == "new"
        own(grant, "PUT", schedule_detail_tier="free_busy", allow_propose=False)
        route.continue_()

    control.route(grant_url, race_permission, times=1)
    center(picker)
    press(picker)
    press(control.get_by_role("option", name="@" + viewer))
    press(pane.get_by_role("tab", name="完整日程标题" if mobile else "Full details"))
    with control.expect_response(grant_url) as result:
        press(save)
    assert result.value.status == 409 and result.value.json()["detail"] == "delegation_changed"
    expect(save).to_be_disabled()
    expect(picker).not_to_contain_text(viewer)
    latest = own("state")["delegation"]["grants"][0]
    assert latest["schedule_detail_tier"] == "free_busy" and not latest["allow_propose"]

    def race_revoke(route):
        assert route.request.post_data_json["base_version"] == latest["version"]
        own(grant, "DELETE")
        route.continue_()

    control.route(grant_url, race_revoke, times=1)
    center(picker)
    press(picker)
    press(control.get_by_role("option", name="@" + viewer))
    press(pane.get_by_role("tab", name="完整日程标题" if mobile else "Full details"))
    with control.expect_response(grant_url) as result:
        press(save)
    assert result.value.status == 409 and not own("state")["delegation"]["grants"]
    expect(picker).not_to_contain_text(viewer)

    # Revoking and granting identical rights creates a new relationship.
    # An old proposal held in transit must not cross that boundary.
    own(grant, "PUT", schedule_detail_tier="full")
    recipient = drawer.get_by_role("button", name="选择成员日程" if mobile else "Choose teammate")
    center(recipient)
    press(recipient)
    press(page.get_by_role("option", name="@" + owner))
    title.fill("Old grant draft")

    def replace_grant(route):
        own(grant, "DELETE")
        own(grant, "PUT", schedule_detail_tier="full")
        route.continue_()

    page.route(proposed, replace_grant, times=1)
    with page.expect_response(proposed) as result:
        press(submit)
    assert result.value.status == 409 and result.value.json()["detail"] == "delegation_changed"
    expect(title).to_have_value("")
    assert all("Old grant draft" not in str(i) for i in own("state")["triage"])

    settings_url = origin + "/api/delegation/settings"
    link = access.get_by_role("checkbox", name="开启专属链接" if mobile else "Enable portal link")
    setting = own("state")["delegation"]["settings"]

    def change_settings(route):
        assert route.request.post_data_json["base_version"] == setting["version"]
        own("delegation/settings", "PATCH", allow_propose=False)
        route.continue_()

    control.route(settings_url, change_settings, times=1)
    center(link)
    with control.expect_response(settings_url) as result:
        press(link)
    assert result.value.status == 409
    # The 409 response precedes the refresh of the version used to edit a passcode.
    # The checkbox already looked unchecked before the conflicting request.
    expect(access.locator("fieldset.delegation-split")).to_have_attribute("aria-busy", "false")
    expect(access.locator(".notice[role=alert]").first).to_be_visible()
    expect(link).not_to_be_checked()
    assert not own("state")["delegation"]["settings"]["link_enabled"]

    # A failed passcode write must not clear the input or claim success.
    password = access.locator("input[type=password]")
    generated = secrets.token_urlsafe(10)
    password.fill(generated)
    control.route(settings_url, lambda route: route.fulfill(status=503, json={"detail": "try later"}), times=1)
    save_passcode = access.get_by_role("button", name="保存口令" if mobile else "Save passcode")
    with control.expect_response(settings_url) as failed:
        press(save_passcode)
    assert failed.value.status == 503
    expect(save_passcode).to_be_enabled()
    assert password.input_value() == generated
    with control.expect_response(settings_url) as result:
        press(save_passcode)
    assert result.value.status == 200
    expect(password).to_have_value("")
    assert own("state")["delegation"]["settings"]["has_passcode"]
    assert not errors and len(writes) == 4, (errors, len(writes))
    print(width, "PASS retry, changed slot, receipt replay, downgrade, revoked grants and stale writes", flush=True)


if __name__ == "__main__":
    dist = Path(os.getenv("ORBIT_ACCEPTANCE_DIST", ROOT / "web/dist"))
    with tempfile.TemporaryDirectory() as tmp, server(dist, Path(tmp)) as origin, sync_playwright() as pw, closing(
            pw.chromium.launch(channel="chrome", headless=True)) as browser:
        for width, height in ((390, 844), (1440, 900)):
            options = dict(viewport={"width": width, "height": height}, is_mobile=width < 500, has_touch=width < 500,
                           reduced_motion="reduce", service_workers="block")
            with closing(browser.new_context(**options)) as reader, closing(browser.new_context(**options)) as writer:
                for ctx in (reader, writer):
                    ctx.route("**/*", lambda r: r.continue_() if r.request.url.startswith(origin + "/") else r.abort())
                exercise(reader, writer, origin, width)
