"""Exercise same-tab recovery, lost writes and editor changes using isolated ledgers."""
from contextlib import closing
import os
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory

from playwright.sync_api import expect, sync_playwright

from verify_account_session import sign_out
from verify_history_sync import register
from verify_workspace_sync import ROOT, server


def verify(browser, origin, dbfile, width, height):
    phone = width < 500
    with closing(browser.new_context(viewport={"width": width, "height": height}, is_mobile=phone,
                 has_touch=phone, reduced_motion="reduce", service_workers="block")) as ctx, closing(
            browser.new_context()) as owner:
        user = f"writer{width}"
        api = register(ctx, origin, user, "zh" if phone else "en")
        admin = register(owner, origin, f"buddy{width}", "zh")
        api("me/preferences", "PATCH", skin="minimal" if phone else "companion", theme="light" if phone else "dark")
        uid = api("state")["user"]["id"]
        lid = admin("ledgers", "POST", name="Shared ride", kind="shared")["id"]
        with closing(sqlite3.connect(dbfile)) as db, db:
            db.execute("INSERT INTO ledger_participants(ledger_id,user_id,member_key,display_name,role,is_virtual,created_at) "
                       "VALUES(?,?,?,?,'editor',0,1)", (lid, uid, user, user))
        page = ctx.new_page()
        errors, writes = [], []
        page.set_default_timeout(7000)
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.on("request", lambda r: writes.append(r.post_data_json) if r.method == "POST"
                and r.url.endswith("/entries") else None)
        page.goto(origin + "/#ledger")
        form = page.locator("form.ledger-panel")
        title = form.locator("input[id$='-title']")
        amount = form.locator("input[id$='-amount']")
        note = form.locator("textarea")
        save = form.locator(".ledger-save")
        personal = page.locator(".ledger-book-toolbar .entity-pill").filter(has_not_text="Shared ride").first
        shared = page.locator(".ledger-book-toolbar .entity-pill").filter(has_text="Shared ride")

        def press(el):
            el.tap() if phone else el.click()

        def role(name):
            with closing(sqlite3.connect(dbfile)) as db, db:
                assert db.execute("UPDATE ledger_participants SET role=? WHERE ledger_id=? AND user_id=?",
                                  (name, lid, uid)).rowcount == 1
            with page.expect_response("**/api/state*"):
                page.evaluate("() => { window.dispatchEvent(new Event('pagehide')); window.dispatchEvent(new Event('pageshow')); }")
            page.wait_for_timeout(120)

        def shot(label, focus):
            if folder := os.getenv("ORBIT_ACCEPTANCE_DIR"):
                focus.evaluate("e=>e.scrollIntoView({block:'center',behavior:'instant'})")
                page.screenshot(path=Path(folder) / f"{width}-{label}.png", animations="disabled")
                assert focus.evaluate("""e => e.scrollWidth<=e.clientWidth+1 && e.getBoundingClientRect().right<=innerWidth+1""")

        keep = form.locator(".ledger-tab input")
        saved = form.locator('[data-tab="saved"]')
        storage = "()=>Object.keys(sessionStorage).filter(k=>k.startsWith('orbit.ledger.tab.')).length"
        prefix = "**/api/ledgers/*/entries"
        def check(scene):
            assert not errors, errors
            print(width, "PASS", scene, flush=True)

        def enter():
            title.fill("Private transfer")
            amount.fill("84.05")
            press(form.locator(".entry-note-toggle"))
            note.fill("Private note only")

        def recovered():
            expect(title).to_have_value("Private transfer")
            expect(amount).to_have_value("84.05")
            expect(note).to_have_value("Private note only")
            expect(keep).to_be_checked()
            expect(saved).to_be_visible()

        def allow():
            press(keep)
            expect(saved).to_be_visible()
            assert page.evaluate(storage)==1
            assert not page.evaluate("""()=>[sessionStorage, localStorage].some(s=>Object.values(s).some(
                value=>value.includes('Private transfer')||value.includes('Private note only')))""")

        press(shared)
        enter()
        assert not page.evaluate(storage)
        expect(keep).not_to_be_checked()
        page.reload()
        expect(title).to_have_value("")
        check("memory by default")
        enter()
        allow()
        press(personal)
        expect(title).to_have_value("")
        role("viewer")
        assert not page.evaluate(storage)
        press(shared)
        expect(page.locator(".ledger-view-only")).to_be_visible()
        role("editor")
        expect(title).to_have_value("")
        expect(note).to_have_count(0)
        check("detached draft revoked, permission regained")
        enter()
        allow()
        role("viewer")
        expect(form).to_have_count(0)
        role("editor")
        expect(title).to_have_value("")
        expect(note).to_have_count(0)
        assert not page.evaluate(storage)
        check("visible draft wiped on downgrade")
        ctx.set_offline(True)
        expect(save).to_be_disabled()
        enter()
        amount.press("Enter")
        expect(amount).to_be_enabled()
        assert not writes
        allow()
        note.fill("Intermediate")
        note.fill("Private note only")
        expect(saved).to_be_visible()
        shot("offline",keep)
        assert not writes
        ctx.set_offline(False)
        expect(save).to_be_enabled()
        page.reload()
        recovered()
        shot("restored",keep)
        assert not writes
        check("offline edits and explicit encrypted restore without write")
        press(keep)
        assert not page.evaluate(storage)
        page.reload()
        expect(title).to_have_value("")
        check("uncheck discards only tab copy")

        # A previously blank page should not assume an earlier tab's data.
        enter()
        allow()
        second = ctx.new_page()
        second.goto(origin + "/#ledger")
        expect(second.locator("form.ledger-panel input[id$='-title']")).to_have_value("")
        assert not second.evaluate(storage)
        second.close()
        check("separate tab private")
        page.goto(origin + "/#triage")
        page.reload()
        expect(page.locator(".today-page")).to_be_visible()
        sign_out(page)
        expect(page.locator(".session-actions .btn.danger")).to_be_visible()
        press(page.locator(".session-actions .btn:not(.danger)"))
        page.goto(origin + "/#ledger")
        recovered()
        check("sign-out warns even without reopening saved book")
        # Change the roster server-side between selecting a split and posting.
        # Allow the scheduled refresh after the operation.
        admin(f"ledgers/{lid}/participants","POST", display_name="New friend", role="viewer", require_new=True)
        expect(form.locator(".workflow-hint button")).to_be_visible(timeout=11000)
        expect(save).to_be_disabled()
        expect(form.locator(".ledger-chip.is-active", has_text="New friend")).to_have_count(0)
        expect(saved).to_be_visible()
        page.reload()
        recovered()
        expect(form.locator(".workflow-hint button")).to_be_visible()
        expect(save).to_be_disabled()
        expect(form.locator(".ledger-chip.is-active", has_text="New friend")).to_have_count(0)
        shot("members",form.locator(".workflow-hint"))
        press(form.locator(".workflow-hint button"))
        expect(save).to_be_enabled()
        check("roster change before reload requires review")

        def swap(route):
            admin(f"ledgers/{lid}/participants", "POST", display_name="During write", role="viewer", require_new=True)
            route.continue_()

        page.route(prefix, swap, times=1)
        with page.expect_response(prefix) as response:
            press(save)
        assert response.value.status == 409 and len(writes) == 1
        assert not next(b for b in admin("state")["ledgers"] if b["id"] == lid)["entries"]
        expect(form.locator(".workflow-hint button")).to_be_visible()
        expect(save).to_be_disabled()
        expect(form.locator(".ledger-chip.is-active", has_text="During write")).to_have_count(0)
        expect(form.locator(".ledger-chip", has_text="During write").first).to_be_visible()
        recovered()
        press(form.locator(".workflow-hint button"))
        expect(save).to_be_enabled()
        check("changed between tap and server refused, preserved fields")
        writes.clear()

        # API committed but neither its response nor the first receipt arrived.
        def drop(route):
            reply=route.fetch()
            assert reply.ok, reply.status
            route.fulfill(status=502,json={"detail":"fixture"})
        page.route(prefix, drop, times=1)
        page.route(prefix+"/receipt",lambda r:r.abort("failed"), times=1)
        press(save)
        expect(form.locator(".ledger-recheck")).to_be_visible()
        expect(amount).to_be_disabled()
        expect(saved).to_be_visible()
        assert len(writes)==1 and len(writes[0]["participant_ids"])==4
        assert len(writes[0]["beneficiaries"])==2
        shot("unknown",form.locator(".ledger-recheck"))
        page.reload()
        expect(form.locator(".ledger-recheck")).to_have_count(0)
        expect(title).to_be_enabled()
        expect(title).to_have_value("")
        expect(page.locator(".ledger-entry-link").filter(has_text="Private transfer")).to_be_visible()
        assert not page.evaluate(storage) and len(writes)==1
        record = next(b for b in admin("state")["ledgers"] if b["id"]==lid)
        assert len(record["entries"])==1 and record["entries"][0]["amount"]==84.05
        check("lost receipt resolves once after reload")

        # An untitled estimate keeps its original localized label when a
        # failed submission is retried from a different display language.
        press(form.locator('[data-stage="estimate"]'))
        amount.fill("63.75")
        page.route(prefix, drop, times=1)
        page.route(prefix + "/receipt", lambda r: r.abort("failed"), times=1)
        press(save)
        expect(form.locator(".ledger-recheck")).to_be_visible()
        if phone:
            press(page.locator(".topbar-more-btn"))
            press(page.locator('[data-action="lang"]'))
        else:
            press(page.locator(".top-pill.lang"))
        expect(save).to_contain_text("Retry saving" if phone else "重试保存")
        with page.expect_response(prefix, timeout=4000):
            press(save)
        expect(amount).to_have_value("")
        assert len(writes) == 3 and writes[-1] == writes[-2]
        record = next(b for b in admin("state")["ledgers"] if b["id"] == lid)
        assert len(record["entries"]) == 2
        check("language switch kept one pending estimate")

        title.fill("Still here")
        amount.fill("7.25")
        allow()
        page.evaluate("""()=>{const k=Object.keys(sessionStorage).find(k=>k.startsWith('orbit.ledger.tab.'));
                              sessionStorage.setItem(k,'damaged');}""")
        page.reload()
        expect(title).to_be_enabled()
        expect(title).to_have_value("")
        assert not page.evaluate(storage)
        check("corrupt copy ignored")

        title.fill("On device")
        amount.fill("9.11")
        allow()
        page.evaluate("localStorage.setItem('orbit.device.no-cache', '1')")
        page.reload()
        expect(title).to_have_value("")
        title.fill("Temporary copy")
        expect(keep).to_have_count(0)
        assert not page.evaluate(storage) and len(writes) == 3
        check("temporary device cannot restore or retain")


if __name__ == "__main__":
    dist = Path(os.getenv("ORBIT_ACCEPTANCE_DIST", ROOT / "web/dist"))
    with TemporaryDirectory() as tmp, server(dist, Path(tmp)) as origin, sync_playwright() as pw, closing(
            pw.chromium.launch(channel="chrome", headless=True)) as browser:
        for size in ((1440, 900), (390, 844)):
            verify(browser, origin, Path(tmp) / "db/orbit.db", *size)
