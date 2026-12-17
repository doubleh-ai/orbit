"""Recover rejected single-cell edits across two Chrome sessions in a disposable demo.

Uses web/dist or ORBIT_ACCEPTANCE_DIST. Set ORBIT_ACCEPTANCE_DIR to save screenshots.
"""
from contextlib import ExitStack, closing
import os
from pathlib import Path
import sqlite3
import tempfile

from playwright.sync_api import expect, sync_playwright

from ui_viewport_gate import GEOMETRIC_AUDIT_JS
from verify_work_actions import STYLES, capture, visible_controls
from verify_workspace_sync import ROOT, server


def exercise(browser, origin, database, devices, lang, theme, skin):
    zh = lang == "zh"
    api = origin + "/api/google/"
    status = api + "status"
    file, cell, confirm, receipt = (api + path for path in ("file", "cell", "confirm", "receipt/files/"))
    requests, errors, failures = [], [], []

    def local(route):
        if not route.request.url.startswith(origin + "/"):
            errors.append("outbound request")
            return route.abort()
        route.continue_()

    def monitor(request):
        if request.url in (file, cell, confirm):
            assert request.method == "POST"
            requests.append((request.url, request.post_data_json))
        elif request.url.startswith(receipt):
            assert request.method == "GET"
            requests.append((request.url, None))
        elif request.url.startswith(api) and request.url != status:
            errors.append("Unexpected Google request: " + request.url.removeprefix(api))

    def console(message):
        url = message.location.get("url", "")
        if message.type == "error" and not (message.text.startswith("Failed to load resource:")
                                            and (url in (file, cell, confirm, status) or url.startswith(receipt))):
            errors.append(message.text)

    def press(target):
        target.tap() if target.page.viewport_size["width"] < 500 else target.click()

    def button(page, cn, en):
        return page.locator(".og-pane").get_by_role("button", name=cn if zh else en, exact=True)

    def edit(page):
        return page.locator(".og-pane").get_by_label("新值" if zh else "New value", exact=True)

    def preview(page):
        return button(page, "预览改动", "Preview change")

    def save(page):
        return button(page, "确认写入", "Confirm write")

    def read(page, old):
        with page.expect_response(file) as result:
            press(button(page, "读取所选文件", "Read selected file"))
        assert result.value.ok and result.value.json()["rows"] == [[old]]
        expect(page.locator(".og-sheet tbody td")).to_have_text(old)
        expect(edit(page)).to_be_enabled()
        expect(edit(page)).to_have_value("")

    def plan(page, old, value):
        if edit(page).input_value() != value:
            edit(page).fill(value)
        with page.expect_response(cell) as result:
            press(preview(page))
        assert result.value.ok and result.value.request.post_data_json["old"] == old
        expect(page.locator(".og-change")).to_contain_text(f"{old} → {value}")
        expect(save(page)).to_be_enabled()
        return result.value.json()["ticket"]

    def commit(page):
        with page.expect_response(confirm) as result:
            press(save(page))
        assert result.value.ok and result.value.json()["status"] == "done"
        expect(page.locator(".og-change")).to_have_attribute("data-status", "done")
        close = button(page, "关闭", "Close")
        expect(close).to_be_enabled()
        if page.viewport_size["width"] < 500:
            page.wait_for_timeout(550)  # Avoid Chrome grouping Close with Confirm as a double tap.
        press(close)
        expect(button(page, "读取所选文件", "Read selected file")).to_be_enabled()

    def write(page, old, value):
        read(page, old)
        ticket = plan(page, old, value)
        commit(page)
        return ticket

    def private(page, draft):
        assert page.evaluate("""draft => [localStorage, sessionStorage].every(store =>
            !Object.keys(store).some(k => k.startsWith('orbit.google.pending.')) &&
            !Object.values(store).some(v => v.includes(draft)))""", draft)

    def conflict(page, old, latest, draft, stage):
        panel = page.locator(".og-conflict")
        expect(panel).to_contain_text("B2")
        expect(panel.locator("dd")).to_have_text([old] if latest in (None, old) else [old, latest])
        if latest == old:
            expect(panel.locator("dt")).to_have_text("表格现值" if zh else "Current value")
            expect(panel).to_contain_text("这格的值没变" if zh else "This cell is unchanged")
        expect(edit(page)).to_have_value(draft)
        expect(save(page)).to_have_count(0)
        expect(button(page, "重试本次写入", "Retry this change")).to_have_count(0)
        expect(button(page, "查询原操作", "Check receipt")).to_have_count(0)
        expect(page.locator(".og-change[data-status=unknown]")).to_have_count(0)
        if latest is None:
            expect(button(page, "重新核对", "Check again")).to_be_enabled()
            expect(preview(page)).to_have_count(0)
        else:
            expect(edit(page)).to_be_enabled()
            if draft == latest:
                expect(preview(page)).to_be_disabled()
            else:
                expect(preview(page)).to_be_enabled()
        private(page, draft)
        panel.evaluate("el => el.scrollIntoView({block:'center'})")
        expect(panel).to_be_in_viewport(ratio=.98)
        width = page.viewport_size["width"]
        bounds = panel.bounding_box()
        assert bounds and bounds["x"] >= 0 and bounds["x"] + bounds["width"] <= width + 1, bounds
        assert panel.evaluate("""el => el.scrollWidth <= el.clientWidth + 1 &&
            [...el.querySelectorAll('button,input')].every(b => innerWidth > 500 || b.getBoundingClientRect().height >= 44)""")
        visible_controls(panel.locator("button:visible"))
        audit = page.evaluate(GEOMETRIC_AUDIT_JS)
        for key in ("docOverflowPx", "viewportClip", "cardClip", "crushedText", "wrappedPills",
                    "misalignedSelects", "dockOverlap"):
            assert not audit[key], (stage, key, audit[key])
        capture(page, f"cell-{width}-{lang}-{theme}-{skin}", stage)

    def keep(page):
        press(button(page, "保留表格原样", "Keep current value"))
        expect(page.locator(".og-conflict")).to_have_count(0)
        if edit(page).count():
            expect(edit(page)).to_have_value("")

    def drop_rejection(route):
        result = route.fetch()
        assert result.status == 409 and result.json()["detail"] == "google_conflict"
        route.abort()

    with ExitStack() as stack:
        pages, sessions = [], []
        for width, height in devices:
            ctx = stack.enter_context(closing(browser.new_context(
                viewport={"width": width, "height": height}, is_mobile=width < 500, has_touch=width < 500,
                locale="zh-CN" if zh else "en-US", timezone_id="Asia/Shanghai",
                reduced_motion="reduce", service_workers="block",
            )))
            ctx.route("**/*", local)
            login = ctx.request.post(origin + "/api/auth/demo")
            assert login.ok
            sessions.append(login.json())
            if not pages:
                headers = {"X-Orbit-CSRF": sessions[0]["csrf"]}
                assert ctx.request.patch(origin + "/api/me/preferences", headers=headers,
                                         data=dict(locale=lang, theme=theme, skin=skin)).ok
                grant = ctx.request.post(api + "begin", headers=headers,
                                         data=dict(kind="files", demo=True, lifetime="ongoing"))
                assert grant.ok and grant.json()["demo"]
            page = ctx.new_page()
            page.set_default_timeout(7000)
            page.on("pageerror", lambda err: errors.append(str(err)))
            page.on("console", console)
            page.on("request", monitor)
            page.on("response", lambda r: failures.append((r.url, r.status)) if r.status >= 400 else None)
            page.add_init_script("sessionStorage.setItem('orbit.focus_agents_tab','time')")
            page.goto(origin + "/#agents")
            press(page.locator(".orbit-google .og-summary"))
            press(page.locator(".orbit-google [data-kind=files]"))
            expect(button(page, "读取所选文件", "Read selected file")).to_be_enabled()
            assert page.evaluate("document.documentElement.dataset.skin") == skin
            assert page.evaluate("document.documentElement.classList.contains('dark')") == (theme == "dark")
            pages.append(page)
        assert sessions[0]["user"]["id"] == sessions[1]["user"]["id"]
        assert sessions[0]["csrf"] != sessions[1]["csrf"]
        first, other = pages

        # A stale confirmation can only reread the cell. Saving requires a new ticket.
        read(first, "1300")
        stale = plan(first, "1300", "draft-1389")
        winner = write(other, "1300", "1247")
        start = len(requests)
        with first.expect_response(confirm) as rejected:
            press(save(first))
        assert rejected.value.status == 409 and rejected.value.json()["detail"] == "google_conflict"
        conflict(first, "1300", "1247", "draft-1389", "rejected")
        edit(first).fill("1247")
        expect(preview(first)).to_be_disabled()
        edit(first).fill("=1+1")
        expect(preview(first)).to_be_disabled()
        fresh = plan(first, "1247", "1389")
        assert fresh != stale and [url for url, _ in requests[start:]] == [confirm, file, cell]
        commit(first)

        # Switch roles. A failed automatic reread must preserve the draft without offering a write.
        read(other, "1389")
        edit(other).fill("draft-1729")
        second = write(first, "1389", "1499")
        other.route(file, lambda route: route.fulfill(status=503, json={"detail": "google_unavailable"}), times=1)
        start = len(requests)
        with other.expect_response(cell) as expired:
            press(preview(other))
        assert expired.value.status == 409 and expired.value.json()["detail"] == "google_changed"
        conflict(other, "1389", None, "draft-1729", "offline")
        press(button(other, "重新核对", "Check again"))
        conflict(other, "1389", "1499", "draft-1729", "rechecked")
        keep(other)
        assert [url for url, _ in requests[start:]] == [cell, file, file]

        # Lose the rejected POST's reply. Its GET identifies the conflict even if the values now match.
        read(other, "1499")
        lost = plan(other, "1499", "same-1860")
        third = write(first, "1499", "same-1860")
        other.route(confirm, drop_rejection, times=1)
        start = len(requests)
        with other.expect_response(receipt + lost) as checked:
            press(save(other))
        assert checked.value.status == 409 and checked.value.json()["detail"] == "google_conflict"
        conflict(other, "1499", "same-1860", "same-1860", "already-current")
        keep(other)
        assert [url for url, _ in requests[start:]] == [confirm, receipt + lost, file]

        # Expire only this demo ticket. The grant and the selected cell remain valid.
        read(first, "same-1860")
        timed_out = plan(first, "same-1860", "draft-1875")
        revision = requests[-1][1]["revision"]
        with closing(sqlite3.connect(database.as_uri() + "?mode=rw", uri=True)) as db, db:
            changed = db.execute("""UPDATE google_cache SET expires=1 WHERE name=? AND generation IN
                (SELECT generation FROM google_grants WHERE demo=1 AND kind='files')""", ("confirm/" + timed_out,))
            assert changed.rowcount == 1
        start = len(requests)
        with first.expect_response(confirm) as elapsed:
            press(save(first))
        assert elapsed.value.status == 409 and elapsed.value.json()["detail"] == "google_changed"
        conflict(first, "same-1860", None, "draft-1875", "expired")
        assert [url for url, _ in requests[start:]] == [confirm]

        # The first manual reread races another change. It must never discard the draft.
        again = button(first, "重新核对", "Check again")
        first.route(file, lambda route: route.fulfill(status=409, json={"detail": "google_changed"}), times=1)
        with first.expect_response(file) as raced:
            press(again)
        assert raced.value.status == 409 and raced.value.json()["detail"] == "google_changed"
        conflict(first, "same-1860", None, "draft-1875", "reread-conflict")
        assert [url for url, _ in requests[start:]] == [confirm, file]

        # A temporary status outage hides the editor. Only the same grant may restore it.
        first.route(status, lambda route: route.fulfill(status=503, json={"detail": "google_unavailable"}), times=1)
        with first.expect_response(status) as unavailable:
            first.evaluate("window.dispatchEvent(new Event('focus'))")
        assert unavailable.value.status == 503
        retry = first.locator(".orbit-google").get_by_role(
            "button", name="重新检查连接" if zh else "Check connection again", exact=True)
        expect(retry).to_be_enabled()
        expect(first.locator(".og-conflict")).to_be_hidden()
        expect(edit(first)).to_be_hidden()
        private(first, "draft-1875")
        with first.expect_response(status) as recovered:
            press(retry)
        assert recovered.value.ok and any(grant["kind"] == "files" and grant["revision"] == revision
                                          for grant in recovered.value.json()["grants"])
        conflict(first, "same-1860", None, "draft-1875", "restored")
        assert [url for url, _ in requests[start:]] == [confirm, file]

        press(again)
        conflict(first, "same-1860", "same-1860", "draft-1875", "verified")
        replacement = plan(first, "same-1860", "draft-1875")
        assert replacement != timed_out and [url for url, _ in requests[start:]] == [confirm, file, file, cell]
        assert all(body["revision"] == revision for _, body in requests[start + 1:])
        commit(first)

        # Rotating the grant while a confirmation is in flight must clear the old contents.
        read(other, "draft-1875")
        revoked = plan(other, "draft-1875", "private-1941")

        def rotate(route):
            for action in ("pause", "resume"):
                assert first.context.request.post(api + "manage", headers=headers,
                                                  data=dict(kind="files", action=action)).ok
            route.continue_()

        other.route(confirm, rotate, times=1)
        start = len(requests)
        with other.expect_response(confirm) as invalid:
            press(save(other))
        assert invalid.value.status == 409 and invalid.value.json()["detail"] == "google_changed"
        expect(button(other, "读取所选文件", "Read selected file")).to_be_enabled()
        expect(other.locator(".og-change,.og-conflict,.og-sheet")).to_have_count(0)
        expect(edit(other)).to_have_count(0)
        private(other, "private-1941")
        assert [url for url, _ in requests[start:]] == [confirm]
        read(other, "draft-1875")

        assert [body["ticket"] for url, body in requests if url == confirm] == [
            winner, stale, fresh, second, third, lost, timed_out, replacement, revoked]
        assert [body["value"] for url, body in requests if url == cell] == [
            "draft-1389", "1247", "1389", "1499", "draft-1729", "same-1860", "same-1860",
            "draft-1875", "draft-1875", "private-1941"]
        assert all(body["area"] == "B2" and body["file_id"] == "sample-sheet" and body["revision"]
                   for url, body in requests if url in (file, cell))
        assert failures == [(confirm, 409), (cell, 409), (file, 503), (receipt + lost, 409),
                            (confirm, 409), (file, 409), (status, 503), (confirm, 409)], failures
        assert not errors, errors
        print(devices, lang, theme, skin, "reconfirm, failed reread, rejected receipt, expiry, status, revocation OK",
              flush=True)


if __name__ == "__main__":
    dist = Path(os.getenv("ORBIT_ACCEPTANCE_DIST", ROOT / "web/dist"))
    with sync_playwright() as pw, closing(
        pw.chromium.launch(channel="chrome", args=["--disable-background-networking",
                                                    "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1"])
    ) as chrome:
        for index, style in enumerate(STYLES):
            for pair in (((390, 844), (1440, 900)), ((1120, 860), (430, 860))):
                with tempfile.TemporaryDirectory() as temp, server(dist, Path(temp)) as base:
                    exercise(chrome, base, Path(temp) / "db/orbit.db", pair[::-1] if index in (1, 2) else pair, *style)
