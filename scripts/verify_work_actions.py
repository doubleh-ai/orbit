"""Check project controls in disposable Orbit instances. No invites or links are sent.

After building web/dist, run .venv/bin/python scripts/verify_work_actions.py.
Set ORBIT_ACCEPTANCE_DIR to save screenshots.
"""

import os
import secrets
import sqlite3
import sys
from contextlib import closing
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlsplit

from playwright.sync_api import expect, sync_playwright

from ui_viewport_gate import _start_ephemeral_orbit, _stop_ephemeral_orbit

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from server import seed

PROJECTS = {
    "zh": "上海东京伦敦跨时区协作发布验收和年度产品交接计划第二阶段复盘",
    "en": "InternationalCollaborationReleaseAcceptanceAndAnnualHandover",
}
VIEWS = ((390, 844), (430, 860), (1120, 860), (1440, 900))
STYLES = (
    ("zh", "light", "companion"), ("en", "dark", "companion"),
    ("zh", "dark", "minimal"), ("en", "light", "minimal"),
)


def capture(page, label, step):
    if folder := os.environ.get("ORBIT_ACCEPTANCE_DIR"):
        path = Path(folder) / label / f"{step}.png"
        path.parent.mkdir(parents=True, exist_ok=True)
        page.screenshot(path=str(path), animations="disabled")


def fixture(browser, origin, database):
    ctx = browser.new_context()
    try:
        result = ctx.request.post(origin + "/api/auth/register", data={
            "username": "workcheck", "password": secrets.token_urlsafe(24), "locale": "zh",
        })
        assert result.ok, result.status
        uid = result.json()["user"]["id"]
        with closing(sqlite3.connect(database.as_uri() + "?mode=rw", uri=True)) as db, db:
            team = [(seed.new_user(db, f"peer{i}", f"Peer {i}", None), "editor") for i in range(6)]
            seed.add_project(db, uid, "other", "备选项目", "Alternative", "", "", "")
            pid = seed.add_project(db, uid, "release", PROJECTS["zh"], PROJECTS["en"], "", "", "", members=team)
            seed.add_task(db, pid, "测试验收", "Release verification", "in_progress", who="workcheck")
            tid = seed.add_task(db, pid, "归档测试资料", "Archive test notes", "done", who="workcheck")
            db.execute("UPDATE tasks SET project_id=NULL WHERE id=?", (tid,))
        return ctx.storage_state(), result.json()["csrf"], pid
    finally:
        ctx.close()


def visible_controls(buttons):
    """The project name can ellipsize. Action labels and their targets must fit."""
    problems = buttons.evaluate_all("""els => {
        const issues = [];
        for (const el of els) {
            const r = el.getBoundingClientRect();
            const label = el.innerText || el.title || el.getAttribute('aria-label') || el.className;
            if (r.left < -1 || r.top < -1 || r.right > innerWidth + 1 || r.bottom > innerHeight + 1 ||
                r.width < 25 || r.height < 25 || el.scrollHeight > el.clientHeight + 1 ||
                el.scrollWidth > el.clientWidth + 1) issues.push([label, r.toJSON(), el.scrollWidth, el.clientWidth]);
            for (const f of [0.15,0.5,0.85]) {
                const top = document.elementFromPoint(r.x + f*r.width, r.y + r.height/2);
                if (!el.contains(top)) issues.push([label,'blocked',top?.className]);
            }
        }
        return issues;
    }""")
    assert not problems, problems


