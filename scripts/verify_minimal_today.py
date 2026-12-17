"""After building web/dist, run .venv/bin/python scripts/verify_minimal_today.py."""

import os
import secrets
import sqlite3
import sys
from contextlib import closing
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import patch

from playwright.sync_api import expect, sync_playwright

from ui_viewport_gate import _launch_browser, _start_ephemeral_orbit, _stop_ephemeral_orbit

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from server import seed


def prepare(ctx, origin, database, width, lang):
    # A new workspace has no occupied windows. Only the milestone is eligible
    # for a quick decision, even during the demo user's meetings.
    auth = ctx.request.post(origin + "/api/auth/register", data={
        "username": f"today{width}", "password": secrets.token_urlsafe(24), "locale": lang,
    })
    assert auth.ok, auth.status
    uid = auth.json()["user"]["id"]
    saved = ctx.request.patch(origin + "/api/me/preferences", headers={"X-Orbit-CSRF": auth.json()["csrf"]},
                              data={"skin": "minimal", "theme": "light" if lang == "zh" else "dark"})
    assert saved.ok, saved.status
    day = date.fromisoformat(seed.today_in("Asia/Shanghai"))
    old, new = ((day + timedelta(days=n)).isoformat() for n in (5, 7))
    with closing(sqlite3.connect(database.as_uri() + "?mode=rw", uri=True)) as db, db:
        pid = seed.add_project(db, uid, "release", "发布", "Release", "", "", "")
        task = seed.add_task(db, pid, "Beta 上线", "Beta launch", due=old, milestone=1)
        mid = seed.add_triage(db, uid, "action", "alex", "milestone_approval",
                              "Beta 上线延期申请", "Beta launch extension", ["核对交付日期"], ["Check the delivery date"],
                              payload={"task_id": task, "old_due": old, "new_due": new}, pid=pid)
        others = [seed.add_triage(db, uid, "action", "navi", "personal_reminder", zh, en)
                  for zh, en in (("核对车票", "Check tickets"), ("预约牙医", "Book dentist"), ("领取快递", "Collect parcel"))]
    return mid, others, old, new


def mobile_navigation(page, zh):
    dock = page.locator(".bottom-dock")
    more = dock.locator("button[aria-expanded]")
    menu = page.locator(".today-mobile-menu")
    grid = menu.locator(".today-mobile-menu-grid")
    customize = menu.get_by_role("button", name="自定义底栏" if zh else "Customize navigation", exact=True)
    done = menu.get_by_role("button", name="完成" if zh else "Done", exact=True)
    ledger = grid.get_by_role("button", name="账本舱" if zh else "Ledger", exact=True)
    work = grid.get_by_role("button", name="工作舱" if zh else "Work", exact=True)

    original = ("triage", "schedule", "work", "trips")
    saved = ("triage", "schedule", "trips", "ledger")

    def shortcuts(expected):
        buttons = dock.locator("[data-cabin]")
        expect(buttons).to_have_count(len(expected))
        for index, cabin in enumerate(expected):
            expect(buttons.nth(index)).to_have_attribute("data-cabin", cabin)

    def draft():
        expect(more).to_have_attribute("aria-expanded", "false")
        expect(menu).to_be_hidden()
        shortcuts(original)
        more.click()
        expect(customize).to_be_visible()
        expect(grid.locator("[aria-pressed]")).to_have_count(0)
        customize.click()
        expect(work).to_have_attribute("aria-pressed", "true")
        work.click()
        expect(done).to_be_disabled()
        ledger.click()
        expect(ledger).to_have_attribute("aria-pressed", "true")
        expect(done).to_be_enabled()
        shortcuts(original)

    draft()
    page.locator(".topbar-more-btn").click()
    expect(menu).to_be_hidden()
    page.locator('.topbar-more-item[data-action="agents"]').click()
    page.wait_for_url("**/#agents")
    expect(more).to_have_attribute("aria-current", "page")
    draft()
    # A same-document deep link bypasses the footer's onClick handlers.
    page.evaluate("location.hash = '#triage'")
    expect(page.locator(".today-hero")).to_be_visible()
    draft()
    phone = page.viewport_size
    page.set_viewport_size({"width": 1120, "height": 860})
    expect(dock).to_be_hidden()
    expect(menu).to_be_hidden()
    page.set_viewport_size(phone)
    expect(dock).to_be_visible()
    draft()
    page.keyboard.press("Escape")
    expect(menu).to_be_hidden()
    expect(more).to_be_focused()
    draft()
    done.click()
    expect(dock.locator('[data-cabin="ledger"]')).to_be_visible()
    shortcuts(saved)
    page.reload()
    expect(dock.locator('[data-cabin="ledger"]')).to_be_visible()
    shortcuts(saved)
    more.click()
    expect(customize).to_be_visible()
    expect(work).to_be_visible()
    expect(ledger).to_have_count(0)

    # Switch users with a second unsaved draft. Neither the open menu nor
    # the previous user's saved shortcuts should follow into the demo account.
    customize.click()
    ledger.click()
    work.click()
    expect(done).to_be_enabled()
    page.locator(".topbar-more-btn").click()
    page.locator('.topbar-more-item[data-action="signout"]').click()
    page.locator(".login-demo-btn").click()
    expect(dock).to_be_visible()
    expect(more).to_have_attribute("aria-expanded", "false")
    expect(menu).to_be_hidden()
    shortcuts(original)
    more.click()
    expect(menu).to_be_visible()
    expect(grid.locator("[aria-pressed]")).to_have_count(0)


