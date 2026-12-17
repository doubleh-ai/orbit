"""Chrome with isolated Orbit demo data and synthetic Google callback/status outcomes.

Check actual hit targets on return without scrolling the card into view.
No Google connection is initiated. Set ORBIT_ACCEPTANCE_DIST and optionally
ORBIT_ACCEPTANCE_DIR. Run with PYTHONPATH=scripts if outside scripts/.
"""
from contextlib import closing
import json
import os
from pathlib import Path
import re
import tempfile
import time

from playwright.sync_api import expect, sync_playwright

from verify_workspace_sync import ROOT, server


CASES = ((390, 844, "zh", "light", "companion"),
         (1440, 900, "en", "dark", "minimal"),
         (430, 860, "en", "light", "minimal"),
         (1120, 860, "zh", "dark", "companion"),
         (375, 667, "zh", "light", "companion"),
         (360, 740, "en", "dark", "minimal"))
MODES = ("scope", "late", "retry", "recovered")


def geometry(loc, width, height):
    if not loc.count() or not loc.is_visible():
        return {"present": False, "clear": False}
    box = loc.bounding_box()
    assert box
    hits = loc.evaluate("""node => {
        const b = node.getBoundingClientRect();
        const x = b.left + b.width / 2;
        return [b.top+4, b.top+b.height/2, b.bottom-4].map(y =>
          node.contains(document.elementFromPoint(x,y)));
    }""")
    y, bottom = box["y"], box["y"] + box["height"]
    inside = (y >= -1 and bottom <= height+1 and box["x"] >= -1
              and box["x"]+box["width"] <= width+1)
    return {"present": True, "top": round(y), "bottom": round(bottom), "hits": hits,
            "clear": inside and all(hits)}


def verify(ctx, base, width, height, lang, theme, skin, mode, out):
    zh = lang == "zh"
    denied = mode in ("scope", "retry")
    outage = mode in ("retry", "recovered")
    result = "google_scope" if denied else "google_connected"
    checks = {"width": width, "lang": lang, "skin": skin, "theme": theme, "mode": mode}
    errors, requests = [], []
    api = base + "/api/google/"
    login = ctx.request.post(base + "/api/auth/demo")
    assert login.ok
    assert ctx.request.patch(base + "/api/me/preferences", headers={"X-Orbit-CSRF": login.json()["csrf"]},
                             data={"locale": lang, "theme": theme, "skin": skin}).ok
    # Model the real consent UI without enabling real OAuth on this server.
    assert ctx.request.get(api + "status").json()["demo"]
    grant = {"kind": "busy", "paused": 0, "until": int(time.time()) + 3600,
             "last_used": 0, "session": True, "revision": "a" * 24}
    phase = "offline" if outage else "initial"

    def local(route):
        req = route.request
        if not req.url.startswith(base + "/"):
            errors.append("external request")
            return route.abort()
        if not req.url.startswith(api):
            return route.continue_()
        requests.append(req.method + " " + req.url[len(api):])
        if req.method != "GET" or req.url != api + "status":
            errors.append("unexpected Google operation")
            return route.abort()
        # Let React commit the panel before the response inserts the content.
        time.sleep(.14)
        if phase == "offline":
            return route.fulfill(status=503, json={"detail": "google_unavailable"})
        active = phase == "active"
        return route.fulfill(json={"configured": True, "demo": False, "picker": False,
                                   "access_revision": ("a" if active else "b") * 24,
                                   "email": "demo@example.invalid" if active else "",
                                   "grants": [grant] if active else []})

    ctx.route("**/*", local)
    page = ctx.new_page()
    page.set_default_timeout(5000)
    page.on("pageerror", lambda exc: errors.append(type(exc).__name__))
    page.add_init_script("sessionStorage.setItem('orbit.google.result'," + json.dumps(result) + ")")
    page.goto(base + "/#agents?google=busy", wait_until="domcontentloaded")
    card = page.locator(".orbit-google")
    expect(card.locator("[data-kind=busy]")).to_have_attribute("aria-pressed", "true")
    assert page.evaluate("location.hash") == "#agents"
    assert page.evaluate("document.documentElement.classList.contains('dark')") == (theme == "dark")
    feedback = card.locator(".og-result")

    def button(cn, en):
        return card.get_by_role("button", name=cn if zh else en, exact=True)

    retry = button("重新检查连接", "Check connection again")
    connect = button("授权", "Connect")
    query = button("检查这一天", "Check this day")

    def observe(label, control, message=None):
        page.wait_for_timeout(180)
        checks[label] = geometry(control, width, height)
        if message is not None:
            checks[label + "_text"] = geometry(message, width, height)
        if out:
            page.screenshot(path=out/f"{width}-{lang}-{skin}-{mode}-{label}.png", animations="disabled")

    def recheck(next_phase):
        nonlocal phase
        phase = next_phase
        with page.expect_response(api + "status") as response:
            if width < 500:
                retry.tap()
            else:
                retry.click()
        assert response.value.ok

    if outage:
        alert = card.get_by_role("alert").first
        expect(alert).to_be_visible()
        expect(retry).to_be_enabled()
        observe("outage", retry, alert)
        recheck("initial" if denied else "active")

    if denied or mode == "late":
        expect(feedback).to_be_visible()
        text = feedback.inner_text()
        if denied:
            expect(connect).to_be_enabled()
            observe("denied", connect, feedback)
            notice = feedback.get_by_role("status").inner_text()
            checks["scope_named"] = bool(re.search(r"忙闲|空闲" if zh else r"free.?busy|availability", notice, re.I))
        else:
            checks["no_false_success"] = ("已连接 Google" if zh else "Google connected") not in text
            observe("unknown", retry, feedback)
            if retry.count():
                expect(retry).to_be_enabled()
                recheck("active")

    if not denied and phase == "active":
        expect(query).to_be_enabled()
        expect(connect).to_have_count(0)
        expect(card.locator("[data-kind=busy]")).to_contain_text("已授权" if zh else "Connected")
        observe("active", query)
    checks.update(queries=len(requests), writes=sum(s.startswith("POST") for s in requests), errors=errors)
    checks["ok"] = (not errors and checks["queries"] == (1 if mode == "scope" else 2)
                    and not checks["writes"] and (denied or phase == "active")
                    and checks.get("scope_named", True) and checks.get("no_false_success", True)
                    and all(v["clear"] for v in checks.values() if isinstance(v, dict)))
    return checks


