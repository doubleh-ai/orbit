"""Open a real, locally claimed reminder. No OS notification or live provider."""

from contextlib import closing
from datetime import datetime, timedelta
import os
from pathlib import Path
import subprocess
import sys
from zoneinfo import ZoneInfo

from playwright.sync_api import expect, sync_playwright

from verify_history_sync import register
from verify_notice_devices import isolated
from verify_workspace_sync import ROOT


def exercise(ctx, peer, origin, db, width, lang, theme):
    passenger = register(ctx, origin, "flyer", lang)
    other = register(peer, origin, "partner", lang)
    mobile, zh = width < 500, lang == "zh"
    passenger("me/preferences", "PATCH", theme=theme, home_timezone="Asia/Shanghai",
              skin="companion" if zh else "minimal")
    uid = passenger("state")["user"]["id"]
    zone = "Asia/Tokyo"
    now = datetime.now(ZoneInfo(zone))
    arrived = now - timedelta(minutes=7)
    first = (arrived - timedelta(days=2)).date().isoformat()
    last = (now + timedelta(days=2)).date().isoformat()
    pid = passenger("projects", "POST", name="Tokyo", domain="trip", timezone=zone,
                    start_date=first, end_date=last)["id"]
    partner = other("state")["user"]["id"]
    with db:
        db.execute("UPDATE users SET quiet_hours='',focus_dnd=0,notify_summary=0 WHERE id=?", (uid,))
        db.execute("INSERT INTO project_members VALUES(?,?,?,1)", (pid, partner, "editor"))
    path = f"trips/{pid}"
    watches = path + "/watches"

    def leg(badge, title, who, arrival):
        departure = arrival - timedelta(hours=3)
        return passenger(path + "/items", "POST", kind="transit", title=title, badge=badge,
                         travelers=[who], date=departure.date().isoformat(), start_time=departure.strftime("%H:%M"),
                         end_time=arrival.strftime("%H:%M"), day_offset=(arrival.date()-departure.date()).days,
                         origin_tz=zone, dest_tz=zone)["id"]

    previous = leg("QA107", "KIX → CTS", "flyer", arrived - timedelta(days=1))
    target = leg("QA205", "CTS → NRT", "flyer", arrived)
    leg("QA309", "FUK → NRT", "partner", arrived)
    later = leg("QA410", "NRT → KIX", "flyer", arrived + timedelta(days=2))

    def watch(item):
        return passenger(watches, "POST", arrival_item_id=item)["id"]

    wanted = watch(target)
    watch(previous)  # Default first row is deliberately not our target.
    device = "local-browser"
    passenger("pwa/push/subscribe/direct", "POST", client_id=device)
    folder = Path(db.execute("PRAGMA database_list").fetchone()[2]).parent
    env = {k: os.environ[k] for k in ("PATH", "HOME", "TMPDIR", "LANG") if k in os.environ}
    env.update(ORBIT_DATA_DIR=str(folder), ORBIT_DEMO="1", ORBIT_HEARTBEAT_SEC="0")
    subprocess.run([sys.executable, "-B", "-c", "from server.trip_notifications import deliver_due; "
                    f"assert deliver_due({uid}) == 1"], cwd=ROOT, env=env, check=True)
    notice, = passenger("pwa/push/pull?client_id=" + device)["items"]
    key = notice["notice"]
    assert key.startswith("dp.") and "flight" not in notice
    page = ctx.new_page()
    page.set_default_timeout(8000)
    errors, writes = [], []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.on("request", lambda req: writes.append(req.url) if "/watches/" in req.url and req.method != "GET" else None)
    ctx.route("**/*", lambda route: route.continue_() if route.request.url.startswith(origin + "/") else route.abort())
    card = page.locator(f'article.pass[data-trip-item-id="{target}"]')
    action = card.locator(".trip-transit-receipt button")
    panel = page.locator(".trip-watch")
    form = panel.locator(".trip-watch-form")
    out = os.getenv("ORBIT_ACCEPTANCE_DIR")

    def capture(stage):
        if out:
            page.screenshot(path=Path(out) / f"{width}-{lang}-{stage}.png", animations="disabled")

    def press(button):
        button.tap() if mobile else button.click()

    def focus():
        expect(card).to_be_focused()
        expect(card).to_be_in_viewport(ratio=.95)
        expect(action).to_be_enabled()
        expect(card.locator(".trip-transit-receipt")).to_contain_text(arrived.strftime("%H:%M"))
        assert page.url == origin + "/#trips"
        assert card.evaluate("el=>el.scrollWidth<=el.clientWidth+1")
        assert not writes

    def click(name, owner=uid):
        page.evaluate("""([name,owner,notice]) => {
          const source = name === 'message' ? navigator.serviceWorker : window;
          source.dispatchEvent(new MessageEvent(name,{data:{type:'ORBIT_NAV',url:'/#trips',owner,notice}}));
        }""", [name, owner, key])

    try:
        page.goto(origin + "/#trips?notice=" + key)
        focus()
        capture("flight")
        page.reload()
        expect(panel).to_be_visible()
        expect(action).to_have_count(0)
        click("message", uid + 77)
        page.wait_for_timeout(120)
        expect(action).to_have_count(0)
        click("message")
        focus()
        press(action)
        expect(form.locator("input[name=arrival]")).to_have_value(arrived.strftime("%Y-%m-%dT%H:%M"))
        expect(panel.locator(".trip-watch-status")).to_contain_text("CTS")
        press(form.get_by_role("tab", name="已到达" if zh else "Arrived"))
        field = form.locator("input[name=arrival]")
        actual = datetime.fromisoformat(field.input_value()).replace(tzinfo=ZoneInfo(zone))
        assert abs((datetime.now(ZoneInfo(zone)) - actual).total_seconds()) <= 90
        capture("review")
        # Another device inserts a new first row while I edit. Don't silently re-target.
        watch(later)
        with page.expect_response(origin + "/api/" + watches):
            page.evaluate("window.dispatchEvent(new Event('focus'))")
        expect(panel.locator(".trip-watch-status")).to_contain_text("CTS")
        expect(field).to_have_value(actual.strftime("%Y-%m-%dT%H:%M"))
        if zh:
            with page.expect_response(origin + f"/api/{watches}/{wanted}/arrival"):
                press(form.locator("button[type=submit]"))
            expect(form).to_have_count(0)
            assert len(writes) == 1
            reported, = [r for r in passenger(watches)["watches"] if r["report"]]
            assert reported["id"] == wanted and reported["report"]["kind"] == "arrived"
            assert not other(watches)["watches"]
        else:
            other(f"trips/items/{target}", "PATCH", end_time=(arrived + timedelta(minutes=1)).strftime("%H:%M"))
            page.evaluate("window.dispatchEvent(new Event('focus'))")
            expect(form).to_have_count(0)
            expect(panel.get_by_role("alert")).to_be_visible()
            assert not writes
        page.goto(origin + "/#work")
        page.reload()
        expect(page.locator(".main-scroll")).to_be_visible()
        with page.expect_response(lambda res: res.url.endswith("/api/pwa/push/resolve") and res.status == 404):
            click("orbit:direct-click")
        expect(action).to_have_count(0)
        assert not errors, errors
        print(width, lang, theme, "cold + warm, correct leg, fresh report or stale guard, withdrawn click OK", flush=True)
    except Exception:
        capture("failed")
        raise


