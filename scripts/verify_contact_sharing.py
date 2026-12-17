"""Exercise ContactAccess in local Chrome against fresh, synthetic accounts only."""

from contextlib import ExitStack, closing
import os
from pathlib import Path
import re
import secrets
from unittest.mock import patch
from urllib.parse import urlsplit

from playwright.sync_api import expect, sync_playwright

from ui_viewport_gate import _launch_browser, _start_ephemeral_orbit, _stop_ephemeral_orbit


def verify(browser, base, width, height):
    with ExitStack() as stack:
        owner, peer, other = [f"share{name}{width}" for name in ("host", "friend", "other")]
        clients = {}
        for name in (owner, peer, other):
            context = stack.enter_context(closing(browser.new_context(
                viewport={"width": width, "height": height}, is_mobile=width < 500, has_touch=width < 500,
                service_workers="block", reduced_motion="reduce", locale="zh-CN")))
            context.route("**/*", lambda route: route.continue_() if route.request.url.startswith(base + "/") else route.abort())
            auth = context.request.post(base + "/api/auth/register", data={
                "username": name, "display_name": "测试主人" if name == owner else "林晓",
                "password": secrets.token_urlsafe(24), "timezone": "Asia/Shanghai", "locale": "zh",
            })
            assert auth.ok, auth.status
            clients[name] = (context, {"X-Orbit-CSRF": auth.json()["csrf"]})

        def api(who, path, method="GET", body=None, expected=200):
            context, headers = clients[who]
            result = context.request.fetch(base + "/api/" + path, method=method, headers=headers, data=body)
            assert result.status == expected, (method, path, result.status)
            return result.json()

        def create(path, **body):
            return api(owner, path, "POST", body, 201)

        def row(state, collection, item_id):
            return next(item for item in state[collection] if item["id"] == item_id)

        for name in (peer, other):
            create("connections/requests", username=name)
            incoming = api(name, "state")["connections"]["incoming_requests"]
            request = next(item for item in incoming if item["username"] == owner)
            api(name, f"connections/requests/{request['id']}/decide", "POST", {"action": "accept"})
        private_handle = f"@private{width}" if width > 500 else ""
        external = create("connections/contacts", display_name="林晓", circle="travel", handle=private_handle,
                          contact_hint="00000000000", notes="private-reminder")["contact"]["id"]
        trips = [create("projects", domain="trip", name="同名行程", destination=dest, timezone="Asia/Tokyo",
                        start_date="2035-06-04", end_date="2035-06-06")["id"] for dest in ("京都", "东京")]
        books = [create("ledgers", kind="shared", name="同名账本")["id"] for _ in trips]
        for i, book in enumerate(books):
            create(f"ledgers/{book}/entries", title=f"标记账本{i}", amount=12, payer_key=owner)
        initial = api(owner, "state")
        linked = [next(b["id"] for b in initial["ledgers"] if b["project_id"] == tid) for tid in trips]
        friend = next(f for f in initial["connections"]["friends"] if f["username"] == peer)
        writes, errors = [], []
        page = clients[owner][0].new_page()
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.set_default_timeout(6500)

        def track(request):
            path = urlsplit(request.url).path
            if request.method != "GET" and path.startswith(("/api/projects/", "/api/trips/", "/api/ledgers/", "/api/connections/")):
                writes.append((request.method, path))

        page.on("request", track)
        review = page.locator(".conn-review")
        confirm = review.locator("button.primary")
        role = review.get_by_role("button", name="访问权限")
        trip_choice = review.get_by_role("button", name="选择行程")
        book_choice = review.get_by_role("button", name="选择账本")
        friend_card = page.locator('.conn-person-card[data-kind="friend"]').filter(has_text="@" + peer)
        external_card = page.locator(f'.conn-person-card[data-contact-id="{external}"]')

        def capture(label):
            if folder := os.environ.get("ORBIT_ACCEPTANCE_DIR"):
                Path(folder).mkdir(parents=True, exist_ok=True)
                page.screenshot(path=str(Path(folder) / f"sharing-{width}-{label}.png"), animations="disabled")

        def open_review(card, trip):
            if not page.url.endswith("#connections"):
                page.goto(base + "/#connections")
            expect(page.locator('.conn-person-card[data-kind="friend"]')).to_have_count(2)
            card.get_by_role("button", name="拉入行程" if trip else "拉入账本").click()
            expect(review).to_contain_text("林晓")
            if card is friend_card:
                expect(review).to_contain_text("@" + peer)
            expect(trip_choice if trip else book_choice).to_have_text("选择行程" if trip else "选择账本")
            expect(confirm).to_be_disabled()
            expect(role).to_have_count(0)

        def choose(control, item_id):
            control.click()
            option = page.get_by_role("option", name=re.compile(rf"#{item_id}$"))
            expect(option).to_be_visible()
            option.click()
            expect(control).to_contain_text(f"#{item_id}")

        def post(path, payload):
            table, key, _ = path.split("/")
            payload = {**payload, "members_version": row(api(owner, "state"), table, int(key))["members_version"]}
            with page.expect_response(base + "/api/" + path) as sent:
                confirm.click()
            response = sent.value
            assert response.status == 201 and response.request.method == "POST", (path, response.status, response.text())
            assert response.request.post_data_json == payload, response.request.post_data_json
            expect(review).to_have_count(0)

        def cancel():
            review.get_by_role("button", name="取消").click()
            expect(review).to_have_count(0)

        def check_book_read_only(book_id):
            book = row(api(peer, "state"), "ledgers", book_id)
            members = [m for m in book["participants"] if m["user_id"] == friend["user_id"]]
            assert len(members) == 1 and members[0]["role"] == "viewer" and not book["is_owner"]
            api(peer, f"ledgers/{book_id}/entries", "POST", {"title": "禁止新增", "amount": 6, "payer_key": peer}, 403)

        # Choose the wrong target, change permissions, cancel. On a fresh attempt
        # switching between two identically named targets must reset edit access.
        accepted = []
        for trip, targets, picker in [(True, trips, trip_choice), (False, books, book_choice)]:
            landmark = "trip" if trip else "ledger"
            path = f"projects/{targets[1]}/members" if trip else f"ledgers/{targets[1]}/participants"
            open_review(friend_card, trip)
            choose(picker, targets[0])
            expect(role).to_have_text("查看者")
            role.click()
            page.get_by_role("option", name="编辑者").click()
            expect(review).to_contain_text("编辑者还能修改内容")
            cancel()
            assert writes == accepted, writes
            open_review(friend_card, trip)
            choose(picker, targets[0])
            expect(role).to_have_text("查看者")
            role.click()
            page.get_by_role("option", name="编辑者").click()
            choose(picker, targets[1])
            expect(role).to_have_text("查看者")
            expect(review).to_contain_text("同行账本" if trip else "以前的收支和备注")
            capture(landmark)
            post(path, {"friendship_id": friend["friendship_id"], "username": peer, "role": "viewer"})
            accepted.append(("POST", "/api/" + path))
            page.wait_for_url("**/#trips" if trip else "**/#ledger")
            if trip:
                expect(page.locator(".trip-journey")).to_contain_text("东京")
                project = row(api(peer, "state"), "projects", targets[1])
                assert project["role"] == "viewer"
                api(peer, f"projects/{targets[1]}", "PATCH", {"destination": "不可更改"}, 403)
                check_book_read_only(linked[1])
            else:
                expect(page.get_by_text("标记账本1", exact=True).first).to_be_visible()
                check_book_read_only(targets[1])

            open_review(friend_card, trip)
            choose(picker, targets[1])
            expect(role).to_have_count(0)
            expect(review).to_contain_text("已是成员")
            expect(confirm).to_have_text("去查看")
            confirm.click()
            page.wait_for_url("**/#trips" if trip else "**/#ledger")
            assert writes == accepted, writes

        # A linked ledger alone must not grant access to its whole trip.
        open_review(friend_card, False)
        choose(book_choice, linked[0])
        expect(confirm).to_have_text("检查行程权限")
        confirm.click()
        expect(trip_choice).to_contain_text(f"#{trips[0]}")
        expect(role).to_have_text("查看者")
        cancel()
        assert writes == accepted, writes

        # External contacts may preview sharing, but never enable it by selecting a trip.
        hub = f"trips/{trips[0]}/hub"
        before = api(owner, hub)["coop"]
        assert not before["enabled"]
        open_review(external_card, True)
        choose(trip_choice, trips[0])
        expect(review).to_contain_text("不会开启链接")
        confirm.click()
        chooser = page.get_by_role("dialog", name="分享行程")
        expect(chooser).to_contain_text("同名行程")
        expect(page.locator(".trip-journey")).to_contain_text("京都")
        capture("external-share")
        assert api(owner, hub)["coop"] == before and writes == accepted, writes

        # Adding a traveler from the co-op panel is distinct from granting account
        # access or enabling a public link. Only the chosen display name is shared.
        coop = page.get_by_role("dialog", name="多人行程共享与同行协作")
        switch = coop.get_by_role("switch", name="开启免注册同行共享链接")
        add = coop.locator(".conn-quick-chip.is-external").filter(has_text="林晓")

        def check_companion():
            expect(coop.locator(".access-person").filter(has_text="林晓")).to_have_count(1)
            expect(add).to_have_count(0)
            expect(switch).not_to_be_checked()
            expect(coop.locator(".trip-coop-url-box")).to_have_count(0)
            state = api(owner, "state")
            target = row(state, "projects", trips[0])
            assert [m["username"] for m in target["members"]] == [owner]
            assert len(target["companions"]) == 1
            traveler = target["companions"][0]
            assert traveler["is_external"] and traveler["display_name"] == "林晓"
            participants = row(state, "ledgers", linked[0])["participants"]
            matches = [p for p in participants if p["display_name"] == "林晓"]
            assert len(matches) == 1 and matches[0]["is_virtual"] and matches[0]["user_id"] is None
            assert all(marker not in str((target, participants)) for marker in ("@private", "00000000000", "private-reminder"))
            assert not row(state, "projects", trips[1])["companions"]
            assert api(owner, hub)["coop"] == before and writes == accepted, writes

        chooser.get_by_role("button", name="同行共享").click()
        expect(switch).not_to_be_checked()
        # A platform friend click must fill, not send, the invitation.
        coop.locator(".conn-quick-chip").filter(has_text="@" + other).click()
        invite = coop.locator(".trip-coop-invite-row input")
        expect(invite).to_have_value(other)
        expect(coop.locator(".trip-coop-invite-row").get_by_role("button", name="邀请平台内同行成员")).to_have_text("查看者")
        invite.clear()
        ask = coop.locator(".conn-companion-review")
        expect(add).to_be_enabled()
        add.click()
        expect(ask.locator("input")).to_have_value("林晓")
        ask.locator("input").fill("未确认名字")
        ask.get_by_role("button", name="取消").click()
        expect(ask).to_have_count(0)
        assert writes == accepted and not row(api(owner, "state"), "projects", trips[0])["companions"]
        add.click()
        expect(ask.locator("input")).to_have_value("林晓")
        capture("companion-review")
        if os.environ.get("ORBIT_ACCEPTANCE_DIR"):
            expect(page.locator(".toast")).to_be_hidden()
            capture("companion-ready")
        path = f"/api/trips/{trips[0]}/companions"
        version = row(api(owner, "state"), "projects", trips[0])["members_version"]
        with page.expect_response(base + path) as posted:
            ask.get_by_role("button", name="添加同行人").click()
        payload = posted.value.request.post_data_json
        assert posted.value.status == 201 and payload == {"display_name": "林晓", "require_new": True, "members_version": version}
        accepted.append(("POST", path))
        check_companion()
        # A second tab with the original stale form must also be stopped server-side.
        api(owner, f"trips/{trips[0]}/companions", "POST", payload, 409)
        capture("external-companion")
        coop.get_by_role("button", name="关闭").click()
        page.reload()
        expect(page.locator(".trip-journey")).to_contain_text("京都")
        expect(chooser).to_have_count(0)
        page.locator(".trip-journey").get_by_role("button", name="分享", exact=True).click()
        chooser.get_by_role("button", name="同行共享").click()
        check_companion()
        coop.get_by_role("button", name="关闭").click()

        # A contact matching an existing member's name needs a distinct label.
        open_review(external_card, False)
        choose(book_choice, books[1])
        expect(review.get_by_role("alert")).to_contain_text("同名成员")
        expect(confirm).to_be_disabled()
        expect(review).to_contain_text("无法登录查看")
        label = "林晓（外部）"
        review.locator("input").fill(label)
        expect(role).to_have_count(0)
        capture("virtual")
        path = f"ledgers/{books[1]}/participants"
        post(path, {"display_name": label, "role": "viewer", "require_new": True})
        accepted.append(("POST", "/api/" + path))
        page.wait_for_url("**/#ledger")
        page.reload()
        expect(page.get_by_text("标记账本1", exact=True).first).to_be_visible()
        state = api(owner, "state")
        virtual = [m for m in row(state, "ledgers", books[1])["participants"] if m["display_name"] == label]
        assert len(virtual) == 1 and virtual[0]["is_virtual"] and virtual[0]["user_id"] is None
        assert [m["username"] for m in row(state, "projects", trips[1])["members"]].count(peer) == 1
        check_book_read_only(books[1])
        for name, hidden_projects, hidden_books in ((peer, trips[:1], [books[0], linked[0]]), (other, trips, books + linked)):
            state = api(name, "state")
            assert not set(hidden_projects).intersection(p["id"] for p in state["projects"])
            assert not set(hidden_books).intersection(b["id"] for b in state["ledgers"])
        assert writes == accepted and not errors, (writes, errors)
        print(f"{width}x{height}: target selection, access, cancellation, duplicate and external sharing passed", flush=True)


if __name__ == "__main__":
    clean = {k: os.environ[k] for k in ("PATH", "LANG", "HOME", "TMPDIR") if k in os.environ}
    with patch.dict(os.environ, dict(clean, PYTHONDONTWRITEBYTECODE="1", ORBIT_HEARTBEAT_SEC="0"), clear=True):
        origin, process, directory = _start_ephemeral_orbit()
    try:
        with sync_playwright() as pw, closing(_launch_browser(pw)) as chrome:
            for dimensions in [(390, 844), (1440, 900)]:
                verify(chrome, origin, *dimensions)
    finally:
        _stop_ephemeral_orbit(process, directory)
