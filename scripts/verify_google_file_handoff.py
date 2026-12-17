"""Google write recovery, stale permissions and sheet coordinates. Loopback fixtures only."""
from contextlib import closing
import os
from pathlib import Path
import tempfile

from playwright.sync_api import expect, sync_playwright

from verify_history_sync import register
from verify_workspace_sync import ROOT, server


def verify(ctx, origin, width, zh):
    api = register(ctx, origin, f"sheet{width}", "zh" if zh else "en")
    api("me/preferences", "PATCH", home_timezone="Asia/Shanghai", theme="light" if width < 500 else "dark",
        skin="minimal" if width in (390, 1120) else "companion")
    for kind in ("files", "calendar"):
        api("google/begin", "POST", kind=kind, lifetime="ongoing", demo=True)
    errors, posts, reads = [], [], []
    base = origin + "/api/google/"
    ctx.route("**/*", lambda r: r.continue_() if r.request.url.startswith(origin + "/") else r.abort())
    page = ctx.new_page()
    page.set_default_timeout(7000)
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.on("request", lambda r: posts.append(r.post_data_json["ticket"]) if r.url == base+"confirm" else None)
    page.on("request", lambda r: reads.append(r.url.split("/")[-1]) if r.url.startswith(base+"receipt/") else None)
    page.add_init_script("""sessionStorage.setItem('orbit.focus_agents_tab','time');
        sessionStorage.setItem('orbit.google.open','1');sessionStorage.setItem('orbit.google.kind','files');""")
    page.goto(origin+"/#agents")
    card = page.locator(".orbit-google")
    pane = card.locator(".og-pane")
    area = pane.get_by_label("工作表范围或单元格" if zh else "Sheet range or cell", exact=True)
    value = pane.get_by_label("新值" if zh else "New value", exact=True)

    def button(cn, en):
        return card.get_by_role("button", name=cn if zh else en, exact=True)

    def snap(locator, stage):
        locator.evaluate("el=>el.scrollIntoView({block:'center'})")
        expect(locator).to_be_in_viewport()
        assert card.evaluate("""el=>el.scrollWidth<=el.clientWidth+1 &&
            [...el.querySelectorAll("button,input,textarea")].every(node=>{
              const r=node.getBoundingClientRect();return r.left>=-1 && r.right<=innerWidth+1;
            })""")
        if width < 500:
            assert pane.locator(".select-btn:visible").evaluate_all(
                "items=>items.every(el=>el.getBoundingClientRect().height>=44)")
        if out := os.getenv("ORBIT_ACCEPTANCE_DIR"):
            Path(out).mkdir(parents=True, exist_ok=True)
            page.screenshot(path=Path(out)/f"file-{width}-{stage}.png", animations="disabled")

    def select(address):
        area.fill(address)
        button("读取所选文件", "Read selected file").click()
        expect(pane.locator(".og-sheet")).to_be_visible()

    def drop(route):
        reply = route.fetch()
        assert reply.ok and reply.json()["status"] == "done"
        route.abort()

    # Private notes and the proposed Google edit are independent. Opening a
    # preview, cancelling or retrying a read must never replace either with raw cells.
    def copy_editor():
        editor = pane.locator(".og-copy textarea")
        if not editor.is_visible():
            pane.locator(".og-copy summary").click()
        expect(editor).to_be_enabled()
        return editor

    read = button("读取所选文件", "Read selected file")
    save = button("暂存到私人收件箱", "Save to private inbox")
    note = "Reviewed fare · my notes only"
    select("B2:B3")
    copy_editor().fill(note)
    read.click()
    expect(area).to_be_enabled()
    expect(copy_editor()).to_have_value(note)
    page.route(base+"file", lambda r: r.fulfill(status=503, json={}), times=1)
    read.click()
    expect(area).to_be_enabled()
    expect(copy_editor()).to_have_value(note)
    expect(save).to_be_disabled()
    read.click()
    expect(save).to_be_enabled()
    expect(copy_editor()).to_have_value(note)

    # A source change must never attach the old notes to a new snapshot.
    def changed(route):
        source = route.fetch().json()
        source["rows"] = [["1700"], ["-300"]]
        route.fulfill(json=source)
    pane.locator(".og-copy summary").click()
    expect(pane.locator(".og-copy textarea")).to_be_hidden()
    page.route(base+"file", changed, times=1)
    read.click()
    expect(pane.locator(".og-copy textarea")).to_be_visible()
    expect(copy_editor()).to_have_value("1700\n-300")
    expect(card).not_to_contain_text("确认已失效" if zh else "preview expired")
    recover = button("恢复上次编辑", "Restore my edits")
    snap(recover, "private-draft")
    recover.click()
    expect(copy_editor()).to_have_value(note)
    expect(recover).to_have_count(0)
    select("B2")
    expect(recover).to_have_count(0)
    expect(copy_editor()).to_have_value("1300")
    copy_editor().fill(note)
    value.fill("1350")
    button("预览改动", "Preview change").click()
    expect(pane).to_contain_text("1300 → 1350")
    button("取消", "Cancel").click()
    expect(value).to_have_value("1350")
    expect(copy_editor()).to_have_value(note)
    # A temporary outage while both drafts are active must not display the
    # previous value as freshly checked, or lose the private copy on recovery.
    page.route(base+"file", lambda r: r.fulfill(status=503, json={}), times=1)
    read.click()
    expect(pane.locator(".og-conflict")).to_be_visible()
    expect(button("预览改动", "Preview change")).to_have_count(0)
    expect(value).to_have_value("1350")
    button("重新核对", "Check again").click()
    expect(button("预览改动", "Preview change")).to_be_enabled()
    button("保留表格原样", "Keep current value").click()
    expect(copy_editor()).to_have_value(note)
    assert not posts and not reads
    value.fill("1247")
    button("预览改动", "Preview change").click()
    expect(pane).to_contain_text("1300 → 1247")
    snap(pane.locator(".og-banner"), "preview")
    page.route(base+"confirm", drop, times=1)
    page.route(base+"receipt/files/*", lambda r: r.fulfill(status=503, json={}), times=1)
    button("确认写入", "Confirm write").click()
    check = button("查询原操作", "Check receipt")
    expect(check).to_be_enabled()
    assert len(posts) == 1 and posts == reads
    page.reload()
    expect(check).to_be_enabled()
    refs = page.evaluate("Object.entries(sessionStorage).filter(([k])=>k.startsWith('orbit.google.pending.'))")
    assert len(refs) == 1 and refs[0][1].split(".")[-1] == posts[0] and len(refs[0][1]) == 57
    expect(button("确认写入", "Confirm write")).to_have_count(0)
    check.click()
    expect(pane.locator(".og-banner [role=status] strong")).to_have_text("已写入" if zh else "Saved")
    assert reads == posts * 2
    assert page.evaluate("!Object.keys(sessionStorage).some(k=>k.startsWith('orbit.google.pending.'))")
    assert api("google/file", "POST", file_id="sample-sheet", area="B2")["rows"] == [["1247"]]
    page.reload()
    select("B2:B3")
    grid = pane.locator(".og-sheet")
    expect(grid.locator("tbody th")).to_have_text(["2", "3"])
    expect(grid.locator("tbody td")).to_have_text(["1247", "-300"])
    expect(value).to_have_count(0)
    snap(grid, "range")
    select(" AA19 ")
    expect(grid.locator("thead th").last).to_have_text("AA")
    expect(grid.locator("tbody th")).to_have_text("19")
    expect(value).to_be_enabled()
    value.fill("=1+1")
    expect(button("预览改动", "Preview change")).to_be_disabled()
    value.fill("100")
    button("预览改动", "Preview change").click()
    expect(pane.locator(".og-change")).to_contain_text("AA19")
    button("取消", "Cancel").click()
    # A second device pauses a file permission while the local copy preview remains open.
    pane.locator(".og-copy summary").click()
    pane.locator("textarea").fill("synthetic private draft")
    api("google/manage", "POST", kind="files", action="pause")
    button("暂存到私人收件箱", "Save to private inbox").click()
    expect(button("恢复", "Resume")).to_be_enabled()
    expect(pane).not_to_contain_text("synthetic private draft")
    assert page.evaluate("""async()=>new Promise((resolve,reject)=>{
        const open=indexedDB.open("orbit.private-input",1);
        open.onsuccess=()=>{const db=open.result;
          if (!db.objectStoreNames.contains("inbox")){db.close();resolve(0);return;}
          const count=db.transaction("inbox").objectStore("inbox").count();
          count.onsuccess=()=>{db.close();resolve(count.result)};
          count.onerror=reject;
        };
        open.onupgradeneeded=()=>open.result.createObjectStore("inbox",{keyPath:"id"});
        open.onerror=reject;
    })""") == 0
    expect(pane.locator(".og-copy")).to_have_count(0)
    button("恢复", "Resume").click()
    expect(area).to_be_enabled()
    button("断开整个账号", "Disconnect account").click()
    confirm = button("确认断开并清除缓存", "Disconnect and clear cache")
    expect(confirm).to_be_enabled()
    api("google/begin", "POST", kind="events", demo=True)
    confirm.click()
    expect(card).to_contain_text("授权范围已变化" if zh else "Permissions changed")
    assert len(api("google/status")["grants"]) == 3
    card.locator("[data-kind=events]").click()
    def dates(route):
        assert route.request.post_data_json["revision"]
        route.fulfill(json={"events": [
            {"title": "Late", "start": "2035-02-12T23:30:00+08:00", "end": "2035-02-13T00:30:00+08:00"},
            {"title": "Off", "start": "2035-02-12", "end": "2035-02-13"},
        ]})
    page.route(base+"day", dates, times=1)
    pane.locator("input[type=date]").fill("2035-02-12")
    button("检查这一天", "Check this day").click()
    expect(pane.locator(".og-banner .tnum")).to_have_text(["全天" if zh else "All day",
        "23:30 – 2035-02-13 00:30"])
    assert not errors and len(posts) == 1
    print(width, "single POST, recovered receipt, range, blank, formula, stale import & disconnect OK", flush=True)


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