def overnight(ctx, guest, origin, db, width):
    """An arrival-only day must be visible to both members and read-only guests."""
    owner = register(ctx, origin, "pilot", "zh")
    second = register(guest, origin, "visitor", "zh")
    start = datetime.now(ZoneInfo("Asia/Tokyo")).date() + timedelta(days=4)
    pid = owner("projects", "POST", name="夜间抵达", domain="trip", timezone="Asia/Tokyo",
                start_date=start.isoformat(), end_date=(start+timedelta(days=2)).isoformat())["id"]
    with db:
        db.execute("INSERT INTO project_members VALUES(?,?,?,1)", (pid, second("state")["user"]["id"], "editor"))
    for who, title, badge, end in [("pilot", "PVG → NRT", "QA123", "02:05"),
                                   ("visitor", "HGH → NRT", "QA231", "02:30")]:
        owner(f"trips/{pid}/items", "POST", kind="transit", title=title, badge=badge, travelers=[who],
              date=start.isoformat(), start_time="21:30", end_time=end, day_offset=1,
              origin_tz="Asia/Shanghai", dest_tz="Asia/Tokyo")
    token = owner(f"trips/{pid}/coop", "PATCH", enabled=True, allow_write=False)["coop"]["token"]
    guest.clear_cookies()
    for name, context, url in [("member", ctx, "/#trips"), ("guest", guest, "/?trip_coop=" + token)]:
        page = context.new_page()
        page.route("**/*", lambda r: r.continue_() if r.request.url.startswith(origin + "/") else r.abort())
        page.goto(origin + url)
        banner = page.locator('.trip-converge-banner[data-kind="meetup"]')
        expect(banner).to_have_count(1, timeout=8000)
        expect(banner).to_be_visible()
        expect(banner).to_contain_text("02:30")
        times = page.locator(".day .trip-day-clock")
        expect(times).to_have_count(2)
        for leg in times.all():
            expect(leg.locator(".trip-day-end").first).to_contain_text("UTC+8")
            expect(leg.locator(".trip-day-end").last).to_contain_text("UTC+9")
            expect(leg.locator("sup")).to_have_text("+1d")
            assert leg.evaluate("el => el.scrollWidth <= el.clientWidth + 1")
        assert banner.evaluate("n=>n.closest('.day').querySelector('header').innerText.includes('2')")
        banner.evaluate("n=>n.scrollIntoView({block:'center',behavior:'instant'})")
        assert banner.evaluate("n=>n.getBoundingClientRect().right<=innerWidth+1")
        if out := os.getenv("ORBIT_ACCEPTANCE_DIR"):
            page.screenshot(path=Path(out) / f"{width}-{name}-overnight.png", animations="disabled")
        page.close()
        print(width, name, "arrival day meetup visible", flush=True)


def main():
    dist = Path(os.getenv("ORBIT_ACCEPTANCE_DIST", ROOT / "web/dist"))
    with sync_playwright() as pw, closing(pw.chromium.launch(channel="chrome", headless=True, args=[
            "--disable-background-networking", "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1"])) as browser:
        for width, height, lang, theme in [(390, 844, "zh", "light"), (1440, 900, "en", "light"),
                                            (1120, 860, "zh", "dark"), (430, 860, "en", "dark")]:
            with isolated(dist) as (base, db), closing(browser.new_context(
                    viewport={"width": width, "height": height}, is_mobile=width < 500,
                    has_touch=width < 500, service_workers="block", reduced_motion="reduce")) as ctx, \
                    closing(browser.new_context(service_workers="block")) as peer:
                exercise(ctx, peer, base, db, width, lang, theme)
            if width in (390, 1440):
                options = dict(viewport={"width": width, "height": height}, is_mobile=width < 500,
                               has_touch=width < 500, service_workers="block")
                with isolated(dist) as (base, db), closing(browser.new_context(**options)) as ctx, \
                        closing(browser.new_context(**options)) as guest:
                    overnight(ctx, guest, base, db, width)


if __name__ == "__main__":
    main()
