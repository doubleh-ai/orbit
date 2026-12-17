"""Chrome checks for ambiguous mail evidence. Uses local pasted fixtures, never Gmail."""
from contextlib import closing
import os
from pathlib import Path
import tempfile

from playwright.sync_api import expect, sync_playwright

from verify_history_sync import register
from verify_mail_inbox import inbox
from verify_workspace_sync import ROOT, server


def verify(ctx, origin, width, lang, theme, skin):
    api = register(ctx, origin, f"mailfacts{width}", lang)
    api("me/preferences", "PATCH", theme=theme, skin=skin)
    trip = api("projects", "POST", name="January · Osaka", domain="trip", timezone="Asia/Tokyo",
               destination="Osaka", start_date="2035-01-09", end_date="2035-01-13")["id"]
    travelers = [api(f"trips/{trip}/companions", "POST", display_name="林晓",
                     handle=name)["companion"]["username"] for name in ("north", "south")]
    codes = ("QA812", "QA812", "IN20", "NH1")
    ids = [api(f"trips/{trip}/items", "POST", title="PVG → KIX", badge=code, kind="transit",
               date=f"2035-01-{8+i:02}", day_index=i, start_time="23:00", end_time="03:20", day_offset=1,
               origin_tz="Asia/Shanghai", dest_tz="Asia/Tokyo", travelers=travelers)["id"]
           for i, code in enumerate(codes, 1)]
    errors = []

    def local(route):
        req = route.request
        if not req.url.startswith(origin + "/") or (req.method != "GET" and
                req.url.removeprefix(origin).startswith(("/api/chat", "/api/trips", "/api/ledgers",
                                                        "/api/google", "/api/pwa/quick-ingest"))):
            errors.append("unexpected request")
            return route.abort()
        route.continue_()

    ctx.route("**/*", local)
    ctx.set_default_timeout(6000)
    page = ctx.new_page()
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.add_init_script("""sessionStorage.setItem("orbit.google.open","1");
        sessionStorage.setItem("orbit.google.kind","paste");sessionStorage.setItem("orbit.focus_agents_tab","time");""")
    page.goto(origin + "/#agents")
    review = page.locator(".og-pane .og-mail-review")
    draft = review.locator("textarea")
    banner = review.locator(".og-banner")
    choices = banner.locator('.og-mail-options input[type=radio]:not([value="text"])')
    save = review.get_by_role("button", name="确认并暂存" if lang == "zh" else "Confirm and save")

    def check(text, expected=(), present=(), absent=()):
        draft.fill(text)
        expect(draft).to_have_value(text)
        expect(banner).to_be_visible()
        result = choices.evaluate_all("items=>items.map(el=>Number(el.value))")
        evidence = banner.inner_text()
        if (sorted(result) != sorted(expected) or any(value not in evidence for value in present)
                or any(value in evidence for value in absent)):
            errors.append((text[:80], result, evidence[:160]))
        expect(banner.locator("input:checked")).to_have_count(0)
        if expected:
            expect(save).to_be_disabled()
        else:
            expect(review.locator(".og-mail-action")).to_contain_text("仅存文字" if lang == "zh" else "Text only")

    def snap(stage):
        banner.evaluate("el=>el.scrollIntoView({block:'center'})")
        box = banner.bounding_box()
        assert box and box["x"] >= 0 and box["x"]+box["width"] <= width+1
        assert banner.evaluate("""el=>el.scrollWidth<=el.clientWidth+1 &&
            [...el.querySelectorAll('label')].every(n=>{
              const b=n.getBoundingClientRect();return b.x>=0&&b.right<=innerWidth+1&&
                (innerWidth>500||b.height>=44);
            })""")
        if out := os.getenv("ORBIT_ACCEPTANCE_DIR"):
            Path(out).mkdir(exist_ok=True, parents=True)
            page.screenshot(path=Path(out) / f"{width}-{stage}.png", animations="disabled")

    check("Please check in 20 minutes. Reply by 30 May. On 12 May at 09:10.",
          present=["09:10"], absent=["IN20", "BY30", "ON12", "AT09"])
    check("BOARDING IN 20 MINUTES. PNR: QA812", absent=["IN20", "QA812"])
    check("订座编号：QA812\n票号：IN20", absent=["IN20", "QA812"])
    check("Flight IN 20", [ids[2]], ["IN20"])
    check("NH1", [ids[3]], ["NH1"])
    check("９Ｃ １２３４，ＱＡ８１２", ids[:2], ["9C1234", "QA812"])
    check("Flight qa-812, Booking ref: IN20", ids[:2], ["QA812"], ["IN20"])
    check("PNR: QA812\nFlight QA812", ids[:2], ["QA812"])
    check("Departure 25:30, arrival 99:15", absent=["5:30", "9:15"])
    before, after = "2035-01-10T23:55:00+08:00", "2035-01-11T00:15:00+08:00"
    check(f"QA812 {before} -> {after}\nBoarding 23:30", ids[:2],
          [f"{before} → {after}", "23:30"], [" · 08:00"])
    check("23:55 → 00:25 (+1)", present=["23:55 → 00:25 (+1)"])
    check("由23:50改为次日00:15", present=["23:50 → 次日00:15"])
    check("22:15 UTC+8 to 23:30 UTC+9", present=["22:15 UTC+8 → 23:30 UTC+9"])
    check("12:10:05-07:00 → 14:05:00Z", present=["12:10:05-07:00 → 14:05:00Z"])
    check("Time zone UTC+08:00 → UTC+09:00", absent=["08:00", "09:00"])
    check("10:55 (UTC+8) → 22:30 (+1) JST", present=["10:55 (UTC+8) → 22:30 (+1) JST"])
    check("UTC + 08:00 to UTC - 07:00", absent=["08:00", "07:00"])
    check("原起飞：23:50改为次日00:15", present=["23:50 → 次日00:15"])
    change = "2035-01-10 03:20 → 2035-01-10 04:10"
    check("旅客：林晓\nQA 812 · PVG → KIX\n21:10 登机\n" + change + "\n09:45 接机\nin 20 minutes",
          ids[:2], ["林晓", "PVG → KIX", "21:10", change, "09:45"], ["IN20"])
    snap("mixed")
    choices.last.click()
    picked = banner.locator('.og-mail-travelers input[value="south"]')
    expect(picked).not_to_be_checked()
    picked.check()
    # The single confirmation must stay visible above mobile bottom navigation.
    picked.focus()
    page.keyboard.press("Tab")
    expect(save).to_be_focused()
    expect(review.locator(".og-mail-action")).to_contain_text("@south")
    page.wait_for_function("""() => {
      const el=document.activeElement, r=el.getBoundingClientRect();
      return [r.top+2,r.bottom-2].every(y=>el.contains(document.elementFromPoint(r.left+r.width/2,y)));
    }""")
    expect(save).to_be_enabled()
    if out := os.getenv("ORBIT_ACCEPTANCE_DIR"):
        page.screenshot(path=Path(out) / f"{width}-focus.png", animations="disabled")
    check("Check in 20 minutes. Arrival 01:00 -> 02:00. Gate closes 23:40.",
          present=["01:00 → 02:00", "23:40"], absent=["IN20"])
    snap("prose")
    # Large messages must be readable past both compact preview limits.
    independent = [f"{i:02}:35" for i in range(13)]
    pairs = [f"{i:02}:01 → {i:02}:02" for i in range(9)]
    check("\n".join(independent + pairs))
    more = banner.locator("details")
    expect(more).to_have_count(2)
    for i, last in enumerate((independent[-1], pairs[-1])):
        summary = more.nth(i).locator("summary")
        if width < 500:
            assert summary.bounding_box()["height"] >= 44
            summary.tap()
        else:
            summary.click()
        body = more.nth(i).locator("div")
        expect(body).to_be_visible()
        expect(body).to_have_text(last)
    snap("expanded")
    assert not inbox(page) and not errors, errors
    print(width, "ambiguous prose, booking references, flight codes, mixed times and choice reset OK", flush=True)


if __name__ == "__main__":
    dist = Path(os.getenv("ORBIT_ACCEPTANCE_DIST", ROOT / "web/dist"))
    with tempfile.TemporaryDirectory() as tmp, server(dist, Path(tmp)) as base, sync_playwright() as pw, \
            closing(pw.chromium.launch(channel="chrome", headless=True, args=[
                "--disable-background-networking", "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1",
            ])) as chrome:
        for width, height, lang, theme, skin in [
            (390, 844, "zh", "light", "minimal"), (1440, 900, "en", "dark", "companion"),
            (1120, 860, "zh", "dark", "minimal"), (430, 860, "en", "light", "companion"),
        ]:
            with closing(chrome.new_context(viewport={"width": width, "height": height}, has_touch=width < 500,
                         is_mobile=width < 500, locale=lang, timezone_id="Asia/Shanghai",
                         reduced_motion="reduce", service_workers="block")) as context:
                verify(context, base, width, lang, theme, skin)
