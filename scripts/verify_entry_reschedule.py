"""Follow a companion's live rebooking through the entry sheet and local travel copy.

Use ORBIT_ACCEPTANCE_DIR for screenshots. The two accounts and server are isolated.
"""
from contextlib import closing
from datetime import date, datetime, timedelta
import os
from pathlib import Path
import re
import tempfile

from playwright.sync_api import expect, sync_playwright

from verify_history_sync import register
from verify_workspace_sync import ROOT, server


def exercise(reader, writer, origin, width):
    mobile = width < 500
    user, owner = f"visitor{width}", f"guide{width}"
    client = register(reader, origin, user, "zh" if mobile else "en")
    own = register(writer, origin, owner, "en")
    client("me/preferences", "PATCH", skin="minimal" if mobile else "companion", theme="light" if mobile else "dark")
    today = date.fromisoformat(client("state")["today"])
    tomorrow = today + timedelta(days=1)
    pid = own("projects", "POST", name="Japan visit", destination="Tokyo", domain="trip",
              timezone="Asia/Tokyo", start_date=today.isoformat(),
              end_date=(today + timedelta(days=4)).isoformat())["id"]
    own(f"projects/{pid}/members", "POST", username=user, role="editor")
    item = own(f"trips/{pid}/items", "POST", title="PVG → NRT", badge="QA801", kind="transit",
               date=today.isoformat(), origin_tz="Asia/Shanghai", dest_tz="Asia/Tokyo",
               start_time="15:10", end_time="19:00", travelers=[owner, user])["id"]

    def change(**fields):
        version = next(row["version"] for row in own("state")["trip_items"] if row["id"] == item)
        own(f"trips/items/{item}", "PATCH", base_version=version, **fields)

    page = reader.new_page()
    page.set_default_timeout(10000)
    if today >= date(2027, 3, 13):
        page.clock.set_fixed_time(datetime.fromisoformat("2027-01-03T10:00:00+09:00"))
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    reader.route("**/api/trips/*/radar", lambda route: route.fulfill(json={
        "city": {"zh": "东京", "en": "Tokyo"}, "timezone": "Asia/Tokyo",
        "weather_source": "estimate", "weather": [], "alerts": [],
    }))

    def press(node):
        node.tap() if mobile else node.click()

    def button(container, zh, en):
        return container.get_by_role("button", name=zh if mobile else en, exact=True)

    def capture(name):
        if folder := os.getenv("ORBIT_ACCEPTANCE_DIR"):
            Path(folder).mkdir(parents=True, exist_ok=True)
            if mobile:
                # Let Chrome's temporary touch highlight fade from the screenshot.
                page.wait_for_timeout(240)
            page.screenshot(path=Path(folder) / f"{width}-{name}.png", animations="disabled")

    box = page.locator(".entry-helper")
    dialog = page.get_by_role("dialog")
    preview = button(box, "大字单页预览", "Large one-page preview")
    open_copy = button(box, "打开离线副本", "Open offline copy")

    def open_sheet(tab=page):
        entries = tab.locator(".entry-helper")
        press(tab.get_by_role("tab", name=re.compile("备忘" if mobile else "Memo")).filter(visible=True).first)
        press(button(entries, "准备资料", "Prepare"))
        expect(button(entries, "大字单页预览", "Large one-page preview")).to_be_visible()
        return entries

    def close_dialog():
        press(button(dialog, "关闭预览", "Close preview"))
        expect(dialog).to_have_count(0)

    def field(key):
        return box.locator(f'[data-field="{key}"] .jp-entry-value span')

    def edit(key, value):
        row = box.locator(f'[data-field="{key}"]')
        press(field(key))
        row.locator("input").fill(value)
        press(button(row, "完成填写", "Done"))

    def saved():
        return page.evaluate("""Object.entries(localStorage)
            .filter(([key]) => key.startsWith('orbit.entry.offline.v1.'))
            .map(([, content]) => JSON.parse(content))""")

    def fits(container):
        controls = ("[data-entry-diff], [data-offline-diff], "
                    ".entry-portable-controls button, .entry-portable-actions button")
        bad = container.locator(controls).evaluate_all("""
            nodes => nodes.filter(el => el.clientWidth && (
                el.scrollWidth > el.clientWidth + 1 || el.getBoundingClientRect().left < -1
                || el.getBoundingClientRect().right > innerWidth + 1
                || (innerWidth < 500 && el.tagName === "BUTTON" && el.getBoundingClientRect().height < 44)
            )).map(el => [el.tagName, el.className, el.clientWidth, el.scrollWidth, el.offsetHeight])""")
        assert not bad, (width, bad)

    def copied(key):
        return dialog.locator(f'[data-portable-field="{key}"] dd')

    diff = dialog.locator("[data-entry-diff]")
    changed = box.locator("[data-entry-diff]")
    update = button(dialog, "更新离线副本", "Update offline copy")
    printer = button(dialog, "打印遮挡版", "Print masked sheet")

    def compare(key, old, new):
        row = dialog.locator(f'[data-offline-diff="{key}"]')
        expect(row).to_contain_text(old)
        expect(row).to_contain_text(new)
        fits(dialog)

    def check_saved(code, day):
        data = saved()
        assert len(data) == 1 and set(data[0]) == {"expiresAt", "travel"} and "TESTFAMILY" not in str(data)
        remaining_ms = data[0]["expiresAt"] - page.evaluate("Date.now()")
        week = 7 * 24 * 60 * 60 * 1000
        assert week - 120000 < remaining_ms <= week, remaining_ms
        assert data[0]["travel"] == {"arrival": day.isoformat(), "flight": code, "origin": "PVG"}
        return data

    def pending_storage_change(code):
        # Simulate another window writing immediately before this tab's
        # click handler runs, with the storage event still pending.
        page.evaluate("""code => {
            const key = Object.keys(localStorage).find(k => k.startsWith('orbit.entry.offline.v1.'));
            const copy = JSON.parse(localStorage.getItem(key));
            copy.travel.flight = code;
            localStorage.setItem(key, JSON.stringify(copy));
        }""", code)
        return check_saved(code, tomorrow)

    page.goto(origin + "/#trips")
    open_sheet()
    expect(field("flight")).to_have_text("QA801")
    edit("family", "TESTFAMILY")
    press(box.get_by_role("tab", name="网页录入" if mobile else "Online", exact=True))
    expect(field("arrival")).to_have_text(today.isoformat())
    press(preview)
    press(button(dialog, "在此设备保存 7 天", "Save on this device for 7 days"))
    expect(open_copy).to_have_count(1)
    prior = check_saved("QA801", today)
    close_dialog()
    press(open_copy)
    expect(copied("flight")).to_have_text("QA801")
    change(badge="QA802", start_time="23:15", end_time="03:05", day_offset=1)
    expect(field("flight")).to_have_text("QA802", timeout=15000)
    expect(field("arrival")).to_have_text(tomorrow.isoformat())
    expect(copied("flight")).to_have_text("QA801")
    expect(copied("arrival")).to_have_text(today.isoformat())
    assert prior == saved()
    expect(dialog).not_to_contain_text("TESTFAMILY")
    expect(diff).to_be_visible()
    compare("flight", "QA801", "QA802")
    compare("arrival", today.isoformat(), tomorrow.isoformat())
    expect(printer).to_be_disabled()
    expect(update).to_be_enabled()
    expect(page.locator(".toast")).to_be_hidden()
    capture("old-copy")
    page.emulate_media(media="print")
    expect(diff).to_be_visible()
    expect(page.locator("#root")).to_be_hidden()
    for layer in ("html", "body"):
        expect(page.locator(layer)).to_have_css("background-color", "rgb(255, 255, 255)")
    capture("print-warning")
    page.emulate_media(media="screen")
    close_dialog()
    expect(changed).to_be_visible()
    fits(box)
    changed.evaluate("e => e.scrollIntoView({block:'center', behavior:'instant'})")
    capture("current-sheet")
    press(page.locator('button[data-cabin="schedule"]:visible'))
    block = page.locator(f'.blk[data-block-id="-{item}"] .blk-title-button').first
    expect(block).to_contain_text("QA802")
    press(block)
    expect(dialog).to_contain_text(f"{tomorrow:%m-%d} 03:05")
    expect(dialog).not_to_contain_text("QA801")
    capture("schedule")
    print(width, "schedule and sheet QA802, unchanged local copy QA801 marked for review, printing guarded", flush=True)
    page.goto(origin + "/#trips")
    page.reload()
    open_sheet()
    expect(field("flight")).to_have_text("QA802")
    expect(field("family")).to_have_attribute("data-empty", "true")
    expect(changed).to_be_visible()
    press(open_copy)
    compare("flight", "QA801", "QA802")
    assert prior == saved()
    reader.set_offline(True)
    try:
        expect(copied("flight")).to_have_text("QA801")
        expect(update).to_be_disabled()
        capture("disconnected")
        assert prior == saved()
    finally:
        # Losing the first workspace read should keep the old copy read-only,
        # even after the browser itself says it's online.
        failing = origin + "/api/state*"
        page.route(failing, lambda route: route.fulfill(status=503, json={"detail": "busy"}))
        with page.expect_response(lambda r: r.url.startswith(origin + "/api/state") and r.status == 503):
            reader.set_offline(False)
    try:
        expect(update).to_be_disabled()
        assert prior == saved()
        capture("refresh-failed")
    finally:
        page.unroute(failing)
    expect(update).to_be_enabled(timeout=15000)
    # An exhausted storage quota must leave the original copy available.
    page.evaluate("""() => {
        const save = Storage.prototype.setItem;
        Storage.prototype.setItem = function(key, data) {
            if (key.startsWith('orbit.entry.offline.v1.')) {
                Storage.prototype.setItem = save;
                throw new DOMException("Full", "QuotaExceededError");
            }
            return save.call(this, key, data);
        };
    }""")
    press(update)
    expect(page.locator(".toast")).to_contain_text("无法访问" if mobile else "unavailable")
    expect(copied("flight")).to_have_text("QA801")
    assert prior == saved()
    press(update)
    expect(diff).to_have_count(0)
    expect(copied("flight")).to_have_text("QA802")
    expect(copied("arrival")).to_have_text(tomorrow.isoformat())
    expect(printer).to_be_enabled()
    prior = check_saved("QA802", tomorrow)
    expect(page.locator(".toast")).to_be_hidden()
    capture("updated")
    print(width, "reload, disconnected, 503, quota failure, explicit retry QA802", flush=True)

    # A booking changed while disconnected. A network event is not evidence
    # that Orbit has read the new flight. Wait for the UI to reconcile first.
    reader.set_offline(True)
    try:
        change(badge="QA803")
        expect(copied("flight")).to_have_text("QA802")
        assert prior == saved()
    finally:
        reader.set_offline(False)
    expect(field("flight")).to_have_text("QA803", timeout=15000)
    compare("flight", "QA802", "QA803")
    close_dialog()
    press(preview)
    compare("flight", "QA802", "QA803")
    expect(copied("flight")).to_have_text("QA803")
    assert prior == saved()
    newer = pending_storage_change("QA812")
    press(update)
    compare("flight", "QA812", "QA803")
    assert newer == saved()
    press(update)
    expect(diff).to_have_count(0)
    prior = check_saved("QA803", tomorrow)
    close_dialog()
    expect(changed).to_have_count(0)
    expect(page.locator(".toast")).to_be_hidden()
    print(width, "reconnected, detected a concurrent change and updated from preview QA803", flush=True)

    # Editing a flight by hand clears its inferred origin. Do not lose the
    # origin saved in the last complete copy, even on a second rebooking.
    edit("flight", "QA901")
    change(badge="QA804", day_offset=0, start_time="08:30", end_time="12:00")
    press(box.get_by_role("tab", name="网页录入" if mobile else "Online", exact=True))
    expect(field("arrival")).to_have_text(today.isoformat(), timeout=15000)
    expect(field("flight")).to_have_text("QA901")
    expect(field("origin")).to_have_attribute("data-empty", "true")
    for opener in (preview, open_copy):
        press(opener)
        compare("flight", "QA803", "QA901")
        expect(update).to_be_disabled()
        assert prior == saved()
        if opener is open_copy:
            capture("manual-not-overwritten")
        close_dialog()

    # Losing the source booking must not silently overwrite the saved copy.
    version = next(row["version"] for row in own("state")["trip_items"] if row["id"] == item)
    own(f"trips/items/{item}?base_version={version}", "DELETE")
    expect(field("arrival")).to_have_attribute("data-empty", "true", timeout=15000)
    expect(field("flight")).to_have_text("QA901")
    press(open_copy)
    expect(copied("flight")).to_have_text("QA803")
    expect(update).to_be_disabled()
    assert prior == saved()
    capture("deleted-booking")
    # A second, live tab should see the new copy and close its dialog if
    # this tab deletes it. Even deletion needs review after an intervening edit.
    with closing(reader.new_page()) as sibling:
        sibling.on("pageerror", lambda error: errors.append(str(error)))
        sibling.goto(origin + "/#trips")
        sibling_open = button(open_sheet(sibling), "打开离线副本", "Open offline copy")
        press(sibling_open)
        other = sibling.get_by_role("dialog")
        other_flight = other.locator('[data-portable-field="flight"] dd')
        expect(other_flight).to_have_text("QA803")
        page.bring_to_front()
        remove = button(dialog, "删除本机副本", "Delete local copy")
        newer = pending_storage_change("QA813")
        press(remove)
        expect(copied("flight")).to_have_text("QA813")
        expect(other_flight).to_have_text("QA813")
        assert newer == saved()
        press(remove)
        expect(open_copy).to_have_count(0)
        expect(other).to_have_count(0)
        expect(sibling_open).to_have_count(0)
        assert not saved()

    page.evaluate("localStorage.setItem('orbit.device.no-cache', '1')")
    page.reload()
    open_sheet()
    expect(open_copy).to_have_count(0)
    expect(field("flight")).to_have_attribute("data-empty", "true")
    press(preview)
    expect(button(dialog, "在此设备保存 7 天", "Save on this device for 7 days")).to_have_count(0)
    expect(update).to_have_count(0)
    assert not saved()
    print(width, "manual correction, missing origin, concurrent deletion guard and shared device passed", flush=True)
    assert not errors, errors


if __name__ == "__main__":
    dist = Path(os.getenv("ORBIT_ACCEPTANCE_DIST", ROOT / "web/dist"))
    with tempfile.TemporaryDirectory() as tmp, server(dist, Path(tmp)) as origin, sync_playwright() as pw, closing(
            pw.chromium.launch(channel="chrome", headless=True)) as browser:
        for width, height in ((1440, 900), (390, 844), (1120, 860), (430, 860)):
            with closing(browser.new_context(viewport={"width": width, "height": height}, is_mobile=width < 500,
                         has_touch=width < 500, service_workers="block", reduced_motion="reduce")) as reader, closing(
                         browser.new_context()) as writer:
                reader.route("**/*", lambda r: r.continue_() if r.request.url.startswith(origin + "/")
                             and "/api/maps/" not in r.request.url else r.abort())
                exercise(reader, writer, origin, width)
