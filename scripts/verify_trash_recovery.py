"""Guard against irreversible cleanup of hidden or newly deleted records in disposable Orbit."""
from contextlib import closing
import os
from pathlib import Path
import secrets
import sqlite3
import tempfile

from playwright.sync_api import expect, sync_playwright

from verify_workspace_sync import ROOT, server


def verify(ctx, peer, origin, database, width, lang):
    base = origin + "/api/"
    zh = lang == "zh"
    credentials = {"username": f"recover{width}", "password": secrets.token_urlsafe(24), "locale": lang}
    registered = ctx.request.post(base + "auth/register", data=credentials)
    assert registered.ok, registered.status
    auth = peer.request.post(base + "auth/login", data=credentials)
    assert auth.ok, auth.status
    headers = {"X-Orbit-CSRF": auth.json()["csrf"]}

    def other(path, method="GET", data=None):
        result = peer.request.fetch(base + path, method=method, data=data, headers=headers)
        assert result.ok, (path, result.status)
        return result.json()

    def titles():
        return {item["title"][lang] for item in other("trash")["items"]}

    other("me/preferences", "PATCH", {"theme": "light" if zh else "dark",
                                      "skin": "minimal" if width in (1440, 430) else "companion"})
    pid = next(p["id"] for p in other("state")["projects"] if p["domain"] == "work")

    def archive_task(name):
        task = other("tasks", "POST", {"title": name, "project_id": pid})["id"]
        return other(f"tasks/{task}", "DELETE")["trash_id"]

    long_task = ("验收清单与问题回顾—跨时区英文项目" if zh else "Release review ") + "CustomerSuccessInternationalABC1234567890XYZ"
    recover = "周一客户回访" if zh else "Monday client call"
    replace = "候补票咨询" if zh else "Check waitlist"
    duplicate = "重复的发票" if zh else "Duplicate invoice"
    incoming = "报销凭证核对" if zh else "Review receipts"
    habit = "晚上散步" if zh else "Evening walk"
    hid = other("habits", "POST", {"title": habit})["id"]
    old = other(f"habits/{hid}", "DELETE")["trash_id"]
    # The only row affected by a 7-day policy belongs to another cabin.
    with closing(sqlite3.connect(database)) as db, db:
        db.execute("UPDATE trash_items SET deleted_at=deleted_at-8*86400, purge_after=purge_after-8*86400 WHERE id=?", (old,))
    archive_task(recover)
    replaced = archive_task(replace)
    purge_id = archive_task(duplicate)
    archive_task(long_task)

    page = ctx.new_page()
    page.set_default_timeout(7500)
    errors = []
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    page.route("**/*", lambda r: r.continue_() if r.request.url.startswith(origin + "/") else r.abort())
    page.goto(origin + "/#work")
    panel = page.locator(".trash-modal-body")
    rows = panel.locator(".trash-item")
    search = panel.get_by_role("searchbox")
    empty = panel.get_by_role("button", name="清空垃圾站" if zh else "Empty trash")
    dialog = page.get_by_role("dialog").last
    cancel = dialog.get_by_role("button", name="取消" if zh else "Cancel", exact=True)
    purge = "彻底删除" if zh else "Delete forever"
    destroy = dialog.get_by_role("button", name=purge, exact=True)
    retention = panel.locator(".trash-ret-select button")

    def press(el):
        el.tap() if width < 500 else el.click()

    def open_trash():
        if width < 500:
            press(page.locator(".topbar-more-btn"))
            press(page.locator('[data-action="trash"]'))
        else:
            press(page.locator(".rail-utility-trash"))
        expect(panel).to_be_visible()

    def snap(label):
        dialog_box = dialog.bounding_box()
        assert dialog_box and dialog_box["x"] >= 0 and dialog_box["x"] + dialog_box["width"] <= width + 1
        assert dialog_box["y"] >= 0 and dialog_box["y"] + dialog_box["height"] <= page.viewport_size["height"] + 1
        if width < 500:
            for button in dialog.locator(".trash-item-actions button, .trash-review-actions button").all():
                box = button.bounding_box()
                assert box and min(box["height"], box["width"]) >= 40, box
        assert dialog.evaluate("""el => [el, ...el.querySelectorAll('.trash-list, .trash-item, .trash-item-title')]
            .every(item => item.scrollWidth <= item.clientWidth + 1)""")
        if out := os.getenv("ORBIT_ACCEPTANCE_DIR"):
            expect(page.locator(".toast")).to_be_hidden()
            Path(out).mkdir(exist_ok=True, parents=True)
            page.screenshot(path=Path(out) / f"{width}-{label}.png", animations="disabled")

    def review_days():
        press(retention)
        press(page.get_by_role("option", name="保留 7 天" if zh else "Keep 7 days"))
        expect(cancel).to_be_focused()
        expect(dialog).to_contain_text("7")
        expect(dialog).to_contain_text("全部舱室" if zh else "all cabins")
        expect(dialog).to_contain_text("1 项" if zh else "1 item")
        expect(dialog.locator(".trash-expiring li")).to_have_count(1)
        expect(dialog.locator(".trash-expiring li")).to_contain_text(habit)

    def review_clear():
        press(empty)
        expect(cancel).to_be_focused()
        expect(dialog).to_contain_text("工作舱" if zh else "Work")
        expect(dialog).to_contain_text("2")

    open_trash()
    expect(rows).to_have_count(5)
    expect(panel.get_by_role("tab").first).to_have_attribute("aria-selected", "true")
    snap("list")
    search.fill("missing-search")
    expect(panel).to_contain_text("未找到匹配的条目" if zh else "No matching items")
    expect(empty).to_be_hidden()
    press(dialog.locator(".modal-hd button"))
    expect(panel).to_be_hidden()

    # Never serve old results, a false empty state, or destructive actions after a failed read.
    page.route(base + "trash", lambda r: r.fulfill(status=503, json={"detail": "Unavailable"}), times=1)
    open_trash()
    retry = panel.get_by_role("button", name="重新加载" if zh else "Reload", exact=True)
    expect(retry).to_be_visible()
    expect(retention).to_be_disabled()
    expect(rows).to_have_count(0)
    expect(empty).to_be_hidden()
    snap("retry")
    press(retry)
    expect(rows).to_have_count(5)
    expect(search).to_have_value("")
    search.fill("CustomerSuccess")
    expect(rows).to_have_count(1)
    expect(empty).to_be_hidden()
    snap("search")
    single = rows.get_by_role("button", name=purge)
    press(single)
    expect(cancel).to_be_focused()
    expect(dialog).to_contain_text(long_task)
    snap("one")
    page.keyboard.press("Escape")
    expect(single).to_be_focused()
    assert titles() == {long_task, recover, replace, habit, duplicate}
    search.fill(duplicate)
    press(single)
    expect(dialog).to_contain_text(duplicate)
    with page.expect_response(base + f"trash/{purge_id}") as one:
        press(destroy)
    assert one.value.ok
    expect(rows.filter(has_text=duplicate)).to_have_count(0)
    assert titles() == {long_task, recover, replace, habit}
    search.fill(recover)
    with page.expect_response("**/api/trash/*/restore") as restored:
        press(rows.get_by_role("button", name="恢复" if zh else "Restore", exact=True))
    assert restored.value.ok
    expect(rows.filter(has_text=recover)).to_have_count(0)
    assert titles() == {long_task, replace, habit}
    press(panel.get_by_role("button", name="查看已恢复的内容" if zh else "View restored item"))
    expect(panel).to_be_hidden()
    drawer = page.locator(".work-task-drawer")
    expect(drawer.locator(".td-title")).to_have_value(recover)
    snap("restored")
    page.keyboard.press("Escape")
    expect(drawer).to_be_hidden()
    open_trash()
    expect(rows).to_have_count(3)
    search.fill("missing-search")
    press(panel.get_by_role("button", name="清除搜索" if zh else "Clear search"))
    expect(search).to_be_focused()
    press(panel.get_by_role("tab", name="工作舱" if zh else "Work"))
    expect(rows).to_have_count(2)
    review_days()
    snap("retention")
    press(cancel)
    expect(retention).to_contain_text("30")
    review_clear()
    snap("clear")
    press(cancel)
    assert titles() == {long_task, replace, habit}

    # Equal counts do not mean equal contents. Swap two items at the instant of confirmation.
    review_clear()

    def race(route):
        assert route.request.method == "DELETE"
        other(f"trash/{replaced}/restore", "POST")
        archive_task(incoming)
        route.continue_()

    clear_url = base + "trash?cabin=work"
    page.route(clear_url, race, times=1)
    with page.expect_response(clear_url) as stale:
        press(destroy)
    assert stale.value.status == 412, stale.value.status
    expect(panel).to_contain_text("内容已变化" if zh else "Trash has changed")
    expect(rows.filter(has_text=incoming)).to_have_count(1)
    assert titles() == {long_task, incoming, habit}
    snap("conflict")
    review_clear()
    with page.expect_response(clear_url) as accepted:
        press(destroy)
    assert accepted.value.ok and accepted.value.json()["removed"] == 2
    expect(rows).to_have_count(0)
    assert titles() == {habit}

    page.reload()
    open_trash()
    expect(rows).to_have_count(1)
    expect(rows).to_contain_text(habit)
    tasks = [t["title"][lang] for t in other("state")["tasks"]]
    assert tasks.count(recover) == tasks.count(replace) == 1
    review_days()
    with page.expect_response(base + "trash/settings") as saved:
        press(dialog.get_by_role("button", name="确认缩短" if zh else "Shorten retention"))
    assert saved.value.ok
    expect(retention).to_contain_text("7")
    expect(rows).to_have_count(0)
    latest = other("trash")
    assert latest["total"] == 0 and latest["retention_days"] == 7

    # Lose the response after a restore really committed. Re-read, never replay.
    press(dialog.locator(".modal-hd button"))
    lost = archive_task(recover + " 2")
    day = other("state")["today"]
    bid = other("schedule/blocks", "POST", {
        "title": "Calendar restore", "date": day, "start": "13:00", "end": "13:30",
    })["id"]
    other(f"schedule/blocks/{bid}", "DELETE")
    open_trash()
    expect(rows).to_have_count(2)
    attempts = []

    def lose_response(route):
        attempts.append(route.request.method)
        assert route.fetch().ok
        route.abort()

    page.route(base + f"trash/{lost}/restore", lose_response)
    restore_label = "恢复" if zh else "Restore"
    press(rows.filter(has_text=recover + " 2").get_by_role("button", name=restore_label, exact=True))
    expect(panel.get_by_role("alert")).to_contain_text("未收到操作结果" if zh else "No confirmation received")
    expect(rows).to_have_count(1)
    assert attempts == ["POST"] and titles() == {"Calendar restore"}
    assert sum(row["title"][lang] == recover + " 2" for row in other("state")["tasks"]) == 1
    snap("lost")
    press(rows.get_by_role("button", name=restore_label, exact=True))
    press(panel.get_by_role("button", name="查看已恢复的内容" if zh else "View restored item"))
    event = page.locator(f'.blk[data-block-id="{bid}"] .blk-title-button')
    expect(event).to_be_focused()
    expect(event).to_contain_text("Calendar restore")
    expect(event).to_be_in_viewport()
    assert not errors, errors
    print(width, lang, "retry, search, cancel, task, conflict, scoped cleanup, retention, lost receipt and calendar passed", flush=True)


if __name__ == "__main__":
    dist = Path(os.getenv("ORBIT_ACCEPTANCE_DIST", ROOT / "web/dist"))
    with tempfile.TemporaryDirectory(prefix="orbit-trash-") as folder, server(dist, Path(folder)) as origin, \
            sync_playwright() as pw, closing(pw.chromium.launch(channel="chrome", headless=True)) as browser:
        for width, height, lang in [(390, 844, "zh"), (1440, 900, "zh"), (430, 860, "en"), (1120, 860, "en")]:
            with closing(browser.new_context(
                viewport={"width": width, "height": height}, locale=lang, is_mobile=width < 500,
                has_touch=width < 500, reduced_motion="reduce", service_workers="block",
            )) as ctx, closing(browser.new_context()) as peer:
                verify(ctx, peer, origin, Path(folder) / "db" / "orbit.db", width, lang)
