"""A saved trip attachment can outlive the browser that missed its final receipt."""
from contextlib import closing
from pathlib import Path
import os
import re
import tempfile

from playwright.sync_api import expect, sync_playwright

from verify_upload_recovery import PENDING, ROOT, make_flate_pdf
from verify_workspace_sync import server


def verify(ctx, origin, width):
    assert ctx.request.post(origin + "/api/auth/demo").ok
    ctx.route("**/*", lambda r: r.continue_() if r.request.url.startswith(origin + "/") else r.abort())
    page = ctx.new_page()
    page.set_default_timeout(10000)
    path = re.compile(r"/api/trips/\d+/documents$")
    original = make_flate_pdf(["Synthetic hotel receipt"]).replace(b"%%EOF", b"%original\n%%EOF")
    revision = original.replace(b"%original", b"%revision")
    assert len(original) == len(revision) and original != revision and len(original) < 1024 * 1024
    def pdf(data):
        return {"name": "same-name.pdf", "mimeType": "application/pdf", "buffer": data}

    held, results = [], []

    def send(route):
        if route.request.method != "PUT":
            return route.continue_()
        response = route.fetch()
        assert response.ok, response.status
        results.append(response.json()["document"])
        if len(results) == 1:
            held.append(route)
        else:
            route.fulfill(response=response)

    private = width in (390, 1440)

    def select(payload, *, first=False):
        page.get_by_role("tab", name=re.compile("凭证网盘|存根")).first.click()
        if first and private:
            page.locator(".trip-vault-autoextract [role=switch]").click()
        page.locator(".trip-vault-dropzone input").set_input_files(pdf(payload))
        if first and private:
            page.locator(".trip-review-scope").click()
        page.get_by_role("button", name="确认上传").click()

    page.route(path, send)
    page.goto(origin + "/#trips")
    select(original, first=True)
    for _ in range(100):
        if held:
            break
        page.wait_for_timeout(100)
    assert held
    state = page.evaluate(PENDING)
    assert len(state) == 1 and "same-name" not in str(state)
    assert results[0]["visibility"] == ("private" if private else "shared")
    files = page.locator(".trip-review-file")
    if width in (390, 1120):
        def altered_scope(route):
            if private:
                return route.fulfill(status=503, json={"detail": "offline"})
            response = route.fetch()
            hub = response.json()
            hub["vault_scope"]["shared"] = "changed"
            route.fulfill(response=response, json=hub)

        page.route("**/hub", altered_scope)
        page.reload()
        page.get_by_role("tab", name=re.compile("凭证网盘|存根")).first.click()
        page.locator(".trip-vault-dropzone input").set_input_files([pdf(original), pdf(revision)])
        expect(files).to_have_count(2)
        dialog = page.get_by_role("dialog")
        if private:
            expect(dialog.get_by_role("button", name="确认上传")).to_be_disabled()
            files.last.locator(".upload-job-x").click()
            expect(dialog.get_by_role("button", name="确认上传")).to_be_enabled()
            expect(dialog).to_contain_text("只存凭证")
        else:
            expect(dialog).to_contain_text("共享范围已变")
            expect(files.first.locator(".trip-review-scope")).to_have_attribute("aria-pressed", "false")
            files.first.locator(".upload-job-x").click()
            expect(dialog).not_to_contain_text("共享范围已变")
            expect(dialog).not_to_contain_text("上次的选项")
        dialog.get_by_role("button", name="取消").click()
        page.unroute("**/hub")
        assert len(results) == 1
    # On a slow connection the local hint can be ready before the trip's
    # audience. Selecting now must not be treated as a change of permissions.
    waiting = []
    if not private:
        page.route("**/hub", lambda route: waiting.append(route))
    page.reload()
    held[0].abort()
    page.get_by_role("tab", name=re.compile("凭证网盘|存根")).first.click()
    expect(page.locator(".trip-vault-dropzone")).to_contain_text("24 小时")
    # Two files with the same name and size. Only the original may restore options.
    page.locator(".trip-vault-dropzone input").set_input_files([pdf(original), pdf(revision)])
    if not private:
        expect(page.locator(".trip-vault-dropzone input")).to_be_disabled()
        assert waiting
        page.unroute("**/hub")
        for route in waiting:
            route.continue_()
    expect(files).to_have_count(2)
    expect(files.first.locator(".trip-review-scope")).to_have_attribute("aria-pressed", "false" if private else "true")
    expect(files.last.locator(".trip-review-scope")).to_have_attribute("aria-pressed", "true")
    if private:
        expect(files.first).to_contain_text("只存凭证")
        expect(files.last).to_contain_text("识别并加入行程")
    files.last.locator(".upload-job-x").click()
    expect(files).to_have_count(1)
    if private:
        expect(page.get_by_role("dialog")).to_contain_text("只存凭证")
        expect(page.get_by_role("dialog")).not_to_contain_text("识别并加入行程")
    if out := os.getenv("ORBIT_ACCEPTANCE_DIR"):
        page.screenshot(path=Path(out) / f"vault-resume-{width}.png", animations="disabled")
    with page.expect_response(lambda r: r.url.endswith("/documents/receipt") and r.request.method == "POST") as receipt:
        page.get_by_role("button", name="确认上传").click()
    assert not receipt.value.request.post_data_buffer and receipt.value.ok
    assert len(results) == 1 and receipt.value.json()["result"]["document"]["id"] == results[0]["id"]
    page.wait_for_function("() => !(" + PENDING + ").length")
    page.reload()
    with page.expect_response(lambda r: path.search(r.url) and r.request.method == "PUT") as revised:
        select(revision)
    assert len(results) == 2 and results[0]["id"] != results[1]["id"], "a revision must be distinct"
    page.wait_for_function("() => !(" + PENDING + ").length")
    hub = ctx.request.get(revised.value.url.rsplit("/", 1)[0] + "/hub")
    assert hub.ok
    matches = [d for d in hub.json()["documents"] if d["original_name"] == "same-name.pdf"]
    assert len(matches) == 2 and {d["id"] for d in matches} == {d["id"] for d in results}
    # Printed titles can come from the extracted PDF, not its filename.
    for title in {d["title"] for d in matches}:
        expect(page.locator(".trip-doc-card").filter(has_text=title)).to_have_count(
            sum(title in d["title"] for d in matches))
    print(width, "lost final receipt recovered, distinct revision saved, no pending keys", flush=True)


if __name__ == "__main__":
    dist = Path(os.getenv("ORBIT_ACCEPTANCE_DIST", ROOT / "web/dist"))
    with sync_playwright() as pw, closing(
        pw.chromium.launch(channel="chrome", args=["--disable-background-networking",
            "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1"])) as browser:
        for width, height in [(390, 844), (1440, 900), (430, 860), (1120, 860)]:
            with tempfile.TemporaryDirectory() as tmp, server(dist, Path(tmp)) as origin, closing(
                    browser.new_context(viewport={"width":width, "height":height},
                    locale="zh-CN", is_mobile=width < 500, has_touch=width < 500,
                    reduced_motion="reduce", service_workers="block")) as ctx:
                verify(ctx, origin, width)
