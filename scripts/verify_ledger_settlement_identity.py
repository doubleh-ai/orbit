"""Check same-name settlement review and stale member removal in disposable Chrome sessions.

Run .venv/bin/python scripts/verify_ledger_settlement_identity.py [390,1440].
ORBIT_ACCEPTANCE_DIST selects a build. ORBIT_ACCEPTANCE_DIR enables screenshots.
"""
from contextlib import ExitStack, closing
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from urllib.parse import parse_qs, urlsplit

from playwright.sync_api import TimeoutError as PlaywrightTimeout, expect, sync_playwright

from verify_ledger_names import ONE, TWO, SIZES, TRIP, seed
from verify_workspace_sync import ROOT, server


def exercise(browser, origin, width):
    mobile = width < 500
    options = dict(viewport={"width": width, "height": SIZES[width]}, locale="zh-CN" if mobile else "en-US",
                   is_mobile=mobile, has_touch=mobile, service_workers="block", reduced_motion="reduce")
    folder = os.getenv("ORBIT_ACCEPTANCE_DIR")
    errors, writes, statuses = [], [], []
    with ExitStack() as stack:
        ctx, api, pid, _ = seed(stack, browser, origin, options, "River")

        def book():
            return next(b for b in api()["ledgers"] if b["project_id"] == pid)

        base = "ledgers/" + str(book()["id"])
        entries = origin + "/api/" + base + "/entries"
        people = base + "/participants"
        guest = api(people, display_name="Morgan", require_new=True)["member_key"]
        api(base + "/entries", title="Taxi", amount=38.25, currency="CNY", payer_key=TWO,
            beneficiaries=[ONE], split_mode="reimburse")
        initial = book()
        assert [(s["from_key"], s["to_key"], s["amount_base"]) for s in initial["settlements"]] == [(ONE, TWO, 38.25)]
        old_id = next(p["id"] for p in initial["participants"] if p["member_key"] == guest)
        headers = {"X-Orbit-CSRF": api("me")["csrf"]}

        def press(node, **kwargs):
            (node.tap if mobile else node.click)(**kwargs)

        def open_book(page):
            if page.url == "about:blank":
                page.goto(origin + "/#ledger")
            else:
                page.reload()
            press(page.locator(".ledger-book-toolbar .entity-pill", has_text=TRIP))
            expect(page.locator(".ledger-entry-link", has_text="Taxi")).to_have_count(1)

        def window():
            tab = stack.enter_context(closing(ctx.new_page()))
            tab.set_default_timeout(6500)
            tab.on("pageerror", lambda e: errors.append(str(e)))
            tab.route("**/*", lambda r: r.continue_() if r.request.url.startswith(origin + "/")
                      and not urlsplit(r.request.url).path.endswith("/radar") else r.abort())
            open_book(tab)
            return tab

        other = window()
        page = window()
        card = page.locator(".ledger-settle-card")
        dialog = page.get_by_role("dialog")
        review = dialog.locator(".ledger-settle-review")
        confirm = review.locator(".btn.primary")
        page.on("request", lambda r: writes.append(r.post_data_json)
                if r.method == "POST" and r.url == entries else None)
        page.on("response", lambda r: statuses.append(r.status)
                if r.request.method == "POST" and r.url == entries else None)

        def capture(label):
            if folder:
                Path(folder).mkdir(parents=True, exist_ok=True)
                page.screenshot(path=Path(folder) / f"{width}-settlement-{label}.png", animations="disabled")

        def check(label, passed):
            print(width, label, "PASS" if passed else "FAIL", flush=True)
            assert passed, label

        def preview(amount):
            expect(card).to_have_count(1)
            expect(card).to_contain_text(amount)
            press(card.locator("button"))
            expect(review).to_be_visible()
            expect(confirm).to_be_enabled()
            for node in (card, review):
                text = node.inner_text()
                assert text.count("River") >= 2 and text.index("@" + ONE) < text.index("@" + TWO), text
                assert amount in text and "CNY" in text
            check("review fits " + amount, review.evaluate("""root =>
                document.documentElement.scrollWidth <= innerWidth + 1 &&
                [root, ...root.querySelectorAll('button,strong,span')].every(el => {
                    const r = el.getBoundingClientRect();
                    return r.left >= -1 && r.right <= innerWidth + 1 &&
                           (!el.clientWidth || el.scrollWidth <= el.clientWidth + 1);
                })"""))

        def no_payments():
            return not any(e["entry_type"] == "settlement" for e in book()["entries"])

        def change_expense():
            form = other.locator("form.ledger-panel")
            form.locator(".ledger-form-grid input").first.fill("Coffee")
            form.locator("input[type=number]").first.fill("11.75")

            def group(label):
                return form.locator(".ledger-field").filter(has=other.get_by_text(label, exact=True)).locator(".ledger-chip")

            payers = group("付款人" if mobile else "Paid by")
            split = group("参与分摊成员" if mobile else "Split With")
            press(payers.filter(has_text="@" + TWO))
            for chip in split.all():
                if (chip.get_attribute("aria-pressed") == "true") != ("@" + ONE in chip.inner_text()):
                    press(chip)
            with other.expect_response(lambda r: r.request.method == "POST" and r.url == entries) as result:
                press(form.locator("button[type=submit]"))
            assert result.value.ok, result.value.status
            expect(other.locator(".ledger-entry-link", has_text="Coffee")).to_have_count(1)
            fresh = book()
            assert fresh["settlement_version"] != initial["settlement_version"]
            assert [(s["from_key"], s["to_key"], s["amount_base"]) for s in fresh["settlements"]] == [(ONE, TWO, 50)]
            return fresh["settlement_version"]

        def same_name_guests():
            extra = api("ledgers", kind="shared", name="Two guests")["id"]
            allowed = ctx.request.patch(f"{origin}/api/ledgers/{extra}", headers=headers,
                                        data={"share_enabled": True, "share_allow_write": True})
            assert allowed.ok
            token = allowed.json()["share_token"]
            with closing(browser.new_context()) as visitor:
                for amount in (18, 23):
                    assert visitor.request.post(f"{origin}/api/public/ledger/{token}/entries",
                                                data={"guest_name": "Sam", "amount": amount, "title": "Tea"}).ok
            page.reload()
            press(page.locator(".ledger-book-toolbar .entity-more"))
            press(dialog.locator(".entity-result", has_text="Two guests"))
            first_group = page.locator("form.ledger-panel .ledger-chip-row", has_text="Sam").first
            options = first_group.locator("button", has_text="Sam")
            expect(options).to_have_count(2)
            names = options.all_inner_texts()
            press(page.get_by_role("button", name="成员与共享" if mobile else "Members & Share", exact=True))
            rows = dialog.locator(".ledger-members .ledger-balance-row", has_text="Sam")
            expect(rows).to_have_count(2)
            check("guest names match member removal rows", len(set(names)) == 2 and rows.all_inner_texts() == names)
            public = dialog.locator(".ledger-share-preview")
            expect(public).to_contain_text("Sam (2)")
            check("share preview uses guest names", "riverhost" not in public.inner_text() and "@" not in public.inner_text())
            capture("namesakes")

        def stale_removal():
            press(page.get_by_role("button", name="成员与共享" if mobile else "Members & Share", exact=True))
            row = dialog.locator(".ledger-members .ledger-balance-row", has_text="Morgan")
            expect(row).to_have_count(1)
            url = origin + "/api/" + people + "/" + guest

            def replace_member(route):
                # Simulate a second owner tab replacing an unused guest in flight.
                assert parse_qs(urlsplit(route.request.url).query).get("participant_id") == [str(old_id)]
                assert other.request.delete(url, headers=headers).ok
                assert api(people, display_name="Morgan!", require_new=True)["member_key"] == guest
                route.continue_()

            page.route(url + "**", replace_member, times=1)
            with page.expect_response(lambda r: r.request.method == "DELETE" and r.url.startswith(url)) as result:
                press(row.locator(".icon-btn"))
            assert result.value.status == 409, result.value.status
            expect(row).to_contain_text("Morgan!")
            expect(dialog.locator(".ledger-members [role=alert]")).to_be_visible()
            person, = [p for p in book()["participants"] if p["member_key"] == guest]
            check("stale removal refreshed", person["id"] != old_id and person["display_name"] == "Morgan!")
            capture("removal")

        try:
            preview("38.25")
            capture("review")
            press(review.get_by_role("button", name="取消" if mobile else "Cancel", exact=True))
            expect(dialog).to_have_count(0)
            check("cancel without writing", not writes and no_payments())
            preview("38.25")
            version = change_expense()
            # A live refresh can invalidate the dialog just before the pointer lands.
            if confirm.is_visible() and confirm.is_enabled():
                try:
                    press(confirm, timeout=1600)
                except PlaywrightTimeout:
                    assert not confirm.is_visible() or confirm.is_disabled()
            expect(card).to_contain_text("50.00")
            blocked = not writes and (not confirm.is_visible() or confirm.is_disabled())
            check("stale review blocked " + ("on refresh" if blocked else "by 409"),
                  (blocked or statuses == [409]) and no_payments())
            if blocked and review.is_visible():
                expect(review.get_by_role("alert")).to_be_visible()
            capture("changed")
            if dialog.is_visible():
                press(dialog.locator(".modal-hd button").first)
            expect(dialog).to_have_count(0)
            preview("50.00")
            capture("current")
            with page.expect_response(lambda r: r.request.method == "POST" and r.url == entries) as result:
                press(confirm)
            assert result.value.ok, result.value.status
            expect(dialog).to_have_count(0)
            expect(card).to_have_count(0)
            check("one accepted transfer", statuses in ([201], [409, 201]) and len(writes) == len(statuses)
                  and writes[-1]["settlement_version"] == version and writes[-1]["settle_suggestion"])
            open_book(page)
            expect(page.locator(".ledger-kpi-value", has_text="已全部结清" if mobile else "All settled")).to_be_visible()
            expect(page.locator(".ledger-entry-row.is-settlement")).to_have_count(1)
            expect(card).to_have_count(0)
            settled = book()
            payment, = [e for e in settled["entries"] if e["entry_type"] == "settlement"]
            check("same-name parties and cents", all(p["payer_key"] == ONE and p["beneficiaries"] == [TWO]
                  and p["amount"] == 50 and p["currency"] == "CNY" for p in (writes[-1], payment)))
            check("no private label in stored title", payment["title"] == {"zh": "结清转账", "en": "Settlement"}
                  and not any(tag in writes[-1]["title"] for tag in ("River", ONE, TWO)))
            check("ledger and trip settled after reload", not settled["settlements"]
                  and all(p["net_base"] == 0 for p in settled["participants"])
                  and not any(api()["trip_expenses"][str(pid)]["balance_cny"].values()))
            capture("saved")
            stale_removal()
            same_name_guests()
            check("no client errors", not errors)
        except Exception:
            capture("error")
            raise


if __name__ == "__main__":
    dist = Path(os.getenv("ORBIT_ACCEPTANCE_DIST", ROOT / "web/dist"))
    with sync_playwright() as pw, closing(pw.chromium.launch(channel="chrome", headless=True)) as browser:
        for size in (sys.argv[1] if len(sys.argv) > 1 else "390,1440").split(","):
            with TemporaryDirectory() as tmp, server(dist, Path(tmp)) as origin:
                exercise(browser, origin, int(size))
