"""Exercise public progress settings without sharing a link outside the test browser."""
import os
from contextlib import closing
from pathlib import Path
from urllib.parse import urlsplit

from playwright.sync_api import expect, sync_playwright

from verify_work_actions import PROJECTS, VIEWS, capture, fixture, select_project
from ui_viewport_gate import _start_ephemeral_orbit, _stop_ephemeral_orbit


def review(browser, origin, db, width, height, locale, skin, theme):
    session, csrf, pid = fixture(browser, origin, db)
    profile = dict(viewport={"width": width, "height": height}, is_mobile=width < 500,
                   has_touch=width < 500, reduced_motion="reduce", locale=locale, service_workers="block")
    label = f"{width}-{locale}"
    with closing(browser.new_context(storage_state=session, **profile)) as account, closing(browser.new_context(**profile)) as visitor:
        headers = {"X-Orbit-CSRF": csrf}
        assert account.request.patch(origin + "/api/me/preferences", headers=headers,
                                     data=dict(locale=locale, theme=theme, skin=skin)).ok
        task = next(t for t in account.request.get(origin + "/api/state").json()["tasks"] if t["project_id"] == pid)
        task_url = f"{origin}/api/tasks/{task['id']}"
        assert account.request.post(task_url + "/comments", headers=headers, data={"body": "not-on-portal"}).ok
        assert account.request.patch(task_url, headers=headers, data={"notes_md": "not-on-portal"}).ok
        errors = []
        page = account.new_page()
        guest = visitor.new_page()
        for p in (page, guest):
            p.set_default_timeout(6000)
            p.on("pageerror", lambda e: errors.append(str(e)))
            p.on("response", lambda r: errors.append((r.status, urlsplit(r.url).path)) if r.status >= 400 else None)
        page.goto(origin + "/#work")
        select_project(page, PROJECTS[locale])

        def press(node):
            node.tap() if width < 500 else node.click()

        press(page.locator(".work-share-btn"))
        dialog = page.locator(".share-modal")
        live = dialog.locator(".share-live .switch-ctl")
        url = dialog.locator(".share-link input")
        save = dialog.locator(".share-save")
        code = dialog.locator(".share-pass input")

        def commit():
            with page.expect_response("**/api/projects/*/share") as result:
                press(save)
            assert result.value.ok
            expect(save).to_be_disabled()
            expect(dialog.locator(".share-save .work-spin")).to_have_count(0)

        press(live)
        expect(url).to_have_count(0)
        press(dialog.locator(".share-rows .switch-ctl").last)
        commit()
        expect(url).to_be_visible()
        link = url.input_value()
        with guest.expect_response("**/api/public/project/*") as response:
            guest.goto(link)
        assert "not-on-portal" not in response.value.text()
        count = guest.locator(".pp-comments")
        expect(count).to_have_text("1")
        count.scroll_into_view_if_needed()
        box = count.bounding_box()
        assert box and box["x"] > 0 and box["x"] + box["width"] <= width
        capture(guest, label, "count")
        code.fill("demo-password")
        expect(url).to_have_count(0)
        expect(dialog.locator("a[href]")).to_have_count(0)
        capture(page, label, "pending")
        commit()
        expect(url).to_be_visible()
        guest.reload()
        expect(guest.locator('input[type="password"]')).to_be_visible()
        expect(count).to_have_count(0)
        press(live)
        commit()
        expect(url).to_have_count(0)
        press(live)
        expect(url).to_have_count(0)
        commit()
        expect(url).to_be_visible()
        assert url.input_value() != link
        public = origin + "/api/public/project/" + link.split("?project=")[-1]
        assert visitor.request.get(public).status == 404
        assert not errors, errors
        print(label, "comments count only, unsaved copy blocked, locked, retired URL not reused OK", flush=True)


if __name__ == "__main__":
    with sync_playwright() as pw, closing(pw.chromium.launch(channel="chrome", headless=True,
            args=["--disable-background-networking", "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1"])) as browser:
        for size, style in zip(VIEWS, [("zh", "companion", "light"), ("en", "minimal", "dark"),
                                       ("zh", "minimal", "dark"), ("en", "companion", "light")]):
            origin, process, directory = _start_ephemeral_orbit()
            try:
                review(browser, origin, Path(directory.name) / "orbit.db", *size, *style)
            finally:
                _stop_ephemeral_orbit(process, directory)
