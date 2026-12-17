"""Check trip permissions, duplicate contacts and private handles in disposable Chrome accounts.

ORBIT_ACCEPTANCE_DIST selects a local build. ORBIT_ACCEPTANCE_DIR enables review screenshots.
Run scripts/verify_travel_contact_access.py [390,1440,430,1120] after building the frontend.
"""
from contextlib import ExitStack, closing
import os
from pathlib import Path
import secrets
import sys
from tempfile import TemporaryDirectory
from urllib.parse import urlencode, urlsplit

from playwright.sync_api import expect, sync_playwright

from verify_workspace_sync import ROOT, server


SIZES = {390: 844, 1440: 900, 430: 860, 1120: 860}
HOST = "travelerhub"
FIRST, SECOND = ("river_travel_account_partner_00" + c for c in "ab")
PRIVATE = "@private_booking_reference_on_the_road_marker29"
NOTE = "Only for June"
HINT = "00000000"


def entry_cards(tab, api, trip, press, pid, width, name):
    """A reusable travel alias must not be a key for a private Japan entry form."""
    mobile = width < 500
    sheet = tab.locator(".entry-helper")
    people = sheet.get_by_label("选择旅客" if mobile else "Traveler", exact=True)
    row = sheet.locator('[data-field="flight"]')
    value = row.locator(".jp-entry-value span")
    offline = sheet.get_by_role("button", name="打开离线副本" if mobile else "Open offline copy", exact=True)
    preview = tab.get_by_role("dialog")

    def open_sheet():
        press(tab.get_by_role("tab", name="备忘" if mobile else "Memo").filter(visible=True).first)
        press(sheet.get_by_role("button", name="准备资料" if mobile else "Prepare", exact=True))
        expect(people).to_be_visible()

    def center(node):
        node.evaluate("e => e.scrollIntoView({block:'center', behavior:'instant'})")
        tab.evaluate("() => new Promise(done => requestAnimationFrame(() => requestAnimationFrame(done)))")

    def choose(label):
        center(people)
        press(people)
        press(tab.get_by_role("option", name=label, exact=True))
        expect(people).to_have_text(label)

    def enter(code):
        center(value)
        press(value)
        row.locator("input").fill(code)
        press(row.get_by_role("button", name="完成填写" if mobile else "Done", exact=True))
        expect(value).to_have_text(code)

    def check_empty():
        expect(value).to_have_attribute("data-empty", "true")
        expect(offline).to_have_count(0)

    def close_preview():
        press(preview.get_by_role("button", name="关闭预览" if mobile else "Close preview", exact=True))
        expect(preview).to_have_count(0)

    def robin():
        return next(person for person in trip()["travelers"] if person["display_name"] == "Robin")

    old = robin()
    assert old["is_external"] and old["guest_id"]
    # Simulate the legacy one-per-trip copy whose traveler was never recorded.
    tab.evaluate("""([uid, pid]) => localStorage.setItem('orbit.entry.offline.v1.' + uid + '.' + pid,
        JSON.stringify({expiresAt: Date.now() + 600000, travel:{flight:'QA900'}}))""", [api()["user"]["id"], pid])
    open_sheet()
    check_empty()
    choose("Robin")
    check_empty()
    enter("QA901")
    press(sheet.get_by_role("button", name="大字单页预览" if mobile else "Large one-page preview"))
    press(preview.get_by_role("button", name="在此设备保存 7 天" if mobile else "Save on this device for 7 days"))
    expect(offline).to_have_count(1)
    close_preview()
    choose("Riverside")
    check_empty()
    tab.reload()
    open_sheet()
    check_empty()
    choose("Robin")
    expect(value).to_have_text("QA901")
    press(offline)
    expect(preview.locator('[data-portable-field="flight"] dd')).to_have_text("QA901")
    close_preview()

    path = f"trips/{pid}/companions"
    params = urlencode({"members_version": trip()["members_version"]})
    api(f"{path}/{old['username']}?{params}", method="DELETE")
    api(path, display_name="Robin", require_new=True, members_version=trip()["members_version"])
    new = robin()
    assert new["username"] == old["username"] and new["guest_id"] and new["guest_id"] != old["guest_id"]
    tab.evaluate("window.dispatchEvent(new Event('online'))")
    expect(sheet.get_by_role("alert")).to_be_visible()
    expect(sheet.locator(".jp-entry")).to_have_count(0)
    expect(sheet).not_to_contain_text("QA901")
    choose("Robin")
    check_empty()
    tab.reload()
    open_sheet()
    choose("Robin")
    check_empty()
    print(width, "same traveler restored, replaced traveler and legacy offline copy isolated", flush=True)

    # The two real accounts are intentionally granted access only after the
    # stale invitation tests. Their long usernames differ in the final letter.
    api("connections/requests", username=SECOND)
    request, = api(user=SECOND)["connections"]["incoming_requests"]
    api(f"connections/requests/{request['id']}/decide", user=SECOND, action="accept")
    friend = next(f for f in api()["connections"]["friends"] if f["username"] == SECOND)
    api(f"projects/{pid}/members", username=SECOND, role="viewer",
        friendship_id=friend["friendship_id"], members_version=trip()["members_version"])
    tab.reload()
    open_sheet()
    first, second = [f"{name} · @{user}" for user in (FIRST, SECOND)]
    center(people)
    press(people)
    for label in (first, second):
        option = tab.get_by_role("option", name=label, exact=True)
        expect(option).to_be_visible()
        assert option.evaluate("""e => [e,e.querySelector('span')].every(n =>
            n.scrollWidth <= n.clientWidth + 1 && n.scrollHeight <= n.clientHeight + 1 &&
            n.getBoundingClientRect().right <= innerWidth + 1)""")
    if folder := os.getenv("ORBIT_ACCEPTANCE_DIR"):
        tab.screenshot(path=Path(folder) / f"{width}-entry-travelers.png", animations="disabled")
    press(tab.get_by_role("option", name=first, exact=True))
    expect(people).to_have_text(first)
    check_empty()
    enter("QA902")
    choose(second)
    check_empty()
    choose(first)
    expect(value).to_have_text("QA902")
    assert all(code not in str(trip(FIRST)) for code in ("QA900", "QA901", "QA902"))
    print(width, "same-name account selector and separate Japan entry drafts passed", flush=True)


