"""Exercise a mailbox import and voice edit using disposable demo accounts.

Report scripted input cost, never field contents. Elapsed time includes browser
and local-server delays and is not a proxy for human task completion time.
"""
from datetime import date, timedelta
import re
from time import monotonic
from urllib.parse import urlsplit

from playwright.sync_api import expect, sync_playwright

from ui_viewport_gate import _launch_browser, _start_ephemeral_orbit, _stop_ephemeral_orbit


def journey(browser, width, height):
    base, proc, directory = _start_ephemeral_orbit()
    context = browser.new_context(viewport={"width": width, "height": height}, is_mobile=width < 500,
                                  has_touch=width < 500, locale="zh-CN", service_workers="block")
    try:
        login = context.request.post(base+"/api/auth/demo")
        assert login.ok
        hdr = {"X-Orbit-CSRF":login.json()["csrf"]}
        def post(path, payload):
            response = context.request.post(base+path, data=payload, headers=hdr)
            assert response.ok, (path, response.status)
            return response.json()
        state = context.request.get(base+"/api/state").json()
        tomorrow = (date.fromisoformat(state["today"])+timedelta(days=1)).isoformat()
        trip = post("/api/projects", {"name":"QA Japan", "domain":"trip","destination":"Kyoto",
                    "timezone":"Asia/Tokyo","start_date":tomorrow,"end_date":tomorrow})["id"]
        path = f"/api/trips/{trip}/items"
        flight = post(path, {"kind":"transit","title":"PVG → KIX","badge":"QA812","start_time":"11:00",
                            "end_time":"15:40","date":tomorrow,"day_index":1,"travelers":[state["user"]["username"]]})
        post(path, {"kind":"transit","title":"Kyoto Train","date":tomorrow,"day_index":1,"start_time":"17:00","end_time":"17:45"})
        page = context.new_page()
        page.set_default_timeout(8000)
        page.add_init_script("""(() => {
          const cost = window.stepCost = {clicks:0,inputs:0,cabinChanges:0};
          let cabin = location.hash;
          const count = e => {
            if (!e.isTrusted) return;
            if (e.type === 'click') cost.clicks++;
            else cost.inputs++;
            // SPA navigation via history.replaceState doesn't emit hashchange.
            if (location.hash !== cabin) { cabin = location.hash; cost.cabinChanges++; }
          };
          addEventListener('click',count,true);
          addEventListener('input',count,true);
        })()""")
        page.add_init_script("""sessionStorage.setItem('orbit.focus_agents_tab','time');
          sessionStorage.setItem('orbit.google.open','1');
          window.SpeechRecognition=window.webkitSpeechRecognition=class {
            start() {setTimeout(()=>this.onerror?.({error:'not-allowed'}),40)}
            abort() {} stop() {}
          };""")
        errors, effects = [], []
        page.on("pageerror", lambda e: errors.append(str(e)))
        def route(r):
            path = urlsplit(r.request.url).path
            if not r.request.url.startswith(base + "/"):
                errors.append(path)
                return r.abort()
            if r.request.method in ("POST","PATCH","PUT") and path.startswith(("/api/chat","/api/trips","/api/ledgers")):
                effects.append(path)
            r.continue_()
        context.route("**/*",route)
        page.goto(base + "/#agents", wait_until="domcontentloaded")
        pane = page.locator(".og-pane")
        page.locator(".og-nav [data-kind=mail]").wait_for()
        started = monotonic()
        page.locator(".og-nav [data-kind=mail]").click()
        pane.locator(".primary").click()
        pane.locator(".og-row").wait_for()
        pane.locator(".primary").click()
        pane.locator(".og-mail").click()
        expect(pane.locator("textarea")).to_have_value(re.compile("QA812"))
        expect(pane.locator(".og-banner")).to_contain_text("QA Japan")
        expect(pane.locator(".og-banner")).to_contain_text("15:40 → 17:10")
        pane.locator("button", has_text=re.compile("暂存到私人|Save to private|Save to my private",re.I)).click()
        pane.locator(".og-banner button").click()
        expect(page.locator('[data-trip-item-id="'+str(flight["id"])+'"]').first).to_be_visible()
        page.locator(".trip-watch summary").click()
        expect(page.locator(".trip-watch-body")).to_be_visible()
        page.locator(".perch-stage:visible").first.click()
        page.locator(".orbit-call-launch:visible").first.click()
        dialog = page.locator(".orbit-call")
        dialog.locator(".orbit-call-privacy button").last.click()
        expect(dialog).to_contain_text(re.compile("麦克风不可用|Microphone unavailable"))
        dialog.locator("textarea").fill("我到大阪了，帮我记一下机场大巴一千五百日元，顺便告诉同行我到了")
        dialog.locator(".orbit-call-editor input").fill("等一下，改成一千三，别发消息")
        dialog.locator(".orbit-call-editor input + button").click()
        draft = "我到大阪了，帮我记一下机场大巴1300日元"
        expect(dialog.locator("textarea")).to_have_value(draft)
        dialog.locator(".orbit-call-editor button.primary").click()
        expect(page.locator(".dock-composer textarea:visible")).to_have_value(draft)
        assert not errors and not effects, (errors,effects)
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth+1")
        print(width, "scripted interactions", page.evaluate("window.stepCost"),
              "seconds", round(monotonic() - started, 2), "unconfirmed changes", len(effects))
        print(f"{width}×{height} mail → private inbox → exact flight → watch → denied mic → corrected draft OK")
    finally:
        context.close()
        _stop_ephemeral_orbit(proc, directory)


if __name__ == "__main__":
    with sync_playwright() as p:
        browser = _launch_browser(p)
        for width, height in [(1440,900),(390,844)]:
            journey(browser,width,height)
        browser.close()
