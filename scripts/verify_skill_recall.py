"""Withdraw a guide while another user is reading it in native Chrome.

Run .venv/bin/python scripts/verify_skill_recall.py with an existing web/dist.
ORBIT_ACCEPTANCE_DIST selects another build. ORBIT_ACCEPTANCE_DIR keeps screenshots.
"""
from contextlib import closing
import os
from pathlib import Path
import tempfile
import time
from urllib.parse import parse_qs, urlsplit

from playwright.sync_api import expect, sync_playwright

from verify_history_sync import register
from verify_work_actions import STYLES, capture, visible_controls
from verify_workspace_sync import ROOT, server


def session(chrome, width, lang):
    mobile = width == 390
    return chrome.new_context(viewport={"width": width, "height": 844 if mobile else 900},
                              locale="zh-CN" if lang == "zh" else "en-US", is_mobile=mobile, has_touch=mobile,
                              service_workers="block", reduced_motion="reduce")


def press(control):
    if control.page.viewport_size["width"] == 390:
        control.tap()
    else:
        control.click()


def localized(dialog, zh, en):
    return zh if dialog.page.evaluate("document.documentElement.lang.startsWith('zh')") else en


def button(dialog, zh, en):
    return dialog.get_by_role("button", name=localized(dialog, zh, en), exact=True)


def snap(dialog, label, step):
    page = dialog.page
    expect(dialog).to_be_in_viewport(ratio=.98)
    assert dialog.evaluate("""el => document.documentElement.scrollWidth <= innerWidth + 1 &&
        el.scrollWidth <= el.clientWidth + 1"""), (label, step)
    visible_controls(dialog.locator("button:visible"))
    capture(page, label, step)


def search(dialog, query, expected):
    dialog.get_by_role("searchbox").fill(query)
    with dialog.page.expect_response(lambda r: urlsplit(r.url).path == "/api/shared-skills"
                                     and parse_qs(urlsplit(r.url).query).get("q") == [query]) as reply:
        press(dialog.locator(".shared-skill-search button[type=submit]"))
    assert reply.value.ok
    assert [item["title"] for item in reply.value.json()["skills"]] == expected
    results = dialog.locator(".shared-skill-result")
    expect(results).to_have_count(len(expected))
    if expected:
        expect(results).to_have_text(expected)
    else:
        expect(dialog).to_contain_text(localized(dialog, "没有符合条件的共享技能。", "No shared skills match."))


def delay_copy(dialog, availability):
    # Hold the real positive response to the copy request, leaving later checks untouched.
    dialog.page.evaluate("""url => {
        const nativeFetch = window.fetch.bind(window);
        let received;
        window.initialReply = new Promise(resolve => { received = resolve; });
        window.fetch = async (...args) => {
            const response = await nativeFetch(...args);
            if (response.url !== url) return response;
            window.fetch = nativeFetch;
            received(response.clone().json());
            return new Promise(resolve => { window.releaseCopy = () => resolve(response); });
        };
    }""", availability)
    with dialog.page.expect_response(availability) as initial:
        press(button(dialog, "复制参考内容", "Copy reference"))
    assert initial.value.ok and dialog.page.evaluate("window.initialReply") == {"available": True}
    expect(dialog).to_have_attribute("aria-busy", "true")


