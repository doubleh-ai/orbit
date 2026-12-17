"""Two temporary accounts, local Chrome and an isolated database. No outbound invitations."""
import argparse
import os
import secrets
import tempfile
from contextlib import closing
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from playwright.sync_api import expect, sync_playwright

from verify_workspace_sync import ROOT, server


def seed_sharing(user, other, friend, owner):
    """Create both directions of access, plus a same-name guest with no account."""
    today = user()["today"]
    shared = {"username": friend["username"], "friendship_id": friend["friendship_id"], "role": "editor"}
    reverse = {**shared, "username": owner}

    def create(call, domain, title, member):
        if domain == "book":
            key = call("ledgers", "POST", {"name": title, "kind": "shared"})["id"]
            call(f"ledgers/{key}/participants", "POST", member)
        else:
            key = call("projects", "POST", {"name": title, "domain": domain,
                       "start_date": today, "end_date": today})["id"]
            call(f"projects/{key}/members", "POST", member)
        return key

    project = create(user, "work", "春季发布", shared)
    journey = create(user, "trip", "东京赏樱", {**shared, "role": "viewer"})
    book = create(user, "book", "合租开销", shared)
    guest = create(user, "book", "同名分账人", {"display_name": friend["display_name"], "require_new": True})
    create(other, "work", "对方的项目", reverse)
    create(other, "trip", "对方的行程", reverse)
    create(other, "book", "对方的账本", reverse)
    books = user()["ledgers"]
    linked = next(b for b in books if b["project_id"] == journey)
    assert any(p["user_id"] == friend["user_id"] for p in linked["participants"])
    virtual = next(b for b in books if b["id"] == guest)
    assert any(p["display_name"] == friend["display_name"] and p["is_virtual"] and p["user_id"] is None
               for p in virtual["participants"])
    return {
        "春季发布": (f"工作舱 · #{project}", "编辑者"),
        "东京赏樱": (f"出行舱 · #{journey}", "查看者"),
        "合租开销": (f"账本舱 · #{book}", "编辑者"),
    }


