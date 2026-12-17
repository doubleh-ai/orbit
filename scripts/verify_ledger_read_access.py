"""An invited reader may inspect a shared ledger and still write to their own."""
from contextlib import closing, ExitStack
import os
from pathlib import Path
import secrets
from tempfile import TemporaryDirectory

from playwright.sync_api import expect, sync_playwright

from verify_workspace_sync import ROOT, server


def verify(browser, base, width, height):
    with ExitStack() as stack:
        def account(name):
            ctx = stack.enter_context(closing(browser.new_context(
                viewport={"width": width, "height": height}, is_mobile=width < 500, has_touch=width < 500,
                locale="zh-CN", reduced_motion="reduce", service_workers="block")))
            ctx.route("**/*", lambda r: r.continue_() if r.request.url.startswith(base + "/") else r.abort())
            res = ctx.request.post(base + "/api/auth/register", data={
                "username": name, "display_name": name, "password": secrets.token_urlsafe(24),
                "timezone": "Asia/Shanghai", "locale": "zh"})
            assert res.ok
            headers = {"X-Orbit-CSRF": res.json()["csrf"]}

            def api(path="state", data=None, status=None):
                resp = ctx.request.fetch(base + "/api/" + path, headers=headers,
                                         method="POST" if data else "GET", data=data)
                assert (resp.status == status if status else resp.ok), (path, resp.status)
                return resp.json()

            return ctx, api

        host, guest = f"host{width}", f"reader{width}"
        _, owner = account(host)
        ctx, viewer = account(guest)
        own = viewer()["ledgers"][0]
        owner("connections/requests", {"username": guest})
        invite, = viewer()["connections"]["incoming_requests"]
        viewer(f"connections/requests/{invite['id']}/decide", {"action": "accept"})
        friend, = owner()["connections"]["friends"]
        book = owner("ledgers", {"kind": "shared", "name": "共同出行"})["id"]
        path = f"ledgers/{book}"
        owner(path + "/participants", {"username": guest, "friendship_id": friend["friendship_id"], "role": "viewer"})
        expense = {"title": "车票测试", "amount": 38, "payer_key": host, "beneficiaries": [host, guest]}
        owner(path + "/entries", expense, 201)
        viewer(path + "/entries", dict(expense, payer_key=guest), 403)
        viewer(path + "/parse", {"text": "车票38元"}, 403)

        def shared():
            return next(b for b in viewer()["ledgers"] if b["id"] == book)

        assert shared()["settlements"]
        page = ctx.new_page()
        page.set_default_timeout(5000)
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))

        def check_request(request):
            target = request.url.removeprefix(f"{base}/api/{path}/")
            if (target != request.url and request.method != "GET"
                    and (request.method, target) != ("POST", "report/preview")):
                errors.append(f"{request.method} {target}")

        page.on("request", check_request)
        page.add_init_script("""window.mediaCalls=0;
          Object.defineProperty(navigator.mediaDevices,'getUserMedia',{value:async()=>{
            window.mediaCalls++; throw new Error('No hardware allowed');
          }});
          window.SpeechRecognition=window.webkitSpeechRecognition=class {
            start(){window.mediaCalls++; throw new Error('No hardware allowed')}
          };""")
        page.goto(base + "/#ledger")
        cabin = page.locator(".ledger-cabin")
        books = cabin.locator(".ledger-book-toolbar .entity-pill")
        books.filter(has_text="共同出行").click()
        ticket = cabin.locator(".ledger-entry-link").filter(has_text="车票测试")
        expect(ticket).to_be_visible()
        if out := os.getenv("ORBIT_ACCEPTANCE_DIR"):
            Path(out).mkdir(parents=True, exist_ok=True)
            page.screenshot(path=str(Path(out) / f"reader-{width}.png"), animations="disabled")

        def check_read_only():
            if not cabin.locator(".ledger-view-only").is_visible():
                errors.append("missing viewer notice")
            if not cabin.locator(f'a[href="/api/{path}/export.csv"]').is_visible():
                errors.append("missing export")
            for selector in (".ledger-voice-btn", ".ledger-cabin input[type=file]:not(:disabled)", "form.ledger-panel",
                             ".ledger-save", ".ledger-entry-actions button", ".entry-actions", ".history-refund"):
                if page.locator(selector).count():
                    errors.append(selector)
            for label in ("语音记一笔", "拍小票记账", "相册识小票", "记为已结清", "记录退款", "编辑账目", "删除账目"):
                if page.get_by_role("button", name=label, exact=True).count():
                    errors.append(label)

        check_read_only()
        ticket.click()
        dialog = page.get_by_role("dialog")
        expect(dialog.locator(".ledger-detail")).to_contain_text("38.00")
        check_read_only()
        dialog.get_by_role("button", name="关闭", exact=True).click()
        cabin.locator(".ledger-report-button").click()
        expect(dialog.locator(".report-dialog")).to_contain_text("车票测试")
        expect(dialog.locator(".report-controls")).to_have_count(0)
        dialog.get_by_role("button", name="关闭", exact=True).click()
        books.filter(has_text=own["name"]["zh"]).click()
        expect(cabin.locator(".ledger-voice-btn")).to_be_visible()
        form = cabin.locator("form.ledger-panel")
        form.locator('input[id$="-title"]').fill("个人早餐")
        form.locator('input[id$="-amount"]').fill("8.25")
        with page.expect_response(f"{base}/api/ledgers/{own['id']}/entries") as response:
            form.locator(".ledger-save").click()
        assert response.value.status == 201
        expect(cabin.locator(".ledger-entry-link").filter(has_text="个人早餐")).to_be_visible()
        books.filter(has_text="共同出行").click()
        expect(ticket).to_be_visible()
        check_read_only()
        assert page.evaluate("mediaCalls") == 0 and len(shared()["entries"]) == 1
        print(f"{width}x{height} reader: details, report, private save; unexpected: {sorted(set(errors))}", flush=True)
        return errors


if __name__ == "__main__":
    dist = Path(os.getenv("ORBIT_ACCEPTANCE_DIST", ROOT / "web/dist"))
    with TemporaryDirectory() as temp, server(dist, Path(temp)) as base, sync_playwright() as pw, \
            closing(pw.chromium.launch(channel="chrome", headless=True)) as browser:
        results = [verify(browser, base, *size) for size in ((390, 844), (1440, 900))]
        assert not any(results), "Write controls or requests leaked into a read-only ledger"
