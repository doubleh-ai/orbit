"""Real isolated sign-ins, lost responses, and on-demand booking history.

Run .venv/bin/python scripts/verify_booking_history.py with a local web build.
No connected accounts. The reader has an independent browser session and cache.
"""
from contextlib import closing
from datetime import date, timedelta
import os
from pathlib import Path
import re
import secrets
import tempfile

from playwright.sync_api import expect, sync_playwright

from verify_attachment_review import IMAGE, STAY
from verify_workspace_sync import ROOT, server


def exercise(writer, reader, origin, width):
    en = width == 1440
    credentials = {"username": f"traveler{width}", "password": secrets.token_urlsafe(24), "locale": "en" if en else "zh"}
    first = writer.request.post(origin + "/api/auth/register", data=credentials)
    assert first.ok, first.status
    csrf = {"X-Orbit-CSRF": first.json()["csrf"]}
    account = reader.request.post(origin + "/api/auth/login", data=credentials)
    assert account.ok and account.json()["csrf"] != first.json()["csrf"]
    state = origin + "/api/state"
    assert writer.request.patch(origin + "/api/me/preferences", headers=csrf, data={
        "skin": "minimal" if en else "companion", "theme": "dark" if en else "light",
    }).ok
    start = date.fromisoformat(writer.request.get(state).json()["today"])
    trip = writer.request.post(origin + "/api/projects", data={
        "name": "Weekend getaway" if en else "湖畔周末", "domain": "trip", "timezone": "Asia/Shanghai",
        "start_date": start.isoformat(), "end_date": (start + timedelta(days=5)).isoformat(),
    }, headers=csrf).json()["id"]
    base = f"{origin}/api/trips/{trip}/ingest/"
    submitted, history, errors = [], [], []

    def guard(route):
        url = route.request.url
        if not url.startswith(origin + "/"):
            return route.abort()
        # Every workspace reads its own chat job queue on mount. Only permit that read.
        if route.request.method == "GET" and url == origin + "/api/chat/jobs":
            return route.continue_()
        if re.search(r"/api/(?:notifications/test-|pwa/push/|chat/)", url):
            errors.append((route.request.method, url.split("?")[0][len(origin):]))
            return route.abort()
        route.continue_()

    def page(context):
        context.route("**/*", guard)
        p = context.new_page()
        p.set_default_timeout(9000)
        p.on("pageerror", lambda e: errors.append(str(e)))
        p.on("request", lambda r: submitted.append(r.post_data_json) if r.url == base + "commit-batch" else None)
        p.on("request", lambda r: history.append(r.url) if r.url == base + "recent" else None)
        p.goto(origin + "/#trips")
        expect(opener(p)).to_be_visible()
        return p

    def opener(p):
        return p.get_by_role("button", name="Import booking" if en else "智能导入订单", exact=True)

    def hit(button):
        button.click() if en else button.tap()

    def capture(p, tag):
        if folder := os.getenv("ORBIT_ACCEPTANCE_DIR"):
            Path(folder).mkdir(parents=True, exist_ok=True)
            p.screenshot(path=Path(folder) / f"{width}-{tag}.png", animations="disabled")

    def parse(text):
        hit(opener(w))
        dialog.locator("textarea").first.fill(text)
        with w.expect_response(base + "parse") as parsed:
            hit(dialog.get_by_role("button", name="Parse preview" if en else "智能解析预览"))
        assert parsed.value.ok and parsed.value.json()["audience_version"]
        expect(dialog.locator(".draft-box")).to_have_count(1)

    w, r = page(writer), page(reader)
    dialog = w.get_by_role("dialog")
    toggle = r.locator(".recent-bookings-toggle")
    rows = r.locator(".recent-bookings-row")
    hit(opener(r))
    expect(toggle).to_be_visible()
    assert not history
    hit(toggle)
    expect(r.locator(".recent-bookings [role=status]")).to_contain_text("No imports" if en else "没有")
    hit(toggle)
    assert len(history) == 1

    parse(STAY)
    end = dialog.locator('.draft-box input[type=number]').last
    end.fill("2")
    add = dialog.get_by_role("button", name="Add to trip" if en else "确认写入行程", exact=True)
    expect(add).to_be_disabled()
    end.fill("4")
    expect(add).to_be_enabled()
    expect(dialog).to_contain_text((start + timedelta(days=3)).isoformat())
    dialog.locator(".draft-box input").first.fill("SR-773")
    add.scroll_into_view_if_needed()
    capture(w, "dates")

    def lose_reply(route):
        reply = route.fetch()
        assert reply.status == 201
        route.abort("failed")

    w.route(base + "commit-batch", lose_reply, times=1)
    with w.expect_response(origin + "/api/creation-receipts/status") as checked:
        hit(add)
    result = checked.value.json()
    assert result["status"] == "saved" and len(result["ids"]) == 1
    expect(dialog).to_be_hidden()
    assert len(submitted) == 1
    assert not w.evaluate("Object.keys(localStorage).some(k => k.startsWith('orbit.save.pending.'))")
    print(width, "PASS invalid checkout blocked, lost commit reconciled by read, one write", flush=True)

    hit(opener(w))
    note = "给自己留一条便签，只把凭证存起来"
    dialog.locator("textarea").first.fill(note)
    dialog.locator('input[type=file]').first.set_input_files(IMAGE)
    with w.expect_response(base + "parse"):
        hit(dialog.locator("button.primary").last)
    save_file = dialog.get_by_role("button", name="Save file only" if en else "只存凭证", exact=True)
    w.route(base + "commit-batch", lose_reply, times=1)
    w.route(origin + "/api/creation-receipts/status", lambda route: route.abort("failed"), times=1)
    hit(save_file)
    expect(dialog.get_by_role("alert")).to_be_visible()
    assert not submitted[-1]["items"] and note not in str(submitted[-1])
    w.reload()
    pending = w.locator(".save-recovery[data-result=saved]")
    expect(pending).to_contain_text("Quick import" if en else "快捷导入")
    capture(w, "private-note")
    w.reload()
    expect(pending).to_be_visible()
    assert w.evaluate("""async () => {
      const db = await new Promise(resolve => {
        const req = indexedDB.open("orbit.private-input");
        req.onsuccess = () => resolve(req.result);
      });
      const rows = db.transaction("inbox").objectStore("inbox").getAll();
      return new Promise(resolve => { rows.onsuccess = () => resolve(rows.result.map(r => r.text)); });
    }""") == [note]
    assert not w.evaluate("text => Object.values(localStorage).some(v => v.includes(text))", note)
    hit(pending.locator("button").last)
    expect(pending).to_be_hidden()
    print(width, "PASS direct file-only interruption retained exactly one private draft across two reloads", flush=True)
    assert len(submitted) == 2
    assert len(history) == 1
    expect(r.locator(".save-recovery")).to_have_count(0)
    r.route(base + "recent", lambda route: route.abort("failed"), times=1)
    hit(toggle)
    retry = r.locator(".recent-bookings [role=alert] button")
    expect(retry).to_be_visible()
    capture(r, "retry")
    with r.expect_response(base + "recent") as lookup:
        hit(retry)
    assert lookup.value.ok and "no-store" in lookup.value.headers["cache-control"]
    assert "request_id" not in lookup.value.text()
    expect(rows).to_have_count(2)
    expect(rows.first).to_contain_text(IMAGE["name"])
    expect(rows.last).to_contain_text("湖畔酒店")
    rows.last.scroll_into_view_if_needed()
    for row in rows.all():
        assert row.evaluate("el=>el.scrollWidth <= el.clientWidth + 1")
        box = row.bounding_box()
        assert box["height"] >= 43 and 0 <= box["x"] and box["x"] + box["width"] <= width + 1
    capture(r, "recent")
    hit(rows.first)
    expect(r.locator(".trip-doc-preview-box a[download]")).to_have_attribute("download", IMAGE["name"])
    capture(r, "document")
    r.keyboard.press("Escape")
    expect(r.get_by_role("dialog")).to_have_count(0)
    hit(opener(r))
    hit(toggle)
    hit(rows.last)
    card = r.locator(f'[data-trip-item-id="{result["ids"][0]}"]:focus')
    expect(card).to_be_visible()
    expect(card).to_contain_text("SR-773")
    capture(r, "located")
    assert len(submitted) == 2
    assert not r.evaluate("""async () => {
      for (const name of await caches.keys()) {
        const c = await caches.open(name);
        if ((await c.keys()).some(k => k.url.includes('/ingest/recent'))) return true;
      }
      return false;
    }""")
    # An access change between text review and submission cannot publish a stale order.
    parse(STAY.replace("702", "900"))
    with closing(reader.browser.new_context()) as guest:
        name = f"member{width}"
        assert guest.request.post(origin + "/api/auth/register", data={
            "username": name, "password": secrets.token_urlsafe(20),
        }).ok
        assert reader.request.post(origin + f"/api/projects/{trip}/members",
            headers={"X-Orbit-CSRF": account.json()["csrf"]}, data={"username": name, "role": "editor"}).ok
        assert guest.request.get(base + "recent").json() == {"imports": []}
    with w.expect_response(base + "commit-batch") as denied:
        hit(add)
    assert denied.value.status == 412
    expect(dialog.get_by_role("alert")).to_be_visible()
    expect(dialog.locator("textarea")).to_have_value(STAY.replace("702", "900"))
    assert len(writer.request.get(state).json()["trip_items"]) == 1
    capture(w, "changed")
    assert not errors, errors
    print(width, "PASS independent sign-in, retry, only my 2 records, original + precise item, no extra write, changed audience blocked", flush=True)


if __name__ == "__main__":
    dist = Path(os.getenv("ORBIT_ACCEPTANCE_DIST", ROOT / "web/dist"))
    with tempfile.TemporaryDirectory() as tmp, server(dist, Path(tmp)) as local, sync_playwright() as pw:
        with closing(pw.chromium.launch(channel="chrome", args=[
            "--disable-background-networking", "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1"
        ])) as browser:
            for width, height in [(390, 844), (1440, 900)]:
                opts = dict(viewport={"width": width, "height": height}, is_mobile=width < 500, has_touch=width < 500,
                            service_workers="block", reduced_motion="reduce", locale="zh-CN" if width < 500 else "en-US")
                with closing(browser.new_context(**opts)) as writer, closing(browser.new_context(**opts)) as reader:
                    exercise(writer, reader, local, width)
