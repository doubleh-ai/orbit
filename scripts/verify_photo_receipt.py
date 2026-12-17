"""Real local photo uploads. Withhold two final XHR callbacks after the server commits."""
from contextlib import closing
import json
import os
from pathlib import Path
import tempfile
from urllib.parse import unquote, urlsplit

from playwright.sync_api import expect, sync_playwright

from verify_assistant_tools import choose_files
from verify_history_sync import register
from verify_workspace_sync import ROOT, server

HOLD = """
const open = XMLHttpRequest.prototype.open;
window.landed = [];
XMLHttpRequest.prototype.open = function(method, url, ...args) {
    if (method === 'PUT' && new URL(url, location.href).pathname === '/api/chat/attachments') {
        this.addEventListener("load", event => {
            landed.push(JSON.parse(this.responseText).id);
            if (landed.length <= 2) event.stopImmediatePropagation();
        });
        this.addEventListener("loadend", event => {
            if (landed.length <= 2) event.stopImmediatePropagation();
        });
    }
    return open.call(this, method, url, ...args);
};
"""


def exercise(ctx, origin, width, lang, theme, skin):
    api = register(ctx, origin, "traveler", lang)
    api("me/preferences", "PATCH", theme=theme, skin=skin)
    page = ctx.new_page()
    page.add_init_script(HOLD)
    errors, ids, verified, sent = [], [], [], []
    by_name = {}
    page.on("pageerror", lambda error: errors.append(str(error)))

    def watch(route):
        request = route.request
        path = urlsplit(request.url).path
        if not request.url.startswith(origin + "/"):
            return route.abort()
        if path == "/api/chat/attachments" and request.method == "PUT":
            ids.append(request.headers["x-orbit-upload-id"])
        if path == "/api/chat/attachments/receipt":
            assert not request.post_data_buffer
            verified.append(request.headers["x-orbit-upload-id"])
        if path == "/api/chat/stream" and request.method == "POST":
            sent.append(request.post_data_json)
            packet = dict(type="done", messages=[], action_results=[],
                          engine={"mode": "local_planner", "label": {"en": "Demo", "zh": "演示"}})
            return route.fulfill(content_type="text/event-stream", body="data: " + json.dumps(packet) + "\n\n")
        return route.continue_()

    def remember(response):
        if response.url == origin + "/api/chat/attachments" and response.request.method == "PUT":
            name = json.loads(unquote(response.request.headers["x-orbit-upload-meta"]))["filename"]
            by_name[name] = response.json()["id"]

    page.on("response", remember)
    ctx.route("**/*", watch)
    page.goto(origin + "/#triage")
    page.locator(".perch-stage:visible").first.click()
    photos = ["devon", "bluegold", "ginger"]
    choose_files(page, [{"name": name + ".png", "mimeType": "image/png",
                         "buffer": (ROOT / f"web/public/avatars/cats/bust_matte_{name}.png").read_bytes()} for name in photos])
    area = page.locator(".dock-composer")
    tiles = area.locator(".attachment-tile")
    for _ in range(100):
        if page.evaluate("window.landed.length") == 2:
            break
        page.wait_for_timeout(50)
    assert page.evaluate("window.landed.length") == 2, errors
    expect(tiles.last).to_have_attribute("data-state", "queued")
    assert len(ids) == 2 and not verified
    caption = "帮我挑一张合照" if lang == "zh" else "Which photo would you pick?"
    area.locator("textarea").fill(caption)
    send = area.locator(".dock-send-circle")
    send.tap() if width < 500 else send.click()
    expect(area.locator(".dock-stop-btn")).to_be_visible()
    if output := os.environ.get("ORBIT_ACCEPTANCE_DIR"):
        page.screenshot(path=f"{output}/{width}-waiting.png")
    expect(tiles).to_have_count(0, timeout=7000)
    expect(area.locator("textarea")).to_have_value("")
    assert len(ids) == len(set(ids)) == 3 and sorted(verified) == sorted(ids[:2])
    assert len(sent) == 1 and sent[0]["message"] == caption
    assert len(set(sent[0]["attachment_ids"])) == 3 and not errors
    assert set(sent[0]["attachment_ids"]) == set(page.evaluate("landed"))
    assert sent[0]["attachment_ids"] == [by_name[name + ".png"] for name in photos]
    print(width, "2 lost receipts verified, 3 unique PUTs, 1 send", flush=True)


def main():
    with sync_playwright() as pw, closing(pw.chromium.launch(channel="chrome", headless=True,
            args=["--disable-background-networking", "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1"])) as browser:
        for width, height, lang, theme, skin in ((390, 844, "zh", "light", "companion"), (1440, 900, "en", "dark", "minimal")):
            with tempfile.TemporaryDirectory() as temp, server(ROOT / "web/dist", Path(temp)) as origin, closing(browser.new_context(
                    viewport={"width": width, "height": height}, is_mobile=width < 500, has_touch=width < 500,
                    service_workers="block", locale=lang)) as ctx:
                exercise(ctx, origin, width, lang, theme, skin)


if __name__ == "__main__":
    main()
