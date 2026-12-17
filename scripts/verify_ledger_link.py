"""Check a private ledger's guest link lifecycle in two isolated Chrome sessions."""
from contextlib import closing
import os
from pathlib import Path
import secrets
from traceback import extract_tb
from unittest.mock import patch
from urllib.parse import urlsplit

from playwright.sync_api import expect, sync_playwright

from ui_viewport_gate import _launch_browser, _start_ephemeral_orbit, _stop_ephemeral_orbit


def verify(browser, base, width, height):
    settings = dict(viewport={"width": width, "height": height}, is_mobile=width < 500, has_touch=width < 500,
                    service_workers="block", reduced_motion="reduce", locale="zh-CN")
    with closing(browser.new_context(**settings)) as owner, closing(browser.new_context(**settings)) as guest:
        errors = []

        def local(route):
            if not route.request.url.startswith(base + "/"):
                return route.abort()
            path = urlsplit(route.request.url).path
            if (dist := os.getenv("ORBIT_ACCEPTANCE_DIST")) and (path == "/" or path.startswith("/assets/")):
                asset = (Path(dist) / (path.lstrip("/") or "index.html")).resolve()
                assert asset.is_relative_to(Path(dist).resolve())
                return route.fulfill(path=asset)
            route.continue_()

        for ctx in (owner, guest):
            ctx.set_default_timeout(6000)
            ctx.route("**/*", local)
            ctx.add_init_script("""
                Object.defineProperty(navigator, 'clipboard', {value: {
                  writeText: async () => { throw new DOMException('Denied', 'NotAllowedError'); }
                }});
                document.execCommand = () => false;
            """)
        auth = owner.request.post(base + "/api/auth/register", data={
            "username": f"linkowner{width}", "display_name": "共享测试",
            "password": secrets.token_urlsafe(24), "timezone": "Asia/Shanghai", "locale": "zh",
        })
        assert auth.ok
        name = "周末聚餐"
        created = owner.request.post(base + "/api/ledgers", headers={"X-Orbit-CSRF": auth.json()["csrf"]},
                                     data={"name": name, "kind": "shared"})
        assert created.status == 201
        book_id = created.json()["id"]
        code = secrets.token_hex(4)
        headers = {"X-Ledger-Passcode": code}
        entry = {"guest_name": "访客", "title": "午餐", "amount": 45, "currency": "CNY"}

        page = owner.new_page()
        visitor = guest.new_page()
        for tab in (page, visitor):
            tab.on("pageerror", lambda exc: errors.append(type(exc).__name__))
        page.goto(base + "/#ledger")
        page.locator(".ledger-book-toolbar .entity-pill").filter(has_text=name).click()
        page.get_by_role("button", name="成员与共享", exact=True).click()
        dialog = page.get_by_role("dialog")
        expect(dialog).to_contain_text(name)
        enable = dialog.get_by_role("switch", name="开启链接访问", exact=True)
        write = dialog.get_by_role("switch", name="允许访客直接记账", exact=True)
        copy = dialog.get_by_role("button", name="复制协作链接", exact=True)
        fallback = dialog.locator("input[readonly]")

        def capture(label):
            bounds = dialog.bounding_box()
            assert bounds and bounds["x"] >= 0 and bounds["x"] + bounds["width"] <= width + 1
            assert dialog.evaluate("el => el.scrollWidth <= el.clientWidth + 1")
            if folder := os.environ.get("ORBIT_ACCEPTANCE_DIR"):
                expect(fallback).to_have_count(0)
                expect(dialog.locator("input[type=password]")).to_have_value("")
                Path(folder).mkdir(parents=True, exist_ok=True)
                page.screenshot(path=str(Path(folder) / f"ledger-link-{width}-{label}.png"), animations="disabled",
                                mask=[fallback, page.locator(".toast")])

        def patch_book(button):
            with page.expect_response(lambda r: r.url == f"{base}/api/ledgers/{book_id}" and r.request.method == "PATCH") as res:
                button.click()
            assert res.value.ok

        def disabled():
            expect(enable).to_have_attribute("aria-checked", "false")
            expect(write).to_have_count(0)
            expect(copy).to_have_count(0)
            expect(fallback).to_have_count(0)

        def current():
            state = owner.request.get(base + "/api/state").json()
            return next(b for b in state["ledgers"] if b["id"] == book_id)

        def enabled(label):
            patch_book(enable)
            expect(enable).to_have_attribute("aria-checked", "true")
            expect(write).to_have_attribute("aria-checked", "false")
            expect(copy).to_be_visible()
            expect(fallback).to_have_count(0)
            book = current()
            assert book["share_enabled"] and not book["share_allow_write"] and book["share_has_passcode"]
            assert book["share_token"]
            capture(label)
            copy.click()
            expect(fallback).to_be_visible()
            assert fallback.input_value() == base + "/?ledger=" + book["share_token"]
            assert book["share_token"] not in page.locator("body").inner_text()
            return book["share_token"]

        def check_guest(key, can_write):
            path = base + "/api/public/ledger/" + key
            assert guest.request.get(path).json()["locked"] is True
            assert guest.request.post(path + "/entries", data=entry).status == 401
            assert guest.request.get(path, headers={"X-Ledger-Passcode": "invalid"}).status == 401
            unlocked = guest.request.get(path, headers=headers)
            assert unlocked.ok and unlocked.json()["share_allow_write"] is can_write
            if not can_write:
                assert guest.request.post(path + "/entries", headers=headers, data=entry).status == 403
            visitor.goto(base + "/?ledger=" + key)
            visitor.locator(".guest-ledger-page input[type=password]").fill(code)
            visitor.locator(".guest-ledger-page button.btn.primary").click()
            expect(visitor.locator(".guest-ledger-page h1")).to_have_text(name)
            form = visitor.locator(".guest-ledger-page form")
            expect(form).to_have_count(1 if can_write else 0)
            if can_write:
                form.locator("input").nth(0).fill(entry["guest_name"])
                form.locator("input").nth(1).fill(entry["title"])
                form.locator("input[type=number]").fill(str(entry["amount"]))
                with visitor.expect_response(path + "/entries") as result:
                    form.locator("button[type=submit]").click()
                assert result.value.status == 201
                expect(visitor.locator(".guest-ledger-page .ledger-entry-row")).to_have_count(1)

        def revoked(key):
            path = base + "/api/public/ledger/" + key
            assert guest.request.get(path, headers=headers).status == 404
            assert guest.request.post(path + "/entries", headers=headers, data=entry).status == 404

        disabled()
        book = current()
        assert book["project_id"] is None and not book["share_enabled"] and not book["share_allow_write"]
        if book["share_token"]:
            revoked(book["share_token"])
        capture("closed")
        dialog.get_by_placeholder("口令").fill(code)
        expect(enable).to_be_disabled()
        patch_book(dialog.get_by_role("button", name="设口令", exact=True))
        expect(dialog.get_by_role("button", name="清除口令", exact=True)).to_be_visible()
        disabled()
        assert current()["share_has_passcode"]
        old = enabled("read-only")
        if book["share_token"]:
            revoked(book["share_token"])
        check_guest(old, False)
        patch_book(write)
        expect(write).to_have_attribute("aria-checked", "true")
        capture("write")
        check_guest(old, True)
        path = base + "/api/public/ledger/" + old
        screen = visitor.locator(".guest-ledger-page")
        form = screen.locator("form:has(input[type=number])")
        submit = form.locator("button[type=submit]")
        rows = screen.locator(".ledger-entry-row")
        password = screen.locator("input[type=password]")
        requests, checks = [], []
        visitor.on("request", lambda r: requests.append(r.post_data_json["request_id"])
                   if r.method == "POST" and r.url == path + "/entries" else None)
        visitor.on("request", lambda r: checks.append(r.headers["x-orbit-check-request"])
                   if r.method == "GET" and r.url == path and "x-orbit-check-request" in r.headers else None)

        def refresh(persisted=False):
            if persisted:
                visitor.evaluate("window.dispatchEvent(new PageTransitionEvent('pageshow', {persisted:true}))")
            else:
                visitor.evaluate("document.dispatchEvent(new Event('visibilitychange'))")

        def inspect(stage):
            assert screen.evaluate("el => el.scrollWidth <= el.clientWidth + 1")
            if folder := os.getenv("ORBIT_ACCEPTANCE_DIR"):
                visitor.screenshot(path=str(Path(folder) / f"guest-ledger-{width}-{stage}.png"),
                                   animations="disabled", mask=[password])

        def draft():
            form.locator("input").nth(1).fill("出租车")
            form.locator("input[type=number]").fill("120")
            form.get_by_role("button", name="JPY", exact=True).click()
            form.get_by_role("button", name="交通", exact=True).click()

        def unchanged():
            expect(form.locator("input").nth(0)).to_have_value(entry["guest_name"])
            expect(form.locator("input").nth(1)).to_have_value("出租车")
            expect(form.locator("input[type=number]")).to_have_value("120")
            for button in ("JPY", "交通"):
                expect(form.get_by_role("button", name=button, exact=True)).to_have_attribute("aria-pressed", "true")

        def hidden():
            expect(screen.locator("h1,.ledger-entry-row,.ledger-balance-row,input[type=number]")).to_have_count(0)
            expect(screen).not_to_contain_text(entry["title"])

        def error(status):
            return lambda route: route.fulfill(status=status, json={"detail": "do-not-show-server-detail"})

        draft()
        visitor.evaluate("""() => {
            Object.defineProperty(document, "visibilityState", {configurable:true, value:"hidden"});
            document.dispatchEvent(new Event("visibilitychange"));
            delete document.visibilityState;
        }""")
        hidden()
        visitor.route(path, error(503), times=1)
        refresh()
        expect(screen.get_by_role("alert")).to_contain_text("暂时无法核对")
        expect(screen).not_to_contain_text("do-not-show-server-detail")
        hidden()
        inspect("offline")
        screen.get_by_role("button", name="重新加载").click()
        unchanged()
        # A stale form must respect write access withdrawn by the owner.
        patch_book(write)
        with visitor.expect_response(path + "/entries") as forbidden:
            submit.click()
        assert forbidden.value.status == 403
        expect(screen).to_contain_text("目前只能查看")
        expect(form).to_have_count(0)
        expect(rows).to_have_count(1)
        inspect("read-only")
        patch_book(write)
        refresh(persisted=True)
        unchanged()
        assert len(current()["entries"]) == 1

        # Rotate the passcode while the old tab is away, then try both passwords.
        code = secrets.token_hex(4)
        headers["X-Ledger-Passcode"] = code
        dialog.get_by_placeholder("口令").fill(code)
        patch_book(dialog.get_by_role("button", name="设口令", exact=True))
        refresh()
        expect(password).to_be_visible()
        hidden()
        password.fill("invalid")
        password.press("Enter")
        expect(screen.get_by_role("alert")).to_contain_text("口令不正确")
        expect(password).to_have_value("")
        hidden()
        inspect("rotated")
        password.fill(code)
        password.press("Enter")
        unchanged()
        assert len(requests) == 1 and not checks

        # The server commits, but the client never receives the receipt.
        def lose_receipt(route):
            assert route.fetch().status == 201
            route.abort("failed")

        visitor.route(path + "/entries", lose_receipt, times=1)
        with visitor.expect_response(path) as checked:
            submit.click()
        expect(screen.get_by_role("status")).to_contain_text("账目已保存")
        expect(form.locator("input[type=number]")).to_have_value("")
        expect(form.locator("input").nth(1)).to_have_value("")
        expect(rows).to_have_count(2)
        saved = current()["entries"]
        assert len(requests) == 2 and checks == [requests[-1]] and len(saved) == 2
        assert checked.value.json()["confirmed_entry_id"] == next(row["id"] for row in saved if row["amount"] == 120)
        inspect("confirmed")

        # Lose the receipt and the read-back. Keep the same draft and request ID
        # for explicit retry. An identical earlier expense is not proof of a save.
        draft()
        visitor.route(path + "/entries", lose_receipt, times=1)
        visitor.route(path, error(503), times=1)
        submit.click()
        expect(screen).to_contain_text("保存结果未知")
        hidden()
        inspect("unavailable")
        assert len(requests) == 3 and requests[-1] != requests[-2] and checks == requests[1:]
        screen.get_by_role("button", name="重新加载").click()
        expect(screen.get_by_role("alert")).to_contain_text("未收到保存回执")
        expect(rows).to_have_count(3)
        unchanged()
        assert len(requests) == 3 and len(checks) == 2 and len(current()["entries"]) == 3
        inspect("unconfirmed")
        submit.click()
        expect(form.locator("input[type=number]")).to_have_value("")
        assert len(requests) == 4 and requests[-1] == requests[-2] and len(current()["entries"]) == 3
        # A new identical entry gets a fresh ID. A failed GET must not resend that POST.
        draft()
        visitor.route(path, error(503), times=1)
        submit.click()
        expect(screen).to_contain_text("保存成功")
        hidden()
        screen.get_by_role("button", name="重新加载").click()
        expect(rows).to_have_count(4)
        assert len(requests) == 5 and requests[-1] != requests[-2] and len(checks) == 2
        draft()
        visitor.route(path + "/entries", error(503), times=1)
        submit.click()
        expect(screen.get_by_role("alert")).to_contain_text("未收到保存回执")
        unchanged()
        assert len(checks) == 3 and checks[-1] == requests[-1] and len(current()["entries"]) == 4
        form.locator("input[type=number]").fill("130")
        submit.click()
        expect(rows).to_have_count(5)
        assert len(requests) == 7 and requests[-1] != requests[-2] and len(current()["entries"]) == 5

        # Hold a previous response until after revocation. It must not restore the old view.
        delayed = []
        visitor.route(path, lambda r: delayed.append((r, r.fetch())), times=1)
        refresh()
        expect(screen.get_by_role("status")).to_contain_text("加载")
        hidden()
        patch_book(enable)
        disabled()
        revoked(old)
        refresh()
        expect(screen.get_by_role("alert")).to_contain_text("已失效")
        assert len(delayed) == 1
        route, response = delayed[0]
        with visitor.expect_response(path):
            route.fulfill(response=response)
        visitor.evaluate("new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)))")
        hidden()
        expect(screen).not_to_contain_text("保存成功")
        expect(screen).not_to_contain_text("已保存")
        inspect("revoked")
        new = enabled("reopened")
        assert old != new
        revoked(old)
        stale = owner.request.patch(f"{base}/api/ledgers/{book_id}", headers={"X-Orbit-CSRF": auth.json()["csrf"]},
                                    data={"expected_share_token": old, "share_allow_write": True})
        assert stale.status == 409
        check_guest(new, False)
        assert len(current()["entries"]) == 5 and len(checks) == 3
        visitor.route(base + "/api/public/ledger/" + new, error(410), times=1)
        refresh(persisted=True)
        expect(screen.get_by_role("alert")).to_contain_text("已失效")
        hidden()
        patch_book(enable)
        disabled()
        revoked(old)
        revoked(new)
        assert not errors
        print(f"{width}x{height} guest access, passcode, draft recovery, write retries and revocation passed", flush=True)


if __name__ == "__main__":
    clean = {k: os.environ[k] for k in ("PATH", "LANG", "HOME", "TMPDIR") if k in os.environ}
    with patch.dict(os.environ, dict(clean, PYTHONDONTWRITEBYTECODE="1", ORBIT_HEARTBEAT_SEC="0"), clear=True):
        origin, process, tmpdir = _start_ephemeral_orbit()
    try:
        with sync_playwright() as pw, closing(_launch_browser(pw)) as chrome:
            for dimensions in ((390, 844), (1440, 900)):
                try:
                    verify(chrome, origin, *dimensions)
                except Exception as exc:
                    # Browser errors may contain the full guest link. Report only our failing line numbers.
                    lines = [f.lineno for f in extract_tb(exc.__traceback__) if f.filename == __file__]
                    raise RuntimeError(f"{dimensions}: {type(exc).__name__} at {lines}") from None
    finally:
        _stop_ephemeral_orbit(process, tmpdir)
