"""Exercise Life in two real Chrome tabs with isolated memberships and delayed requests.

ORBIT_ACCEPTANCE_DIST selects the web build. ORBIT_ACCEPTANCE_DIR enables screenshots.
"""
from contextlib import closing
import os
from pathlib import Path
import secrets
import tempfile

from playwright.sync_api import expect, sync_playwright

from verify_history_sync import register
from verify_workspace_sync import ROOT, server


def exercise(ctx, owner_ctx, origin, width):
    mobile = width < 500
    lang = "zh" if mobile else "en"
    user = f"guest{width}"
    owner = register(owner_ctx, origin, f"owner{width}", lang)
    root = origin + "/api/"
    registered = ctx.request.post(root + "auth/register", data={
        "username": user, "password": secrets.token_urlsafe(24), "locale": lang,
    })
    assert registered.ok
    headers = {"X-Orbit-CSRF": registered.json()["csrf"]}

    def client(path, method="GET", *, status=200, **fields):
        result = ctx.request.fetch(root + path, method=method, data=fields or None, headers=headers)
        assert result.status == status, (method, path, result.status)
        return result.json()

    client("me/preferences", "PATCH", skin="companion" if mobile else "minimal", theme="light" if mobile else "dark")
    shared, private, other = ("家庭", "独处", "社团") if mobile else ("House", "Solo", "Club")
    a = owner("projects", "POST", name=shared, domain="life")["id"]
    b = client("projects", "POST", status=201, name=private, domain="life")["id"]
    c = owner("projects", "POST", name=other, domain="life")["id"]
    for pid in (a, c):
        owner(f"projects/{pid}/members", "POST", username=user, role="editor")
    moving = owner("tasks", "POST", project_id=a, title="Dry flowers")["id"]
    existing = owner("tasks", "POST", project_id=a, title="Citrus delivery")["id"]
    habit = client("habits", "POST", status=201, title="Read", cadence="daily")["id"]
    today = client("state")["today"]
    errors, failures, writes = [], [], []
    page = ctx.new_page()
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.on("request", lambda r: writes.append(r.url) if r.url.startswith(root + "tasks") and r.method != "GET" else None)
    page.goto(origin + "/#life")
    life = page.locator(".life-view")
    title = life.locator(".proj-quick-add input")
    submit = life.locator(".proj-quick-add button")
    tabs = page.locator(".cabin-section-nav").get_by_role("tab")

    def check(ok, detail):
        print(width, "PASS" if ok else "FAIL", detail, flush=True)
        if not ok:
            failures.append(detail)

    def capture(tag):
        if directory := os.getenv("ORBIT_ACCEPTANCE_DIR"):
            path = Path(directory)
            path.mkdir(exist_ok=True, parents=True)
            page.screenshot(path=path / f"{width}-{tag}.png", animations="disabled")

    def press(control):
        control.tap() if mobile else control.click()

    def pick(space):
        press(life.get_by_role("button", name=space, exact=True))
        expect(life.locator("[data-project-id]")).to_have_text(space)

    def begin(url, control):
        held = []
        page.route(url, lambda route: held.append(route), times=1)
        with page.expect_request(url):
            press(control)
        assert len(held) == 1
        return held.pop()

    def release(route):
        with page.expect_response(route.request.url) as completed:
            route.continue_()
        return completed.value.status

    def task(task_id):
        return next(t for t in owner("state")["tasks"] if t["id"] == task_id)

    def routine(task_id):
        return life.locator(f'[data-routine-id="{task_id}"]')

    # Drafts, including their pending requests, belong to the original project.
    if mobile:
        button = life.get_by_role("button", name=shared, exact=True)
        button.scroll_into_view_if_needed()
        box = button.bounding_box()
        assert box and box["height"] == 36
        # Tap just above the visible pill, in the expanded touch area.
        page.touchscreen.tap(box["x"] + box["width"] / 2, box["y"] - 3)
        expect(button).to_have_attribute("aria-pressed", "true")
        check(True, "expanded touch area selects the original space")
    else:
        pick(shared)
    title.fill("Plant care")
    pick(private)
    check(not title.input_value(), "switch isolates a new routine draft")
    title.fill("Morning tea")
    pick(shared)
    check(title.input_value() == "Plant care", "switch back restores the original draft")
    page.route(root + "tasks", lambda r: r.fulfill(status=503, json={}), times=1)
    with page.expect_response(root + "tasks/receipt"):
        press(submit)
    expect(submit).to_be_enabled()
    check(title.input_value() == "Plant care", "no receipt after 503 preserves routine for retry")
    held = begin(root + "tasks", submit)
    check(submit.is_disabled(), "pending retry blocks a second submit")
    pick(private)
    expect(title).to_have_value("Morning tea")
    title.fill("Quiet morning")
    assert release(held) == 201
    expect(life.locator(f'[data-project-id="{b}"]')).to_be_visible()
    pick(shared)
    expect(title).to_have_value("")
    expect(life.locator("[data-routine-id]").filter(has_text="Plant care")).to_have_count(1)
    pick(private)
    capture("late-save")
    saved = [t["project_id"] for t in client("state")["tasks"] if t["title"][lang] == "Plant care"]
    check(saved == [a] and title.input_value() == "Quiet morning", "late save targets only A and preserves draft B")

    # Even if both memberships are writable, the old checkbox cannot mutate a
    # routine that the owner has since moved into a different project.
    pick(shared)
    held = begin(root + f"tasks/{moving}", routine(moving).locator(".box"))
    check(routine(moving).locator("input").is_disabled(), "pending checkbox blocks further changes")
    owner(f"tasks/{moving}", "PATCH", project_id=c)
    status = release(held)
    expect(routine(moving)).to_have_count(0, timeout=10000)
    moved = task(moving)
    check(status == 409 and moved["project_id"] == c and moved["status"] == "backlog",
          f"stale check after move rejected HTTP={status}, stored={moved['status']}")
    pick(other)
    expect(routine(moving).locator("input")).to_be_enabled()
    capture("moved")
    check(not routine(moving).locator("input").is_checked(), "moved task remains unchecked in destination")

    # Two tabs independently click the same unchecked day. Deliver the first
    # intent last. A blind toggle would remove the completed check-in.
    press(tabs.nth(1))
    selector = f'[data-habit-id="{habit}"] [aria-current="date"]'
    cell = page.locator(selector)
    expect(cell).to_have_attribute("aria-pressed", "false")
    peer = ctx.new_page()
    peer.on("pageerror", lambda e: errors.append(str(e)))
    peer.goto(origin + "/#life")
    press(peer.locator(".cabin-section-nav").get_by_role("tab").nth(1))
    second = peer.locator(selector)
    expect(second).to_have_attribute("aria-pressed", "false")
    url = root + f"habits/{habit}/toggle"
    held = begin(url, cell)
    press(second)
    expect(second).to_have_attribute("aria-pressed", "true")
    status = release(held)
    expect(cell).to_be_enabled()
    current = next(h for h in client("habits")["habits"] if h["id"] == habit)
    recorded = [log["done"] for log in current["logs"] if log["log_date"] == today]
    check(status == 200 and recorded == [1],
          f"concurrent check-ins preserve completion HTTP={status}, stored={recorded}")
    expected = "true" if recorded == [1] else "false"
    expect(cell).to_have_attribute("aria-pressed", expected, timeout=10000)
    expect(second).to_have_attribute("aria-pressed", expected, timeout=10000)
    capture("check-in")
    private_habit = owner("habits", "POST", title="Owner routine")["id"]
    client(f"habits/{private_habit}/toggle", "POST", status=404, **held.request.post_data_json)
    check(not any(h["id"] == private_habit for h in client("habits")["habits"]),
          "shared project access does not grant a member rights to personal habits")
    peer.close()
    if expected == "true":
        press(cell)
        expect(cell).to_have_attribute("aria-pressed", "false")
        current = next(h for h in client("habits")["habits"] if h["id"] == habit)
        check(not any(log["done"] and log["log_date"] == today for log in current["logs"]),
              "deliberate undo still works after concurrent completion")

    # Remove membership during a pending checkbox change. No unrelated
    # project should be selected on the user's behalf.
    press(tabs.first)
    pick(shared)
    title.fill("Private draft")
    held = begin(root + f"tasks/{existing}", routine(existing).locator(".box"))
    count = len(writes)
    members = f"projects/{a}/members"
    owner(members + "/" + user, "DELETE")
    status = release(held)
    expect(life.locator(f'[data-project-id="{a}"]')).to_have_count(0, timeout=10000)
    check(status == 404 and task(existing)["status"] == "backlog", f"revoked write rejected HTTP={status}")
    check("Citrus delivery" not in life.inner_text() and len(writes) == count,
          "revoked task disappears without any additional submission")
    check(life.locator(".missing-scope [role=status]").is_visible() and not title.count(),
          "revocation requires selecting an available space")
    capture("revoked")
    # Another tab reads the persisted project selection from scratch, without
    # resetting the other space's unsaved title in the original tab.
    with closing(ctx.new_page()) as fresh:
        fresh.goto(origin + "/#life")
        expect(fresh.locator(".life-view")).to_be_visible()
        check(fresh.locator(".missing-scope [role=status]").is_visible()
              and not fresh.locator(".life-view .proj-quick-add").count(),
              "stored revoked selection also fails closed on fresh page")
    pick(private)
    check(title.input_value() == "Quiet morning", "unrelated draft is intact after revocation")
    owner(members, "POST", username=user, role="viewer")
    pick(shared)
    capture("viewer")
    check(not title.count() and routine(existing).locator("input").is_disabled(), "viewer has no write controls")
    client("tasks", "POST", project_id=a, title="Rejected", status=403)
    result = ctx.request.patch(root + f"tasks/{existing}", headers=headers, data={"status": "done"})
    check(result.status == 403 and task(existing)["status"] == "backlog", "viewer cannot add or change a routine")
    owner(members + "/" + user, "DELETE")
    expect(life.locator(f'[data-project-id="{a}"]')).to_have_count(0, timeout=10000)
    pick(private)
    owner(members, "POST", username=user, role="editor")
    pick(shared)
    check(title.input_value() == "", "new grant does not recover drafts discarded on access loss")
    # A delayed request must also fail when membership is replaced with a
    # read-only grant before that request reaches the server.
    held = begin(root + f"tasks/{existing}", routine(existing).locator(".box"))
    owner(members + "/" + user, "DELETE")
    owner(members, "POST", username=user, role="viewer")
    status = release(held)
    check(status == 403 and task(existing)["status"] == "backlog",
          f"pending write cannot outlive downgrade HTTP={status}")

    # Reference numbers are commonly pasted into a routine without spaces.
    long_name = "CommunityGardenWateringTeamWeekendVolunteerCoordination"
    reference = "Confirmation" + "A102457B" * 12
    owner(f"projects/{c}", "PATCH", name=long_name)
    owner(f"tasks/{moving}", "PATCH", title=reference)
    pick(long_name)
    expect(routine(moving)).to_contain_text(reference)
    clipped = life.locator(".proj-head h2, [data-routine-id] .grow").evaluate_all(
        "els => els.filter(e => e.scrollWidth > e.clientWidth + 1).map(e => [e.tagName,e.clientWidth,e.scrollWidth])")
    check(not clipped, f"long name and reference fit without clipping {clipped}")
    capture("long-text")
    assert not errors, errors
    return failures


if __name__ == "__main__":
    dist = Path(os.getenv("ORBIT_ACCEPTANCE_DIST", ROOT / "web/dist"))
    failures = []
    with tempfile.TemporaryDirectory() as tmp, server(dist, Path(tmp)) as origin, sync_playwright() as pw, closing(
            pw.chromium.launch(channel="chrome", headless=True)) as browser:
        for width, height in ((1440, 900), (390, 844)):
            with closing(browser.new_context(viewport={"width": width, "height": height}, is_mobile=width < 500,
                         has_touch=width < 500, reduced_motion="reduce", service_workers="block")) as ctx, closing(
                         browser.new_context()) as owner:
                ctx.set_default_timeout(8000)
                ctx.route("**/*", lambda r: r.continue_() if r.request.url.startswith(origin + "/") else r.abort())
                failures.extend(exercise(ctx, owner, origin, width))
    assert not failures, failures
