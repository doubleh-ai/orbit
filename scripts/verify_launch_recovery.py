"""Exercise interrupted initial resources and Navi loading on disposable local data."""
from contextlib import closing
import os
from pathlib import Path
import tempfile

from playwright.sync_api import expect, sync_playwright
from verify_workspace_sync import ROOT, server


def exercise(ctx, origin, width):
    assert ctx.request.post(origin + "/api/auth/demo").ok
    ctx.route("**/*", lambda r: r.continue_() if r.request.url.startswith(origin + "/") else r.abort())
    if width == 1120:
        ctx.add_init_script("""localStorage.setItem("orbit.theme", "dark");
            localStorage.setItem("orbit.skin_device_pin", "minimal");
            localStorage.setItem("orbit.locale", "en");""")
    page = ctx.new_page()
    errors = []
    page.on("pageerror", lambda err: errors.append(str(err)))
    page.set_default_timeout(10000)

    def capture(name):
        if path := os.getenv("ORBIT_ACCEPTANCE_DIR"):
            page.screenshot(path=Path(path) / f"{width}-{name}.png", animations="disabled")

    retry = page.locator("#orbit-launch a")
    for step, resource in enumerate(("index-*.js", "style-*.css", "ui-runtime-*.js")):
        target = origin + f"/?launch={step}#schedule"
        print(width, "interrupting", resource, flush=True)
        pattern = "**/assets/" + resource
        page.route(pattern, lambda r: r.abort())
        page.goto(target)
        expect(page.locator("#orbit-launch .failed")).to_be_visible()
        expect(page.locator("#orbit-launch .waiting")).not_to_be_visible()
        expect(retry).to_be_visible()
        expect(page.locator("#orbit-launch .failed span:visible")).to_have_attribute("lang", "en" if width == 1120 else "zh")
        if resource.startswith("index"):
            capture("failure")
        page.unroute(pattern)
        retry.click()
        expect(page.locator(".schedule-toolbar")).to_be_visible()
        expect(page).to_have_url(target)

    if width == 390:
        # A stalled module prevents DOMContentLoaded. Retry must work earlier.
        target = origin + "/?launch=stalled#schedule"
        blocked = []
        page.route("**/assets/index-*.js", lambda r: blocked.append(r), times=1)
        page.goto(target, wait_until="commit")
        expect(retry).to_be_hidden()
        expect(retry).to_be_visible(timeout=11500)
        assert blocked
        expect(page.locator("#orbit-launch .waiting")).to_be_visible()
        retry.click(no_wait_after=True)
        expect(page.locator(".schedule-toolbar")).to_be_visible()
        expect(page).to_have_url(target)

    print(width, "Entry script, runtime, CSS, route retention OK", flush=True)
    held = []
    dock = "**/assets/CopilotDock-*.js"
    page.route(dock, lambda r: held.append(r), times=1)
    page.goto(origin + "/#triage", wait_until="domcontentloaded")
    expect(page.locator(".today-page")).to_be_visible()
    launch = page.locator(".perch-stage")
    panel = page.locator(".copilot-shell[data-state=open]")
    editor = panel.locator(".dock-composer textarea")
    launch.click()
    expect(panel.locator(".page-load-wait")).to_be_visible()
    expect(panel.locator("button").first).to_be_focused()
    assert held
    if width == 390:
        panel.locator(".icon-btn").tap()
    else:
        page.keyboard.press("Escape")
    expect(panel).not_to_be_visible()
    held.pop().continue_()
    page.locator(".copilot-shell[data-state=closed]").wait_for(state="attached")
    expect(panel).not_to_be_visible()
    launch.click()
    draft = "给周三的我留点时间"
    editor.fill(draft)
    expect(panel.locator(".chat-destination [role=status][title]")).to_be_attached()
    panel.locator(".dock-close-btn").click()
    page.route(dock, lambda r: r.abort())
    page.reload()
    launch.click()
    failed = panel.locator(".page-load-error")
    expect(failed).to_be_visible()
    capture("dock-failed")
    assert failed.locator("button").first.evaluate("""b => {
        const r=b.getBoundingClientRect();
        return b.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2));
    }""")
    page.unroute(dock)
    failed.locator("button").first.click()
    expect(editor).to_have_value(draft)
    panel.locator(".dock-close-btn").click()
    expect(panel).not_to_be_visible()
    if width == 1440:
        # Chrome may deliver beforeinstallprompt well before Settings mounts.
        # Never invoke the real OS dialog in automation.
        assert page.evaluate("""() => {
            window.prompts = 0;
            const e = new Event("beforeinstallprompt", {cancelable: true});
            e.prompt = async () => { window.prompts++; };
            e.userChoice = Promise.resolve({outcome:"dismissed"});
            window.dispatchEvent(e);
            return e.defaultPrevented;
        }""")
        page.goto(origin + "/#agents")
        page.locator(".agent-section-list").get_by_role("tab", name="时区与通知").click()
        install = page.get_by_role("button", name="一键安装到桌面")
        install.click()
        expect(install).not_to_be_visible()
        assert page.evaluate("window.prompts") == 1
        print(width, "Early install prompt retained and consumed once (simulated)", flush=True)
    assert not errors, errors
    print(width, "Navi delayed open, close, restore, interrupted fetch, retry and saved draft OK", flush=True)


if __name__ == "__main__":
    dist = Path(os.getenv("ORBIT_ACCEPTANCE_DIST", ROOT / "web/dist"))
    with tempfile.TemporaryDirectory() as folder, server(dist, Path(folder)) as origin, sync_playwright() as pw, closing(
            pw.chromium.launch(channel="chrome", headless=True)) as browser:
        for width, height in ((1440, 900), (390, 844), (1120, 860)):
            with closing(browser.new_context(viewport={"width": width, "height": height}, is_mobile=width < 500,
                         locale="zh-CN", has_touch=width < 500, service_workers="block")) as ctx:
                exercise(ctx, origin, width)
