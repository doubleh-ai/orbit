"""Navi attachment ring and retry controls in Chrome. No model or external traffic.

Hold only chat PUTs, dispatch ProgressEvent to the real XHR upload target, then
let Chrome send. The first two HTTP responses are synthetic, the last is real.
"""

from contextlib import closing
import json
import os
from pathlib import Path
import re
import tempfile
from urllib.parse import unquote

from playwright.sync_api import expect, sync_playwright

from verify_assistant_tools import PNG, choose_files
from verify_history_sync import register
from verify_upload_recovery import make_flate_pdf
from verify_workspace_sync import ROOT, server


HOLD = """
(() => {
  const xhr = XMLHttpRequest.prototype, open = xhr.open, send = xhr.send;
  const targets = new WeakSet();
  xhr.open = function(method, url, ...args) {
    if (method === 'PUT' && new URL(url, location.href).pathname === '/api/chat/attachments')
      targets.add(this);
    return open.call(this, method, url, ...args);
  };
  window.pendingImages = [];
  window.otherUploads = [];
  xhr.send = function(body) {
    if (!targets.has(this)) return send.call(this, body);
    const total = body.size;
    const jobs = body.name === "ring.png" ? pendingImages : otherUploads;
    jobs.push({
      name: body.name,
      progress: p => this.upload.dispatchEvent(new ProgressEvent('progress', {
        lengthComputable: true, loaded: Math.ceil(p * total / 100), total
      })),
      release: () => send.call(this, body)
    });
  };
})();
"""


