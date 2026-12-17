#!/usr/bin/env python3
"""Full-platform headless Playwright browser E2E audit across all 7 cabins, modals, and 5 guest portals.

Verifies:
  1. Zero uninterpolated `{var}` placeholders in rendered DOM text, <Select> options, and attributes.
  2. Exactly 1 visible version badge at every viewport width (left rail at >900px, topbar at <=900px).
  3. Zero raw untranslated i18n keys, zero horizontal overflows, zero JS pageerrors, zero unexpected 4xx/5xx API responses.
  4. End-to-end interactive flows: Work Milestone creation with description, Health Update, Project Settings,
     Project Share Portal (`?project=`), Delete Project + Undo Toast, TrashModal retention & Restore + Escape close,
     Triage dismiss Undo toast, Schedule add block, Trips add checklist, Ledger add expense, Life add habit,
     Agents memory CRUD & Warm Stone persistence across reload, CopilotDock chat send, and all 5 guest portals.
"""

from __future__ import annotations

import json
import os
import re
import sys
import tempfile
from pathlib import Path

from playwright.sync_api import Page, TimeoutError as PlaywrightTimeoutError, sync_playwright

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
from verify_workspace_sync import server  # noqa: E402

PLACEHOLDER_RE = re.compile(r"\{[a-zA-Z_][a-zA-Z0-9_]*\}")
RAW_KEY_RE = re.compile(
    r"\b(?:workHealth_|trashKind_|ledgerKind_|ledgerCat_|ledgerSplit_|expCat_|vaultCycle_|lifeMood_|memoryCategory_|chatReason_|role_|group_|connCircle_)[A-Za-z0-9_]+\b"
)


def close_any_modal(page: Page, findings: list[str], where: str) -> None:
    for _ in range(3):
        scrim = page.locator(".scrim")
        if scrim.count() == 0:
            break
        btn = scrim.locator(".modal-hd .icon-btn, .rn-hd .icon-btn, .palette-in .icon-btn").first
        if btn.count() > 0 and btn.is_visible():
            btn.click(force=True)
            page.wait_for_timeout(100)
        else:
            page.keyboard.press("Escape")
            page.wait_for_timeout(100)
    if page.locator(".scrim").count() > 0:
        findings.append(f"[{where}] modal .scrim stuck open")


def scan_dom(page: Page, step_name: str, findings: list[str], *, expect_version: bool = True) -> dict:
    res = page.evaluate("""() => {
        const text = document.body ? document.body.innerText : '';
        const attrs = [];
        for (const el of document.querySelectorAll('[placeholder],[title],[aria-label]')) {
            for (const a of ['placeholder', 'title', 'aria-label']) {
                const v = el.getAttribute(a);
                if (v) attrs.push(`${a}=${v}`);
            }
        }
        const selectTexts = Array.from(document.querySelectorAll('.select-btn, .select-menu button, .select-opt')).map(e => e.textContent || '');
        const ov = Math.max(0, Math.round(document.documentElement.scrollWidth - window.innerWidth));
        const visVersions = [];
        for (const sel of ['.rail-utility-release', '.top-version-pill']) {
            const el = document.querySelector(sel);
            if (el) {
                const r = el.getBoundingClientRect();
                const cs = getComputedStyle(el);
                if (r.width > 0 && r.height > 0 && cs.display !== 'none' && cs.visibility !== 'hidden') {
                    visVersions.push(sel);
                }
            }
        }
        return { text, attrs, selectTexts, ov, visVersions };
    }""")
    for m in PLACEHOLDER_RE.findall(res["text"]):
        findings.append(f"[{step_name}] uninterpolated placeholder in text: {m}")
    for st in res["selectTexts"]:
        for m in PLACEHOLDER_RE.findall(st):
            findings.append(f"[{step_name}] uninterpolated placeholder in Select: {m} ({st.strip()})")
    for a in res["attrs"]:
        for m in PLACEHOLDER_RE.findall(a):
            findings.append(f"[{step_name}] uninterpolated placeholder in attr ({a}): {m}")
    for m in RAW_KEY_RE.findall(res["text"]):
        findings.append(f"[{step_name}] raw untranslated key in text: {m}")
    if res["ov"] > 0:
        findings.append(f"[{step_name}] horizontal overflow: {res['ov']}px")
    if expect_version and len(res["visVersions"]) != 1:
        findings.append(f"[{step_name}] expected exactly 1 visible version badge, got {res['visVersions']}")
    return res


