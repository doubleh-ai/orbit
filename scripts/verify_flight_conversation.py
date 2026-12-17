"""Cross-window Navi references with a real browser and isolated local data. No external search."""
from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import tempfile

from playwright.sync_api import expect, sync_playwright

from verify_workspace_sync import ROOT, server


def check_board_link(ctx, page, database, message_id, zh):
    """Replay a public board fixture in this run's isolated demo database."""
    url = "https://airport.example/Schedule?Type=Arrival&gate=A%20B&k=1&k=2&standby&ts=~233#terminal"
    board = dict(number="NH1", airport="HND", direction="arrival", scheduled="2031-04-13T06:00+09:00")
    with closing(sqlite3.connect(database.as_uri() + "?mode=rw", uri=True)) as db, db:
        meta = json.loads(db.execute("SELECT meta_json FROM agent_messages WHERE id=? AND sender_kind='agent'",
                                     (message_id,)).fetchone()[0])
        meta.update(flight_board=board, citations=["Airport | " + url])
        db.execute("UPDATE agent_messages SET meta_json=?,content_zh=?,content_en=? WHERE id=?",
                   (json.dumps(meta), "NH1 2031-04-12 · 延误。", "NH1 2031-04-12 · delayed.", message_id))
    requests = []

    def airport(route):
        requests.append((route.request.url, route.request.headers.get("referer")))
        route.fulfill(status=200, content_type="text/html", body='<div id="terminal">Board</div>')

    ctx.route("https://airport.example/**", airport)
    page.reload()
    if not page.locator(".dock-composer textarea").is_visible():
        page.locator(".perch-stage:visible").first.click()
    msg = page.locator(f'.msg.agent[data-message-id="{message_id}"]')
    link = msg.locator("a.flight-source")
    expect(link).to_be_visible()
    expect(link).to_have_attribute("href", url)
    expect(link).to_contain_text("抵达" if zh else "Arrivals")
    expect(link).to_contain_text("2031-04-13")
    expect(msg.locator("a[href*='airport.example']")).to_have_count(1)
    assert link.bounding_box()["height"] >= 44 and not requests
    with page.expect_popup() as popup:
        link.click()
    expect(popup.value).to_have_url(url)
    assert requests == [(url.partition("#")[0], None)]
    popup.value.close()


def check(ctx, base, width, lang, database):
    me = ctx.request.post(base + "/api/auth/demo").json()
    headers = {"X-Orbit-CSRF": me["csrf"]}
    assert ctx.request.patch(base + "/api/me/preferences", headers=headers, data={
        "locale": lang, "skin": "minimal" if lang == "en" else "companion",
        "theme": "dark" if lang == "en" else "light",
    }).ok
    ctx.route("**/*", lambda r: r.continue_() if r.request.url.startswith(base + "/") else r.abort())
    page = ctx.new_page()
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.set_default_timeout(9000)
    page.goto(base + "/#work")
    page.locator(".perch-stage:visible").first.click()
    dock = page.locator(".copilot-shell")
    editor = dock.locator(".dock-composer textarea")
    last = dock.locator(".msg.agent[data-message-id]").last
    zh = lang == "zh"

    def send(text, expected, parent=None):
        if parent:
            expect(editor).to_have_value(text)
        else:
            editor.fill(text)
        previous = last.get_attribute("data-message-id") if last.count() else None
        with page.expect_response("**/api/chat/stream") as sent:
            dock.locator(".dock-send-circle").click()
        assert sent.value.ok
        payload = sent.value.request.post_data_json
        if parent:
            assert payload["reply_to_id"] == parent, (payload.get("reply_to_id"), parent)
        if previous:
            expect(last).not_to_have_attribute("data-message-id", previous, timeout=12000)
        expect(last).to_contain_text(expected, timeout=12000)
        expect(last.locator(".orbit-plan-card")).to_have_count(0)
        expect(editor).to_have_value("")
        return int(last.get_attribute("data-message-id"))

    prompt = "查一下 NH1 航班状态，别联网" if zh else "Check flight NH1 status offline"
    mid = send(prompt, "出发地当地日期" if zh else "local departure date")
    # A different window gets a fresh reply while a draft still points to NH1.
    day = "2031年4月10日" if zh else "2031-04-10"
    editor.fill(day)
    second = ctx.request.post(base + "/api/chat/send", headers=headers, data={
        "message": "Check flight NH12 status on 2031-04-11", "cabin": "work",
        "target": "navi", "single_agent": True, "web_search": False, "reply_to_id": None,
    })
    assert second.ok and "NH12" in second.json()["messages"][-1]["content"]["en"]
    target = "NH1 2031-04-10"
    last_id = send(day, target, mid)
    expect(last).to_contain_text("离线处理" if zh else "offline")
    expect(last.locator(".msg-code-pill")).to_have_text("NH1")
    assert "NH12" not in last.inner_text()
    assert dock.evaluate("el => el.scrollWidth <= el.clientWidth + 1")
    assert not errors, errors
    if folder := os.getenv("ORBIT_ACCEPTANCE_DIR"):
        Path(folder).mkdir(parents=True, exist_ok=True)
        dock.screenshot(path=str(Path(folder) / f"{width}-{lang}.png"), animations="disabled")
    page.reload()
    if not editor.is_visible():
        page.locator(".perch-stage:visible").first.click()
    expect(dock.locator(f'.msg.agent[data-message-id="{last_id}"]')).to_contain_text(target)
    for followup in ("4-12", "再查一下" if zh else "Check again"):
        send(followup, "出发地当地日期" if zh else "local departure date")
        expect(last).not_to_contain_text("2031-04-10")
    corrected = send("4月12日" if zh else "April 12", "NH1 2031-04-12")
    expect(last.locator(".msg-code-pill")).to_have_text("NH1")
    check_board_link(ctx, page, database, corrected, zh)
    assert not errors, errors
    print(width, lang, "pinned flight, reload, ambiguous date, retry, correction and board URL OK", flush=True)


if __name__ == "__main__":
    dist = Path(os.getenv("ORBIT_ACCEPTANCE_DIST", ROOT / "web/dist"))
    with sync_playwright() as pw, closing(
        pw.chromium.launch(channel="chrome", args=["--disable-background-networking",
            "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1"])) as browser:
        for width, height, lang in [(390, 844, "zh"), (1440, 900, "en"), (1440, 900, "zh"), (390, 844, "en")]:
            with tempfile.TemporaryDirectory() as tmp, server(dist, Path(tmp)) as origin, closing(browser.new_context(viewport={"width": width, "height": height},
                         is_mobile=width < 700, has_touch=width < 700, locale=lang,
                         service_workers="block", reduced_motion="reduce")) as ctx:
                check(ctx, origin, width, lang, Path(tmp).resolve() / "db" / "orbit.db")