def verify(ctx, origin, database, width, lang):
    mid, others, old, new = prepare(ctx, origin, database, width, lang)
    zh, phone = lang == "zh", width < 500
    title = "Beta 上线延期申请" if zh else "Beta launch extension"
    check = "查看影响" if zh else "Review impact"
    errors = []
    page = ctx.new_page()
    page.set_default_timeout(7000)
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.route("**/*", lambda route: route.continue_() if route.request.url.startswith(origin + "/") else route.abort())
    page.goto(origin + "/#triage")
    hero = page.locator(".today-hero")
    cards = page.locator(".today-decision")
    count = page.locator(".today-section-heading .today-count")
    badge = page.locator('[data-cabin="triage"]:visible :is(.rail-count,.dot)')
    modal = page.get_by_role("dialog")

    def only_featured():
        expect(hero).to_have_attribute("data-featured", str(mid))
        expect(hero.locator("h3")).to_have_text(title)
        expect(page.get_by_text(title, exact=True)).to_have_count(1)
        expect(page.locator(f"#today-item-{mid}")).to_have_count(0)
        expect(hero.get_by_role("button", name=check, exact=True)).to_be_visible()
        expect(count).to_have_text("3")
        expect(badge).to_have_text("4")

    def rows(ids):
        expect(cards).to_have_count(len(ids))
        for item in ids:
            expect(page.locator(f"#today-item-{item}")).to_be_visible()

    def switch(target):
        if phone:
            page.locator(".topbar-more-btn").click()
            button = page.locator('.topbar-more-item[data-action="skin"]')
        else:
            button = page.locator(".skin-btn")
        with page.expect_response("**/api/me/preferences") as saved:
            button.click()
        assert saved.value.ok
        expect(page.locator("html")).to_have_attribute("data-skin", target)

    only_featured()
    expect(cards).to_have_count(2)
    page.get_by_role("button", name="查看其余 1 项" if zh else "Show 1 more", exact=True).click()
    rows(others)
    only_featured()
    switch("companion")
    rows([mid, *others])
    expect(page.locator(f"#today-item-{mid}").get_by_role("button", name=check)).to_be_visible()
    switch("minimal")
    only_featured()
    hero.get_by_role("button", name=check).click()
    expect(modal.locator("strong")).to_have_text(title)
    expect(modal.locator('input[type="date"]')).to_have_value(new)
    expect(modal).to_contain_text(old)
    page.keyboard.press("Escape")
    expect(modal).to_be_hidden()

    details = hero.locator("#today-feature-details")
    expect(details).to_be_hidden()
    hero.locator(".today-feature-toggle").click()
    expect(details).to_be_visible()
    expect(details.get_by_role("button", name=check)).to_have_count(0)
    details.get_by_role("button", name="其他时间" if zh else "More times").click()
    expect(modal.locator('input[type="datetime-local"]')).to_be_visible()
    expect(modal.locator("strong")).to_have_text(title)
    page.keyboard.press("Escape")
    with page.expect_response(f"**/api/triage/{mid}/decide") as decision:
        details.get_by_role("button", name="1 小时后提醒" if zh else "In 1 hour").click()
    assert decision.value.ok and decision.value.request.post_data_json == {"action": "snooze", "snooze_minutes": 60}
    expect(badge).to_have_text("3")
    rows(others)
    snoozed = page.locator(".today-fold").filter(has_text=title)
    snoozed.locator("summary").click()
    snoozed.get_by_role("button", name="现在处理" if zh else "Bring back").click()
    only_featured()
    hero.get_by_role("button", name="今天先跳过" if zh else "Skip for today").click()
    expect(hero.locator("h3")).not_to_have_text(title)
    expect(count).to_have_text("4")
    expect(badge).to_have_text("4")
    rows([mid, *others])
    expect(page.get_by_text(title, exact=True)).to_have_count(1)
    if phone:
        dock = page.locator(".bottom-dock")
        more = dock.locator("button[aria-expanded]")
        more.click()
        ledger = page.locator(".today-mobile-menu-grid").get_by_role("button", name="账本舱" if zh else "Ledger")
        ledger.click()
        expect(more).to_have_attribute("aria-current", "page")
        more.click()
        expect(ledger).to_have_attribute("aria-current", "page")
        dock.locator('[data-cabin="triage"]').click()
        expect(dock.locator('[aria-current="page"]')).to_have_attribute("data-cabin", "triage")
        expect(more).not_to_have_attribute("aria-current", "page")
        mobile_navigation(page, zh)
    else:
        # The account can expire while a private import is still being previewed.
        # Simulate another tab signing out, then reconnect without a page reload.
        page.evaluate("""() => {
            const data = new DataTransfer();
            data.setData('text/plain', 'QA1234 booking 09:45 test-only');
            window.dispatchEvent(new ClipboardEvent('paste', {clipboardData: data}));
        }""")
        preview = page.locator(".input-capture")
        expect(preview).to_be_visible()
        identity = ctx.request.get(origin + "/api/me").json()
        assert ctx.request.post(origin + "/api/auth/logout", headers={"X-Orbit-CSRF": identity["csrf"]}).ok
        page.evaluate("window.dispatchEvent(new Event('online'))")
        page.locator(".login-demo-btn").click()
        expect(page.locator(".today-page")).to_be_visible()
        expect(preview).to_have_count(0)
        assert ctx.request.get(origin + "/api/me").json()["user"]["id"] != identity["user"]["id"]
    assert not errors, errors


def main():
    clean = {k: os.environ[k] for k in ("PATH", "LANG", "HOME", "TMPDIR") if k in os.environ}
    clean.update(PYTHONDONTWRITEBYTECODE="1", ORBIT_HEARTBEAT_SEC="0")
    with patch.dict(os.environ, clean, clear=True):
        origin, process, directory = _start_ephemeral_orbit()
    try:
        with sync_playwright() as pw, closing(_launch_browser(pw)) as browser:
            for width, height, lang in ((1440, 900, "zh"), (390, 844, "zh"), (1120, 860, "en"), (430, 860, "en")):
                with closing(browser.new_context(viewport={"width": width, "height": height}, has_touch=width < 500,
                            is_mobile=width < 500, service_workers="block", reduced_motion="reduce")) as ctx:
                    verify(ctx, origin, Path(directory.name) / "orbit.db", width, lang)
                    print(width, height, lang, "OK", flush=True)
    finally:
        _stop_ephemeral_orbit(process, directory)


if __name__ == "__main__":
    main()
