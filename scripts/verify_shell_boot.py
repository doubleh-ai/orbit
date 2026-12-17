"""Check a compressed Orbit build in isolated Chrome profiles with a disposable app."""
import gzip
import os
import re
import tempfile
import threading
import time
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

import uvicorn
from fastapi.responses import Response
from playwright.sync_api import expect, sync_playwright

from ui_viewport_gate import ROOT, _launch_browser, _pick_free_port


def verify(browser, origin, width, height, assets, version, downloads):
    with closing(browser.new_context(viewport={"width": width, "height": height}, locale="zh-CN",
                                     is_mobile=width < 500, has_touch=width < 500)) as ctx:
        page = ctx.new_page()
        errors = []
        page.on("pageerror", lambda exc: errors.append(type(exc).__name__))
        # Start outside the SPA, as if a previous shell already had all but one module.
        page.goto(origin + "/api/health")
        missing = next(path for path in assets if "/TripsView-" in path)
        previous = "orbit-shell-v" + str(version - 1)
        if width > 500:
            page.evaluate("""async ({previous, assets}) => {
                const cache = await caches.open(previous);
                await Promise.all(assets.map(async path => {
                    const response = await fetch(path, {cache: "no-store"});
                    if (response.headers.get("Content-Encoding") !== "gzip") throw new Error("not compressed");
                    await cache.put(path, response);
                }));
                await cache.put("/private", new Response("old"));
            }""", {"previous": previous, "assets": [x for x in assets if x != missing]})
        downloads.clear()
        page.goto(origin)
        expect(page.locator(".login-demo-btn")).to_be_visible()
        page.locator(".login-demo-btn").click()
        expect(page.locator(".today-page")).to_be_visible()
        page.wait_for_function("() => !!navigator.serviceWorker.controller", timeout=12000)
        name = "orbit-shell-v" + str(version)
        result = page.evaluate("""async ({assets,name}) => {
            const cache = await caches.open(name);
            const hits = await Promise.all(assets.map(path => cache.match(path)));
            return {
                cached: hits.filter(Boolean).length,
                gzip: hits.filter(hit=>hit?.headers.get("content-encoding")==="gzip").length,
                private: (await cache.keys()).some(key => /\\/api\\/|private/.test(key.url)),
                boot: !!(await cache.match(document.querySelector('script[src^="/boot.js"]').src)),
            };
        }""", {"assets": assets, "name": name})
        assert result == {"cached": len(assets), "gzip": len(assets), "private": False, "boot": True}, result
        if width > 500:
            # The browser requests the entry bundle before SW install, but not unused routes.
            assert downloads.count(missing) == 1
            assert not [url for url in downloads if "/ScheduleView-" in url]
        page.wait_for_function("""async () => {
            const cache = await caches.open("orbit-offline-data-v1");
            return !!(await cache.match("/api/me")) && !!(await cache.match("/api/state"));
        }""")
        ctx.set_offline(True)
        page.reload()
        expect(page.locator(".today-page")).to_be_visible()
        for cabin, selector in (("trips", ".trip-head"), ("schedule", ".schedule-toolbar"), ("agents", ".agent-section-list")):
            page.evaluate("cabin => {location.hash = cabin}", cabin)
            expect(page.locator(selector)).to_be_visible()
        ctx.set_offline(False)
        page.reload()
        expect(page.locator(".agent-section-list")).to_be_visible()
        assert not errors, errors
        print(width, "refresh" if width > 500 else "first install", result, "offline launch, unopened routes and reconnect OK", flush=True)


def run(dist):
    import sys
    sys.path.insert(0, str(ROOT))
    from server import config
    config.WEB_DIST = dist
    from server.app import app

    source = (ROOT / "web/public/sw.js").read_text()
    version = int(re.search(r'const CACHE = "orbit-shell-v(\d+)"', source)[1])
    assets = sorted(set(re.findall(r"/assets/[\w.-]+\.(?:js|css)", (dist / "index.html").read_text())))
    downloads = []
    compressed = {path: gzip.compress((dist / path.lstrip("/")).read_bytes()) for path in [*assets, "/boot.js"]}

    @app.middleware("http")
    async def fixture(request, next_handler):
        path = request.url.path
        if path == "/favicon.svg":
            return Response(status_code=404)
        if path == "/sw.js":
            return Response(source, media_type="text/javascript")
        if path in compressed and "gzip" in request.headers.get("accept-encoding", ""):
            downloads.append(path)
            return Response(compressed[path], media_type="text/css" if path.endswith(".css") else "text/javascript",
                            headers={"Content-Encoding": "gzip", "Vary": "Accept-Encoding", "Cache-Control": "no-store"})
        return await next_handler(request)

    port = _pick_free_port()
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning", access_log=False))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    try:
        deadline = time.monotonic() + 10
        while not server.started and thread.is_alive() and time.monotonic() < deadline:
            time.sleep(.05)
        assert server.started
        with sync_playwright() as pw, closing(_launch_browser(pw)) as browser:
            for width, height in [(390, 844), (1440, 900)]:
                verify(browser, f"http://127.0.0.1:{port}", width, height, assets, version, downloads)
    finally:
        server.should_exit = True
        thread.join(5)


if __name__ == "__main__":
    dist = Path(os.getenv("ORBIT_ACCEPTANCE_DIST", ROOT / "web/dist")).resolve()
    env = {k: os.environ[k] for k in ("HOME", "PATH", "TMPDIR", "LANG") if k in os.environ}
    with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, dict(
            env, ORBIT_DEMO="1", ORBIT_DATA_DIR=tmp, ORBIT_HEARTBEAT_SEC="0"), clear=True):
        run(dist)
