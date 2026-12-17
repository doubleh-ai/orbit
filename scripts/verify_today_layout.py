"""Check Today with long names, timezone changes and stale actions in temporary Orbit."""

import argparse
from contextlib import closing
from datetime import date, datetime, timedelta, timezone
from itertools import product
from pathlib import Path
import secrets
import sqlite3
import subprocess
import sys
import tempfile

from playwright.sync_api import expect, sync_playwright

from verify_workspace_sync import ROOT, server

sys.path.insert(0, str(ROOT))
from server import seed


def prepare(database, uid, skin, language, theme):
    zone = "Asia/Shanghai" if language == "zh" else "America/New_York"
    day = date.fromisoformat(seed.today_in(zone))
    wake = datetime(day.year + 1, 7, 2, 16, 30, tzinfo=timezone.utc)
    future = (day + timedelta(days=2)).isoformat()
    past = (day - timedelta(days=2)).isoformat()
    with closing(sqlite3.connect(database.as_uri() + "?mode=rw", uri=True)) as db, db:
        db.execute("UPDATE users SET skin=?,locale=?,theme=?,home_timezone=?,display_name=? WHERE id=?",
                   (skin, language, theme, zone, "VeryLongDisplayName" * 3, uid))
        db.execute("DELETE FROM triage_items WHERE user_id=?", (uid,))
        seed.add_triage(db, uid, "action", "navi", "personal_reminder", "确认路线", "Review route")
        plan = dict(start="18:00", end="18:45", title_zh="接口对齐会", title_en="Interface sync",
                    block_kind="meeting", timezone=zone)
        live = seed.add_triage(db, uid, "action", "tempo", "meeting_proposal",
                               "与 Alex、Lin 的接口对齐会（18:00 上海）", "Interface sync (18:00 Shanghai)",
                               ["结论：18:00–18:45 上海 · 10:00 伦敦 · 19:00 东京", f"日期：{future}"],
                               ["Proposal: 18:00–18:45 Shanghai · 10:00 London · 19:00 Tokyo", f"Date: {future}"],
                               payload=dict(plan, date=future))
        stale = seed.add_triage(db, uid, "action", "tempo", "meeting_proposal", "旧会议", "Past meeting",
                                [past], [past], payload=dict(plan, date=past))
        focus = seed.add_triage(db, uid, "action", "tempo", "schedule_proposal", "原定专注", "Past focus",
                                [past], [past], payload=dict(plan, date=past, block_kind="focus"))
        db.execute("UPDATE triage_items SET snooze_count=2 WHERE id=?", (live,))
        title = "LongReminderName" * 5
        later = seed.add_triage(db, uid, "action", "navi", "personal_reminder", title, title)
        db.execute("UPDATE triage_items SET status='snoozed', wake_at=? WHERE id=?", (int(wake.timestamp()), later))
        seed.add_triage(db, uid, "briefing", "navi", "welcome", title, title)
    return live, stale, focus, later, future, wake


# Inspect every character, not just the bounding rectangle of the whole label.
LINES = """(element,phrase) => {
  const start=element.textContent.indexOf(phrase);
  if (start<0) throw Error("Missing expected text: " + phrase);
  const walker=document.createTreeWalker(element,NodeFilter.SHOW_TEXT);
  const lines=new Set();
  let n, pos=0;
  while ((n=walker.nextNode())) {
    for(let i=0;i<n.length;i++,pos++) {
      if(pos<start || pos>=start+phrase.length || !n.data[i].trim()) continue;
      const range=document.createRange();
      range.setStart(n,i);range.setEnd(n,i+1);
      lines.add(Math.round(range.getBoundingClientRect().top));
    }
  }
  return lines.size;
}"""