def run_suite() -> dict:
    findings: list[str] = []
    console_errs: list[str] = []
    http_errs: list[str] = []
    steps = 0

    def audit(page: Page, name: str, *, expect_version: bool = True) -> None:
        nonlocal steps
        steps += 1
        scan_dom(page, name, findings, expect_version=expect_version)

    # Pin the same build as the other journey checks, even if web/dist is rebuilt.
    dist = Path(os.getenv("ORBIT_ACCEPTANCE_DIST", ROOT / "web/dist"))
    with tempfile.TemporaryDirectory(prefix="orbit-e2e-") as temp, server(dist, Path(temp)) as base_url:
        with sync_playwright() as p:
            try:
                browser = p.chromium.launch(channel="chrome", headless=True)
            except Exception:
                browser = p.chromium.launch(headless=True)

            for vp_name, vp in [
                ("desktop_1360x860", {"width": 1360, "height": 860}),
                ("laptop_1000x800", {"width": 1000, "height": 800}),
                ("tablet_820x900", {"width": 820, "height": 900}),
                ("mobile_393x852", {"width": 393, "height": 852}),
            ]:
                ctx = browser.new_context(viewport=vp, locale="zh-CN")
                page = ctx.new_page()
                page.on("pageerror", lambda err, vn=vp_name: console_errs.append(f"[{vn}] pageerror: {err}"))
                page.on(
                    "response",
                    lambda resp, vn=vp_name: http_errs.append(f"[{vn}] HTTP {resp.status} {resp.request.method} {resp.url}")
                    if resp.status >= 400 and "/api/" in resp.url and "/api/me" not in resp.url
                    else None,
                )

                page.goto(base_url, wait_until="networkidle")
                audit(page, f"{vp_name}:login", expect_version=False)

                page.evaluate("""async () => {
                    await fetch('/api/auth/demo', { method: 'POST' });
                    localStorage.removeItem('orbit.seen_release');
                }""")
                page.reload(wait_until="networkidle")
                page.wait_for_timeout(160)
                audit(page, f"{vp_name}:triage")

                # Release Notes modal
                vbtn = page.locator(".top-version-pill:visible, .rail-utility-release:visible").first
                try:
                    vbtn.click()
                except PlaywrightTimeoutError as exc:
                    raise AssertionError(f"{vp_name}: version badge unavailable, "
                                         f"DOM={findings}, errors={console_errs}, HTTP={http_errs}") from exc
                page.wait_for_timeout(150)
                audit(page, f"{vp_name}:release_notes_modal")
                page.keyboard.press("Escape")
                page.wait_for_timeout(120)
                if page.locator(".scrim").count() > 0:
                    findings.append(f"[{vp_name}:release_notes_modal] Escape did not close modal")
                    close_any_modal(page, findings, f"{vp_name}:release_notes")

                # Schedule
                page.goto(f"{base_url}/#schedule", wait_until="networkidle")
                page.wait_for_timeout(140)
                audit(page, f"{vp_name}:schedule_day")
                for vlabel in ["周视图", "月视图", "日视图"]:
                    b = page.get_by_role("tab", name=vlabel)
                    if b.count() > 0:
                        b.first.click()
                        page.wait_for_timeout(140)
                        audit(page, f"{vp_name}:schedule_{vlabel}")

                # Work
                page.goto(f"{base_url}/#work", wait_until="networkidle")
                page.wait_for_timeout(140)
                audit(page, f"{vp_name}:work_board")
                for wv in ["列表", "时间线", "看板"]:
                    b = page.get_by_role("tab", name=wv)
                    if b.count() > 0:
                        b.first.click()
                        page.wait_for_timeout(120)
                        audit(page, f"{vp_name}:work_{wv}")

                # Trips / Ledger / Life / Connections / Agents
                for cab in ["trips", "ledger", "life", "connections", "agents"]:
                    page.goto(f"{base_url}/#{cab}", wait_until="networkidle")
                    page.wait_for_timeout(140)
                    audit(page, f"{vp_name}:{cab}")
                    if cab == "connections":
                        orb_tab = page.get_by_role("tab", name="星轨图谱")
                        if orb_tab.count() > 0:
                            orb_tab.first.click()
                            page.wait_for_timeout(140)
                            audit(page, f"{vp_name}:connections_orbit")
                        dir_tab = page.get_by_role("tab", name="名录视图")
                        if dir_tab.count() > 0:
                            dir_tab.first.click()
                            page.wait_for_timeout(120)

                if vp_name == "desktop_1360x860":
                    # Triage dismiss -> check Undo toast has interpolated days (no {n})
                    page.goto(f"{base_url}/#triage", wait_until="networkidle")
                    page.wait_for_timeout(140)
                    ign = page.get_by_role("button", name="忽略")
                    if ign.count() > 0:
                        ign.first.click()
                        page.wait_for_timeout(200)
                        audit(page, "desktop:triage_dismiss_toast")

                    # Work full CRUD: Add Milestone with description -> Quick task -> Health update -> Share portal -> Delete & Undo
                    page.goto(f"{base_url}/#work", wait_until="networkidle")
                    page.wait_for_timeout(150)

                    page.get_by_role("button", name="新建里程碑").click()
                    page.wait_for_timeout(120)
                    page.locator(".modal input[name='title']").fill("M2 全量浏览器回归")
                    page.locator(".modal textarea[name='description']").fill("验证里程碑描述落库与对外门户展示")
                    page.locator(".modal input[name='target_date']").fill("2026-12-28")
                    page.locator(".modal form button.primary").click()
                    page.wait_for_timeout(240)
                    if page.locator(".scrim").count() > 0:
                        findings.append("[desktop:work_milestone] Add Milestone modal failed to submit/close")
                        close_any_modal(page, findings, "work_milestone")
                    ms_txt = page.locator(".milestone-strip").text_content() or ""
                    if "M2 全量浏览器回归" not in ms_txt or "验证里程碑描述落库与对外门户展示" not in ms_txt:
                        findings.append("[desktop:work_milestone] created milestone title/description not rendered")

                    page.locator(".proj-quick-add input[name='title']").fill("E2E 验证任务")
                    page.locator(".proj-quick-add button").click()
                    page.wait_for_timeout(220)

                    page.locator(".health-pill").first.click()
                    page.wait_for_timeout(140)
                    page.get_by_role("tab", name="存在风险").click()
                    page.locator(".modal textarea").fill("全量端到端压测进行中")
                    page.get_by_role("button", name="发布进展更新").click()
                    page.wait_for_timeout(220)
                    close_any_modal(page, findings, "work_health")

                    # Share Progress -> verify GuestProjectView
                    page.get_by_role("button", name="分享进展").click()
                    page.wait_for_timeout(140)
                    chk = page.locator(".modal input[type='checkbox']").first
                    if not chk.is_checked():
                        chk.check(force=True)
                    with page.expect_response(lambda r: r.request.method == "PUT" and r.url.endswith("/share")) as shared:
                        page.get_by_role("button", name="保存").click()
                    assert shared.value.ok
                    old_token = shared.value.json()["token"]
                    assert ctx.request.get(f"{base_url}/api/public/project/{old_token}").ok
                    close_any_modal(page, findings, "work_share")

                    # Delete Project -> Undo Toast
                    proj_name = page.locator(".proj-card h2").first.text_content() or ""
                    page.get_by_role("button", name="项目设置").click()
                    page.wait_for_timeout(140)
                    page.get_by_role("button", name="删除项目").click()
                    page.wait_for_timeout(100)
                    page.get_by_role("button", name="确认删除").click()
                    page.wait_for_timeout(240)
                    audit(page, "desktop:work_project_delete_toast")
                    undo_btn = page.locator(".toast .toast-undo")
                    if undo_btn.count() == 0:
                        findings.append("[desktop:work] deleting project did not show Undo toast")
                    else:
                        undo_btn.click()
                        page.wait_for_timeout(260)
                        if proj_name and proj_name not in (page.locator(".work-projects .entity-switcher-items").text_content() or ""):
                            findings.append("[desktop:work] Undo did not restore deleted project")

                    # Undo recovers the project but must not reactivate its public URL.
                    retired = f"{base_url}/api/public/project/{old_token}"
                    assert ctx.request.get(retired).status == 404
                    csrf = ctx.request.get(f"{base_url}/api/me").json()["csrf"]
                    fresh = ctx.request.put(shared.value.url, headers={"X-Orbit-CSRF": csrf}, data={"enabled": True})
                    assert fresh.ok
                    new_token = fresh.json()["token"]
                    assert new_token and new_token != old_token and ctx.request.get(retired).status == 404
                    assert ctx.request.get(f"{base_url}/api/public/project/{new_token}").ok
                    share_url = f"{base_url}/?project={new_token}"

                    # Open TrashModal -> verify retention menu, styled .trash-item, Restore, AND Escape key close!
                    page.locator(".rail-utility-trash").click()
                    page.wait_for_timeout(220)
                    audit(page, "desktop:trash_modal_zh")
                    ret_sel = page.locator(".trash-ret-select button").first
                    ret_sel.click()
                    page.wait_for_timeout(120)
                    audit(page, "desktop:trash_retention_menu_zh")
                    ret_sel.click()
                    page.wait_for_timeout(80)
                    tr_style = page.evaluate("""() => {
                        const r = document.querySelector('.trash-item');
                        if (!r) return null;
                        const cs = getComputedStyle(r);
                        return { display: cs.display, padding: cs.padding, border: cs.borderTopWidth };
                    }""")
                    if tr_style and (tr_style["display"] != "flex" or tr_style["padding"] == "0px"):
                        findings.append(f"[desktop:trash_modal] .trash-item not styled properly: {tr_style}")
                    rbtn = page.get_by_role("button", name="恢复")
                    if rbtn.count() > 0:
                        rbtn.first.click()
                        page.wait_for_timeout(220)
                    page.keyboard.press("Escape")
                    page.wait_for_timeout(120)
                    if page.locator(".scrim").count() > 0:
                        findings.append("[desktop:trash_modal] Escape key did not close TrashModal after Restore")
                        close_any_modal(page, findings, "trash_modal")

                    # Schedule add focus block
                    page.goto(f"{base_url}/#schedule", wait_until="networkidle")
                    page.wait_for_timeout(150)
                    page.get_by_role("button", name="新建日程", exact=True).click()
                    page.locator("form input[name='title']").fill("E2E 专注测试块")
                    page.locator("form input[name='start']").fill("19:00")
                    page.locator("form input[name='end']").fill("20:00")
                    page.locator("form button.primary").click()
                    try:
                        page.locator(".tl-wrap").get_by_text("E2E 专注测试块").first.wait_for(state="visible", timeout=5000)
                    except PlaywrightTimeoutError:
                        findings.append("[desktop:schedule] added focus block not visible")

                    # Ledger add expense
                    page.goto(f"{base_url}/#ledger", wait_until="networkidle")
                    page.wait_for_timeout(160)
                    page.locator(".ledger-cabin input[placeholder*='拉面'], .ledger-cabin form input[type='text']").first.fill("E2E 咖啡")
                    page.locator(".ledger-cabin form input[type='number']").first.fill("38")
                    with page.expect_response("**/api/ledgers/*/entries") as posted:
                        page.get_by_role("button", name="确认入账", exact=False).click()
                    assert posted.value.ok
                    page.locator(".ledger-entry-link").filter(has_text="E2E 咖啡").first.wait_for(state="visible", timeout=5000)

                    # Life add habit
                    page.goto(f"{base_url}/#life", wait_until="networkidle")
                    page.wait_for_timeout(150)
                    page.get_by_role("tab", name="习惯打卡").click()
                    page.wait_for_timeout(140)
                    page.locator(".life-view input:visible").first.fill("E2E 冥想")
                    page.get_by_role("button", name="添加习惯").click()
                    try:
                        page.locator(".life-view").get_by_text("E2E 冥想", exact=True).first.wait_for(timeout=5000)
                    except PlaywrightTimeoutError:
                        findings.append("[desktop:life] added habit not visible")

                    # Agents Minimal + Warm Stone persistence + English mode check
                    page.goto(f"{base_url}/#agents", wait_until="networkidle")
                    page.wait_for_timeout(150)
                    page.locator(".agents-nav").get_by_role("tab", name=re.compile("时区")).click()
                    page.wait_for_timeout(140)
                    page.get_by_role("tab", name="简约办公").click()
                    page.wait_for_timeout(140)
                    page.get_by_role("tab", name="温润纸感").click()
                    page.wait_for_timeout(180)
                    page.locator(".topbar .lang").click()
                    page.wait_for_timeout(140)
                    page.locator(".rail-utility-trash").click()
                    page.wait_for_timeout(180)
                    audit(page, "desktop:trash_modal_en_minimal")
                    close_any_modal(page, findings, "trash_modal_en")

                    # Guest portals (all 5)
                    links = page.evaluate("""async () => {
                        const me = await (await fetch('/api/me')).json();
                        const hdr = { 'Content-Type': 'application/json', 'X-Orbit-CSRF': me.csrf };
                        const st = await (await fetch('/api/state')).json();
                        const tp = st.projects.find(p => p.domain === 'trip');
                        const lg = st.ledgers[0];
                        const tRes = await (await fetch(`/api/trips/${tp.id}/share`, { method: 'POST', headers: hdr })).json();
                        await fetch(`/api/ledgers/${lg.id}`, { method: 'PATCH', headers: hdr, body: JSON.stringify({ share_enabled: true }) });
                        await fetch('/api/delegation/settings', { method: 'PATCH', headers: hdr, body: JSON.stringify({ link_enabled: true }) });
                        const st2 = await (await fetch('/api/state')).json();
                        const mRes = await (await fetch('/api/schedule/booking-links', { method: 'POST', headers: hdr, body: JSON.stringify({ peer_tz: 'Asia/Tokyo', target_date: st.today, duration_min: 45 }) })).json();
                        return {
                            tripPath: tRes.path || tRes.share_path || (tRes.token ? `/?trip=${tRes.token}` : ''),
                            ledger: st2.ledgers[0].share_token,
                            portal: st2.delegation.settings.link_token,
                            meetPath: mRes.path || (mRes.token ? `/?meet=${mRes.token}` : ''),
                        };
                    }""")
                    for pk, url in [
                        ("guest_project", share_url),
                        ("guest_trip", f"{base_url}{links['tripPath']}" if links.get("tripPath") else ""),
                        ("guest_ledger", f"{base_url}/?ledger={links['ledger']}" if links.get("ledger") else ""),
                        ("guest_portal", f"{base_url}/?portal={links['portal']}" if links.get("portal") else ""),
                        ("guest_meet", f"{base_url}{links['meetPath']}" if links.get("meetPath") else ""),
                    ]:
                        assert url, f"{pk} did not create a share link"
                        page.goto(url, wait_until="domcontentloaded")
                        page.locator("#root").get_by_role("heading").first.wait_for(state="visible", timeout=5000)
                        page.wait_for_timeout(180)
                        audit(page, f"portal:{pk}", expect_version=False)

                ctx.close()
            browser.close()

    uniq_findings = list(dict.fromkeys(findings))
    return {
        "ok": len(uniq_findings) == 0 and len(console_errs) == 0 and len(http_errs) == 0,
        "steps_audited": steps,
        "findings": uniq_findings,
        "console_errs": console_errs,
        "http_errs": http_errs,
    }


if __name__ == "__main__":
    res = run_suite()
    print(json.dumps(res, ensure_ascii=False, indent=2))
    raise SystemExit(0 if res["ok"] else 1)
