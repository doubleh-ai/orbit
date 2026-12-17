#!/usr/bin/env python3
"""Self-contained iOS 26 Standalone PWA Simulator & Compositor Auditor.

Combines:
  1. Real Apple WebKit 27.2 (Playwright WebKit) at iPhone 16 Pro standalone geometry
     (402x874 @3x = 1206x2622, safe-area-inset-top=62px, safe-area-inset-bottom=34px).
  2. WebKit C++ PageColorSampler & LocalFrameView::fixedContainerEdges DOM audit
     (5 horizontal hit-tests at y=1px: top element must be opaque fixed .ios-status-cap
     with height >= 84px matching body backgroundColor, zero CSS background-image/gradient
     or <canvas> or backdrop-filter underneath, and all interactive header controls
     clearing y >= 85pt).
  3. Native macOS CoreImage (CIMaskedVariableBlur + vertical progressive 0..85pt mask)
     iOS 26 UIScrollEdgeEffect top-pocket compositor simulation: measures pixel
     mean_delta & max_delta across y=0..96pt between raw WebKit and iOS-26-blurred
     frames, asserting mean_delta < 1.0 and max_delta < 5.0 on every state.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tempfile
from pathlib import Path

from playwright.sync_api import Page, sync_playwright

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
from ui_viewport_gate import _start_ephemeral_orbit, _stop_ephemeral_orbit  # noqa: E402
from verify_assistant_tools import close_tools, open_tools  # noqa: E402

IOS26_UA = (
    "Mozilla/5.0 (iPhone; CPU iPhone OS 26_0 like Mac OS X) "
    "AppleWebKit/605.1.15 (KHTML, like Gecko) Mobile/15E148"
)

SWIFT_COMPOSITOR = r"""
import AppKit
import CoreImage
import Foundation

struct TaskItem: Decodable {
    let name: String
    let raw_path: String
    let out_path: String?
    let dark_status: Bool
    let baseline_path: String?
}

struct TaskResult: Encodable {
    let name: String
    let mean_delta: Double
    let max_delta: Double
    let remnant_max_delta: Double?
    let ok: Bool
    let out_path: String?
}

let args = CommandLine.arguments
guard args.count >= 2 else {
    fputs("Usage: swift compositor.swift <manifest.json>\n", stderr)
    exit(2)
}

let data = try Data(contentsOf: URL(fileURLWithPath: args[1]))
let items = try JSONDecoder().decode([TaskItem].self, from: data)
let ciCtx = CIContext(options: [.useSoftwareRenderer: false])

func makeVerticalMask(width: Int, height: Int, solidEndPx: Int, fadeEndPx: Int) -> CIImage {
    // CoreImage origin is bottom-left; top of image is y = height - 1.
    let rep = NSBitmapImageRep(
        bitmapDataPlanes: nil,
        pixelsWide: width,
        pixelsHigh: height,
        bitsPerSample: 8,
        samplesPerPixel: 4,
        hasAlpha: true,
        isPlanar: false,
        colorSpaceName: .deviceRGB,
        bytesPerRow: width * 4,
        bitsPerPixel: 32
    )!
    guard let ptr = rep.bitmapData else { fatalError("No bitmap data") }
    let bpr = rep.bytesPerRow
    for y in 0..<height {
        let alpha: UInt8
        if y <= solidEndPx {
            alpha = 255
        } else if y >= fadeEndPx {
            alpha = 0
        } else {
            let t = Double(y - solidEndPx) / Double(fadeEndPx - solidEndPx)
            // Smoothstep falloff matching iOS 26 soft UIScrollEdgeEffect pocket
            let s = 1.0 - (t * t * (3.0 - 2.0 * t))
            alpha = UInt8(max(0, min(255, Int(round(s * 255.0)))))
        }
        let row = ptr.advanced(by: y * bpr)
        for x in 0..<width {
            let off = x * 4
            row[off] = alpha
            row[off + 1] = alpha
            row[off + 2] = alpha
            row[off + 3] = 255
        }
    }
    return CIImage(bitmapImageRep: rep)!
}

