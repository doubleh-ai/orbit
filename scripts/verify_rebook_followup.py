"""Verify a fixed Navi plan, actual writes, transfer refresh and guarded deletion in Chrome."""
from contextlib import closing
from datetime import date, timedelta
import os
from pathlib import Path
import secrets
import sys
import tempfile
from unittest.mock import patch

from fastapi.testclient import TestClient
from playwright.sync_api import expect, sync_playwright

from verify_workspace_sync import ROOT, server

sys.path.insert(0, str(ROOT))
from server import config, llm
from server.app import app


def check(ctx, origin, client, width, lang):
    def call(path, body, method="POST"):
        res = client.request(method, "/api/" + path, json=body)
        assert res.is_success, (path, res.status_code, res.text)
        return res.json()

    def state():
        return client.get("/api/state").json()

    cred = dict(username=f"flight{width}", password=secrets.token_urlsafe(24))
    user = call("auth/register", dict(**cred, locale=lang, timezone="Asia/Shanghai"))
    client.headers["X-Orbit-CSRF"] = user["csrf"]
    today = date.fromisoformat(state()["today"])
    first, second = [(today + timedelta(days=i)).isoformat() for i in (1, 2)]
    pid = call("projects", dict(name="Flight test", domain="trip", timezone="Asia/Tokyo",
                                start_date=first, end_date=second))["id"]
    path = f"trips/{pid}"
    iid = call(path + "/items", dict(kind="transit", title="PVG → NRT", badge="ZX101", date=first,
               start_time="20:00", end_time="23:05", origin_tz="Asia/Shanghai", dest_tz="Asia/Tokyo"))["id"]
    other = call(path + "/items", dict(kind="transit", title="NRT → CTS", badge="ZX303", date=second,
                 start_time="02:40", end_time="04:10", origin_tz="Asia/Tokyo", dest_tz="Asia/Tokyo"))["id"]
    call(path + "/watches", dict(arrival_item_id=iid, connection_item_id=other, buffer_min=50))

    def ticket_record():
        return next(i for i in state()["trip_items"] if i["id"] == iid)

    change = dict(type="update_trip_item", item_id=iid, badge="ZX202", start_time="23:20",
                  end_time="03:15", day_offset=1)
    zh = lang == "zh"
    plan = dict(reply_kind="proposal", reply="请核对新的起降时间。" if zh else "Check the new local times.",
                actions=[change])
    with patch.object(llm, "try_live_plan", return_value=dict(model="synthetic", prompt_tokens=0,
                                                             completion_tokens=0, plan=plan)):
        row = call("chat/send", dict(project_id=pid, cabin="trips", target="navi", single_agent=True,
                   web_search=False, request_id=secrets.token_hex(16),
                   message="ZX101 改签成 ZX202，次日到。" if zh else "Update ZX101 to ZX202, arriving the next day."))["messages"][-1]
    assert row["action_results"][0]["status"] == "queued"
    login = ctx.request.post(origin + "/api/auth/login", data=cred)
    assert login.ok
    page = ctx.new_page()
    page.set_default_timeout(9000)
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.route("**/api/trips/*/radar", lambda route: route.fulfill(json={
        "city": {"zh": "东京", "en": "Tokyo"}, "timezone": "Asia/Tokyo", "weather_source": "estimate",
        "weather": [], "alerts": [],
    }))
    page.goto(origin + "/#trips")
    ticket = page.locator(f'article.pass[data-trip-item-id="{iid}"]')

    def press(node):
        node.tap() if width < 500 else node.click()

    def capture(name):
        if folder := os.getenv("ORBIT_ACCEPTANCE_DIR"):
            page.screenshot(path=Path(folder) / f"{width}-{name}.png", animations="disabled")

    expect(ticket).to_contain_text("ZX101")
    press(page.locator(".perch-stage:visible").first)
    card = page.locator(f'.msg.agent[data-message-id="{row["id"]}"] .orbit-plan-card')
    leg = card.locator(".orbit-plan-leg")
    expect(leg).to_be_visible()
    for text in ("ZX101", "ZX202", first, second, "23:20", "03:15", "UTC+8", "UTC+9"):
        expect(card).to_contain_text(text)
    assert leg.evaluate("e => e.scrollWidth <= e.clientWidth + 1")
    warning = card.locator(".orbit-connection-warning")
    expect(warning).to_be_visible()
    for text in ("ZX303", "85", "50"):
        expect(warning).to_contain_text(text)
    box = warning.bounding_box()
    assert box and 0 <= box["x"] and box["x"] + box["width"] <= width + 1
    assert warning.evaluate("e => e.scrollWidth <= e.clientWidth + 1")
    assert ticket_record()["badge"] == "ZX101"
    capture("card")
    press(card.locator(".orbit-plan-cta"))
    expect(card.locator(".orbit-plan-undo")).to_be_visible()
    expect(warning).to_contain_text("85")
    assert ticket_record()["duration_min"] == 175
    page.reload()
    expect(ticket).to_contain_text("ZX202")
    press(page.locator(".trip-watch summary"))
    body = page.locator(".trip-watch-body")
    expect(body).to_contain_text("85")
    page.route(origin + "/api/" + path + "/watches", lambda route: route.abort("failed"), times=1)
    page.evaluate("window.dispatchEvent(new Event('focus'))")
    retry = body.locator('[role=alert] button')
    expect(retry).to_be_visible()
    expect(body.locator(".trip-watch-change")).to_have_count(0)
    press(retry)
    expect(body).to_contain_text("85")
    body.locator(".trip-watch-change").first.scroll_into_view_if_needed()
    capture("connection")
    press(page.locator(".trip-watch summary"))
    remove = ticket.locator(".pass-actions .trip-del-btn")
    press(remove)
    dialog = page.get_by_role("dialog")
    confirm = dialog.locator(".trip-danger")
    expect(dialog).to_contain_text("ZX202")
    changed = ctx.request.patch(origin + f"/api/trips/items/{iid}", headers={"X-Orbit-CSRF": login.json()["csrf"]},
                                data=dict(base_version=ticket_record()["version"], badge="ZX404"))
    assert changed.ok and ticket_record()["badge"] == "ZX404"
    expect(ticket).to_contain_text("ZX404", timeout=12000)
    expect(confirm).to_be_disabled(timeout=12000)
    expect(dialog.locator('[role=alert]')).to_be_visible()
    capture("changed")
    press(dialog.locator("button.btn:not(.trip-danger)").last)
    expect(ticket).to_contain_text("ZX404")
    press(remove)
    expect(dialog).to_contain_text("ZX404")
    press(confirm)
    expect(ticket).to_have_count(0)
    press(page.locator(".toast-undo"))
    expect(page.locator("article.pass").filter(has_text="ZX404")).to_have_count(1)
    assert [i["badge"] for i in state()["trip_items"] if i["badge"] == "ZX404"] == ["ZX404"]
    assert not errors, errors
    print(width, "PASS checked confirmation, saved times, 85 min gap, retry, stale delete, restore")


def main():
    dist = Path(os.getenv("ORBIT_ACCEPTANCE_DIST", ROOT / "web/dist"))
    with tempfile.TemporaryDirectory() as tmp, server(dist, Path(tmp)) as origin, sync_playwright() as pw:
        with patch.dict(os.environ, ORBIT_DATA_DIR=str(Path(tmp) / "db"), ORBIT_DEMO="1",
                        ORBIT_HEARTBEAT_SEC="0"), closing(pw.chromium.launch(channel="chrome",
                        args=["--disable-background-networking", "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1"])) as b:
            assert config.db_path().parent == Path(tmp) / "db"
            for width, height, lang in ((390, 844, "zh"), (1440, 900, "en"), (430, 860, "en"), (1120, 860, "zh")):
                with closing(TestClient(app)) as client, closing(b.new_context(
                        viewport={"width": width, "height": height}, has_touch=width < 500,
                        is_mobile=width < 500, service_workers="block", locale=lang, reduced_motion="reduce")) as ctx:
                    check(ctx, origin, client, width, lang)


if __name__ == "__main__":
    main()
