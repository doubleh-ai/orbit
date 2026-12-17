"""Distinguish duplicate names in a linked ledger and a trip, using disposable Chrome accounts.

After a local build run scripts/verify_ledger_names.py [390,430,1120,1440].
ORBIT_ACCEPTANCE_DIST chooses a build; ORBIT_ACCEPTANCE_DIR enables screenshots.
"""
from contextlib import ExitStack, closing
import os
from pathlib import Path
import secrets
import sys
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit

from playwright.sync_api import expect, sync_playwright

from verify_workspace_sync import ROOT, server


SIZES = {390: 844, 430: 860, 1120: 860, 1440: 900}
HOST = "riverhost"
# A single final letter disambiguates the two accounts.
ONE, TWO = ("river_travel_account_partner_00" + c for c in "ab")
TRIP = "River test"


def seed(stack, browser, origin, options, name):
    clients = {}
    for username in (HOST, ONE, TWO):
        ctx = stack.enter_context(closing(browser.new_context(**options)))
        login = ctx.request.post(origin + "/api/auth/register", data={
            "username": username, "display_name": "June" if username == HOST else name,
            "password": secrets.token_urlsafe(24), "locale": options["locale"].split("-")[0],
        })
        assert login.ok, login.status
        clients[username] = ctx, {"X-Orbit-CSRF": login.json()["csrf"]}

    def api(path="state", actor=HOST, **data):
        ctx, headers = clients[actor]
        res = ctx.request.fetch(origin + "/api/" + path, method="POST" if data else "GET",
                                headers=headers, data=data or None)
        assert res.ok, (path, res.status)
        return res.json()

    today = api()["today"]
    pid = api("projects", domain="trip", name=TRIP, start_date=today, end_date=today)["id"]
    # The standard UI rejects an ambiguous new guest. A real namesake can still join afterwards.
    guest = api(f"trips/{pid}/companions", display_name=name, handle="outside", require_new=True)["companion"]["username"]
    for peer in (ONE, TWO):
        api("connections/requests", username=peer)
        invite, = api(actor=peer)["connections"]["incoming_requests"]
        api(f"connections/requests/{invite['id']}/decide", actor=peer, action="accept")
        friend = next(f for f in api()["connections"]["friends"] if f["username"] == peer)
        api(f"projects/{pid}/members", username=peer, friendship_id=friend["friendship_id"], role="editor")
    return clients[HOST][0], api, pid, guest


