"""Close a booking review during a real submit, then open a fresh tab.

Run .venv/bin/python scripts/verify_booking_recovery.py against a local web
build. ORBIT_ACCEPTANCE_DIST selects the bundle, ORBIT_ACCEPTANCE_DIR keeps
screenshots. Uses disposable accounts and only the loopback server.
"""
from contextlib import closing
from datetime import date, timedelta
import os
from pathlib import Path
import re
import sqlite3
import tempfile

from playwright.sync_api import expect, sync_playwright

from verify_attachment_review import IMAGE, STAY
from verify_history_sync import register
from verify_workspace_sync import ROOT, server


def exercise(ctx, other, origin, db, width):
    mobile = width == 390
    locale = "zh" if mobile else "en"
    user = f"traveler{width}"
    client = register(ctx, origin, user, locale)
    owner = register(other, origin, f"owner{width}", locale)
    client("me/preferences", "PATCH", trip_document_visibility="shared",
           skin="companion" if mobile else "minimal", theme="light" if mobile else "dark")
    start = date.fromisoformat(client("state")["today"])
    name = "一起旅行" if mobile else "Shared trip"

    def trip(api, title):
        return api("projects", "POST", domain="trip", name=title, start_date=start.isoformat(),
                   end_date=(start + timedelta(days=5)).isoformat())["id"]

    mine = trip(client, "个人行程" if mobile else "Personal trip")
    shared = trip(owner, name)
    owner(f"projects/{shared}/members", "POST", username=user, role="editor")
    api = origin + f"/api/trips/{shared}/ingest/"
    commit = api + "commit-batch"
    errors, writes, previews = [], [], []

    def guard(route):
        req = route.request
        if not req.url.startswith(origin + "/"):
            return route.abort()
        if req.method in ("PUT", "POST", "PATCH") and re.search(r"/api/(?:notifications/test-|pwa/push/|chat/)", req.url):
            errors.append("unexpected external delivery")
            return route.abort()
        route.continue_()

    def observe(req):
        if req.url.endswith("/ingest/commit-batch"):
            assert req.url == commit
            writes.append(req.post_data_json)
        if req.url.endswith("/ingest/parse"):
            previews.append(req.url)

    ctx.route("**/*", guard)
    ctx.on("request", observe)
    ctx.set_default_timeout(8000)

    def today():
        p = ctx.new_page()
        p.on("pageerror", lambda error: errors.append(str(error)))
        p.goto(origin + "/#triage")
        expect(p.locator(".today-heading-actions button").first).to_be_visible()
        return p

    def press(button):
        button.tap() if mobile else button.click()

    def capture(page, tag):
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
        if dest := os.getenv("ORBIT_ACCEPTANCE_DIR"):
            Path(dest).mkdir(parents=True, exist_ok=True)
            page.screenshot(path=Path(dest) / f"{width}-{tag}.png", animations="disabled")

    def quick(page, text="", filename=None):
        press(page.locator(".today-heading-actions button").first)
        panel = page.locator(".input-capture")
        source = panel.locator("textarea").first
        expect(source).to_be_enabled()
        expect(source).to_have_value(text)
        if filename:
            expect(panel.locator(".import-shot-meta")).to_contain_text(filename)
        else:
            expect(panel.locator(".import-shot-meta")).to_have_count(0)
        return panel

    def preview(page, panel):
        submit = panel.locator("button.primary").last
        press(submit)
        target = panel.locator(".input-route .select-btn").nth(1)
        expect(target).to_be_visible()
        if name not in target.inner_text():
            press(target)
            press(page.get_by_role("option", name=name, exact=True))
        expect(panel.locator('input[value="private"]')).to_be_checked()
        with page.expect_response(api + "parse") as parsed:
            press(submit)
        assert parsed.value.ok and parsed.value.request.post_data_json["stage_id"]
        dialog = page.get_by_role("dialog")
        expect(dialog.locator(".trip-import-destination").first).to_contain_text(name)
        expect(dialog.locator('input[value="private"]')).to_be_checked()
        return dialog

    def confirm(dialog):
        return dialog.get_by_role("button", name=re.compile("确认写入|加入行程|Add to trip|Add booking", re.I))

    def interrupt(page, button, *, sent=True, before_reply=None):
        def drop(route):
            if sent:
                response = route.fetch()
                assert response.status == 201, response.status
            if before_reply:
                before_reply()
            route.abort("failed")

        page.route(commit, drop, times=1)
        # The first tab's immediate read-back can fail on the same broken
        # connection. The replacement tab receives ordinary status responses.
        page.route(origin + "/api/creation-receipts/status", lambda route: route.abort("failed"))
        with page.expect_event("requestfailed", predicate=lambda req: req.url == commit):
            press(button)
        page.close()

    def check(documents, items):
        rows = db.execute("SELECT project_id, original_name, visibility FROM trip_documents "
                          "WHERE project_id IN (?,?) ORDER BY rowid", (mine, shared)).fetchall()
        assert rows == [(shared, doc, "private") for doc in documents], rows
        assert not owner(f"trips/{shared}/hub")["documents"]
        records = db.execute("SELECT project_id, id FROM trip_items WHERE project_id IN (?,?) ORDER BY rowid",
                             (mine, shared)).fetchall()
        assert len(records) == items and all(r[0] == shared for r in records), records
        return records[-1][1] if records else None

    def review(page, panel, text, filename, correction=None):
        panel.locator("textarea").first.fill(text)
        panel.locator("input[type=file][accept*='application/pdf']").set_input_files({**IMAGE, "name": filename})
        dialog = preview(page, panel)
        expect(dialog.locator(".draft-box")).to_have_count(1 if correction else 0)
        if correction:
            dialog.locator(".draft-box input").first.fill(correction)
        return dialog

    def receipt(page, result, tag):
        notice = page.locator('.save-recovery[data-kind="booking"]')
        expect(notice).to_have_attribute("data-result", result)
        expect(notice).to_be_visible()
        # The save marker must not put the private file name, confirmed
        # booking fields or unsubmitted note into localStorage as clear text.
        marker = page.evaluate("key => localStorage.getItem(key)", "orbit.save.pending." + writes[-1]["request_id"])
        assert marker and not any(secret in marker for secret in (
            "SR-77", "湖畔酒店", "去小店取包裹", ".png", writes[-1]["stage_id"],
        ))
        assert notice.evaluate("el => el.scrollWidth <= el.clientWidth + 1")
        for button in notice.locator("button").all():
            rect = button.bounding_box()
            assert rect and 0 <= rect["x"] and rect["x"] + rect["width"] <= width + 1, rect
            assert not mobile or rect["height"] >= 40, rect
        capture(page, tag)
        return notice

    def open_saved(tag, item=None):
        page = today()
        notice = receipt(page, "saved", tag)
        press(notice.locator("button").first)
        expect(notice).to_be_hidden()
        if item is not None:
            expect(page.locator(f'[data-trip-item-id="{item}"]:focus')).to_be_visible()
        else:
            expect(page.locator(".trip-doc-preview-box a[download]")).to_have_attribute("download", "private-with-note.png")
            capture(page, "original")
        page.close()

    # Correcting a misread order number is significant. Re-importing the stale
    # source used to add a second stay, even though the document was deduped.
    page = today()
    documents = [IMAGE["name"]]
    dialog = review(page, quick(page), STAY, documents[0], "SR-773")
    interrupt(page, confirm(dialog))
    item = check(documents, 1)
    assert db.execute("SELECT code_badge FROM trip_items WHERE id=?", (item,)).fetchone()[0] == "SR-773"
    open_saved("saved", item)
    page = today()
    panel = quick(page)
    assert len(writes) == 1
    check(documents, 1)
    capture(page, "cleared")
    print(width, "PASS lost response, reopened precise corrected booking, source cleared, no duplicate", flush=True)

    note = "去小店取包裹，这段未分享"
    documents.append("private-with-note.png")
    dialog = review(page, panel, note, documents[-1])
    if mobile:
        dialog.locator("textarea").first.fill("")  # clearing the preview should not discard the source
    interrupt(page, dialog.get_by_role("button", name="只存凭证" if mobile else "Save file only", exact=True))
    assert not writes[-1]["items"] and note not in str(writes[-1])
    check(documents, 1)
    open_saved("file-only")
    page = today()
    panel = quick(page, note)
    capture(page, "note-kept")
    assert len(writes) == 2
    print(width, "PASS file-only recovery retained the unpublished note and cleared the attachment", flush=True)

    # Keep a second editor open before submission. Edit the original while
    # the first tab has sent its data but has not received the server result.
    text = STAY.replace("702", "703")
    documents.append("two-tabs.png")
    dialog = review(page, panel, text, documents[-1], "SR-774")
    second = today()
    editor = quick(second, text, documents[-1])
    newer = "Next note in a different tab"

    replacement = "another-trip.png"

    def edit():
        editor.locator("textarea").first.fill(newer)
        press(editor.locator(".import-shot-bar button"))
        editor.locator("input[type=file][accept*='application/pdf']").set_input_files({**IMAGE, "name": replacement})
        expect(editor.locator(".import-shot-meta")).to_contain_text(replacement)
        expect(editor.get_by_text("已自动暂存到本机" if mobile else "Autosaved on device", exact=True)).to_be_visible()

    interrupt(page, confirm(dialog), before_reply=edit)
    second.close()
    item = check(documents, 2)
    open_saved("second-tab", item)
    page = today()
    panel = quick(page, newer, replacement)
    assert len(writes) == 3
    capture(page, "newer-edit-kept")
    press(panel.locator(".import-shot-bar button"))
    print(width, "PASS second-tab text and replacement image survived the first tab's recovered receipt", flush=True)

    # Here no request reached the server. Opening the retry view must never
    # submit or reparse the order. Only the final intentional click can write.
    dialog = review(page, panel, STAY.replace("702", "704"), "unsent.png", "SR-775")
    interrupt(page, confirm(dialog), sent=False)
    check(documents, 2)
    page = today()
    notice = receipt(page, "unknown", "unsent")
    press(notice.locator(".booking-resume"))
    dialog = page.get_by_role("dialog")
    retry = dialog.get_by_role("button", name="重试写入" if mobile else "Retry save", exact=True)
    expect(retry).to_be_enabled()
    expect(dialog).to_contain_text("SR-775")
    capture(page, "resume")
    check(documents, 2)
    assert len(writes) == len(previews) == 4
    with page.expect_response(commit) as retried:
        press(retry)
    assert retried.value.ok and len(writes) == 5 and writes[-1] == writes[-2]
    expect(dialog).to_be_hidden()
    page.close()
    page = today()
    quick(page)
    expect(page.locator(".save-recovery")).to_have_count(0)
    documents.append("unsent.png")
    item = check(documents, 3)
    assert db.execute("SELECT code_badge FROM trip_items WHERE id=?", (item,)).fetchone()[0] == "SR-775"
    assert len(writes) == 5 and len(previews) == 4 and not errors, errors
    print(width, "PASS unsent stayed pending, manual retry used the exact same ID and edits once", flush=True)


if __name__ == "__main__":
    dist = Path(os.getenv("ORBIT_ACCEPTANCE_DIST", ROOT / "web/dist"))
    with tempfile.TemporaryDirectory() as tmp, server(dist, Path(tmp)) as origin, sync_playwright() as pw:
        with closing(sqlite3.connect((Path(tmp) / "db/orbit.db").as_uri() + "?mode=ro", uri=True)) as db, closing(
            pw.chromium.launch(channel="chrome", args=[
                "--disable-background-networking", "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1"
            ])
        ) as browser:
            for width, height in [(390, 844), (1440, 900)]:
                with closing(browser.new_context(
                    viewport={"width": width, "height": height}, has_touch=width < 500, is_mobile=width < 500,
                    user_agent=pw.devices["iPhone 13"]["user_agent"] if width < 500 else None,
                    service_workers="block", reduced_motion="reduce", locale="zh-CN" if width < 500 else "en-US",
                )) as ctx, closing(browser.new_context(service_workers="block")) as other:
                    exercise(ctx, other, origin, db, width)
