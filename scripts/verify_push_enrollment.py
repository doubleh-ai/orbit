"""Lose the enrollment response after commit, using a disposable Chrome profile and local server."""
from contextlib import closing
import secrets
from urllib.parse import urlsplit

from playwright.sync_api import expect, sync_playwright

from verify_notice_devices import ROOT, isolated


MOCK = """
window.Notification = class {
  static permission = "granted";
  constructor() { throw Error("Unexpected notification"); }
};
Object.defineProperty(navigator, 'standalone', {value: true});
const keys = crypto.subtle.generateKey({name: 'ECDH', namedCurve: 'P-256'}, true, ['deriveBits'])
  .then(pair => crypto.subtle.exportKey('raw', pair.publicKey));
window.PushManager = class {
  async getSubscription() {
    if (window.failBrowser) throw Error('Browser unavailable');
    const publicKey = await keys;
    return {endpoint: 'https://push.invalid/enroll', getKey(key) {
      return key === 'p256dh' ? publicKey : new Uint8Array(16).buffer;
    }};
  }
};
Object.defineProperty(navigator.serviceWorker, 'ready', {value: Promise.resolve({
  pushManager: new PushManager(), getNotifications: async () => []
})});
"""


def check(ctx, base, platform):
    auth = ctx.request.post(base + "/api/auth/register", data={
        "username": "test" + secrets.token_hex(5), "password": secrets.token_urlsafe(20),
        "locale": "zh", "timezone": "Asia/Shanghai",
    })
    assert auth.ok
    headers = {"X-Orbit-CSRF": auth.json()["csrf"]}
    path = "/api/pwa/push/subscribe"
    status = base + "/api/pwa/status"
    # Same label, different devices. Only one is present in this browser.
    devices = []
    for cid in ("other-device", "this-device"):
        sub = ctx.request.post(base + path + "/direct", headers=headers,
                               data={"device_label": platform, "client_id": cid})
        assert sub.ok
        devices.append(sub.json()["id"])
    attempts, errors = [], []

    def intercept(route):
        req = route.request
        resource = urlsplit(req.url).path
        if not req.url.startswith(base + "/") or resource == "/api/pwa/push/test":
            errors.append(resource)
            return route.abort()
        if req.method == "POST" and resource.startswith("/api/pwa/push/"):
            attempts.append(resource)
            if resource == path:
                result = route.fetch()
                assert result.status == 201
                return route.abort("connectionclosed")
        route.continue_()

    ctx.route("**/*", intercept)
    ctx.add_init_script(MOCK)
    page = ctx.new_page()
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.goto(base + "/#agents")
    tab = page.locator(".agent-section-list .seg button").nth(1)
    expect(tab).to_be_visible()
    page.evaluate("""([owner,id]) => {
        localStorage.setItem('orbit.direct_push_id', 'this-device');
        localStorage.setItem('orbit.push.subscription', JSON.stringify({owner,id}));
    }""", [auth.json()["user"]["id"], devices[1]])
    panel = page.locator(".pwa-card .pwa-subbox").first
    renew = panel.get_by_role("button", name="更新本机订阅")
    rows = panel.locator(".pwa-device-row")
    with page.expect_response(status):
        tab.click()
    expect(renew).to_be_enabled()
    with page.expect_response(status):
        renew.click()
    expect(renew).to_be_enabled()
    expect(rows).to_have_count(2)
    expect(rows.filter(has_text="本机")).to_have_count(1)
    expect(rows.filter(has_text="本机").filter(has_text="锁屏推送")).to_have_count(1)
    assert attempts == [path, "/api/pwa/push/verify"], attempts
    registered = ctx.request.get(status).json()["subscriptions"]
    primary, = [s for s in registered if s["mode"] == "webpush"]
    assert {s["id"] for s in registered} == {devices[0], primary["id"]}
    assert primary["client_id"] == ("this-device" if platform == "Android" else "")
    assert page.evaluate("JSON.parse(localStorage.getItem('orbit.push.subscription')).id") == primary["id"]
    page.evaluate("window.failBrowser = true")
    renew.click()
    expect(page.locator(".toast")).to_contain_text("原有设置未变")
    assert attempts == [path, "/api/pwa/push/verify"]
    assert ctx.request.get(status).json()["subscriptions"] == registered
    assert not errors, errors


if __name__ == "__main__":
    with isolated(ROOT / "web/dist") as (base, _), sync_playwright() as pw, closing(pw.chromium.launch(
        channel="chrome", headless=True, args=["--disable-background-networking", "--disable-notifications",
                                              "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1"],
    )) as browser:
        for platform in ("iPhone", "Android", "Mac"):
            mobile = platform != "Mac"
            with closing(browser.new_context(
                viewport={"width": 390, "height": 844} if mobile else {"width": 1440, "height": 900},
                user_agent=f"Mozilla/5.0 ({platform})", service_workers="block", has_touch=mobile,
                is_mobile=mobile, reduced_motion="reduce", locale="zh-CN",
            )) as ctx:
                check(ctx, base, platform)
                print(platform, "migration, lost receipt, same-name peer and failed reconnect OK", flush=True)
