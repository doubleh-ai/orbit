"""Follow a busy day through Chrome, starting at the signed-out demo screen.

Use the existing build or set ORBIT_ACCEPTANCE_DIST. ORBIT_ACCEPTANCE_DIR keeps
the screenshots and per-case interaction records. No credentials are required.
Two separate calendar controls go under manual/. Pass --check-updates to also
exercise cross-window time changes and deletion in separate disposable cases.
"""

import argparse
from contextlib import closing
from datetime import datetime, timedelta
from itertools import product
import json
import os
from pathlib import Path
import re
import sqlite3
import sys
import tempfile
from time import monotonic
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from playwright.sync_api import expect, sync_playwright

from check_journey_budget import BUSY_CONTROLS, busy_routes, busy_zone_label
from ui_viewport_gate import GEOMETRIC_AUDIT_JS
from verify_workspace_sync import ROOT, server

sys.path.insert(0, str(ROOT))
from server import seed


def prepare(database, lang, theme):
    # Use a real local clock in a daytime zone even when the test runs just before midnight.
    now = next(t for zone in ("Asia/Shanghai", "Europe/London", "America/Los_Angeles", "Pacific/Auckland")
               if 8 <= (t := datetime.now(ZoneInfo(zone))).hour < 19)
    day = now.date()
    start = (now + timedelta(minutes=8)).strftime("%H:%M")
    end = (now + timedelta(minutes=38)).strftime("%H:%M")
    due = (day + timedelta(days=5)).isoformat()
    change = (day + timedelta(days=7)).isoformat()
    with closing(sqlite3.connect(database.as_uri() + "?mode=rw", uri=True)) as db, db:
        uid, = db.execute("SELECT id FROM users WHERE username='avery'").fetchone()
        db.execute("UPDATE users SET locale=?,theme=?,home_timezone=? WHERE id=?", (lang, theme, str(now.tzinfo), uid))
        db.execute("DELETE FROM schedule_blocks WHERE user_id=?", (uid,))
        db.execute("DELETE FROM triage_items WHERE user_id=?", (uid,))
        pid, = db.execute("SELECT id FROM projects WHERE owner_id=? AND slug='orbit-launch'", (uid,)).fetchone()
        task = seed.add_task(db, pid, "交付报告", "Deliver report", due=due, milestone=1)
        approval = seed.add_triage(db, uid, "action", "forge", "milestone_approval", "核对评审", "Review decision",
                                   [f"{due} → {change}"], [f"{due} → {change}"], pid=pid,
                                   payload=dict(task_id=task, old_due=due, new_due=change, review_minutes=12))
        slot = f"{start}–{end}"
        meeting = seed.add_triage(db, uid, "action", "tempo", "meeting_proposal", "临时协调会", "Ad hoc sync",
                                  [slot], [slot], payload=dict(date=day.isoformat(), start=start, end=end,
                                  title_zh="临时协调会", title_en="Ad hoc sync", block_kind="meeting"))
        seed.add_block(db, uid, (day + timedelta(days=1)).isoformat(), "09:30", "10:00",
                       "复核报告", "Review report", "human", "meeting")
        habit, = db.execute("SELECT id FROM habits WHERE user_id=? AND cadence='daily' AND active=1 LIMIT 1",
                            (uid,)).fetchone()
        db.execute("DELETE FROM habit_logs WHERE user_id=? AND habit_id=? AND log_date=?", (uid, habit, day.isoformat()))
        reminder = seed.add_triage(db, uid, "action", "iggy", "duty_reminder", "晚间打卡", "Evening check-in",
                                   payload=dict(duty_key=f"habit_evening:{habit}:{day}"))
        db.execute("UPDATE triage_items SET status='snoozed',wake_at=? WHERE id=?",
                   (int(now.replace(hour=20, minute=30).timestamp()), reminder))
    return dict(uid=uid, day=day.isoformat(), zone=str(now.tzinfo), task=task, due=due, change=change,
                approval=approval, meeting=meeting, start=start, end=end, reminder=reminder)


