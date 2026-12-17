"""Test the settings device list against a disposable Orbit server in native Chrome.

Run .venv/bin/python scripts/verify_notice_devices.py after building the web app.
ORBIT_ACCEPTANCE_DIST selects a build, ORBIT_ACCEPTANCE_DIR keeps screenshots.
The push provider and browser outcome are simulated. No subscription or OS alert is created on a real device.
"""
import os
import re
import secrets
import sqlite3
import subprocess
import sys
import tempfile
import time
from contextlib import closing, contextmanager
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import urlopen

from playwright.sync_api import expect, sync_playwright
from ui_viewport_gate import ROOT, _pick_free_port
from verify_account_session import sign_out
from verify_work_actions import STYLES, capture, visible_controls

COPY = {
    "delivered_direct": ("已排队，等待设备接收", "Queued for device pickup"),
    "delivered_webpush": ("推送服务已接收", "Push service accepted"),
    "delivery_unknown": ("送达未确认", "Delivery unknown"),
    "webpush_error": ("推送失败", "Push failed"),
    "device_fetched": ("设备已请求内容", "Device requested the notification"),
    "browser_accepted": ("浏览器已接受通知", "Browser accepted notification"),
    "browser_rejected": ("浏览器未能显示通知", "Browser couldn’t show notification"),
    "expired": ("已超过提醒时间", "Reminder expired"),
}

# Keep the real enrollment records, queue, test orchestration and receipt writes.
# Never give the child process a real provider or any credentials.
SERVER = """
import io, sys, urllib.error, uvicorn
from pathlib import Path
from server import config, webpush
config.WEB_DIST = Path(sys.argv[1])

def offline(event, args):
    if event == 'socket.connect' or (event == 'socket.getaddrinfo' and args[0] != '127.0.0.1'):
        raise RuntimeError('Outbound network disabled')
sys.addaudithook(offline)

class Accepted(io.BytesIO):
    status = 201

def provider(request, **kwargs):
    assert request.full_url.startswith('https://push.invalid/')
    if request.full_url.endswith('/accepted'):
        return Accepted()
    if request.full_url.endswith('/unknown'):
        raise TimeoutError('synthetic timeout')
    raise urllib.error.HTTPError(request.full_url, 503, 'synthetic failure', {}, None)

webpush.encrypt_webpush = lambda *args: b'local only'
webpush.build_vapid_headers = lambda *args: {}
webpush.validate_push_endpoint = lambda ep, **kw: ep.startswith('https://push.invalid/')
webpush.notification_http.post = provider
uvicorn.run('server.app:app', host='127.0.0.1', port=int(sys.argv[2]), access_log=False, log_level='error')
"""


@contextmanager
def isolated(dist):
    with tempfile.TemporaryDirectory() as folder:
        port = _pick_free_port()
        origin = f"http://127.0.0.1:{port}"
        env = {key: os.environ[key] for key in ("PATH", "LANG", "HOME", "TMPDIR") if key in os.environ}
        env.update(ORBIT_DATA_DIR=folder, ORBIT_DEMO="1", ORBIT_HEARTBEAT_SEC="0")
        child = subprocess.Popen([sys.executable, "-B", "-c", SERVER, str(dist.resolve()), str(port)],
                                 cwd=ROOT, env=env)
        try:
            for _ in range(100):
                if child.poll() is not None:
                    raise RuntimeError("Local server failed to start")
                try:
                    with urlopen(origin + "/api/health", timeout=.5) as response:
                        if response.status == 200:
                            break
                except OSError:
                    time.sleep(.1)
            else:
                raise TimeoutError("Waiting for local Orbit")
            with closing(sqlite3.connect((Path(folder) / "orbit.db").as_uri() + "?mode=rw", uri=True)) as db:
                yield origin, db
        finally:
            child.terminate()
            child.wait(timeout=8)


