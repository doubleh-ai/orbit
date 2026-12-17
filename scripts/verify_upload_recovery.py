"""Exercise browser re-selection after losing a chunk ACK or a final upload receipt."""

import os
import re
import secrets
import sys
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

from ui_viewport_gate import _launch_browser, _start_ephemeral_orbit, _stop_ephemeral_orbit
from verify_assistant_tools import choose_files

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]
from test_v0140_trip_hub import make_flate_pdf  # noqa: E402

MIB = 1024 * 1024
PENDING = "Object.entries(localStorage).filter(([key]) => key.startsWith('orbit.upload.pending.'))"


def check_reselect(browser, base, pdf, *, chat, lose_receipt=False, private_width=None):
    width = private_width or (1440 if chat else 390)
    context = browser.new_context(
        viewport={"width": width, "height": 900 if width == 1440 else 844},
        has_touch=width == 390, is_mobile=width == 390,
        service_workers="block",
    )
    assert context.request.post(base + "/api/auth/demo").ok
    page = context.new_page()
    page.set_default_timeout(15000)
    chunks, lost, downloads, completions = [], [], [], []

    def proxy(route):
        request = route.request
        if request.method != "PUT":
            return route.continue_()
        offset = int(request.headers["x-orbit-upload-offset"])
        chunks.append((request.headers["x-orbit-upload-id"], offset))
        if not lose_receipt and offset == 2 * MIB and not lost:
            # Wait for the backend to persist the third chunk, but withhold its
            # response until the page has been unloaded.
            response = route.fetch()
            assert response.ok and response.json()["offset"] == 3 * MIB
            lost.append((route, None))
            return
        route.continue_()

    def complete(route):
        completions.append(route.request.headers["x-orbit-upload-id"])
        if not lose_receipt or lost:
            return route.continue_()
        # Commit on the real backend, then drop the response. Re-selection
        # should recover this record directly from the status request.
        response = route.fetch()
        assert response.ok, response.status
        lost.append((route, response.json()["result"]))

    def select():
        if chat:
            if not page.locator('.copilot-shell[data-state="open"] .dock-composer').first.is_visible():
                page.locator(".perch-stage").click()
            expect(page.locator('.copilot-shell[data-state="open"] .dock-composer').first).to_be_visible()
            if lost:
                restored = page.locator(".dock-upload-job[data-state=queued]")
                expect(restored).to_have_attribute("aria-label", re.compile(re.escape(pdf.name)))
                expect(page.locator(".dock-composer")).not_to_contain_text("24 小时")
            choose_files(page, pdf)
        else:
            page.get_by_role("tab", name=re.compile("凭证网盘|存根")).first.click()
            if lost:
                expect(page.locator(".trip-vault-dropzone")).to_contain_text("24 小时")
            elif private_width:
                page.locator(".trip-vault-autoextract [role=switch]").click()
            page.locator(".trip-vault-dropzone input").set_input_files(pdf)
            if private_width:
                scope = page.locator(".trip-review-scope")
                if not lost:
                    expect(scope).to_have_attribute("aria-pressed", "true")
                    scope.click()
                expect(scope).to_have_attribute("aria-pressed", "false")
                expect(page.get_by_role("dialog")).to_contain_text("只存凭证")
            page.get_by_role("button", name="确认上传").click()

    page.route("**/resumable", proxy)
    page.route("**/resumable/complete", complete)
    page.on("request", lambda r: downloads.append(r.url) if r.method == "GET" and "/api/chat/attachments/" in r.url else None)
    page.goto(base + ("/#triage" if chat else "/#trips"))
    select()
    for _ in range(150):
        if lost:
            break
        page.wait_for_timeout(100)
    assert lost, "The server did not complete the upload" if lose_receipt else "The server did not acknowledge three chunks"
    [(key, value)] = page.evaluate(PENDING)
    hashes = 2 if chat else 3
    assert re.fullmatch(r"orbit\.upload\.pending" + r"(\.[a-f0-9]{64})" * hashes, key)
    assert re.fullmatch(r"\d+:" + chunks[0][0], value)
    if chat:
        # Reopen the same account with the pending record but no IndexedDB file.
        # Only this empty composer needs the 24-hour re-selection hint.
        fresh = browser.new_context(storage_state=context.storage_state(), service_workers="block")
        try:
            empty = fresh.new_page()
            empty.goto(base + "/#triage")
            empty.locator(".perch-stage").click()
            expect(empty.locator(".dock-composer")).to_contain_text("24 小时")
            expect(empty.locator(".dock-attachments li")).to_have_count(0)
        finally:
            fresh.close()
    page.reload()
    # Resolve the held route after the old document is gone. Otherwise the
    # handler can survive browser teardown with a pending Playwright task.
    held, original = lost[0]
    held.abort()
    suffix = "/resumable" if lose_receipt else "/resumable/complete"
    with page.expect_response(lambda r: r.request.method == "POST" and r.url.endswith(suffix)) as completed:
        select()
    assert completed.value.ok, completed.value.status
    assert completed.value.request.headers["x-orbit-upload-id"] == chunks[0][0]
    saved = completed.value.json()["result"]
    if lose_receipt:
        assert (saved if chat else saved["document"])["id"] == (original if chat else original["document"])["id"]
    page.wait_for_function("() => !(" + PENDING + ").length")
    if chat:
        expect(page.locator(".dock-attachments > li[data-state=done]")).to_have_count(1)
        expect(page.locator(".dock-upload-job")).to_have_count(0)
        expect(page.locator(".dock-composer")).not_to_contain_text("24 小时")
    else:
        document = saved["document"]
        if private_width:
            assert document["visibility"] == "private" and not saved["committed_ids"]
        expect(page.locator(".trip-vault-dropzone")).not_to_contain_text("24 小时")
        assert document["original_name"] == pdf.name
        expect(page.locator(".trip-doc-card").filter(has_text=document["title"])).to_have_count(1)
    assert chunks == [(chunks[0][0], n * MIB) for n in range(9)], chunks
    assert completions == [chunks[0][0]], "Upload must finalize exactly once"
    if chat and not lose_receipt:
        # Same filename and byte count, but a revised itinerary is a new file.
        raw = make_flate_pdf(["Booking"]).replace(b"%%EOF", b"%original\n%%EOF")
        revision = raw.replace(b"%original", b"%revision")
        assert revision != raw and len(revision) == len(raw)
        choose_files(page, [
            {"name": "booking.pdf", "mimeType": "application/pdf", "buffer": data}
            for data in (raw, raw, revision)])
        expect(page.locator(".dock-attachments > li[data-state=done]")).to_have_count(3, timeout=15000)
        expect(page.locator(".dock-upload-job")).to_have_count(0)
    assert not downloads, "Uploading a chat PDF must not download the same original to cache it"
    page.unroute_all(behavior="wait")
    context.close()