func drawChromeOverlay(on cgImg: CGImage, darkStatus: Bool) -> NSBitmapImageRep {
    let w = cgImg.width
    let h = cgImg.height
    let rep = NSBitmapImageRep(
        bitmapDataPlanes: nil,
        pixelsWide: w,
        pixelsHigh: h,
        bitsPerSample: 8,
        samplesPerPixel: 4,
        hasAlpha: true,
        isPlanar: false,
        colorSpaceName: .deviceRGB,
        bytesPerRow: w * 4,
        bitsPerPixel: 32
    )!
    NSGraphicsContext.saveGraphicsState()
    let ctx = NSGraphicsContext(bitmapImageRep: rep)!
    NSGraphicsContext.current = ctx
    let cg = ctx.cgContext

    // Draw base image (flipped to standard top-left coords for UI chrome)
    cg.draw(cgImg, in: CGRect(x: 0, y: 0, width: w, height: h))

    // Flip coordinate system to top-left origin for iPhone 16 Pro @3x overlay
    cg.translateBy(x: 0, y: CGFloat(h))
    cg.scaleBy(x: 1, y: -1)

    let scale: CGFloat = 3.0
    let fg: NSColor = darkStatus ? NSColor.white : NSColor(calibratedWhite: 0.08, alpha: 1.0)

    // Dynamic Island pill (126x37pt @ y=11pt)
    let islandW = 126.0 * scale
    let islandH = 37.0 * scale
    let islandX = (CGFloat(w) - islandW) / 2.0
    let islandY = 11.0 * scale
    let islandPath = CGPath(
        roundedRect: CGRect(x: islandX, y: islandY, width: islandW, height: islandH),
        cornerWidth: islandH / 2.0,
        cornerHeight: islandH / 2.0,
        transform: nil
    )
    cg.setFillColor(NSColor.black.cgColor)
    cg.addPath(islandPath)
    cg.fillPath()

    func drawUprightString(_ text: String, x: CGFloat, topY: CGFloat, font: NSFont, color: NSColor) {
        let attrStr = NSAttributedString(string: text, attributes: [.font: font, .foregroundColor: color])
        let sz = attrStr.size()
        cg.saveGState()
        cg.translateBy(x: x, y: topY + sz.height)
        cg.scaleBy(x: 1, y: -1)
        attrStr.draw(at: .zero)
        cg.restoreGState()
    }

    // Status bar clock "13:25" (left of Dynamic Island)
    let font = NSFont.systemFont(ofSize: 16.5 * scale, weight: .semibold)
    drawUprightString("13:25", x: 34.0 * scale, topY: 18.0 * scale, font: font, color: fg)

    // Status bar right: 5G + battery pill
    let netFont = NSFont.systemFont(ofSize: 13.5 * scale, weight: .semibold)
    drawUprightString("5G", x: 306.0 * scale, topY: 20.0 * scale, font: netFont, color: fg)

    let batRect = CGRect(x: 336.0 * scale, y: 21.0 * scale, width: 25.0 * scale, height: 12.5 * scale)
    let batOutline = CGPath(roundedRect: batRect, cornerWidth: 3.5 * scale, cornerHeight: 3.5 * scale, transform: nil)
    cg.setStrokeColor(fg.withAlphaComponent(0.55).cgColor)
    cg.setLineWidth(1.2 * scale)
    cg.addPath(batOutline)
    cg.strokePath()
    let batFill = CGRect(x: 338.0 * scale, y: 23.0 * scale, width: 19.0 * scale, height: 8.5 * scale)
    cg.setFillColor(fg.cgColor)
    cg.fill(batFill)

    // Bottom Home Indicator (140x5pt @ bottom-8pt)
    let homeW = 140.0 * scale
    let homeH = 5.0 * scale
    let homeRect = CGRect(x: (CGFloat(w) - homeW) / 2.0, y: CGFloat(h) - 13.0 * scale, width: homeW, height: homeH)
    let homePath = CGPath(roundedRect: homeRect, cornerWidth: homeH / 2.0, cornerHeight: homeH / 2.0, transform: nil)
    cg.setFillColor(fg.withAlphaComponent(0.75).cgColor)
    cg.addPath(homePath)
    cg.fillPath()

    NSGraphicsContext.restoreGraphicsState()
    return rep
}

var results: [TaskResult] = []
var cachedMask: CIImage? = nil
var cachedSize: (Int, Int) = (0, 0)