def exercise(ctx, base, db, width, lang, theme, skin, recovery=None):
    case = f"devices-{width}-{lang}-{theme}-{skin}"
    zh, mobile = lang == "zh", width < 500
    credentials = {"username": f"qa{width}{lang}{theme}", "password": secrets.token_urlsafe(22)}
    registered = ctx.request.post(base + "/api/auth/register", data={
        **credentials, "locale": lang, "timezone": "Asia/Shanghai",
    })
    assert registered.ok, registered.status
    uid = registered.json()["user"]["id"]
    pref = ctx.request.patch(base + "/api/me/preferences", headers={"X-Orbit-CSRF": registered.json()["csrf"]},
                             data={"theme": theme, "skin": skin})
    assert pref.ok, pref.status
    cid = f"qa-direct-{uid}"
    expected = {}
    with db:
        # Same display label, independent routes. API list and test result orders differ.
        for name, endpoint, outcome in (
            ("Android", "orbit-direct://" + cid, "delivered_direct"),
            ("Desktop", f"https://push.invalid/{uid}/accepted", "delivered_webpush"),
            ("Desktop", f"https://push.invalid/{uid}/unknown", "delivery_unknown"),
            ("Mac", f"https://push.invalid/{uid}/failed", "webpush_error"),
        ):
            sid = db.execute(
                "INSERT INTO push_subscriptions(user_id,endpoint,device_label,p256dh,auth,created_at,last_used_at) "
                "VALUES(?,?,?,'stub','stub',unixepoch(),unixepoch())", (uid, endpoint, name),
            ).lastrowid
            expected[sid] = outcome
    direct, accepted, unknown, _ = expected
    errors, submissions = [], []
    status_url = base + "/api/pwa/status"
    test_url = base + "/api/pwa/push/test"

    def local(route):
        url = route.request.url
        path = urlsplit(url).path
        if not url.startswith(base + "/") or (path.startswith("/api/pwa/push/") and url != test_url):
            errors.append("unexpected browser network request")
            return route.abort()
        if url == test_url:
            submissions.append((route.request.method, route.request.headers.get("if-match")))
            if recovery == "both":
                assert route.fetch().ok
                return route.abort("connectionclosed")
        route.continue_()

    ctx.route("**/*", local)
    ctx.add_init_script("""window.Notification = class {
      static permission = 'denied';
      static requestPermission() { console.error('Unexpected permission request'); }
      constructor() { console.error('Unexpected OS notification'); }
    };""")
    page = ctx.new_page()
    page.set_default_timeout(7500)
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    page.on("console", lambda msg: errors.append(msg.text) if msg.text.startswith("Unexpected ") else None)
    page.on("response", lambda res: errors.append((urlsplit(res.url).path, res.status)) if res.status >= 400 else None)
    panel = page.locator(".pwa-card .pwa-subbox").first
    rows = panel.locator(".list-row")
    test = panel.get_by_role("button", name=re.compile("发送测试|Test push", re.IGNORECASE))
    refresh = panel.get_by_role("button", name="刷新回执" if zh else "Refresh results", exact=True)
    toast = page.locator(".toast")

    def press(button):
        button.tap() if mobile else button.click()

    def centre(item):
        item.evaluate("el => el.scrollIntoView({block:'center', behavior:'instant'})")

    def snap(step):
        centre(panel.locator(".list"))
        assert panel.evaluate("""box => [document.documentElement, box, ...box.querySelectorAll('.list-row')]
            .every(el => el.scrollWidth <= el.clientWidth + 1)"""), step
        capture(page, case, step)

    def open_settings():
        with page.expect_response(status_url) as received:
            press(page.locator(".agent-section-list .seg button").nth(1))
        expect(rows).to_have_count(4)
        expect(page.locator("html")).to_have_attribute("data-skin", skin)
        assert page.evaluate("document.documentElement.classList.contains('dark')") == (theme == "dark")
        return received.value.json()

    def verify(status, stage):
        receipts = {sub["id"]: sub["test_receipt"] for sub in status["subscriptions"]}
        actual = {sid: receipt["status"] for sid, receipt in receipts.items()}
        assert actual == expected, (stage, actual, expected)
        for sid, outcome in expected.items():
            row = rows.filter(has=page.locator(f'button[aria-label*="#{sid}"]'))
            expect(row).to_have_count(1)
            if sid in (accepted, unknown):
                expect(row).to_contain_text("Desktop")
            receipt = row.locator(".pwa-device-receipt")
            expect(receipt).to_have_attribute("data-status", outcome)
            expect(receipt).to_contain_text(COPY[outcome][0 if zh else 1])
            stamp = receipt.locator("time")
            expect(stamp).to_contain_text(re.compile(r"\d{1,2}:\d{2}"))
            assert stamp.evaluate("el => Date.parse(el.dateTime) / 1000") == receipts[sid]["created_at"]
            centre(row)
            expect(receipt).to_be_in_viewport(ratio=.98)
            box = receipt.bounding_box()
            assert box and box["x"] >= -1 and box["x"] + box["width"] <= width + 1, (stage, sid, box)
            assert receipt.evaluate("""el => {
              const r = el.getBoundingClientRect(), row = el.closest('.list-row').getBoundingClientRect();
              return r.left >= row.left - 1 && r.right <= row.right + 1 && r.bottom <= row.bottom + 1 &&
                el.scrollHeight <= el.clientHeight + 1 && el.scrollWidth <= el.clientWidth + 1;
            }"""), (stage, sid)
            visible_controls(row.locator("button"))
        snap(stage)

    page.goto(base + "/#agents")
    if recovery == "initial":
        page.route(status_url, lambda route: route.abort("connectionclosed"), times=1)
        with page.expect_event("requestfailed", predicate=lambda r: r.url == status_url):
            press(page.locator(".agent-section-list .seg button").nth(1))
        button = panel.get_by_role("button", name="刷新设备" if zh else "Refresh devices", exact=True)
        expect(button).to_be_visible(timeout=1600)
        expect(panel).not_to_contain_text("尚未绑定" if zh else "No devices")
        expect(rows).to_have_count(0)
        expect(toast).to_be_hidden()
        centre(button)
        visible_controls(button)
        capture(page, case, "initial")
        with page.expect_response(status_url):
            press(button)
        expect(rows).to_have_count(4)
        expect(test).to_be_enabled()
        assert not submissions and not errors
        return
    initial = open_settings()
    assert all(s["test_receipt"] is None for s in initial["subscriptions"])
    centre(test)
    visible_controls(test)
    expect(refresh).to_have_count(0)
    if recovery:
        page.route(status_url, lambda route: route.abort("connectionclosed"), times=1)
        with page.expect_event("requestfailed", predicate=lambda r: r.url == status_url):
            press(test)
        expect(refresh).to_be_visible(timeout=1600)
        expect(test).to_be_disabled()
        expect(rows).to_have_count(4)
        expect(toast).to_be_hidden()
        centre(refresh)
        visible_controls(refresh)
        capture(page, case, "uncertain-" + recovery)
        with page.expect_response(status_url) as current:
            press(refresh)
        verify(current.value.json(), "recovered-" + recovery)
        expect(test).to_be_enabled()
        assert len(submissions) == 1 and not errors, (submissions, errors)
        return
    with page.expect_response(test_url) as posted, page.expect_response(status_url) as updated:
        press(test)
    result = posted.value.json()
    assert (result["sent"], result["total"]) == (2, 4)
    assert {item["id"]: item["outcome"] for item in result["results"]} == expected
    assert submissions == [("POST", '"' + initial["subscriptions_version"] + '"')]
    expect(toast).to_be_visible()
    summary = toast.inner_text()
    snap("mixed")
    assert ("无法确认" if zh else "unknown") in summary, summary
    expect(toast).to_be_hidden()
    verify(updated.value.json(), "receipts")
    centre(refresh)
    visible_controls(refresh)

    ctx.set_offline(True)
    expect(test).to_be_disabled()
    expect(refresh).to_be_disabled()
    expect(panel.locator("button:enabled")).to_have_count(0)
    assert page.evaluate("navigator.onLine === false")
    expect(toast).to_be_hidden()
    snap("offline")
    ctx.set_offline(False)
    expect(refresh).to_be_enabled()

    # A failed read must preserve the last successful results and never re-submit the test.
    page.route(status_url, lambda route: route.abort("internetdisconnected"), times=1)
    press(refresh)
    expect(toast).to_contain_text("暂时无法刷新回执" if zh else "Couldn’t refresh results")
    verify(updated.value.json(), "refresh-failed")
    expect(toast).to_be_hidden()

    # Only this Direct client picks up its check. No visible device alert is sent.
    picked = ctx.request.get(base + "/api/pwa/push/pull?client_id=" + cid)
    assert picked.ok and len(picked.json()["items"]) == 1
    expected[direct] = "device_fetched"
    with page.expect_response(status_url) as refreshed:
        press(refresh)
    verify(refreshed.value.json(), "refreshed")
    page.reload()
    verify(open_settings(), "reloaded")

    # A timed-out provider can still deliver its opaque handle to the worker later.
    token, = db.execute("SELECT client_id FROM direct_notification_queue WHERE user_id=? AND subscription_id=? "
                        "AND delivered_at IS NULL", (uid, unknown)).fetchone()
    pickup = ctx.request.get(base + "/api/pwa/push/resolve", headers={
        "X-Orbit-Notice": token, "X-Orbit-Display": "1", "X-Orbit-Handoff": "1",
    })
    assert pickup.ok, pickup.status
    proof = pickup.json()["handoff"]
    outcome = "rejected" if skin == "companion" else "accepted"
    reported = ctx.request.post(base + "/api/pwa/push/handoff", headers={
        "X-Orbit-CSRF": proof["csrf"], "X-Orbit-Handoff": proof["token"], "X-Orbit-Result": outcome,
    })
    assert reported.ok, reported.status
    expected[unknown] = "browser_" + outcome
    # No refresh or second push. Even identical device labels must update independently.
    late = rows.filter(has=page.locator(f'button[aria-label*="#{unknown}"]')).locator(".pwa-device-receipt")
    expect(late).to_have_attribute("data-status", expected[unknown], timeout=15000)
    if outcome == "rejected":
        expect(late).to_contain_text("系统通知权限" if zh else "system notification permissions")
    verify(ctx.request.get(status_url).json(), "browser-receipt")
    # The shared activity window only holds ten rows. Evict this test and
    # make sure the settings card does not fall back to the transport timeout.
    with db:
        db.executemany("INSERT INTO notification_logs(user_id,provider,title,status,created_at) "
                       "VALUES(?, 'Local', 'New activity', 'delivered_local', unixepoch())", [(uid,)] * 11)
    with page.expect_response(lambda res: urlsplit(res.url).path == "/api/state", timeout=15000) as newer:
        assert ctx.request.patch(base + "/api/me/preferences", headers={"X-Orbit-CSRF": proof["csrf"]},
                                 data={"theme": theme}).ok
    assert all(log["provider"] == "Local" for log in newer.value.json()["notification_logs"])
    expect(page.get_by_text("New activity", exact=True).first).to_be_visible()
    expect(late).to_have_attribute("data-status", expected[unknown])
    sign_out(page)
    expect(page.locator("input[name=username]")).to_be_visible()
    page.goto("about:blank")
    assert ctx.request.post(base + "/api/auth/login", data=credentials).ok
    page.goto(base + "/#agents")
    verify(open_settings(), "signed-in-again")
    # A provider acceptance older than the queue lifetime is no longer pending pickup.
    with db:
        db.execute("UPDATE notification_logs SET created_at=unixepoch()-86460 WHERE user_id=? AND "
                   "id=(SELECT last_test_id FROM push_subscriptions WHERE id=?)", (uid, accepted))
        db.execute("UPDATE direct_notification_queue SET created_at=unixepoch()-86460 "
                   "WHERE user_id=? AND subscription_id=?", (uid, accepted))
    expected[accepted] = "expired"
    with page.expect_response(status_url) as expired:
        press(refresh)
    verify(expired.value.json(), "expired")
    assert len(submissions) == 1 and not errors, (submissions, errors)
    # Pause with a fresh Direct copy still waiting. A refresh or a keyboard/touch
    # resume must not re-enqueue it or silently send a second batch.
    channel = page.locator("#device-notifications")
    switch = channel.get_by_role("switch")
    enable = panel.get_by_role("button", name="开启本机推送" if zh else "Enable on this device", exact=True)
    jump = panel.get_by_role("button", name="前往通知渠道" if zh else "Go to notification channels", exact=True)
    receipt = rows.filter(has=page.locator(f'button[aria-label*="#{direct}"]')).locator(".pwa-device-receipt")
    expect(switch).to_be_checked()
    centre(test)
    with page.expect_response(test_url) as fresh:
        press(test)
    assert fresh.value.ok
    expect(receipt).to_have_attribute("data-status", "delivered_direct")
    centre(channel)
    press(channel.locator("label"))
    expect(switch).not_to_be_checked()
    expect(receipt).to_have_attribute("data-status", "cancelled")
    expect(enable).to_be_disabled()
    expect(test).to_be_disabled()
    expect(refresh).to_be_enabled()
    centre(refresh)
    with page.expect_response(status_url) as paused:
        press(refresh)
    assert len(paused.value.json()["subscriptions"]) == 4
    expect(receipt).to_contain_text("已取消" if zh else "Cancelled")
    snap("paused")
    centre(jump)
    press(jump)
    expect(switch).to_be_focused()
    expect(switch).to_be_in_viewport()
    if mobile:
        press(channel.locator("label"))
    else:
        switch.press("Space")
    expect(switch).to_be_checked()
    expect(enable).to_be_enabled()
    expect(test).to_be_enabled()
    expect(receipt).to_have_attribute("data-status", "cancelled")
    assert not db.execute("SELECT 1 FROM direct_notification_queue WHERE user_id=? AND delivered_at IS NULL",
                          (uid,)).fetchone()
    assert len(submissions) == 2 and not errors, (submissions, errors)
    print(case, summary, "offline locked, failed refresh, Direct pickup, late Web Push, "
          "reload, re-login, expiry and pause/resume OK", flush=True)