def exercise(ctx, base, database, width, lang, theme, folder, record):
    zh, mobile = lang == "zh", width < 500
    fixture = record["fixture"] = prepare(database, lang, theme)
    events, errors, posts, replies = [], [], [], []
    record.update(events=events, errors=errors, posts=posts, replies=replies, passed=False)
    started = monotonic()

    def local(route):
        req = route.request
        if not req.url.startswith(base + "/"):
            errors.append("Blocked outbound request")
            return route.abort()
        if req.method != "GET":
            posts.append(urlsplit(req.url).path)
        route.continue_()

    ctx.route("**/*", local)
    page = ctx.new_page()
    page.set_default_timeout(9500)
    page.on("pageerror", lambda e: errors.append(str(e)))

    def response(r):
        if r.url == base + "/api/me" and r.status == 401 and not posts:
            record["signed_out"] = True
        elif r.status >= 400:
            errors.append([urlsplit(r.url).path, r.status])

    def console(m):
        if m.type != "error":
            return
        if m.location.get("url") == base + "/api/me" and "401" in m.text and not posts:
            return
        errors.append(m.text)

    page.on("response", response)
    page.on("console", console)
    page.add_init_script("""
        window.steps=[];
        // Touch send can finish on pointer down before a click event fires.
        for(const type of ['pointerdown','input']) window.addEventListener(type, ev => {
            if(!ev.isTrusted) return;
            const el = ev.target.closest?.('button,textarea,a');
            steps.push([type, location.hash, el?.getAttribute('aria-label') || el?.innerText?.slice(0,60) || '',
                        el?.dataset.cabin || '', ev.pointerType || '',
                        el?.closest('.today-slot-receipt')?.dataset.blockId || '']);
        },true);
    """)

    def get(path):
        result = ctx.request.get(base + "/api/" + path)
        assert result.ok, (path, result.status)
        return result.json()

    def press(control):
        control.tap() if mobile else control.click()

    def capture(stage, target):
        target.evaluate("el => el.scrollIntoView({block:'center',behavior:'instant'})")
        expect(target).to_be_in_viewport(ratio=.9)
        rect = target.bounding_box()
        audit = page.evaluate(GEOMETRIC_AUDIT_JS)
        issues = {k: audit[k] for k in ("docOverflowPx", "viewportClip", "cardClip", "crushedText",
                                        "wrappedPills", "misalignedSelects", "dockOverlap") if audit[k]}
        events.append(dict(stage=stage, seconds=round(monotonic()-started, 2), route=urlsplit(page.url).fragment,
                           rect=rect, issues=issues, steps=page.evaluate("window.steps.splice(0)")))
        if folder:
            page.screenshot(path=folder / (stage + ".png"), animations="disabled")
        assert rect and rect["x"] >= -1 and rect["x"] + rect["width"] <= width + 1, rect
        assert not issues, (stage, issues)

    def open_chat():
        press(page.locator(".perch-stage:visible").first)
        expect(page.locator(".dock-composer textarea")).to_be_editable()

    def ask(stage, text, *expected):
        editor = page.locator(".dock-composer textarea")
        editor.fill(text)
        with page.expect_request(base + "/api/chat/stream") as sent:
            press(page.locator(".dock-send-circle"))
        request = sent.value.post_data_json
        assert not request["web_search"] and request["single_agent"]
        last = page.locator(".msg.agent[data-message-id] .msg-prose").last
        expect(last).to_contain_text(expected[0], timeout=12000)
        expect(page.locator(".dock-stop-btn")).to_be_hidden()
        receipt = get("chat/requests/" + request["request_id"])
        assert receipt["status"] == "done"
        reply = receipt["messages"][-1]
        body = reply["content"][lang]
        engine = reply["meta"]["engine"]["mode"]
        replies.append(dict(prompt=text, status=receipt["status"], id=reply["id"], engine=engine, body=body))
        assert engine == "local_planner" and all(fragment in body for fragment in expected), body
        shown = page.locator(f'.msg.agent[data-message-id="{reply["id"]}"] .msg-prose')
        for fragment in expected:
            expect(shown).to_contain_text(fragment)
        capture(stage, shown)
        return body

    try:
        page.goto(base)
        login = page.locator(".login-demo-btn")
        expect(login).to_be_visible()
        assert record.get("signed_out")
        for group, index in ((0, int(not zh)), (1, int(theme == "dark"))):
            button = page.locator(".login-pill-seg").nth(group).locator("button").nth(index)
            if button.get_attribute("aria-pressed") != "true":
                press(button)
        capture("01-login", login)
        with page.expect_response(base + "/api/auth/demo") as auth:
            press(login)
        assert auth.value.ok
        expect(page.locator(".today-page")).to_be_visible()
        assert page.evaluate("document.documentElement.classList.contains('dark')") == (theme == "dark")
        initial = get("state")
        assert initial["user"]["locale"] == lang and initial["today"] == fixture["day"]
        assert any(r["id"] == fixture["reminder"] for r in initial["snoozed"])
        assert initial["habits"] and not any(h.get("paused_today") for h in initial["habits"])
        assert not any(s["track"] == "human" for s in initial["schedule"])
        open_chat()
        tools = page.locator(".dock-more-btn")
        press(tools)
        search = page.locator(".dock-tools-panel .dock-web-btn")
        expect(search).to_have_attribute("aria-pressed", "true")
        press(search)
        expect(search).to_have_attribute("aria-pressed", "false")
        expect(tools).to_have_attribute("aria-expanded", "false")
        expect(tools).to_be_focused()
        expect(page.locator(".dock-tools-panel")).to_be_hidden()
        prompt = "我只有 20 分钟，先做什么？" if zh else "I only have 20 minutes. What should I do first?"
        ask("02-review", prompt, "12 分钟" if zh else "12 min", fixture["due"], fixture["change"])
        press(page.locator(".dock-close-btn"))
        item = fixture["meeting"]
        approve = page.locator(f"#today-item-{item} .today-review")
        capture("03-proposal", approve)
        with page.expect_response(base + f"/api/triage/{item}/decide") as decision:
            press(approve)
        assert decision.value.ok and decision.value.request.post_data_json["action"] == "approve"
        expect(approve).to_be_hidden()
        result = decision.value.json()
        assert result["status"] == "approved"
        record["decision"] = {k: result[k] for k in ("block_id", "date", "start", "end")}
        saved = get("state")
        slot, = [r for r in saved["schedule"] if r["track"] == "human"]
        assert [r for r in saved["today_schedule"] if r["track"] == "human"] == [slot]
        assert slot["kind"] == "meeting" and slot["id"] == result["block_id"] > 0
        assert slot["date"] == result["date"] == fixture["day"]
        assert slot["start"] == result["start"] == fixture["start"]
        assert slot["end"] == result["end"] == fixture["end"]
        title = slot["title"][lang]
        assert title == ("临时协调会" if zh else "Ad hoc sync")
        zone = saved["timezones"]["home"]["tz"]
        assert zone == fixture["zone"]
        zone_label = busy_zone_label(zone, slot["date"], slot["start"], lang)
        record["slot"] = dict(block_id=slot["id"], date=slot["date"], start=slot["start"], end=slot["end"],
                              title=title, zone=zone, zone_label=zone_label)
        receipt = page.locator(".today-slot-receipt")
        expect(receipt).to_have_count(1)
        expect(receipt).to_have_attribute("data-block-id", str(slot["id"]))
        expect(receipt).to_have_attribute("data-date", slot["date"])
        heading, tz = receipt.locator(".today-slot-title"), receipt.locator(".today-slot-zone")
        expect(heading).to_be_visible()
        expect(heading).to_have_text(title)
        expect(tz).to_be_visible()
        expect(tz).to_have_attribute("data-zone", zone)
        expect(tz).to_have_text(zone_label)
        label = f'{slot["start"]}–{slot["end"]}'
        expect(receipt).to_contain_text(label)
        expect(receipt).to_be_in_viewport(ratio=.9)
        expect(page.locator(".today-agenda-row").filter(has_text=title)).to_have_count(0)
        assert urlsplit(page.url).fragment in ("", "triage")
        (start, end), = re.findall(r"(\d{2}:\d{2})–(\d{2}:\d{2})", receipt.inner_text())
        record["receipt"] = dict(block_id=int(receipt.get_attribute("data-block-id")),
                                 date=receipt.get_attribute("data-date"), start=start, end=end,
                                 title=heading.inner_text().strip(), zone=tz.get_attribute("data-zone"),
                                 zone_label=tz.inner_text().strip())
        assert record["receipt"] == record["slot"]
        capture("04-receipt", receipt)

        if record["mode"] == "updates":
            # Change only the meeting created in this disposable demo. Leave Today mounted
            # and let the normal workspace observer pick up each new server revision.
            url = base + f'/api/schedule/blocks/{slot["id"]}'
            headers = {"X-Orbit-CSRF": get("me")["csrf"]}
            new_start = datetime.fromisoformat(f'{slot["date"]}T{slot["start"]}') + timedelta(minutes=30)
            moved = dict(start=new_start.strftime("%H:%M"), end=(new_start + timedelta(minutes=30)).strftime("%H:%M"))
            changed = ctx.request.patch(url, data=moved, headers=headers, params={"expected_version": slot["edit_version"]})
            assert changed.ok, changed.status
            updated, = [r for r in get("state")["today_schedule"] if r["id"] == slot["id"]]
            assert all(updated[k] == moved[k] for k in moved) and updated["date"] == slot["date"]
            expect(receipt).to_contain_text(f'{updated["start"]}–{updated["end"]}', timeout=15000)
            expect(receipt).not_to_contain_text(label)
            expect(receipt).to_have_attribute("data-block-id", str(updated["id"]))
            expect(heading).to_have_text(title)
            expect(tz).to_have_text(zone_label)
            expect(page.locator(".today-agenda-row").filter(has_text=title)).to_have_count(0)
            capture("05-updated", receipt)
            removed = ctx.request.delete(url, headers=headers, params={"expected_version": updated["edit_version"]})
            assert removed.ok, removed.status
            assert not any(r["id"] == slot["id"] for r in get("state")["today_schedule"])
            expect(receipt).to_have_count(0, timeout=15000)
            expect(page.locator(".today-page")).to_be_visible()
            expect(page.locator(".today-agenda-row").filter(has_text=title)).to_have_count(0)
            capture("06-removed", page.locator(".today-focus-readout"))
            assert posts.count(f"/api/triage/{item}/decide") == 1 and not errors
            record.update(passed=True, moved=moved, removed=slot["id"])
            return

        if record["mode"] == "manual":
            press(receipt)
            page.wait_for_url("**/#schedule")
            block = page.locator(f'.blk[data-kind="meeting"][data-block-id="{slot["id"]}"]')
            button = block.locator(".blk-title-button")
            expect(button).to_be_focused()
            expect(block).to_contain_text(title)
            expect(block).to_have_attribute("title", f"{title} ({label})")
            expect(block).to_be_in_viewport(ratio=.95)
            # capture() scrolls the target into view. Verify focus and occlusion first.
            hit = button.evaluate("""el => {
                const r = el.getBoundingClientRect();
                return el.contains(document.elementFromPoint(r.left + r.width/2, r.top + r.height/2));
            }""")
            record["calendar"] = dict(block_id=int(block.get_attribute("data-block-id")),
                                      title=block.get_attribute("title"), hit=hit,
                                      focused=button.evaluate("el => el === document.activeElement"))
            assert hit and record["calendar"]["focused"]
            capture("04-calendar", block)
            press(page.locator('[data-cabin="triage"]:visible').first)
            page.wait_for_url("**/#triage")
            expect(page.locator(".today-page")).to_be_visible()
        open_chat()
        shortened = ask("05-reply", prompt, "简短回复" if zh else "short reply", "2 分钟" if zh else "2 min")
        assert ("12 分钟" if zh else "12 min") not in shortened
        ask("06-pause", "累了，别再提醒打卡。" if zh else "I'm tired. Pause habit reminders today.",
            "今天的习惯提醒已暂停" if zh else "Habit reminders are paused for today")
        ask("07-tomorrow", "收工了，明天第一件事是什么？" if zh else "Done for today. What's first tomorrow?",
            "复核报告" if zh else "Review report", "09:30")
        state = get("state")
        assert state["habits"] and all(h["paused_today"] for h in state["habits"])
        record["focus_before_after"] = [s["focus_summary"]["today_focus_min"] for s in (initial, state)]
        assert state["focus_summary"]["today_focus_min"] == initial["focus_summary"]["today_focus_min"]
        assert [r["id"] for r in state["schedule"] if r["track"] == "human"] == [slot["id"]]
        with closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)) as db:
            assert db.execute("SELECT due_date FROM tasks WHERE id=?", (fixture["task"],)).fetchone() == (fixture["due"],)
            assert db.execute("SELECT status FROM triage_items WHERE id=?", (fixture["approval"],)).fetchone() == ("pending",)
            assert db.execute("SELECT status,wake_at FROM triage_items WHERE id=?",
                              (fixture["reminder"],)).fetchone() == ("dismissed", None)
            assert db.execute("SELECT day FROM assistant_pauses WHERE user_id=?", (fixture["uid"],)).fetchall() == [(fixture["day"],)]
        assert posts.count("/api/chat/stream") == len({r["id"] for r in replies}) == 4
        assert posts.count(f"/api/triage/{item}/decide") == 1
        assert {step[4] for event in events for step in event["steps"] if step[0] == "pointerdown"} == {
            "touch" if mobile else "mouse"
        }
        assert not errors, errors
        record.update(passed=True, scheduled=slot["id"], paused=len(state["habits"]), reminder_dismissed=True,
                      due_unchanged=True, approval_pending=True)
    finally:
        if not record["passed"] and folder:
            page.screenshot(path=folder / "failed.png", animations="disabled")
        record["remaining"] = page.evaluate("window.steps")
        steps = [step for stage in events for step in stage["steps"]] + record["remaining"]
        record["counts"] = dict(presses=sum(s[0] == "pointerdown" for s in steps),
                                inputs=sum(s[0] == "input" for s in steps),
                                cabin_changes=len(busy_routes(events, record["remaining"])) - 1,
                                chat_posts=posts.count("/api/chat/stream"),
                                extra_chat_posts=max(0, posts.count("/api/chat/stream") - len(replies)))
        record["seconds"] = round(monotonic()-started, 2)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    cases = list(product(((1440, 900), (390, 844)), ("zh", "en"), ("light", "dark")))
    cases.extend([((1120, 860), "en", "light"), ((430, 860), "zh", "light"), ((430, 860), "en", "light")])
    parser.add_argument("--case", choices=[f"{w}-{l}-{t}" for (w, _), l, t in cases])
    parser.add_argument("--check-updates", action="store_true",
                        help="also verify receipt updates and deletion in disposable phone/desktop controls")
    args = parser.parse_args()
    dist = Path(os.getenv("ORBIT_ACCEPTANCE_DIST", ROOT / "web/dist"))
    out = os.getenv("ORBIT_ACCEPTANCE_DIR")
    with sync_playwright() as pw, closing(pw.chromium.launch(channel="chrome", headless=True)) as browser:
        modes = ["receipt", "manual"] + (["updates"] if args.check_updates else [])
        for mode, ((width, height), lang, theme) in product(modes, cases):
            name = f"{width}-{lang}-{theme}"
            if args.case and name != args.case:
                continue
            if mode != "receipt" and name not in BUSY_CONTROLS:
                continue
            folder = Path(out) / ("" if mode == "receipt" else mode) / name if out else None
            if folder:
                folder.mkdir(parents=True, exist_ok=True)
            record = dict(case=name, mode=mode, chrome=browser.version, viewport=[width, height])
            with tempfile.TemporaryDirectory() as tmp, server(dist, Path(tmp)) as base, closing(browser.new_context(
                viewport=dict(width=width, height=height), locale=lang, is_mobile=width < 500, has_touch=width < 500,
                reduced_motion="reduce", service_workers="block",
            )) as ctx:
                try:
                    exercise(ctx, base, Path(tmp) / "db/orbit.db", width, lang, theme, folder, record)
                finally:
                    if folder:
                        (folder / "report.json").write_text(json.dumps(record, indent=2, ensure_ascii=False))
            print(mode, name, record["passed"], record["seconds"], flush=True)


if __name__ == "__main__":
    main()
