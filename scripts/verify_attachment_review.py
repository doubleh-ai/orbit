"""Today → Quick Import → booking review, with real isolated Chrome accounts.

Run .venv/bin/python scripts/verify_attachment_review.py with a local web build.
ORBIT_ACCEPTANCE_DIST selects a build. ORBIT_ACCEPTANCE_DIR keeps screenshots.
No live recognition, real itinerary, notification or external delivery.
"""
from base64 import b64encode
from contextlib import closing
from datetime import date, timedelta
import os
from pathlib import Path
import re
import sqlite3
import tempfile

from playwright.sync_api import expect, sync_playwright

from verify_guest_trip_writes import STUB
from verify_history_sync import register
from verify_workspace_sync import ROOT, server

IMAGE = {**STUB, "name": "private-receipt.png"}
STAY = "湖畔酒店 确认号 #SR-702 入住 15:00 退房 11:00 Day 3 1晚"
# The embedded text passes through the real PDF stream parser, not a mocked API.
PDF = {
    "name": "boarding.pdf", "mimeType": "application/pdf",
    "buffer": b"%PDF-1.4\n1 0 obj\n<< /Length 38 >>\nstream\n"
              b"BT (QA303 CTS 10:00 - NRT 11:30) Tj ET\nendstream\nendobj\n%%EOF",
}


def paste(field, *files, text=""):
    return field.evaluate("""(el, {files, text}) => {
        const data = new DataTransfer();
        if (text) data.setData("text/plain", text);
        for (const file of files) {
            const bytes = Uint8Array.from(atob(file.content), c => c.charCodeAt(0));
            data.items.add(new File([bytes], file.name, {type: file.mimeType}));
        }
        return !el.dispatchEvent(new ClipboardEvent("paste", {clipboardData:data, bubbles:true, cancelable:true}));
    }""", {"text": text, "files": [{"name": f["name"], "mimeType": f["mimeType"],
                                     "content": b64encode(f["buffer"]).decode()} for f in files]})