def exercise(ctx, origin, width, reduce, lang, skin, theme):
    mobile = width < 500
    api = register(ctx, origin, f"ring{width}", lang)
    api("me/preferences", "PATCH", skin=skin, theme=theme)
    page = ctx.new_page()
    page.add_init_script(HOLD)
    page.set_default_timeout(6500)
    errors, ids, names = [], [], []
    page.on("pageerror", lambda exc: errors.append(str(exc)))

    def intercept(route):
        req = route.request
        if not req.url.startswith(origin + "/") or req.url.startswith(origin + "/api/chat/stream"):
            errors.append("Unexpected traffic")
            return route.abort()
        if req.url == origin + "/api/chat/attachments" and req.method == "PUT":
            ids.append(req.headers["x-orbit-upload-id"])
            names.append(json.loads(unquote(req.headers["x-orbit-upload-meta"]))["filename"])
            if len(ids) < 3:
                return route.fulfill(status=503 if len(ids) == 1 else 422, json={"detail": "fixture"})
        route.continue_()

    def wait_attempt(n):
        for _ in range(120):
            if page.evaluate("pendingImages.length") >= n:
                return
            page.wait_for_timeout(40)
        raise AssertionError((n, names, errors))

    ctx.route("**/*", intercept)
    page.goto(origin + "/#triage")
    page.locator(".perch-stage:visible").first.click()
    choose_files(page, [{"name": name, "mimeType": "image/png", "buffer": PNG}
                        for name in ("ring.png", "peer.png", "cancel.png")])
    tiles = page.locator("ul.dock-attachments li.attachment-tile")
    tile = tiles.first
    action = tile.locator(".upload-job-action")
    ring = action.locator(".upload-ring-value")
    wait_attempt(1)
    expect(tiles).to_have_count(3)
    expect(tile).to_have_attribute("data-state", "uploading")
    peer = tiles.nth(1)
    expect(peer).to_have_attribute("data-state", "uploading")
    assert page.evaluate("otherUploads.map(file => file.name)") == ["peer.png"]
    expect(tiles.last).to_have_attribute("data-state", "queued")
    expect(action.locator("img")).to_be_visible()
    tile.evaluate("el => { window.firstTile = el; }")
    cancel = tiles.last.locator(".upload-job-x")
    expect(cancel).to_be_enabled()
    expect(cancel).to_have_accessible_name(re.compile(r"cancel\.png"))
    if mobile:
        cancel.tap()
    else:
        cancel.focus()
        expect(cancel).to_be_focused()
        page.keyboard.press("Space")
    expect(tiles).to_have_count(2)
    # Only two photos should have started. Interrupting one must not pause its neighbor.
    page.evaluate("otherUploads[0].progress(25)")
    expect(peer.locator("progress")).to_have_js_property("value", 25)
    if mobile:
        peer.locator(".upload-job-action").tap()
        expect(peer).to_have_attribute("data-state", "paused")
        expect(tile).to_have_attribute("data-state", "uploading")
    peer.locator(".upload-job-x").click()
    expect(tiles).to_have_count(1)
    expect(tile).to_have_attribute("data-state", "uploading")
    expect(tile).to_have_attribute("aria-label", re.compile(r"ring\.png"))

    def progress(attempt, percent):
        page.evaluate("([n,p]) => pendingImages[n-1].progress(p)", [attempt, percent])
        expect(tile).to_have_attribute("data-state", "uploading" if percent < 100 else "processing")
        expected = f"{percent} 100" if percent < 100 else "26 74"
        expect(ring).to_have_attribute("stroke-dasharray", expected)
        expect(ring).to_have_attribute("pathLength", "100")
        if percent < 100:
            expect(ring).to_have_css("stroke-dasharray", re.compile(rf"^{percent}(?:px)?,? 100(?:px)?$"))
            expect(tile.locator("progress")).to_have_js_property("value", percent)
            expect(tile).to_have_attribute("aria-label", re.compile(f"{percent}%"))
        else:
            expect(tile.locator("progress")).to_have_count(0)
            expect(action.locator(".upload-ring")).to_have_attribute("data-moving", "true")

    def motion():
        expect(tile).to_have_attribute("data-state", "retrying")
        expect(action).to_have_accessible_name(re.compile("正在重试|Retrying"))
        expect(ring).to_have_attribute("stroke-dasharray", "26 74")
        expect(ring).to_have_css("stroke-dasharray", "8px, 2px" if reduce else "26px, 74px")
        assert tile.evaluate("el => el === window.firstTile")
        offsets = ring.evaluate("""async el => {
          const values = [];
          for (let i = 0; i < 5; i++) {
            await new Promise(r => setTimeout(r, 60));
            values.push(parseFloat(getComputedStyle(el).strokeDashoffset));
          }
          return values;
        }""")
        assert (max(offsets) - min(offsets) > 1) == (not reduce), offsets
        if reduce:
            assert len(set(offsets)) == 1
            expect(ring).to_have_css("animation-name", "none")
        return offsets

    for percent in (25, 63, 100):
        progress(1, percent)
    page.evaluate("pendingImages[0].release()")
    wait_attempt(2)
    automatic = motion()
    progress(2, 25)
    page.evaluate("pendingImages[1].release()")
    expect(tile).to_have_attribute("data-state", "failed")
    expect(action).to_have_accessible_name(re.compile("重试|Retry"))
    expect(action).to_be_enabled()
    assert page.evaluate("pendingImages.length") == 2
    if mobile:
        action.tap()
    else:
        action.focus()
        page.keyboard.press("Tab")
        expect(tile.locator(".upload-job-x")).to_be_focused()
        page.keyboard.press("Shift+Tab")
        expect(action).to_be_focused()
        page.keyboard.press("Enter")
    wait_attempt(3)
    manual = motion()
    for percent in (25, 63, 100):
        progress(3, percent)
    page.evaluate("pendingImages[2].release()")
    expect(tile).to_have_attribute("data-state", "done")
    expect(tiles).to_have_count(1)
    assert tile.evaluate("el => el === window.firstTile")
    assert names == ["ring.png"] * 3 and ids[0] and len(set(ids)) == 1, names
    assert page.evaluate("pendingImages.length") == 3 and not errors, errors
    assert page.evaluate("otherUploads.map(file => file.name)") == ["peer.png"]
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")

    # A PDF must have exclusive access to the byte budget, even between photos.
    tile.locator(".upload-job-x").click()
    expect(tiles).to_have_count(0)
    choose_files(page, [
        {"name": "before.png", "mimeType": "image/png", "buffer": PNG},
        {"name": "ticket.pdf", "mimeType": "application/pdf", "buffer": make_flate_pdf(["Sample"])},
        {"name": "after.png", "mimeType": "image/png", "buffer": PNG},
    ])
    for n in range(3):
        expect(tiles).to_have_count(3 - n)
        expect(tiles.first).to_have_attribute("data-state", "uploading")
        expect(page.locator('ul.dock-attachments li[data-state="queued"]')).to_have_count(2 - n)
        assert page.evaluate("otherUploads.map(job => job.name)") == ["peer.png", "before.png", "ticket.pdf", "after.png"][:n + 2]
        tiles.first.locator(".upload-job-x").click()
    expect(tiles).to_have_count(0)
    assert len(ids) == 3 and not errors, errors
    print(width, lang, skin, theme, "reduce" if reduce else "motion",
          "PASS parallel photos + serial PDF, 25/63/100, queued X,"
          " 503 automatic, 422 manual, one upload ID, offsets", automatic, manual, flush=True)


def main():
    dist = Path(os.getenv("ORBIT_ACCEPTANCE_DIST", ROOT / "web/dist"))
    with tempfile.TemporaryDirectory() as tmp, server(dist, Path(tmp)) as origin, sync_playwright() as pw, \
            closing(pw.chromium.launch(channel="chrome", args=["--disable-background-networking",
                    "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1"])) as browser:
        for width, height, reduce, lang, skin, theme in (
            (1440, 900, False, "zh", "companion", "light"), (390, 844, False, "en", "minimal", "dark"),
            (1120, 860, True, "en", "companion", "dark"), (430, 860, True, "zh", "minimal", "light"),
        ):
            with closing(browser.new_context(viewport={"width": width, "height": height}, locale=lang,
                         is_mobile=width < 500, has_touch=width < 500, service_workers="block",
                         reduced_motion="reduce" if reduce else "no-preference")) as ctx:
                exercise(ctx, origin, width, reduce, lang, skin, theme)


if __name__ == "__main__":
    main()
