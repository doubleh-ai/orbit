"""Open-ledger edit, itemization and refund races, using two isolated demo members."""

from contextlib import closing
import os
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory

from playwright.sync_api import expect, sync_playwright

from verify_history_sync import register
from verify_workspace_sync import ROOT, server


def verify(browser, origin, database, width, height):
    mobile = width < 500
    errors = []
    with closing(browser.new_context(viewport={"width": width, "height": height}, is_mobile=mobile,
                 has_touch=mobile, reduced_motion="reduce", service_workers="block")) as reader, closing(
            browser.new_context()) as owner:
        reader.route("**/*", lambda r: r.continue_() if r.request.url.startswith(origin + "/") else r.abort())
        guest = f"author{width}"
        own = register(owner, origin, f"owner{width}", "en")
        client = register(reader, origin, guest, "zh" if mobile else "en")
        client("me/preferences", "PATCH", theme="light" if mobile else "dark")
        uid = client("state")["user"]["id"]
        name = "旅行票据" if mobile else "Travel receipts"
        lid = own("ledgers", "POST", kind="shared", name=name)["id"]
        with closing(sqlite3.connect(database)) as db, db:
            db.execute("INSERT INTO ledger_participants(ledger_id,user_id,member_key,display_name,role,is_virtual,created_at) "
                       "VALUES(?,?,?,?,'editor',0,1)", (lid, uid, guest, guest))
        base = f"ledgers/{lid}/entries"
        title = "火车票" if mobile else "Rail pass"
        eid = client(base, "POST", title=title, amount=120, payer_key=guest)["id"]
        path = f"{base}/{eid}"
        page = reader.new_page()
        page.set_default_timeout(6500)
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.on("request", lambda r: errors.append(f"unexpected {r.method} {r.url}")
                if r.url.startswith(f"{origin}/api/{base}") and r.method != "GET" else None)
        page.goto(origin + "/#ledger")

        def press(button):
            button.tap() if mobile else button.click()

        press(page.locator(".ledger-book-toolbar .entity-pill").filter(has_text=name))
        row = page.locator(".ledger-entry-row").filter(has_text=title)
        detail = page.locator(".ledger-detail")
        editor = detail.locator(".entry-editor")
        refund = page.locator("form").filter(has=page.locator(".ledger-refund-order"))
        amount = refund.locator("input")
        readonly = page.locator(".ledger-view-only")

        def capture(scene, check, panel=detail):
            if folder := os.getenv("ORBIT_ACCEPTANCE_DIR"):
                Path(folder).mkdir(parents=True, exist_ok=True)
                page.screenshot(path=Path(folder) / f"{width}-{scene}.png", animations="disabled")
            if panel.count() and not panel.evaluate("el => el.scrollWidth <= el.clientWidth + 1"):
                errors.append(scene + ": horizontal overflow")
            print(width, scene, "PASS" if check else "FAIL", flush=True)
            if not check:
                errors.append(scene)

        def role(value):
            # A foreground refresh after a synthetic, atomic membership change.
            with closing(sqlite3.connect(database)) as db, db:
                assert db.execute("UPDATE ledger_participants SET role=? WHERE ledger_id=? AND user_id=?",
                                  (value, lid, uid)).rowcount == 1
            page.evaluate("""() => {
                window.dispatchEvent(new Event("pagehide"));
                window.dispatchEvent(new Event("pageshow"));
            }""")
            expect(readonly).to_have_count(1 if value == "viewer" else 0)
            expect(detail.locator("p[role=status]")).to_have_count(0)

        def open_detail():
            press(row.locator(".ledger-entry-link"))
            expect(detail.locator(".entry-actions")).to_be_visible()

        def close():
            if page.locator(".modal-hd button").count():
                press(page.locator(".modal-hd button").first)
                expect(page.locator(".modal-hd")).to_have_count(0)

        def change(value):
            own(path, "PATCH", base_version=own(path)["version"], amount=value)
            expect(row.locator(".ledger-entry-native")).to_contain_text(str(value), timeout=9000)

        def edit(items=False):
            open_detail()
            press(detail.locator(".entry-actions .primary"))
            if items:
                press(editor.locator(".entry-itemize"))
                press(editor.locator(".item-add"))
                editor.locator(".item-name").fill("Dinner")
                editor.locator("input[inputmode=decimal]").fill("23")
            else:
                editor.locator("input[maxlength='100']").fill("Draft")
            expect(detail.locator("[type=submit]")).to_be_enabled()

        for items in (False, True):
            edit(items)
            role("viewer")
            capture(("items" if items else "edit") + "-readonly", not detail.locator(
                ".entry-editor,.entry-actions,.history-refund,[type=submit]").count())
            close()
            role("editor")
        for items, value in ((False, 128), (True, 135)):
            edit(items)
            change(value)
            expect(detail.locator(".entry-sync")).to_contain_text(f"{value}.00")
            expect(editor.locator("input").first).to_have_value("Dinner" if items else "Draft")
            capture(("items" if items else "edit") + "-conflict",
                    editor.locator("input").first.is_disabled() and detail.locator("[type=submit]").is_disabled()
                    and (not items or f"{value}.00" in detail.locator(".entry-summary").inner_text()))
            press(detail.locator(".entry-sync button"))
            expect(detail.locator(".entry-summary")).to_contain_text(f"{value}.00")
            close()

        open_detail()
        press(detail.locator(".history-refund"))
        amount.fill("20")
        # An unrelated purchase can change the surrounding book without
        # invalidating the purchase being refunded or dropping the amount.
        detail_url = origin + "/api/" + path
        own(base, "POST", title="Coffee", amount=6)
        expect(page.locator(".ledger-entry-row").filter(has_text="Coffee")).to_be_visible(timeout=9000)
        expect(amount).to_have_value("20")
        capture("refund-unrelated", refund.locator("[type=submit]").is_enabled(), refund)
        change(99)
        expect(refund.locator("[role=status]")).to_have_count(0)
        current = "99.00" in refund.inner_text() and not refund.locator("[type=submit]").count()
        capture("refund-changed", current, refund)
        if current:
            press(refund.locator("button.primary"))
            expect(amount).to_have_value("")
        amount.fill("25")
        # Simulate an old response arriving after another member refunds.
        held = []
        previous = client(path)
        if current:
            page.route(detail_url, lambda route: held.append(route), times=1)
            with page.expect_request(detail_url, timeout=9000):
                own(base, "POST", title="Lunch", amount=8)
            expect(refund.locator("[role=status]")).to_be_visible()
            expect(refund.locator("[type=submit]")).to_have_count(0)
        own(path + "/refund", "POST", amount=15, refunded=0, base_version=own(path)["version"])
        expect(row.locator(".ledger-entry-meta").filter(has_text="15.00")).to_have_count(1, timeout=9000)
        expect(refund.locator("[role=status]")).to_have_count(0)
        if current:
            expect(refund).to_contain_text("84.00")
            held[0].fulfill(json=previous)
            expect(refund).to_contain_text("84.00")
        capture("refund-partial", "84.00" in refund.inner_text() and not refund.locator("[type=submit]").count(), refund)
        role("viewer")
        expect(refund).to_have_count(0)
        role("editor")
        capture("refund-not-resurrected", not refund.count(), refund)
        close()
        press(row.filter(has=page.locator(".ledger-entry-meta").filter(has_text="15.00")).locator(".ledger-entry-link"))
        press(detail.locator(".history-refund"))
        amount.fill("10")
        own(f"ledgers/{lid}/participants/{guest}", "DELETE")
        expect(page.locator(".ledger-reselect")).to_be_visible(timeout=9000)
        capture("revoked", not refund.count() and title not in page.locator("body").inner_text(), refund)
        assert own(path)["refunded"] == 15
        assert reader.request.get(origin + "/api/" + path).status == 404
    return errors


if __name__ == "__main__":
    dist = Path(os.getenv("ORBIT_ACCEPTANCE_DIST", ROOT / "web/dist"))
    with TemporaryDirectory() as tmp, server(dist, Path(tmp)) as origin, sync_playwright() as pw, closing(
            pw.chromium.launch(channel="chrome", headless=True)) as browser:
        results = [verify(browser, origin, Path(tmp) / "db/orbit.db", *s) for s in ((1440, 900), (390, 844))]
        assert not any(results), results
