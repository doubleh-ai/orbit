"""Exercise the installed web share receiver in isolated, local Chrome.

Use .venv/bin/python scripts/verify_share_intake.py. Optional ORBIT_ACCEPTANCE_DIST
selects the local build. ORBIT_ACCEPTANCE_DIR saves snapshots of synthetic inputs.
"""
from contextlib import closing
import os
import re
from pathlib import Path
import tempfile

from playwright.sync_api import expect, sync_playwright

from verify_history_sync import register
from verify_workspace_sync import ROOT, server


# Use a real multipart document navigation with the manifest's file field. The
# installed worker must handle the request and the redirect must open Orbit.
SHARE = r"""
async ({text, files, hold}) => {
    const form = document.createElement("form");
    Object.assign(form, {action: "/share-target", method:"post", enctype:"multipart/form-data"});
    const input = document.createElement("input");
    Object.assign(input, {type:"hidden", name:"text", value:text});
    form.append(input);
    const transfer = new DataTransfer();
    for (const [name, pad] of files) {
        let file;
        if (name.endsWith(".pdf")) {
            // A valid, blank, single-page PDF with an optional unused binary
            // stream. This exercises byte limits without a real receipt.
            let pdf = "%PDF-1.4\n";
            const xrefs = [];
            const add = body => {
                xrefs.push(String(pdf.length).padStart(10, "0") + " 00000 n \n");
                pdf += xrefs.length + " 0 obj\n" + body + "\nendobj\n";
            };
            add("<</Type/Catalog/Pages 2 0 R>>");
            add("<</Type/Pages/Kids[3 0 R]/Count 1>>");
            add("<</Type/Page/Parent 2 0 R/MediaBox[0 0 72 72]/Resources<<>>>>");
            add("<</Length " + pad + ">>\nstream\n" + " ".repeat(pad) + "\nendstream");
            const index = pdf.length;
            pdf += "xref\n0 5\n0000000000 65535 f \n" + xrefs.join("");
            pdf += "trailer\n<</Size 5/Root 1 0 R>>\nstartxref\n" + index + "\n%%EOF\n";
            file = new File([pdf], name, {type:"application/pdf"});
        } else {
            const canvas = document.createElement("canvas");
            canvas.width = 96; canvas.height = 40;
            const ctx = canvas.getContext("2d");
            ctx.fillStyle = "#186445"; ctx.fillRect(0, 0, 96, 40);
            ctx.fillStyle = "#fff"; ctx.fillText("TEST", 10, 24);
            const blob = await new Promise(r => canvas.toBlob(r));
            file = new File([blob, new Uint8Array(pad)], name, {type:"image/png"});
        }
        transfer.items.add(file);
    }
    const media = document.createElement("input");
    Object.assign(media, {type:"file", name:"media", multiple:true, files:transfer.files});
    if (files.length) form.append(media);
    if (hold) {
        const result = await fetch(form.action, {method:"POST", body:new FormData(form)});
        const url = new URL(result.url);
        if (!url.searchParams.has("delivery") || url.origin !== location.origin) throw Error("missing delivery");
        return result.url;
    }
    document.body.append(form);
    form.submit();
}
"""