def toolbar(page):
    bar = page.locator(".work-projects")
    expect(bar).to_be_visible()
    assert page.evaluate("""() => [document.documentElement, document.querySelector('.main-scroll'),
        document.querySelector('.work-projects'),document.querySelector('.work-context-bar')]
        .filter(Boolean).every(el=>el.scrollWidth <= el.clientWidth + 1)"""), "Work view overflows"
    visible_controls(bar.locator("button:visible"))
    aggregate = bar.get_attribute("data-aggregate") == "true"
    labels = ".work-all-projects:visible .entity-pill-name,.work-unassigned:visible .entity-pill-name"
    if aggregate:
        expect(bar.locator(".work-report-btn")).to_be_visible()
        expect(bar.locator(".work-more-btn")).to_be_hidden()
    assert bar.locator(labels).evaluate_all("els=>els.every(e=>e.scrollWidth <= e.clientWidth + 1)"), "scope clipped"
    if page.viewport_size["width"] < 500:
        expect(bar.locator(".work-more-btn:visible, .entity-more:visible")).to_have_count(0 if aggregate else 1)
        expect(bar.locator(".work-project-tab:visible")).to_have_count(3)
        expect(bar.locator(".work-unassigned")).to_be_visible()
        assert bar.locator(".work-switcher").evaluate("""el => {
            const ys = [...el.querySelectorAll('button')].filter(e=>e.offsetWidth)
                .map(e=>e.getBoundingClientRect().top + e.offsetHeight / 2);
            return Math.max(...ys)-Math.min(...ys) <= 1;
        }"""), "scope controls are not aligned"
        if not aggregate:
            expect(bar.locator(".work-more-btn")).to_be_visible()
            expect(bar.locator(".work-act-2nd:visible")).to_have_count(0)


def select_project(page, title, *, aggregate=False):
    bar = page.locator(".work-projects")
    if bar.get_by_role("button", name=title, exact=True).is_visible():
        bar.get_by_role("button", name=title, exact=True).click()
    else:
        picker = bar.locator(".entity-compact-trigger:visible, .entity-more:visible")
        expect(picker).to_have_count(1)
        picker.click()
        dialog = page.locator(".entity-dialog")
        if aggregate:
            dialog.get_by_role("button", name=title, exact=True).click()
        else:
            dialog.get_by_role("searchbox").fill(title[:5])
            dialog.locator(".entity-result").filter(has_text=title).click()
        expect(dialog).to_be_hidden()
    expect(page.locator(".work-context-left h2")).to_have_text(title)
    toolbar(page)


def close_dialog(page, label, step, selector):
    dialog = page.get_by_role("dialog")
    expect(dialog.locator(selector)).to_be_visible()
    expect(dialog).to_be_in_viewport(ratio=0.98)
    assert dialog.evaluate("el => el.scrollWidth <= el.clientWidth + 1"), step
    visible_controls(dialog.locator(".modal-hd .icon-btn:visible"))
    capture(page, label, step)
    page.keyboard.press("Escape")
    expect(dialog).to_be_hidden()
    toolbar(page)


def report(page, label, button, *, project=None, unassigned=False):
    with page.expect_response("**/api/work/weekly-report") as result:
        button.click()
    response = result.value
    assert response.ok, response.status
    request = response.request.post_data_json
    assert request["project_id"] == project and request.get("unassigned_only", False) is unassigned, request
    stats = response.json()["stats"]
    # One starter task is active, the selected project has its own active
    # task, and only the unassigned scope has a completed task.
    active = 0 if unassigned else (1 if project else 2)
    done = 0 if project else 1
    assert (stats["done_count"], stats["active_count"]) == (done, active), stats
    metrics = page.locator(".modal .metric-strip .metric-val")
    expect(metrics.nth(0)).to_have_text(str(done))
    expect(metrics.nth(1)).to_have_text(str(active))
    doc = page.locator(".report-doc")
    zh = page.locator("html").get_attribute("lang") == "zh-CN"
    for included, title in ((done, "归档测试资料" if zh else "Archive test notes"),
                            (active, "测试验收" if zh else "Release verification")):
        if included:
            expect(doc).to_contain_text(title)
        else:
            expect(doc).not_to_contain_text(title)
    step = "report-unassigned" if unassigned else ("report" if project else "report-all")
    close_dialog(page, label, step, ".report-doc")


