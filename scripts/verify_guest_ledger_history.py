"""Check the guest 200-entry window and debt links against synthetic data only."""
import os
import secrets
import sqlite3
from contextlib import closing
from pathlib import Path
from traceback import extract_tb
from unittest.mock import patch
from urllib.parse import urlsplit

from playwright.sync_api import expect, sync_playwright

from ui_viewport_gate import _launch_browser, _start_ephemeral_orbit, _stop_ephemeral_orbit


def seed(browser, origin, db):
    with closing(browser.new_context()) as owner:
        account = "trip" + secrets.token_hex(4)
        auth = owner.request.post(origin + "/api/auth/register", data={
            "username": account, "display_name": "River", "password": secrets.token_urlsafe(24),
            "timezone": "Asia/Shanghai", "locale": "zh",
        })
        assert auth.ok

        def call(path, data, method="POST"):
            result = owner.request.fetch(origin + "/api/ledgers" + path, method=method,
                                         headers={"X-Orbit-CSRF": auth.json()["csrf"]}, data=data)
            assert result.ok, result.status
            return result.json()

        token = {}
        for kind, title in [("shared", "京都晚秋 · Kyoto"), ("debt", "相机 · Camera")]:
            lid = call("", {"name": title, "kind": kind, "monthly_budget": 19023})["id"]
            base = f"/{lid}"
            who = call(base + "/participants", {"display_name": "Sky"})["member_key"]
            if kind == "debt":
                for entry, amount, payer, recipient in (("expense", 123, account, who), ("settlement", 28, who, account)):
                    call(base + "/entries", {"title": "相机 · Camera", "entry_type": entry, "payer_key": payer,
                                             "beneficiaries": [recipient], "split_mode": "reimburse", "amount": amount})
            else:
                ticket = call(base + "/entries", {"title": "Private title", "payer_key": account, "amount": 50,
                                                 "spent_date": "2019-01-01", "note": "Private note"})
                call(base + "/entries/" + str(ticket["id"]) + "/refund", {"amount": 23})
                with db:
                    db.executemany(
                        "INSERT INTO ledger_entries(ledger_id,payer_key,amount,amount_base,title_zh,title_en,"
                        "spent_date,created_at) VALUES(?,?,1,1,'车票','Ticket','2020-01-01',?)",
                        [(lid, account, n) for n in range(199)])
                    db.executemany(
                        "INSERT INTO ledger_entries(ledger_id,payer_key,amount,amount_base,title_zh,title_en,"
                        "spent_date,created_at,stage) VALUES(?,?,42,42,'私人','Private','2099-01-01',?,'estimate')",
                        [(lid, account, n) for n in range(10)])
            token[kind] = call(base, {"share_enabled": True}, "PATCH")["share_token"]
        for width in [390, 430, 1120, 1440]:
            lid = call("", {"name": "Guest entries", "kind": "shared"})["id"]
            token[width] = call(f"/{lid}", {"share_enabled": True, "share_allow_write": True}, "PATCH")["share_token"]
    return account, token


