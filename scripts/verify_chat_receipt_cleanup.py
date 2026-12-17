"""A delivered task must not be repeated when the local draft store briefly fails."""
from contextlib import closing
import os
from pathlib import Path
import tempfile

from playwright.sync_api import expect, sync_playwright

from verify_history_sync import register
from verify_workspace_sync import ROOT, server


def exercise(ctx, origin, width, persistent):
    api = register(ctx, origin, "draftcheck", "zh")
    page = ctx.new_page()
    page.set_default_timeout(6000)
    errors, held, ids = [], [], []
    page.on("pageerror", lambda exc: errors.append(str(exc)))

    def intercept(route):
        req = route.request
        if not req.url.startswith(origin + "/"):
            errors.append("unexpected external request")
            return route.abort()
        if req.url.endswith("/api/chat/stream") and req.method == "POST":
            ids.append(req.post_data_json["request_id"])
            # Let the local planner commit before the browser receives its reply.
            response = route.fetch()
            if len(ids) == 1:
                held.append((route, response))
                return
            return route.fulfill(response=response)
        return route.continue_()

    def press(locator):
        locator.tap() if width < 500 else locator.click()

    ctx.route("**/*", intercept)
    page.goto(origin + "/#triage", wait_until="domcontentloaded")
    perch = page.locator(".perch-stage:visible").first
    press(perch)
    area = page.locator(".dock-composer")
    field = area.locator("textarea")
    send = area.locator(".dock-send-circle")
    caption = "请帮我创建任务：整理联调记录"
    field.fill(caption)
    expect(area.locator(".chat-destination [role=status][title]")).to_be_attached()
    press(send)
    for _ in range(240):
        if held:
            break
        page.wait_for_timeout(25)
    assert held, errors
    route, response = held.pop()
    assert response.ok, response.status

    def stored():
        state = api("state")
        return ([m["id"] for m in state["messages"] if m["sender"] == "user" and caption in m["content"]["zh"]],
                [t["id"] for t in state["tasks"] if "整理联调记录" in str(t["title"])])

    first = stored()
    assert all(len(group) == 1 for group in first)
    page.evaluate("""persistent => {
        const open = IDBDatabase.prototype.transaction;
        window.failures = 0;
        window.restoreReads = () => { IDBDatabase.prototype.transaction = open; };
        IDBDatabase.prototype.transaction = function(name, mode) {
            if (this.name === 'orbit-chat-drafts' && mode === 'readonly' && (persistent || !window.failures)) {
                window.failures++;
                throw new DOMException('Test read failure', 'UnknownError');
            }
            return open.apply(this, arguments);
        };
    }""", persistent)
    route.fulfill(response=response)
    page.wait_for_function("window.failures")
    expect(area.locator(".dock-stop-btn")).to_be_hidden()
    if width >= 500:
        # The desktop planner opens Work on success. Inspect the original composer.
        page.wait_for_url("**/#work")
        page.evaluate("location.hash = '#triage'")
        expect(page.locator(".perch-stage:visible, .dock-composer:visible").first).to_be_visible()
        if not field.is_visible():
            press(perch)
    if persistent:
        check = area.get_by_role("button", name="查询发送结果")
        expect(check).to_be_enabled()
        assert page.evaluate("window.failures") >= 2
        page.evaluate("window.restoreReads()")
        press(check)
        expect(check).to_have_count(0)
    expect(field).to_have_value("")
    assert not page.evaluate("Object.keys(sessionStorage).some(k=>k.startsWith('orbit.chat.retry.'))")
    page.reload(wait_until="domcontentloaded")
    if not field.is_visible():
        press(perch)
    expect(field).to_be_editable()
    expect(field).to_have_value("")
    expect(send).to_be_hidden()
    assert stored() == first and len(ids) == 1 and not errors, (stored(), first, ids, errors)
    print(width, "persistent" if persistent else "once", "one POST, one task, one message after reload", flush=True)


if __name__ == "__main__":
    dist = Path(os.getenv("ORBIT_ACCEPTANCE_DIST", ROOT / "web/dist"))
    with sync_playwright() as pw, closing(pw.chromium.launch(channel="chrome", headless=True, args=[
            "--disable-background-networking", "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1"])) as browser:
        for width, height in ((390, 844), (1440, 900)):
            for persistent in (False, True):
                with tempfile.TemporaryDirectory() as tmp, server(dist, Path(tmp)) as origin, closing(browser.new_context(
                        viewport={"width": width, "height": height}, is_mobile=width < 500, has_touch=width < 500,
                        service_workers="block", reduced_motion="reduce")) as ctx:
                    exercise(ctx, origin, width, persistent)
