"""Per-tab selections and exact Drive draft handoff. No external network or OAuth."""
from contextlib import closing
import os
from pathlib import Path
import tempfile

from playwright.sync_api import expect, sync_playwright

from verify_history_sync import register
from verify_workspace_sync import ROOT, server


def verify(ctx, origin, width, zh):
    api = register(ctx, origin, f"sheetscopy{width}", "zh" if zh else "en")
    api("me/preferences", "PATCH", home_timezone="Asia/Shanghai", theme="light" if width < 500 else "dark",
        skin="minimal" if width in (390, 1120) else "companion")
    api("google/begin", "POST", kind="files", lifetime="ongoing", demo=True)
    ctx.route("**/*", lambda r: r.continue_() if r.request.url.startswith(origin + "/") else r.abort())
    ctx.add_init_script("""sessionStorage.setItem('orbit.focus_agents_tab','time');
        sessionStorage.setItem('orbit.google.open','1');sessionStorage.setItem('orbit.google.kind','files');""")
    errors, writes = [], []
    base = origin + "/api/google/"
    uid = api("state")["user"]["id"]
    today = f"orbit.chat.draft.{uid}.router"
    ctx.add_init_script(f"""if (!localStorage.getItem('{today}'))
      localStorage.setItem('{today}', JSON.stringify({{text:'unsent Today message',version:'1-1'}}));""")
    a, b = ctx.new_page(), ctx.new_page()
    for page in (a, b):
        page.set_default_timeout(5500)
        page.on("pageerror", lambda err: errors.append(str(err)))
        page.on("request", lambda r: writes.append(r.post_data_json) if r.url == base+"confirm" else None)
        page.goto(origin+"/#agents")

    def button(page, cn, en):
        return page.locator(".orbit-google").get_by_role("button", name=cn if zh else en, exact=True)

    def select(page, address):
        panel = page.locator(".og-pane")
        panel.get_by_label("工作表范围或单元格" if zh else "Sheet range or cell", exact=True).fill(address)
        button(page, "读取所选文件", "Read selected file").click()
        expect(panel.locator(".og-sheet tbody td")).to_have_text("1300" if address.upper() == "B2" else "-300")
        return panel

    def copies():
        return a.evaluate("""() => new Promise((resolve,reject)=>{
          const r=indexedDB.open("orbit.private-input",1);
          r.onsuccess=()=>{
            const db=r.result, req=db.transaction("inbox").objectStore("inbox").getAll();
            req.onsuccess=()=>{db.close();resolve(req.result.map(x=>x.text))};
            req.onerror=()=>reject(req.error);
          };
        })""")

    def snap(page, el, stage):
        el.evaluate("el=>el.scrollIntoView({block:'center'})")
        expect(el).to_be_in_viewport()
        assert el.evaluate("""el=>el.scrollWidth<=el.clientWidth+1 &&
            [...el.querySelectorAll("button,input,textarea")].every(node=>{
              const r=node.getBoundingClientRect();return r.left>=-1 && r.right<=innerWidth+1;
            })""")
        if out := os.getenv("ORBIT_ACCEPTANCE_DIR"):
            Path(out).mkdir(parents=True, exist_ok=True)
            page.screenshot(path=Path(out)/f"drive-{width}-{stage}.png", animations="disabled")

    for page in (a,b):
        select(page, "B2").locator(".og-copy summary").click()
        card = page.locator(".og-import")
        expect(card.locator("textarea")).to_have_value("1300")
        if page is a:
            # Reject only the next private-inbox insert. Never fake a successful receipt.
            a.evaluate("""() => {
              const add = IDBObjectStore.prototype.add;
              IDBObjectStore.prototype.add = function() {
                const req = add.apply(this,arguments);
                if (this.name==='inbox') {
                  IDBObjectStore.prototype.add = add;
                  this.transaction.abort();
                }
                return req;
              }
            }""")
            card.locator("button").click()
            expect(card.get_by_role("alert")).to_contain_text("未能暂存" if zh else "Couldn’t save")
            expect(card.locator("textarea")).to_have_value("1300")
            expect(card.locator("textarea")).to_be_enabled()
            assert not copies()
        card.locator("button").click()
        expect(card.locator("textarea")).to_be_disabled()
        expect(card.locator("p")).to_be_visible()
    assert copies() == ["1300"], copies()
    expect(b.locator(".og-import")).to_contain_text("已在本机" if zh else "Already in")
    snap(b, b.locator(".og-import"), "saved")
    dialog = b.get_by_role("dialog").filter(has=b.locator("textarea.area"))
    b.evaluate("""() => {
        const get = IDBObjectStore.prototype.get;
        IDBObjectStore.prototype.get = function() {
            const req = get.apply(this,arguments);
            if (this.name==='inbox') {
                IDBObjectStore.prototype.get = get;
                this.transaction.abort();
            }
            return req;
        };
    }""")
    updated = "京都酒店 · 1,300 日元" if zh else "Kyoto hotel · JPY 1,300"
    for expected in ("1300", updated):
        b.locator(".og-import button").click()
        if expected == "1300":
            retry = b.get_by_role("dialog").get_by_role("button", name="重试" if zh else "Retry", exact=True)
            expect(retry).to_be_visible()
            expect(b.get_by_role("dialog")).not_to_contain_text("unsent Today message")
            retry.click()
        field = dialog.locator("textarea.area")
        expect(field).to_have_value(expected)
        expect(field).to_be_enabled()
        # Select-all + Backspace before typing a replacement used to unbind the receipt.
        field.fill("")
        field.fill(updated)
        expect(dialog.locator(".private-inbox-item strong").filter(has_text="1300")).to_have_count(0)
        expect(dialog.get_by_role("button", name="在今天的聊天中继续" if zh else "Continue in Today chat")).to_be_disabled()
        if width < 500:
            assert dialog.locator(".input-capture .btn:visible").evaluate_all(
                "items=>items.length>=4 && items.every(el=>el.getBoundingClientRect().height>=44)")
        snap(b, dialog, "resume")
        b.keyboard.press("Escape")
        expect(dialog).not_to_be_visible()
    assert copies() == ["1300"]
    assert b.evaluate("key => JSON.parse(localStorage.getItem(key)).text", today) == "unsent Today message"
    b.reload()
    select(b, "b2").locator(".og-copy summary").click()
    b.locator(".og-import button").click()
    expect(b.locator(".og-import")).to_contain_text("已在本机" if zh else "Already in")
    b.locator(".og-import button").click()
    expect(dialog.locator("textarea.area")).to_have_value(updated)
    dialog.locator("textarea.area").fill("")
    b.keyboard.press("Escape")
    expect(dialog).not_to_be_visible()
    b.locator(".og-import button").click()
    expect(dialog.locator("textarea.area")).to_have_value("1300")
    b.keyboard.press("Escape")
    expect(dialog).not_to_be_visible()
    # A foreground tab loses its source while the other tab removes a copy.
    a.evaluate("""() => new Promise((resolve,reject) => {
      const r = indexedDB.open("orbit.private-input",1);
      r.onsuccess = () => {
        const db = r.result, tx = db.transaction("inbox","readwrite");
        tx.objectStore("inbox").clear();
        tx.oncomplete = () => {db.close();const c=new BroadcastChannel("orbit:private-inbox");
            c.postMessage(null); c.close(); resolve()};
        tx.onabort = () => reject(tx.error);
      };
    })""")
    expect(b.locator(".og-import [role=alert]")).to_contain_text("已移除" if zh else "was removed")
    b.locator(".og-import button").click()
    expect(b.locator(".og-import [role=status]")).to_be_visible()
    b.locator(".og-import button").click()
    expect(dialog.locator("textarea.area")).to_have_value("1300")
    b.keyboard.press("Escape")
    expect(dialog).not_to_be_visible()
    # Equal text from a different cell must remain independent, as must intentional edits.
    for text in ["1300", "\t1300"]:
        select(a, "B3").locator(".og-copy summary").click()
        a.locator(".og-import textarea").fill(text)
        a.locator(".og-import button").click()
        expect(a.locator(".og-import [role=status]")).to_be_visible()
        a.reload()
    assert sorted(copies()) == ["\t1300", "1300", "1300"], copies()
    a.reload()
    b.reload()
    first, second = select(a, "B2"), select(b, "B3")
    for page, value, changed in ((a, "1245", "1300 → 1245"), (b, "-200", "-300 → -200")):
        page.locator(".og-pane").get_by_label("新值" if zh else "New value", exact=True).fill(value)
        button(page, "预览改动", "Preview change").click()
        expect(page.locator(".og-change")).to_contain_text(changed)
    button(a, "确认写入", "Confirm write").click()
    expect(first.locator(".og-banner [role=status] strong")).to_have_text("已写入" if zh else "Saved")
    button(b, "确认写入", "Confirm write").click()
    expect(second.locator(".og-conflict input")).to_have_value("-200")
    assert api("google/file", "POST", file_id="sample-sheet", area="B2:B3")["rows"] == [["1245"], ["-300"]]
    expect(second.locator(".og-conflict dd")).to_have_text(["-300"])
    snap(b, second.locator(".og-conflict"), "version")

    # Mimic a configured Picker without requesting credentials or loading Google.
    def configured(route):
        response = route.fetch()
        route.fulfill(response=response, json={**response.json(), "demo": False, "picker": True, "configured": True})

    a.route(base+"status", configured)
    a.reload()
    picker = button(a, "打开 Google 文件选择器", "Open Google Picker")
    expect(picker).to_be_enabled()
    a.evaluate("() => {window.originalOpen = window.open; window.open = () => null;}")
    picker.click()
    alert = a.locator(".og-pane [role=alert]")
    expect(alert).to_contain_text("允许弹窗" if zh else "Allow pop-ups")
    link = a.locator(".og-pane").get_by_label("已授权的文件链接或 ID" if zh else "Authorized file URL or ID")
    expect(link).to_be_focused()
    snap(a, alert, "blocked")
    a.evaluate("() => {window.open = window.originalOpen;}")
    # Only the exact popup may return a selection or a failure.
    ctx.route(base+"picker", lambda r: r.fulfill(content_type="text/html", body="<title>Picker fixture</title>"))
    for reply in ({"orbitDriveError": True}, {"orbitDrive": None}, {"orbitDrive": "sample-doc"}):
        with a.expect_popup() as opening:
            picker.click()
        win = opening.value
        expect(win).to_have_title("Picker fixture")
        a.evaluate("window.postMessage({orbitDrive:'unexpected'},location.origin)")
        expect(link).to_have_value("")
        with win.expect_event("close"):
            win.evaluate("data=>{opener.postMessage(data,location.origin); window.close()}", reply)
        if "orbitDriveError" in reply:
            expect(alert).to_contain_text("未能选取" if zh else "Couldn’t select")
            expect(link).to_be_focused()
        else:
            expect(link).to_have_value(reply["orbitDrive"] or "")
    link.fill("https://docs.google.com/document/d/sample-doc/edit")
    expect(alert).not_to_be_visible()
    read = button(a, "读取所选文件", "Read selected file")
    a.route(base+"file", lambda r: r.fulfill(json={"kind": "doc", "name":"Example",
            "truncated":True, "text":"A" * 12000}), times=1)
    read.click()
    expect(a.locator(".og-pane")).to_contain_text("12,000")
    expect(a.locator(".og-import textarea")).to_have_value("A"*12000)
    # Do not merge PDFs that happen to have the same name but different bytes.
    for pdf, count in (("JVBERi0x", 4), ("JVBERi0x", 4), ("JVBERi0y", 5)):
        link.fill("sample-pdf")
        a.route(base+"file", lambda r: r.fulfill(json={"kind":"pdf","name":"ticket.pdf","pdf":pdf}), times=1)
        read.click()
        expect(a.locator(".og-import textarea")).to_have_value("ticket.pdf")
        a.locator(".og-import button").click()
        expect(a.locator(".og-import [role=status]")).to_be_visible()
        assert len(copies()) == count
    # Lose just the metadata write. The next open must recover the original
    # PDF in the dedicated editor without losing replacement text on disk.
    a.evaluate("""() => {
      const put=IDBObjectStore.prototype.put;
      IDBObjectStore.prototype.put=function(value,key) {
        const req=put.apply(this,arguments);
        if(this.name==='drafts' && String(key).endsWith('~input') && value.route?.inboxId && value.files?.length){
          IDBObjectStore.prototype.put=put;
          this.transaction.abort();
        }
        return req;
      };
    }""")
    a.locator(".og-import button").click()
    expect(a.get_by_role("dialog").locator(".import-shot-meta strong")).to_have_text("ticket.pdf")
    expect(a.locator(".input-capture")).to_contain_text("未完整保存" if zh else "not fully saved")
    a.locator(".input-capture textarea.area").fill("PDF memo")
    a.reload()
    link.fill("sample-pdf")
    a.route(base+"file", lambda r: r.fulfill(json={"kind":"pdf","name":"ticket.pdf","pdf":"JVBERi0y"}), times=1)
    read.click()
    a.locator(".og-import button").click()
    expect(a.locator(".og-import [role=status]")).to_be_visible()
    a.locator(".og-import button").click()
    expect(a.locator(".input-capture textarea.area")).to_have_value("PDF memo")
    expect(a.get_by_role("dialog").locator(".import-shot-meta strong")).to_have_text("ticket.pdf")
    a.keyboard.press("Escape")
    # Never read the default tab or inherit an earlier range from a pasted link.
    area = a.locator(".og-pane").get_by_label("工作表范围或单元格" if zh else "Sheet range or cell", exact=True)
    sheet_url = "https://docs.google.com/spreadsheets/d/sample-sheet/edit"
    link.fill(sheet_url+"?gid=0#gid=0&range=G17")
    expect(area).to_have_value("G17")
    a.route(base+"file", lambda r: r.fulfill(json={"kind":"sheet", "name":"Costs", "shared":True,
        "resolved_area":"'Trip costs'!G17", "rows":[["Projected"]]}), times=1)
    with a.expect_request(base+"file") as read_link:
        read.click()
    payload = read_link.value.post_data_json
    assert (payload["file_id"], payload["gid"], payload["area"]) == ("sample-sheet", 0, "G17")
    assert sheet_url not in read_link.value.post_data
    expect(a.locator(".og-pane .og-sheet tbody td")).to_have_text("Projected")
    link.fill(sheet_url+"?gid=1#gid=2&range=A1")
    expect(read).to_be_disabled()
    link.fill(sheet_url+"#gid=1")
    expect(area).to_have_value("")
    expect(read).to_be_disabled()
    area.fill("A1")
    expect(read).to_be_enabled()
    # Two legal spreadsheet cells can exceed the old backup reader's 64k limit.
    cells = ["A" * 33000, "B" * 33000]
    long_text = "\t".join(cells)
    link.fill("sample-sheet")
    a.route(base+"file", lambda r: r.fulfill(json={"kind":"sheet", "name":"Notes",
        "resolved_area":"Sheet1!A1:B1", "rows":[cells], "shared":True}), times=1)
    read.click()
    a.locator(".og-copy summary").click()
    expect(a.locator(".og-import textarea")).to_have_value(long_text)
    a.locator(".og-import button").click()
    expect(a.locator(".og-import [role=status]")).to_be_visible()
    a.locator(".og-import button").click()
    draft = a.locator(".input-capture")
    expect(draft.locator("textarea.area")).to_have_value(long_text)
    with a.expect_download() as download:
        draft.get_by_role("button", name="下载草稿备份" if zh else "Download draft backup").click()
    # Make success distinguishable from leaving the same editor on screen.
    draft.locator("textarea.area").fill("local change")
    draft.locator('input[accept*="json"]').set_input_files({
        "name": "orbit-draft.json", "mimeType": "application/json", "buffer": download.value.path().read_bytes()})
    a.wait_for_function("value => document.querySelector('.input-capture textarea.area')?.value===value", arg=long_text)
    assert not draft.evaluate("el => el.scrollWidth > el.clientWidth+1")
    assert len(writes) == 2 and not errors, (writes, errors)
    print(width, "Drive dedup, direct resume, independent selections & stale version OK", flush=True)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp, server(
        Path(os.getenv("ORBIT_ACCEPTANCE_DIST", ROOT/"web/dist")), Path(tmp)
    ) as origin, sync_playwright() as pw, closing(pw.chromium.launch(channel="chrome",
        args=["--disable-background-networking", "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1"])) as browser:
        for width, height, zh in [(390, 844, True), (1440, 900, False), (430, 860, False), (1120, 860, True)]:
            with closing(browser.new_context(viewport={"width": width, "height": height},
                    locale="zh-CN" if zh else "en-US", is_mobile=width < 500, has_touch=width < 500,
                    reduced_motion="reduce", service_workers="block")) as ctx:
                verify(ctx, origin, width, zh)
