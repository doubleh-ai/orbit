"""Verify trip upload cancellation and recovery in Chrome with a real, isolated backend."""

from contextlib import closing
import os
from pathlib import Path
import re
import tempfile

from playwright.sync_api import expect, sync_playwright

from verify_history_sync import register
from verify_upload_recovery import MIB, make_flate_pdf
from verify_workspace_sync import ROOT, server


def exercise(ctx, origin, width, lang, skin, theme, offline):
    api = register(ctx, origin, f"uploadqa{width}", lang)
    api("me/preferences", "PATCH", skin=skin, theme=theme)
    day = api("state")["today"]
    first, other = [api("projects", "POST", name=name, domain="trip", start_date=day, end_date=day)["id"]
                    for name in ("Alpha", "Beta")]
    ctx.route("**/*", lambda r: r.continue_() if r.request.url.startswith(origin + "/") else r.abort())
    page = ctx.new_page()
    page.set_default_timeout(7000)
    errors, held, requests, stages = [], [], [], []
    page.on("pageerror", lambda e: errors.append(str(e)))
    hold = ("PUT", "ingest/stage/resumable")

    def intercept(route):
        # Persist the chunk, parsed draft or document. Delay its receipt until after cancellation.
        req = route.request
        path = req.url.split(f"/api/trips/{first}/")[-1]
        requests.append((req.method, path, req.headers.get("x-orbit-upload-id"),
                         req.headers.get("x-orbit-upload-offset")))
        if path == "ingest/parse":
            stages.append(req.post_data_json["stage_id"])
        if (req.method, path) == hold and not held:
            response = route.fetch()
            assert response.ok, (path, response.status)
            held.append((route, response))
        else:
            route.continue_()

    def receipt():
        for _ in range(100):
            if held:
                return
            page.wait_for_timeout(75)
        raise AssertionError((hold, requests, errors))

    def release():
        route, response = held.pop()
        route.fulfill(response=response)

    def select(name):
        page.locator(f'.trip-toolbar .entity-pill[title="{name}"]').click()
        expect(page.locator(".trip-journey-title h2")).to_have_text(name)

    def vault():
        page.get_by_role("tab", name=re.compile("凭证网盘|存根|Vault")).first.click()
        expect(page.locator(".trip-vault-dropzone")).to_be_visible()

    def check_chunks(scope):
        rows = [row for row in requests if row[1].startswith(scope)]
        assert len({row[2] for row in rows}) == 1, rows
        assert [int(row[3]) for row in rows if row[0] == "PUT"] == list(range(0, 4 * MIB, MIB)), rows
        assert sum(row[1].endswith("/complete") for row in rows) == 1, rows

    def check_layout(control, name):
        box = control.bounding_box()
        assert box and 0 <= box["x"] and box["x"] + box["width"] <= width + 1, box
        assert width > 680 or box["height"] >= 44, box
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
        if output := os.getenv("ORBIT_ACCEPTANCE_DIR"):
            prefix = "trip-offline" if offline else "trip"
            page.screenshot(path=Path(output) / f"{prefix}-{name}-{width}.png")

    page.route(re.compile(r"/api/trips/\d+/(?:ingest/|documents(?:/|$))"), intercept)
    upload = re.compile("^(暂停上传|Pause upload)$")
    waiting = re.compile("^(暂停等待|Stop waiting)$")
    resume = re.compile("^(继续|Resume)$")
    def interrupt(panel, phase, pause):
        if offline and phase != "parse":
            ctx.set_offline(True)
            expect(panel).to_contain_text(re.compile("网络断开|connection failed"))
            ctx.set_offline(False)
            return panel.get_by_role("button", name=re.compile("^(重试|Retry)$"))
        panel.get_by_role("button", name=pause).click()
        return panel.get_by_role("button", name=resume)

    raw = make_flate_pdf(["Synthetic ticket"])
    pdf = {"name": "Ticket.pdf", "mimeType": "application/pdf",
           "buffer": raw.replace(b"%%EOF", b" " * (4 * MIB - len(raw)) + b"%%EOF")}
    modal = page.locator(".modal")
    form = modal.locator(".trip-import-form")
    text = "Hotel 15:00 check-in"
    page.goto(origin + "/#trips")
    for attempt in range(2):
        select("Alpha")
        page.locator(".trip-journey-actions").get_by_role("button", name=re.compile("导入|Import")).first.click()
        form.locator("textarea").first.fill(text)
        form.locator("input[type=file]").set_input_files(pdf)
        form.locator("button.primary").first.click()
        receipt()
        if not attempt:
            modal.locator(".modal-hd button").click()
            expect(modal).to_have_count(0)
            release()
            page.wait_for_timeout(400)
            assert len(requests) == 2, requests
            page.reload()

    # Pause during transfer, then again during parsing. Retain the file, typed notes and stage.
    for phase in ("upload", "parse"):
        receipt()
        go = interrupt(form, phase, upload if phase == "upload" else waiting)
        expect(go).to_be_enabled()
        expect(form.locator("textarea").first).to_have_value(text)
        expect(form.locator(".import-shot-meta")).to_contain_text(pdf["name"])
        check_layout(go, phase)
        hold = ("POST", "ingest/parse") if phase == "upload" else None
        release()
        go.click()
    expect(form.locator(".trip-stage-actions")).to_be_visible()
    assert len(stages) == 2 and stages[0] == stages[1]
    check_chunks("ingest/stage/resumable")
    modal.locator(".modal-hd button").click()
    expect(modal).to_have_count(0)
    assert not api(f"trips/{first}/hub")["documents"]

    # Cancel a queued file, pause its predecessor, switch trips and lose the final receipt.
    hold = ("PUT", "documents/resumable")
    vault()
    page.locator(".trip-vault-dropzone input").set_input_files([pdf, dict(pdf, name="Remove.pdf", buffer=raw)])
    page.get_by_role("button", name=re.compile("^(确认上传|Upload files)$")).click()
    receipt()
    jobs = page.locator(".notice > div")
    queued = jobs.filter(has_text="Remove.pdf")
    queued.get_by_role("button", name=re.compile("^(取消|Cancel)$")).click()
    expect(queued).to_have_count(0)
    job = jobs.filter(has_text=pdf["name"])
    for phase in ("vault", "receipt"):
        receipt()
        go = interrupt(job, phase, upload if phase == "vault" else waiting)
        expect(go).to_be_enabled()
        check_layout(go, phase)
        buttons = job.locator("button").evaluate_all("list => list.map(b => b.getBoundingClientRect().top)")
        assert len(buttons) == 2 and abs(buttons[1] - buttons[0]) < 2, buttons
        hold = ("POST", "documents/resumable/complete") if phase == "vault" else None
        release()
        if phase == "vault":
            select("Beta")
            vault()
            expect(job).to_have_count(0)
            select("Alpha")
            vault()
        go.click()
    expect(page.locator(".trip-doc-card")).to_have_count(1)
    check_chunks("documents")
    docs = api(f"trips/{first}/hub")["documents"]
    assert len(docs) == 1 and docs[0]["original_name"] == pdf["name"]
    assert not api(f"trips/{other}/hub")["documents"] and not errors, errors
    print(width, lang, skin, theme, "offline" if offline else "pause",
          "PASS close, reload, retry, queued cancel, trip switch, receipt recovery", flush=True)


def main(offline):
    dist = Path(os.getenv("ORBIT_ACCEPTANCE_DIST", ROOT / "web/dist"))
    with tempfile.TemporaryDirectory() as tmp, server(dist, Path(tmp)) as origin, sync_playwright() as pw, \
            closing(pw.chromium.launch(channel="chrome", args=["--disable-background-networking",
                    "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1"])) as browser:
        for width, height, lang, skin, theme in (
            (390, 844, "zh", "companion", "light"), (1440, 900, "en", "minimal", "dark"),
            (430, 860, "en", "companion", "light"), (1120, 860, "zh", "minimal", "dark"),
        ):
            with closing(browser.new_context(viewport={"width": width, "height": height}, locale=lang,
                         is_mobile=width < 500, has_touch=width < 500, reduced_motion="reduce",
                         service_workers="block")) as ctx:
                exercise(ctx, origin, width, lang, skin, theme, offline)


if __name__ == "__main__":
    main(offline=False)
    main(offline=True)