def scenario(ctx, origin, width, temporary):
    mobile = width == 390
    lang = "zh" if mobile else "en"
    api = register(ctx, origin, f"share{width}{int(temporary)}", lang)
    api("me/preferences", "PATCH", skin="companion" if mobile else "minimal")
    errors, writes = [], []

    def local_only(route):
        req = route.request
        if not req.url.startswith(origin + "/"):
            return route.abort()
        if req.method == "POST" and req.url.startswith(origin + "/api/") and not req.url.startswith(origin + "/api/auth/"):
            writes.append(req.url.split("?")[0].removeprefix(origin))
            return route.abort()
        return route.continue_()

    ctx.route("**/*", local_only)
    page = ctx.new_page()
    page.set_default_timeout(9000)
    page.on("pageerror", lambda err: errors.append(str(err)))
    home = page.locator(".today-page")
    panel = page.locator(".input-capture")
    source = panel.locator("textarea")
    file = panel.locator(".import-shot-meta strong")
    saved = panel.get_by_role("status")
    choice = panel.get_by_role("button", name="选择草稿" if mobile else "Choose a draft", exact=True)

    def report(message):
        assert not errors and not writes, (errors, writes)
        print(width, "temporary" if temporary else "regular", "PASS", message, flush=True)

    def press(button):
        button.tap() if mobile else button.click()

    def snap(stage):
        assert page.evaluate("""() => [...document.querySelectorAll('html,.modal,.input-capture')]
            .every(el => el.scrollWidth <= el.clientWidth + 1)"""), stage
        if folder := os.getenv("ORBIT_ACCEPTANCE_DIR"):
            if mobile:
                page.wait_for_timeout(250)  # avoid transient touch highlights
            Path(folder).mkdir(parents=True, exist_ok=True)
            page.screenshot(path=Path(folder) / f"{width}-{stage}.png", animations="disabled")

    def send(text, *files, hold=False):
        args = {"text": text, "files": files, "hold": hold}
        if hold:
            return page.evaluate(SHARE, args)
        with page.expect_navigation(wait_until="domcontentloaded") as nav:
            page.evaluate(SHARE, args)
        assert nav.value.ok
        expect(home).to_be_visible()
        page.locator(".input-capture,.toast").first.wait_for()
        expect(page).not_to_have_url(re.compile(r"[?&](?:delivery|shared|share_error)="))
        assert not text or text.replace(" ", "%20") not in page.url

    def open_import():
        press(page.locator(".today-heading-actions button").first)
        expect(source).to_be_enabled()

    def close():
        if mobile:
            press(page.locator(".modal").get_by_role("button", name="关闭", exact=True).first)
        else:
            page.keyboard.press("Escape")
        expect(panel).to_have_count(0)

    def autosaved(text, filename=None):
        expect(source).to_be_enabled()
        expect(source).to_have_value(text)
        if filename:
            expect(file).to_have_text(filename)
        else:
            expect(file).to_have_count(0)
        expect(saved).to_have_text("已自动暂存到本机" if mobile else "Autosaved on device")
        assert not errors and not writes, (errors, writes)

    def pick(name):
        press(choice)
        item = page.get_by_role("option").filter(has_text=name)
        expect(item).to_have_count(1)
        press(item)

    def rejected(pattern, stage):
        expect(page.locator(".toast")).to_contain_text(re.compile(pattern, re.I))
        expect(panel).to_have_count(0)
        snap(stage)

    if temporary:
        page.add_init_script("localStorage.setItem('orbit.device.no-cache', '1')")
    page.goto(origin)
    expect(home).to_be_visible()
    for _ in range(120):
        if page.evaluate("!!navigator.serviceWorker.controller"):
            break
        page.wait_for_timeout(100)
    else:
        raise AssertionError("Worker did not take control")
    page.reload()
    expect(home).to_be_visible()
    manifest = ctx.request.get(origin + "/manifest.webmanifest").json()["share_target"]
    accepted = manifest["params"]["files"][0]["accept"]
    assert {"image/png", "image/jpeg", "image/webp", "application/pdf"} <= set(accepted)
    assert manifest["action"] == "/share-target" and manifest["method"] == "POST"
    assert manifest["enctype"] == "multipart/form-data" and manifest["params"]["files"][0]["name"] == "media"

    if not temporary:
        open_import()
        source.fill("Original draft")
        autosaved("Original draft")
        close()
        send("Boarding ticket", ("Ticket.png", 0))
        autosaved("Boarding ticket", "Ticket.png")
        expect(choice).to_contain_text("Ticket.png")
        expect(panel.locator(".import-shot-thumb")).to_have_js_property("naturalWidth", 96)
        snap("ticket")
        close()
        page.reload()
        expect(home).to_be_visible()
        open_import()
        original = "今天的草稿" if mobile else "Today draft"
        pick(original)
        autosaved("Original draft")
        pick("Ticket.png")
        autosaved("Boarding ticket", "Ticket.png")
        expect(panel.locator(".import-shot-thumb")).to_have_js_property("naturalHeight", 40)
        report("cancel and reload preserved both Today and the shared PNG")

        # Previously, staging a new file into an empty Today slot erased the
        # index of all prior shares, despite their data still occupying disk.
        pick(original)
        source.fill("")
        expect(source).to_have_value("")
        close()
        send("Harbor receipt", ("Harbor.pdf", 4_300_000))
        autosaved("Harbor receipt", "Harbor.pdf")
        expect(choice).to_contain_text("Harbor.pdf")
        snap("pdf")
        close()
        page.reload()
        expect(home).to_be_visible()
        open_import()
        press(choice)
        expect(page.get_by_role("option")).to_have_count(3)
        snap("recovered")
        press(page.get_by_role("option").filter(has_text="Ticket.png"))
        autosaved("Boarding ticket", "Ticket.png")
        pick("Harbor.pdf")
        autosaved("Harbor receipt", "Harbor.pdf")
        pick(original)
        expect(source).to_have_value("")
        expect(file).to_have_count(0)
        close()
        report("emptying Today and receiving a 4.3 MB PDF kept both named files available")

        send("Two files", ("One.png", 0), ("Two.pdf", 0))
        rejected(r"未导入.*一份附件|Nothing imported.*one file", "multiple")
        send("Too big", ("Large.png", 8 * 1024 * 1024))
        rejected(r"8\s*(M|兆)", "oversize-image")
        send("Too big PDF", ("Large.pdf", 15 * 1024 * 1024))
        rejected(r"15\s*(M|兆)", "oversize-pdf")
        open_import()
        press(choice)
        expect(page.get_by_role("option")).to_have_count(3)
        press(page.get_by_role("option").filter(has_text=original))
        expect(source).to_have_value("")
        expect(file).to_have_count(0)
        close()
        report("multiple files and oversized attachments rejected without retaining partial drafts")

    else:
        send("Temporary file", ("Blue.png", 0))
        rejected(r"临时设备|shared device|temporary device", "temporary-file")
        send("Temporary text")
        expect(source).to_have_value("Temporary text")
        expect(saved).to_have_text("草稿仅保留在本页" if mobile else "Draft stays on this page")
        expect(file).to_have_count(0)
        snap("temporary-text")
        page.reload()
        expect(home).to_be_visible()
        open_import()
        expect(source).to_have_value("")
        expect(choice).to_have_count(0)
        close()
        report("temporary mode rejected files and kept shared text only until reload")

    # Two deliveries can be pending together. The system opens a new tab
    # for the second one while the first attachment is still being edited.
    first_text = "Cedar" if temporary else ""
    first = send(first_text, *([] if temporary else [("Cedar.png", 0)]), hold=True)
    second = send("Elm", *([] if temporary else [("Elm.pdf", 0)]), hold=True)
    assert first != second
    page.goto(first)
    expect(source).to_be_enabled()
    if temporary:
        expect(source).to_have_value(first_text)
    else:
        autosaved(first_text, "Cedar.png")
    other = ctx.new_page()
    other.on("pageerror", lambda err: errors.append(str(err)))
    other.goto(second)
    next_panel = other.locator(".input-capture")
    expect(next_panel.locator("textarea")).to_have_value("Elm")
    if temporary:
        expect(next_panel.locator(".import-shot-meta")).to_have_count(0)
    else:
        expect(next_panel.locator(".import-shot-meta strong")).to_have_text("Elm.pdf")
        expect(next_panel.get_by_role("status")).to_have_text("已自动暂存到本机" if mobile else "Autosaved on device")
    page.bring_to_front()
    expect(source).to_have_value(first_text)
    if temporary:
        press(choice)
        expect(page.get_by_role("option")).to_have_count(2)
        expect(page.get_by_role("option").filter(has_text="Elm")).to_have_count(0)
        press(page.get_by_role("option").filter(has_text=first_text))
    else:
        expect(file).to_have_text("Cedar.png")
        press(choice)
        expect(page.get_by_role("option")).to_have_count(5)
        expect(page.get_by_role("option").filter(has_text="Elm.pdf")).to_be_visible()
        snap("live-choices")
        press(page.get_by_role("option").filter(has_text="Elm.pdf"))
        autosaved("Elm", "Elm.pdf")
        pick("Cedar.png")
        autosaved("", "Cedar.png")
    other.close()
    page.goto(second)
    expect(page.locator(".toast")).to_contain_text(re.compile("没有收到|No shared content", re.I))
    expect(panel).to_have_count(0)
    if not temporary:
        expect(page.locator(".toast")).to_be_hidden()
        open_import()
        pick("Cedar.png")
        autosaved("", "Cedar.png")
        pick("Elm.pdf")
        autosaved("Elm", "Elm.pdf")
        press(choice)
        expect(page.get_by_role("option")).to_have_count(5)
        snap("two-windows")
        press(page.get_by_role("option").filter(has_text="Elm.pdf"))
        close()
    report("two queued deliveries opened separately, stayed distinct, and could not be replayed")

    # Queue a delivery in the real worker, then change the browser's session
    # without notifying it. A request from an uncontrolled tab can replace
    # the same cookie. The next account must not receive the previous share.
    pending = send("Pending only", *([] if temporary else [("Dormant.png", 0)]), hold=True)
    if temporary:
        assert no_temporary_data(page)
    else:
        assert page.evaluate("""async url => {
            const delivery = new URL(url).searchParams.get("delivery");
            return !!await caches.match("/__orbit_share_inbox__?delivery=" + delivery);
        }""", pending), "normal share was not queued"
    before = api("me")["user"]["id"]
    next_api = register(ctx, origin, f"other{width}{int(temporary)}", lang)
    assert next_api("me")["user"]["id"] != before
    page.goto(pending)
    expect(home).to_be_visible()
    expect(page.locator(".toast")).to_be_visible()
    expect(panel).to_have_count(0)
    expect(page).not_to_have_url(re.compile(r"[?&](?:delivery|shared|share_error)="))
    snap("temporary-cross" if temporary else "normal-cross")
    open_import()
    expect(source).to_have_value("")
    expect(file).to_have_count(0)
    expect(choice).to_have_count(0)
    expect(panel.locator(".private-inbox")).to_have_count(0)
    report("a different signed-in account could not receive or reopen pending content")


