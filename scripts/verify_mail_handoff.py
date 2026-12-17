"""Mail review and local-only storage in disposable demo Chrome sessions. No provider access."""
from contextlib import closing
import os
from pathlib import Path
import tempfile
from urllib.parse import urlsplit

from playwright.sync_api import expect, sync_playwright

from verify_history_sync import register
from verify_workspace_sync import ROOT, server


def verify(ctx, origin, width, zh):
    mobile = width < 500
    api = register(ctx, origin, f"handoff{width}", "zh" if zh else "en")
    api("me/preferences", "PATCH", theme="light" if mobile else "dark",
        skin="minimal" if width in (390, 1120) else "companion")
    trip = api("projects", "POST", name="January · Osaka", domain="trip", timezone="Asia/Tokyo",
               destination="Osaka", start_date="2035-01-09", end_date="2035-01-13")["id"]
    people = [api(f"trips/{trip}/companions", "POST", display_name="林晓",
                  handle=h)["companion"]["username"] for h in ("north", "south")]
    ids = [api(f"trips/{trip}/items", "POST", title="PVG → KIX", badge="QA812", kind="transit",
               date=date, day_index=index, start_time="23:00", end_time="03:20", day_offset=1,
               origin_tz="Asia/Shanghai", dest_tz="Asia/Tokyo", travelers=people)["id"]
           for date, index in [("2035-01-09", 1), ("2035-01-12", 4)]]
    api("google/begin", "POST", kind="mail", demo=True)
    errors, calls = [], []
    mail_url = origin + "/api/google/mail"

    def local(route):
        req = route.request
        if not req.url.startswith(origin + "/"):
            errors.append("outbound")
            return route.abort()
        path = urlsplit(req.url).path
        if req.method != "GET" and path.startswith(("/api/chat", "/api/trips", "/api/ledgers",
                                                     "/api/notifications", "/api/google/confirm", "/api/pwa/quick-ingest")):
            errors.append(path)
            return route.abort()
        route.continue_()

    ctx.route("**/*", local)
    page = ctx.new_page()
    page.set_default_timeout(6500)
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    page.on("request", lambda r: calls.append(r.post_data_json) if r.url == mail_url else None)
    page.add_init_script("""sessionStorage.setItem("orbit.google.open","1");
      sessionStorage.setItem("orbit.google.kind","mail");sessionStorage.setItem("orbit.focus_agents_tab","time");""")
    page.goto(origin + "/#agents")
    pane = page.locator(".og-pane")
    review = pane.locator(".og-mail-review")
    draft = review.locator("textarea")
    fields = review.locator(".og-banner")
    summary = review.locator(".og-mail-action")
    save = summary.get_by_role("button")
    choice = review.locator(f'.og-mail-options input[value="{ids[0]}"]')
    north = review.locator('.og-mail-travelers input[value="north"]')
    south = review.locator('.og-mail-travelers input[value="south"]')
    search = pane.get_by_role("button", name="查找航班邮件" if zh else "Find flight messages", exact=True)
    row = pane.locator(".og-mail").filter(has_text="QA812").first

    def press(control):
        control.tap() if mobile else control.click()

    def select(kind):
        press(page.locator(f".og-nav [data-kind={kind}]"))

    def inbox():
        return page.evaluate("""async () => {
          if(!(await indexedDB.databases()).some(d=>d.name==='orbit.private-input'))return [];
          return new Promise((resolve,reject)=>{
            const db=indexedDB.open("orbit.private-input",1);
            db.onsuccess=()=>{
              const req=db.result.transaction('inbox').objectStore('inbox').getAll();
              req.onsuccess=()=>resolve(req.result.filter(r=>r.id.includes(':draft:')));
              db.result.close();
            };
            db.onerror=reject;
          });
        }""")

    def capture(name, el):
        el.evaluate("el=>el.scrollIntoView({block:'center'})")
        assert el.evaluate("""el=>el.scrollWidth<=el.clientWidth+1 &&
            [...el.querySelectorAll('button,label')].every(n=>{
              const b=n.getBoundingClientRect();return b.x>=0&&b.right<=innerWidth+1&&
                (innerWidth>500||!n.matches('.og-mail-choice,button')||b.height>=44);
            })""")
        if out := os.getenv("ORBIT_ACCEPTANCE_DIR"):
            Path(out).mkdir(parents=True, exist_ok=True)
            page.screenshot(path=Path(out) / f"mail-{width}-{name}.png", animations="disabled")

    def approve():
        press(choice)
        expect(save).to_be_disabled()
        press(north)
        expect(summary).to_contain_text("@north")
        expect(summary).to_contain_text("2035-01-09")
        expect(save).to_have_accessible_name("确认并暂存" if zh else "Confirm and save")
        expect(save).to_be_enabled()

    expect(search).to_be_enabled()
    assert not calls and not inbox()
    # Add a second candidate with an identical body to exercise the identity boundary.
    def duplicate(route):
        response = route.fetch()
        data = response.json()
        data["matches"].append({"id": "f" * 56, "subject": "Second QA812", "from": "Sample"})
        route.fulfill(response=response, json=data)

    page.route(mail_url, duplicate, times=1)
    press(search)
    expect(row).to_be_enabled()
    assert "view" in calls[-1] and "revision" in calls[-1] and len(calls) == 1
    expect(draft).to_have_count(0)
    press(row)
    expect(draft).to_be_editable()
    expect(save).to_be_disabled()
    expect(fields).to_contain_text("15:40 → 17:10")
    expect(fields).to_contain_text("林晓 @north")
    expect(fields).to_contain_text("林晓 @south")
    expect(fields).to_contain_text("2035-01-10 03:20 · Asia/Tokyo")
    expect(fields).to_contain_text("2035-01-09 23:00 · Asia/Shanghai")
    approve()
    first = calls[-1]
    press(row)
    expect(summary).to_contain_text("@north")
    assert len(calls) == 2

    def excerpt(route):
        body = api("google/mail", "POST", **first)
        route.fulfill(json=dict(body, excerpt=True))

    page.route(mail_url, excerpt, times=1)
    press(pane.locator(".og-mail").last)
    expect(review.locator(".notice")).to_be_visible()
    expect(choice).not_to_be_checked()
    expect(save).to_be_disabled()
    press(row)
    expect(review.locator(".notice")).to_have_count(0)
    approve()
    press(south)
    expect(summary).to_contain_text("@north · @south")
    assert not inbox()
    press(review.locator(f'.og-mail-options input[value="{ids[1]}"]'))
    expect(summary).not_to_contain_text("@north")
    expect(north).not_to_be_checked()
    expect(save).to_be_disabled()
    approve()
    amended = "旅客：林晓\nQA812 · PVG → KIX\n原定抵达 2035-01-10 03:20 改为 2035-01-11 04:10"
    draft.fill(amended)
    expect(save).to_be_disabled()
    expect(choice).not_to_be_checked()
    expect(fields).to_contain_text("2035-01-10 03:20 → 2035-01-11 04:10")
    approve()
    capture("match", review)

    # The UI has not received the other device's pause yet. No IndexedDB record may be written.
    api("google/manage", "POST", kind="mail", action="pause")
    press(save)
    expect(draft).to_have_count(0)
    assert calls[-1].get("check") and not inbox()
    api("google/manage", "POST", kind="mail", action="resume")
    page.reload()
    press(search)
    press(row)
    expect(draft).to_be_editable()
    approve()
    selected = calls[-1]
    # A later scan supersedes this very list even though the grant is still active.
    api("google/mail", "POST", **calls[-2])
    press(save)
    expect(draft).to_have_count(0)
    assert calls[-1] == dict(selected, check=True) and not inbox()
    capture("expired", pane.locator(".og-mail-picker"))
    press(search)
    press(row)
    expect(draft).to_be_editable()
    approve()
    selected = calls[-1]
    draft_text = draft.input_value()
    page.route(mail_url, lambda r: r.fulfill(status=503, json={"detail": "private-error"}), times=1)
    press(save)
    expect(review.get_by_role("alert")).to_be_visible()
    expect(draft).to_have_value(draft_text)
    expect(review).not_to_contain_text("private-error")
    expect(save).to_have_accessible_name("重试暂存" if zh else "Retry save")
    assert not inbox()
    press(save)
    expect(review.get_by_role("status")).to_be_visible()
    assert calls[-1] == dict(selected, check=True)
    assert [(d["text"], d["tripId"]) for d in inbox()] == [(draft_text, trip)]

    # If the grant changes while disconnected, even a resumed account must
    # not restore a retry button or reuse the selection from the old grant.
    press(search)
    press(row)
    expect(draft).to_be_editable()
    approve()
    previous = inbox()
    def interrupt(route):
        assert route.request.post_data_json["check"]
        ctx.set_offline(True)
        route.abort("internetdisconnected")

    page.route(mail_url, interrupt, times=1)
    press(save)
    expect(page.locator('.orbit-google > [role="alert"]')).to_be_visible()
    expect(review).to_be_hidden()
    reads = len(calls)
    api("google/manage", "POST", kind="mail", action="pause")
    api("google/manage", "POST", kind="mail", action="resume")
    with page.expect_response(origin + "/api/google/status") as checked:
        ctx.set_offline(False)
    assert checked.value.ok
    expect(search).to_be_visible()
    expect(search).to_be_enabled()
    expect(pane.locator(".og-mail")).to_have_count(0)
    expect(draft).to_have_count(0)
    expect(save).to_have_count(0)
    assert inbox() == previous and len(calls) == reads
    print(width, "offline save discarded on changed grant, no replay or extra local write", flush=True)

    # Pasted material remains editable even when the Gmail grant is subsequently revoked.
    select("paste")
    draft.fill(amended)
    approve()
    select("busy")
    api("google/manage", "POST", kind="mail", action="remove")
    page.evaluate("window.dispatchEvent(new Event('focus'))")
    select("paste")
    expect(draft).to_have_value(amended)
    expect(summary).not_to_contain_text("@north")
    expect(save).to_be_disabled()
    approve()
    api(f"trips/items/{ids[0]}", "PATCH", end_time="04:30")
    expect(fields).to_contain_text("04:30", timeout=10000)
    expect(save).to_be_disabled()
    expect(summary).not_to_contain_text("@north")
    assert len(inbox()) == 1
    approve()
    press(save)
    expect(review.get_by_role("status")).to_be_visible()
    assert any(d.get("tripId") == trip and d["text"] == amended for d in inbox())
    capture("saved", review)
    press(review.get_by_role("button", name="打开原航段" if zh else "Open original flight"))
    expect(page.locator(f'[data-trip-item-id="{ids[0]}"]').first).to_be_visible()

    page.goto(origin + "/#agents")
    page.reload()
    select("paste")
    expect(draft).to_have_value("")
    draft.fill("Passenger: Lee\n9C1234 · Departure pending")
    expect(summary).to_contain_text("仅存文字" if zh else "Text only")
    expect(save).to_be_enabled()
    press(save)
    expect(review.get_by_role("status")).to_be_visible()
    assert len(inbox()) == 3 and any("9C1234" in d["text"] and not d.get("tripId") for d in inbox())

    # Losing the last candidate must not silently turn a reviewed flight into plain text.
    page.reload()
    select("paste")
    draft.fill(amended)
    approve()
    for leg in reversed(ids):
        api(f"trips/items/{leg}", "PATCH", badge="XX206")
    expect(fields.locator('input[type=radio]:not([value="text"])')).to_have_count(0, timeout=10000)
    expect(save).to_be_disabled()
    expect(review.get_by_role("alert")).to_be_visible()
    assert len(inbox()) == 3
    press(fields.locator('input[value="text"]'))
    expect(save).to_be_enabled()
    expect(summary).to_contain_text("仅存文字" if zh else "Text only")
    assert len(inbox()) == 3
    assert not errors and page.evaluate("document.documentElement.scrollWidth<=innerWidth+1"), errors
    print(width, "same-name travelers, cross-day, permissions, review reset, draft, exact flight, text only OK", flush=True)


def main():
    dist = Path(os.getenv("ORBIT_ACCEPTANCE_DIST", ROOT / "web/dist"))
    with tempfile.TemporaryDirectory() as tmp, server(dist, Path(tmp)) as origin, sync_playwright() as pw, \
            closing(pw.chromium.launch(channel="chrome", headless=True)) as browser:
        for width, height, zh in [(390, 844, True), (1440, 900, False), (430, 860, False), (1120, 860, True)]:
            with closing(browser.new_context(viewport={"width": width, "height": height}, has_touch=width < 500,
                    is_mobile=width < 500, reduced_motion="reduce", service_workers="block",
                    locale="zh-CN" if zh else "en-US")) as ctx:
                verify(ctx, origin, width, zh)


if __name__ == "__main__":
    main()