def check_account_change(browser, base):
    """A late upload reply cannot repopulate a cleared cache or send the next queued file."""
    context = browser.new_context(service_workers="block")
    credentials = {"username": "uploadrecovery", "password": secrets.token_urlsafe(24)}
    auth = context.request.post(base + "/api/auth/register", data={**credentials, "locale": "zh"})
    assert auth.ok
    uid = auth.json()["user"]["id"]
    marker = "Unsent personal travel note"
    uploads = []
    context.on("request", lambda req: uploads.append(req.headers["x-orbit-upload-id"])
               if req.method == "PUT" and req.url == base + "/api/chat/attachments" else None)

    def expire(tab):
        # Let the app observe a real session rejection in another window.
        # Its account epoch must also lock any older window holding a draft.
        context.clear_cookies()
        with tab.expect_response(lambda result: result.url.startswith(base + "/api/state")) as state:
            tab.evaluate("window.dispatchEvent(new Event('online'))")
        assert state.value.status == 401
        for window in context.pages:
            expect(window.locator(".login-demo-btn")).to_be_visible()
            expect(window.locator(".dock-composer, .today-page")).to_have_count(0)

    page = context.new_page()
    page.goto(base + "/#triage")
    page.locator(".perch-stage").click()
    page.locator(".dock-composer textarea").fill(marker)
    held = []
    page.route("**/api/chat/attachments", lambda route: held.append(route), times=1)
    files = [{"name": f"epoch-{i}.pdf", "mimeType": "application/pdf", "buffer": make_flate_pdf(["QA"])}
             for i in range(2)]
    choose_files(page, files)
    expect(page.locator(".dock-upload-job")).to_have_count(2)
    for _ in range(50):
        if held:
            break
        page.wait_for_timeout(100)
    assert len(held) == 1
    response = held[0].fetch()
    assert response.ok
    other = context.new_page()
    other.goto(base + "/#triage")
    expect(other.locator(".today-page")).to_be_visible()
    expire(other)
    held[0].fulfill(response=response)
    expect(page.locator(".login-demo-btn")).to_be_visible()
    expect(page.locator(".dock-attachments li")).to_have_count(0)
    url = response.json()["url"]
    assert not page.evaluate("async url => !!(await caches.match(url))", url)

    # A different account on this device sees no original or text and cannot
    # fetch the first file, even though the first transfer reached the server.
    page.bring_to_front()
    page.locator(".login-demo-btn").click()
    expect(other.locator(".session-recovery")).to_be_visible()
    page.locator(".perch-stage").click()
    expect(page.locator(".dock-composer textarea")).to_be_enabled()
    expect(page.locator(".dock-composer textarea")).to_have_value("")
    expect(page.locator(".dock-attachments li")).to_have_count(0)
    assert context.request.get(base + "/api/me").json()["user"]["id"] != uid
    assert context.request.get(base + url).status == 404
    other.close()
    expire(page)

    # Only the original account recovers its draft. Reopening the composer
    # must not resume either upload until the owner deliberately retries.
    form = page.locator(".login-form")
    for field, value in credentials.items():
        form.locator(f'input[name="{field}"]').fill(value)
    form.locator(".login-submit").click()
    page.locator(".perch-stage").click()
    expect(page.locator(".dock-composer textarea")).to_have_value(marker)
    jobs = page.locator(".dock-upload-job")
    expect(jobs).to_have_count(2)
    for i, file in enumerate(files):
        expect(jobs.nth(i)).to_have_attribute("data-state", "queued")
        expect(jobs.nth(i)).to_have_attribute("aria-label", re.compile(re.escape(file["name"])))
    expect(page.locator(".dock-attachments > li[data-state=done]")).to_have_count(0)
    assert context.request.get(base + "/api/me").json()["user"]["id"] == uid
    assert len(uploads) == 1
    with page.expect_response(base + "/api/chat/attachments") as retried:
        jobs.first.locator(".upload-job-action").click()
    assert retried.value.ok and retried.value.json()["url"] == url
    expect(page.locator(".dock-attachments > li[data-state=done]")).to_have_count(1)
    expect(jobs).to_have_count(1)
    expect(jobs).to_have_attribute("aria-label", re.compile(re.escape(files[1]["name"])))
    assert len(uploads) == 2 and uploads[0] == uploads[1]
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
                check_reselect(browser, base, pdf, chat=chat, lose_receipt=True)
                print("chat" if chat else "vault", "9 MiB final receipt recovered with same record, 9 chunks, 1 completion")
            for width in (1440, 390):
                for lost in (False, True):
                    private = pdf.with_name(f"private-{width}-{lost}.pdf")
                    private.write_bytes(pdf.read_bytes())
                    check_reselect(browser, base, private, chat=False, lose_receipt=lost, private_width=width)
                    print(width, "private file-only option restored", "receipt" if lost else "chunk")
            check_account_change(browser, base)
            print("401 locked both tabs, stopped late writes and kept both originals for owner-only manual retry")
            browser.close()
    finally:
        _stop_ephemeral_orbit(proc, scratch)


if __name__ == "__main__":
    main()