def no_temporary_data(page):
    return page.evaluate("""async () => {
        if ([localStorage, sessionStorage].some(store => Object.keys(store).some(k =>
            k.startsWith("orbit.chat.draft.") || /Temporary text|Temporary file|Pending only/.test(store[k])))) return false;
        for (const key of await caches.keys()) {
            const cache = await caches.open(key);
            if ((await cache.keys()).some(r => new URL(r.url).pathname === "/__orbit_share_inbox__")) return false;
        }
        if (!(await indexedDB.databases()).some(db => db.name === "orbit-chat-drafts")) return true;
        const db = await new Promise((resolve, reject) => {
            const request = indexedDB.open("orbit-chat-drafts");
            request.onsuccess = () => resolve(request.result);
            request.onerror = () => reject(request.error);
        });
        try {
            return await new Promise((resolve, reject) => {
                const request = db.transaction("drafts").objectStore("drafts").count();
                request.onsuccess = () => resolve(request.result === 0);
                request.onerror = () => reject(request.error);
            });
        } finally { db.close(); }
    }""")


def main():
    dist = Path(os.getenv("ORBIT_ACCEPTANCE_DIST", ROOT / "web/dist"))
    with tempfile.TemporaryDirectory() as tmp, server(dist, Path(tmp)) as origin, sync_playwright() as pw:
        with closing(pw.chromium.launch(channel="chrome", args=[
            "--disable-background-networking", "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1",
        ])) as browser:
            for width, height, temporary in [(390, 844, True), (1440, 900, False), (390, 844, False), (1440, 900, True)]:
                with closing(browser.new_context(
                    viewport={"width": width, "height": height}, locale="zh-CN" if width == 390 else "en-US",
                    has_touch=width == 390, is_mobile=width == 390, service_workers="allow",
                    user_agent=pw.devices["Pixel 7"]["user_agent"] if width == 390 else None,
                    reduced_motion="reduce",
                )) as ctx:
                    scenario(ctx, origin, width, temporary)


if __name__ == "__main__":
    main()
