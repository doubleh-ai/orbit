"""Check the call dialog against simulated mobile keyboards, without starting audio."""
from contextlib import closing
import os
from pathlib import Path
import tempfile

from playwright.sync_api import expect, sync_playwright

from verify_keyboard_recovery import viewport
from verify_orbit_call import choose_call_draft
from verify_workspace_sync import ROOT, server


def verify(ctx, origin, width, height, lang, fallback=False):
    me = ctx.request.post(origin + "/api/auth/demo").json()
    assert ctx.request.patch(origin + "/api/me/preferences", headers={"X-Orbit-CSRF": me["csrf"]}, data={
        "locale": lang, "skin": "companion" if lang == "zh" else "minimal",
        "theme": "light" if width in (390, 1120) else "dark",
    }).ok
    errors = []

    def local(route):
        if not route.request.url.startswith(origin + "/") or "/api/chat/stream" in route.request.url:
            errors.append("unexpected request")
            return route.abort()
        route.continue_()

    ctx.route("**/*", local)
    if fallback:
        ctx.add_init_script("Object.defineProperty(window, 'visualViewport', {value:null})")
    page = ctx.new_page()
    page.set_default_timeout(6000)
    page.on("pageerror", lambda err: errors.append(str(err)))
    page.goto(origin + "/#triage")
    page.locator(".perch-stage").first.click()
    dialog = page.locator(".orbit-call[open]")
    start = page.locator(".orbit-call-launch").first
    start.click()
    choose_call_draft(dialog)
    field = dialog.locator(".orbit-call-editor textarea")
    correction = dialog.locator(".orbit-call-editor input")
    handoff = dialog.locator(".orbit-call-editor .primary")
    text = "地铁票 26 元" if lang == "zh" else "Train ticket 26 CNY"
    field.fill(text)
    expect(correction).to_be_visible()
    top = 0 if fallback else 26 if height < 500 else 52
    space = 180 if height < 500 else 388

    def settle():
        page.evaluate("() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(() => r())))")

    def visible(control, label):
        settle()
        box = dialog.bounding_box()
        rect = control.bounding_box()
        if out := os.getenv("ORBIT_ACCEPTANCE_DIR"):
            folder = Path(out)
            folder.mkdir(parents=True, exist_ok=True)
            suffix = "-fallback" if fallback else ""
            page.screenshot(path=folder / f"{width}-{label}{suffix}.png", animations="disabled",
                            clip={"x": 0, "y": top, "width": width, "height": space})
        for bounds in (box, rect):
            assert bounds and -1 <= bounds["x"] and bounds["x"] + bounds["width"] <= width + 1
            assert top-1 <= bounds["y"] and bounds["y"]+bounds["height"] <= top+space+1, (width, label, box, rect)
        assert control.evaluate("""el => {
          const b=el.getBoundingClientRect();
          return [b.top+2,b.bottom-2].every(y=>el.contains(document.elementFromPoint(b.left+b.width/2,y)));
        }"""), (width, label, rect)

    if fallback:
        page.set_viewport_size({"width": width, "height": space})
    else:
        viewport(page, space, top)
    visible(field, "draft")
    expect(field).to_be_focused()
    if space >= 388:
        visible(handoff, "with-draft")
    if width < 500:
        assert field.evaluate("el => parseFloat(getComputedStyle(el).fontSize)>=16")
    correction.fill("27 CNY")
    visible(correction, "correction")
    expect(handoff).to_be_disabled()
    page.evaluate("window.dispatchEvent(new PageTransitionEvent('pagehide', {persisted:true}))")
    page.evaluate("window.dispatchEvent(new PageTransitionEvent('pageshow', {persisted:true}))")
    page.wait_for_timeout(420)
    visible(correction, "resume")
    expect(correction).to_be_focused()
    expect(correction).to_have_value("27 CNY")
    expect(field).to_have_value(text)

    # Allow looking back at captions without pulling the editor back into view.
    dialog.evaluate("el => el.scrollTop=0")
    if not fallback:
        viewport(page, space, top)
    settle()
    assert dialog.evaluate("el => el.scrollTop") <= 1
    field.focus()
    visible(field, "refocus")
    correction.fill("")
    expect(handoff).to_be_enabled()
    dialog.evaluate("el => el.scrollTop=el.scrollHeight")
    visible(handoff, "action")
    if fallback:
        page.set_viewport_size({"width": width, "height": height})
    else:
        viewport(page, height)
    settle()
    if height > 500:
        assert dialog.bounding_box()["height"] > space
    page.keyboard.press("Escape")
    expect(dialog).to_be_hidden()
    # A browser without speech recognition reopens the editor directly.
    page.evaluate("""() => {
        for (const key of ["SpeechRecognition", "webkitSpeechRecognition"]) {
            Object.defineProperty(window, key, {value: undefined, configurable: true});
        }
    }""")
    start.click()
    expect(dialog.locator(".voice-intro")).to_have_count(0)
    choose_call_draft(dialog)
    expect(field).to_have_value("")
    if height > 500:
        assert dialog.bounding_box()["height"] > space
    field.fill(text)
    handoff.click()
    expect(page.locator(".dock-composer textarea")).to_have_value(text)
    assert not errors, errors
    print(width, lang, "fallback" if fallback else "visual viewport", "draft, correction, resume, scroll, reopen OK", flush=True)


if __name__ == "__main__":
    dist = Path(os.getenv("ORBIT_ACCEPTANCE_DIST", ROOT / "web/dist"))
    with tempfile.TemporaryDirectory() as tmp, server(dist, Path(tmp)) as origin, sync_playwright() as pw, closing(
        pw.chromium.launch(channel="chrome", args=["--disable-background-networking",
            "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1"])) as browser:
        for width, height, lang, fallback in [
            (390, 844, "zh", False), (430, 860, "en", False), (844, 390, "zh", False),
            (1120, 860, "en", False), (1440, 900, "zh", False), (390, 844, "en", True),
        ]:
            with closing(browser.new_context(viewport={"width": width, "height": height},
                         is_mobile=width < 1000, has_touch=width < 1000, locale=lang,
                         service_workers="block", reduced_motion="reduce")) as ctx:
                verify(ctx, origin, width, height, lang, fallback)