# A models a Google redirect. B operates the same local session through
# the demo UI. Grant data, writes and cross-tab notifications are real.
def verify_tabs(ctx, base, width, height, lang, theme, skin, mode, out):
    zh = lang == "zh"
    denied = mode == "tab-scope"
    late = mode == "tab-late"
    result = "google_scope" if denied else "google_connected"
    api = base + "/api/google/"
    login = ctx.request.post(base + "/api/auth/demo")
    assert login.ok
    assert ctx.request.patch(base + "/api/me/preferences", headers={"X-Orbit-CSRF": login.json()["csrf"]},
                             data={"locale": lang, "theme": theme, "skin": skin}).ok
    initial = ctx.request.get(api + "status").json()
    assert initial["demo"] and not initial["grants"]
    a, b = ctx.new_page(), ctx.new_page()
    writes, errors, stages = [], [], {}
    for page in [a, b]:
        page.set_default_timeout(5000)
        page.on("pageerror", lambda e: errors.append(type(e).__name__))

    def local(route):
        req = route.request
        if not req.url.startswith(base + "/"):
            errors.append("external request")
            return route.abort()
        if not req.url.startswith(api):
            return route.continue_()
        if req.url == api + "status" and req.method == "GET":
            if req.frame.page == a:
                # Show the real consent UI while keeping demo grant data unmodified.
                response = route.fetch(max_redirects=0)
                assert response.ok and response.json()["demo"]
                return route.fulfill(json={**response.json(), "configured": True, "demo": False})
            return route.continue_()
        if req.method == "POST" and req.frame.page == b:
            data = req.post_data_json
            if data.get("kind") == "busy":
                if req.url == api + "begin" and data.get("demo") and data.get("lifetime") == "session":
                    writes.append("begin")
                    return route.continue_()
                if req.url == api + "manage" and data.get("action") in ("pause", "resume", "remove"):
                    writes.append(data["action"])
                    return route.continue_()
        errors.append("unexpected Google operation")
        return route.abort()

    ctx.route("**/*", local)
    a.add_init_script("sessionStorage.setItem('orbit.google.result'," + json.dumps(result) + ")")
    b.add_init_script("""sessionStorage.setItem('orbit.focus_agents_tab','time');
        sessionStorage.setItem('orbit.google.open','1');""")
    card = a.locator(".orbit-google")
    pane = card.locator(".og-pane")
    other = b.locator(".orbit-google")

    def button(node, cn, en):
        return node.get_by_role("button", name=cn if zh else en, exact=True)

    def action(cn, en, endpoint):
        b.bring_to_front()
        control = button(other, cn, en)
        with b.expect_response(api + endpoint) as response:
            control.tap() if width < 500 else control.click()
        assert response.value.ok

    retry = button(card, "重新检查连接", "Check connection again")

    def check(label, state):
        live = ctx.request.get(api + "status").json()
        assert live["demo"]
        grants = live["grants"]
        if state == "none":
            assert not grants
        else:
            assert len(grants) == 1 and grants[0]["kind"] == "busy" and grants[0]["session"]
            assert bool(grants[0]["paused"]) == (state == "paused")
        a.bring_to_front()
        with a.expect_response(api + "status") as response:
            if label == "retry":
                retry.tap() if width < 500 else retry.click()
            else:
                # Headless Chrome can leave both pages visible and focused.
                a.evaluate("window.dispatchEvent(new Event('focus'))")
        assert response.value.ok
        expected = {"active": ("已授权", "Connected"), "paused": ("已暂停", "Paused")}
        selected = card.locator("[data-kind=busy]")
        expect(selected).to_have_attribute("aria-pressed", "true")
        if state != "none":
            expect(selected).to_contain_text(expected[state][0 if zh else 1])
        for cn, en, only in (("检查这一天", "Check this day", "active"),
                             ("恢复", "Resume", "paused"), ("授权", "Connect", "none")):
            loc = button(card, cn, en)
            if state == only:
                expect(loc).to_be_enabled()
                expect(loc).to_be_visible()
            else:
                expect(loc).to_have_count(0)
        text = pane.inner_text()
        stale = []
        missing = ("请重新授权" if zh else "Connect again") in text
        connected = ("已连接 Google" if zh else "Google connected") in text
        if missing != (label == "initial" and denied):
            stale.append("scope")
        if state != "active" and connected:
            stale.append("success")
        unknown = late and label in ("initial", "retry")
        if (("暂未确认" if zh else "hasn’t been confirmed") in text) != unknown:
            stale.append("unconfirmed")
        if bool(retry.count()) != unknown:
            stale.append("retry")
        if unknown:
            expect(retry).to_be_enabled()
        stages[label] = stale
        if out:
            pane.evaluate("el=>el.scrollIntoView({block:'center',behavior:'instant'})")
            a.screenshot(path=out / f"{width}-{mode}-{label}.png", animations="disabled")

    b.goto(base + "/#agents", wait_until="domcontentloaded")
    expect(button(other, "使用示例", "Try sample")).to_be_enabled()
    if not (denied or late):
        action("使用示例", "Try sample", "begin")
    a.goto(base + "/#agents?google=busy", wait_until="domcontentloaded")
    expect(card.locator("[data-kind=busy]")).to_have_attribute("aria-pressed", "true")
    check("initial", "none" if denied or late else "active")
    if late:
        check("retry", "none")
    if denied or late:
        action("使用示例", "Try sample", "begin")
        check("granted", "active")
    for cn, en, label, state in (("暂停", "Pause", "paused", "paused"),
                                 ("恢复", "Resume", "resumed", "active"),
                                 ("移除", "Remove", "removed", "none")):
        action(cn, en, "manage")
        check(label, state)
    assert writes == ["begin", "pause", "resume", "remove"]
    return {"width": width, "mode": mode, "writes": writes, "errors": errors, "stale": stages,
            "ok": not errors and not any(stages.values())}