def exercise(author, reader, origin, width, lang, theme, skin):
    label = f"recall-{width}-{lang}-{theme}-{skin}"
    other = "en" if lang == "zh" else "zh"
    author_theme = "dark" if theme == "light" else "light"
    library = origin + "/api/shared-skills"
    errors, writes, failures, checks = [], [], [], []

    def local(route):
        req = route.request
        if not req.url.startswith(origin + "/"):
            errors.append("external request")
            return route.abort()
        if req.url.startswith(library) and req.method != "GET":
            writes.append((req.method, req.url))
        if req.url.startswith(library) and req.url.endswith("/availability"):
            checks.append(req.url)
        route.continue_()

    def open_library(ctx, style):
        page = ctx.new_page()
        page.set_default_timeout(8000)
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        page.on("response", lambda r: failures.append((r.status, r.request.method, r.url)) if r.status >= 400 else None)
        page.goto(origin + "/#triage")
        press(page.locator(".perch-stage:visible").first)
        press(page.locator(".shared-skill-entry"))
        panel = page.locator(".shared-skill-dialog")
        expect(panel.get_by_role("searchbox")).to_be_visible()
        assert page.evaluate("document.documentElement.dataset.skin") == skin
        assert page.evaluate("document.documentElement.lang").startswith(lang if ctx is reader else other)
        assert page.evaluate("document.documentElement.classList.contains('dark')") == (style == "dark")
        return panel

    for ctx, user, locale, style in ((author, "author", other, author_theme), (reader, "reader", lang, theme)):
        api = register(ctx, origin, user, locale)
        api("me/preferences", "PATCH", theme=style, skin=skin)
        ctx.route("**/*", local)
    # Exercise the actual copy handler without touching the operator's clipboard.
    reader.add_init_script("""window.writes = [];
        Object.defineProperty(navigator, "clipboard", {value: {
            writeText: async text => {window.writes.push(text)}
        }})""")
    owner = open_library(author, author_theme)
    detail = open_library(reader, theme)
    title = "Orchid 展会交接指南" if other == "zh" else "Orchid handover guide"
    body = ("按 Maple 清单核对展位编号，再确认备用入口。" if other == "zh"
            else "Use the Maple checklist to verify the stand number and confirm the alternate entrance.")
    preview = library + "/preview"
    editor = owner.locator(".shared-skill-editor")

    def draft(text):
        if not owner.is_visible():
            press(owner.page.locator(".shared-skill-entry"))
        press(button(owner, "撰写技能", "Write a skill"))
        editor.locator("input").fill(title)
        editor.locator("textarea").fill(text)
        with owner.page.expect_response(preview) as response:
            press(editor.locator("button[type=submit]"))
        assert response.value.ok
        expect(owner.locator(".shared-skill-content p")).to_have_text(text)
        return preview + "/" + response.value.json()["id"]

    # Going back from review and cancelling the edit must never publish.
    old = draft("Private draft")
    with owner.page.expect_response(old) as discarded:
        press(button(owner, "继续编辑", "Continue editing"))
    assert discarded.value.ok
    expect(editor.locator("textarea")).to_have_value("Private draft")
    editor.locator("textarea").fill("Cancelled revision")
    snap(owner, label, "author-edit")
    press(button(owner, "取消", "Cancel"))
    expect(editor).to_have_count(0)
    search(detail, "Orchid", [])

    cancelled = draft("Another private draft")
    with owner.page.expect_response(cancelled) as closed:
        owner.page.keyboard.press("Escape")
    assert closed.value.ok
    expect(owner).to_have_count(0)
    search(detail, "Orchid", [])
    discarded_writes = [("POST", preview), ("DELETE", old), ("POST", preview), ("DELETE", cancelled)]
    assert writes == discarded_writes, writes
    approved_id = draft(body).rsplit("/", 1)[1]
    search(detail, "Orchid", [])
    # Lose only the acknowledgment, after the server actually accepted it.
    # The UI must verify the same id without resubmitting the publication.
    if theme == "dark":
        owner.page.evaluate("""url => {
            const nativeFetch = window.fetch.bind(window);
            window.fetch = async (...args) => {
                const response = await nativeFetch(...args);
                if (response.url === url && args[1]?.method === "POST" && response.status === 201) {
                    window.fetch = nativeFetch;
                    window.lostPublication = true;
                    throw new TypeError("Publication response dropped");
                }
                return response;
            };
        }""", library)
    with owner.page.expect_response(lambda r: r.url == library and r.request.method == "POST") as published:
        press(button(owner, "确认发布", "Confirm publication"))
    assert published.value.status == 201
    expect(owner).to_contain_text(localized(owner, "已发布到共享技能库。", "Published to the shared library."))
    if theme == "dark":
        assert owner.page.evaluate("window.lostPublication") is True
    url = library + "/" + approved_id

    # Keep two tabs idle on the detail and list. Try copying just before and just after withdrawal.
    listing = open_library(reader, theme)
    race = open_library(reader, theme)
    delayed = open_library(reader, theme)
    availability = url + "/availability"
    for dialog in (listing, delayed, race, detail):
        search(dialog, "Orchid", [title])
        if dialog is listing:
            continue
        press(dialog.locator(".shared-skill-result"))
        expect(dialog.locator(".shared-skill-content p")).to_have_text(body)
        expect(button(dialog, "撤销发布", "Withdraw publication")).to_have_count(0)
    copy = button(detail, "复制参考内容", "Copy reference")
    press(copy)
    expect(detail).to_contain_text("已复制参考内容。" if lang == "zh" else "Reference copied.")
    copied = [title + "\n\n" + body]
    assert detail.page.evaluate("window.writes") == copied
    snap(detail, label, "reader-open")
    press(button(owner, "撤销发布", "Withdraw publication"))
    snap(owner, label, "author-confirm")
    expect(race.locator(".shared-skill-content")).to_be_visible()
    delay_copy(delayed, availability)
    checks.clear()
    with delayed.page.expect_response(availability) as refresh:
        with owner.page.expect_response(lambda r: r.url == url and r.request.method == "DELETE") as revoked:
            press(button(owner, "确认撤销发布", "Confirm withdrawal"))
        assert revoked.value.ok
        start = time.monotonic()
        # Invoke the control only if still mounted, before a delayed sync can hide it.
        attempted = race.evaluate("""(dialog, label) => {
            const copy = [...dialog.querySelectorAll('button')].find(b => b.textContent.trim() === label);
            if (copy && !copy.disabled) { copy.click(); return true; }
            return false;
        }""", "复制参考内容" if lang == "zh" else "Copy reference")
    assert refresh.value.json() == {"available": False}
    assert reader.request.get(url).status == 404
    expect(owner).to_contain_text("已撤销发布。" if other == "zh" else "Publication withdrawn.")
    try:
        # Let the browser process its newer negative check before the older positive one.
        expect(delayed.locator(".shared-skill-content")).to_have_count(0)
        delayed.page.evaluate("window.releaseCopy()")
        expect(delayed).to_have_attribute("aria-busy", "false")
        for dialog in (detail, listing, race, delayed):
            expect(dialog.locator(".shared-skill-content,.shared-skill-result")).to_have_count(0, timeout=12000)
            expect(dialog.get_by_role("searchbox")).to_have_value("Orchid")
            expect(dialog).not_to_contain_text(title)
            expect(dialog).not_to_contain_text(body)
            expect(button(dialog, "复制参考内容", "Copy reference")).to_have_count(0)
            assert dialog.page.evaluate("performance.getEntriesByType('navigation')[0].type") == "navigate"
        elapsed = time.monotonic() - start
        assert availability in checks
        assert detail.page.evaluate("window.writes") == copied
        assert race.page.evaluate("window.writes") == [], "Copied a withdrawn guide"
        assert delayed.page.evaluate("window.writes") == [], "A stale reply copied a withdrawn guide"
        snap(delayed, label, "reader-delayed")
        snap(detail, label, "reader-recalled")
        snap(listing, label, "reader-list")
        search(listing, "Orchid", [])
        search(listing, "Maple", [])
        snap(listing, label, "reader-search")
        assert writes == discarded_writes + [("POST", preview), ("POST", library), ("DELETE", url)], writes
        assert all(f == (404, "GET", url) for f in failures) and not errors, (failures, errors)
    except Exception:
        for name, panel in (("detail", detail), ("listing", listing), ("copy", race), ("delayed", delayed)):
            capture(panel.page, label, name + "-failure")
        raise
    print(f"{label} private edit, one publication, recalled in {elapsed:.2f}s, "
          f"copy attempted={attempted}, delayed reply blocked, no stale copies or search results", flush=True)


if __name__ == "__main__":
    dist = Path(os.getenv("ORBIT_ACCEPTANCE_DIST", ROOT / "web/dist"))
    with sync_playwright() as pw, closing(pw.chromium.launch(channel="chrome", args=[
        "--disable-background-networking", "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1",
    ])) as browser:
        for language, theme, skin in STYLES:
            for width in (390, 1440):
                with tempfile.TemporaryDirectory() as tmp, server(dist, Path(tmp)) as base, closing(
                    session(browser, 1440 if width == 390 else 390, "en" if language == "zh" else "zh")
                ) as author, closing(session(browser, width, language)) as reader:
                    exercise(author, reader, base, width, language, theme, skin)
