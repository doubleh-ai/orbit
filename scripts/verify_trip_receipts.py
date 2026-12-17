"""Withhold direct-upload callbacks after the real local server saved each file."""

from contextlib import closing
import json
import os
from pathlib import Path
import re
import tempfile
from urllib.parse import urlsplit

from playwright.sync_api import expect, sync_playwright

from verify_history_sync import register
from verify_upload_recovery import PENDING, ROOT, make_flate_pdf
from verify_workspace_sync import server

# Let Chrome complete the request (including upload progress) but hide the response
# from the application until the page reloads or the user asks to resume.
HOLD = r"""
const send = XMLHttpRequest.prototype.send;
XMLHttpRequest.prototype.send = function(body) {
    if (this.recordBytes) window.recordSize(body.size);
    return send.apply(this, arguments);
};
const open = XMLHttpRequest.prototype.open;
window.landed = [];
XMLHttpRequest.prototype.open = function(method, url, ...args) {
    const endpoint = new URL(url, location.href).pathname;
    if (method === 'PUT' && /\/(documents|ingest\/stage)$/.test(endpoint)) {
        this.recordBytes = true;
        this.addEventListener('load', event => {
            const data = JSON.parse(this.responseText);
            landed.push(data.stage_id || data.document.id);
            if (window.holdNext) {
                window.holdNext = false;
                this.held = true;
                event.stopImmediatePropagation();
            }
        });
        this.addEventListener('loadend', event => {
            if (this.held) event.stopImmediatePropagation();
        });
    }
    return open.call(this, method, url, ...args);
};
"""


def exercise(ctx, origin, width, lang, skin, theme):
    api = register(ctx, origin, f"tripcheck{width}", lang)
    api("me/preferences", "PATCH", theme=theme, skin=skin)
    day = api("state")["today"]
    trip = api("projects", "POST", name="Journey", domain="trip", start_date=day, end_date=day)["id"]
    page = ctx.new_page()
    page.set_default_timeout(7000)
    sizes = []
    page.expose_function("recordSize", lambda value: sizes.append(value))
    page.add_init_script(HOLD)
    errors, puts, probes, parses = [], [], [], []
    page.on("pageerror", lambda e: errors.append(str(e)))

    def until(expression):
        for _ in range(140):
            if page.evaluate(expression):
                return
            page.wait_for_timeout(50)
        raise AssertionError((expression, puts, probes, errors))

    def intercept(route):
        req = route.request
        if not req.url.startswith(origin + "/"):
            return route.abort()
        path = urlsplit(req.url).path.split(f"/api/trips/{trip}/")[-1]
        if req.method == "PUT" and path in ("documents", "ingest/stage"):
            puts.append((path, req.headers["x-orbit-upload-id"]))
        if path in ("documents/receipt", "ingest/stage/receipt"):
            assert not req.post_data_buffer and req.method == "POST"
            probes.append((path.removesuffix("/receipt"), req.headers["x-orbit-upload-id"]))
        if path == "ingest/parse":
            parses.append(req.post_data_json["stage_id"])
        route.continue_()

    ctx.route("**/*", intercept)
    page.goto(origin + "/#trips")
    page.locator('.trip-toolbar .entity-pill[title="Journey"]').click()
    raw = make_flate_pdf(["Hotel Kyoto"]).replace(b"%%EOF", b" " * 262144 + b"%original\n%%EOF")
    original = {"name": "hotel.pdf", "mimeType": "application/pdf", "buffer": raw}
    image = {"name": "ticket.png", "mimeType": "image/png",
             "buffer": (ROOT / "web/public/avatars/cats/bust_matte_ginger.png").read_bytes()}
    results = []

    for file in [original, image]:
        page.locator(".trip-journey-actions").get_by_role("button", name=re.compile("导入|Import")).first.click()
        form = page.locator(".trip-import-form")
        form.locator("textarea").first.fill("Hotel 15:00 check-in")
        form.locator("input[type=file]").set_input_files(file)
        page.evaluate("window.holdNext = true; window.landed = []")
        form.locator("button.primary").first.click()
        until("window.landed.length === 1")
        saved = page.evaluate("window.landed[0]")
        ctx.set_offline(True)
        expect(form.locator("button.primary").first).to_be_enabled()
        ctx.set_offline(False)
        form.locator("button.primary").first.click()
        expect(form.locator(".trip-stage-actions")).to_be_visible()
        expect(form.locator("textarea").first).to_have_value("Hotel 15:00 check-in")
        assert parses == [saved], parses
        assert not api(f"trips/{trip}/hub")["documents"]
        page.locator(".modal-hd button").click()
        expect(page.locator(".modal")).to_have_count(0)
        results.append(measure(width, file, "stage", puts, probes, sizes))
        sizes.clear()
        puts.clear()
        probes.clear()
        parses.clear()

    def select(file):
        page.get_by_role("tab", name=re.compile("凭证网盘|存根|Vault")).first.click()
        page.locator(".trip-vault-autoextract input").uncheck()
        page.locator(".trip-vault-dropzone input").set_input_files(file)
        page.locator(".trip-file-review-actions .primary").click()

    for count, file in enumerate([original, image], 1):
        page.evaluate("window.holdNext = true; window.landed = []")
        select(file)
        until("window.landed.length === 1")
        saved = page.evaluate("window.landed[0]")
        state = page.evaluate(PENDING)
        assert file["name"] not in str(state)
        page.reload()
        page.locator('.trip-toolbar .entity-pill[title="Journey"]').click()
        with page.expect_response(lambda r: re.search(r"/documents(?:/receipt)?$", r.url) and r.ok):
            select(file)
        until("() => !(" + PENDING + ").length")
        expect(page.locator(".trip-doc-card")).to_have_count(count)
        docs = api(f"trips/{trip}/hub")["documents"]
        assert len(docs) == count and saved in [d["id"] for d in docs]
        results.append(measure(width, file, "vault", puts, probes, sizes))
        sizes.clear()
        puts.clear()
        probes.clear()
    assert not errors, errors
    return all(results)


def measure(width, file, kind, puts, probes, sizes):
    correct = len(puts) == 1 and probes == [puts[0][:2]] and sizes == [len(file["buffer"])]
    print(json.dumps(dict(width=width, kind=kind, mime=file["mimeType"], puts=len(puts),
          checks=len(probes), sent_bytes=sum(sizes), size=len(file["buffer"]), ok=correct)), flush=True)
    return correct


if __name__ == "__main__":
    dist = Path(os.getenv("ORBIT_ACCEPTANCE_DIST", ROOT / "web/dist"))
    failures = []
    with tempfile.TemporaryDirectory() as temp, server(dist, Path(temp)) as origin, sync_playwright() as pw, closing(
        pw.chromium.launch(channel="chrome", args=["--disable-background-networking",
            "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1"])) as browser:
        for width, height, lang, skin, theme in (
            (390, 844, "zh", "companion", "light"), (1440, 900, "en", "minimal", "dark"),
            (430, 860, "en", "companion", "dark"), (1120, 860, "zh", "minimal", "light"),
        ):
            with closing(browser.new_context(viewport={"width": width, "height": height},
                    locale=lang, is_mobile=width < 500, has_touch=width < 500,
                    reduced_motion="reduce", service_workers="block")) as ctx:
                if not exercise(ctx, origin, width, lang, skin, theme):
                    failures.append(width)
    assert not failures, failures