def exercise(ctx, other, origin, db, width):
    mobile = width < 500
    language = "zh" if mobile else "en"
    username = f"traveler{width}"
    client = register(ctx, origin, username, language)
    owner = register(other, origin, f"other{width}", language)
    # Even when the usual upload preference is shared, selecting a new file
    # through Today requires a fresh visibility decision.
    client("me/preferences", "PATCH", trip_document_visibility="shared",
           skin="companion" if mobile else "minimal", theme="light" if mobile else "dark")
    start = date.fromisoformat(client("state")["today"])
    name = "一起旅行" if mobile else "Shared trip"
    mine = "个人行程" if mobile else "Personal trip"

    def make(api, title):
        return api("projects", "POST", domain="trip", name=title, start_date=start.isoformat(),
                   end_date=(start + timedelta(days=5)).isoformat())["id"]

    private = make(client, mine)
    shared = make(owner, name)
    owner(f"projects/{shared}/members", "POST", username=username, role="editor")
    parse_url = origin + f"/api/trips/{shared}/ingest/parse"
    commit_url = origin + f"/api/trips/{shared}/ingest/commit-batch"
    errors, requests, lost = [], [], []

    def guard(route):
        req = route.request
        if not req.url.startswith(origin + "/"):
            return route.abort()
        if req.method in ("POST", "PUT", "PATCH"):
            if re.search(r"/api/(?:notifications/test-|pwa/push/|chat/)", req.url):
                errors.append("unexpected external delivery")
                return route.abort()
            if "/api/trips/" in req.url:
                requests.append(req.url)
        route.continue_()

    ctx.route("**/*", guard)
    ctx.set_default_timeout(7000)
    page = ctx.new_page()
    page.on("pageerror", lambda err: errors.append(str(err)))
    panel = page.locator(".input-capture")
    source = panel.locator("textarea").first
    file = panel.locator("input[type=file][accept*='application/pdf']")
    next_step = panel.locator("button.primary").last
    target = panel.locator(".input-route .select-btn").nth(1)
    dialog = page.get_by_role("dialog")
    cards = dialog.locator(".draft-box")
    confirm = dialog.get_by_role("button", name=re.compile("确认写入|加入行程|Add to trip|Add booking", re.I))
    cancel = dialog.get_by_role("button", name="取消" if mobile else "Cancel", exact=True)
    retry = dialog.get_by_role("button", name="重试写入" if mobile else "Retry save", exact=True)

    def press(el):
        el.tap() if mobile else el.click()

    def capture(stage):
        assert page.evaluate("""() => [...document.querySelectorAll('html,.modal,.trip-import-form,.draft-box')]
            .every(el => !el.clientWidth || el.scrollWidth <= el.clientWidth + 1)"""), (width, stage)
        if stage in ("parse-retry", "document-only", "access-lost"):
            assert not page.locator(".toast:visible").count(), (width, stage, page.locator(".toast").all_text_contents())
        if dest := os.environ.get("ORBIT_ACCEPTANCE_DIR"):
            Path(dest).mkdir(parents=True, exist_ok=True)
            page.screenshot(path=Path(dest) / f"{width}-{stage}.png", animations="disabled")

    def original_access(panel, value):
        radio = panel.locator(f'input[type=radio][value={value}]')
        if not radio.is_checked():
            press(radio)
        expect(radio).to_be_checked()

    def open_today(text=""):
        page.goto(origin + "/#triage")
        press(page.locator(".today-heading-actions button").first)
        expect(source).to_be_enabled()
        expect(source).to_have_value(text)

    def destination():
        press(next_step)
        expect(target).to_be_visible()
        if name not in target.inner_text():
            press(target)
            press(page.get_by_role("option", name=name, exact=True))
        expect(target).to_contain_text(name)

    def preview():
        with page.expect_response(parse_url) as parsing:
            press(next_step)
        response = parsing.value
        assert response.ok, response.status
        data = response.request.post_data_json
        assert data.get("stage_id") and not data.get("vault_doc_id")
        expect(dialog.locator(".trip-import-destination").first).to_contain_text(name)
        # The original belongs to Quick Import. A failed photo may offer retry,
        # but the trip review must never expose a control to remove that file.
        expect(dialog.locator(".import-shot-bar button:not(.upload-job-action)")).to_have_count(0)
        return data["stage_id"]

    def check(expected, item_count):
        # DB checks catch private writes that the second user cannot see in the hub.
        docs = db.execute("SELECT project_id, original_name, visibility, trip_item_id, id FROM trip_documents "
                          "WHERE project_id IN (?,?) ORDER BY rowid", (private, shared)).fetchall()
        items = db.execute("SELECT project_id, id FROM trip_items WHERE project_id IN (?,?)", (private, shared)).fetchall()
        assert len(items) == item_count and all(row[0] == shared for row in items), items
        assert [(row[0], row[1], row[2], row[3] is not None) for row in docs] == [
            (shared, data["name"], access, linked) for data, access, linked in expected
        ], docs
        assert all((shared, row[3]) in items for row in docs if row[3] is not None)
        visible = owner(f"trips/{shared}/hub")["documents"]
        assert {doc["id"] for doc in visible} == {row[4] for row in docs if row[2] == "shared"}
        for row, (data, access, _) in zip(docs, expected, strict=True):
            url = origin + f"/api/trips/{shared}/documents/{row[4]}/file"
            assert ctx.request.get(url).body() == data["buffer"]
            response = other.request.get(url)
            if access == "private":
                assert response.status == 404
            else:
                assert response.ok and response.body() == data["buffer"]

    def lose_reply(route):
        response = route.fetch()
        assert response.ok, response.status
        lost.append((route.request.post_data_json, response.json()))
        route.abort("failed")

    def interrupted_save(button, stage, expected, item_count, screenshot):
        # Lose the immediate read-only receipt as well, to exercise explicit retry.
        page.route("**/api/creation-receipts/status", lambda route: route.abort("failed"), times=1)
        page.route(commit_url, lose_reply, times=1)
        press(button)
        expect(retry).to_be_enabled()
        check(expected, item_count)
        capture(screenshot)
        with page.expect_response(commit_url) as retried:
            press(retry)
        response = retried.value
        assert response.ok and lost.pop() == (response.request.post_data_json, response.json())
        assert response.request.post_data_json["stage_id"] == stage
        expect(dialog).to_be_hidden()
        check(expected, item_count)
        return response.request.post_data_json

    # Simulate a clipboard permission prompt that resolves only after the
    # user closed the old sheet, reopened it, and started a different note.
    open_today()
    source.fill("first local thought")
    page.evaluate("""() => Object.defineProperty(navigator, 'clipboard', {
        configurable:true, value:{read: () => new Promise(resolve => {
            window.finishRead = () => resolve([{types:['text/plain'],
                getType: async () => new Blob(['DELAYED PRIVATE TEXT'])}]);
        })}
    })""")
    press(panel.get_by_role("button", name=re.compile(r"读取剪贴板|clipboard", re.I)))
    page.keyboard.press("Escape")
    expect(dialog).to_be_hidden()
    open_today("first local thought")
    source.fill("new unrelated note")
    page.evaluate("""async () => {
        window.finishRead();
        delete navigator.clipboard;
        await new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)));
    }""")
    expect(source).to_have_value("new unrelated note")
    print(width, "delayed clipboard content did not enter a new note", flush=True)

    # An explicit "shared" selection in preview used to publish a real document
    # immediately. Cancel, refresh, then decide to keep this exact original private.
    source.fill(STAY)
    assert paste(source, PDF, IMAGE)
    expect(panel.locator(".import-shot-meta")).to_have_count(0)
    file.set_input_files(IMAGE)
    assert paste(source, PDF, text="unrelated second order")
    expect(panel.locator(".import-shot-meta")).to_contain_text(IMAGE["name"])
    expect(source).to_have_value(STAY)
    destination()
    expect(panel.locator('input[value="private"]')).to_be_checked()
    original_access(panel, "shared")
    capture("initial-destination")
    check([], 0)
    unused_stage = preview()
    expect(cards).to_have_count(1)
    expect(dialog.locator("textarea")).to_have_value(STAY)
    check([], 0)
    capture("unpublished")
    with page.expect_response(origin + f"/api/trips/{shared}/ingest/stage/{unused_stage}") as discarded:
        press(cancel)
    assert discarded.value.ok and discarded.value.request.method == "DELETE"
    expect(dialog).to_be_hidden()
    check([], 0)
    page.reload()
    open_today(STAY)
    expect(panel.locator(".import-shot-meta")).to_contain_text(IMAGE["name"])
    destination()
    original_access(panel, "private")
    confirmed_stage = preview()
    assert confirmed_stage != unused_stage
    expect(cards).to_have_count(1)
    check([], 0)
    expect(dialog.locator('input[value="private"]')).to_be_checked()
    note = cards.locator("input").last
    note.fill("Rechecked room type")
    capture("private-confirmation")
    # Replacing an imported source used to silently revert to the account's
    # shared default, clear the edited card, then leave the original draft.
    assert not dialog.locator('input[type="file"]:enabled').count()
    paste(dialog.locator("textarea").first, PDF)
    expect(note).to_have_value("Rechecked room type")
    expect(dialog.locator('input[value="private"]')).to_be_checked()
    expect(dialog.locator(".import-shot-meta")).to_contain_text(IMAGE["name"])
    private_file = [(IMAGE, "private", True)]
    interrupted_save(confirm, confirmed_stage, private_file, 1, "lost-reply")
    assert db.execute("SELECT meta_zh FROM trip_items WHERE project_id=?", (shared,)).fetchone()[0] == "Rechecked room type"
    print(width, "cancel, reload, private original, corrected booking and lost confirmation replay OK", flush=True)

    # Paste a PDF in another draft. Change destinations and check that opting
    # into sharing is not carried across targets. Parse once after an outage.
    open_today()
    expect(panel.locator(".import-shot-meta")).to_have_count(0)
    paste(source, PDF)
    expect(panel.locator(".import-shot-meta")).to_contain_text(PDF["name"])
    destination()
    original_access(panel, "shared")
    for project in (mine, name):
        press(target)
        press(page.get_by_role("option", name=project, exact=True))
    expect(panel.locator('input[value="private"]')).to_be_checked()
    original_access(panel, "shared")
    page.route(parse_url, lambda route: route.abort("failed"), times=1)
    press(next_step)
    reparse = dialog.get_by_role("button", name="重试" if mobile else "Retry", exact=True)
    expect(reparse).to_be_enabled()
    check(private_file, 1)
    capture("parse-retry")
    with page.expect_response(parse_url) as parsed:
        press(reparse)
    assert parsed.value.ok
    expect(cards).to_have_count(1)
    expect(cards.locator("input").first).to_have_value("QA303")
    check(private_file, 1)
    capture("pdf-confirmation")
    press(confirm)
    expect(dialog).to_be_hidden()
    saved = [*private_file, (PDF, "shared", True)]
    check(saved, 2)
    print(width, "pasted PDF, destination reset, parse failure and explicit sharing OK", flush=True)

    # With no gateway or usable text, a single pixel cannot prove any flight.
    open_today()
    blank = {**IMAGE, "name": "blank.png"}
    file.set_input_files(blank)
    destination()
    preview()
    failed = dialog.locator('.import-shot-bar[data-state="failed"][aria-label*="blank.png"]')
    expect(failed).to_be_visible()
    action = failed.locator("button.upload-job-action")
    expect(action).to_be_enabled()
    expect(action).to_have_accessible_name(re.compile(r"blank\.png.*" + ("重试" if mobile else "Retry")))
    expect(failed.locator(".upload-job-x")).to_have_count(0)
    only = dialog.get_by_role("button", name="只存凭证" if mobile else "Save file only", exact=True)
    expect(only).to_be_enabled()
    expect(cards).to_have_count(0)
    check(saved, 2)
    capture("document-only")
    press(only)
    expect(dialog).to_be_hidden()
    saved.append((blank, "private", False))
    check(saved, 2)
    print(width, "no invented flight, explicit file-only private save OK", flush=True)

    # "File only" does not submit the unrecognized note. Preserve it locally
    # even if a lost reply means the final click was "Retry save".
    open_today()
    note_text = "下一站去湖边小店提包裹，这段还没核对"
    note_image = {**IMAGE, "name": "voucher-with-note.png"}
    source.fill(note_text)
    file.set_input_files(note_image)
    destination()
    stage = preview()
    expect(only).to_be_enabled()
    expect(cards).to_have_count(0)
    saved.append((note_image, "private", False))
    payload = interrupted_save(only, stage, saved, 2, "lost-file-reply")
    assert not payload["items"] and note_text not in str(payload)
    assert note_text not in str(owner(f"trips/{shared}/hub"))
    page.reload()
    open_today(note_text)
    expect(panel.locator(".import-shot-meta")).to_have_count(0)
    capture("retained-note")
    print(width, "file-only replay left unpublished notes intact after refresh", flush=True)

    # Once write access is lost, a stale review cannot be routed to our own trip.
    source.fill(STAY)
    file.set_input_files({**IMAGE, "name": "after-revocation.png"})
    destination()
    original_access(panel, "shared")
    preview()
    expect(cards).to_have_count(1)
    # Adding a traveler between preview and save changes the audience. The
    # original review must expire even while the uploader can still write.
    with closing(ctx.browser.new_context(service_workers="block")) as third:
        guest = f"newguest{width}"
        register(third, origin, guest, language)
        owner(f"projects/{shared}/members", "POST", username=guest, role="viewer")
    with page.expect_response(commit_url) as stale:
        press(confirm)
    assert stale.value.status == 412
    expect(dialog.locator('input[value="private"]')).to_be_checked()
    expect(cards).to_have_count(0)
    expect(dialog.get_by_role("alert")).to_contain_text("可见范围已变化" if mobile else "access changed")
    check(saved, 2)
    capture("audience-changed")
    with page.expect_response(parse_url) as restarted:
        press(reparse)
    assert restarted.value.ok
    expect(cards).to_have_count(1)
    owner(f"projects/{shared}/members/{username}", "DELETE")
    page.evaluate("window.dispatchEvent(new Event('online'))")
    expect(dialog).to_be_hidden()
    open_today(STAY)
    expect(panel.locator(".import-shot-meta")).to_contain_text("after-revocation.png")
    press(next_step)
    expect(next_step).to_be_disabled()
    expect(target).not_to_contain_text(mine)
    capture("access-lost")
    assert not db.execute("SELECT 1 FROM trip_documents WHERE project_id=? OR original_name='after-revocation.png'", (private,)).fetchone()
    assert not db.execute("SELECT 1 FROM trip_items WHERE project_id=?", (private,)).fetchone()
    assert not errors, errors
    assert not [url for url in requests if url.endswith("/documents") or f"/trips/{private}/" in url], requests
    print(width, "lost access retained source and blocked writes to the fallback trip OK", flush=True)


if __name__ == "__main__":
    dist = Path(os.getenv("ORBIT_ACCEPTANCE_DIST", ROOT / "web/dist"))
    with tempfile.TemporaryDirectory() as tmp, server(dist, Path(tmp)) as origin, sync_playwright() as pw:
        with closing(sqlite3.connect((Path(tmp) / "db/orbit.db").as_uri() + "?mode=ro", uri=True)) as db, closing(
            pw.chromium.launch(channel="chrome", args=[
                "--disable-background-networking", "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1"
            ])
        ) as browser:
            for width, height in [(1440, 900), (390, 844)]:
                with closing(browser.new_context(
                    viewport={"width": width, "height": height}, has_touch=width < 500, is_mobile=width < 500,
                    user_agent=pw.devices["iPhone 13"]["user_agent"] if width < 500 else None,
                    service_workers="block", reduced_motion="reduce", locale="zh-CN" if width < 500 else "en-US",
                )) as ctx, closing(browser.new_context(service_workers="block")) as other:
                    exercise(ctx, other, origin, db, width)
