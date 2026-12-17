"""Chrome checks on disposable workspaces. Optional --baseline accepts a prior web/dist."""
import argparse
from contextlib import closing
import os
from pathlib import Path
import tempfile

from playwright.sync_api import expect, sync_playwright

from verify_work_access import account
from verify_workspace_sync import ROOT, server

VIEWS = ((1440, 900), (390, 844), (1120, 860), (430, 860))
STYLES = (("zh", "light"), ("en", "dark"), ("zh", "dark"), ("en", "light"))


def verify(ctx, base, uid, size, style, dock, baseline=False):
    width, _ = size
    mobile = width < 500
    locale, theme = style
    zh = locale == "zh"
    label = f"{width}-{locale}-{theme}" + ("-dock" if dock else "")
    api, first = account(ctx, base, f"switch{uid}")
    api("me/preferences", {"locale": locale, "theme": theme,
                            "skin": "companion" if zh or dock else "minimal"}, "PATCH")
    names = (("加研创新项目", "加研0-1创新", "产学合作项目") if zh else
             ("Innovation road map", "Innovation 0-1", "University research"))

    api(f"projects/{first}", {"name": names[0]}, "PATCH")
    ids = [first] + [api("projects", {"name": name, "domain": "work"})["id"] for name in names[1:]]
    tasks = []
    for num, pid in enumerate(ids):
        milestone = api(f"projects/{pid}/milestones", {
            "title": ("合作立项", "原型评审", "联合立项")[num] if zh else f"Delivery {num + 1}",
            "target_date": f"2030-01-{12 + num}",
        })["id"]
        tasks.append(api("tasks", {
            "title": ("核对立项清单", "整理首轮访谈", "准备合作方案")[num] if zh else f"Research {num + 1}",
            "project_id": pid, "milestone_id": milestone,
        })["id"])
    ctx.route("**/*", lambda r: r.continue_() if r.request.url.startswith(base + "/") else r.abort())
    page = ctx.new_page()
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.set_default_timeout(5500)
    page.goto(base + "/#work")
    heading = page.locator(".work-context-left h2")
    bar = page.locator(".work-switcher")
    expect(heading).to_have_text(names[0])
    if dock:
        page.locator(".perch-stage:visible").first.click()
        expect(page.locator('.copilot-shell[data-state="open"] .chat-welcome')).to_be_visible()

    def capture(step):
        if not baseline and (folder := os.environ.get("ORBIT_ACCEPTANCE_DIR")):
            path = Path(folder) / f"switch-{label}-{step}.png"
            path.parent.mkdir(parents=True, exist_ok=True)
            page.screenshot(path=str(path), animations="disabled")

    def press(button):
        button.tap() if mobile else button.click()

    def geometry():
        # The underline travels through the other buttons during the 180 ms transition.
        page.evaluate("""async () => {
            await document.fonts.ready;
            await Promise.all(document.getAnimations().filter(a=>a.effect.getTiming().iterations===1)
                .map(a=>a.finished.catch(()=>{})));
        }""")
        assert page.evaluate("""() => ['.main-scroll','.work-view','.work-projects','.work-switcher']
          .every(selector=>{const el=document.querySelector(selector);return el.scrollWidth <= el.clientWidth+1})""")
        positions = []
        for name in names:
            item = bar.get_by_role("button", name=name, exact=True)
            box = item.bounding_box()
            assert box and box["width"] >= 44 and box["height"] >= 44 and box["x"] >= 0, (name, box)
            assert box["x"] + box["width"] <= width + 1
            assert item.evaluate("el=>el.scrollWidth <= el.clientWidth+1")
            positions.append((round(box["x"]), round(box["y"]), round(box["width"])))
        labels = bar.locator(".work-project-tab:visible span:visible").all_inner_texts()
        assert len(set(labels)) == 3, labels
        return positions

    slots = None if baseline else geometry()
    page.evaluate("() => {window.clicks=0;document.addEventListener('click',e=>{if(e.isTrusted)window.clicks++},true)}")
    opened = 0
    for i in (2, 1, 0, 1, 2, 0):
        direct = bar.get_by_role("button", name=names[i], exact=True)
        if not direct.count() and baseline:
            press(bar.locator(".entity-more:visible,.entity-compact-trigger:visible"))
            press(page.locator(".entity-result").filter(has_text=names[i]))
            opened += 1
        else:
            press(direct)
        expect(heading).to_have_text(names[i])
        if not baseline:
            actual = geometry()
            assert actual == slots, (slots, actual)
    clicks = page.evaluate("window.clicks")
    print("before" if baseline else "after", label, "6 switches", clicks, "clicks", opened, "dialogs", flush=True)
    if baseline:
        return
    assert clicks == 6 and not opened
    capture("tabs")
    if dock:
        page.locator(".dock-hd .icon-btn:visible").last.click()
        expect(page.locator('.copilot-shell[data-state="open"]')).to_have_count(0)

    def select(i):
        press(bar.get_by_role("button", name=names[i], exact=True))
        expect(heading).to_have_text(names[i])

    def view(name):
        press(page.locator(".cabin-section-nav").get_by_role("tab", name=name, exact=True))

    search = page.locator(".work-search input")
    quick = page.locator(".proj-quick-add input")
    view("时间线" if zh else "Timeline")
    press(page.locator(".milestone-filter").first)
    quick.fill("Draft A")
    search.fill("立项" if zh else "Research")
    select(1)
    expect(search).to_have_value("")
    expect(quick).to_have_value("")
    expect(page.locator(".kanban")).to_be_visible()
    view("列表" if zh else "List")
    select(0)
    expect(search).to_have_value("立项" if zh else "Research")
    expect(quick).to_have_value("Draft A")
    expect(page.locator(".work-timeline-view")).to_be_visible()
    expect(page.locator(".milestone-filter[aria-pressed=true]")).to_have_count(1)
    select(1)
    page.reload()
    expect(heading).to_have_text(names[1])
    expect(page.locator(".work-list-view")).to_be_visible()
    press(bar.locator(".work-all-projects"))
    expect(page.locator(".work-overview-group")).to_have_count(3)
    capture("overview")
    row = page.locator(f'.work-overview-row[data-task-id="{tasks[2]}"]')
    with page.expect_response("**/api/tasks/" + str(tasks[2])) as response:
        press(row.locator(".link"))
    assert response.value.ok and response.value.request.post_data_json["expected_project_id"] == ids[2]
    expect(row.locator('[data-status="in_progress"]')).to_be_visible()
    saved = {task["id"]: task["status"] for task in api("state", method="GET")["tasks"]}
    assert [saved[i] for i in tasks] == ["backlog", "backlog", "in_progress"]
    view("时间线" if zh else "Timeline")
    expect(page.locator(".work-overview-ms")).to_have_count(4)
    capture("timeline")
    press(page.locator(".work-overview-group header .link").nth(1))
    expect(heading).to_have_text(names[1])
    expect(page.locator(".work-list-view")).to_be_visible()
    bar.get_by_role("button", name=names[1], exact=True).press("ArrowRight")
    expect(heading).to_have_text(names[2])
    expect(bar.get_by_role("button", name=names[2], exact=True)).to_be_focused()

    extra = "第四个项目" if zh else "Fourth project"
    api("projects", {"name": extra, "domain": "work"})
    page.reload()
    expect(heading).to_have_text(names[2])
    geometry()
    press(bar.locator(".entity-more"))
    picker = page.locator(".entity-dialog")
    picker.get_by_role("searchbox").fill(extra)
    press(picker.locator(".entity-result").filter(has_text=extra))
    expect(heading).to_have_text(extra)
    geometry()
    assert not errors, errors


