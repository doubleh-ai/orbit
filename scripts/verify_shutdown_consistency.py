"""Verify evening shutdown keeps calendar mute and edits only the reviewed journal revision."""
from contextlib import closing
import os
from pathlib import Path
import tempfile

from playwright.sync_api import expect, sync_playwright

from verify_history_sync import register
from verify_work_actions import capture
from verify_workspace_sync import ROOT, server


def exercise(ctx, origin, width, lang):
    label = f"{width}-{lang}"
    api = register(ctx, origin, f"done{width}{lang}", lang)
    api("me/preferences", "PATCH", theme="light" if lang == "zh" else "dark",
        skin="companion" if width < 500 else "minimal", focus_dnd=False, quiet_hours="22:00-08:00")
    api("rituals/shutdown", "POST", note="初稿" if lang == "zh" else "First draft", roll_unfinished=False)
    original = next(r for r in api("journal")["journal_entries"] if r["source"] == "shutdown")
    page = ctx.new_page()
    errors, writes = [], []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.route("**/*", lambda r: r.continue_() if r.request.url.startswith(origin + "/") else r.abort())
    page.on("request", lambda req: writes.append(req.post_data_json) if req.url.endswith("/api/rituals/shutdown") else None)
    page.set_default_timeout(8500)
    page.goto(origin + "/#life")
    op = page.locator(".life-rituals button").last
    dialog = page.get_by_role("dialog")
    note = dialog.locator("textarea")
    submit = dialog.locator("button.primary")
    focus = dialog.locator('input[type="checkbox"]').last
    op.click()
    expect(note).to_have_value(original["body"])
    expect(focus).not_to_be_checked()
    note.fill("")
    expect(submit).to_be_disabled()
    mine = "已核对行程，明天补上车票。" if lang == "zh" else "Checked the itinerary. Add the train ticket tomorrow."
    theirs = "明天下午提前半小时出发。" if lang == "zh" else "Leave half an hour earlier tomorrow."
    note.fill(mine)
    api("journal/" + original["id"], "PATCH", body=theirs)
    with page.expect_response(origin + "/api/rituals/shutdown") as res:
        submit.click()
    assert res.value.status == 412 and "enable_dnd" not in writes[0]
    review = dialog.locator(".life-review")
    expect(review).to_contain_text(theirs)
    expect(note).to_have_value(mine)
    expect(submit).to_be_disabled()
    assert dialog.evaluate("e => e.scrollWidth <= e.clientWidth + 1")
    capture(page, label, "review")
    review.locator("button").last.click()
    expect(note).to_have_value(mine)
    assert api("journal")["journal_entries"][0]["body"] == theirs
    # Keep the draft, then explicitly combine it with the peer's note.
    final = mine + "\n" + theirs
    note.fill(final)
    submit.evaluate("b => {b.click(); b.click()}")
    expect(dialog).to_be_hidden()
    assert len(writes) == 2 and "enable_dnd" not in writes[-1]
    state = api("state")
    assert not state["user"]["focus_dnd"] and state["user"]["quiet_hours"] == "22:00-08:00"
    entries = [r for r in state["journal_entries"] if r["source"] == "shutdown"]
    assert len(entries) == 1 and entries[0]["body"] == final and entries[0]["id"] == original["id"]
    page.reload()
    op.click()
    expect(note).to_have_value(final)
    focus.press("Space")
    submit.click()
    expect(dialog).to_be_hidden()
    fresh = api("state")["user"]
    assert fresh["focus_dnd"] and fresh["quiet_hours"] == "22:00-08:00"
    assert writes[-1]["enable_dnd"] and not writes[-1].get("note")
    assert not errors
    print(label, "prefill, compare, preserve draft, single submit, reload and explicit focus change passed", flush=True)


if __name__ == "__main__":
    dist = Path(os.getenv("ORBIT_ACCEPTANCE_DIST", ROOT / "web/dist"))
    with tempfile.TemporaryDirectory() as tmp, server(dist, Path(tmp)) as origin, sync_playwright() as pw, closing(
            pw.chromium.launch(channel="chrome", headless=True)) as browser:
        for width, height in ((390, 844), (1440, 900)):
            for language in ("zh", "en"):
                with closing(browser.new_context(viewport={"width": width, "height": height}, locale=language,
                             is_mobile=width < 500, has_touch=width < 500, reduced_motion="reduce",
                             service_workers="block")) as context:
                    try:
                        exercise(context, origin, width, language)
                    except Exception:
                        capture(context.pages[-1], f"{width}-{language}", "failed")
                        raise