if __name__ == "__main__":
    dist = Path(os.getenv("ORBIT_ACCEPTANCE_DIST", ROOT / "web/dist"))
    with isolated(dist) as (base, db), sync_playwright() as pw, closing(pw.chromium.launch(
        channel="chrome", headless=True, args=["--disable-background-networking", "--disable-notifications",
                                              "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1"],
    )) as browser:
        failures = []
        recovery = os.getenv("ORBIT_NOTICE_RECOVERY")
        for lang, theme, skin in STYLES:
            for width, height in ((390, 844), (1440, 900)):
                with closing(browser.new_context(
                    viewport={"width": width, "height": height}, is_mobile=width < 500, has_touch=width < 500,
                    user_agent=("Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 "
                                "(KHTML, like Gecko) Version/18.0 Mobile/15E148 Safari/604.1"
                                if recovery and width < 500 else None),
                    reduced_motion="reduce", service_workers="block", timezone_id="Asia/Shanghai",
                    locale="zh-CN" if lang == "zh" else "en-US",
                )) as context:
                    if not recovery:
                        exercise(context, base, db, width, lang, theme, skin)
                        continue
                    assert recovery in ("initial", "status", "both")
                    try:
                        exercise(context, base, db, width, lang, theme, skin, recovery)
                        print(width, lang, theme, skin, recovery, "PASS", flush=True)
                    except AssertionError as error:
                        failures.append((width, lang, theme, skin, recovery, str(error)[:160]))
        assert not failures, failures
