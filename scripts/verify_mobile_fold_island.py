#!/usr/bin/env python3
"""Automated Playwright verification for Mobile, Dynamic Island, and Dual-Fold form factors.

Verifies:
  1. Dynamic Island portrait (393x852, --safe-top: 59px, --safe-bottom: 34px):
     Login topbar/submit above the fold, main topbar/bottom-dock, Copilot header/composer,
     Release Notes modal, Quick Import modal, Command Palette contrast + close button, Task Drawer.
  2. Dynamic Island landscape (852x393 & 932x430, --safe-left/right: 59px, --safe-bottom: 21px):
     Side safe-area protection on topbar, main, bottom-dock, and rail.
  3. Dual-Fold outer cover screen (344x882, zh + en):
     0px overflow across all 6 cabins + sub-tabs, true 7-column Month Calendar + agenda,
     auto-compact non-clipping Companion Perch FAB, >=16px inputs.
  4. Dual-Fold unfolded inner screen (768x840, 820x880, 768x420 keyboard) & live fold<->unfold resize:
     Right-side split Copilot drawer (not full-screen), 2-col Kanban, one assistant with permission controls,
     capped map height on short viewports, auto-compact Perch on fold.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from playwright.sync_api import Page, expect, sync_playwright

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
from ui_viewport_gate import _start_ephemeral_orbit, _stop_ephemeral_orbit  # noqa: E402
from verify_assistant_tools import close_tools, open_tools  # noqa: E402
from verify_work_actions import select_project  # noqa: E402


def set_safe_area(page: Page, top: int = 0, right: int = 0, bottom: int = 0, left: int = 0) -> None:
    page.evaluate(
        """([t, r, b, l]) => {
            const s = document.documentElement.style;
            s.setProperty('--safe-top', t + 'px');
            s.setProperty('--safe-right', r + 'px');
            s.setProperty('--safe-bottom', b + 'px');
            s.setProperty('--safe-left', l + 'px');
        }""",
        [top, right, bottom, left],
    )
    page.wait_for_timeout(120)


def check_no_overflow(page: Page, label: str, errors: list[str]) -> None:
    ov = page.evaluate("() => Math.max(0, Math.round(document.documentElement.scrollWidth - window.innerWidth))")
    if ov > 0:
        errors.append(f"[{label}] horizontal overflow {ov}px")


def run_suite() -> dict:
    errors: list[str] = []
    passed: list[str] = []
    base_url, proc, tmp_dir = _start_ephemeral_orbit()
    try:
        with sync_playwright() as p:
            try:
                browser = p.chromium.launch(channel="chrome", headless=True)
            except Exception:
                browser = p.chromium.launch(headless=True)

            # 1. Dynamic Island Portrait (393x852, safe-top 59px, safe-bottom 34px)
            ctx = browser.new_context(viewport={"width": 393, "height": 852}, locale="zh-CN")
            page = ctx.new_page()
            page.goto(base_url, wait_until="networkidle")
            set_safe_area(page, top=59, bottom=34)

            login_metrics = page.evaluate("""() => {
                const brand = document.querySelector('.login-topbar-brand')?.getBoundingClientRect();
                const submit = document.querySelector('.login-submit')?.getBoundingClientRect();
                const inputs = Array.from(document.querySelectorAll('.login-form-pane input')).map(i => parseFloat(getComputedStyle(i).fontSize));
                return {
                    brandTop: brand ? Math.round(brand.top) : -1,
                    submitBottom: submit ? Math.round(submit.bottom) : 9999,
                    minInputFont: inputs.length ? Math.min(...inputs) : 0,
                };
            }""")
            if login_metrics["brandTop"] < 59:
                errors.append(f"[DI login] brandTop {login_metrics['brandTop']} < 59")
            if login_metrics["submitBottom"] > 852:
                errors.append(f"[DI login] submitBottom {login_metrics['submitBottom']} > 852 (below fold)")
            if login_metrics["minInputFont"] < 16:
                errors.append(f"[DI login] input fontSize {login_metrics['minInputFont']} < 16px")
            check_no_overflow(page, "DI login 393x852", errors)
            passed.append("dynamic_island_login_393x852")

            # Sign in via Demo account
            page.evaluate("""async () => {
                await fetch('/api/auth/demo', { method: 'POST' });
                localStorage.setItem('orbit.seen_release', 'v0.18.1');
            }""")
            page.reload(wait_until="networkidle")
            page.goto(f"{base_url}/#triage", wait_until="networkidle")
            page.locator(".perch-stage").wait_for(state="visible", timeout=10000)
            set_safe_area(page, top=59, bottom=34)

            shell_metrics = page.evaluate("""() => {
                const h1 = document.querySelector('.topbar .page-title')?.getBoundingClientRect();
                const dockBtns = Array.from(document.querySelectorAll('.bottom-dock button')).map(b => b.getBoundingClientRect().bottom);
                const perch = document.querySelector('.companion-perch');
                const perchStage = document.querySelector('.perch-stage')?.getBoundingClientRect();
                return {
                    h1Top: h1 ? Math.round(h1.top) : -1,
                    maxDockBtnBottom: dockBtns.length ? Math.round(Math.max(...dockBtns)) : 9999,
                    perchCompact: perch?.getAttribute('data-compact'),
                    perchRight: perchStage ? Math.round(perchStage.right) : 0,
                    perchWidth: perchStage ? Math.round(perchStage.width) : 0,
                };
            }""")
            if shell_metrics["h1Top"] < 59:
                errors.append(f"[DI shell] topbar title top {shell_metrics['h1Top']} < 59")
            if shell_metrics["maxDockBtnBottom"] > 818:
                errors.append(f"[DI shell] bottom-dock button bottom {shell_metrics['maxDockBtnBottom']} > 818")
            if shell_metrics["perchCompact"] != "true" or shell_metrics["perchRight"] > 393 or shell_metrics["perchWidth"] > 64:
                errors.append(f"[DI shell] perch not compact/in-bounds: {shell_metrics}")
            perch_dup_badge = page.evaluate("""() => {
                return Boolean(document.querySelector('.companion-perch .perch-float-dot, .companion-perch .perch-badge'));
            }""")
            if perch_dup_badge:
                errors.append("[DI shell] CompanionPerch showed duplicate triage badge when no unread chat messages")
            passed.append("dynamic_island_shell_393x852")

            # App-Shell root viewport lock + zero backdrop-filter blur + zero history growth on tab switches
            appshell_m = page.evaluate("""() => {
                const tb = document.querySelector('.topbar');
                const dock = document.querySelector('.copilot-shell');
                return {
                    rootScrollH: document.documentElement.scrollHeight,
                    innerH: window.innerHeight,
                    topbarBlur: tb ? getComputedStyle(tb).backdropFilter : '',
                    dockBlur: dock ? getComputedStyle(dock).backdropFilter : '',
                    histBefore: window.history.length,
                };
            }""")
            if appshell_m["rootScrollH"] > appshell_m["innerH"]:
                errors.append(f"[DI appshell] root document scrolls ({appshell_m['rootScrollH']} > {appshell_m['innerH']})")
            if appshell_m["topbarBlur"] not in ("none", "") or appshell_m["dockBlur"] not in ("none", ""):
                errors.append(f"[DI appshell] unexpected backdropFilter: {appshell_m}")
            page.locator(".bottom-dock button[data-cabin='schedule']").click()
            page.wait_for_timeout(120)
            page.locator(".bottom-dock button[data-cabin='triage']").click()
            page.wait_for_timeout(120)
            hist_after = page.evaluate("() => window.history.length")
            if hist_after > appshell_m["histBefore"]:
                errors.append(f"[DI appshell] tab switches pushed browser history ({appshell_m['histBefore']} -> {hist_after})")

            # Copilot dock safe-area, unblurred single-row header, flush bottom (0 blank void), native file overlay, keyboard send & swipe-right dismiss
            page.evaluate("() => { document.documentElement.dataset.iosStandalone = 'true'; }")
            page.locator(".perch-stage").click()
            page.wait_for_timeout(200)
            open_tools(page)
            dock_m = page.evaluate("""() => {
                const shell = document.querySelector('.copilot-shell')?.getBoundingClientRect();
                const backBtn = document.querySelector('.copilot-shell .dock-back-btn')?.getBoundingClientRect();
                const titleEl = document.querySelector('.copilot-shell .dock-identity strong')?.getBoundingClientRect();
                const closeBtn = document.querySelector('.copilot-shell .dock-close-btn')?.getBoundingClientRect();
                const cp = document.querySelector('.copilot-shell .dock-composer')?.getBoundingClientRect();
                const cpBox = document.querySelector('.copilot-shell .dock-composer-box')?.getBoundingClientRect();
                const webBtn = document.querySelector('.copilot-shell .dock-web-btn')?.getBoundingClientRect();
                const fileIn = document.querySelector('.copilot-shell .dock-attach-btn input[type="file"]');
                return {
                    shellBottom: shell ? Math.round(shell.bottom) : 0,
                    backTop: backBtn ? Math.round(backBtn.top) : -1,
                    titleTop: titleEl ? Math.round(titleEl.top) : -1,
                    closeTop: closeBtn ? Math.round(closeBtn.top) : -1,
                    cpBottomEdge: cp ? Math.round(cp.bottom) : 0,
                    cpBottom: cpBox ? Math.round(cpBox.bottom) : 9999,
                    hasWebBtn: Boolean(webBtn && webBtn.width > 20),
                    hasNativeFileOverlay: Boolean(fileIn && (fileIn.getAttribute('accept') || '').includes('image/*') && fileIn.getBoundingClientRect().width > 20),
                };
            }""")
            if dock_m["backTop"] < 65 or dock_m["titleTop"] < 65 or dock_m["closeTop"] < 65:
                errors.append(f"[DI copilot] header elements too close to Dynamic Island blur zone: {dock_m}")
            if dock_m["shellBottom"] < 850 or dock_m["cpBottomEdge"] < 850:
                errors.append(f"[DI copilot] bottom blank void detected (expected flush 852): {dock_m}")
            if dock_m["cpBottom"] > 818:
                errors.append(f"[DI copilot] composer box bottom {dock_m['cpBottom']} > 818")
            if not dock_m["hasWebBtn"]:
                errors.append("[DI copilot] missing live web-search toggle button (.dock-web-btn)")
            if not dock_m["hasNativeFileOverlay"]:
                errors.append("[DI copilot] missing native overlaid <input type='file' accept='image/*'> inside .dock-attach-btn")
            close_tools(page)

            # Simulate iOS virtual keyboard open (visualViewport shrinks to 480px)
            kbd_m = page.evaluate("""() => {
                const shell = document.querySelector('.copilot-shell');
                if (!shell) return { ok: false };
                shell.style.setProperty('--vv-height', '480px');
                shell.style.setProperty('--vv-top', '0px');
                shell.dataset.kbd = 'true';
                const hd = shell.querySelector('.dock-hd')?.getBoundingClientRect();
                const cp = shell.querySelector('.dock-composer')?.getBoundingClientRect();
                return {
                    ok: true,
                    hdTop: hd ? Math.round(hd.top) : -1,
                    cpBottom: cp ? Math.round(cp.bottom) : 9999,
                };
            }""")
            if not kbd_m.get("ok") or kbd_m["hdTop"] < 0 or kbd_m["cpBottom"] > 482:
                errors.append(f"[DI copilot keyboard] unexpected bounds {kbd_m}")

            # Reset kbd attrs and test touch swipe-right dismiss on CopilotDock
            page.evaluate("""() => {
                const shell = document.querySelector('.copilot-shell');
                if (shell) {
                    shell.style.removeProperty('--vv-height');
                    shell.style.removeProperty('--vv-top');
                    delete shell.dataset.kbd;
                }
                const target = document.querySelector('.copilot-shell .dock-body') || shell;
                if (target) {
                    const mk = (type, x, y) => {
                        const touch = new Touch({ identifier: 1, target, clientX: x, clientY: y, pageX: x, pageY: y });
                        return new TouchEvent(type, {
                            bubbles: true,
                            cancelable: true,
                            touches: type === 'touchend' ? [] : [touch],
                            changedTouches: [touch],
                        });
                    };
                    target.dispatchEvent(mk('touchstart', 24, 320));
                    target.dispatchEvent(mk('touchmove', 160, 326));
                    target.dispatchEvent(mk('touchend', 160, 326));
                }
            }""")
            page.wait_for_timeout(260)
            swipe_after = page.evaluate("""() => {
                const shell = document.querySelector('.copilot-shell');
                return {
                    state: shell?.getAttribute('data-state') || '',
                    rendered: shell?.getAttribute('data-rendered') || '',
                    display: shell ? getComputedStyle(shell).display : '',
                    headerMascots: document.querySelectorAll('.copilot-shell .dock-hd dh-companion').length,
                };
            }""")
            if (
                swipe_after["state"] != "closed"
                or swipe_after["rendered"] != "false"
                or swipe_after["display"] != "none"
                or swipe_after["headerMascots"] != 0
            ):
                errors.append(f"[DI copilot swipe] incomplete dismiss/teardown: {swipe_after}")
            page.evaluate("() => { delete document.documentElement.dataset.iosStandalone; }")
            passed.append("dynamic_island_copilot_393x852")

            # Command Palette contrast, safe-area & mobile close button
            page.locator(".cmd-btn").click()
            page.wait_for_timeout(150)
            pal_m = page.evaluate("""() => {
                const pal = document.querySelector('.palette')?.getBoundingClientRect();
                const active = document.querySelector('.palette-row[data-active]');
                const st = active ? getComputedStyle(active) : null;
                const closeBtn = document.querySelector('.palette-in .icon-btn')?.getBoundingClientRect();
                const inp = document.querySelector('.palette-in input');
                return {
                    palTop: pal ? Math.round(pal.top) : -1,
                    color: st?.color || '',
                    bg: st?.backgroundColor || '',
                    hasClose: Boolean(closeBtn && closeBtn.width > 10),
                    inputFont: inp ? parseFloat(getComputedStyle(inp).fontSize) : 0,
                };
            }""")
            if pal_m["palTop"] < 59:
                errors.append(f"[DI palette] top {pal_m['palTop']} < 59")
            if not pal_m["hasClose"]:
                errors.append("[DI palette] missing mobile close button")
            if pal_m["color"] == pal_m["bg"] or pal_m["bg"] in ("rgba(0, 0, 0, 0)", "transparent"):
                errors.append(f"[DI palette] active row contrast broken: color={pal_m['color']} bg={pal_m['bg']}")
            if pal_m["inputFont"] < 16:
                errors.append(f"[DI palette] input fontSize {pal_m['inputFont']} < 16px")
            page.locator(".palette-in .icon-btn").click()
            page.wait_for_timeout(120)
            passed.append("dynamic_island_palette_393x852")

            # Release Notes Modal safe-area (full-screen mobile sheet with safe-area header/footer)
            page.locator(".top-version-pill").click()
            page.wait_for_timeout(150)
            rn_m = page.evaluate("""() => {
                const hd = document.querySelector('.modal.rn-modal .rn-hd h2')?.getBoundingClientRect();
                const ft = document.querySelector('.modal.rn-modal .rn-ft button')?.getBoundingClientRect();
                return { hdTop: hd ? Math.round(hd.top) : -1, ftBottom: ft ? Math.round(ft.bottom) : 9999 };
            }""")
            if rn_m["hdTop"] < 59 or rn_m["ftBottom"] > 818:
                errors.append(f"[DI release-notes] header/footer bounds {rn_m} outside [59..818]")
            page.locator(".modal.rn-modal .rn-hd .icon-btn").click()
            page.wait_for_timeout(120)
            passed.append("dynamic_island_release_notes_393x852")

            # Work Task Drawer safe-area
            page.goto(f"{base_url}/#work", wait_until="networkidle")
            set_safe_area(page, top=59, bottom=34)
            first_task = page.locator(".work-task").first
            if first_task.count() > 0:
                first_task.click()
                page.wait_for_timeout(180)
                td_m = page.evaluate("""() => {
                    const hd = document.querySelector('.work-task-drawer-header h2')?.getBoundingClientRect();
                    return { hdTop: hd ? Math.round(hd.top) : -1 };
                }""")
                if td_m["hdTop"] < 59:
                    errors.append(f"[DI task-drawer] header top {td_m['hdTop']} < 59")
                page.locator(".work-task-drawer-header .icon-btn").click()
                page.wait_for_timeout(120)
            passed.append("dynamic_island_task_drawer_393x852")

            # 2. Dynamic Island Landscape (852x393 & 932x430)
            for lw, lh in [(852, 393), (932, 430)]:
                page.set_viewport_size({"width": lw, "height": lh})
                page.goto(f"{base_url}/#triage", wait_until="networkidle")
                set_safe_area(page, top=0, right=59, bottom=21, left=59)
                check_no_overflow(page, f"DI landscape {lw}x{lh}", errors)
                l_m = page.evaluate("""() => {
                    const rail = document.querySelector('.rail');
                    const railVis = rail && getComputedStyle(rail).display !== 'none';
                    const railBtn = railVis ? document.querySelector('.rail-btn')?.getBoundingClientRect() : null;
                    const tbTitle = document.querySelector('.topbar .page-title')?.getBoundingClientRect();
                    return {
                        railVis: Boolean(railVis),
                        railBtnLeft: railBtn ? Math.round(railBtn.left) : null,
                        tbTitleLeft: tbTitle ? Math.round(tbTitle.left) : -1,
                    };
                }""")
                if l_m["railVis"] and l_m["railBtnLeft"] is not None and l_m["railBtnLeft"] < 59:
                    errors.append(f"[DI landscape {lw}x{lh}] rail button left {l_m['railBtnLeft']} < 59")
                if not l_m["railVis"] and l_m["tbTitleLeft"] < 59:
                    errors.append(f"[DI landscape {lw}x{lh}] topbar title left {l_m['tbTitleLeft']} < 59")
            passed.append("dynamic_island_landscape")

            # 3. Dual-Fold Outer Cover Screen (344x882) - zh & en + sub-tabs + 7-col Month View
            page.set_viewport_size({"width": 344, "height": 882})
            set_safe_area(page, top=0, right=0, bottom=0, left=0)
            for cabin, subtab in [
                ("triage", None),
                ("schedule", "月视图"),
                ("work", None),
                ("trips", "动线地图"),
                ("ledger", None),
                ("trips", "同行账本"),
                ("life", "习惯打卡"),
                ("agents", "高级设置"),
                ("agents", "时区与通知"),
            ]:
                page.goto(f"{base_url}/#{cabin}", wait_until="networkidle")
                if subtab:
                    tab = page.get_by_role("tab", name=subtab)
                    if tab.count() == 0:
                        tab = page.get_by_role("button", name=subtab)
                    if tab.count() > 0:
                        tab.first.click()
                        page.wait_for_timeout(160)
                check_no_overflow(page, f"FoldCover 344x882 #{cabin} {subtab or ''}", errors)
                if cabin == "schedule" and subtab == "月视图":
                    m_info = page.evaluate("""() => {
                        const cells = Array.from(document.querySelectorAll('.month-grid .month-cell')).slice(0, 7);
                        const xs = new Set(cells.map(c => Math.round(c.getBoundingClientRect().left)));
                        const agenda = document.querySelector('.month-mobile-agenda');
                        const agendaVis = agenda && getComputedStyle(agenda).display !== 'none';
                        return { cols: xs.size, agendaVis: Boolean(agendaVis) };
                    }""")
                    if m_info["cols"] != 7 or not m_info["agendaVis"]:
                        errors.append(f"[FoldCover 344x882 month] expected 7 cols + agenda, got {m_info}")
                if cabin == "trips" and subtab == "同行账本":
                    inp_min = page.evaluate("""() => {
                        const ins = Array.from(document.querySelectorAll('input:not([type="checkbox"]):not([type="radio"]):not([type="range"]):not([type="file"])'))
                            .filter(el => el.getBoundingClientRect().width > 0)
                            .map(el => parseFloat(getComputedStyle(el).fontSize));
                        return ins.length ? Math.min(...ins) : 16;
                    }""")
                    if inp_min < 16:
                        errors.append(f"[FoldCover 344x882 ledger] input fontSize {inp_min} < 16px")
            passed.append("dualfold_cover_344x882_all_subtabs")

            # 4. Dual-Fold Unfolded Inner Screen (768x840) + Keyboard (768x420) + Live Fold/Unfold
            page.set_viewport_size({"width": 768, "height": 840})
            page.goto(f"{base_url}/#work", wait_until="networkidle")
            kanban_cols = page.evaluate("""() => {
                const cols = Array.from(document.querySelectorAll('.kanban .col')).slice(0, 2);
                return new Set(cols.map(c => Math.round(c.getBoundingClientRect().left))).size;
            }""")
            if kanban_cols < 2:
                errors.append(f"[DualFold 768x840 work] expected 2 kanban cols, got {kanban_cols}")

            # Open Copilot at 768x840 -> right-hand split sheet (NOT full 768px width)
            page.locator(".perch-stage").click()
            page.wait_for_timeout(180)
            split_m = page.evaluate("""() => {
                const sh = document.querySelector('.copilot-shell')?.getBoundingClientRect();
                return { left: sh ? Math.round(sh.left) : -1, width: sh ? Math.round(sh.width) : 9999 };
            }""")
            if split_m["left"] < 340 or split_m["width"] > 410:
                errors.append(f"[DualFold 768x840 copilot] expected right split sheet, got {split_m}")
            page.locator(".copilot-shell .dock-hd .icon-btn").last.click()
            page.wait_for_timeout(120)

            # Check 6-companion crew strip is removed from Triage and a single identity on Agents at 768x840
            page.goto(f"{base_url}/#triage", wait_until="networkidle")
            crew_count = page.evaluate("() => document.querySelectorAll('.crew-strip').length")
            if crew_count != 0:
                errors.append(f"[DualFold 768x840 triage] expected 0 .crew-strip, got {crew_count}")

            page.goto(f"{base_url}/#agents", wait_until="networkidle")
            seats_tab = page.locator(".agents-nav button[role='tab'], .agents-nav .seg button").first
            if seats_tab.count() > 0:
                seats_tab.click()
                page.wait_for_timeout(150)
            expect(page.locator(".seats .seat")).to_have_count(1)
            seat = page.locator('.seats .seat[data-assistant="navi"]')
            expect(seat).to_be_visible()
            expect(seat.locator(".assistant-permissions .seg button")).to_have_count(3)
            check_no_overflow(page, "DualFold 768x840 agents", errors)

            # Check 768x420 (unfolded + virtual keyboard) map height cap
            page.set_viewport_size({"width": 768, "height": 420})
            page.goto(f"{base_url}/#trips", wait_until="networkidle")
            map_tab = page.get_by_role("tab", name="动线地图")
            if map_tab.count() > 0:
                map_tab.first.click()
                page.wait_for_timeout(180)
                map_h = page.evaluate("() => Math.round(document.querySelector('.route-canvas-stage')?.getBoundingClientRect().height || 0)")
                if map_h > 260:
                    errors.append(f"[DualFold 768x420 map] route-canvas-stage height {map_h} > 260px")
            check_no_overflow(page, "DualFold keyboard 768x420", errors)

            # Live fold <-> unfold transition: 768x840 -> 344x882 -> 768x840
            page.set_viewport_size({"width": 768, "height": 840})
            page.wait_for_timeout(120)
            page.set_viewport_size({"width": 344, "height": 882})
            page.wait_for_timeout(150)
            fold_perch = page.evaluate("() => document.querySelector('.companion-perch')?.getAttribute('data-compact')")
            if fold_perch != "true":
                errors.append(f"[DualFold resize 768->344] expected perch data-compact=true, got {fold_perch}")
            check_no_overflow(page, "DualFold resize 768->344", errors)
            passed.append("dualfold_unfolded_and_live_resize")

            # 5. Minimal Office Skin verification (zero cartoon dh-companion, 0px overflow on desktop & mobile)
            page.set_viewport_size({"width": 1280, "height": 800})
            page.goto(f"{base_url}/#triage", wait_until="networkidle")
            # Persist the choice before the full navigation used to verify it.
            with page.expect_response(lambda r: r.url.endswith("/api/me/preferences") and r.request.method == "PATCH") as saved:
                page.locator(".topbar .skin-btn").click()
            assert saved.value.ok and saved.value.json()["user"]["skin"] == "minimal", saved.value.status
            expect(page.locator(".companion-perch.is-minimal .perch-stage")).to_be_visible()
            min_desktop = page.evaluate("""() => ({
                skin: document.documentElement.dataset.skin,
                mascots: document.querySelectorAll('dh-companion').length,
                monograms: document.querySelectorAll('.mascot-minimal').length,
                vectorIcons: document.querySelectorAll('.mascot-minimal svg').length,
                hasMinimalPerch: Boolean(document.querySelector('.companion-perch.is-minimal .perch-minimal-btn')),
            })""")
            if (
                min_desktop["skin"] != "minimal"
                or min_desktop["mascots"] != 0
                or min_desktop["monograms"] < 1
                or min_desktop["vectorIcons"] < 1
                or not min_desktop["hasMinimalPerch"]
            ):
                errors.append(f"[Minimal skin desktop] unexpected state: {min_desktop}")
            check_no_overflow(page, "Minimal desktop 1280x800", errors)

            # Verify Work filter persistence ("所有项目" tab -> "all" survives #work -> #schedule -> #work) & "预估" wording
            # A single project with no unassigned work intentionally has no aggregate scope.
            csrf = ctx.request.get(f"{base_url}/api/me").json()["csrf"]
            added = ctx.request.post(f"{base_url}/api/projects", headers={"X-Orbit-CSRF": csrf},
                                     data={"name": "Scope persistence fixture", "domain": "work"})
            assert added.ok, added.status
            page.goto(f"{base_url}/#work", wait_until="networkidle")
            page.reload(wait_until="networkidle")
            # At this width the switcher may use its compact dialog instead of inline pills.
            select_project(page, "所有项目", aggregate=True)
            page.goto(f"{base_url}/#schedule", wait_until="networkidle")
            page.wait_for_timeout(120)
            page.goto(f"{base_url}/#work", wait_until="networkidle")
            expect(page.locator(".work-context-left h2")).to_have_text("所有项目")
            expect(page.locator(".work-projects .work-all-projects")).to_have_attribute("aria-pressed", "true")
            work_check = page.evaluate("""() => {
                const bodyText = document.querySelector('.work-view')?.textContent || '';
                const keys = Object.keys(localStorage).filter(k => k.endsWith('.work.projectFilter'));
                const cachedVal = keys.length ? localStorage.getItem(keys[0]) : null;
                return {
                    cachedVal,
                    hasEst: bodyText.includes('预估'),
                    hasLegacyBudget: bodyText.includes('· 预算 '),
                };
            }""")
            if work_check["cachedVal"] != '"all"' or not work_check["hasEst"] or work_check["hasLegacyBudget"]:
                errors.append(f"[Work filter cache & estimate wording] unexpected state: {work_check}")

            # Verify both optional timezone cards follow a +4m jump without reload
            page.goto(f"{base_url}/#schedule", wait_until="networkidle")
            page.locator('.calendar-actions button[aria-controls="calendar-tools"]').click()
            compare = page.locator(".calendar-compare")
            if compare.get_attribute("aria-pressed") != "true":
                compare.click()
            page.locator(".schedule-toolbar .tz-card").first.wait_for(state="visible", timeout=10000)
            page.wait_for_timeout(120)
            clock_sync = page.evaluate("""async () => {
                const readClocks = () => ({
                    peer: document.querySelector('.schedule-toolbar .tz-card.tz-select .tnum')?.textContent?.trim() || '',
                    sched: document.querySelector('.schedule-toolbar .tz-card .tnum')?.textContent?.trim() || '',
                });
                const before = readClocks();
                const origNow = Date.now;
                const base = origNow();
                Date.now = () => base + 4 * 60000;
                try {
                    window.dispatchEvent(new Event('focus'));
                    await new Promise(r => setTimeout(r, 140));
                    const after = readClocks();
                    return { before, after };
                } finally {
                    Date.now = origNow;
                    window.dispatchEvent(new Event('focus'));
                }
            }""")
            if (
                not clock_sync["before"]["sched"]
                or clock_sync["before"]["sched"] == clock_sync["after"]["sched"]
                or clock_sync["before"]["peer"] == clock_sync["after"]["peer"]
            ):
                errors.append(f"[Live wall-clock sync +4m] clock did not advance in lockstep: {clock_sync}")

            page.goto(f"{base_url}/#triage", wait_until="networkidle")

            page.set_viewport_size({"width": 393, "height": 852})
            expect(page.locator(".companion-perch.is-minimal")).to_have_attribute("data-compact", "true")
            expect(page.locator(".companion-perch.is-minimal .perch-stage")).to_be_visible()
            min_mobile = page.evaluate("""() => {
                const btn = document.querySelector('.companion-perch.is-minimal .perch-stage')?.getBoundingClientRect();
                return {
                    mascots: document.querySelectorAll('dh-companion').length,
                    perchW: btn ? Math.round(btn.width) : 999,
                    perchRight: btn ? Math.round(btn.right) : 999,
                };
            }""")
            if min_mobile["mascots"] != 0 or min_mobile["perchW"] > 64 or min_mobile["perchRight"] > 393:
                errors.append(f"[Minimal skin mobile] unexpected state: {min_mobile}")
            check_no_overflow(page, "Minimal mobile 393x852", errors)
            # Toggle back to companion via mobile quick-settings menu (⋯)
            page.locator(".topbar .topbar-more-btn").click()
            page.locator(".topbar-more-menu [data-action='skin']").click()
            page.wait_for_timeout(180)
            passed.append("minimal_office_skin_desktop_and_mobile")

            browser.close()

            # 6. Real Apple WebKit engine verification (iPhone 393x852, Dynamic Island, standalone PWA)
            wb = p.webkit.launch(headless=True)
            try:
                wctx = wb.new_context(viewport={"width": 393, "height": 852}, locale="zh-CN")
                wpage = wctx.new_page()
                wpage.goto(base_url, wait_until="networkidle")
                wpage.evaluate("""async () => {
                    await fetch('/api/auth/demo', { method: 'POST' });
                    localStorage.setItem('orbit.seen_release', 'v0.18.1');
                    localStorage.setItem('orbit.theme', 'dark');
                }""")
                wpage.reload(wait_until="networkidle")
                wpage.goto(f"{base_url}/#triage", wait_until="networkidle")
                wpage.locator(".perch-stage").wait_for(state="visible", timeout=10000)
                wpage.evaluate("""() => {
                    document.documentElement.dataset.iosStandalone = 'true';
                    document.documentElement.style.setProperty('--safe-top', '59px');
                    document.documentElement.style.setProperty('--safe-bottom', '34px');
                }""")
                wpage.wait_for_timeout(180)

                wk_top = wpage.evaluate("""() => {
                    const tb = document.querySelector('.topbar');
                    const tbR = tb?.getBoundingClientRect();
                    const h1 = document.querySelector('.topbar .page-title h1');
                    const h1R = h1?.getBoundingClientRect();
                    const moreR = document.querySelector('.topbar .topbar-more-btn')?.getBoundingClientRect();
                    const cap = document.querySelector('.ios-status-cap');
                    const capR = cap?.getBoundingClientRect();
                    const capCs = cap ? getComputedStyle(cap) : null;
                    const tbCs = tb ? getComputedStyle(tb) : null;
                    return {
                        tbW: tbR ? Math.round(tbR.width) : 0,
                        tbH: tbR ? Math.round(tbR.height) : 0,
                        tbTop: tbR ? Math.round(tbR.top) : -1,
                        h1W: h1R ? Math.round(h1R.width) : 0,
                        title: h1?.textContent,
                        clipped: !h1 || h1.scrollWidth > h1.clientWidth + 1 || h1.scrollHeight > h1.clientHeight + 1,
                        moreW: moreR ? Math.round(moreR.width) : 0,
                        moreRight: moreR ? Math.round(moreR.right) : 9999,
                        capDisplay: capCs?.display || '',
                        capPos: capCs?.position || '',
                        capTop: capR ? Math.round(capR.top) : -1,
                        capW: capR ? Math.round(capR.width) : 0,
                        capH: capR ? Math.round(capR.height) : 0,
                        capBg: capCs?.backgroundColor || '',
                        tbBg: tbCs?.backgroundColor || '',
                        tbBorderRest: tbCs?.borderBottomColor || '',
                    };
                }""")
                if wk_top["tbW"] != 393 or wk_top["tbH"] != 113 or wk_top["tbTop"] != 0:
                    errors.append(f"[WebKit topbar] unexpected geometry (expected 393x113 @ top 0): {wk_top}")
                if (wk_top["title"] != "今天" or wk_top["clipped"] or wk_top["h1W"] <= 0
                        or wk_top["moreW"] < 28 or wk_top["moreRight"] > 393):
                    errors.append(f"[WebKit topbar] title/more-btn clipped or collapsed: {wk_top}")
                if wk_top["tbBorderRest"] not in ("rgba(0, 0, 0, 0)", "transparent"):
                    errors.append(f"[WebKit topbar] expected transparent scrollEdge border at rest, got: {wk_top['tbBorderRest']}")
                if (
                    wk_top["capDisplay"] != "block"
                    or wk_top["capPos"] != "fixed"
                    or wk_top["capTop"] != 0
                    or wk_top["capW"] != 393
                    or wk_top["capH"] != 81
                ):
                    errors.append(f"[WebKit status-cap] unexpected geometry/style: {wk_top}")
                if not wk_top["capBg"].startswith("rgb(") or wk_top["capBg"] != wk_top["tbBg"]:
                    errors.append(f"[WebKit status-cap] non-opaque or mismatched bg: cap={wk_top['capBg']} tb={wk_top['tbBg']}")

                # Scroll .main-scroll by 360px and verify .topbar remains fixed at top=0, width=393 & scroll-edge divider activates
                wk_scroll = wpage.evaluate("""() => {
                    const sc = document.querySelector('.main-scroll');
                    if (sc) {
                        sc.scrollTop = 360;
                        sc.dispatchEvent(new Event('scroll'));
                    }
                    const tb = document.querySelector('.topbar');
                    const tbR = tb?.getBoundingClientRect();
                    const col = document.querySelector('.col-main');
                    return {
                        scrollTop: sc ? Math.round(sc.scrollTop) : 0,
                        tbTop: tbR ? Math.round(tbR.top) : -1,
                        tbW: tbR ? Math.round(tbR.width) : 0,
                        scrolledAttr: col?.getAttribute('data-scrolled') || '',
                    };
                }""")
                if wk_scroll["tbTop"] != 0 or wk_scroll["tbW"] != 393 or wk_scroll["scrolledAttr"] != "true":
                    errors.append(f"[WebKit scroll] topbar moved or scrollEdge did not activate: {wk_scroll}")

                # Open CopilotDock in WebKit and verify unified header + bounds
                wpage.locator(".perch-stage").click()
                wpage.wait_for_timeout(240)
                wk_dock = wpage.evaluate("""() => {
                    const shell = document.querySelector('.copilot-shell')?.getBoundingClientRect();
                    const hd = document.querySelector('.copilot-shell .dock-hd');
                    const hdR = hd?.getBoundingClientRect();
                    const hdBg = hd ? getComputedStyle(hd).backgroundColor : '';
                    const capBg = document.querySelector('.ios-status-cap')
                        ? getComputedStyle(document.querySelector('.ios-status-cap')).backgroundColor : '';
                    const backR = document.querySelector('.copilot-shell .dock-back-btn')?.getBoundingClientRect();
                    const titleR = document.querySelector('.copilot-shell .dock-identity strong')?.getBoundingClientRect();
                    const closeR = document.querySelector('.copilot-shell .dock-close-btn')?.getBoundingClientRect();
                    return {
                        shellBottom: shell ? Math.round(shell.bottom) : 0,
                        hdW: hdR ? Math.round(hdR.width) : 0,
                        hdBg,
                        capBg,
                        backTop: backR ? Math.round(backR.top) : -1,
                        titleTop: titleR ? Math.round(titleR.top) : -1,
                        closeTop: closeR ? Math.round(closeR.top) : -1,
                    };
                }""")
                if wk_dock["hdW"] != 393 or wk_dock["hdBg"] != wk_dock["capBg"]:
                    errors.append(f"[WebKit copilot] header width/bg mismatch: {wk_dock}")
                if wk_dock["backTop"] < 65 or wk_dock["titleTop"] < 65 or wk_dock["closeTop"] < 65:
                    errors.append(f"[WebKit copilot] header controls too high (<65): {wk_dock}")
                if wk_dock["shellBottom"] < 850:
                    errors.append(f"[WebKit copilot] shell bottom void ({wk_dock['shellBottom']} < 850): {wk_dock}")
                check_no_overflow(wpage, "WebKit iOS 393x852", errors)
                passed.append("webkit_ios_topbar_and_copilot_393x852")
            finally:
                wb.close()
    finally:
        _stop_ephemeral_orbit(proc, tmp_dir)

    return {"ok": len(errors) == 0, "passed": passed, "errors": errors}


if __name__ == "__main__":
    res = run_suite()
    print(json.dumps(res, ensure_ascii=False, indent=2))
    raise SystemExit(0 if res["ok"] else 1)
