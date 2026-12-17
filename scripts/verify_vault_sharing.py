"""Local Chrome checks for late responses, backup settings and private originals."""

from contextlib import closing
import json
import os
from pathlib import Path
import re
import tempfile
from urllib.parse import unquote

from playwright.sync_api import expect, sync_playwright

from verify_live_trip_schedule import setup
from verify_trip_access import PNG
from verify_workspace_sync import ROOT, server


def open_vault(ctx, origin, worker=False):
    page = ctx.new_page()
    page.set_default_timeout(9000)
    page.goto(origin + "/#trips")
    if worker:
        page.evaluate("navigator.serviceWorker.ready.then(()=>true)")
        page.reload()
        assert page.evaluate("!!navigator.serviceWorker.controller")
    page.get_by_role("tab", name=re.compile("存根|凭证网盘|Vault")).first.click()
    expect(page.locator(".trip-vault-dropzone")).to_be_visible()
    return page


def check_sharing(reader, writer, origin, width):
    _, api, owner, _, _, pid, *_ = setup(reader, writer, origin, width, "scope")
    api("me/preferences", "PATCH", trip_document_visibility="shared")
    trip = f"trips/{pid}"
    page = open_vault(reader, origin)
    held = []
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))

    def capture(name):
        modal = page.locator(".modal")
        assert modal.evaluate("el => el.scrollWidth <= el.clientWidth + 1")
        if output := os.getenv("ORBIT_ACCEPTANCE_DIR"):
            page.wait_for_timeout(300)  # Let the native touch highlight fade.
            page.screenshot(path=Path(output) / f"vault-{name}-{width}.png")

    def intercept(route):
        if route.request.method != "PUT":
            return route.continue_()
        held.append(route)

    def confirm_upload():
        # The request event can arrive before Playwright dispatches its route.
        with page.expect_request("**/documents") as sent:
            accept.click()
        for _ in range(100):
            if held:
                break
            page.wait_for_timeout(20)
        assert len(held) == 1 and held[0].request == sent.value
        return held.pop()

    page.route(origin + "/api/" + trip + "/documents", intercept)
    page.locator(".trip-vault-autoextract input").uncheck()
    accept = page.locator(".trip-file-review-actions .primary")
    scope = page.locator(".trip-review-scope")
    page.locator(".trip-vault-dropzone input").set_input_files({
        "name": "Ticket.png", "mimeType": "image/png",
        "buffer": (ROOT / "web/public/avatars/cats/bust_print_bluegold.png").read_bytes(),
    })
    expect(scope).to_have_attribute("aria-pressed", "true")
    before = api(trip + "/hub")["vault_scope"]["shared"]
    stale = confirm_upload()
    # Change only link access while transport is in flight.
    coop = owner(trip + "/coop", "PATCH", enabled=True, include_vault=True)["coop"]
    metadata = json.loads(unquote(stale.request.headers["x-orbit-upload-meta"]))
    assert metadata["vault_scope"] == before and not metadata["auto_parse"]
    response = stale.fetch()
    assert response.status == 409 and response.json()["detail"] == "trip sharing changed"
    assert not api(trip + "/hub")["documents"]
    with page.expect_response("**/hub"):
        stale.fulfill(response=response)
    failed = page.locator('.trip-vault-photos .attachment-tile[data-state="failed"]')
    failed.locator(".upload-job-action").click()
    audience = page.locator(".modal").get_by_text(re.compile("同行链接|Trip link access"))
    expect(audience).to_be_visible()
    capture("review")
    before = [target.bounding_box() for target in (scope, accept)]
    scope.tap() if width < 500 else scope.click()
    expect(audience).to_be_hidden()
    after = [target.bounding_box() for target in (scope, accept)]
    assert all(abs(a[k] - b[k]) < 1 for a, b in zip(before, after) for k in ("x", "y")), (before, after)
    print(width, "scope and confirm position", before, after, flush=True)
    capture("private")
    fresh = confirm_upload()
    metadata = json.loads(unquote(fresh.request.headers["x-orbit-upload-meta"]))
    assert metadata["visibility"] == "private" and "vault_scope" not in metadata
    fresh.fulfill(response=fresh.fetch())
    card = page.locator(".trip-doc-card").filter(has_text="Ticket")
    expect(card).to_be_visible()
    doc, = api(trip + "/hub")["documents"]
    assert doc["visibility"] == "private" and not owner(trip + "/hub")["documents"]
    public = origin + "/api/public/trip-coop/" + coop["token"] + "/documents/" + doc["id"] + "/file"
    share = re.compile("共享给同行人|Share with travelers")
    card.get_by_role("button", name=share).click()
    expect(audience).to_be_visible()
    assert writer.request.get(public).status == 404
    capture("confirm")
    page.keyboard.press("Escape")
    assert writer.request.get(public).status == 404
    card.get_by_role("button", name=share).click()
    page.locator(".modal").get_by_role("button", name=share).click()
    revoke = card.get_by_role("button", name=re.compile("设为仅自己可见|Make private"))
    expect(revoke).to_be_visible()
    assert writer.request.get(public).status == 200
    revoke.click()
    expect(card.get_by_role("button", name=share)).to_be_visible()
    assert writer.request.get(public).status == 404 and not errors, errors
    print(width, "PASS changed audience, private retry, cancel, share, revoke", flush=True)


