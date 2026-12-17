"""Verify consent before replacing a session-only busy grant. Local demo only."""
import json
import os
from contextlib import closing
from pathlib import Path
import tempfile

from playwright.sync_api import expect, sync_playwright

from verify_workspace_sync import ROOT, server


def verify(browser, base, width, height, lang):
    assert base.startswith("http://127.0.0.1:")
    mobile = width < 500
    zh = lang == "zh"
    opts = dict(viewport={"width": width, "height": height}, is_mobile=mobile, has_touch=mobile,
                service_workers="block", reduced_motion="reduce", locale="zh-CN" if zh else "en-US",
                timezone_id="Asia/Shanghai")
    endpoint = base + "/api/google/"
    errors = []
    calls = []
    checks = {"width": width, "lang": lang}

    def local(route):
        if not route.request.url.startswith(base + "/"):
            errors.append("external")
            return route.abort()
        return route.continue_()

    def login(ctx):
        ctx.route("**/*", local)
        reply = ctx.request.post(base + "/api/auth/demo")
        assert reply.ok
        data = reply.json()
        return data["user"]["id"], {"X-Orbit-CSRF": data["csrf"]}

    def open_panel(ctx):
        p = ctx.new_page()
        p.set_default_timeout(6000)
        p.on("pageerror", lambda e: errors.append(type(e).__name__))
        p.goto(base + "/#agents?google=busy", wait_until="domcontentloaded")
        expect(p.locator(".orbit-google [data-kind=busy]")).to_have_attribute("aria-pressed", "true")
        return p

    def status(ctx, headers):
        response = ctx.request.get(endpoint + "status", headers=headers)
        assert response.ok
        return response.json()

    def available(ctx, headers):
        data = status(ctx, headers)
        assert len(data["grants"]) == 1
        g = data["grants"][0]
        assert g["kind"] == "busy" and g["session"] and not g["paused"]
        return g["revision"]

    def isolated(ctx, header, revision):
        data = status(ctx, header)
        if data["email"] or data["grants"]:
            return False
        for binding in [{}, {"revision": revision}]:
            reply = ctx.request.post(endpoint + "day", headers=header,
                                     data={"details": False, "day": "2030-01-10", "zone": "Asia/Shanghai", **binding})
            if reply.status != 403 or reply.json().get("detail") != "google_inactive":
                return False
        return True

    def press(el):
        expect(el).to_be_enabled()
        el.tap() if mobile else el.click()

    def sample(page):
        return page.locator(".orbit-google").get_by_role("button", name="使用示例" if zh else "Try sample", exact=True)

    def query(page):
        button = page.locator(".orbit-google").get_by_role("button", name="检查这一天" if zh else "Check this day", exact=True)
        with page.expect_response(endpoint + "day") as response:
            press(button)
        assert response.value.ok
        expect(page.locator(".og-pane .tnum").first).to_contain_text("19:30")
        expect(button).to_be_enabled()

    with closing(browser.new_context(**opts)) as a, closing(browser.new_context(**opts)) as b:
        uid, ah = login(a)
        other, bh = login(b)
        assert uid == other and ah != bh
        assert a.request.patch(base + "/api/me/preferences", headers=ah, data={
            "locale": lang, "theme": "light" if zh else "dark", "skin": "minimal" if zh else "companion",
        }).ok
        first = open_panel(a)
        press(sample(first))
        query(first)
        old = available(a, ah)
        checks["B_denied_before"] = isolated(b, bh, old)
        assert checks["B_denied_before"]
        second = open_panel(b)
        pane = second.locator(".orbit-google .og-replace")
        second.on("response", lambda r: calls.append(r.status) if r.url == endpoint + "begin" else None)
        with second.expect_response(endpoint + "begin") as started:
            press(sample(second))
        conflict = started.value
        checks["conflict"] = (conflict.status == 409 and conflict.json().get("detail") == "google_other_session")
        if not checks["conflict"]:
            checks.update(begin=calls, original_preserved=bool(status(a, ah)["grants"]),
                          replacement_installed=bool(status(b, bh)["grants"]))
            print(json.dumps(checks), flush=True)
            return False
        expect(pane).to_be_visible()
        expect(pane.locator(".primary")).to_be_enabled()
        expect(pane.locator(".ghost")).to_be_enabled()
        assert available(a, ah) == old and isolated(b, bh, old)
        assert "demo@example.invalid" not in pane.inner_text() and old not in pane.inner_text()
        assert "google_other_session" not in pane.inner_text()
        expect(pane).to_be_in_viewport(ratio=.95)
        assert pane.evaluate("""(el, mobile) => el.scrollWidth <= el.clientWidth + 1 &&
          [...el.querySelectorAll("button")].every(b=>{
            const r=b.getBoundingClientRect();
            return r.x>=-1 && r.right<=innerWidth+1 && (!mobile || r.height>=44) &&
                   b.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2));
          })""", mobile)
        if out := os.environ.get("ORBIT_ACCEPTANCE_DIR"):
            Path(out).mkdir(parents=True, exist_ok=True)
            second.screenshot(path=Path(out) / f"session-replace-{width}.png", animations="disabled")
        press(pane.locator(".ghost"))
        expect(pane).to_be_hidden()
        expect(sample(second)).to_be_enabled()
        assert calls == [409] and available(a, ah) == old and isolated(b, bh, old)
        query(first)
        checks["cancel_preserves_A"] = True
        press(sample(second))
        expect(pane).to_be_visible()
        assert available(a, ah) == old and isolated(b, bh, old)
        with second.expect_response(endpoint + "begin") as replacement:
            press(pane.locator(".primary"))
        assert replacement.value.ok
        expect(pane).to_be_hidden()
        query(second)
        assert available(b, bh) != old and calls == [409, 409, 200]
        checks["B_connected"] = True
        checks["A_denied_after"] = isolated(a, ah, old)
        assert checks["A_denied_after"]
        # Different browser contexts share no BroadcastChannel. Verify on focus.
        first.evaluate("window.dispatchEvent(new Event('focus'))")
        expect(sample(first)).to_be_enabled()
        expect(first.locator(".og-pane .tnum")).to_have_count(0)
        expect(first.locator(".og-pane")).not_to_contain_text("demo@example.invalid")
        checks.update(A_cleared=True, begin=calls, errors=errors)
        assert not errors
        print(json.dumps(checks), flush=True)
        return True


if __name__ == "__main__":
    dist = Path(os.environ.get("ORBIT_ACCEPTANCE_DIST", ROOT / "web/dist"))
    assert (dist / "index.html").is_file()
    with sync_playwright() as pw, closing(pw.chromium.launch(
        channel="chrome", headless=True,
        args=["--disable-background-networking", "--disable-notifications",
              "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1"],
    )) as browser:
        results = []
        for viewport in [(390, 844, "zh"), (1440, 900, "en")]:
            with tempfile.TemporaryDirectory() as folder, server(dist, Path(folder)) as origin:
                results.append(verify(browser, origin, *viewport))
        if not all(results):
            raise SystemExit(1)
