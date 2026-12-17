"""Follow global search results on an isolated demo. No external network or user profile."""

import os
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from playwright.sync_api import expect, sync_playwright

from ui_viewport_gate import _launch_browser, _start_ephemeral_orbit, _stop_ephemeral_orbit


def verify(ctx, base, width, lang):
    auth = ctx.request.post(base + "/api/auth/demo").json()
    headers = {"X-Orbit-CSRF": auth["csrf"]}
    assert ctx.request.patch(base + "/api/me/preferences", headers=headers, data={
        "locale": lang, "theme": "light" if lang == "zh" else "dark",
        "skin": "minimal" if width in (1440, 430) else "companion",
    }).ok
    state = ctx.request.get(base + "/api/state").json()
    uid = state["user"]["id"]
    if not any("Shared title" == h["title"] for h in state["habits"]):
        for i in range(26):
            title = "Shared title" if i == 25 else f"Shared title {i:02}"
            assert ctx.request.post(base + "/api/habits", headers=headers, data={"title": title, "active": False}).ok
    page = ctx.new_page()
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.set_default_timeout(6000)
    page.route("**/*", lambda r: r.continue_() if r.request.url.startswith(base + "/") else r.abort())
    page.add_init_script(f"""for (const [key,value] of Object.entries({{
        'schedule.view':'month', 'connections.kind':'friends', 'connections.view':'orbit',
        'work.search':'missing-project', 'work.priorityFilter':'P0', 'life.tab':'habits'
    }})) localStorage.setItem('orbit.ui.{uid}.'+key,JSON.stringify(value));""")
    page.goto(base + "/#work", wait_until="domcontentloaded")
    expect(page.locator(".work-view")).to_be_visible(timeout=10000)
    search = page.locator(".cmd-btn")
    q = page.locator(".palette-in input")
    rows = page.locator(".palette-row")
    active = page.locator(".palette-row[data-active]")

    def capture(name):
        if folder := os.getenv("ORBIT_ACCEPTANCE_DIR"):
            path = Path(folder) / f"{width}-{lang}-{name}.png"
            path.parent.mkdir(exist_ok=True, parents=True)
            page.screenshot(path=path, animations="disabled")

    def find(text):
        search.click()
        expect(q).to_be_focused()
        q.fill(text)
        expect(active).to_be_visible()
        assert page.locator(".palette-list").evaluate("el => el.scrollWidth <= el.clientWidth+1")

    def choose(text, selector, focused=True):
        find(text)
        if width < 500:
            active.tap()
        else:
            q.press("Enter")
        expect(q).not_to_be_visible()
        item = page.locator(selector)
        if focused:
            expect(item).to_be_focused()
        expect(item).to_be_in_viewport()
        print(width, selector, "ok", flush=True)

    page.keyboard.press("Control+k")
    expect(q).to_be_focused()
    for _ in range(18):
        q.press("ArrowDown")
    assert active.evaluate("""el => {
        const r=el.getBoundingClientRect(), box=el.parentElement.getBoundingClientRect();
        return r.top>=box.top-1 && r.bottom<=box.bottom+1 &&
            document.activeElement.getAttribute('aria-activedescendant')===el.id;
    }""")
    q.fill("Shared title")
    expect(active.locator("strong")).to_have_text("Shared title")
    expect(rows).to_have_count(25)
    rows.last.click()
    expect(rows).to_have_count(26)
    expect(q).to_be_focused()
    q.fill("+ 19:20-17:10 test")
    expect(rows).to_have_count(0)
    q.press("ArrowDown")
    q.press("Enter")
    expect(q).to_be_visible()
    first = state["tasks"][0]
    q.fill(first["title"][lang])
    q.dispatch_event("keydown", {"key": "Enter", "isComposing": True})
    q.dispatch_event("keydown", {"key": "Escape", "isComposing": True})
    expect(q).to_be_focused()
    q.press("Tab")
    expect(page.locator(".palette-in button")).to_be_focused()
    page.keyboard.press("Tab")
    expect(q).to_be_focused()
    q.press("Enter")
    expect(page.locator(".work-task-drawer .td-crumb-id")).to_have_text(f"#{first['id']}")
    page.keyboard.press("Escape")
    expect(page.locator(".work-task-drawer")).not_to_be_visible()
    original, second = [p for p in state["projects"] if p["domain"] == "work"][:2]
    choose(original["name"][lang], ".work-context-bar h2")
    quick = page.locator(".proj-quick-add input")
    quick.fill("A in progress")
    choose(second["name"][lang], ".work-context-bar h2")
    expect(quick).to_have_value("")
    choose(original["name"][lang], ".work-context-bar h2")
    expect(quick).to_have_value("A in progress")
    # Switch projects while the response is in flight. A rejected request must
    # leave just the original draft, and returning while busy must not resend it.
    pending = []
    page.route("**/api/tasks", lambda route: pending.append(route), times=1)
    with page.expect_request("**/api/tasks"):
        quick.press("Enter")
    expect(quick).to_have_attribute("readonly", "")
    choose(second["name"][lang], ".work-context-bar h2")
    expect(quick).to_have_value("")
    choose(original["name"][lang], ".work-context-bar h2")
    expect(quick).to_have_attribute("readonly", "")
    assert len(pending) == 1 and pending[0].request.post_data_json["project_id"] == original["id"]
    pending[0].fulfill(status=403, json={"detail": "read only"})
    expect(quick).to_be_editable()
    expect(quick).to_have_value("A in progress")
    if width < 500:
        page.locator(".topbar-more-btn").click()
        page.locator('[data-action="signout"]').click()
    else:
        page.locator('.rail button[aria-label="退出登录"],.rail button[aria-label="Sign out"]').click()
    expect(page.locator(".session-actions .btn.danger")).to_be_visible()
    page.keyboard.press("Escape")
    expect(quick).to_have_value("A in progress")
    quick.fill("")
    choose(second["name"][lang], ".work-context-bar h2")
    expect(page.locator(".work-context-bar h2")).to_have_text(second["name"][lang])
    find("+ Draft")
    expect(active.locator("small")).to_have_text(second["name"][lang])
    q.press("Escape")
    if width > 500:
        expect(search).to_be_focused()

    # Exact destinations must work on a cold import, then repeatedly in the same cabin.
    page.evaluate("""() => {
        const orig=Storage.prototype.setItem;
        Storage.prototype.setItem=function(k,v){
          if(this===sessionStorage && k.startsWith('orbit.focus_')) throw new Error('Unavailable');
          return orig.call(this,k,v);
        };
    }""")
    life = next(p for p in state["projects"] if p["domain"] == "life")
    choose(life["name"][lang], f'[data-project-id="{life["id"]}"]')
    routine = next(r for r in state["tasks"] if r["project_id"] == life["id"])
    choose(routine["title"][lang], f'[data-routine-id="{routine["id"]}"]')
    choose("Shared title", ".life-habit-archived article:focus")
    expect(page.locator(".life-habit-archived article:focus h3")).to_have_text("Shared title")
    journal = state["journal_entries"][-1]
    choose(journal["title"], f'[data-journal-id="{journal["id"]}"]')
    doc = state["life_vault"][-1]
    choose(doc["title"][lang], f'[data-vault-id="{doc["id"]}"]')
    friend = state["connections"]["friends"][0]
    ext = state["connections"]["external_contacts"][-1]
    choose(ext["display_name"], f'[data-person-key="c-{ext["id"]}"]')
    choose(friend["username"], f'[data-person-key="f-{friend["friendship_id"]}"]')
    mem = state["memories"][-1]
    choose(mem["content"], f'[data-memory-id="{mem["id"]}"]')
    choose("pwa", ".pwa-card")
    if width < 500:
        page.locator("[data-cabin=schedule]:visible").first.click()
        iso = state["today"][:-2] + ("11" if state["today"].endswith("10") else "10")
        day = page.locator(f'.month-day-num[title="{iso}"]')
        day.tap()
        expect(page.locator(".month-cell[data-picked] .month-day-num")).to_have_attribute("title", iso)
        find("+ 8:20-08:35 Check date")
        expect(active.locator("small")).to_have_text(iso)
        q.press("Escape")
    for track in ("human", "agent"):
        block = next(b for b in state["schedule"] if b["track"] == track)
        choose(block["title"][lang], f'.blk[data-block-id="{block["id"]}"] .blk-title-button')
    find("京都" if lang == "zh" else "Kyoto")
    capture("matches")
    q.press("Escape")
    packing = next(r for r in state["trip_items"] if r["kind"] == "checklist")
    choose(packing["title"][lang], f'[data-trip-item-id="{packing["id"]}"]:focus')
    book = next(x for x in state["ledgers"] if x["kind"] == "personal")
    choose(book["name"][lang], ".ledger-book-toolbar")
    trip = next(x for x in state["ledgers"] if x["kind"] == "trip")
    title = trip["entries"][-1]["title"][lang]
    draft = page.locator('.ledger-form-grid input[id$="-title"]')
    draft.fill("not ready")
    find(title)
    q.press("Enter")
    expect(q).not_to_be_visible()
    expect(page.locator(".ledger-detail")).to_contain_text(title)
    page.keyboard.press("Escape")
    choose(book["name"][lang], ".ledger-book-toolbar")
    expect(draft).to_have_value("not ready")
    draft.fill("")
    choose(title, ".ledger-detail", False)
    expect(page.locator(".ledger-detail")).to_contain_text(title)
    capture("entry")
    page.keyboard.press("Escape")
    page.locator("[data-cabin=work]:visible").first.click()
    expect(page.locator(".work-view")).to_be_visible()
    expect(page.locator(".work-task-drawer")).to_have_count(0)
    assert not page.evaluate("Object.keys(sessionStorage).some(k=>k.startsWith('orbit.focus_'))")
    # Failure must preserve the draft. Double Enter while in flight writes once.
    new_title = f"Search handoff {width}"
    find("+ " + new_title)
    page.route("**/api/tasks", lambda route: route.fulfill(status=403, json={"detail": "read only"}), times=1)
    q.press("Enter")
    expect(page.locator(".palette-feedback")).to_contain_text("只读" if lang == "zh" else "read-only")
    expect(q).to_have_value("+ " + new_title)
    delayed = []
    page.route("**/api/tasks", lambda route: delayed.append(route), times=1)
    with page.expect_request("**/api/tasks"):
        q.press("Enter")
    expect(q).to_have_attribute("readonly", "")
    q.press("Enter")
    page.wait_for_function("document.querySelector('.palette-in input').readOnly")
    assert len(delayed) == 1
    delayed[0].continue_()
    expect(page.locator(".work-task-drawer")).to_be_visible()
    saved = [task for task in ctx.request.get(base + "/api/state").json()["tasks"] if task["title"][lang] == new_title]
    assert len(saved) == 1 and saved[0]["project_id"] == second["id"]
    page.keyboard.press("Escape")
    expect(page.locator(".work-task-drawer")).not_to_be_visible()

    new_event = f"Quick event {width}"
    find("+ 8：20–08：35 " + new_event)
    q.press("Enter")
    expect(page.locator(".blk-title-button:focus")).to_contain_text(new_event)
    created = [b for b in ctx.request.get(base + "/api/state").json()["schedule"] if b["title"][lang] == new_event]
    assert len(created) == 1 and created[0]["start"] == "08:20" and created[0]["end"] == "08:35"
    print(width, "quick create and retry ok", flush=True)

    # A read-only project must never silently send Enter to the next writable one.
    latest = ctx.request.get(base + "/api/state").json()
    for project in latest["projects"]:
        if project["id"] == original["id"]:
            project["role"] = "viewer"
    page.route("**/api/state*", lambda route: route.fulfill(json=latest))
    blocked = []
    def reject_write(route):
        blocked.append(route.request.post_data)
        route.fulfill(status=403, json={"detail": "unexpected"})
    page.route("**/api/tasks", reject_write)
    page.goto(base + "/?preview=readonly#work")
    expect(page.locator(".work-view")).to_be_visible()
    choose(original["name"][lang], ".work-context-bar h2")
    expect(quick).to_have_count(0)
    search.click()
    q.fill("+ Read only")
    expect(page.locator(".palette-feedback")).to_be_visible()
    expect(active).to_have_count(0)
    q.press("Enter")
    expect(q).to_be_focused()
    q.press("ArrowDown")
    expect(active.locator("small")).to_have_text(second["name"][lang])
    q.press("Escape")
    assert not blocked
    assert not errors, errors


def main():
    env = {k: os.environ[k] for k in ("PATH", "LANG", "HOME", "TMPDIR") if k in os.environ}
    with patch.dict(os.environ, dict(env, ORBIT_HEARTBEAT_SEC="0"), clear=True):
        base, process, temp = _start_ephemeral_orbit()
    try:
        with sync_playwright() as pw, closing(_launch_browser(pw)) as browser:
            for width, height, lang in [(1440, 900, "zh"), (390, 844, "zh"), (430, 860, "en"), (1120, 860, "en")]:
                with closing(browser.new_context(viewport={"width": width, "height": height},
                            is_mobile=width < 500, has_touch=width < 500, service_workers="block",
                            reduced_motion="reduce", locale=lang)) as ctx:
                    verify(ctx, base, width, lang)
    finally:
        _stop_ephemeral_orbit(process, temp)


if __name__ == "__main__":
    main()
