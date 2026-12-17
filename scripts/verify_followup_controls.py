"""Exercise Today's follow-up controls and stale confirmations in disposable Orbit + Chrome."""
from contextlib import closing
from datetime import datetime, timedelta
import os
from pathlib import Path
import secrets
import sqlite3
import sys
import tempfile
from zoneinfo import ZoneInfo

from playwright.sync_api import expect, sync_playwright

from verify_workspace_sync import ROOT, server

sys.path.insert(0, str(ROOT))
from server import followups


def verify(ctx, peer, origin, database, width, lang):
    zh = lang == "zh"
    zone = "Asia/Shanghai"
    base = origin + "/api/"
    credentials = dict(username=f"follow{width}", password=secrets.token_urlsafe(24), locale=lang, timezone=zone)
    registered = ctx.request.post(base + "auth/register", data=credentials)
    assert registered.ok, registered.status
    uid = registered.json()["user"]["id"]
    login = peer.request.post(base + "auth/login", data=credentials)
    assert login.ok, login.status

    headers = {"X-Orbit-CSRF": login.json()["csrf"]}

    def other(path, method="GET", data=None):
        result = peer.request.fetch(base + path, method=method, data=data, headers=headers)
        assert result.ok, (path, result.status)
        return result.json()

    skin = "minimal" if width in (1440, 430) else "companion"
    other("me/preferences", "PATCH", {"theme": "light" if zh else "dark", "skin": skin})
    title = {"zh": "核对酒店退款", "en": "Check hotel refund"}
    note = "BookingRef-1234567890ABCDEF1234567890ABCDEF123"
    topic = followups.track(title, {"zh": "自行核对是否到账", "en": "Review the payment manually"})
    topic["note"] = note
    flight = followups.track({"zh": "航班确认", "en": "Flight confirmation"},
                             {"zh": "核对出发时间", "en": "Check departure time"})
    now = datetime.now(ZoneInfo(zone))
    tomorrow = (now + timedelta(days=1)).replace(hour=9, minute=15, second=0, microsecond=0)
    later = tomorrow + timedelta(hours=2)
    with closing(sqlite3.connect(database)) as db, db:
        fid = followups.create(db, uid, None, "[]", "check", "navi", topic, int(now.timestamp()) - 60)
        untouched = followups.create(db, uid, None, "[]", "check", "navi", flight, int(tomorrow.timestamp()))
    path = f"followups/{fid}"

    def check(status, when=None, *, snoozed=False):
        state = other("state")
        rows = {r["id"]: r for r in state["followups"]}
        assert rows[untouched]["version"] == 1 and rows[untouched]["status"] == "waiting"
        current = rows[fid]
        assert current["status"] == status and current["check_at"] == (int(when.timestamp()) if when else None), current
        assert not any(r["kind"] == "followup" for r in state["triage"])
        assert sum(r["kind"] == "followup" for r in state["snoozed"]) == int(snoozed)
        return current

    page = ctx.new_page()
    page.set_default_timeout(7500)
    errors = []
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    page.route("**/*", lambda r: r.continue_() if r.request.url.startswith(origin + "/") else r.abort())
    page.goto(origin + "/#triage")
    expect(page.locator("html")).to_have_attribute("data-skin", skin)
    assert page.locator("html").evaluate("el => el.classList.contains('dark')") == (not zh)
    card = page.locator(".today-follow").filter(has_text=title[lang])
    notice = page.locator(".today-decision").filter(has_text=title[lang])
    dialog = page.get_by_role("dialog")
    time = dialog.locator('input[type="datetime-local"]')
    field = dialog.get_by_role("textbox", name="备注" if zh else "Note", exact=True)
    edit = "修改跟进" if zh else "Edit follow-up"
    cancel = "取消" if zh else "Cancel"
    stop = "停止跟进" if zh else "Stop following up"
    resume = "恢复跟进" if zh else "Resume follow-up"
    pause = "暂停跟进" if zh else "Pause follow-up"
    save = "保存" if zh else "Save"

    def press(container, name):
        button = container.get_by_role("button", name=name, exact=True)
        button.tap() if width < 500 else button.click()

    def review_stop():
        press(card, edit)
        press(dialog, stop)
        expect(dialog).to_contain_text(title[lang])

    def snap(label, container):
        expect(container).to_be_visible()
        assert container.evaluate("el => el.scrollWidth <= el.clientWidth + 1")
        if width < 500:
            assert container.locator("button:visible").evaluate_all("""buttons => buttons.every(el => {
                const r = el.getBoundingClientRect();
                return r.height >= 40 && r.width >= 40 && r.left >= 0 && r.right <= innerWidth + 1;
            })"""), (width, label)
        if out := os.getenv("ORBIT_ACCEPTANCE_DIR"):
            Path(out).mkdir(exist_ok=True, parents=True)
            if width < 500:
                page.wait_for_timeout(350)  # Let Chrome's native tap feedback fade before capturing.
            page.screenshot(path=Path(out) / f"{width}-{label}.png", animations="disabled")

    # A note-only edit must not drop the reminder or reset its snooze.
    expect(notice.get_by_role("button", name="已办好" if zh else "Complete", exact=True)).to_be_visible()
    expect(card).to_have_count(0)
    press(notice, edit)
    expect(field).to_have_value(note)
    press(dialog, cancel)
    press(notice, "1 小时后提醒" if zh else "In 1 hour")
    expect(notice).to_be_hidden()
    reminder = next(r for r in other("state")["snoozed"] if r["kind"] == "followup")
    expect(card).to_contain_text("稍后提醒" if zh else "Snoozed")
    card.evaluate("el => el.scrollIntoView({block:'center'})")
    snap("active", card)
    press(card, edit)
    expect(field).to_have_value(note)
    expect(time).to_have_value(datetime.fromtimestamp(reminder["wake_at"], ZoneInfo(zone)).strftime("%Y-%m-%dT%H:%M"))
    field.fill("REF-2025")
    press(dialog, pause)
    expect(dialog.get_by_role("alert")).to_contain_text("先保存" if zh else "Save or discard")
    expect(field).to_have_value("REF-2025")
    press(dialog, save)
    expect(card).to_contain_text("REF-2025")
    initial = check("waiting", snoozed=True)
    assert reminder in other("state")["snoozed"]
    review_stop()
    expect(dialog.get_by_role("button", name=cancel, exact=True)).to_be_focused()
    snap("stop", dialog)
    press(dialog, cancel)
    expect(time).to_be_visible()
    assert check("waiting", snoozed=True) == initial

    press(dialog, pause)
    expect(card).to_contain_text("已暂停" if zh else "Paused")
    paused = check("paused")
    page.reload()
    press(card, resume)
    snap("resume", dialog)
    expect(dialog.get_by_role("button", name=resume, exact=True)).to_be_disabled()
    time.fill("2020-01-01T09:00")
    press(dialog, resume)
    expect(dialog.get_by_role("alert")).to_contain_text("未来" if zh else "future")
    page.keyboard.press("Escape")
    expect(dialog).to_be_hidden()
    assert check("paused") == paused
    press(card, resume)
    time.fill(tomorrow.strftime("%Y-%m-%dT%H:%M"))
    press(dialog, resume)
    expect(dialog).to_be_hidden()
    resumed = check("waiting", tomorrow)
    # An old tab may still show the original notification's completion button.
    stale_url = base + f"triage/{reminder['id']}/decide"
    assert peer.request.post(stale_url, data={"action": "approve"}, headers=headers).status in (404, 409)
    assert check("waiting", tomorrow) == resumed
    press(card, edit)
    expect(time).to_have_value(tomorrow.strftime("%Y-%m-%dT%H:%M"))
    expect(field).to_have_value("REF-2025")
    field.fill("REF-2026")
    time.fill(later.strftime("%Y-%m-%dT%H:%M"))
    snap("edit", dialog)
    press(dialog, save)
    expect(dialog).to_be_hidden()
    expect(card).to_contain_text("REF-2026")
    expect(card.locator("time")).to_contain_text("11:15")
    assert card.inner_text().count("11:15") == 1
    edited = check("waiting", later)

    # Have another session update the item just as we confirm stopping it.
    def race(route):
        other(path, "POST", {"choice": "edit", "version": edited["version"], "note": "REF-2027"})
        route.continue_()

    review_stop()
    page.route(base + path, race, times=1)
    with page.expect_response(base + path) as stale:
        press(dialog, stop)
    assert stale.value.status == 409
    expect(dialog).to_be_hidden()
    expect(card).to_contain_text("REF-2027")
    check("waiting", later)
    review_stop()
    press(dialog, stop)
    expect(dialog).to_be_hidden()
    check("cancelled")
    page.reload()
    expect(page.locator(".today-follow").filter(has_text=flight["title"][lang])).to_be_visible()
    expect(notice).to_be_hidden()
    check("cancelled")
    assert not errors, errors
    print(width, lang, skin, "snooze, cancel, pause, resume, reschedule, conflict, stop and reload passed", flush=True)


if __name__ == "__main__":
    dist = Path(os.getenv("ORBIT_ACCEPTANCE_DIST", ROOT / "web/dist"))
    with tempfile.TemporaryDirectory(prefix="orbit-follow-") as folder, server(dist, Path(folder)) as origin, \
            sync_playwright() as pw, closing(pw.chromium.launch(channel="chrome", headless=True)) as browser:
        for width, height, lang in [(390, 844, "zh"), (430, 860, "en"), (1440, 900, "zh"), (1120, 860, "en")]:
            with closing(browser.new_context(
                viewport={"width": width, "height": height}, locale=lang, is_mobile=width < 500,
                has_touch=width < 500, reduced_motion="reduce", service_workers="block",
                timezone_id="America/Los_Angeles",
            )) as ctx, closing(browser.new_context()) as peer:
                verify(ctx, peer, origin, Path(folder) / "db" / "orbit.db", width, lang)
