"""Verify keyboard, reading position and search handoffs on an isolated workspace.

Chrome (or WebKit with --webkit) handles layout and focus. VisualViewport sizes are
simulated, so this complements a phone pass rather than testing a native IME.
"""
import argparse
import os
import sqlite3
import time
from contextlib import closing
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlsplit

from playwright.sync_api import expect, sync_playwright
from ui_viewport_gate import (
    _launch_browser,
    _start_ephemeral_orbit,
    _stop_ephemeral_orbit,
)


def viewport(page, height, offset=0):
    page.evaluate("""([height,offsetTop]) => {
        for(const [k,value] of Object.entries({height,offsetTop})) {
            Object.defineProperty(visualViewport,k,{configurable:true,value});
        }
        visualViewport.dispatchEvent(new Event('resize'));
        visualViewport.dispatchEvent(new Event('scroll'));
    }""", [height, offset])


def verify(ctx, origin, width, height, language, keyboard_height, database, seed):
    user = ctx.request.post(origin + "/api/auth/demo").json()
    assert ctx.request.patch(origin + "/api/me/preferences", headers={"X-Orbit-CSRF": user["csrf"]}, data={
        "locale": language, "skin": "companion" if language == "zh" else "minimal",
        "theme": "light" if language == "zh" else "dark",
    }).ok
    if seed:
        with closing(sqlite3.connect(database)) as db, db:
            db.executemany("""INSERT INTO agent_messages
              (user_id,mode,sender_kind,speaker_slug,content_zh,content_en,created_at)
              VALUES (?,'router',?,'navi',?,?,?)""",
              [(user["user"]["id"], "user" if i % 2 == 0 else "agent",
                f"#{i} 先确认行程变更，再更新日程。请查一下出发日期和时间。",
                f"#{i} Confirm the new departure date before updating the itinerary.", int(time.time()))
               for i in range(28)])

    def local_only(route):
        if not route.request.url.startswith(origin + "/"):
            return route.abort()
        path = urlsplit(route.request.url).path
        if (dist := os.getenv("ORBIT_ACCEPTANCE_DIST")) and (path == "/" or path.startswith("/assets/")):
            file = (Path(dist) / (path.lstrip("/") or "index.html")).resolve()
            assert file.is_relative_to(Path(dist).resolve())
            return route.fulfill(path=file)
        return route.continue_()

    page = ctx.new_page()
    page.set_default_timeout(7000)
    errors = []
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    page.route("**/*", local_only)
    page.goto(origin + "/#work")
    expect(page.locator(".work-view")).to_be_visible()
    page.locator(".perch-stage").first.click()
    dock = page.locator(".copilot-shell")
    body = dock.locator(".dock-body")
    editor = dock.locator(".dock-composer textarea")
    more = dock.locator(".dock-more-btn")
    send = dock.locator(".dock-send-circle")
    query = page.locator(".palette-in input")
    row = page.locator(".palette-row[data-active]")
    expect(editor).to_be_editable()
    expect(body.locator(".msg.agent").last).to_be_visible()
    top = 52 if keyboard_height else 0
    available = keyboard_height or height

    def visible(locator):
        box = locator.bounding_box()
        assert box and top-1 <= box["y"] and box["y"]+box["height"] <= top+available+1, (width, box)
        assert 0 <= box["x"] and box["x"]+box["width"] <= width+1, (width, box)

    def capture(label):
        if folder := os.getenv("ORBIT_ACCEPTANCE_DIR"):
            image = Path(folder) / f"{width}-{language}-{label}.png"
            image.parent.mkdir(parents=True, exist_ok=True)
            page.screenshot(path=image, animations="disabled",
                            clip={"x": 0, "y": top, "width": width, "height": available})

    if keyboard_height:
        page.evaluate("document.documentElement.style.setProperty('--safe-bottom', '34px')")
    # Newest turn stays visible when typing. Reading an older turn opts out.
    editor.fill("草稿" if language == "zh" else "Draft")
    expect(send).to_be_enabled()
    if keyboard_height:
        viewport(page, available, top)
        expect(dock).to_have_attribute("data-kbd", "true")
    page.wait_for_function("""() => {
       const el=document.querySelector('.dock-body');
       return el.scrollHeight-el.scrollTop-el.clientHeight < 3;
    }""")
    if keyboard_height:
        viewport(page, height)
        expect(dock).not_to_have_attribute("data-kbd", "true")
    body.evaluate("el=>el.scrollTop=140")
    page.wait_for_timeout(120)
    # Checking scrollTop alone misses padding changes which move the text.
    def message_offset():
        return body.evaluate("""el => el.querySelector('.msg').getBoundingClientRect().top
            - el.getBoundingClientRect().top""")

    reading = message_offset()

    def check_reading():
        # Wait for layout and the browser's own scroll adjustment.
        page.evaluate("""() => new Promise(resolve =>
            requestAnimationFrame(() => requestAnimationFrame(() => resolve(true))))""")
        position = body.evaluate("el=>el.scrollTop")
        offset = message_offset()
        assert abs(position - 140) <= 1 and abs(offset - reading) <= 1, (width, position, reading, offset)

    draft = ("行程暂定，等确认后更新。" if language == "zh" else "I'll confirm the date later. ") * 20
    editor.fill(draft)
    if keyboard_height:
        viewport(page, available, top)
        expect(dock).to_have_attribute("data-kbd", "true")
    page.wait_for_timeout(120)
    check_reading()
    visible(editor)
    visible(send)
    space = body.evaluate("el=>el.clientHeight")
    assert space >= 44, (width, language, space)
    if width >= 700:
        # A split workspace must wrap the counters before squeezing the project title.
        assert page.locator(".work-context-left").evaluate("""el =>
            el.clientWidth >= Math.min(280, el.parentElement.clientWidth) - 1"""), (width, language)
    capture("compose")
    if keyboard_height:
        # Foreground return with the keyboard still present and no resize.
        editor.evaluate("el => el.setSelectionRange(4, 4)")
        page.evaluate("window.dispatchEvent(new PageTransitionEvent('pagehide', {persisted:true}))")
        expect(dock).not_to_have_attribute("data-kbd", "true")
        check_reading()
        page.evaluate("window.dispatchEvent(new PageTransitionEvent('pageshow', {persisted:true}))")
        expect(dock).to_have_attribute("data-kbd", "true")
        check_reading()
        expect(editor).to_be_focused()
        expect(editor).to_have_value(draft)
        assert editor.evaluate("el => [el.selectionStart,el.selectionEnd]") == [4, 4]
        visible(editor)
        visible(send)
    # Stay in the active dialog while an input method is composing.
    editor.dispatch_event("keydown", {"key": "Escape", "isComposing": True})
    editor.dispatch_event("keydown", {"key": "Escape", "keyCode": 229})
    expect(editor).to_be_focused()
    expect(editor).to_have_value(draft)
    more.click()
    panel = dock.locator(".dock-tools-panel")
    expect(panel).to_be_visible()
    visible(panel)
    page.keyboard.press("Escape")
    expect(panel).to_be_hidden()
    expect(more).to_be_focused()
    if width < 640:
        first = dock.locator(".dock-back-btn")
        first.focus()
        page.keyboard.press("Shift+Tab")
        expect(send).to_be_focused()
        page.keyboard.press("Tab")
        expect(first).to_be_focused()
    if keyboard_height:
        viewport(page, height)
    editor.focus()
    editor.press("Control+k")
    expect(query).to_be_focused()
    for _ in range(9):
        query.press("ArrowDown")
    key = row.get_attribute("id")
    if keyboard_height:
        viewport(page, available, top)
    page.wait_for_timeout(130)
    expect(row).to_have_attribute("id", key)
    visible(row)
    assert row.evaluate("""el => {
        const parent=el.parentElement.getBoundingClientRect(), rect=el.getBoundingClientRect();
        return rect.top>=parent.top-1 && rect.bottom<=parent.bottom+1;
    }"""), width
    # An empty search field must show the complete command hint on narrow screens.
    assert query.evaluate("""el => {
        const font = getComputedStyle(el, '::placeholder');
        const ctx = document.createElement('canvas').getContext('2d');
        ctx.font = font.fontWeight + ' ' + font.fontSize + ' ' + font.fontFamily;
        const style = getComputedStyle(el);
        return ctx.measureText(el.placeholder).width <=
            el.clientWidth - parseFloat(style.paddingLeft) - parseFloat(style.paddingRight);
    }"""), (width, language)
    capture("search")
    query.press("Escape")
    expect(query).to_be_hidden()
    expect(editor).to_be_focused()
    expect(editor).to_have_value(draft)
    if keyboard_height:
        expect(dock).to_have_attribute("data-kbd", "true")
    check_reading()
    # IME cancellation inside the selected task must not close it or Navi.
    editor.press("Control+k")
    expect(query).to_be_focused()
    query.fill("盘中异动播报去重")
    query.press("Enter")
    viewport(page, height)
    drawer = page.locator(".work-task-drawer")
    expect(drawer).to_be_visible()
    drawer.focus()
    drawer.dispatch_event("keydown", {"key":"Escape", "isComposing":True})
    expect(drawer).to_be_visible()
    page.keyboard.press("Escape")
    expect(drawer).to_be_hidden()
    if width < 700:
        expect(dock).to_have_attribute("data-state", "closed")
        page.locator(".perch-stage").first.click()
    expect(dock).to_have_attribute("data-state", "open")
    editor.press("Control+k")
    expect(query).to_be_focused()
    query.fill("京都")
    query.press("Enter")
    target = page.locator(".trip-head")
    expect(target).to_be_focused()
    expect(dock).to_have_attribute("data-state", "closed" if width < 700 else "open")
    expect(target).to_be_in_viewport()
    page.wait_for_function("""() => {
      const el=document.querySelector('.trip-head'), rect=el.getBoundingClientRect();
      return el.contains(document.elementFromPoint(rect.left+rect.width/2,rect.top+rect.height/2));
    }""")
    assert not errors, errors
    print(width, "PASS reading position, caret, IME, menu, Tab, search geometry and navigation",
          language, f"reading space {space}px", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--webkit", action="store_true", help="Run with Playwright WebKit instead of Chrome")
    args = parser.parse_args()
    cases = [(390, 844, "zh", 388), (430, 860, "en", 380),
             (844, 390, "zh", 180), (844, 390, "en", 180),
             (1120, 860, "en", 460), (1440, 900, "zh", None)]
    clean = {k: os.environ[k] for k in ("HOME", "PATH", "TMPDIR", "LANG") if k in os.environ}
    with patch.dict(os.environ, dict(clean, ORBIT_HEARTBEAT_SEC="0"), clear=True):
        origin, process, tmp = _start_ephemeral_orbit()
    try:
        with sync_playwright() as pw, closing(pw.webkit.launch() if args.webkit else _launch_browser(pw)) as browser:
            for index, (w, h, language, keyboard) in enumerate(cases):
                with closing(browser.new_context(viewport={"width": w, "height": h}, locale=language,
                            has_touch=bool(keyboard), is_mobile=w < 1000, reduced_motion="reduce",
                            service_workers="block")) as ctx:
                    verify(ctx, origin, w, h, language, keyboard, Path(tmp.name) / "orbit.db", index == 0)
    finally:
        _stop_ephemeral_orbit(process, tmp)


if __name__ == "__main__":
    main()