def verify(ctx, origin, database, uid, size, skin, language, theme, args):
    width, _ = size
    case = f"{width}-{skin}-{language}-{theme}"
    live, stale, focus, later, future, wake = prepare(database, uid, skin, language, theme)
    page = ctx.new_page()
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.goto(origin + "/#triage")
    expect(page.locator(".today-page")).to_be_visible()
    expect(page.locator("html")).to_have_attribute("data-skin", skin)
    expect(page.locator("html.dark")).to_have_count(int(theme == "dark"))
    expand = page.locator(".today-decisions + button[aria-expanded=false]")
    if expand.count():
        expand.click()
    card = page.locator(f"#today-item-{live}")
    if page.locator(f".today-hero[data-featured='{live}']").count():
        page.locator(".today-hero-action").click()
        card = page.locator(".today-feature-details")
    expect(card).to_be_visible()
    names = ["上海", "伦敦", "东京"] if language == "zh" else ["Shanghai", "London", "Tokyo"]
    phrases = [f"{clock} {city}" for clock, city in zip(("18:00–18:45", "10:00", "19:00"), names)]
    split = [text for text in [*phrases, future] if card.locator("ul").evaluate(LINES, text) != 1]
    old = page.locator(f"#today-item-{stale}")
    expect(old.locator("summary")).to_be_visible()
    old.locator("summary").press("Enter")
    expect(old.locator("li")).to_be_visible()
    stale_actions = old.locator(".today-decision-actions button").count()
    expect(page.locator(f"#today-item-{focus} .today-reschedule")).to_be_enabled()
    fold = page.locator("details.today-fold").first
    def visit(loc):
        if width < 500:
            loc.tap()
        else:
            loc.press("Enter")

    visit(fold.locator("summary"))
    restore = fold.locator("button").first
    expect(restore).to_be_enabled()
    activity = page.locator("details.today-fold").nth(1)
    visit(activity.locator("summary"))
    archive = activity.locator("button").first
    expect(archive).to_be_enabled()
    overflow = page.locator(".today-page,.today-heading,.today-decision,.today-decision-actions,.today-fold,.today-fold-row,.today-fold-controls").evaluate_all(
        "els=>els.filter(el=>el.scrollWidth > el.clientWidth+1).map(el=>el.className)")
    if args.shots:
        args.shots.mkdir(exist_ok=True, parents=True)
        for suffix, element in (("heading", page.locator(".today-heading")), ("meeting", card), ("later", fold)):
            element.evaluate("el=>el.scrollIntoView({block:'center',behavior:'instant'})")
            element.screenshot(path=args.shots / f"{case}-{suffix}.png")
    archive.evaluate("el=>el.scrollIntoView({block:'end',behavior:'instant'})")
    if args.shots:
        page.screenshot(path=args.shots / f"{case}-bottom.png")
    if not args.observe:
        for control in (archive, restore):
            obscured = control.evaluate("""el=>{
                const {x,y,width,height}=el.getBoundingClientRect();
                const hit=document.elementFromPoint(x+width/2,y+height/2);
                return el.contains(hit)?null:[el.textContent,x,y,hit?.className];
            }""")
            assert not obscured, (case, obscured)
    ctx.set_offline(True)
    expect(card.locator(".today-decision-actions button").first).to_be_disabled()
    protected = restore.is_disabled() and archive.is_disabled()
    print(case, f"split={split} stale={stale_actions} overflow={overflow} offline={protected}", flush=True)
    if args.observe:
        return
    assert not split and not overflow and stale_actions == 1 and protected
    expect(card.locator(".today-decision-actions button")).to_have_count(5)
    if width < 500:
        buttons = page.locator(".today-decision-actions .btn:visible, .today-fold .btn:visible")
        assert buttons.evaluate_all("els=>els.every(el=>el.getBoundingClientRect().height>=40)")
        actions = card.locator(".today-decision-actions")
        assert actions.locator("button").last.bounding_box()["width"] >= actions.bounding_box()["width"] - 1
    expect(fold.locator("time")).to_contain_text(str(wake.year))
    expect(fold.locator("small")).to_contain_text("UTC+8" if language == "zh" else "UTC-4")
    expect(fold.locator("time")).to_contain_text("00:30" if language == "zh" else "12:30")
    ctx.set_offline(False)
    expect(restore).to_be_enabled()
    # If the original meeting became stale in another tab while the time picker
    # was open, reconnect must close the picker without submitting its values.
    visit(card.get_by_role("button", name="其他时间" if language == "zh" else "More times"))
    picker = page.locator(".today-form input[type=datetime-local]")
    expect(picker).to_be_visible()
    ctx.set_offline(True)
    expect(page.locator(".today-form button[type=submit]")).to_be_disabled()
    with closing(sqlite3.connect(database.as_uri() + "?mode=rw", uri=True)) as db, db:
        db.execute("UPDATE triage_items SET payload_json=json_set(payload_json,'$.date','2001-01-01') WHERE id=?", (live,))
    ctx.set_offline(False)
    expect(picker).not_to_be_visible()
    expect(page.locator(f"#today-item-{live} .today-decision-actions button")).to_have_count(1)
    with page.expect_response(lambda r: r.url.endswith(f"/triage/{later}/wake")) as waking:
        visit(restore)
    assert waking.value.ok
    expect(page.get_by_text("稍后提醒" if language == "zh" else "Snoozed", exact=False)).not_to_be_visible()
    state = ctx.request.get(origin + "/api/state").json()
    assert any(card["id"] == later for card in state["triage"]) and not state["snoozed"]
    assert any(item["id"] == live and item["stale"] for item in state["triage"])
    assert not errors, errors


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--dist", type=Path)
    parser.add_argument("--shots", type=Path)
    parser.add_argument("--observe", action="store_true", help="Record pre-fix behavior without assertions on fixes")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="orbit-today-layout-") as folder:
        temp = Path(folder)
        output = args.dist or temp / "web"
        if not args.dist:
            subprocess.run(["node_modules/.bin/vite", "build", "--outDir", output], check=True, cwd=ROOT / "web")
        assert (output / "index.html").is_file()
        with server(output, temp) as origin, sync_playwright() as pw, closing(
                pw.chromium.launch(channel="chrome", headless=True)) as browser:
            with closing(browser.new_context()) as initial:
                auth = initial.request.post(origin + "/api/auth/register", data={
                    "username": "layoutcheck", "password": secrets.token_urlsafe(20), "locale": "zh",
                })
                assert auth.ok
                uid = auth.json()["user"]["id"]
                storage = initial.storage_state()
            for size, skin, language, theme in product([(390, 844), (1440, 900)], ["minimal", "companion"],
                                                       ["zh", "en"], ["light", "dark"]):
                w, h = size
                with closing(browser.new_context(viewport={"width": w, "height": h}, storage_state=storage,
                        is_mobile=w < 500, has_touch=w < 500, service_workers="block", reduced_motion="reduce")) as ctx:
                    ctx.route("**/*", lambda r: r.continue_() if r.request.url.startswith(origin + "/") else r.abort())
                    verify(ctx, origin, temp / "db" / "orbit.db", uid, size, skin, language, theme, args)
