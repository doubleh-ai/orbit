"""Exercise cold and interrupted receipt navigation in an isolated Chrome profile."""
from contextlib import closing
from datetime import date, timedelta
import os
from pathlib import Path
from urllib.parse import urlsplit
from unittest.mock import patch

from playwright.sync_api import expect, sync_playwright

from ui_viewport_gate import _launch_browser, _start_ephemeral_orbit, _stop_ephemeral_orbit


DIST = Path(os.getenv("ORBIT_TEST_DIST") or Path(__file__).resolve().parents[1] / "web/dist")


def verify(ctx, origin, width):
    auth = ctx.request.post(origin + "/api/auth/demo")
    assert auth.ok
    data = ctx.request.get(origin + "/api/state").json()
    uid = data["user"]["id"]
    initial = next(p["id"] for p in data["projects"] if p["domain"] == "trip")
    address = next(t["id"] for t in data["trip_items"] if t["project_id"] == initial and t["kind"] == "stay")
    transfer = next(t for t in data["trip_items"] if t["project_id"] == initial and t["badge"] == "Haruka")
    memory = data["memories"][0]["id"]
    start = date.fromisoformat(data["today"]) + timedelta(days=30)
    name = f"QA Journey {width}"
    added = ctx.request.post(origin + "/api/projects", headers={"X-Orbit-CSRF": auth.json()["csrf"]}, data={
        "name": name, "domain": "trip", "timezone": "Asia/Shanghai",
        "start_date": str(start), "end_date": str(start + timedelta(days=1))})
    assert added.ok
    second = added.json()["id"]

    def check(action, kind, target, selector, *, cancel=False, guided=False, stale=False):
        page = ctx.new_page()
        page.set_default_timeout(5500)
        errors, held = [], []
        page.on("pageerror", lambda err: errors.append(str(err)))
        cabin = action.split(".")[0]
        module = f"/assets/{cabin.title()}View-"
        page.add_init_script(f"""localStorage.setItem("orbit.ui.{uid}.trips.pid", "{initial}");
            localStorage.setItem("orbit.ui.{uid}.agents.tab", '"seats"');""")

        def intercept(route):
            if not route.request.url.startswith(origin + "/"):
                return route.abort()
            path = urlsplit(route.request.url).path
            if path.startswith(module):
                held.append(route)
                return
            if path == "/api/state":
                response = route.fetch()
                state = response.json()
                label = {"zh": action, "en": action}
                # Only supply the receipt. All destination records and permissions are real.
                intent = dict(protocol="orbit.ui_intent.v1", action_id=action, change_kind="write",
                              cabin=cabin, target_kind=kind, target_id=target, label=label)
                intents = [intent]
                plan = None
                if cancel:
                    # A second target would navigate away again if cancellation only discarded
                    # the late import and let the next step in the original batch run.
                    intents.append(dict(intent, cabin="agents", action_id="agents.focus_memory",
                                        target_kind="memory", target_id=memory))
                    plan = dict(kind="manifest", title="QA", steps=[
                        dict(kind="create_trip", title="QA"), dict(kind="save_memory", title="QA")])
                state["messages"] = [dict(id=123456, mode="router", sender="agent", speaker="navi",
                    speaker_name={"zh": "Navi", "en": "Navi"}, content=label, action=plan,
                    action_state="applied" if plan else "", meta={"ui_intents": intents})]
                return route.fulfill(response=response, json=state)
            if stale and path.endswith("/route-map"):
                response = route.fetch()
                payload = response.json()
                stop = next(s for s in payload["unlocated_stops"] if s["id"] == transfer["id"])
                stop["day"] += 1
                return route.fulfill(response=response, json=payload)
            if path.endswith("/radar"):
                return route.abort()
            if path == "/" or path.startswith("/assets/"):
                return route.fulfill(path=DIST / (path.lstrip("/") or "index.html"))
            return route.continue_()

        page.route("**/*", intercept)
        page.goto(origin + "/#triage")
        page.locator(".perch-stage").first.click()
        page.locator(".orbit-plan-locate" if cancel else ".orbit-inline-replay" if guided else ".orbit-receipt-locate").click()
        expect(page.locator(".cabin-stage .page-load-wait")).to_be_visible()
        page.wait_for_timeout(850 if guided else 600)  # Hold past cursor dwell or fast-mode frames.
        assert held
        if cancel:
            if width == 390:
                page.locator('[data-cabin="triage"]:visible').first.click()
            else:
                page.evaluate("location.hash = 'triage'")
            expect(page.locator(".today-page")).to_be_visible()
        for route in held:
            route.fulfill(path=DIST / urlsplit(route.request.url).path.lstrip("/"))
        if cancel:
            page.wait_for_timeout(350)
            expect(page.locator(".today-page")).to_be_visible()
            assert not page.evaluate("performance.getEntriesByType('resource').some(e => e.name.includes('/AgentsView-'))")
            assert not page.evaluate("sessionStorage.getItem('orbit.focus_trip_id')")
        elif stale:
            expect(page.get_by_text("暂时无法获取与当前行程一致的地图。")).to_be_visible()
            expect(page.locator("[data-route-stop-id]")).to_have_count(0)
        else:
            expect(page.locator(selector)).to_be_in_viewport()
            if action == "trips.focus_address":
                other = page.locator(f'[data-route-stop-id="{transfer["id"]}"][data-located="false"]')
                expect(other).to_contain_text(transfer["title"]["zh"])
                if folder := os.getenv("ORBIT_ACCEPTANCE_DIR"):
                    page.screenshot(path=Path(folder) / f"route-{width}.png")
            if kind == "trip":
                expect(page.locator(".trip-head")).to_contain_text(name)
        assert not errors, errors
        print(width, action, "cancel" if cancel else "stale" if stale else "guided" if guided else "fast", "OK", flush=True)
        page.close()

    check("agents.focus_memory", "memory", memory, f'[data-memory-id="{memory}"].agent-focus-pulse')
    check("trips.focus_trip", "trip", second, ".trip-head.agent-focus-pulse")
    check("trips.focus_address", "trip_item", address, f'[data-route-item-id="{address}"].agent-focus-pulse', guided=True)
    check("trips.focus_address", "trip_item", address, "", guided=True, stale=True)
    check("trips.focus_trip", "trip", second, "", cancel=True)


def main():
    env = {k: os.environ[k] for k in ("PATH", "LANG", "HOME", "TMPDIR") if k in os.environ}
    with patch.dict(os.environ, dict(env, ORBIT_HEARTBEAT_SEC="0", ORBIT_OFFLINE_TILES="1"), clear=True):
        base, process, temp = _start_ephemeral_orbit()
    try:
        with sync_playwright() as pw, closing(_launch_browser(pw)) as browser:
            for width, height in [(1440, 900), (390, 844)]:
                with closing(browser.new_context(viewport={"width": width, "height": height}, is_mobile=width < 500,
                             has_touch=width < 500, service_workers="block", reduced_motion="reduce", locale="zh-CN")) as ctx:
                    verify(ctx, base, width)
    finally:
        _stop_ephemeral_orbit(process, temp)


if __name__ == "__main__":
    main()