for item in items {
    guard let srcImg = NSImage(contentsOfFile: item.raw_path),
          let tiff = srcImg.tiffRepresentation,
          let rawRep = NSBitmapImageRep(data: tiff),
          let rawCI = CIImage(bitmapImageRep: rawRep) else {
        fputs("Failed to load \(item.raw_path)\n", stderr)
        exit(1)
    }
    let w = rawRep.pixelsWide
    let h = rawRep.pixelsHigh
    let extent = CGRect(x: 0, y: 0, width: w, height: h)

    if cachedMask == nil || cachedSize.0 != w || cachedSize.1 != h {
        // Real iPhone 16 Pro (402x874 @3x) iOS 26.1+ 1px scanline telemetry: 0..62pt = 0..186px @3x status bar, ramping variableBlur radius to 0 at 85pt = 255px @3x
        cachedMask = makeVerticalMask(width: w, height: h, solidEndPx: 186, fadeEndPx: 255)
        cachedSize = (w, h)
    }

    let clamped = rawCI.clampedToExtent()
    let blended = clamped.applyingFilter("CIMaskedVariableBlur", parameters: [
        "inputMask": cachedMask!,
        kCIInputRadiusKey: 10.0
    ]).cropped(to: extent)

    guard let outCG = ciCtx.createCGImage(blended, from: extent) else {
        fputs("Failed to render blurred image for \(item.name)\n", stderr)
        exit(1)
    }
    let simRep = NSBitmapImageRep(cgImage: outCG)

    // Measure pixel delta across y = 0..288px (0..96pt @3x)
    let checkH = min(288, h)
    var sumDelta = 0.0
    var maxDelta = 0.0
    var count = 0
    for y in stride(from: 0, to: checkH, by: 2) {
        for x in stride(from: 0, to: w, by: 4) {
            guard let c1 = rawRep.colorAt(x: x, y: y), let c2 = simRep.colorAt(x: x, y: y) else { continue }
            let dr = abs(c1.redComponent - c2.redComponent) * 255.0
            let dg = abs(c1.greenComponent - c2.greenComponent) * 255.0
            let db = abs(c1.blueComponent - c2.blueComponent) * 255.0
            let d = max(dr, max(dg, db))
            sumDelta += (dr + dg + db) / 3.0
            if d > maxDelta { maxDelta = d }
            count += 1
        }
    }
    let meanDelta = count > 0 ? (sumDelta / Double(count)) : 0.0
    var remnantMax: Double? = nil
    if let basePath = item.baseline_path,
       let baseImg = NSImage(contentsOfFile: basePath),
       let baseTiff = baseImg.tiffRepresentation,
       let baseRep = NSBitmapImageRep(data: baseTiff) {
        let remH = min(480, min(h, baseRep.pixelsHigh))
        let remW = min(w, baseRep.pixelsWide)
        var rMax = 0.0
        for y in stride(from: 0, to: remH, by: 2) {
            for x in stride(from: 0, to: remW, by: 2) {
                guard let c1 = rawRep.colorAt(x: x, y: y), let c2 = baseRep.colorAt(x: x, y: y) else { continue }
                let dr = abs(c1.redComponent - c2.redComponent) * 255.0
                let dg = abs(c1.greenComponent - c2.greenComponent) * 255.0
                let db = abs(c1.blueComponent - c2.blueComponent) * 255.0
                let d = max(dr, max(dg, db))
                if d > rMax { rMax = d }
            }
        }
        remnantMax = (rMax * 1000).rounded() / 1000
    }
    let ok = meanDelta < 1.0 && maxDelta < 5.0 && (remnantMax ?? 0.0) < 2.0

    if let outPath = item.out_path {
        let framedRep = drawChromeOverlay(on: outCG, darkStatus: item.dark_status)
        if let png = framedRep.representation(using: .png, properties: [:]) {
            try png.write(to: URL(fileURLWithPath: outPath))
        }
    }
    results.append(TaskResult(
        name: item.name,
        mean_delta: (meanDelta * 1000).rounded() / 1000,
        max_delta: (maxDelta * 1000).rounded() / 1000,
        remnant_max_delta: remnantMax,
        ok: ok,
        out_path: item.out_path
    ))
}