def check(browser, origin, account, token, width, height, lang, theme):
    with closing(browser.new_context(viewport={"width": width, "height": height}, is_mobile=width < 500,
                                     has_touch=width < 500, service_workers="block", locale=lang)) as ctx:
        def local(route):
            if not route.request.url.startswith(origin + "/"):
                return route.abort()
            path = urlsplit(route.request.url).path
            if (dist := os.getenv("ORBIT_ACCEPTANCE_DIST")) and (path == "/" or path.startswith("/assets/")):
                asset = (Path(dist) / (path.lstrip("/") or "index.html")).resolve()
                assert asset.is_relative_to(Path(dist).resolve())
                return route.fulfill(path=asset)
            route.continue_()

        ctx.route("**/*", local)
        ctx.add_init_script(f"localStorage.setItem('orbit.theme', '{theme}')")
        ctx.set_default_timeout(7000)
        page = ctx.new_page()
        errors = []
        page.on("pageerror", lambda exc: errors.append(type(exc).__name__))
        for kind, count in (("shared", 200), ("debt", 2)):
            key = token[kind]
            with page.expect_response(origin + "/api/public/ledger/" + key) as view:
                page.goto(origin + "/?ledger=" + key)
            assert view.value.ok
            assert all(s not in view.value.text() for s in (account, "monthly_budget", "Private", "owner_id", "user_id"))
            expect(page.locator(".ledger-entry-row")).to_have_count(count)
            expect(page.locator(".guest-ledger-page form")).to_have_count(0)
            if kind == "shared":
                summary = page.locator(".guest-ledger-balances summary")
                expect(summary).to_have_text("成员净额" if lang == "zh" else "Member balances")
                balances = page.locator(".guest-ledger-balances .ledger-balance-list")
                expect(balances).to_contain_text("+113.00 CNY")
                expect(balances).to_contain_text("-113.00 CNY")
                bounds = balances.bounding_box()
                assert bounds and bounds["y"] + bounds["height"] <= height
                if width < 500:
                    summary.tap()
                else:
                    summary.click()
                expect(balances).to_be_hidden()
                summary.press("Enter")
                expect(balances).to_be_visible()
                expect(page.locator(".guest-ledger-head")).to_contain_text("CNY 226")
                expect(page.locator(".guest-ledger-shell > p")).to_contain_text("200")
                expect(page.locator(".ledger-entry-title").first).to_have_text("退款" if lang == "zh" else "Refund")
            else:
                expect(page.locator(".debt-total-grid")).to_contain_text("CNY 95.00")
                expect(page.locator(".ledger-balance-row")).to_contain_text("Sky")
                expect(page.locator(".ledger-balance-row")).to_contain_text("River")
                expect(page.locator(".ledger-entry-row").first).to_contain_text("Sky")
            title_box = page.locator(".guest-ledger-head h1").bounding_box()
            assert title_box and title_box["width"] >= 80
            for selector in [".ledger-entry-row", ".ledger-entry-amt", ".ledger-balance-row"]:
                box = page.locator(selector).first.bounding_box()
                assert box and box["x"] >= 0 and box["width"] + box["x"] <= width + 1
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
            if folder := os.getenv("ORBIT_ACCEPTANCE_DIR"):
                Path(folder).mkdir(parents=True, exist_ok=True)
                page.screenshot(path=Path(folder) / f"{width}-guest-{kind}.png", animations="disabled")
        # The second actual expense belongs to the same guest. A name containing
        # spaces and capitals cannot double as the internal membership key.
        page.goto(origin + "/?ledger=" + token[width])
        rows = page.locator(".ledger-balance-row")
        inputs = page.locator("form input")
        inputs.first.fill("A Visitor")
        for index in (1, 2, 3):
            if index == 3:
                inputs.first.fill("Another Visitor")
            inputs.nth(1).fill(f"Taxi {index}")
            inputs.nth(2).fill("30")
            page.locator("form button[type=submit]").click()
            expect(page.locator(".ledger-entry-row")).to_have_count(index)
            expect(rows).to_have_count(2 if index < 3 else 3)
            if index == 2:
                expect(rows.last).to_contain_text("+30.00 CNY")
        # A second visitor types the same name. Lose the response after commit,
        # then use the tab's recovered receipt for another purchase. A masked
        # title or numbered public alias must not break the binding.
        api = origin + "/api/public/ledger/" + token[width]
        other = ctx.new_page()
        other.on("pageerror", lambda exc: errors.append(type(exc).__name__))
        other.goto(origin + "/?ledger=" + token[width])
        form = other.locator("form")
        fields = form.locator("input")
        fields.first.fill("A Visitor")

        def lost(route):
            response = route.fetch()
            assert response.status == 201
            route.abort("failed")

        other.route(api + "/entries", lost, times=1)
        for n in (4, 5):
            fields.nth(1).fill(f"Taxi {n} @{account}")
            fields.nth(2).fill("31")
            with other.expect_response(api) as fresh:
                form.locator("button[type=submit]").click()
            assert fresh.value.ok and account not in fresh.value.text()
            snapshot = fresh.value.json()
            expect(fields.nth(1)).to_have_value("")
            expect(other.locator(".ledger-entry-row")).to_have_count(n)
            expect(other.locator(".ledger-balance-row")).to_have_count(4)
            entries = snapshot["entries"]
            assert entries[0]["payer_key"] != entries[-1]["payer_key"]
            assert entries[0]["payer_name"] != entries[-1]["payer_name"]
            if n == 4:
                assert snapshot["confirmed_payer_key"] == entries[0]["payer_key"]
            else:
                assert entries[0]["payer_key"] == entries[1]["payer_key"]
        assert account not in other.locator(".guest-ledger-shell").inner_text()
        other.close()
        print(width, "PASS same-name visitor recovered redacted receipt, 2 entries each with independent payers", flush=True)
        assert not errors
        print(width, lang, theme, "200 actual rows, limited refund, complete total read-only debt and repeated guest entries OK", flush=True)


def main():
    env = {k: os.environ[k] for k in ("HOME", "PATH", "LANG", "TMPDIR") if k in os.environ}
    with patch.dict(os.environ, dict(env, ORBIT_HEARTBEAT_SEC="0"), clear=True):
        origin, proc, tmp = _start_ephemeral_orbit()
    try:
        with sync_playwright() as pw, closing(_launch_browser(pw)) as browser:
            with closing(sqlite3.connect(Path(tmp.name) / "orbit.db")) as db:
                account, token = seed(browser, origin, db)
            for vp in [(390, 844, "zh", "light"), (430, 860, "en", "dark"),
                       (1120, 860, "zh", "dark"), (1440, 900, "en", "light")]:
                try:
                    check(browser, origin, account, token, *vp)
                except Exception as exc:
                    lines = [f.lineno for f in extract_tb(exc.__traceback__) if f.filename == __file__]
                    raise RuntimeError(f"{vp}: {type(exc).__name__} at {lines}") from None
    finally:
        _stop_ephemeral_orbit(proc, tmp)


if __name__ == "__main__":
    main()
