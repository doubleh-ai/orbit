"""Exercise milestone changes in Chrome with two temporary local accounts."""
import argparse
import sqlite3
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

from playwright.sync_api import expect, sync_playwright

from verify_work_access import account
from verify_workspace_sync import ROOT, server


def verify(base, database, host, editor, width):
    mobile = width < 500
    owner, pid = account(host, base, f"msowner{width}")
    username = f"mseditor{width}"
    peer, _ = account(editor, base, username)
    peer("me/preferences", {"locale": "en" if mobile else "zh", "skin": "minimal" if mobile else "companion",
                            "theme": "dark" if mobile else "light"}, "PATCH")
    path = f"projects/{pid}"
    owner(path, {"name": "Alpha"}, "PATCH")
    owner(path + "/members", {"username": username, "role": "editor"})
    mid = owner(path + "/milestones", {"title": "原型交付", "description": "核对交互",
                                       "target_date": "2031-02-11"})["id"]
    # Simulate a bilingual seed row. The write API sets both translations for each field sent.
    with closing(sqlite3.connect(database)) as conn, conn:
        conn.execute("UPDATE project_milestones SET title_en=?,description_en=? WHERE id=?",
                     ("Prototype", "Review the interactions", mid))
    linked = owner("tasks", {"title": "Linked", "project_id": pid, "milestone_id": mid})["id"]
    owner("tasks", {"title": "Unrelated", "project_id": pid})

    def stored():
        state = owner("state", method="GET")
        project = next(p for p in state["projects"] if p["id"] == pid)
        task = next(t for t in state["tasks"] if t["id"] == linked)
        assert task["milestone_id"] == mid
        return next(m for m in project["milestones"] if m["id"] == mid)

    def press(node):
        node.tap() if mobile else node.click()

    page = editor.new_page()
    page.set_default_timeout(7000)
    writes, errors = [], []
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    page.on("request", lambda req: writes.append((req.method, req.post_data_json))
            if req.url.endswith(f"/milestones/{mid}") else None)
    page.goto(base + "/#work")
    heading = page.locator(".work-context-left h2")
    expect(heading).to_have_text("Alpha")
    name = "Prototype" if mobile else "原型交付"
    notes = "Review the interactions" if mobile else "核对交互"
    pill = page.locator(".milestone-pill").filter(has_text=name)
    select = pill.locator(".milestone-filter")
    edit = pill.locator(".milestone-edit")
    dialog = page.get_by_role("dialog")
    form = dialog.locator(".milestone-form")
    title = form.locator("[name=title]")
    desc = form.locator("[name=description]")
    date = form.locator("[name=target_date]")
    save = form.locator(".primary")
    expect(edit).to_have_attribute("title", "Edit milestone" if mobile else "编辑里程碑")
    expect(pill.locator(".lucide-trash-2")).to_have_count(0)
    if mobile:
        for control in (select, edit):
            box = control.bounding_box()
            assert box["width"] >= 44 and box["height"] >= 44
    press(select)
    expect(select).to_have_attribute("aria-pressed", "true")
    expect(page.locator(".task").filter(has_text="Linked")).to_be_visible()
    expect(page.locator(".task").filter(has_text="Unrelated")).to_have_count(0)
    if mobile:
        press(edit)
    else:
        edit.press("Enter")
    expect(title).to_have_value(name)
    expect(desc).to_have_value(notes)
    expect(date).to_have_value("2031-02-11")
    expect(save).to_be_disabled()
    assert dialog.evaluate("el => el.scrollWidth <= el.clientWidth + 1")
    date.fill("2031-03-21")
    press(save)
    expect(dialog).to_have_count(0)
    expect(select).to_have_attribute("aria-pressed", "true")
    assert writes == [("PATCH", {"target_date": "2031-03-21"})]
    ms = stored()
    assert ms["title"] == {"zh": "原型交付", "en": "Prototype"}
    assert ms["description"] == {"zh": "核对交互", "en": "Review the interactions"}
    page.reload()
    press(page.locator(".cabin-section-nav").get_by_role("tab", name="Timeline" if mobile else "时间线"))
    timeline = page.locator(".work-timeline-band").filter(has_text="Linked")
    press(timeline.locator(".milestone-edit"))
    expect(date).to_have_value("2031-03-21")
    title.fill("  ")
    expect(save).to_be_disabled()
    title.fill("Release candidate")
    desc.fill("Check deliverables")
    press(form.locator(".milestone-remove"))
    expect(dialog.locator(".milestone-delete-name")).to_have_text(name)
    press(dialog.get_by_role("button", name="Cancel" if mobile else "取消", exact=True))
    expect(title).to_have_value("Release candidate")
    assert len(writes) == 1
    press(save)
    expect(dialog).to_have_count(0)
    expect(timeline).to_contain_text("Release candidate")
    expect(timeline).to_contain_text("Check deliverables")
    assert writes[-1] == ("PATCH", {"title": "Release candidate", "description": "Check deliverables"})
    press(timeline.locator(".milestone-edit"))
    desc.fill("")
    press(form.get_by_role("button", name="Clear target date" if mobile else "清除目标日期"))
    press(save)
    expect(dialog).to_have_count(0)
    assert writes[-1] == ("PATCH", {"description": "", "target_date": ""})
    page.reload()
    expect(timeline).to_contain_text("Release candidate")
    expect(timeline.locator(".work-timeline-desc")).to_have_count(0)
    assert not stored()["target_date"] and not any(stored()["description"].values())
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
    # Verify creation still works with just a title and test actual deletion only on a throwaway item.
    press(page.locator(".work-add-ms-btn"))
    expect(form.locator(".milestone-remove")).to_have_count(0)
    title.fill("Temporary milestone")
    press(save)
    disposable = page.locator(".milestone-pill").filter(has_text="Temporary milestone")
    press(disposable.locator(".milestone-edit"))
    press(form.locator(".milestone-remove"))
    press(dialog.locator(".danger"))
    expect(disposable).to_have_count(0)
    expect(dialog).to_have_count(0)
    assert stored()["title"]["en"] == "Release candidate"
    press(timeline.locator(".milestone-edit"))
    title.fill("Not saved")
    owner(path + "/members/" + username, method="DELETE")
    owner(path + "/members", {"username": username, "role": "viewer"})
    page.evaluate("window.dispatchEvent(new Event('online'))")
    expect(dialog).to_have_count(0)
    expect(timeline).to_contain_text("Release candidate")
    expect(page.locator(".milestone-edit, .work-add-ms-btn")).to_have_count(0)
    expect(page.locator(".milestone-filter").first).to_be_enabled()
    assert len(writes) == 3 and not errors, (writes, errors)
    print(width, "filter, edit, translations, clear, cancel delete, linked task, reload, role change passed", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--dist", type=Path, default=ROOT / "web/dist")
    args = parser.parse_args()
    with TemporaryDirectory(prefix="orbit-ms-edit-") as tmp, server(args.dist, Path(tmp)) as origin, \
            sync_playwright() as pw, closing(pw.chromium.launch(channel="chrome", headless=True)) as browser:
        for w, h in [(1440, 900), (390, 844)]:
            with closing(browser.new_context()) as host, closing(browser.new_context(
                viewport={"width": w, "height": h}, is_mobile=w < 500, has_touch=w < 500,
                service_workers="block", reduced_motion="reduce",
            )) as editor:
                editor.route("**/*", lambda route: route.continue_() if route.request.url.startswith(origin + "/")
                             else route.abort())
                verify(origin, Path(tmp) / "db/orbit.db", host, editor, w)
