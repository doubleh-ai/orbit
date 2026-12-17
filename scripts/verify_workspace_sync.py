"""Exercise browser lifecycle in an isolated Orbit. No external network, account or push provider.

Run .venv/bin/python scripts/verify_workspace_sync.py or pass --dist an existing test build.
"""
import argparse
from contextlib import closing, contextmanager
from collections import Counter
from datetime import date, timedelta
import os
from pathlib import Path
import secrets
import sqlite3
import subprocess
import sys
import tempfile
import time
from urllib.parse import urlsplit
from urllib.request import urlopen

from playwright.sync_api import expect, sync_playwright

from ui_viewport_gate import ROOT, _pick_free_port


@contextmanager
def server(dist, temp):
    port = _pick_free_port()
    origin = f"http://127.0.0.1:{port}"
    env = {k: os.environ[k] for k in ("PATH", "LANG", "HOME", "TMPDIR") if k in os.environ}
    env.update(PYTHONDONTWRITEBYTECODE="1", ORBIT_DEMO="1", ORBIT_HEARTBEAT_SEC="0", ORBIT_DATA_DIR=str(temp / "db"))
    start = """import sys, uvicorn
from pathlib import Path
from server import config
config.WEB_DIST = Path(sys.argv[1])
uvicorn.run("server.app:app", host="127.0.0.1", port=int(sys.argv[2]), access_log=False, log_level="error")
"""
    proc = subprocess.Popen([sys.executable, "-c", start, str(dist.resolve()), str(port)], cwd=ROOT, env=env)
    try:
        for _ in range(100):
            if proc.poll() is not None:
                raise RuntimeError("Isolated server failed to start")
            try:
                with urlopen(origin + "/api/health", timeout=.5) as response:
                    if response.status == 200:
                        break
            except OSError:
                time.sleep(.1)
        else:
            raise TimeoutError("Orbit startup")
        yield origin
    finally:
        proc.terminate()
        proc.wait(timeout=8)


INIT = """
window.probe={alerts:[], hidden:false, offset:0, frames:0, streams:0};
const wall=Date.now.bind(Date);
Date.now=()=>wall()+probe.offset;
Object.defineProperty(document,'hidden',{get:()=>probe.hidden});
Object.defineProperty(document,'visibilityState',{get:()=>probe.hidden?'hidden':'visible'});
window.EventSource=class extends EventSource {
  constructor(...args){
    super(...args); probe.streams++;
    this.addEventListener('message', event => {probe.frames++;probe.latest=JSON.parse(event.data);});
    probe.update=bundle=>this.dispatchEvent(new MessageEvent("message",{
      data:JSON.stringify({...probe.latest,bundle})
    }));
  }
  close(){if (!this.stopped) probe.streams--; this.stopped=true; super.close();}
};
window.Notification=class {
  static permission='granted';
  constructor(title,opts){probe.alerts.push(opts.data.notice);}
  close(){this.onclose?.();}
};
localStorage.setItem('orbit.direct_push_id','local-device');
probe.hide=()=>{probe.hidden=true;document.dispatchEvent(new Event('visibilitychange'));};
probe.resume=()=>{
  probe.hidden=false;
  document.dispatchEvent(new Event('visibilitychange'));
  window.dispatchEvent(new PageTransitionEvent('pageshow',{persisted:true}));
  window.dispatchEvent(new Event('focus'));
  window.dispatchEvent(new Event('online'));
};
"""


