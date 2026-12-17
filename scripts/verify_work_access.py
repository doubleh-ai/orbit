"""Chrome access and draft checks with two isolated local accounts and no external connections."""
import argparse
import secrets
import tempfile
from contextlib import closing
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

from verify_workspace_sync import ROOT, server


def account(ctx, origin, username):
    result = ctx.request.post(origin + "/api/auth/register", data={
        "username": username, "password": secrets.token_urlsafe(24), "locale": "zh",
    })
    assert result.ok, result.status
    headers = {"X-Orbit-CSRF": result.json()["csrf"]}

    def api(path, data=None, method="POST"):
        response = ctx.request.fetch(origin + "/api/" + path, method=method, headers=headers, data=data)
        assert response.ok, (path, response.status)
        return response.json()

    initial = next(p for p in api("state", method="GET")["projects"] if p["domain"] == "work")
    return api, initial["id"]


def verify(owner_ctx, peer_ctx, base, width, observe):
    owner, alpha = account(owner_ctx, base, f"host{width}")
    username = f"writer{width}"
    peer, beta = account(peer_ctx, base, username)
    owner(f"projects/{alpha}", {"name": "Alpha"}, "PATCH")
    peer(f"projects/{beta}", {"name": "Beta"}, "PATCH")
    owner(f"projects/{alpha}/members", {"username": username, "role": "editor"})
    task = owner("tasks", {"title": "Alpha task", "project_id": alpha})["id"]
    owner(f"projects/{alpha}/milestones", {"title": "Alpha launch"})
    page = peer_ctx.new_page()
    page.set_default_timeout(5500)
    errors = []
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    page.goto(base + "/#work")
    heading = page.locator(".work-context-left h2")
    quick = page.locator(".proj-quick-add input")
    health = page.get_by_role("dialog").locator("textarea")
    missing = page.locator(".missing-scope")
    expect(heading).to_have_text("Alpha")

    def switch(title):
        direct = page.locator(".entity-switcher-items button:visible").filter(has_text=title)
        if direct.count():
            direct.click()
        else:
            page.locator(".entity-compact-trigger:visible, .entity-more:visible").first.click()
            page.locator(".entity-result").filter(has_text=title).click()
        expect(heading).to_have_text(title)

    def open_health():
        page.locator("button.health-pill").click()
        expect(health).to_be_visible()

    def close():
        page.keyboard.press("Escape")
        expect(page.get_by_role("dialog")).to_be_hidden()

    def settings():
        if page.locator(".work-more-btn").is_visible():
            page.locator(".work-more-btn").click()
            page.get_by_role("menuitem", name="项目设置").click()
        else:
            page.locator(".work-settings-btn").click()
        page.locator(".work-project-form input[name=name]").fill("Unsaved rename")

    def held_request():
        for _ in range(60):
            if pending:
                return pending.pop()
            page.wait_for_timeout(50)
        raise AssertionError("Expected the local server to receive the request")

    def refresh_after(action):
        with page.expect_response("**/api/state*", timeout=12000):
            action()
            page.evaluate("window.dispatchEvent(new Event('online'))")
        page.wait_for_timeout(200)

    def check_lost(note):
        print(width, note, "notice", missing.is_visible(), "project", heading.all_text_contents(),
              "dialogs", page.get_by_role("dialog").count(), flush=True)
        if not observe:
            expect(missing).to_be_visible()
            expect(page.get_by_role("dialog")).to_have_count(0)
            expect(page.locator(".work-toolbar,.work-top-actions,.work-context-bar,.work-task-scrim")).to_have_count(0)
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")

    quick.fill("Alpha draft")
    milestone = page.locator(".milestone-pill").filter(has_text="Alpha launch")
    milestone.click()
    expect(quick).to_have_value("")
    quick.fill("Launch draft")
    open_health()
    health.fill("Alpha private notes")
    close()
    switch("Beta")
    expect(quick).to_have_value("")
    quick.fill("Beta draft")
    open_health()
    print(width, "Beta progress draft", repr(health.input_value()))
    if not observe:
        expect(health).to_have_value("")
    health.fill("Beta progress")
    close()
    switch("Alpha")
    print(width, "return to milestone", repr(quick.input_value()), flush=True)
    if not observe:
        expect(quick).to_have_value("Launch draft")
        milestone.click()
    expect(quick).to_have_value("Alpha draft")
    open_health()
    if not observe:
        expect(health).to_have_value("Alpha private notes")
    pending = []
    if not observe:
        page.route(f"**/api/projects/{alpha}/updates", lambda route: pending.append((route, route.fetch())))
        page.get_by_role("dialog").locator("form .primary").click()
        route, result = held_request()
        assert result.ok and route.request.post_data_json["body"] == "Alpha private notes"
        close()
        switch("Beta")
        open_health()
        expect(health).to_have_value("Beta progress")
        with page.expect_response("**/api/state*"):
            route.fulfill(response=result)
        expect(health).to_have_value("Beta progress")
        close()
        switch("Alpha")
        open_health()
        expect(health).to_have_value("")
    close()

    # A weekly report generated while we still had access arrives after revocation.
    page.route("**/api/work/weekly-report", lambda route: pending.append((route, route.fetch())))
    if page.locator(".work-more-btn").is_visible():
        page.locator(".work-more-btn").click()
        page.get_by_role("menuitem", name="项目周报").click()
    else:
        page.locator(".work-report-btn").click()
    expect(page.get_by_role("dialog")).to_be_visible()
    route, result = held_request()
    assert result.ok and route.request.post_data_json["project_id"] == alpha
    refresh_after(lambda: owner(f"projects/{alpha}/members/{username}", method="DELETE"))
    route.fulfill(response=result)
    page.wait_for_timeout(200)
    check_lost("permission removed")
    if observe and page.get_by_role("dialog").count():
        close()
    if not observe:
        switch("Beta")
    expect(quick).to_have_value("Beta draft")
    open_health()
    if not observe:
        expect(health).to_have_value("Beta progress")
    close()

    # The title is still focused. The only reason for unmount is revocation,
    # so neither the blur handler nor the cleanup handler may PATCH the task.
    refresh_after(lambda: owner(f"projects/{alpha}/members", {"username": username, "role": "editor"}))
    switch("Alpha")
    patches = []
    page.on("request", lambda req: patches.append(req.method)
            if req.method == "PATCH" and req.url == f"{base}/api/tasks/{task}" else None)
    with page.expect_response(f"**/api/tasks/{task}/details"):
        page.locator(f'[data-task-id="{task}"] .work-task-title').click()
    title = page.locator(".work-task-scrim textarea.td-title")
    title.fill("Unsubmitted private title")
    expect(title).to_be_focused()
    refresh_after(lambda: owner(f"projects/{alpha}/members/{username}", method="DELETE"))
    expect(page.locator(".work-task-scrim")).to_have_count(0)
    check_lost("revoked while editing title")
    print(width, "revocation title writes", len(patches), flush=True)
    if not observe:
        assert not patches, "The drawer tried to write to a revoked project"
        switch("Beta")
    assert owner(f"tasks/{task}/details", method="GET")["task"]["title"]["zh"] == "Alpha task"

    # Another device belonging to the same account deletes its current project.
    settings()
    refresh_after(lambda: peer(f"projects/{beta}", method="DELETE"))
    check_lost("deleted last project")
    if not observe:
        page.reload()
        expect(missing).to_be_visible()
        missing.locator(".work-all-projects:visible").click()
        expect(missing).to_be_hidden()
        expect(page.locator(".work-toolbar")).to_be_visible()
    page.close()

    # Unpicked default must be pinned too. Never attach an open delete
    # confirmation to a second project when the first disappears remotely.
    gamma = owner("projects", {"domain": "work", "name": "Gamma"})["id"]
    page = owner_ctx.new_page()
    page.set_default_timeout(5500)
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    page.goto(base + "/#work")
    heading = page.locator(".work-context-left h2")
    missing = page.locator(".missing-scope")
    expect(heading).to_have_text("Alpha")
    if not observe:
        with page.expect_response(f"**/api/tasks/{task}/details"):
            page.locator(f'[data-task-id="{task}"] .work-task-title').click()
        title = page.locator(".work-task-scrim textarea.td-title")
        status = page.locator(".work-task-scrim .td-foot-meta")
        project = page.locator(".td-side").get_by_role("button", name="项目", exact=True)
        path = f"**/api/tasks/{task}"
        expect(project).to_have_text("Alpha")

        def saved_task():
            return owner(f"tasks/{task}/details", method="GET")["task"]

        # Delay just the first response, after the database accepted the edit.
        # The newest blur must win even when it restores the original title.
        for last in ("Alpha task", "Final title"):
            page.route(path, lambda route: pending.append((route, route.fetch())), times=1)
            title.fill("In flight")
            title.press("Enter")
            route, result = held_request()
            assert result.ok and saved_task()["title"]["zh"] == "In flight"
            title.fill(last)
            title.press("Enter")
            route.fulfill(response=result)
            expect(status).to_contain_text("已自动保存")
            expect(title).to_have_value(last)
            assert saved_task()["title"]["zh"] == last

        # A failed move must keep the task editable in the original project.
        page.route(path, lambda route: route.fulfill(status=409, json={"detail": "conflict"}), times=1)
        project.click()
        with page.expect_response(path) as move:
            page.get_by_role("option", name="Gamma", exact=True).click()
        assert move.value.status == 409 and move.value.request.post_data_json["project_id"] == gamma
        expect(project).to_have_text("Alpha")
        expect(title).to_be_editable()
        title.fill("After failed move")
        with page.expect_response(path) as retry:
            title.press("Enter")
        assert retry.value.ok
        expect(status).to_contain_text("已自动保存")
        stored = saved_task()
        assert stored["project_id"] == alpha and stored["title"]["zh"] == "After failed move"
        print(width, "title revert, latest edit and failed move retained", flush=True)

        # Escape must cancel a title change even when blurring synchronously.
        cancelled = []
        page.on("request", lambda req: cancelled.append(req.post_data_json)
                if req.method == "PATCH" and req.url == f"{base}/api/tasks/{task}" else None)
        title.fill("Cancelled title")
        title.press("Escape")
        expect(title).to_have_value("After failed move")
        close()
        assert not cancelled, "Escape must not submit a cancelled title"
        assert saved_task()["title"]["zh"] == "After failed move"
        print(width, "title cancellation writes", len(cancelled), flush=True)
    settings()
    page.locator(".work-danger-box .danger").click()
    expect(page.locator(".work-danger-box .stack")).to_be_visible()
    refresh_after(lambda: owner(f"projects/{alpha}", method="DELETE"))
    check_lost("deleted default during confirmation")
    if observe and page.get_by_role("dialog").count():
        close()
    if not observe:
        switch("Gamma")
    expect(heading).to_have_text("Gamma")
    # Closing a pending create must not cause a later redirect.
    page.route("**/api/projects", lambda route: pending.append((route, route.fetch())))
    page.locator(".work-new-proj-btn").click()
    page.locator(".work-project-form input[name=name]").fill("Delta")
    page.locator(".work-project-form .primary").click()
    route, result = held_request()
    assert result.ok
    close()
    with page.expect_response("**/api/state*"):
        route.fulfill(response=result)
    page.wait_for_timeout(200)
    print(width, "after delayed creation", heading.all_text_contents(), flush=True)
    if not observe:
        expect(heading).to_have_text("Gamma")
        switch("Delta")
        settings()
        page.locator(".work-danger-box .danger").click()
        page.locator(".work-danger-box .stack .danger").click()
        expect(missing).to_be_visible()
        switch("Gamma")
        assert [p["name"]["zh"] for p in owner("state", method="GET")["projects"]
                if p["domain"] == "work"] == ["Gamma"]
    assert not errors, errors


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--dist", type=Path, default=ROOT / "web/dist")
    parser.add_argument("--observe", action="store_true", help="Log the previous behavior instead of requiring the fix")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="orbit-work-access-") as folder, server(args.dist, Path(folder)) as base, \
            sync_playwright() as pw, closing(pw.chromium.launch(channel="chrome", headless=True)) as browser:
        for width, height in [(1440, 900), (390, 844)]:
            options = dict(viewport={"width": width, "height": height}, locale="zh-CN",
                           is_mobile=width < 500, has_touch=width < 500, service_workers="block",
                           reduced_motion="reduce")
            with closing(browser.new_context(**options)) as peer, closing(browser.new_context(**options)) as owner:
                for context in (peer, owner):
                    context.route("**/*", lambda r: r.continue_() if r.request.url.startswith(base + "/") else r.abort())
                verify(owner, peer, base, width, args.observe)
