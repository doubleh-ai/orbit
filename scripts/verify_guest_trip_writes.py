"""A guest retries on the same page after Orbit commits but Chrome loses the response."""
from base64 import b64decode
from contextlib import closing
import os
from pathlib import Path
import re
import secrets
from traceback import extract_tb
from unittest.mock import patch

from playwright.sync_api import expect, sync_playwright

from ui_viewport_gate import _launch_browser, _start_ephemeral_orbit, _stop_ephemeral_orbit


STUB = {
    "name": "lake.png", "mimeType": "image/png",
    "buffer": b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8DwHwAFgAI/ScL9WQAAAABJRU5ErkJggg=="),
}


def verify(owner, guest, base):
    auth = owner.request.post(base + "/api/auth/demo")
    assert auth.ok
    headers = {"X-Orbit-CSRF": auth.json()["csrf"]}
    trip = owner.request.post(base + "/api/projects", headers=headers, data={
        "name": "湖畔旅行", "domain": "trip", "destination": "Lake", "timezone": "Asia/Shanghai",
        "start_date": "2031-02-15", "end_date": "2031-02-19",
    })
    assert trip.ok
    settings = f"{base}/api/trips/{trip.json()['id']}/coop"

    def configure(**changes):
        response = owner.request.patch(settings, headers=headers, data=changes)
        assert response.ok
        return response.json()["coop"]

    code = secrets.token_hex(4)
    token = configure(enabled=True, allow_write=True, include_memo=True, include_vault=True, passcode=code)["token"]
    shared = base + "/api/public/trip-coop/" + token
    page = guest.new_page()
    page.set_default_timeout(7000)
    width = page.viewport_size["width"]
    errors, lost, posts = [], [], []
    page.on("pageerror", lambda error: errors.append(type(error).__name__))

    def local_only(route):
        req = route.request
        if not req.url.startswith(base + "/"):
            return route.abort()
        if req.method == "GET" and req.headers.get("x-orbit-check-request") and len(lost) % 2 == 1:
            # Simulate a server without the read-back marker on the first lost response.
            return route.continue_(headers={k: v for k, v in req.headers.items() if k != "x-orbit-check-request"})
        if req.method == "POST":
            data = req.post_data_json
            if req.url == shared + "/documents" and not (data["auto_parse"] is data["auto_commit"] is False):
                errors.append("unexpected extraction request")
                return route.abort()
            posts.append((req.url, data["request_id"]))
            if lost and lost[-1] is None:
                # route.fetch reaches the real server. Only the response to the page is lost.
                lost[-1] = route.fetch()
                return route.abort("failed")
        return route.continue_()

    page.route("**/*", local_only)
    page.goto(base + "/?trip_coop=" + token)
    pin = page.locator(".guest-coop-lock-card input")
    pin.fill(code)
    pin.press("Enter")
    expect(page.locator(".guest-coop-shell h1")).to_have_text("湖畔旅行")
    page.locator(".guest-coop-nick input").fill("同行访客")

    def check(kind, selector, rows, title):
        print(width, kind, flush=True)
        if kind != "items":
            with page.expect_response(shared):
                page.get_by_role("tab", name="凭证网盘" if kind == "documents" else "待办与备忘").click()
        file = kind == "documents"
        endpoint = shared + "/" + kind
        field = page.locator(selector)
        time = page.locator(".trip-todo-form input[type=time]")
        warning = page.locator(".notice.warn[role=status]" if file else ".notice.warn[role=alert]")
        start = len(posts)

        def prepare():
            if not file:
                field.fill(title)
                if kind == "items":
                    time.fill("09:30")

        def draft():
            expect(field).to_be_enabled()
            if not file:
                expect(field).to_have_value(title)
                if kind == "items":
                    expect(time).to_have_value("09:30")

        def submit():
            draft()
            if file:
                expect(page.get_by_role("switch")).to_have_attribute("aria-checked", "false")
                field.set_input_files(STUB)
            else:
                field.locator("xpath=ancestor::form").locator("button[type=submit]").click()

        def ids(snapshot):
            entries = snapshot[kind]
            expect(page.locator(rows)).to_have_count(len(entries))
            return {row["id"] for row in entries}

        def object_id(result):
            record = result if kind == "items" else result["document" if file else "todo"]
            return record["id"]

        prepare()
        lost.append(None)
        with page.expect_response(shared) as read:
            submit()
        assert lost[-1].status == 201
        original = object_id(lost[-1].json())
        assert ids(read.value.json()) == {original}
        draft()
        expect(warning).to_contain_text("没收到上传结果" if file else "没收到保存结果")
        if file:
            expect(warning).to_contain_text(STUB["name"])
        warning.scroll_into_view_if_needed()
        assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")
        if out := os.getenv("ORBIT_ACCEPTANCE_DIR"):
            Path(out).mkdir(parents=True, exist_ok=True)
            page.screenshot(path=Path(out) / f"guest-{kind}-lost-{width}.png")
        assert len(posts) == start + 1  # the automatic check must only read
        key = posts[-1][1]
        assert re.fullmatch(r"[A-Za-z0-9_-]{16,64}", key)

        # A stale page tries to replay a known ID after the host revokes write access.
        configure(allow_write=False)
        with page.expect_response(shared) as read, page.expect_response(endpoint) as denied:
            submit()
        assert denied.value.status == 403
        snapshot = read.value.json()
        assert not snapshot["allow_write"] and ids(snapshot) == {original}
        expect(field).to_have_count(0)
        expect(page.locator(".guest-coop-nick")).to_have_count(0)
        configure(allow_write=True)
        with page.expect_response(shared):
            page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
        draft()
        assert posts[start:] == [(endpoint, key)] * 2

        with page.expect_response(shared) as read, page.expect_response(endpoint) as retry:
            submit()
        result = retry.value.json()
        assert retry.value.status == 201 and result["replayed"] and object_id(result) == original
        assert ids(read.value.json()) == {original}
        assert posts[start:] == [(endpoint, key)] * 3
        expect(warning).to_have_count(0)
        expect(field).to_be_enabled()
        if not file:
            expect(field).to_have_value("")

        # A confirmed entry starts a new request even if the content is identical.
        # The vault independently deduplicates a guest's identical file by content.
        prepare()
        # This time lose the response but allow the automatic receipt check.
        lost.append(None)
        with page.expect_response(shared) as read:
            submit()
        assert lost[-1].status == 201
        result = lost[-1].json()
        assert not result.get("replayed")
        assert read.value.json()["confirmed"] == {"kind": kind, "request_id": posts[-1][1]}
        verified = page.get_by_text("已核对，保存成功。")
        expect(verified).to_be_visible()
        if out := os.getenv("ORBIT_ACCEPTANCE_DIR"):
            verified.scroll_into_view_if_needed()
            page.screenshot(path=Path(out) / f"guest-{kind}-verified-{width}.png", animations="disabled")
        if not file:
            expect(field).to_have_value("")
        expect(warning).to_have_count(0)
        other = object_id(result)
        assert (other == original) == file
        assert ids(read.value.json()) == {original, other}
        expect(field).to_be_enabled()
        assert len(posts) == start + 4 and posts[-1][0] == endpoint and posts[-1][1] != key
        assert not errors
        return {original, other}

    expected = {
        "items": check("items", ".trip-todo-form > input:first-child", ".day-row-head", "湖畔散步"),
        "todos": check("todos", ".trip-todos-memo-grid form input.grow", ".trip-todo-title", "带好车票"),
        "documents": check("documents", ".trip-vault-dropzone input", ".trip-doc-card", None),
    }
    state = guest.request.get(shared, headers={"X-Orbit-Trip-Code": code}).json()
    for kind, saved in expected.items():
        assert len(state[kind]) == len(saved) and {row["id"] for row in state[kind]} == saved
    assert len(posts) == 12 and len({key for _, key in posts}) == 6 and not errors
    print(width, "6 lost responses, read-only rejection, manual replays, automatic checks and new entries OK", flush=True)


def main():
    safe = {k: os.environ[k] for k in ("HOME", "LANG", "PATH", "TMPDIR") if k in os.environ}
    with patch.dict(os.environ, dict(safe, ORBIT_HEARTBEAT_SEC="0"), clear=True):
        base, proc, tmp = _start_ephemeral_orbit()
    try:
        with sync_playwright() as pw, closing(_launch_browser(pw)) as browser:
            for width, height in ((390, 844), (1440, 900)):
                options = dict(viewport={"width": width, "height": height}, is_mobile=width < 500,
                               has_touch=width < 500, locale="zh-CN", service_workers="block", reduced_motion="reduce")
                with closing(browser.new_context()) as owner, closing(browser.new_context(**options)) as guest:
                    try:
                        verify(owner, guest, base)
                    except Exception as exc:
                        # Keep the share URL and passcode out of diagnostics.
                        lines = [f.lineno for f in extract_tb(exc.__traceback__) if f.filename == __file__]
                        raise RuntimeError(f"{width}x{height}: {type(exc).__name__} at {lines}") from None
    finally:
        _stop_ephemeral_orbit(proc, tmp)


if __name__ == "__main__":
    main()