def check_offline(reader, writer, origin, width, worker):
    _, client, own, _, _, pid, *_ = setup(reader, writer, origin, width, "offline")
    doc = own(f"trips/{pid}/documents", "POST", filename="Ticket.png", mime_type="image/png", auto_parse=False,
              visibility="shared", data_url="data:image/png;base64," + PNG)["document"]
    url = doc["file_url"]
    hub = f"/api/trips/{pid}/hub"
    page = open_vault(reader, origin, worker)
    card = page.locator(".trip-doc-card").filter(has_text="Ticket")
    expect(card).to_be_visible()
    button = card.get_by_role("button", name=re.compile("在线预览|Preview"))
    page.evaluate("""([hub, file]) => {
        const fetchOriginal = window.fetch, put = Cache.prototype.put;
        const path = arg => new URL(arg instanceof Request ? arg.url : arg, location.href).pathname;
        Cache.prototype.put = async function(req, res) {
            if (window.refuse && path(req) === file) throw new DOMException("test", "QuotaExceededError");
            return put.call(this, req, res);
        };
        window.fetch = async function(...args) {
            const target = path(args[0]);
            if (target === file && window.failFile) {
                window.failFile++;
                return new Response("", {status: 503});
            }
            const response = await fetchOriginal.apply(window, args);
            for (const [name, value] of [["Hub", hub], ["File", file]]) {
                if (target !== value || !window["hold"+name]) continue;
                window["hold"+name] = false;
                await response.clone().arrayBuffer();
                await new Promise(r => window["release"+name] = r);
            }
            return response;
        };
        window.check = async () => {
            const data = await caches.open("orbit-offline-data-v1");
            const files = await caches.open("orbit-offline-files-v1");
            const h = await data.match(hub);
            return {docs: h ? (await h.json()).documents?.length : -1, file: !!await files.match(file)};
        };
        window.refresh = () => window.dispatchEvent(new Event("orbit:trip-hub-refresh"));
    }""", [hub, url])
    if not worker:
        page.evaluate("window.failFile = 1")
        button.click()
        preview = page.locator(".trip-doc-preview-box")
        expect(preview.get_by_role("alert")).to_be_visible()
        expect(preview.locator("img, iframe, a[download]")).to_have_count(0)
        assert page.evaluate("window.failFile") == 2
        page.evaluate("window.failFile = 0; window.refuse = true")
        preview.get_by_role("alert").get_by_role("button").click()
        expect(preview.locator(".trip-doc-preview-img")).to_be_visible()
        expect(preview.locator(".badge")).to_have_count(0)
        assert not page.evaluate("check()")["file"]
        page.keyboard.press("Escape")
        page.evaluate("window.refuse = false")

    # Delay delivery of legitimate earlier responses, including a file
    # already downloaded by the worker. Refresh access before releasing them.
    page.evaluate("window.holdHub = true; window.holdFile = true; refresh()")
    def wait_for(script):
        for _ in range(180):
            if page.evaluate(script):
                return
            page.wait_for_timeout(40)
        raise AssertionError(script)

    wait_for("!!window.releaseHub")
    button.click()
    wait_for("!!window.releaseFile")
    own(f"trips/{pid}/documents/{doc['id']}", "PATCH", visibility="private")
    assert not client(f"trips/{pid}/hub")["documents"]
    assert reader.request.get(origin + url).status in (403, 404)
    page.evaluate("refresh()")
    expect(page.locator(".trip-doc-preview-box")).to_have_count(0)
    expect(card).to_have_count(0)
    wait_for("async () => (await check()).docs === 0")
    page.evaluate("releaseFile()")
    reader.set_offline(True)
    if worker:
        assert not page.evaluate("file => fetch(file).then(r => r.ok, () => false)", url)
    page.evaluate("releaseHub()")
    page.wait_for_timeout(300)
    page.evaluate("refresh()")
    page.wait_for_timeout(500)
    assert page.evaluate("check()") == {"file": False, "docs": 0}
    expect(card).to_have_count(0)
    print(width, "PASS offline after revocation, worker", worker, flush=True)


def main():
    dist = Path(os.getenv("ORBIT_ACCEPTANCE_DIST", ROOT / "web/dist"))
    with tempfile.TemporaryDirectory() as tmp, server(dist, Path(tmp)) as origin, sync_playwright() as pw, \
            closing(pw.chromium.launch(channel="chrome", args=["--disable-background-networking",
                    "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1"])) as browser:
        for width, height in ((390, 844), (1440, 900)):
            for run in (check_sharing, check_offline):
                worker = width > 500 and run is check_offline
                with closing(browser.new_context(viewport={"width": width, "height": height},
                             is_mobile=width < 500, has_touch=width < 500, reduced_motion="reduce",
                             service_workers="allow" if worker else "block")) as reader, \
                        closing(browser.new_context()) as writer:
                    reader.route("**/*", lambda r: r.continue_() if r.request.url.startswith(origin + "/")
                                 and "/api/maps/" not in r.request.url else r.abort())
                    if run is check_sharing:
                        check_sharing(reader, writer, origin, width)
                    else:
                        check_offline(reader, writer, origin, width, worker)


if __name__ == "__main__":
    main()
