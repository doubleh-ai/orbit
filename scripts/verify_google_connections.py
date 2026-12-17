"""Real Chrome, local demo grants only. Optionally set ORBIT_ACCEPTANCE_DIST and ORBIT_ACCEPTANCE_DIR."""
from contextlib import closing
import os
from pathlib import Path
from traceback import extract_tb
from unittest.mock import patch
from urllib.parse import urlsplit

from playwright.sync_api import expect, sync_playwright

from ui_viewport_gate import _launch_browser, _start_ephemeral_orbit, _stop_ephemeral_orbit


def verify(ctx, base, width, locale):
    zh = locale == "zh"
    login = ctx.request.post(base + "/api/auth/demo")
    assert login.ok
    header = {"X-Orbit-CSRF": login.json()["csrf"]}
    assert ctx.request.patch(base + "/api/me/preferences", headers=header, data={
        "locale": locale, "theme": "light" if zh else "dark",
    }).ok
    api = base + "/api/google/"
    assert ctx.request.post(api + "begin", headers=header, data={"kind": "mail", "demo": True}).ok
    page = ctx.new_page()
    page.set_default_timeout(6000)
    errors, writes, receipts = [], [], []
    page.on("pageerror", lambda err: errors.append(type(err).__name__))

    def local(route):
        request = route.request
        if not request.url.startswith(base + "/"):
            errors.append("outbound")
            return route.abort()
        path = urlsplit(request.url).path
        if (dist := os.getenv("ORBIT_ACCEPTANCE_DIST")) and (path == "/" or path.startswith("/assets/")):
            asset = (Path(dist) / (path.lstrip("/") or "index.html")).resolve()
            assert asset.is_relative_to(Path(dist).resolve())
            return route.fulfill(path=asset)
        route.continue_()

    ctx.route("**/*", local)
    page.on("request", lambda r: writes.append(r.post_data_json["ticket"]) if r.url == api + "confirm" else None)
    page.on("request", lambda r: receipts.append(r.url.rsplit("/", 1)[1])
            if r.url.startswith(api + "receipt/") else None)
    page.add_init_script("""sessionStorage.setItem('orbit.focus_agents_tab','time');
      sessionStorage.setItem('orbit.google.result','google_connected');
      sessionStorage.setItem('orbit.google.kind','mail');""")
    failure = lambda route: route.fulfill(status=503, json={"detail": "not for display"})
    # A focus refresh can race the first load. Keep the simulated outage
    # active until the user actually sees the retry action.
    page.route(api + "status", failure)
    page.goto(base + "/#agents", wait_until="domcontentloaded")
    card = page.locator(".orbit-google")
    pane = card.locator(".og-pane")

    def button(cn, en):
        return card.get_by_role("button", name=cn if zh else en, exact=True)

    def choose(kind):
        card.locator(f"[data-kind={kind}]").click()

    def grants():
        return {g["kind"]: g for g in ctx.request.get(api + "status").json()["grants"]}

    def capture(stage):
        target = pane.locator(".og-banner [role=status]") if stage == "confirmed" else pane.locator(".og-row")
        target.evaluate("el=>el.scrollIntoView({block:'center'})")
        expect(target).to_be_in_viewport(ratio=0.95)
        assert target.evaluate("""el => {
            const b=el.getBoundingClientRect();
            return el.contains(document.elementFromPoint(b.x+b.width/2,b.y+b.height/2));
        }""")
        assert card.evaluate("""el => el.scrollWidth <= el.clientWidth + 1 &&
          [...el.querySelectorAll('input,button,textarea')].every(item=>{
             const b=item.getBoundingClientRect(); return b.x>=-1 && b.right<=innerWidth+1;
          })""")
        if out := os.getenv("ORBIT_ACCEPTANCE_DIR"):
            Path(out).mkdir(parents=True, exist_ok=True)
            page.screenshot(path=Path(out) / f"google-{width}-{locale}-{stage}.png", animations="disabled")

    expect(card.get_by_role("alert")).to_be_visible()
    expect(card).not_to_contain_text("not for display")
    page.unroute(api + "status", failure)
    button("重新检查连接", "Check connection again").click()
    expect(card.locator("[data-kind=mail]")).to_have_attribute("aria-pressed", "true")
    expect(pane).to_contain_text("整个邮箱只读" if zh else "entire mailbox")
    expect(pane).to_contain_text("本次会话" if zh else "This session")
    choose("busy")
    duration = button("使用期限", "Access period")
    duration.click()
    page.get_by_role("option", name="保留至我撤销" if zh else "Until disconnected").click()
    button("使用示例", "Try sample").click()
    button("检查这一天", "Check this day").click()
    expect(pane).to_contain_text("19:30")
    button("暂停", "Pause").click()
    expect(button("恢复", "Resume")).to_be_enabled()
    expect(pane).not_to_contain_text("19:30")
    permissions = grants()
    assert permissions["busy"]["paused"] and not permissions["busy"]["until"]
    assert permissions["mail"]["session"] and not permissions["mail"]["paused"]
    assert ctx.request.post(api + "day", headers=header, data={
        "day": "2031-01-01", "zone": "Asia/Shanghai",
    }).status == 403
    capture("paused")
    button("恢复", "Resume").click()
    expect(button("检查这一天", "Check this day")).to_be_enabled()
    expect(pane).not_to_contain_text("19:30")
    button("移除", "Remove").click()
    expect(button("使用示例", "Try sample")).to_be_enabled()
    assert set(grants()) == {"mail"}

    def drop(route):
        assert route.fetch().status == 200
        route.abort("failed")

    choose("calendar")
    expect(duration).to_contain_text("本次会话" if zh else "This session")
    button("使用示例", "Try sample").click()
    pane.locator("input:not([type])").fill("Private walk")
    button("预览改动", "Preview change").click()
    expect(button("确认写入", "Confirm write")).to_be_enabled()
    assert not writes
    # The first request never reaches Orbit. Only an untouched ticket may be retried.
    page.route(api + "confirm", lambda route: route.abort("failed"), times=1)
    button("确认写入", "Confirm write").click()
    retry = button("重试本次写入", "Retry this change")
    expect(retry).to_be_enabled()
    assert len(writes) == 1 and writes == receipts
    page.route(api + "confirm", drop, times=1)
    retry.click()
    done = pane.locator(".og-banner [role=status] strong")
    expect(done).to_have_text("已写入" if zh else "Saved")
    assert len(writes) == 2 and writes[0] == writes[1] and writes == receipts
    capture("confirmed")

    choose("files")
    button("使用示例", "Try sample").click()
    button("读取所选文件", "Read selected file").click()
    expect(pane.locator(".og-sheet")).to_contain_text("1300")
    pane.get_by_label("新值" if zh else "New value", exact=True).fill("1240")
    button("预览改动", "Preview change").click()
    expect(pane).to_contain_text("1300 → 1240")
    page.route(api + "confirm", drop, times=1)
    page.route(api + "receipt/files/*", failure, times=1)
    button("确认写入", "Confirm write").click()
    check = button("查询原操作", "Check receipt")
    expect(check).to_be_enabled()
    expect(button("确认写入", "Confirm write")).to_have_count(0)
    assert len(writes) == 3 and writes[-1] != writes[0] and writes == receipts
    check.click()
    expect(done).to_have_text("已写入" if zh else "Saved")
    assert len(writes) == 3 and receipts == [*writes, writes[-1]]
    read = ctx.request.post(api + "file", headers=header, data={"file_id": "sample-sheet", "area": "B2"})
    assert read.json()["rows"] == [["1240"]]

    # A previous preview disappears if another tab removes that permission.
    assert ctx.request.post(api + "manage", headers=header, data={"kind": "files", "action": "remove"}).ok
    page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
    expect(button("使用示例", "Try sample")).to_be_enabled()
    expect(pane).not_to_contain_text("1240")
    off = button("断开整个账号", "Disconnect account")
    off.click()
    assert set(grants()) == {"mail", "calendar"}
    button("确认断开并清除缓存", "Disconnect and clear cache").click()
    expect(pane).to_contain_text("已断开" if zh else "Google disconnected")
    assert not grants() and not errors and len(writes) == 3
    print(width, locale, "status retry, scope, pause/resume, receipts, removal, disconnect OK", flush=True)


def main():
    clean = {key: os.environ[key] for key in ("PATH", "LANG", "HOME", "TMPDIR") if key in os.environ}
    with patch.dict(os.environ, dict(clean, ORBIT_HEARTBEAT_SEC="0"), clear=True):
        base, proc, tmp = _start_ephemeral_orbit()
    try:
        with sync_playwright() as pw, closing(_launch_browser(pw)) as browser:
            for width, height, lang in ((390, 844, "zh"), (1440, 900, "en"), (430, 860, "en"), (1120, 860, "zh")):
                with closing(browser.new_context(viewport={"width": width, "height": height}, is_mobile=width < 500,
                        has_touch=width < 500, reduced_motion="reduce", service_workers="block",
                        locale="zh-CN" if lang == "zh" else "en-US")) as ctx:
                    try:
                        verify(ctx, base, width, lang)
                    except Exception as exc:
                        lines = [f.lineno for f in extract_tb(exc.__traceback__) if f.filename == __file__]
                        raise RuntimeError(f"{width}x{height}: {type(exc).__name__} at {lines}") from None
    finally:
        _stop_ephemeral_orbit(proc, tmp)


if __name__ == "__main__":
    main()
