"""Verify direct ledger membership in Chrome with an isolated database and synthetic users."""
from contextlib import ExitStack, closing
import os
from pathlib import Path
import secrets
from unittest.mock import patch

from playwright.sync_api import expect, sync_playwright

from ui_viewport_gate import _launch_browser, _start_ephemeral_orbit, _stop_ephemeral_orbit


def verify(browser, base, width, height):
    with ExitStack() as stack:
        owner, viewer, editor = [f"book{name}{width}" for name in ("host", "peer", "other")]
        clients = {}
        for user in (owner, viewer, editor):
            ctx = stack.enter_context(closing(browser.new_context(
                viewport={"width": width, "height": height}, is_mobile=width < 500, has_touch=width < 500,
                service_workers="block", reduced_motion="reduce", locale="zh-CN")))
            ctx.route("**/*", lambda route: route.continue_() if route.request.url.startswith(base + "/") else route.abort())
            auth = ctx.request.post(base + "/api/auth/register", data={
                "username": user, "display_name": "账本测试" if user == owner else "同名朋友",
                "password": secrets.token_urlsafe(24), "timezone": "Asia/Shanghai", "locale": "zh",
            })
            assert auth.ok, auth.status
            clients[user] = (ctx, {"X-Orbit-CSRF": auth.json()["csrf"]})

        def api(path="state", user=owner, method="GET", body=None, status=200):
            ctx, headers = clients[user]
            resp = ctx.request.fetch(base + "/api/" + path, method=method, headers=headers, data=body)
            assert resp.status == status, (path, resp.status)
            return resp.json()

        def create(path, **data):
            return api(path, owner, "POST", data, 201)

        for peer in (viewer, editor):
            create("connections/requests", username=peer)
            request = next(r for r in api(user=peer)["connections"]["incoming_requests"] if r["username"] == owner)
            api(f"connections/requests/{request['id']}/decide", peer, "POST", {"action": "accept"})
        create("connections/contacts", display_name="Guest Test", circle="travel", handle="private-handle",
               contact_hint="000000000", notes="private-note")
        first = create("ledgers", kind="shared", name="家庭账本")["id"]
        second = create("ledgers", kind="shared", name="聚餐账本")["id"]
        create(f"ledgers/{first}/participants", display_name=viewer, role="viewer")
        trip = create("projects", domain="trip", name="旅行测试", destination="京都", timezone="Asia/Tokyo",
                      start_date="2035-06-04", end_date="2035-06-06")["id"]
        initial = api()
        friends = {f["username"]: f["friendship_id"] for f in initial["connections"]["friends"]}
        linked = next(b for b in initial["ledgers"] if b["project_id"] == trip)
        page = clients[owner][0].new_page()
        writes, errors = [], []
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        page.on("request", lambda req: writes.append(req.url) if "/participants" in req.url and req.method != "GET" else None)
        page.set_default_timeout(6000)
        page.goto(base + "/#ledger")
        dialog = page.get_by_role("dialog")
        members = page.locator(".ledger-members")
        value = members.locator("input")
        role = members.get_by_role("button", name="访问权限")
        submit = members.locator("button[type=submit]")

        def capture(label):
            if folder := os.environ.get("ORBIT_ACCEPTANCE_DIR"):
                Path(folder).mkdir(parents=True, exist_ok=True)
                page.screenshot(path=str(Path(folder) / f"members-{width}-{label}.png"), animations="disabled")

        def open_book(title):
            page.locator(".ledger-book-toolbar .entity-pill").filter(has_text=title).click()
            page.get_by_role("button", name="成员与共享", exact=True).click()
            expect(dialog).to_contain_text(title)
            expect(value).to_have_value("")
            bounds = members.bounding_box()
            assert bounds and bounds["x"] >= 0 and bounds["x"] + bounds["width"] <= width + 1
            assert members.evaluate("el => el.scrollWidth <= el.clientWidth + 1")

        def choose(user):
            members.locator(".conn-quick-chip").filter(has_text=f"@{user}").click()
            expect(value).to_have_value(user)
            expect(role).to_have_text("查看者")

        def edit():
            role.click()
            page.get_by_role("option", name="编辑者").click()
            expect(members).to_contain_text("编辑者还能修改内容")

        def confirm(payload, status=201):
            count = len(writes)
            version = next(b["members_version"] for b in api()["ledgers"] if b["id"] == second)
            payload = {**payload, "members_version": version}
            with page.expect_response(f"{base}/api/ledgers/{second}/participants") as response:
                submit.click()
            assert response.value.status == status and response.value.request.post_data_json == payload
            assert len(writes) == count + 1
            expect(value).to_be_enabled()
            if status == 201:
                expect(value).to_have_value("")

        open_book("家庭账本")
        choose(viewer)
        expect(submit).to_be_disabled()
        expect(members.get_by_role("alert")).to_contain_text("尚未授予账号访问权限")
        choose(editor)
        edit()
        dialog.get_by_role("button", name="关闭").click()
        open_book("聚餐账本")
        expect(role).to_have_text("查看者")
        choose(editor)
        edit()
        choose(viewer)
        assert not writes
        capture("review")
        confirm({"username": viewer, "role": "viewer", "friendship_id": friends[viewer]})
        expect(members.locator(".ledger-balance-row", has_text=viewer)).to_contain_text("查看者")
        api(f"ledgers/{second}/entries", viewer, "POST", {"title": "禁止写入", "amount": 5, "payer_key": viewer}, 403)
        value.fill("@" + viewer)
        expect(submit).to_be_disabled()
        expect(members.get_by_role("alert")).to_contain_text("已是成员")
        choose(editor)
        edit()
        capture("editor")
        confirm({"username": editor, "role": "editor", "friendship_id": friends[editor]})
        expect(members.locator(".ledger-balance-row", has_text=editor)).to_contain_text("编辑者")
        expect(role).to_have_text("查看者")
        value.fill("@unknownaccount")
        confirm({"username": "unknownaccount", "role": "viewer"}, 404)
        expect(members.get_by_role("alert")).to_contain_text("未找到该账号")
        expect(value).to_have_value("@unknownaccount")
        members.get_by_role("tab", name="仅分账").click()
        expect(role).to_have_count(0)
        value.fill("同名朋友")
        expect(submit).to_be_disabled()
        members.locator(".conn-quick-chip.is-external").click()
        expect(value).to_have_value("Guest Test")
        assert len(writes) == 3
        capture("guest")
        confirm({"display_name": "Guest Test", "role": "viewer", "require_new": True})
        expect(members.locator(".ledger-balance-row", has_text="Guest Test")).to_contain_text("仅分账")
        value.fill(" guest  TEST ")
        expect(submit).to_be_disabled()
        expect(members.get_by_role("alert")).to_contain_text("同名成员")

        def register_elsewhere(route):
            create(f"ledgers/{second}/participants", display_name="另一设备", role="viewer")
            route.continue_()

        value.fill("另一设备")
        page.route(f"{base}/api/ledgers/{second}/participants", register_elsewhere, times=1)
        confirm({"display_name": "另一设备", "role": "viewer", "require_new": True}, 409)
        expect(members.get_by_role("alert")).to_contain_text("同名成员")
        expect(members.locator(".ledger-balance-row", has_text="另一设备")).to_have_count(1)
        expect(submit).to_be_disabled()
        capture("duplicate")
        dialog.get_by_role("button", name="关闭").click()
        open_book(linked["name"]["zh"])
        expect(members).to_contain_text("同行账本跟随行程权限")
        expect(role).to_have_count(0)
        expect(members.get_by_role("tab", name="Orbit 账号")).to_have_count(0)
        expect(members.locator(".conn-quick-chip:not(.is-external)")).to_have_count(0)
        capture("trip")
        for who in (viewer, editor):
            books = {b["id"] for b in api(user=who)["ledgers"]}
            assert second in books and not {first, linked["id"]}.intersection(books)
        assert len(writes) == 5 and not errors, (writes, errors)
        reader = clients[viewer][0].new_page()
        reader.goto(base + "/#ledger")
        reader.locator(".ledger-book-toolbar .entity-pill").filter(has_text="聚餐账本").click()
        reader.get_by_role("button", name="成员与共享", exact=True).click()
        expect(reader.locator(".ledger-members")).to_contain_text("查看者")
        expect(reader.locator(".ledger-members form, .ledger-members .icon-btn")).to_have_count(0)
        # Simulate a friendship being revoked after review, immediately before the write.
        dialog.get_by_role("button", name="关闭").click()
        open_book("家庭账本")
        choose(editor)
        edit()

        def revoke(route):
            api(f"connections/friends/{friends[editor]}", editor, "DELETE")
            route.continue_()

        path = f"{base}/api/ledgers/{first}/participants"
        page.route(path, revoke, times=1)
        with page.expect_response(path) as response:
            submit.click()
        assert response.value.status == 409
        expect(members.get_by_role("alert")).to_contain_text("联系人或权限已变更")
        expect(role).to_have_text("查看者")
        expect(submit).to_be_disabled()
        assert all(book["id"] != first for book in api(user=editor)["ledgers"])
        assert len(writes) == 6 and not errors, (writes, errors)
        remove = dialog.get_by_role("button", name="删除账本")
        remove.click()
        review = dialog.get_by_role("group", name="删除账本")
        expect(review).to_contain_text("家庭账本")
        capture("remove")
        review.get_by_role("button", name="取消").click()
        assert any(b["id"] == first for b in api()["ledgers"])
        remove.click()
        review.get_by_role("button", name="移入垃圾站").click()
        undo = page.locator(".toast-undo")
        expect(undo).to_be_visible()
        assert not any(b["id"] == first for b in api()["ledgers"])
        undo.click()
        expect(page.locator(".ledger-book-toolbar .entity-pill").filter(has_text="家庭账本")).to_be_visible()
        assert any(b["name"]["zh"] == "家庭账本" for b in api()["ledgers"])
        # Editing expenses and inviting other accounts have separate scopes.
        writer = clients[editor][0].new_page()
        writer.goto(base + "/#ledger")
        writer.locator(".ledger-book-toolbar .entity-pill").filter(has_text="聚餐账本").click()
        writer.get_by_role("button", name="成员与共享", exact=True).click()
        allowed = writer.locator(".ledger-members")
        expect(allowed).to_contain_text("账本所有者")
        expect(allowed.get_by_role("tab", name="Orbit 账号")).to_have_count(0)
        expect(allowed.locator(".icon-btn")).to_have_count(0)
        allowed.locator("input").fill("临时分账")
        allowed.locator("button[type=submit]").click()
        expect(allowed.locator(".ledger-balance-row", has_text="临时分账")).to_be_visible()

        page.reload()
        open_book("聚餐账本")
        expect(members.locator(".ledger-balance-row", has_text="临时分账")).to_be_visible()
        row = members.locator(".ledger-balance-row", has_text=viewer)
        ask = members.locator(".access-review")
        row.locator(".icon-btn").click()
        expect(ask).to_contain_text("该账号将无法再查看账本")
        ask.get_by_role("button", name="取消").click()
        assert any(b["id"] == second for b in api(user=viewer)["ledgers"])
        row.locator(".icon-btn").click()
        version = next(b["members_version"] for b in api()["ledgers"] if b["id"] == second)
        ask.scroll_into_view_if_needed()
        capture("revoke")
        endpoint = f"ledgers/{second}/participants"
        with page.expect_response(lambda r: r.request.method == "DELETE" and f"/{endpoint}/{viewer}?" in r.url) as deleted:
            ask.get_by_role("button", name="确认移除").click()
        assert deleted.value.status == 200 and "members_version=" + version in deleted.value.url
        expect(row).to_have_count(0)
        api(endpoint, editor, "POST", {"username": viewer, "role": "editor"}, 403)
        assert all(b["id"] != second for b in api(user=viewer)["ledgers"])
        assert any(b["id"] == second for b in api(user=editor)["ledgers"])
        assert not errors
        print(f"{width}x{height} passed direct account, guest, role, duplicate, error, trip access, cancellation and owner-only revocation checks", flush=True)


if __name__ == "__main__":
    clean = {k: os.environ[k] for k in ("PATH", "LANG", "HOME", "TMPDIR") if k in os.environ}
    with patch.dict(os.environ, dict(clean, PYTHONDONTWRITEBYTECODE="1", ORBIT_HEARTBEAT_SEC="0"), clear=True):
        origin, process, tmpdir = _start_ephemeral_orbit()
    try:
        with sync_playwright() as pw, closing(_launch_browser(pw)) as chrome:
            for dimensions in ((390, 844), (1440, 900)):
                verify(chrome, origin, *dimensions)
    finally:
        _stop_ephemeral_orbit(process, tmpdir)
