"""Verify share instructions and ingest-token rotation in an isolated local Chrome.

Run .venv/bin/python scripts/verify_ingest_guide.py with a local build. Optional
ORBIT_ACCEPTANCE_DIST overrides it. Optional ORBIT_ACCEPTANCE_DIR saves only the
non-secret guide and dialogs. No system clipboard or real accounts.
"""
from contextlib import closing
import os
from pathlib import Path
import tempfile
import uuid

from playwright.sync_api import sync_playwright

from verify_history_sync import register
from verify_workspace_sync import ROOT, server


CLIPBOARD = """
window.clipTest = {mode:"allow", content:"", writes:0};
const memory = {writeText: async value => {
    clipTest.writes++;
    if (clipTest.mode === "deny") throw new DOMException("Not allowed", "NotAllowedError");
    clipTest.content = value;
}};
Object.defineProperty(navigator, "clipboard", {get: () => clipTest.mode === "missing" ? undefined : memory});
"""


def scenario(ctx, shortcut, origin, width):
    mobile = width == 390
    lang = "zh" if mobile else "en"
    api = register(ctx, origin, f"guide{width}", lang)
    api("me/preferences", "PATCH", skin="companion" if mobile else "minimal")
    endpoint = origin + "/api/pwa/quick-ingest"
    rotate_url = origin + "/api/pwa/ingest-token/rotate"
    errors, rotations = [], []

    def guard(route):
        request = route.request
        if not request.url.startswith(origin + "/"):
            return route.abort()
        if request.method == "POST" and any(part in request.url for part in ("/api/chat/", "/api/pwa/push/", "/api/notifications/test-")):
            errors.append("unexpected delivery")
            return route.abort()
        return route.continue_()

    def track(request):
        if request.method == "POST" and request.url == rotate_url:
            rotations.append(request)

    ctx.add_init_script(CLIPBOARD)
    ctx.route("**/*", guard)
    ctx.on("request", track)
    ctx.set_default_timeout(6500)

    def press(button):
        button.tap() if mobile else button.click()

    def open_settings():
        tab = ctx.new_page()
        tab.on("pageerror", lambda exc: errors.append("page error"))
        tab.goto(origin + "/#agents")
        press(tab.locator(".agent-section-list .seg button").nth(1))
        controls(tab)[1].wait_for()
        return tab

    def controls(tab):
        card = tab.locator(".pwa-card")

        def button(zh, en):
            return card.get_by_role("button", name=zh if mobile else en, exact=True)

        return (button("复制 iOS 快捷指令步骤", "Copy iOS Shortcut guide"),
                button("复制密钥", "Copy token"), button("重置密钥", "Rotate"))

    page = open_settings()
    guide, token_copy, rotate = controls(page)
    current = api("pwa/status")["ingest_token"]

    def report(outcome):
        print(width, "PASS", outcome, flush=True)

    def copy(tab, control):
        tab.evaluate("Object.assign(clipTest, {content:'', mode:'allow', writes:0}); undefined")
        press(control)
        tab.wait_for_function("clipTest.writes > 0")
        assert tab.evaluate("clipTest.writes") == 1
        return tab.evaluate("clipTest.content")

    def no_leak(tab, *tokens):
        # Return just a boolean. Do not include a failed DOM assertion's
        # accessibility tree or actual clipboard value in the test logs.
        assert tab.evaluate("""tokens => tokens.every(value =>
            !document.documentElement.outerHTML.includes(value) &&
            !location.href.includes(value))""", list(tokens)), "secret in rendered markup"

    def capture(tab, stage):
        scope = tab.locator(".modal" if stage == "confirm" else ".pwa-subbox:has(.pwa-ingest)")
        assert scope.evaluate("node => node.scrollWidth <= node.clientWidth + 1"), "sharing controls overflow"
        if folder := os.getenv("ORBIT_ACCEPTANCE_DIR"):
            Path(folder).mkdir(parents=True, exist_ok=True)
            assert scope.evaluate(r"node => !/orb_ing_|Bearer |\.ics\?|webhook/i.test(node.outerHTML)")
            scope.screenshot(path=Path(folder) / f"{width}-{stage}.png", animations="disabled")

    def shortcut_import(token, payload):
        try:
            return shortcut.post(endpoint, data=payload, headers={"Authorization": "Bearer " + token},
                                 max_redirects=0, timeout=5000)
        except Exception:
            # A browser request exception may contain its request headers.
            raise AssertionError("isolated shortcut request failed") from None

    def open_confirm(tab):
        press(controls(tab)[2])
        dialog = tab.locator(".modal")
        dialog.locator("button.btn.danger").wait_for()
        no_leak(tab, current)
        return dialog

    assert current
    no_leak(page, current)
    capture(page, "guide")
    for attempt, mode in enumerate(("deny", "missing")):
        if attempt:
            page.reload()
            token_copy.wait_for()
        page.evaluate("mode => {clipTest.mode = mode;}", mode)
        press(token_copy)
        page.locator(".toast").wait_for()
        no_leak(page, current)
        assert page.evaluate("""() => {
            const message = document.querySelector(".toast").textContent;
            return !clipTest.content && !/orb_ing_|Bearer/i.test(message) &&
                /剪贴板|复制失败|无法复制|clipboard|cannot copy|could not copy|copy failed/i.test(message);
        }"""), "missing safe copy error"
        assert page.evaluate("clipTest.writes") == (1 if mode == "deny" else 0)
        report(mode + " clipboard showed an error without the secret")

    instructions = copy(page, guide)
    assert endpoint in instructions and "POST" in instructions and "request_id" in instructions and "UUID" in instructions
    assert "Authorization" in instructions and "Bearer" in instructions
    assert current not in instructions and "orb_ing_" not in instructions
    assert copy(page, token_copy) == current
    no_leak(page, current)
    report("standalone guide contains request_id, separate copy returns just the key")

    dialog = open_confirm(page)
    cancel = dialog.get_by_role("button", name="取消" if mobile else "Cancel", exact=True)
    danger = dialog.locator("button.btn.danger")
    appearance = "el => [getComputedStyle(el).color, getComputedStyle(el).backgroundColor]"
    assert danger.evaluate(appearance) != cancel.evaluate(appearance)
    if mobile:
        assert min(btn.bounding_box()["height"] for btn in (cancel, danger, guide, token_copy, rotate)) >= 44
    capture(page, "confirm")
    press(cancel)
    dialog.wait_for(state="hidden")
    assert not rotations and api("pwa/status")["ingest_token"] == current
    report("cancel sent no request and kept the active key")

    other = open_settings()
    stale_dialog = open_confirm(other)
    page.bring_to_front()
    dialog = open_confirm(page)
    assert not rotations
    with page.expect_response(rotate_url) as response:
        press(dialog.locator("button.btn.danger"))
    assert response.value.ok and len(rotations) == 1
    previous_version = rotations[0].headers.get("if-match")
    assert previous_version and current not in previous_version
    dialog.wait_for(state="hidden")
    renewed = api("pwa/status")["ingest_token"]
    assert renewed and current != renewed
    copied = copy(page, token_copy)
    assert copied == renewed and renewed not in copy(page, guide)
    no_leak(page, current, renewed)

    payload = {"target": "vault", "text": "Harbor passport\nDate of expiry 2033-07-17",
               "request_id": str(uuid.uuid4())}
    before = {r["id"] for r in api("state")["life_vault"]}
    assert shortcut_import(current, payload).status == 401
    assert {r["id"] for r in api("state")["life_vault"]} == before
    first = shortcut_import(copied, payload)
    repeat = shortcut_import(copied, payload)
    assert first.ok and repeat.ok and first.json()["id"] == repeat.json()["id"]
    after = {r["id"] for r in api("state")["life_vault"]}
    assert after == before | {first.json()["id"]} and len(after) == len(before) + 1
    report("confirmed rotation revoked old key, cookie-free retry created exactly one item")

    other.bring_to_front()
    with other.expect_response(rotate_url) as rejected:
        with other.expect_response(origin + "/api/pwa/status") as refresh:
            press(stale_dialog.locator("button.btn.danger"))
    assert rejected.value.status == 412 and refresh.value.ok
    assert len(rotations) == 2 and rotations[1].headers.get("if-match") == previous_version
    stale_dialog.wait_for(state="hidden")
    assert api("pwa/status")["ingest_token"] == renewed and copy(other, controls(other)[1]) == renewed
    no_leak(other, current, renewed)
    assert not errors, errors
    report("stale window received 412 and refreshed to the same active key")

    # Lose a committed response and the automatic status check. Provide
    # read-only recovery without inviting a second rotation.
    status_url = origin + "/api/pwa/status"

    def lose(route):
        assert route.fetch().ok
        route.abort("failed")

    def unavailable(route):
        route.abort("failed")

    other.route(rotate_url, lose, times=1)
    other.route(status_url, unavailable)
    dialog = open_confirm(other)
    press(dialog.locator("button.btn.danger"))
    dialog.wait_for(state="hidden")
    retry = other.locator(".pwa-ingest [role=alert] button")
    retry.wait_for()
    assert all(not button.count() for button in controls(other)[1:])
    latest = api("pwa/status")["ingest_token"]
    assert len(rotations) == 3 and latest and latest not in (current, renewed)
    no_leak(other, current, renewed, latest)
    capture(other, "refresh")
    other.unroute(status_url, unavailable)
    with other.expect_response(status_url) as refreshed:
        press(retry)
    assert refreshed.value.ok and copy(other, controls(other)[1]) == latest
    assert len(rotations) == 3 and shortcut_import(renewed, payload).status == 401
    no_leak(other, current, renewed, latest)
    assert not errors, errors
    report("lost responses hid stale actions, manual status check recovered without rotating again")


def main():
    dist = Path(os.getenv("ORBIT_ACCEPTANCE_DIST", ROOT / "web/dist"))
    with tempfile.TemporaryDirectory() as tmp, server(dist, Path(tmp)) as origin, sync_playwright() as pw:
        with closing(pw.chromium.launch(channel="chrome", args=[
            "--disable-background-networking", "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1",
        ])) as browser:
            for width, height in [(390, 844), (1440, 900)]:
                with closing(browser.new_context(
                    viewport={"width": width, "height": height}, locale="zh-CN" if width == 390 else "en-US",
                    has_touch=width == 390, is_mobile=width == 390, service_workers="block",
                    user_agent=pw.devices["iPhone 13"]["user_agent"] if width == 390 else None,
                    reduced_motion="reduce",
                )) as ctx:
                    # The shortcut must work without a signed-in browser cookie.
                    shortcut = pw.request.new_context()
                    try:
                        scenario(ctx, shortcut, origin, width)
                    finally:
                        shortcut.dispose()


if __name__ == "__main__":
    main()
