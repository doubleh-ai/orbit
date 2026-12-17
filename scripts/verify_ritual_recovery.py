"""Local network fault injection for the evening dialog, including a lost receipt check."""
from contextlib import closing
from pathlib import Path
import os
import tempfile

from playwright.sync_api import expect, sync_playwright

from verify_history_sync import register
from verify_work_actions import capture
from verify_workspace_sync import ROOT, server


def exercise(ctx, origin, width, saved):
    label = f"{width}-{'saved' if saved else 'missing'}"
    api = register(ctx, origin, f"receipt{width}{int(saved)}", "zh")
    page = ctx.new_page()
    page.set_default_timeout(10000)
    path = origin + "/api/rituals/shutdown"
    drafts = []
    checks = []
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.route("**/*", lambda route: route.continue_() if route.request.url.startswith(origin + "/") else route.abort())

    def interrupt(route):
        drafts.append(route.request.post_data_json)
        if len(drafts) == 1:
            if saved:
                assert route.fetch().ok
            route.abort("connectionreset")
        else:
            route.continue_()

    def check(route):
        checks.append(route.request.post_data_json)
        if saved and len(checks) == 1:
            route.abort("connectionreset")
        else:
            route.continue_()

    page.route(path, interrupt)
    page.route(path + "/receipt", check)
    page.route(path + "/preview", lambda r: r.abort("connectionreset"), times=1)
    page.goto(origin + "/#life")
    page.locator(".life-rituals button").last.click()
    modal = page.get_by_role("dialog")
    text = modal.locator("textarea")
    confirm = modal.locator("button.primary")
    retry = modal.get_by_role("button", name="重新核对")
    expect(retry).to_be_visible()
    expect(confirm).to_be_disabled()
    draft = "保留我的草稿，恢复网络后核对。"
    text.fill(draft)
    retry.click()
    expect(confirm).to_be_enabled()
    expect(text).to_have_value(draft)
    confirm.click()
    if saved:
        expect(confirm).to_have_text("核对保存结果")
        expect(text).to_be_disabled()
        assert len(checks) == 1 and checks == drafts
    else:
        expect(modal.locator(".ritual-changed")).to_contain_text("尚未查到")
        expect(text).to_be_enabled()
        assert all(row["source"] != "shutdown" for row in api("journal")["journal_entries"])
    expect(text).to_have_value(draft)
    capture(page, label, "reconnect")
    confirm.click()
    expect(modal).to_be_hidden()
    assert len(drafts) == (1 if saved else 2)
    assert len(checks) == (2 if saved else 1)
    assert all(p == drafts[0] for p in [*drafts, *checks])
    state = api("state")
    notes = [note["body"] for note in state["journal_entries"] if note["source"] == "shutdown"]
    assert notes == [draft]
    assert len([item for item in state["triage"] if item["kind"] == "shutdown"]) == 1
    assert not errors
    print(label, "preview retry, draft, receipt-only recovery or explicit retry with same ID and one record passed", flush=True)


if __name__ == "__main__":
    dist = Path(os.getenv("ORBIT_ACCEPTANCE_DIST", ROOT / "web/dist"))
    with tempfile.TemporaryDirectory() as tmp, server(dist, Path(tmp)) as origin, sync_playwright() as pw, closing(
            pw.chromium.launch(channel="chrome", headless=True)) as browser:
        for width, height in ((390, 844), (1440, 900)):
            for saved in (True, False):
                with closing(browser.new_context(viewport={"width": width, "height": height}, locale="zh-CN",
                             is_mobile=width < 500, has_touch=width < 500, reduced_motion="reduce",
                             service_workers="block")) as ctx:
                    exercise(ctx, origin, width, saved)