def exercise(stack, browser, origin, width):
    mobile = width < 500
    long_name = width in (430, 1120)
    name = "RiverAlexanderRepeatedLongNameWithoutGap" if long_name else "River"
    clients = {}
    for user in (HOST, FIRST, SECOND):
        ctx = stack.enter_context(closing(browser.new_context(
            viewport={"width": width, "height": SIZES[width]}, locale="zh-CN" if mobile else "en-US",
            is_mobile=mobile, has_touch=mobile, service_workers="block", reduced_motion="reduce")))
        login = ctx.request.post(origin + "/api/auth/register", data={
            "username": user, "password": secrets.token_urlsafe(24), "display_name": name if user != HOST else "June",
            "locale": "zh" if mobile else "en",
        })
        assert login.ok, login.status
        clients[user] = ctx, {"X-Orbit-CSRF": login.json()["csrf"]}
        ctx.route("**/*", lambda r: r.continue_() if r.request.url.startswith(origin + "/")
                  and not urlsplit(r.request.url).path.endswith("/radar") else r.abort())

    def api(path="state", user=HOST, method=None, **data):
        ctx, headers = clients[user]
        reply = ctx.request.fetch(origin + "/api/" + path, method=method or ("POST" if data else "GET"),
                                  headers=headers, data=data or None)
        assert reply.ok, (path, reply.status)
        return reply.json()

    for inviter, user in ((HOST, FIRST), (HOST, SECOND), (FIRST, SECOND)):
        api("connections/requests", user=inviter, username=user)
        request, = api(user=user)["connections"]["incoming_requests"]
        api(f"connections/requests/{request['id']}/decide", user=user, action="accept")
    initial = api()
    friends = {f["username"]: f["friendship_id"] for f in initial["connections"]["friends"]}
    pid = api("projects", name="Coast", domain="trip", timezone="Asia/Tokyo", destination="Tokyo",
              start_date=initial["today"], end_date=initial["today"])["id"]
    api("connections/contacts", display_name=name, handle=PRIVATE, notes=NOTE, contact_hint=HINT)
    members = origin + f"/api/projects/{pid}/members"
    companions = origin + f"/api/trips/{pid}/companions"
    errors, writes = [], []

    def trip(user=HOST):
        return next((p for p in api(user=user)["projects"] if p["id"] == pid), {})

    def page(cabin, user=HOST):
        tab = clients[user][0].new_page()
        tab.set_default_timeout(6000)
        tab.on("pageerror", lambda exc: errors.append(type(exc).__name__))
        tab.on("request", lambda r: writes.append(r.url) if r.method == "POST" and r.url in (members, companions) else None)
        tab.goto(origin + "/#" + cabin)
        return tab

    def press(node):
        node.tap() if mobile else node.click()

    def fits(nodes):
        bad = nodes.evaluate_all("""nodes => nodes.filter(el =>
            el.clientWidth && (el.scrollWidth > el.clientWidth + 1 ||
            el.getBoundingClientRect().left < -1 || el.getBoundingClientRect().right > innerWidth + 1)
            ).map(el => [el.className, el.clientWidth, el.scrollWidth])""")
        assert not bad, (width, bad)

    def start(tab):
        press(tab.get_by_role("button", name="添加同行人" if mobile else "Add Companion", exact=True).first)
        expect(tab.locator(".trip-track-add")).to_be_visible()
        fits(tab.locator(".modal, .conn-quick-picker, .conn-quick-chips, .conn-quick-chip, .conn-quick-chip small"))

    def confirm_invitation(event, key, role, version, status):
        reply = event.value
        body = reply.request.post_data_json
        assert reply.status == status, (reply.status, key)
        assert version and body["members_version"] == version
        assert (body["username"], body["role"], body["friendship_id"]) == (key, role, friends[key])

    contacts = page("connections")
    cards = contacts.locator('.conn-person-card[data-kind="friend"]')
    expect(cards).to_have_count(2)
    fits(contacts.locator(".conn-person-card, .conn-name-row, .conn-handle"))
    tab = page("trips")
    dialog = tab.get_by_role("dialog")
    review = dialog.locator(".trip-track-review")
    role = review.locator(".select-btn")
    confirm = review.locator(".btn.primary")
    manual = dialog.locator(".trip-track-add")
    external = dialog.locator(".conn-quick-chip.is-external").filter(has_text=PRIVATE)
    viewer, editor = ("查看者", "编辑者") if mobile else ("Viewer", "Editor")

    def pick(key):
        choice = dialog.locator(".conn-quick-chip:not(.is-external)").filter(has_text="@" + key)
        press(choice)
        expect(choice).to_have_attribute("aria-pressed", "true")
        expect(review).to_contain_text("@" + key)
        expect(review).to_contain_text("Coast")
        expect(role).to_have_text(viewer)
        expect(confirm).to_have_text("确认共享行程" if mobile else "Share trip")
        expect(confirm).to_be_enabled()
        fits(dialog.locator(".trip-track-review, .trip-track-review strong, .trip-track-review button"))

    def edit():
        press(role)
        press(tab.get_by_role("option", name=editor, exact=True))
        expect(role).to_have_text(editor)

    start(tab)
    pick(FIRST)
    edit()
    pick(SECOND)
    press(review.get_by_role("button", name="取消" if mobile else "Cancel", exact=True))
    expect(review).to_have_count(0)
    expect(manual.locator("input")).to_have_value("")
    tab.keyboard.press("Escape")
    expect(dialog).to_have_count(0)
    assert not writes and not trip(FIRST) and not trip(SECOND)

    # Delay exactly one outgoing invitation. A separate tab removes this
    # friendship after the click, before the server receives the request.
    start(tab)
    pick(SECOND)
    current = trip().get("members_version")
    pending = []
    tab.route(members, lambda route: pending.append(route), times=1)
    with tab.expect_request(members):
        press(confirm)
    expect(confirm).to_be_disabled()
    expect(role).to_be_disabled()
    target = cards.filter(has_text="@" + SECOND)
    press(target.get_by_role("button", name="解除好友" if mobile else "Remove Friend", exact=True))
    removal = contacts.get_by_role("dialog")
    expect(removal).to_contain_text("@" + SECOND)
    press(removal.locator("button.danger"))
    expect(target).to_have_count(0)
    assert [f["username"] for f in api()["connections"]["friends"]] == [FIRST]
    with tab.expect_response(members) as rejected:
        pending.pop().continue_()
    confirm_invitation(rejected, SECOND, "viewer", current, 409)
    expect(review.get_by_role("alert")).to_be_visible()
    expect(confirm).to_be_disabled()
    expect(dialog.locator(".conn-quick-chip").filter(has_text="@" + SECOND)).to_have_count(0)
    assert not trip(SECOND) and writes == [members]
    print(width, "stale friend denied, cancel and role reset passed", flush=True)

    pick(FIRST)
    if long_name:
        edit()
    if folder := os.getenv("ORBIT_ACCEPTANCE_DIR"):
        Path(folder).mkdir(parents=True, exist_ok=True)
        confirm.scroll_into_view_if_needed()
        tab.wait_for_timeout(300)
        tab.screenshot(path=Path(folder) / f"{width}-travel-review.png", animations="disabled")
    current = trip().get("members_version")
    with tab.expect_response(members) as saved:
        press(confirm)
    access = "editor" if long_name else "viewer"
    confirm_invitation(saved, FIRST, access, current, 201)
    expect(dialog).to_have_count(0)
    assert trip(FIRST)["role"] == access and not trip(SECOND)
    assert writes == [members, members]

    # The external namesake should never silently share their handle, or be
    # merged into the platform account with the same display name.
    start(tab)
    press(external)
    field = manual.locator("input")
    submit = manual.locator(".btn.primary")
    expect(field).to_have_value(name)
    expect(submit).to_have_text("只登记名字" if mobile else "Add name only")
    expect(manual.get_by_role("alert")).to_be_visible()
    expect(submit).to_be_disabled()
    field.fill(PRIVATE)
    expect(submit).to_be_disabled()
    assert writes == [members, members]
    field.fill("Riverside")
    current = trip()["members_version"]
    with tab.expect_response(companions) as outsider:
        press(submit)
    assert outsider.value.status == 201
    body = outsider.value.request.post_data_json
    assert body == {"display_name": "Riverside", "require_new": True, "members_version": current}
    expect(dialog).to_have_count(0)
    start(tab)
    field.fill("Robin")
    current = trip()["members_version"]
    with tab.expect_response(companions) as typed:
        press(submit)
    assert typed.value.status == 201
    assert typed.value.request.post_data_json == {"display_name": "Robin", "require_new": True, "members_version": current}
    expect(dialog).to_have_count(0)
    shared = api(user=FIRST)
    project = next(p for p in shared["projects"] if p["id"] == pid)
    book = next(b for b in shared["ledgers"] if b["project_id"] == pid)
    assert {m["username"] for m in project["members"]} == {HOST, FIRST}
    assert {c["display_name"] for c in project["companions"]} == {"Riverside", "Robin"}
    assert {p["display_name"] for p in book["participants"] if p["is_virtual"]} == {"Riverside", "Robin"}
    assert all(s not in str((body, project, book)) for s in (PRIVATE, PRIVATE[1:], NOTE, HINT))
    assert not api(f"trips/{pid}/hub")["coop"]["enabled"] and not trip(SECOND)
    if long_name:
        # The invited editor also knows the removed account. They cannot
        # invite it through this owner-only friend picker.
        editor_tab = page("trips", FIRST)
        start(editor_tab)
        expect(editor_tab.locator(".conn-quick-chip:not(.is-external)")).to_have_count(0)
    else:
        viewer_tab = page("trips", FIRST)
        expect(viewer_tab.locator(".trip-journey")).to_contain_text("Coast")
        expect(viewer_tab.locator(".trip-phone-add")).to_have_count(0)
    assert writes == [members, members, companions, companions] and not errors
    print(width, "confirmed", access, "and two private-safe companion records passed", flush=True)
    entry_cards(tab, api, trip, press, pid, width, name)
    assert writes == [members, members, companions, companions] and not errors, errors


if __name__ == "__main__":
    dist = Path(os.getenv("ORBIT_ACCEPTANCE_DIST", ROOT / "web/dist"))
    with sync_playwright() as pw, closing(pw.chromium.launch(channel="chrome", headless=True)) as browser:
        for width in map(int, (sys.argv[1] if len(sys.argv) > 1 else "390,1440,430,1120").split(",")):
            with TemporaryDirectory() as tmp, server(dist, Path(tmp)) as origin, ExitStack() as stack:
                exercise(stack, browser, origin, width)
