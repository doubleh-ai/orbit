"""Run project invitation checks in Chrome with a disposable local Orbit database."""

import os
import secrets
import sqlite3
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit

from playwright.sync_api import expect, sync_playwright

from verify_work_actions import VIEWS, capture, seed, visible_controls
from verify_workspace_sync import ROOT, server


def verify(page, base, db, lang):
    zh = lang == "zh"
    width = page.viewport_size["width"]
    label = f"{width}-{lang}"
    owner, first, second, former = [f"{s}{width}{lang}" for s in ("owner", "lin", "alex", "past")]
    client = page.context.request
    owner_password, peer_password = secrets.token_urlsafe(24), secrets.token_urlsafe(24)
    result = client.post(base + "/api/auth/register", data={
        "username": owner, "password": owner_password, "locale": lang,
    })
    assert result.ok, result.status
    uid = result.json()["user"]["id"]
    assert client.patch(base + "/api/me/preferences", headers={"X-Orbit-CSRF": result.json()["csrf"]}, data={
        "skin": "companion" if zh else "minimal", "theme": "light" if zh else "dark",
    }).ok
    friends = {}
    with db:
        for name in (first, second, former):
            peer = seed.new_user(db, name, "林晓" if zh else "Lin", peer_password if name == first else None)
            friends[name] = db.execute(
                "INSERT INTO friendships(requester_id,addressee_id,status,created_at,updated_at)"
                " VALUES(?,?,'accepted',1,1)", (uid, peer)).lastrowid

    def state():
        return client.get(base + "/api/state").json()

    def project():
        return next(item for item in state()["projects"] if item["domain"] == "work")

    def members():
        return {m["username"]: m["role"] for m in project()["members"]}

    work = project()
    with db:
        task_id = seed.add_task(db, work["id"], "访问检查", "Access check", who=owner)
    endpoint = f"/api/projects/{work['id']}/members"
    contacts = "/api/connections/contacts"
    writes, removals, errors = [], [], []
    page.on("pageerror", lambda e: errors.append(str(e)))

    def track(request):
        path = urlsplit(request.url).path
        if request.method == "POST" and (path.endswith("/members") or path == contacts):
            writes.append((path, request.post_data_json))
        if request.method == "DELETE":
            removals.append(request.url)

    page.on("request", track)
    page.route("**/*", lambda r: r.continue_() if r.request.url.startswith(base + "/") else r.abort())
    page.goto(base + "/#work")
    invite = page.locator(".work-invite-btn")
    modal = page.locator(".work-invite-review")
    account = modal.locator("input[name=username]")
    role = modal.get_by_role("button", name="项目权限" if zh else "Project access")
    confirm = modal.locator(".row-gap button.primary")
    viewer, editor = ("查看者", "编辑者") if zh else ("Viewer", "Editor")

    def start():
        invite.click()
        expect(account).to_have_value("")
        assert not page.locator(".toast").is_visible(), "A previous invitation toast covers the new dialog"
        expect(role).to_have_text(viewer)
        expect(confirm).to_be_disabled()

    def pick(name):
        chip = modal.locator(".conn-quick-chip").filter(has_text="@" + name)
        chip.click()
        expect(chip).to_have_attribute("aria-pressed", "true")
        expect(account).to_have_value("@" + name)
        expect(role).to_have_text(viewer)
        review = modal.get_by_role("status")
        expect(review).to_contain_text("@" + name)
        expect(review).to_contain_text(work["name"][lang])

    def edit():
        role.click()
        page.get_by_role("option", name=editor, exact=True).click()
        expect(role).to_have_text(editor)
        expect(modal.get_by_role("status")).to_contain_text("可查看和编辑" if zh else "view and edit")

    def inspect(step):
        capture(page, label, step)
        visible_controls(modal.locator("button:visible"))
        assert page.locator("html,.modal,.work-invite-review").evaluate_all(
            "els => els.every(el => el.scrollWidth <= el.clientWidth + 1)"), (label, step)

    def submit(name, access, status):
        count = len(writes)
        version = project()["members_version"]
        with page.expect_response(base + endpoint) as sent:
            confirm.click()
        assert sent.value.status == status
        body = {"username": name, "role": access, "members_version": version}
        if name in friends:
            body["friendship_id"] = friends[name]
        assert writes[count:] == [(endpoint, body)], writes
        if status == 201:
            expect(modal).to_be_hidden()

    start()
    pick(first)
    edit()
    pick(second)
    account.press("Enter")
    inspect("review")
    edit()
    account.fill("@" + first)
    expect(role).to_have_text(viewer)
    page.keyboard.press("Escape")
    expect(modal).to_be_hidden()
    start()
    pick(former)
    assert not writes and members() == {owner: "owner"}
    # The relationship is revoked on another device just before confirmation.
    with db:
        db.execute("DELETE FROM friendships WHERE id=?", (friends[former],))
    submit(former, "viewer", 409)
    expect(confirm).to_be_disabled()
    expect(modal.get_by_role("status")).to_contain_text("已变更" if zh else "changed")
    assert members() == {owner: "owner"}
    pick(second)
    submit(second, "viewer", 201)
    assert members() == {owner: "owner", second: "viewer"}
    start()
    expect(modal.locator(".conn-quick-chip")).to_have_count(1)
    account.fill(" @@" + first.upper() + " ")
    edit()
    inspect("editor")
    submit(first, "editor", 201)
    start()
    account.fill("@" + first)
    expect(confirm).to_be_disabled()
    account.fill("@unregistered")
    submit("unregistered", "viewer", 404)
    save = modal.locator(".conn-fallback-box button")
    expect(save).to_be_visible()
    assert not state()["connections"]["external_contacts"]
    inspect("external")
    with page.expect_response(base + contacts) as saved:
        save.click()
    assert saved.value.ok
    expect(modal).to_be_hidden()
    start()
    page.keyboard.press("Escape")
    expect(modal).to_be_hidden()
    assert [c["handle"] for c in state()["connections"]["external_contacts"]] == ["@unregistered"]
    assert members() == {owner: "owner", first: "editor", second: "viewer"}
    assert [path for path, _ in writes] == [endpoint] * 4 + [contacts]

    roster = modal.locator(".access-roster")
    row = roster.locator(".access-person").filter(has_text="@" + first)
    review = row.locator(".access-review")
    remove = row.locator(".access-person-row button")
    danger = review.locator(".danger")
    member_url = base + endpoint + "/" + first + "?members_version="
    task_url = base + f"/api/tasks/{task_id}/details"

    def review_removal():
        remove.click()
        expect(danger).to_be_visible()
        danger.scroll_into_view_if_needed()
        visible_controls(review.locator("button"))

    with closing(page.context.browser.new_context()) as peer, closing(page.context.browser.new_context()) as another:
        assert peer.request.post(base + "/api/auth/login", data={"username": first, "password": peer_password}).ok
        session = another.request.post(base + "/api/auth/login", data={"username": owner, "password": owner_password})
        assert session.ok
        headers = {"X-Orbit-CSRF": session.json()["csrf"]}
        assert peer.request.get(task_url).ok
        start()
        expect(roster.locator(".access-person")).to_have_count(3)
        expect(roster.locator(".access-person").filter(has_text="@" + owner).locator("button")).to_have_count(0)
        review_removal()
        capture(page, label, "remove-review")
        review.locator("button:not(.danger)").click()
        expect(review).to_be_hidden()
        assert not removals and members()[first] == "editor" and peer.request.get(task_url).ok

        # Pause only the original request. A separate authenticated owner
        # changes the membership twice before the server receives it.
        old = member_url + project()["members_version"]

        def replace(route):
            assert route.request.method == "DELETE"
            assert another.request.delete(old, headers=headers).ok
            assert peer.request.get(task_url).status == 404
            added = another.request.post(base + endpoint, headers=headers, data={
                "username": first, "role": "editor", "members_version": project()["members_version"],
            })
            assert added.status == 201
            route.continue_()

        review_removal()
        page.route(old, replace, times=1)
        with page.expect_response(old) as stale:
            danger.click()
        assert stale.value.status == 409 and removals == [old]
        expect(roster.get_by_role("alert")).to_be_visible()
        expect(review).to_be_hidden()
        assert members()[first] == "editor" and peer.request.get(task_url).ok
        capture(page, label, "remove-stale")

        fresh = member_url + project()["members_version"]
        assert fresh != old
        review_removal()
        with page.expect_response(fresh) as done:
            danger.click()
        assert done.value.status == 200 and removals == [old, fresh]
        expect(row).to_have_count(0)
        assert members() == {owner: "owner", second: "viewer"}
        assert peer.request.get(task_url).status == 404
        assert all(p["id"] != work["id"] for p in peer.request.get(base + "/api/state").json()["projects"])
        capture(page, label, "removed")
    assert not errors, errors
    print(label, "passed", flush=True)


if __name__ == "__main__":
    dist = Path(os.getenv("ORBIT_ACCEPTANCE_DIST", ROOT / "web/dist"))
    with TemporaryDirectory() as folder, server(dist, Path(folder)) as origin:
        path = (Path(folder) / "db" / "orbit.db").as_uri() + "?mode=rw"
        with closing(sqlite3.connect(path, uri=True)) as db, sync_playwright() as pw, \
                closing(pw.chromium.launch(channel="chrome", headless=True)) as browser:
            for w, h in VIEWS:
                for lang in ("zh", "en"):
                    with closing(browser.new_context(viewport={"width": w, "height": h}, locale=lang,
                                 is_mobile=w < 500, has_touch=w < 500, service_workers="block",
                                 reduced_motion="reduce")) as context:
                        page = context.new_page()
                        page.set_default_timeout(6500)
                        try:
                            verify(page, origin, db, lang)
                        except Exception:
                            capture(page, f"{w}-{lang}", "failed")
                            raise
