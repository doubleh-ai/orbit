"""Exercise local-only draft portability and trip version recovery in disposable Orbit."""
import base64
import json
import os
from pathlib import Path
from unittest.mock import patch

from playwright.sync_api import expect, sync_playwright

from ui_viewport_gate import _launch_browser, _start_ephemeral_orbit, _stop_ephemeral_orbit
from verify_assistant_tools import choose_files, open_tools

MESSAGE = "京都测试行程\n仅限草稿，不发送"
PNG = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="


def capture(page, name):
    folder = os.getenv("ORBIT_ACCEPTANCE_DIR")
    if folder:
        path = Path(folder) / f"{page.viewport_size['width']}-{name}.png"
        path.parent.mkdir(parents=True, exist_ok=True)
        page.screenshot(path=str(path), animations="disabled")


def check_layout(element):
    expect(element).to_be_visible()
    assert element.evaluate("""el => {
        const box = el.getBoundingClientRect();
        return box.left >= -1 && box.right <= innerWidth + 1 && el.scrollWidth <= el.clientWidth + 1;
    }""")


def open_chat(page):
    page.locator(".perch-stage:visible").first.click()
    box = page.locator(".dock-composer")
    expect(box.locator("textarea")).to_be_editable()
    return box


def open_import(page):
    page.locator(".today-heading-actions").get_by_role("button", name="快捷导入").click()
    dialog = page.locator(".input-capture")
    expect(dialog.locator("textarea")).to_be_editable()
    return dialog


def download(page):
    with page.expect_download() as event:
        page.get_by_role("button", name="下载草稿备份", exact=True).click()
    return event.value.path().read_bytes()


def export_draft(page):
    box = open_chat(page)
    box.locator("textarea").fill(MESSAGE)
    choose_files(page, {"name": "demo.png", "mimeType": "image/png", "buffer": base64.b64decode(PNG)})
    expect(box.locator(".dock-attachments > li[data-state=done]")).to_have_count(1)
    expect(box.locator('.chat-destination [role="status"]')).to_have_text("已自动暂存到本机")
    open_tools(box).get_by_role("button", name="核对后收录").click()
    dialog = page.locator(".input-capture")
    expect(dialog.locator("textarea")).to_have_value(MESSAGE)
    check_layout(dialog)
    capture(page, "export")
    data = download(page)
    assert json.loads(data) == {
        "format": "orbit-private-draft-v1", "text": MESSAGE,
        "files": [{"name": "demo.png", "type": "image/png", "data": PNG}],
    }
    return data


def import_draft(page, data):
    dialog = open_import(page)
    expect(dialog.locator("textarea")).to_have_value("")
    dialog.locator('input[accept*="json"]').set_input_files(
        {"name": "orbit-draft.json", "mimeType": "application/json", "buffer": data}
    )
    expect(dialog.locator("textarea")).to_have_value(MESSAGE)
    check_layout(dialog)
    assert json.loads(download(page)) == json.loads(data)
    capture(page, "import")


def temporary_device(page):
    page.locator('input[type="checkbox"]').first.check()
    page.locator(".login-demo-btn").click()
    box = open_chat(page)
    box.locator("textarea").fill(MESSAGE)
    expect(box.locator("input[type=file]:enabled")).to_have_count(0)
    page.reload()
    expect(open_chat(page).locator("textarea")).to_have_value("")
    page.reload()
    dialog = open_import(page)
    dialog.locator("textarea").fill(MESSAGE)
    expect(dialog).to_contain_text("文件上传已停用")
    expect(dialog.locator("input[type=file]")).to_have_count(0)
    expect(dialog.get_by_text("下载草稿备份")).to_have_count(0)
    capture(page, "temporary")
    page.reload()
    expect(open_import(page).locator("textarea")).to_have_value("")


def trip_restore(page, origin, csrf):
    api = page.context.request
    headers = {"X-Orbit-CSRF": csrf}
    width = page.viewport_size["width"]
    initial = {"title": f"京都站集合 {width}", "start_time": "09:10", "end_time": "10:10"}
    edited = {"title": f"京都站改签 {width}", "start_time": "09:40", "end_time": "10:40"}
    state = api.get(origin + "/api/state").json()
    pid = next(project["id"] for project in state["projects"] if project["domain"] == "trip")
    response = api.post(f"{origin}/api/trips/{pid}/items", data=initial, headers=headers)
    assert response.ok, response.text()
    item = response.json()["id"]
    response = api.patch(f"{origin}/api/trips/items/{item}", data=edited, headers=headers)
    assert response.ok, response.text()
    page.goto(origin + "/#trips")
    expect(page.locator(".trips-stage")).to_be_visible()
    if width == 390:
        page.locator(".topbar-more-btn").click()
        page.locator('[data-action="trash"]').click()
    else:
        page.locator(".rail-utility-trash").click()
    modal = page.locator(".trash-modal-body")
    modal.locator(".trash-item").filter(has_text=initial["title"]).get_by_role("button", name="预览版本").click()
    for action, before, after in (("restore", edited, initial), ("undo", initial, edited)):
        if action == "undo":
            modal.get_by_role("button", name="预览撤销").click()
        preview = modal.locator("section[aria-label='预览版本']")
        for i, version in enumerate((before, after)):
            for value in version.values():
                expect(preview.locator("dl").nth(i)).to_contain_text(value)
        check_layout(preview)
        capture(page, action)
        with page.expect_response("**/api/trash/*/restore") as result:
            preview.get_by_role("button", name="恢复此版本").click()
        assert result.value.ok, result.value.status
        assert result.value.json()["undo_id"]
        current = next(it for it in api.get(origin + "/api/state").json()["trip_items"] if it["id"] == item)
        assert current["title"]["zh"] == after["title"]
        assert (current["start"], current["end"]) == (after["start_time"], after["end_time"])


def verify(browser, origin, width):
    errors = []
    data = None
    for step in ("export", "import", "temporary", "trip"):
        context = browser.new_context(
            viewport={"width": width, "height": 844 if width == 390 else 900},
            locale="zh-CN", is_mobile=width == 390, has_touch=width == 390,
            service_workers="block", reduced_motion="reduce", accept_downloads=True,
        )
        context.route("**/*", lambda r: r.continue_() if r.request.url.startswith(origin + "/") else r.abort())
        page = context.new_page()
        page.set_default_timeout(6000)
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        try:
            if step == "temporary":
                page.goto(origin + "/#triage")
                temporary_device(page)
            else:
                auth = context.request.post(origin + "/api/auth/demo")
                assert auth.ok, auth.status
                if step == "trip":
                    trip_restore(page, origin, auth.json()["csrf"])
                else:
                    page.goto(origin + "/#triage")
                    if step == "export":
                        data = export_draft(page)
                    else:
                        import_draft(page, data)
            assert not errors, errors
            print(f"{width}: {step} OK")
        except Exception:
            capture(page, f"{step}-failure")
            raise
        finally:
            context.close()


def main():
    local = {k: os.environ[k] for k in ("PATH", "HOME", "LANG", "TMPDIR", "PYTHONDONTWRITEBYTECODE")
             if k in os.environ}
    with patch.dict(os.environ, local, clear=True):
        origin, process, temp = _start_ephemeral_orbit()
    try:
        with sync_playwright() as pw:
            browser = _launch_browser(pw)
            try:
                for width in (390, 1440):
                    verify(browser, origin, width)
            finally:
                browser.close()
    finally:
        _stop_ephemeral_orbit(process, temp)


if __name__ == "__main__":
    main()