def exercise(page, label, locale, pid):
    zh = locale == "zh"
    bar = page.locator(".work-projects")
    toolbar(page)
    bar.locator(".work-new-proj-btn").click()
    close_dialog(page, label, "new", "input[name=name]")
    select_project(page, "无所属项目" if zh else "No project", aggregate=True)
    capture(page, label, "unassigned")
    report(page, label, bar.locator(".work-report-btn"), unassigned=True)
    select_project(page, "所有项目" if zh else "All projects", aggregate=True)
    expect(bar.locator(".work-invite-btn,.work-share-btn,.work-settings-btn")).to_have_count(0)
    capture(page, label, "all")
    report(page, label, bar.locator(".work-report-btn"))
    select_project(page, PROJECTS[locale])
    expect(bar.locator(".work-avatar-item")).to_have_count(4)
    expect(bar.locator(".work-avatar-more")).to_have_text("+3")
    capture(page, label, "project")
    bar.locator(".work-invite-btn").click()
    close_dialog(page, label, "invite", "input[name=username]")
    bar.locator(".work-share-btn").click()
    close_dialog(page, label, "share", ".share-controls")

    more = bar.locator(".work-more-btn")
    menu = bar.get_by_role("menu")
    if more.is_visible():
        more.click()
        expect(menu).to_be_visible()
        expect(menu.get_by_role("menuitem")).to_have_count(2)
        visible_controls(menu.get_by_role("menuitem"))
        capture(page, label, "menu")
        page.keyboard.press("Escape")
        expect(menu).to_be_hidden()
        expect(more).to_have_attribute("aria-expanded", "false")
    for step, name in (("report", "项目周报" if zh else "Weekly report"),
                       ("settings", "项目设置" if zh else "Project settings")):
        if more.is_visible():
            more.click()
            action = menu.get_by_role("menuitem", name=name, exact=True)
        else:
            action = bar.get_by_role("button", name=name, exact=True)
        if step == "report":
            report(page, label, action, project=pid)
        else:
            action.click()
            expect(page.get_by_role("dialog").locator("input[name=name]")).to_have_value(PROJECTS[locale])
            close_dialog(page, label, step, "input[name=name]")
        expect(menu).to_be_hidden()


def run(browser, origin, size, account, style):
    width, height = size
    locale, theme, skin = style
    label = f"{width}-{locale}-{theme}-{skin}"
    session, csrf, pid = account
    context = browser.new_context(
        storage_state=session, viewport={"width": width, "height": height}, is_mobile=width < 500,
        has_touch=width < 500, locale="zh-CN" if locale == "zh" else "en-US",
        reduced_motion="reduce", service_workers="block",
    )
    errors = []

    def local_only(route):
        request = route.request
        path = urlsplit(request.url).path
        if request.url.startswith(origin + "/") and (
            request.method == "GET" or (request.method == "POST" and path == "/api/work/weekly-report")
        ):
            route.continue_()
        else:
            errors.append(("unexpected request", request.method, path))
            route.abort()

    context.route("**/*", local_only)
    page = context.new_page()
    page.set_default_timeout(5000)
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    page.on("console", lambda msg: errors.append(msg.text) if msg.type == "error" else None)
    page.on("response", lambda r: errors.append((r.status, urlsplit(r.url).path)) if r.status >= 400 else None)
    try:
        saved = context.request.patch(origin + "/api/me/preferences", headers={"X-Orbit-CSRF": csrf},
                                      data={"locale": locale, "theme": theme, "skin": skin})
        assert saved.ok, saved.status
        page.goto(origin + "/#work")
        expect(page.locator(".work-projects")).to_be_visible()
        expect(page.locator("html")).to_have_attribute("data-skin", skin)
        assert page.evaluate("document.documentElement.classList.contains('dark')") == (theme == "dark")
        exercise(page, label, locale, pid)
        assert not errors, errors
        print(label, "OK", flush=True)
    except Exception:
        capture(page, label, "failed")
        print(label, "failed", errors, flush=True)
        raise
    finally:
        context.close()


def main():
    clean = {k: os.environ[k] for k in ("PATH", "LANG", "HOME", "TMPDIR") if k in os.environ}
    clean.update(PYTHONDONTWRITEBYTECODE="1", ORBIT_HEARTBEAT_SEC="0")
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel="chrome", headless=True)
        try:
            for size in VIEWS:
                with patch.dict(os.environ, clean, clear=True):
                    origin, process, directory = _start_ephemeral_orbit()
                try:
                    account = fixture(browser, origin, Path(directory.name) / "orbit.db")
                    for style in STYLES:
                        run(browser, origin, size, account, style)
                finally:
                    _stop_ephemeral_orbit(process, directory)
        finally:
            browser.close()


if __name__ == "__main__":
    main()