def verify(browser, base, width, height, observe):
    with closing(browser.new_context(viewport={"width": width, "height": height}, locale="zh-CN",
                  is_mobile=width < 500, has_touch=width < 500, reduced_motion="reduce",
                  service_workers="block")) as ctx, closing(browser.new_context()) as peer:
        def register(context, name):
            r = context.request.post(base + "/api/auth/register", data={
                "username": name, "password": secrets.token_urlsafe(24), "locale": "zh"})
            assert r.ok
            headers = {"X-Orbit-CSRF": r.json()["csrf"]}

            def call(path="state", method="GET", data=None):
                res = context.request.fetch(base + "/api/" + path, method=method, data=data, headers=headers)
                assert res.ok, (path, res.status)
                return res.json()
            return call

        user = register(ctx, f"owner{width}")
        visitor = f"visitor{width}"
        other = register(peer, visitor)
        contacts = "connections/contacts"
        first = user(contacts, "POST", {"display_name": "Alpha", "notes": "Before"})["contact"]["id"]
        second = user(contacts, "POST", {"display_name": "Beta"})["contact"]["id"]
        page = ctx.new_page()
        page.set_default_timeout(6000)
        errors = []
        page.on("pageerror", lambda err: errors.append(str(err)))
        ctx.route("**/*", lambda r: r.continue_() if r.request.url.startswith(base + "/") else r.abort())
        page.goto(base + "/#connections")
        dialog = page.get_by_role("dialog")
        save = dialog.locator('button[type="submit"]')
        name = dialog.locator("input:visible").first
        notes = dialog.locator("textarea")

        def card(cid):
            return page.locator(f'[data-contact-id="{cid}"]')

        def edit(cid):
            card(cid).get_by_role("button", name="编辑档案").click()

        def entries():
            return user()["connections"]["external_contacts"]

        def refresh():
            with page.expect_response("**/api/state*"):
                page.evaluate("window.dispatchEvent(new Event('online'))")

        def close():
            page.keyboard.press("Escape")
            expect(dialog).to_have_count(0)

        def capture(tag):
            if folder := os.getenv("ORBIT_ACCEPTANCE_DIR"):
                Path(folder).mkdir(parents=True, exist_ok=True)
                expect(page.locator(".toast:visible")).to_have_count(0, timeout=8000)
                page.screenshot(path=Path(folder) / f"{width}-{tag}.png", animations="disabled")

        edit(first)
        if not observe:
            identity = dialog.get_by_role("status").filter(has_text="修改姓名或账号")
            notes.fill("Local notes only")
            expect(identity).to_have_count(0)
            name.fill("Renamed")
            expect(identity).to_contain_text("待处理的绑定申请失效")
            identity.scroll_into_view_if_needed()
            capture("identity-warning")
            name.fill("Alpha")
            expect(identity).to_have_count(0)
            handle = dialog.locator('input[maxlength="48"]')
            handle.fill("@renamed")
            expect(identity).to_be_visible()
            handle.clear()
            expect(identity).to_have_count(0)
            notes.fill("Before")
            print(width, "name or handle warning, notes only and revert passed", flush=True)
        name.fill("Renamed")
        user(f"{contacts}/{first}", "PATCH", {"notes": "Remote"})
        refresh()
        expect(card(first)).to_contain_text("Remote")
        if save.is_enabled():
            with page.expect_response(f"**/api/{contacts}/{first}"):
                save.click()
        first_notes = next(c["notes"] for c in entries() if c["id"] == first)
        print(width, "remote notes after edit", first_notes, flush=True)
        if not observe:
            assert first_notes == "Remote"
            expect(name).to_have_value("Renamed")
            expect(save).to_be_disabled()
            dialog.get_by_role("button", name="载入最新档案").click()
            expect(notes).to_have_value("Remote")
        if dialog.is_visible():
            close()

        # The server committed the POST, but the response got lost.
        def lose(route):
            assert route.fetch().ok
            route.abort()
        page.route(f"**/api/{contacts}", lose, times=1)
        page.locator(".conn-mast-acts .primary").click()
        name.fill("Gamma")
        save.click()
        if observe:
            expect(save).to_be_enabled()
            save.click()
        expect(dialog).to_have_count(0)
        n = sum(c["display_name"] == "Gamma" for c in entries())
        print(width, "committed rows after lost response", n, flush=True)
        if not observe:
            assert n == 1

        # Completing A must not dismiss a newer B editor.
        held = []
        page.route(f"**/api/{contacts}/{first}", lambda r: held.append((r, r.fetch())), times=1)
        edit(first)
        notes.fill("Saved")
        save.click()
        for _ in range(50):
            if held:
                break
            page.wait_for_timeout(50)
        route, result = held.pop()
        assert result.ok
        close()
        edit(second)
        notes.fill("Beta draft")
        with page.expect_response("**/api/state*"):
            route.fulfill(response=result)
        page.wait_for_timeout(150)
        print(width, "other editor kept", dialog.is_visible(), flush=True)
        if not observe:
            expect(notes).to_have_value("Beta draft")
        if dialog.is_visible():
            close()
        if observe:
            return

        card(first).get_by_role("button", name="删除").click()
        expect(dialog).to_contain_text("Alpha")
        user(f"{contacts}/{first}", "PATCH", {"display_name": "Alpha2"})
        refresh()
        expect(card(first)).to_contain_text("Alpha2")
        expect(dialog.locator(".danger")).to_be_disabled()
        close()

        card(second).get_by_role("button", name="关联已有账号").click()
        name.fill(visitor)
        user(f"{contacts}/{second}", "PATCH", {"display_name": "Beta2"})
        refresh()
        expect(card(second)).to_contain_text("Beta2")
        expect(save).to_be_disabled()
        assert not other()["connections"]["incoming_requests"]
        close()
        card(second).get_by_role("button", name="关联已有账号").click()
        name.fill(visitor)
        save.click()
        expect(dialog).to_have_count(0)
        request = other()["connections"]["incoming_requests"][0]
        # The other account accepts before the cancellation from this tab reaches Orbit.
        decision = f"connections/requests/{request['id']}/decide"
        held = []
        page.route("**/api/" + decision, lambda route: held.append(route), times=1)
        withdraw = page.get_by_role("button", name="撤回申请", exact=True)
        with page.expect_request("**/api/" + decision):
            withdraw.click()
        assert len(held) == 1 and held[0].request.post_data_json == {"action": "decline"}
        other(decision, "POST", {"action": "accept"})
        with page.expect_response("**/api/" + decision) as rejected:
            held[0].continue_()
        assert rejected.value.status == 404
        expect(withdraw).to_have_count(0)
        assert len(user()["connections"]["friends"]) == len(other()["connections"]["friends"]) == 1
        # The 404 handler itself must refresh the stale view without a second navigation.
        expect(card(second)).to_have_count(0)
        expect(page.locator('.conn-person-card[data-kind="friend"]')).to_have_count(1)
        print(width, "stale cancellation rejected after acceptance, still friends on both accounts", flush=True)
        friend = user()["connections"]["friends"][0]
        linked = page.locator('.conn-person-card[data-kind="friend"]')
        remove = linked.get_by_role("button", name="解除好友")
        grant = f"delegation/grants/{visitor}"
        remove.click()
        user(grant, "PUT", {"schedule_detail_tier": "free_busy"})
        refresh()
        expect(dialog.locator(".danger")).to_be_disabled()
        close()

        expected = seed_sharing(user, other, friend, f"owner{width}")
        refresh()
        remove.click()
        rows = dialog.locator(".access-roster .access-person")
        expect(rows).to_have_count(len(expected))
        for title, (label, role) in expected.items():
            row = rows.filter(has_text=title)
            expect(row).to_contain_text(label)
            expect(row).to_contain_text(role)
        assert dialog.evaluate("e => e.scrollWidth <= e.clientWidth + 1")
        expect(dialog.get_by_role("checkbox")).to_be_checked()
        expect(dialog.locator(".danger")).to_be_enabled()
        capture("remaining-access")
        print(width, "only owned project, trip and standalone book remain, no virtual or linked duplicate", flush=True)

        def permission(tier):
            match = next(g for g in user()["delegation"]["grants"] if g["username"] == visitor)
            assert match["schedule_detail_tier"] == tier
            return match["version"]

        prior = permission("free_busy")
        user(grant, "PUT", {"schedule_detail_tier": "full"})
        refresh()
        expect(dialog.get_by_role("status")).to_contain_text("日历授权已更新")
        expect(dialog.locator(".danger")).to_be_disabled()
        expect(dialog.get_by_role("checkbox")).to_have_count(0)
        expect(rows).to_have_count(0)
        assert permission("full") != prior
        capture("calendar-changed")
        close()

        # A grant can change after the click, before the server handles the request.
        remove.click()
        expect(rows).to_have_count(len(expected))
        prior = permission("full")
        held = []
        delete_url = base + f"/api/connections/friends/{friend['friendship_id']}?*"
        page.route(delete_url, lambda route: held.append(route), times=1)
        with page.expect_request(delete_url) as pending:
            dialog.locator(".danger").click()
        query = parse_qs(urlsplit(pending.value.url).query)
        assert query["expected_calendar_version"] == [prior] and query["revoke_calendar"] == ["true"]
        user(grant, "PUT", {"schedule_detail_tier": "free_busy"})
        with page.expect_response(delete_url) as rejected:
            held.pop().continue_()
        assert rejected.value.status == 409
        expect(dialog).to_have_count(0)
        assert permission("free_busy") != prior
        assert user()["connections"]["friends"][0]["friendship_id"] == friend["friendship_id"]
        print(width, "grant change disabled stale removal and in-flight revoke rejected with 409", flush=True)

        linked.get_by_role("button", name="编辑档案").click()
        notes.fill("Keep my draft")
        other("connections/friends/" + str(friend["friendship_id"]), "DELETE")
        refresh()
        expect(card(second)).to_be_visible()
        expect(save).to_be_disabled()
        expect(notes).to_have_value("Keep my draft")
        close()
        card(first).get_by_role("button", name="删除").click()
        dialog.locator(".danger").click()
        expect(card(first)).to_have_count(0)
        assert not errors, errors
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
        print(width, "stale delete, bind, revoked friend and fresh delete passed", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--dist", type=Path, default=Path(os.getenv("ORBIT_ACCEPTANCE_DIST", ROOT / "web/dist")))
    parser.add_argument("--observe", action="store_true")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="orbit-contacts-") as folder, server(args.dist, Path(folder)) as base, \
            sync_playwright() as pw, closing(pw.chromium.launch(channel="chrome", headless=True)) as browser:
        for viewport in [(1440, 900), (390, 844)]:
            verify(browser, base, *viewport, args.observe)