def run(browser, dist, baseline=False, quick=False):
    checks = [(size, style, False) for size in VIEWS for style in STYLES]
    checks += [(VIEWS[0], STYLES[0], True), (VIEWS[2], STYLES[2], True)]
    if baseline or quick:
        checks = [checks[i] for i in (0, 4, 16)]
    for start in range(0, len(checks), len(STYLES)):
        with tempfile.TemporaryDirectory(prefix="orbit-switch-") as tmp, server(dist, Path(tmp)) as base:
            for i, (size, style, dock) in enumerate(checks[start:start + len(STYLES)]):
                width, height = size
                with closing(browser.new_context(viewport={"width": width, "height": height}, is_mobile=width < 500,
                                                 has_touch=width < 500, reduced_motion="no-preference" if dock else "reduce",
                                                 service_workers="block")) as ctx:
                    verify(ctx, base, i, size, style, dock, baseline)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--dist", type=Path, default=ROOT / "web/dist")
    parser.add_argument("--baseline", type=Path)
    parser.add_argument("--quick", action="store_true")
    args = parser.parse_args()
    with sync_playwright() as pw, closing(pw.chromium.launch(channel="chrome", headless=True)) as chrome:
        if args.baseline:
            run(chrome, args.baseline, baseline=True)
        run(chrome, args.dist, quick=args.quick)
