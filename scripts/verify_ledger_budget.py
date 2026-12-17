"""Create small ledger budgets and recover lost receipts in a throwaway Orbit."""

from contextlib import closing
import os
from pathlib import Path
import secrets
import tempfile

from playwright.sync_api import expect, sync_playwright

from verify_workspace_sync import ROOT, server


def exercise(ctx, origin, width, observe):
    mobile = width == 390
    lang = "zh" if mobile else "en"
    auth = ctx.request.post(origin + "/api/auth/register", data={
        "username": f"budget{width}", "password": secrets.token_urlsafe(24), "locale": lang,
    })
    assert auth.ok
    assert ctx.request.patch(origin + "/api/me/preferences", headers={"X-Orbit-CSRF": auth.json()["csrf"]},
                             data={"skin": "minimal" if mobile else "companion", "theme": "light"}).ok

    def books():
        state = ctx.request.get(origin + "/api/state")
        assert state.ok
        return {row["id"]: (row["name"][lang], row["monthly_budget"]) for row in state.json()["ledgers"]}

    initial = books()
    page = ctx.new_page()
    page.set_default_timeout(7000)
    errors, posts, held = [], [], []
    endpoint = origin + "/api/ledgers"
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.on("request", lambda r: posts.append(r.post_data_json) if r.url == endpoint and r.method == "POST" else None)
    page.goto(origin + "/#ledger", wait_until="domcontentloaded")
    new_book = page.locator(".ledger-book-toolbar .entity-switcher-tools .primary")
    dialog = page.get_by_role("dialog")
    title = dialog.locator("input").first
    budget = dialog.locator("input").last
    submit = dialog.locator("button[type=submit]")
    active = page.locator('.ledger-book-toolbar .entity-pill[data-active=true] .entity-pill-name')
    label = "日常开支" if mobile else "Groceries"
    extra = "周末采购" if mobile else "Weekend shopping"

    def press(button):
        button.tap() if mobile else button.click()

    def shot(name):
        panel = dialog if dialog.is_visible() else page.locator(".ledger-cabin")
        assert panel.evaluate("el => el.scrollWidth<=el.clientWidth+1")
        if folder := os.getenv("ORBIT_ACCEPTANCE_DIR"):
            Path(folder).mkdir(exist_ok=True, parents=True)
            page.screenshot(path=Path(folder) / f"{width}-{name}.png", animations="disabled")

    def result(name, value, currency="CNY"):
        expect(dialog).to_have_count(0)
        expect(active).to_have_text(name)
        expect(page.locator(".ledger-kpi-grid")).to_contain_text(f"{currency} {value:.2f}")
        shot(f"saved-{value}")

    press(new_book)
    title.fill(label)
    for value in (["20", "125.55", "125.555"] if observe else ["125.555"]):
        budget.fill(value)
        if submit.is_enabled():
            press(submit)
        expect(dialog).to_be_visible()
        assert not posts and books() == initial
        shot("invalid-" + value)
        print(width, value, "blocked", budget.evaluate("el=>el.validationMessage"), flush=True)

    # Delay delivery, not the write. Really click twice while the first
    # response is in flight, including a second tap at the same coordinates.
    amount = 100 if observe else 20
    budget.fill(str(amount))
    shot("first-input")

    def delay(route):
        reply = route.fetch()
        assert reply.ok, reply.status
        held.append((route, reply))

    page.route(endpoint, delay)
    expect(submit).to_be_enabled()
    submit.scroll_into_view_if_needed()
    box = submit.bounding_box()
    tap = page.touchscreen.tap if mobile else page.mouse.click
    for _ in range(2):
        tap(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
    page.wait_for_timeout(200)
    assert held
    for route, reply in held:
        route.fulfill(response=reply)
    page.unroute(endpoint, delay)
    result(label, amount)
    records = books()
    print(width, "double click", len(posts), "POSTs,", len(records) - len(initial), "created", flush=True)
    if not observe:
        assert len(posts) == 1 and len(records) == len(initial) + 1
        assert [v for k, v in records.items() if k not in initial] == [(label, amount)]

    # The database commit succeeds but the browser never receives the 201.
    amount = 200 if observe else 125.55
    press(new_book)
    title.fill(extra)
    budget.fill(str(amount))
    shot("decimal-input")
    committed = []

    def lose_response(route):
        response = route.fetch()
        assert response.status == 201, response.status
        committed.append(response.json()["id"])
        route.abort("connectionreset")

    page.route(endpoint, lose_response, times=1)
    page.route(endpoint + "/receipt", lambda r: r.abort("connectionreset"), times=1)
    offset = len(posts)
    with page.expect_event("requestfailed", predicate=lambda r: r.url == endpoint):
        press(submit)
    assert len(committed) == 1 and books()[committed[0]] == (extra, amount)
    if observe:
        page.wait_for_timeout(200)
    else:
        expect(dialog.get_by_role("alert")).to_be_visible()
    expect(title).to_have_value(extra)
    expect(budget).to_have_value(str(amount))
    shot("retry")
    press(submit)
    result(extra, amount)
    final = books()
    attempts = posts[offset:]
    print(width, "lost response and retry", len(attempts), "POSTs,", len(final) - len(records),
          "created, browser errors", errors, flush=True)
    if not observe:
        assert len(final) == len(initial) + 2 and final == {**records, committed[0]: (extra, amount)}
        assert len(attempts) in (1, 2)
        if len(attempts) == 2:
            assert attempts[0]["request_id"] == attempts[1]["request_id"]
        # If only the write response is lost, the read-only receipt must
        # resolve it without another tap or a second creation request.
        recovered = "通勤" if mobile else "Transit"
        press(new_book)
        title.fill(recovered)
        press(dialog.locator('[aria-haspopup="listbox"]'))
        press(page.get_by_role("option", name="CAD", exact=True))
        budget.fill("0.01")
        shot("cad-input")
        offset = len(posts)
        page.route(endpoint, lose_response, times=1)
        with page.expect_response(endpoint + "/receipt") as receipt:
            press(submit)
        assert receipt.value.ok and receipt.value.json()["id"] == committed[-1]
        result(recovered, 0.01, "CAD")
        assert len(posts) == offset + 1 and len(committed) == 2
        assert books() == {**final, committed[-1]: (recovered, 0.01)}

        # The same double interruption should survive a reload. Only an opaque
        # save reference is retained by the browser, never the submitted name.
        reopen = "家庭采购" if mobile else "Home shopping"
        press(new_book)
        title.fill(reopen)
        budget.fill("45.25")
        page.route(endpoint, lose_response, times=1)
        page.route(endpoint + "/receipt", lambda r: r.abort("connectionreset"), times=1)
        press(submit)
        expect(dialog.get_by_role("alert")).to_be_visible()
        assert not page.evaluate("""name => Object.keys(localStorage).filter(k=>k.startsWith('orbit.save.pending.'))
           .some(k=>localStorage.getItem(k).includes(name))""", reopen)
        page.reload()
        notice = page.locator(".save-recovery")
        expect(notice).to_have_attribute("data-result", "saved")
        expect(notice).to_contain_text(reopen)
        shot("reopen")
        press(notice.locator("button").first)
        expect(notice).to_be_hidden()
        result(reopen, 45.25)
        assert len(posts) == offset + 2 and len(books()) == len(final) + 2
        print(width, "PASS reload locates the stored ledger without replaying creation", flush=True)
        assert not errors
        print(width, "PASS invalid precision, double submit, lost reply, retry and automatic recovery,"
              " exact budgets CNY 20, CNY 125.55 and CAD 0.01", flush=True)


if __name__ == "__main__":
    dist = Path(os.getenv("ORBIT_ACCEPTANCE_DIST", ROOT / "web/dist"))
    with tempfile.TemporaryDirectory() as tmp, server(dist, Path(tmp)) as origin, sync_playwright() as pw, closing(
            pw.chromium.launch(channel="chrome", headless=True)) as browser:
        for w, h in ((1440, 900), (390, 844)):
            with closing(browser.new_context(viewport={"width": w, "height": h}, is_mobile=w < 500,
                         has_touch=w < 500, service_workers="block", reduced_motion="reduce")) as ctx:
                ctx.route("**/*", lambda r: r.continue_() if r.request.url.startswith(origin + "/") else r.abort())
                exercise(ctx, origin, w, bool(os.getenv("ORBIT_OBSERVE_BUDGET")))