def verify(ctx, base, database, width, observe, idle):
    me = ctx.request.post(base + "/api/auth/register", data={
        "username": f"sync{width}", "password": secrets.token_urlsafe(20),
        "locale": "zh", "timezone": "Asia/Shanghai",
    })
    assert me.ok, me.status
    headers = {"X-Orbit-CSRF": me.json()["csrf"]}

    def write(path, data=None, method="POST"):
        result = ctx.request.fetch(base + "/api/" + path, method=method, headers=headers, data=data)
        assert result.ok, (path, result.status)
        return result.json()

    projects = ctx.request.get(base + "/api/state").json()["projects"]
    project = next(item["id"] for item in projects if item["domain"] == "work")
    task = write("tasks", {"project_id": project, "title": "initial-value"})["id"]
    write("pwa/push/subscribe/direct", {"client_id": "local-device"})
    page = ctx.new_page()
    page.set_default_timeout(7500)
    page.add_init_script(INIT)
    errors, counts = [], Counter()
    resolutions = []
    page.on("request", lambda req: resolutions.append((
        req.headers.get("x-orbit-notice"), req.headers.get("x-orbit-display"), req.headers.get("x-orbit-client")
    )) if req.url == base + "/api/pwa/push/resolve" else None)
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.on("request", lambda req: counts.update([urlsplit(req.url).path.removeprefix("/api/")])
            if req.url.startswith(base + "/api/") else None)
    body = page.locator("body")
    def wait_for_frames(minimum, alerts=None, timeout=7):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            n, received = page.evaluate("[probe.frames,probe.alerts.length]")
            if n >= minimum and (alerts is None or alerts == received):
                return
            page.wait_for_timeout(100)
        raise AssertionError((minimum, n, alerts, received, counts, errors))

    state, stream, pull, jobs = "state", "events/stream", "pwa/push/pull", "chat/jobs"
    # An in-progress job normally arms another poll after 2.4s.
    page.route("**/api/chat/jobs", lambda r: r.fulfill(json={"jobs": [{
        "request_id": "isolated", "status": "running", "stage": "responding",
        "cabin": "work", "background": True, "created_at": 1, "updated_at": 1,
    }]}))
    page.route("**/api/events/stream", lambda r: r.fulfill(status=503, body="unavailable"), times=1)
    page.goto(base + "/#work")
    expect(body).to_contain_text("initial-value")
    write(f"tasks/{task}", {"title": "after-disconnect"}, "PATCH")
    if observe:
        page.wait_for_timeout(3800)
    else:
        expect(body).to_contain_text("after-disconnect")
        wait_for_frames(1)
        assert counts[stream] == 2 and counts[state] == 2, counts
    print(width, "SSE 503", dict(counts), "resynced", "after-disconnect" in body.inner_text(), flush=True)
    if observe:
        # Restore a healthy baseline connection for the hidden-tab comparison.
        page.reload()
        expect(body).to_contain_text("after-disconnect")
        wait_for_frames(1)
        page.wait_for_timeout(1100)

    page.evaluate("probe.hide()")
    page.unroute("**/api/chat/jobs")
    if not observe:
        # A just-finished background response is already in the wake-up state.
        with closing(sqlite3.connect(database.as_uri() + "?mode=rw", uri=True)) as conn, conn:
            message = conn.execute(
                "INSERT INTO agent_messages(user_id,mode,sender_kind,speaker_slug,content_zh,content_en,created_at) "
                "VALUES(?,'router','agent','navi','已完成','Done',unixepoch())", (me.json()["user"]["id"],)
            ).lastrowid
        page.route("**/api/chat/jobs", lambda r: r.fulfill(json={"jobs": [{
            "request_id": "isolated", "status": "done", "stage": "done", "message_id": message,
            "cabin": "work", "background": True, "created_at": 1, "updated_at": 2,
        }]}))
    counts.clear()
    write(f"tasks/{task}", {"title": "while-hidden"}, "PATCH")
    assert write("pwa/push/test")["sent"] == 1
    page.wait_for_timeout(2850)
    print(width, "hidden", dict(counts), "streams", page.evaluate("probe.streams"), flush=True)
    if not observe:
        assert not counts and page.evaluate("probe.streams") == 0, counts
        expect(body).not_to_contain_text("while-hidden")
    counts.clear()
    page.evaluate("probe.resume()")
    if observe:
        page.wait_for_timeout(800)
    else:
        expect(body).to_contain_text("while-hidden")
        wait_for_frames(2, alerts=1)
        page.wait_for_timeout(300)
        assert all(counts[k] == 1 for k in (state, stream, jobs, pull)), counts
        notice, = page.evaluate("probe.alerts")
        # A concurrent state refresh may invalidate the response in flight.
        # Allow a single read-only check of the same handle, never two claims.
        claim = (notice, "1", "local-device")
        assert resolutions in ([claim], [claim, (notice, None, None)]), resolutions
        assert counts["pwa/push/resolve"] == len(resolutions)
    print(width, "wake", dict(counts), "notifications", page.evaluate("probe.alerts.length"), flush=True)
    if observe:
        return

    # A transport-level online event alone must not remove the cached-state warning.
    counts.clear()
    ctx.set_offline(True)
    expect(page.locator(".today-sync")).to_contain_text("离线快照")
    write(f"tasks/{task}", {"title": "after-recovery"}, "PATCH")
    page.route("**/api/state", lambda r: r.fulfill(status=503, json={"detail": "busy"}), times=1)
    with page.expect_response(lambda r: r.url.endswith("/api/state") and r.status == 503):
        ctx.set_offline(False)
    expect(page.locator(".today-sync")).to_contain_text("离线快照")
    expect(body).to_contain_text("after-recovery")
    expect(page.locator(".today-sync")).to_have_count(0)
    wait_for_frames(3)
    assert counts[state] == 2 and counts[stream] == 1, counts
    print(width, "offline then 503 then recovered", dict(counts), flush=True)
    if idle:
        counts.clear()
        before = page.evaluate("probe.frames")
        wait_for_frames(before+1, timeout=24)
        assert counts[state] == counts[jobs] == counts[stream] == 0 and 1 <= counts[pull] <= 2, counts
        print(width, "idle heartbeat", dict(counts), flush=True)

    # Deliver a build change in the same native stream without touching the build on disk.
    draft = page.locator(".proj-quick-add input")
    draft.fill("unsaved input")
    banner = page.locator(".workspace-update")
    page.evaluate("probe.update(1)")
    expect(banner).to_be_visible()
    expect(draft).to_be_focused()
    expect(draft).to_have_value("unsaved input")
    assert page.evaluate("document.documentElement.scrollWidth<=innerWidth+1")
    banner.get_by_text("稍后").click()
    page.evaluate("probe.update(1)")
    expect(banner).to_have_count(0)
    expect(draft).to_have_value("unsaved input")
    page.evaluate("probe.update(2)")
    with page.expect_navigation():
        banner.get_by_text("立即刷新").click()
    expect(body).to_contain_text("after-recovery")
    expect(banner).to_have_count(0)
    wait_for_frames(1)
    print(width, "update kept focus and draft until manual reload", flush=True)

    # No revision change. Simulate a new home day in both the browser and /state.
    page.evaluate("location.hash='#triage'")
    day = page.locator(".today-eyebrow")
    expect(day).to_be_visible()
    previous = day.inner_text()
    def tomorrow(route):
        response = route.fetch()
        payload = response.json()
        payload["today"] = (date.fromisoformat(payload["today"]) + timedelta(days=1)).isoformat()
        route.fulfill(response=response, json=payload)
    page.route("**/api/state", tomorrow)
    page.evaluate("probe.hide();probe.offset=86400000;localStorage.setItem('orbit.device.no-cache','1')")
    counts.clear()
    page.evaluate("probe.resume()")
    expect(day).not_to_have_text(previous)
    page.wait_for_timeout(400)
    assert counts[state] == counts[stream] == 1 and counts[pull] == 0, counts
    print(width, "midnight on temporary device", dict(counts), flush=True)

    # A replaced account epoch is checked before any resume work can run.
    page.evaluate("probe.hide();localStorage.setItem('orbit.offline.account-epoch','in.other')")
    counts.clear()
    page.evaluate("probe.resume()")
    expect(page.locator(".session-recovery")).to_be_visible()
    page.wait_for_timeout(200)
    assert not counts and not errors, (counts, errors)
    assert page.evaluate("probe.streams===0 && probe.alerts.length===0")
    assert page.evaluate("document.documentElement.scrollWidth<=innerWidth+1")
    print(width, "account replaced", dict(counts), "errors", errors, flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--dist", type=Path)
    parser.add_argument("--observe", action="store_true", help="Only log pre-fix event counts")
    parser.add_argument("--idle", action="store_true", help="Also wait for real idle server heartbeats")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="orbit-sync-") as folder:
        tmp = Path(folder)
        output = args.dist or tmp / "web"
        if not args.dist:
            subprocess.run(["node_modules/.bin/vite", "build", "--outDir", output], check=True, cwd=ROOT / "web")
        assert (output / "index.html").is_file()
        with server(output, tmp) as origin, sync_playwright() as pw, closing(
                pw.chromium.launch(channel="chrome", headless=True)) as browser:
            for w, h in [(1440, 900), (390, 844)]:
                with closing(browser.new_context(viewport={"width": w, "height": h}, locale="zh-CN",
                        is_mobile=w < 500, has_touch=w < 500, service_workers="block", reduced_motion="reduce")) as context:
                    context.route("**/*", lambda r: r.continue_() if r.request.url.startswith(origin + "/") else r.abort())
                    verify(context, origin, tmp / "db" / "orbit.db", w, args.observe, args.idle)