def exercise(browser, origin, width):
    mobile = width < 500
    name = "River" if width in (390, 1440) else "RiverAlexanderRepeatedLongNameWithoutGap"
    options = dict(viewport={"width": width, "height": SIZES[width]}, locale="zh-CN" if mobile else "en-US",
                   service_workers="block", reduced_motion="reduce", is_mobile=mobile, has_touch=mobile)
    errors = []
    folder = os.getenv("ORBIT_ACCEPTANCE_DIR")
    with ExitStack() as stack:
        ctx, api, pid, guest = seed(stack, browser, origin, options, name)
        tags = {ONE: "@" + ONE, TWO: "@" + TWO, guest: "仅分账" if mobile else "Split only", HOST: "June"}

        def book(state):
            return next(b for b in state["ledgers"] if b["project_id"] == pid)

        state = api()
        linked = book(state)
        assert {m["member_key"] for m in linked["participants"] if m["display_name"] == name} == {ONE, TWO, guest}
        ledger_order = [m["member_key"] for m in linked["participants"]]
        trip_order = [m["username"] for m in next(p for p in state["projects"] if p["id"] == pid)["travelers"]]
        assert set(ledger_order) == set(trip_order) == set(tags)
        page = ctx.new_page()
        page.set_default_timeout(5000)
        page.on("pageerror", lambda e: errors.append(type(e).__name__))
        page.route("**/*", lambda r: r.continue_() if r.request.url.startswith(origin + "/")
                   and not urlsplit(r.request.url).path.endswith("/radar") else r.abort())
        writes = []
        entries = origin + f"/api/ledgers/{linked['id']}/entries"
        page.on("request", lambda r: writes.append(r.post_data_json)
                if r.method == "POST" and r.url == entries else None)

        def check(label, ok):
            print(width, label, "PASS" if ok else "FAIL", flush=True)
            if not ok:
                errors.append(label)

        def center(node):
            node.evaluate("el=>el.scrollIntoView({block:'center',behavior:'instant'})")

        def capture(label, node=None):
            if node is not None:
                center(node)
            if folder:
                Path(folder).mkdir(parents=True, exist_ok=True)
                if mobile:
                    page.wait_for_timeout(250)  # Let Chrome's temporary tap highlight disappear.
                page.screenshot(path=Path(folder) / f"{width}-{label}.png", animations="disabled")
            if page.evaluate("document.documentElement.scrollWidth > innerWidth + 1"):
                errors.append(label + " page overflow")

        def press(node):
            if mobile:
                node.tap()
            else:
                node.click()

        def fits(label, nodes):
            bad = nodes.evaluate_all("""nodes => nodes.flatMap(el => [el, ...el.querySelectorAll('span,strong,button')])
                .filter(el => {
                  const r = el.getBoundingClientRect(), css = getComputedStyle(el);
                  return r.width > 0 && (r.left < -1 || r.right > innerWidth + 1 ||
                    (el.clientWidth && el.scrollWidth > el.clientWidth + 1) ||
                    (el.clientHeight && el.scrollHeight > el.clientHeight + 2 && css.overflowY === 'hidden'));
                }).map(e=>[e.className||e.tagName,e.clientWidth,e.scrollWidth])""")
            if bad:
                print(width, label, bad[:6])
            check(label + " fit", not bad)

        def exposed(nodes):
            return nodes.evaluate_all("""nodes => nodes.length > 0 && nodes.every(el => {
                const r = el.getBoundingClientRect();
                return r.top >= 0 && r.bottom <= innerHeight && [r.top + 4, r.bottom - 4].every(y =>
                     el.contains(document.elementFromPoint(r.x + r.width / 2, y)));
            })""")

        def labels(label, nodes, order):
            expect(nodes).to_have_count(len(order))
            values = [" ".join(txt.split()) for txt in nodes.all_inner_texts()]
            ok = all(sum(tags[key] in text and (key == HOST or name in text)
                         for text in values) == 1 for key in order)
            check(label + " distinct", ok)
            fits(label, nodes)
            if ok:
                return {k: nodes.filter(has_text=tags[k]) for k in order}
            print(width, label, values)
            # Record all failures on the old build. Ambiguous positional choices never pass.
            return {k: nodes.nth(i) for i, k in enumerate(order)}

        def check_transfer(label, nodes, amount_one, amount_two):
            expect(nodes).to_have_count(2)
            values = nodes.all_inner_texts()
            check(label, all(any("→" in text and tags[key] in text.split("→")[0] and tags[guest] in text.split("→")[-1]
                                 and f"{amount}.00" in text for text in values)
                             for key, amount in ((ONE, amount_one), (TWO, amount_two))))
            fits(label, nodes)

        def save(button, title, key, people, amount, count):
            with page.expect_response(lambda r: r.request.method == "POST" and r.url == entries) as event:
                press(button)
            assert event.value.ok, event.value.status
            expect(page.locator(".ledger-entry-link", has_text=title)).to_have_count(1)
            fresh = api()
            entry, = [e for e in book(fresh)["entries"] if e["title"]["zh"] == title]
            row, = [e for e in fresh["trip_expenses"][str(pid)]["items"] if e["entry_id"] == entry["id"]]
            check(title + " stored keys", len(writes) == count and all(x["payer_key"] == key
                  and sorted(x["beneficiaries"]) == sorted(people) for x in (writes[-1], entry))
                  and row["payer"] == key and sorted(row["beneficiaries"]) == sorted(people)
                  and entry["amount"] == amount and set(entry["owed"]) == set(people))
            return fresh

        try:
            page.goto(origin + "/#ledger")
            press(page.locator(".ledger-book-toolbar .entity-pill", has_text=TRIP))
            form = page.locator("form.ledger-panel")
            form.locator(".ledger-form-grid input").first.fill("Dinner")
            form.locator("input[type=number]").first.fill("120")

            def group(text):
                return form.locator(".ledger-field").filter(has=page.get_by_text(text, exact=True)).locator(".ledger-chip")

            payers = group("付款人" if mobile else "Paid by")
            split = group("参与分摊成员" if mobile else "Split With")
            payer = labels("ledger payer", payers, ledger_order)
            people = labels("ledger split", split, ledger_order)
            press(payer[guest])
            press(people[HOST])
            press(people[guest])
            check("ledger pressed", payer[guest].get_attribute("aria-pressed") == "true"
                  and all(people[k].get_attribute("aria-pressed") == ("true" if k in (ONE, TWO) else "false")
                          for k in ledger_order))
            capture("ledger", payers.last)
            press(form.get_by_role("button", name="按份数" if mobile else "Shares", exact=True))
            weighted = labels("weighted split", form.locator(".ledger-split-row"), [ONE, TWO])
            weighted[TWO].locator("input").fill("3")
            capture("weighted", split.last)
            fresh = save(form.locator("button[type=submit]"), "Dinner", guest, [ONE, TWO], 120, 1)
            assert {p["member_key"]: p["net_base"] for p in book(fresh)["participants"]} == {
                ONE: -30, TWO: -90, HOST: 0, guest: 120}
            row = page.locator(".ledger-entry-row", has_text="Dinner")
            check("ledger entry payer", tags[guest] in row.inner_text())
            fits("ledger entry", row)
            labels("balances", page.locator(".ledger-balance-name"), ledger_order)
            cards = page.locator(".ledger-settle-card")
            check_transfer("settlement parties", cards, 30, 90)
            capture("settle", cards.first)
            press(page.locator(".ledger-entry-link", has_text="Dinner"))
            detail = page.locator(".ledger-detail")
            expect(detail).to_contain_text("Dinner")
            check("detail labels", all(tags[k] in detail.inner_text() for k in (ONE, TWO, guest)))
            fits("detail", detail)
            capture("detail")
            press(page.get_by_role("dialog").locator(".modal-hd button").first)
            press(page.locator('button[data-cabin="trips"]:visible'))
            expect(page.locator(".trips-stage")).to_be_visible()
            if page.locator(".trips-stage").get_attribute("data-subtab") != "ledger":
                press(page.get_by_role("tab", name="同行账本" if mobile else "Split & FX", exact=True))
            quick = page.locator(".expense-form")
            quick.locator("input").first.fill("Tickets")
            quick.locator("input[type=number]").first.fill("18")
            press(quick.get_by_role("button", name="币种" if mobile else "Currency", exact=True))
            press(page.get_by_role("option", name="CNY", exact=True))
            button = quick.get_by_role("button", name="付款人" if mobile else "Payer", exact=True)
            center(button)
            press(button)
            choices = labels("trip payer", page.get_by_role("option"), trip_order)
            check("payer menu unobscured", exposed(page.get_by_role("option")))
            capture("trip-payer")
            press(choices[TWO])
            check("selected payer", tags[TWO] in button.inner_text())
            fits("selected payer", button)
            button_height = button.bounding_box()["height"]
            check(f"selected payer height {button_height:.1f}px", 0 < button_height <= 96)
            check("selected payer unobscured", exposed(button))
            advanced = page.locator(".trip-expense-advanced")
            press(advanced.locator("summary"))
            shares = labels("trip split", advanced.locator("button.chip"), trip_order)
            press(shares[ONE])
            check("split summary", tags[ONE] in advanced.locator("summary").inner_text())
            capture("trip-split", advanced.locator("summary"))
            fresh = save(quick.locator("button.primary"), "Tickets", TWO, [ONE], 18, 2)
            assert fresh["trip_expenses"][str(pid)]["balance_cny"] == {ONE: -48, TWO: -72, HOST: 0, guest: 120}
            summary = page.locator(".trip-expense-summary")
            labels("trip balances", summary.locator(".trip-expense-person > strong"), trip_order)
            check_transfer("trip settlements", summary.locator(".trip-expense-settle li"), 48, 72)
            capture("trip-balances", summary)
            rows = page.locator(".trip-expense-row")
            check("trip entry payer", all(tags[k] in rows.filter(has_text=title).inner_text()
                                         for k, title in ((guest, "Dinner"), (TWO, "Tickets"))))
            fits("trip entry", rows)
            capture("trip-entry", rows.first)
            preview = api(f"trips/{pid}/expense-summary-share")["preview"]
            check("no private labels in share", all(key not in str(preview) for key in (ONE, TWO, guest)))
            assert len(writes) == 2
        except Exception:
            capture("error")
            raise
        finally:
            page.close()
    return errors


if __name__ == "__main__":
    dist = Path(os.getenv("ORBIT_ACCEPTANCE_DIST", ROOT / "web/dist"))
    results = {}
    with sync_playwright() as pw, closing(pw.chromium.launch(channel="chrome", headless=True)) as chrome:
        for size in (sys.argv[1] if len(sys.argv) > 1 else "390,1440,430,1120").split(","):
            with TemporaryDirectory() as tmp, server(dist, Path(tmp)) as url:
                results[size] = exercise(chrome, url, int(size))
    assert not any(results.values()), results
