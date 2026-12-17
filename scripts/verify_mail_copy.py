"""Verify local pasted mail, removal and copy handoff in two isolated Chrome tabs.

Run with web/dist or ORBIT_ACCEPTANCE_DIST. Set ORBIT_ACCEPTANCE_DIR for screenshots.
"""
from contextlib import closing
import os
from pathlib import Path
import tempfile
from urllib.parse import urlsplit

from playwright.sync_api import expect, sync_playwright

from verify_history_sync import register
from verify_mail_inbox import inbox
from verify_work_actions import capture
from verify_workspace_sync import ROOT, server


def exercise(ctx, origin, width, language):
    zh, mobile = language == "zh", width < 500
    label = f"mail-copy-{width}-{language}"
    api = register(ctx, origin, "mailcopy", language)
    api("me/preferences", "PATCH", skin="minimal" if mobile else "companion", theme="light" if mobile else "dark")
    uid = api("me")["user"]["id"]
    base = f"orbit.chat.draft.{uid}.router"
    today = "保留今天的聊天草稿" if zh else "Keep today's chat draft"
    original = "旅客：林晓\n9C1234 · 15:40 → 17:10" if zh else "Passenger: Lee\nQA-812 · 15:40 → 17:10"
    amended = original.replace("17:10", "18:25")
    task = "待办任务" if zh else "Task"
    errors = []

    def local(route):
        req = route.request
        path = urlsplit(req.url).path
        if not req.url.startswith(origin + "/"):
            errors.append("outbound request")
            return route.abort()
        if req.method != "GET" or path == "/api/google/mail":
            errors.append((req.method, path))
            return route.abort()
        route.continue_()

    def press(control):
        control.tap() if mobile else control.click()

    def tab():
        page = ctx.new_page()
        page.set_default_timeout(7000)
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        page.on("response", lambda r: errors.append((r.url, r.status)) if r.status >= 400 else None)
        page.add_init_script("""sessionStorage.setItem("orbit.focus_agents_tab", "time");
            sessionStorage.setItem("orbit.google.open", "1");
            sessionStorage.setItem("orbit.google.kind", "paste");""")
        page.goto(origin + "/#agents")
        expect(page.locator(".og-pane .og-mail-review textarea")).to_be_editable()
        return page

    def save(review):
        button = review.get_by_role("button", name="确认并暂存" if zh else "Confirm and save", exact=True)
        expect(button).to_be_enabled()
        expect(review.locator(".og-mail-action")).to_contain_text("仅存文字" if zh else "Text only")
        press(button)
        expect(review.get_by_role("status")).to_be_visible()
        expect(review.locator("button[data-open-mail]")).to_be_enabled()

    def paste(page):
        panel = page.locator(".og-pane .og-mail-review")
        panel.locator("textarea").fill(original)
        save(panel)
        row, = inbox(page)
        assert row["text"] == original and row["mail"]["source"] == "paste" and not row["mail"]["edited"]
        assert not row.get("tripId") and not row["mail"].get("flight")
        return row

    def quick(page):
        press(page.locator(".pwa-card").get_by_role("button", name="快捷导入" if zh else "Quick Import", exact=True))
        editor = page.locator(".input-capture > textarea")
        expect(editor).to_be_editable()
        press(page.locator(".private-inbox summary"))
        return editor

    def items(page):
        return page.locator('.private-inbox-item[data-mail="paste"]')

    def open_original(page):
        row = items(page)
        expect(row).to_have_count(1)
        expect(row).to_contain_text("17:10")
        press(row.get_by_role("button", name="继续整理" if zh else "Review", exact=True))
        panel = page.locator(".mail-inbox-review")
        expect(panel.locator(".mail-inbox-text")).to_have_text(original)
        return panel

    def check_chat(page, copies):
        saved = page.evaluate("""key => Object.fromEntries(Object.keys(localStorage)
            .filter(k => k === key || (k.startsWith(key + '.capture.') && !k.endsWith('~input')))
            .map(k => [k, JSON.parse(localStorage.getItem(k)).text]))""", base)
        assert saved.pop(base) == today and list(saved.values()) == copies, saved

    ctx.route("**/*", local)
    first = tab()
    removed = paste(first)
    quick(first).fill(today)
    other = tab()
    other_text = quick(other)
    expect(other_text).to_have_value(today)
    panel = open_original(first)
    press(items(other).get_by_role("button", name="移除草稿" if zh else "Delete draft", exact=True))
    expect(items(other)).to_have_count(0)
    expect(panel.get_by_role("alert")).to_have_text("这份草稿已移除，请返回收件箱。" if zh else
                                                    "This draft is no longer available. Return to your inbox.")
    expect(panel.locator(".mail-inbox-text, .mail-other, .og-mail-review")).to_have_count(0)
    expect(panel).not_to_contain_text("17:10")
    assert not inbox(first)
    check_chat(first, [])
    capture(first, label, "removed")

    # Restoring identical text must not bring the old tab's deleted record back to life.
    other.reload()
    restored = paste(other)
    assert restored["id"] != removed["id"]
    other_text = quick(other)
    expect(other_text).to_have_value(today)
    expect(panel.get_by_role("alert")).to_be_visible()
    expect(panel.locator(".mail-inbox-text")).to_have_count(0)
    press(panel.locator(".today-text-link"))
    expect(first.locator(".input-capture > textarea")).to_have_value(today)
    panel = open_original(first)
    press(panel.locator(":scope > .btn"))
    copy = panel.locator(".og-mail-review")
    expect(copy.locator("textarea")).to_have_value(original)
    expect(copy.locator(".og-mail-action button")).to_be_enabled()
    copy.locator("textarea").fill(amended)
    assert inbox(first) == [restored]
    press(copy.locator(".mail-source summary"))
    expect(copy.locator(".mail-source > div")).to_have_text(original)
    capture(first, label, "compare")
    save(copy)
    expect(items(other)).to_have_count(2)
    rows = inbox(first)
    assert len(rows) == 2 and restored in rows
    edited, = [row for row in rows if row["id"] != restored["id"]]
    assert edited["text"] == amended and edited["mail"]["edited"] and edited["mail"]["source"] == "paste"
    check_chat(first, [])
    press(copy.locator("button[data-open-mail]"))
    expect(panel.locator(".mail-inbox-text")).to_have_text(amended)
    expect(panel.locator(".mail-summary")).to_contain_text("已编辑" if zh else "Edited")

    # Choosing a purpose opens another local editor. Do not press the submission button.
    press(panel.locator(".mail-other summary"))
    choices = panel.locator(".mail-other")
    expect(choices.get_by_role("button", name="自动识别" if zh else "Auto detect")).to_have_count(0)
    capture(first, label, "choices")
    press(choices.get_by_role("button", name=task, exact=True))
    editor = first.locator(".input-capture")
    expect(editor.locator("textarea")).to_have_value(amended)
    expect(editor.locator(".input-route .select-label")).to_have_text(task)
    expect(editor.get_by_role("button", name="加入私人待办" if zh else "Add private task", exact=True)).to_be_enabled()
    expect(editor.get_by_role("status")).to_have_text("已自动暂存到本机" if zh else "Autosaved on device")
    expect(other_text).to_have_value(today)
    check_chat(first, [amended])
    capture(first, label, "task-review")
    editor.locator("textarea").fill(amended + "!")
    expect(other_text).to_have_value(today)
    check_chat(first, [amended + "!"])
    assert inbox(first) == rows
    assert not errors, errors
    print(label, "cross-tab removal, new ID, reviewed copy, separate unsent task and original chat OK", flush=True)


if __name__ == "__main__":
    dist = Path(os.getenv("ORBIT_ACCEPTANCE_DIST", ROOT / "web/dist"))
    with sync_playwright() as pw, closing(pw.chromium.launch(
        channel="chrome", args=["--disable-background-networking",
                                "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1"],
    )) as browser:
        for width, height, lang in ((390, 844, "zh"), (1440, 900, "en")):
            with tempfile.TemporaryDirectory() as tmp, server(dist, Path(tmp)) as origin, closing(
                browser.new_context(viewport={"width": width, "height": height},
                                    is_mobile=width < 500, has_touch=width < 500,
                                    locale="zh-CN" if lang == "zh" else "en-US", timezone_id="Asia/Shanghai",
                                    reduced_motion="reduce", service_workers="block")
            ) as context:
                exercise(context, origin, width, lang)