def main():
    dist = Path(os.getenv("ORBIT_ACCEPTANCE_DIST", ROOT / "web/dist"))
    out = os.getenv("ORBIT_ACCEPTANCE_DIR")
    if out:
        out = Path(out)
        out.mkdir(parents=True, exist_ok=True)
    failures = []
    with tempfile.TemporaryDirectory() as tmp, server(dist, Path(tmp)) as base, sync_playwright() as pw, \
            closing(pw.chromium.launch(channel="chrome", headless=True, args=[
                "--disable-background-networking", "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1",
            ])) as browser:
        for width, height, lang, theme, skin in CASES:
            tabs = ("tab-scope", "tab-success", "tab-late") if width in (390, 1440) else ()
            for mode in MODES + tabs:
                with closing(browser.new_context(
                    viewport={"width": width, "height": height}, is_mobile=width < 500, has_touch=width < 500,
                    service_workers="block", reduced_motion="reduce", timezone_id="Asia/Shanghai",
                    locale="zh-CN" if lang == "zh" else "en-US",
                )) as ctx:
                    run = verify_tabs if mode in tabs else verify
                    checks = run(ctx, base, width, height, lang, theme, skin, mode, out)
                    print(json.dumps(checks), flush=True)
                    if not checks["ok"]:
                        failures.append((width, mode))
    assert not failures, failures


if __name__ == "__main__":
    main()
