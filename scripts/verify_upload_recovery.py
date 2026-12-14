"""Exercise real browser re-selection against a disposable Orbit demo after a lost chunk ACK."""

import os
import re
import sys
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

from ui_viewport_gate import _launch_browser, _start_ephemeral_orbit, _stop_ephemeral_orbit

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]
from test_v0140_trip_hub import make_flate_pdf  # noqa: E402

MIB = 1024 * 1024
PENDING = "Object.entries(localStorage).filter(([key]) => key.startsWith('orbit.upload.pending.'))"


def check_reselect(browser, base, pdf, *, chat):
    context = browser.new_context(
        viewport={"width": 1440, "height": 900} if chat else {"width": 390, "height": 844},
        service_workers="block",
    )
    assert context.request.post(base + "/api/auth/demo").ok
    page = context.new_page()
    page.set_default_timeout(15000)
    chunks, lost, downloads = [], [], []

    def proxy(route):
        request = route.request
        if request.method != "PUT":
            return route.continue_()
        offset = int(request.headers["x-orbit-upload-offset"])
        chunks.append((request.headers["x-orbit-upload-id"], offset))
        if offset == 2 * MIB and not lost:
            # Wait for the backend to persist the third chunk, but withhold its
            # response until the page has been unloaded.
            response = route.fetch()
            assert response.ok and response.json()["offset"] == 3 * MIB
            lost.append(route)
            return
        route.continue_()

    def select():
        if chat:
            if not page.locator('.copilot-shell[data-state="open"] .dock-composer').first.is_visible():
                page.locator(".perch-stage").click()
            expect(page.locator('.copilot-shell[data-state="open"] .dock-composer').first).to_be_visible()
            if lost:
                expect(page.locator(".dock-composer")).to_contain_text("24 小时")
            page.locator(".dock-file-overlay").first.set_input_files(pdf)
        else:
            page.get_by_role("tab", name=re.compile("凭证网盘|存根")).first.click()
            page.locator(".trip-vault-dropzone input").set_input_files(pdf)
            page.get_by_role("button", name="确认上传").click()

    page.route("**/resumable", proxy)
    page.on("request", lambda r: downloads.append(r.url) if r.method == "GET" and "/api/chat/attachments/" in r.url else None)
    page.goto(base + ("/#triage" if chat else "/#trips"))
    select()
    for _ in range(150):
        if lost:
            break
        page.wait_for_timeout(100)
    assert lost, "The server did not acknowledge three chunks"
    [(key, value)] = page.evaluate(PENDING)
    assert re.fullmatch(r"orbit\.upload\.pending\.[a-f0-9]{64}\.[a-f0-9]{64}", key)
    assert re.fullmatch(r"\d+:" + chunks[0][0], value)
    page.reload()
    # Resolve the held route after the old document is gone. Otherwise the
    # handler can survive browser teardown with a pending Playwright task.
    lost[0].abort()
    with page.expect_response("**/resumable/complete") as completed:
        select()
    assert completed.value.ok, completed.value.status
    saved = completed.value.json()["result"]
    page.wait_for_function("() => !(" + PENDING + ").length")
    if chat:
        expect(page.locator(".dock-attachments li")).to_have_count(1)
        expect(page.locator(".dock-composer")).not_to_contain_text("等待上传")
        expect(page.locator(".dock-composer")).not_to_contain_text("24 小时")
    else:
        document = saved["document"]
        assert document["original_name"] == pdf.name
        expect(page.locator(".trip-doc-card").filter(has_text=document["title"])).to_have_count(1)
    assert chunks == [(chunks[0][0], n * MIB) for n in range(9)], chunks
    if chat:
        # Same filename and byte count, but a revised itinerary is a new file.
        raw = make_flate_pdf(["Booking"]).replace(b"%%EOF", b"%original\n%%EOF")
        revision = raw.replace(b"%original", b"%revision")
        assert revision != raw and len(revision) == len(raw)
        page.locator(".dock-file-overlay").first.set_input_files([
            {"name": "booking.pdf", "mimeType": "application/pdf", "buffer": data}
            for data in (raw, raw, revision)])
        expect(page.locator(".dock-attachments li")).to_have_count(3, timeout=15000)
        expect(page.locator(".dock-composer")).not_to_contain_text("等待上传")
    assert not downloads, "Uploading a chat PDF must not download the same original to cache it"
    page.unroute_all(behavior="wait")
    context.close()


def check_account_change(browser, base):
    """A late upload reply cannot repopulate a cleared cache or send the next queued file."""
    context = browser.new_context(service_workers="block")
    assert context.request.post(base + "/api/auth/demo").ok
    page = context.new_page()
    page.goto(base + "/#triage")
    page.locator(".perch-stage").click()
    held = []
    page.route("**/api/chat/attachments", lambda route: held.append(route))
    files = [{"name": f"epoch-{i}.pdf", "mimeType": "application/pdf", "buffer": make_flate_pdf(["QA"])}
             for i in range(2)]
    page.locator(".dock-file-overlay").first.set_input_files(files)
    expect(page.locator(".dock-upload-job")).to_have_count(2)
    for _ in range(50):
        if held:
            break
        page.wait_for_timeout(100)
    assert len(held) == 1
    response = held[0].fetch()
    assert response.ok
    # Reproduce another tab invalidating the shared session while the reply is in transit.
    context.new_page().goto(base + "/#triage")
    context.pages[-1].evaluate("localStorage.setItem('orbit.offline.account-epoch','other-session')")
    held[0].fulfill(response=response)
    expect(page.locator(".dock-upload-job").filter(has_text="登录已过期")).to_have_count(2)
    expect(page.locator(".dock-attachments li")).to_have_count(0)
    assert len(held) == 1
    assert not page.evaluate("async url => !!(await caches.match(url))", response.json()["url"])
    page.unroute_all(behavior="wait")
    context.close()


def main():
    os.environ["ORBIT_HEARTBEAT_SEC"] = "0"
    base, proc, scratch = _start_ephemeral_orbit()
    try:
        pdf = Path(scratch.name) / "札幌-reselect.pdf"
        raw = make_flate_pdf(["Synthetic itinerary"])
        pdf.write_bytes(raw.replace(b"%%EOF", b" " * (9 * MIB - len(raw)) + b"%%EOF"))
        with sync_playwright() as playwright:
            browser = _launch_browser(playwright)
            for chat in (True, False):
                check_reselect(browser, base, pdf, chat=chat)
                print("chat" if chat else "vault", "9 MiB resumed after reload without duplicate chunks")
            check_account_change(browser, base)
            print("Account change stopped queued uploads and late cache writes")
            browser.close()
    finally:
        _stop_ephemeral_orbit(proc, scratch)


if __name__ == "__main__":
    main()