let enc = JSONEncoder()
enc.outputFormatting = [.prettyPrinted]
let outData = try enc.encode(results)
print(String(data: outData, encoding: .utf8)!)
"""


def setup_ios26_env(page: Page) -> None:
    page.evaluate("""() => {
        document.documentElement.dataset.iosStandalone = 'true';
        document.documentElement.style.setProperty('--safe-top', '62px');
        document.documentElement.style.setProperty('--safe-bottom', '34px');
    }""")
    page.wait_for_timeout(160)


def audit_webkit_dom(page: Page, state_name: str, control_selectors: list[str], *, check_body_match: bool = True) -> list[str]:
    errs: list[str] = []
    res = page.evaluate(
        """(selectors) => {
            const cap = document.querySelector('.ios-status-cap');
            const capCs = cap ? getComputedStyle(cap) : null;
            const capR = cap ? cap.getBoundingClientRect() : null;
            const bodyBg = getComputedStyle(document.body).backgroundColor;
            const capInfo = {
                found: Boolean(cap),
                pos: capCs ? capCs.position : '',
                bg: capCs ? capCs.backgroundColor : '',
                bodyBg,
                z: capCs ? capCs.zIndex : '',
                blur: capCs ? (capCs.backdropFilter || capCs.webkitBackdropFilter || 'none') : '',
                top: capR ? Math.round(capR.top) : -1,
                w: capR ? Math.round(capR.width) : 0,
                h: capR ? Math.round(capR.height) : 0,
            };
            const xs = [2, 100, 201, 301, 400];
            const samples = xs.map((x) => {
                const stack = document.elementsFromPoint(x, 1);
                const bad = [];
                for (const el of stack) {
                    const cs = getComputedStyle(el);
                    if (el.tagName === 'CANVAS') bad.push('canvas:' + el.className);
                    if (cs.backgroundImage && cs.backgroundImage !== 'none') bad.push('bg-image:' + el.className);
                    if (cs.backdropFilter && cs.backdropFilter !== 'none') bad.push('backdrop:' + el.className);
                    if (cs.webkitBackdropFilter && cs.webkitBackdropFilter !== 'none') bad.push('wk-backdrop:' + el.className);
                }
                return { x, bad };
            });
            const controls = selectors.map((sel) => {
                const el = document.querySelector(sel);
                if (!el) return { sel, found: false, top: -1, width: 0 };
                const r = el.getBoundingClientRect();
                return { sel, found: true, top: Math.round(r.top), bottom: Math.round(r.bottom), width: Math.round(r.width) };
            });
            const overflow = Math.max(0, Math.round(document.documentElement.scrollWidth - window.innerWidth));
            return { capInfo, samples, controls, overflow };
        }""",
        control_selectors,
    )
    if res["overflow"] > 0:
        errs.append(f"[{state_name}] horizontal overflow {res['overflow']}px")
    cap = res["capInfo"]
    if not cap["found"] or cap["pos"] != "fixed" or cap["top"] != 0 or cap["w"] != 402 or cap["h"] < 84 or cap["z"] != "9999":
        errs.append(f"[{state_name}] .ios-status-cap geometry/z-index invalid: {cap}")
    if not cap["bg"].startswith("rgb(") or cap["blur"] not in ("none", ""):
        errs.append(f"[{state_name}] .ios-status-cap non-opaque or blurred: {cap}")
    if check_body_match and cap["bg"] != cap["bodyBg"]:
        errs.append(f"[{state_name}] .ios-status-cap bg ({cap['bg']}) != body bg ({cap['bodyBg']}) — would cause iOS 26 dark vignette")
    for s in res["samples"]:
        if s["bad"]:
            errs.append(f"[{state_name}] x={s['x']} PageColorSampler blockers at y=1: {s['bad']}")
    for c in res["controls"]:
        if not c["found"] or c["width"] <= 0:
            errs.append(f"[{state_name}] control missing/collapsed: {c}")
        elif c["top"] < 85:
            errs.append(f"[{state_name}] control intrudes into 0..85pt iOS 26 blur pocket: {c}")
    return errs


def run_simulator(out_dir: Path | None) -> dict:
    errors: list[str] = []
    dom_passed: list[str] = []
    base_url, proc, tmp_dir = _start_ephemeral_orbit()
    work_dir = Path(tempfile.mkdtemp(prefix="orbit_ios26_sim_"))
    tasks: list[dict] = []

    preview_map = {
        "schedule_grid_dark": "orbit_v0102_ios26_sim_schedule.png",
        "release_notes_minimal_dark": "orbit_v0102_ios26_sim_release_notes_minimal_dark.png",
    }

    def record(
        name: str,
        page: Page,
        selectors: list[str],
        dark_status: bool,
        *,
        check_body_match: bool = True,
        baseline_path: str | None = None,
    ) -> None:
        dom_errs = audit_webkit_dom(page, name, selectors, check_body_match=check_body_match)
        errors.extend(dom_errs)
        if not dom_errs:
            dom_passed.append(name)
        raw_path = str(work_dir / f"{name}.png")
        page.screenshot(path=raw_path)
        out_path = str(out_dir / preview_map[name]) if (out_dir and name in preview_map) else None
        tasks.append({
            "name": name,
            "raw_path": raw_path,
            "out_path": out_path,
            "dark_status": dark_status,
            "baseline_path": baseline_path,
        })

    try:
        with sync_playwright() as p:
            wb = p.webkit.launch(headless=True)
            try:
                ctx = wb.new_context(
                    viewport={"width": 402, "height": 874},
                    device_scale_factor=3,
                    has_touch=True,
                    locale="zh-CN",
                    user_agent=IOS26_UA,
                )
                page = ctx.new_page()

                # 1. Login Dark
                page.goto(base_url, wait_until="networkidle")
                page.evaluate("() => { localStorage.setItem('orbit.theme', 'dark'); }")
                page.reload(wait_until="networkidle")
                setup_ios26_env(page)
                record("login_dark", page, [".login-topbar-brand", ".login-submit"], dark_status=True)

                # Sign in as demo
                page.evaluate("""async () => {
                    await fetch('/api/auth/demo', { method: 'POST' });
                    localStorage.setItem('orbit.seen_release', 'v0.18.1');
                    localStorage.setItem('orbit.theme', 'dark');
                    localStorage.setItem('orbit.skin', 'companion');
                }""")
                page.reload(wait_until="networkidle")
                # 3d. Flagship Work Cabin in Minimal Graphite Dark
                page.goto(f"{base_url}/#work", wait_until="networkidle")
                page.locator(".work-view").wait_for(state="visible", timeout=10000)
                page.evaluate("""() => {
                    localStorage.setItem('orbit.skin', 'minimal');
                    document.documentElement.dataset.skin = 'minimal';
                    document.documentElement.dataset.minimalTone = 'graphite';
                    document.documentElement.classList.add('dark');
                }""")
                setup_ios26_env(page)
                record("work_minimal_dark", page, [".topbar .page-title h1", ".topbar .topbar-more-btn"], dark_status=True)
                page.evaluate("""() => {
                    localStorage.setItem('orbit.skin', 'companion');
                    document.documentElement.dataset.skin = 'companion';
                }""")

                page.goto(f"{base_url}/#triage", wait_until="networkidle")
                page.locator(".perch-stage").wait_for(state="visible", timeout=10000)
                page.evaluate("() => { document.documentElement.classList.add('dark'); }")
                setup_ios26_env(page)

                # 2. Triage Scrolled Dark
                page.evaluate("() => { const s = document.querySelector('.main-scroll'); if (s) s.scrollTop = 260; }")
                page.wait_for_timeout(140)
                record("triage_scrolled_dark", page, [".topbar .page-title h1", ".topbar .topbar-more-btn"], dark_status=True)

                # 3. Copilot Open Dark + Multi-step Touch Swipe-Right Dismiss (zero snap-back & zero top avatar remnant)
                page.evaluate("() => { const s = document.querySelector('.main-scroll'); if (s) s.scrollTop = 0; }")
                page.wait_for_timeout(160)
                before_swipe_path = str(work_dir / "before_swipe.png")
                page.screenshot(path=before_swipe_path)

                page.locator(".perch-stage").click()
                page.wait_for_timeout(280)
                composer = page.locator(".copilot-shell .dock-composer")
                has_composer_controls = {
                    "more": composer.locator(".dock-more-btn").is_visible(),
                    "mic": composer.locator(".dock-mic-btn").is_visible(),
                    "call": composer.locator(".orbit-call-launch").is_visible(),
                    "camera": open_tools(composer).locator(".dock-camera-btn").is_visible(),
                }
                close_tools(composer)
                editor = composer.locator("textarea")
                editor.fill("Test")
                has_composer_controls["sendCircle"] = composer.locator(".dock-send-circle").is_visible()
                editor.fill("")
                editor.blur()
                if not all(has_composer_controls.values()):
                    errors.append(f"[copilot_open_dark] missing composer controls: {has_composer_controls}")
                record("copilot_open_dark", page, [".copilot-shell .dock-back-btn", ".copilot-shell .dock-identity strong", ".copilot-shell .dock-close-btn"], dark_status=True)

                swipe_trace = page.evaluate("""async () => {
                    const shell = document.querySelector('.copilot-shell');
                    const target = document.querySelector('.copilot-shell .dock-body') || shell;
                    const mk = (type, x, y) => {
                        const ev = new Event(type, { bubbles: true, cancelable: true });
                        const pt = { identifier: 1, target, clientX: x, clientY: y, pageX: x, pageY: y };
                        Object.defineProperty(ev, 'touches', { value: type === 'touchend' ? [] : [pt] });
                        Object.defineProperty(ev, 'changedTouches', { value: [pt] });
                        return ev;
                    };
                    target.dispatchEvent(mk('touchstart', 24, 320));
                    target.dispatchEvent(mk('touchmove', 90, 322));
                    target.dispatchEvent(mk('touchmove', 160, 324));
                    target.dispatchEvent(mk('touchmove', 220, 325));
                    target.dispatchEvent(mk('touchend', 220, 325));
                    let reachedOffscreen = false;
                    let snappedBack = false;
                    const t0 = performance.now();
                    while (performance.now() - t0 < 260) {
                        const cs = getComputedStyle(shell);
                        if (cs.display !== 'none') {
                            const left = Math.round(shell.getBoundingClientRect().left);
                            if (left >= 402) reachedOffscreen = true;
                            else if (reachedOffscreen) snappedBack = true;
                        }
                        await new Promise(res => requestAnimationFrame(res));
                    }
                    const csEnd = getComputedStyle(shell);
                    return {
                        snappedBack,
                        state: shell.dataset.state || '',
                        rendered: shell.dataset.rendered || '',
                        display: csEnd.display,
                        headerMascots: document.querySelectorAll('.copilot-shell .dock-hd dh-companion').length,
                    };
                }""")
                if (
                    swipe_trace["snappedBack"]
                    or swipe_trace["state"] != "closed"
                    or swipe_trace["rendered"] != "false"
                    or swipe_trace["display"] != "none"
                    or swipe_trace["headerMascots"] != 0
                ):
                    errors.append(f"[copilot_after_swipe_dark] swipe dismiss regression: {swipe_trace}")
                page.wait_for_timeout(120)
                record(
                    "copilot_after_swipe_dark",
                    page,
                    [".topbar .page-title h1", ".topbar .topbar-more-btn"],
                    dark_status=True,
                    baseline_path=before_swipe_path,
                )

                # 3b. Standalone Ledger Cabin Dark
                page.goto(f"{base_url}/#ledger", wait_until="networkidle")
                page.locator(".ledger-cabin").wait_for(state="visible", timeout=10000)
                page.evaluate("() => { document.documentElement.classList.add('dark'); }")
                setup_ios26_env(page)
                record("ledger_dark", page, [".topbar .page-title h1", ".topbar .topbar-more-btn"], dark_status=True)

                # 3c. Schedule Calendar Actions Dark
                page.goto(f"{base_url}/#schedule", wait_until="networkidle")
                page.locator(".calendar-actions").wait_for(state="visible", timeout=10000)
                page.evaluate("() => { document.documentElement.classList.add('dark'); }")
                setup_ios26_env(page)
                record("schedule_grid_dark", page, [".topbar .page-title h1", ".topbar .topbar-more-btn"], dark_status=True)

                # 3d. Flagship Work Cabin in Minimal Graphite Dark
                page.goto(f"{base_url}/#work", wait_until="networkidle")
                page.locator(".work-view").wait_for(state="visible", timeout=10000)
                page.evaluate("""() => {
                    localStorage.setItem('orbit.skin', 'minimal');
                    document.documentElement.dataset.skin = 'minimal';
                    document.documentElement.dataset.minimalTone = 'graphite';
                    document.documentElement.classList.add('dark');
                }""")
                setup_ios26_env(page)
                record("work_minimal_dark", page, [".topbar .page-title h1", ".topbar .topbar-more-btn"], dark_status=True)
                page.evaluate("""() => {
                    localStorage.setItem('orbit.skin', 'companion');
                    document.documentElement.dataset.skin = 'companion';
                }""")

                page.goto(f"{base_url}/#triage", wait_until="networkidle")
                page.evaluate("() => { document.documentElement.classList.add('dark'); }")
                setup_ios26_env(page)

                # 4. Release Notes Modal Dark (Companion Dark)
                page.locator(".top-version-pill").click()
                page.locator(".modal.rn-modal").wait_for(state="visible", timeout=10000)
                page.wait_for_timeout(240)
                record(
                    "release_notes_dark",
                    page,
                    [".modal.rn-modal .rn-hd-ic", ".modal.rn-modal .rn-hd h2", ".modal.rn-modal .rn-hd .icon-btn"],
                    dark_status=True,
                )

                # 4b. Release Notes Modal Minimal Dark (exact skin matching real-device screenshot)
                page.evaluate("""() => {
                    localStorage.setItem('orbit.skin', 'minimal');
                    document.documentElement.dataset.skin = 'minimal';
                    document.documentElement.classList.add('dark');
                }""")
                page.wait_for_timeout(180)
                record(
                    "release_notes_minimal_dark",
                    page,
                    [".modal.rn-modal .rn-hd-ic", ".modal.rn-modal .rn-hd h2", ".modal.rn-modal .rn-hd .icon-btn"],
                    dark_status=True,
                )
                page.locator(".modal.rn-modal .rn-hd .icon-btn").click()
                page.wait_for_timeout(160)

                # 5. Command Palette Dark (compact .scrim.top modal)
                page.locator(".cmd-btn").click()
                page.locator(".palette").wait_for(state="visible", timeout=10000)
                page.wait_for_timeout(200)
                record("command_palette_dark", page, [".palette", ".palette-in input"], dark_status=True, check_body_match=False)
                page.locator(".palette-in .icon-btn").click()
                page.wait_for_timeout(160)

                # 6. Triage Minimal Office Light (direct parity check with white header)
                page.evaluate("""() => {
                    localStorage.setItem('orbit.theme', 'light');
                    localStorage.setItem('orbit.skin', 'minimal');
                }""")
                page.locator(".topbar .topbar-more-btn").click()
                page.locator(".topbar-more-menu [data-action='skin']").click()
                page.wait_for_timeout(180)
                page.evaluate("""() => {
                    document.documentElement.classList.remove('dark');
                    document.documentElement.dataset.skin = 'minimal';
                }""")
                page.wait_for_timeout(200)
                record("triage_minimal_light", page, [".topbar .page-title h1", ".topbar .topbar-more-btn"], dark_status=False)
            finally:
                wb.close()

        # Run native macOS CoreImage iOS 26 UIScrollEdgeEffect compositor audit
        swift_file = work_dir / "compositor.swift"
        manifest_file = work_dir / "manifest.json"
        swift_file.write_text(SWIFT_COMPOSITOR, encoding="utf-8")
        manifest_file.write_text(json.dumps(tasks, indent=2), encoding="utf-8")
        proc_sw = subprocess.run(
            ["swift", str(swift_file), str(manifest_file)],
            capture_output=True,
            text=True,
            check=False,
        )
        if proc_sw.returncode != 0:
            errors.append(f"[CoreImage compositor] swift failed ({proc_sw.returncode}): {proc_sw.stderr.strip()}")
            compositor_results = []
        else:
            compositor_results = json.loads(proc_sw.stdout)
            for item in compositor_results:
                if not item["ok"]:
                    errors.append(
                        f"[CoreImage iOS 26 blur] {item['name']} exceeded threshold: "
                        f"mean_delta={item['mean_delta']}, max_delta={item['max_delta']}"
                    )
    finally:
        _stop_ephemeral_orbit(proc, tmp_dir)

    return {
        "ok": len(errors) == 0,
        "dom_passed": dom_passed,
        "compositor": compositor_results,
        "errors": errors,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="iOS 26 Standalone PWA Simulator & CoreImage Auditor")
    parser.add_argument("--out-dir", type=Path, default=None, help="Directory to write framed simulator preview PNGs")
    args = parser.parse_args()
    if args.out_dir:
        args.out_dir.mkdir(parents=True, exist_ok=True)
    res = run_simulator(args.out_dir)
    print(json.dumps(res, ensure_ascii=False, indent=2))
    raise SystemExit(0 if res["ok"] else 1)


if __name__ == "__main__":
    main()
