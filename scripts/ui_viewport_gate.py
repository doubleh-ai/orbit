#!/usr/bin/env python3
"""Deterministic multi-viewport UI geometric & runtime gate using native Playwright.

Runs all configured routes x viewports in headless Chromium (preferring local Chrome
via channel="chrome" with fallback to Playwright Chromium), evaluates real
`getBoundingClientRect()` geometric invariants, checks console & HTTP >= 400 errors,
and outputs compact JSON.

Zero screenshots are captured when all gates pass (saving vision tokens).
Screenshots are captured ONLY for failing viewports (or with --always-screenshot).

Usage:
  .venv/bin/python scripts/ui_viewport_gate.py --profile orbit
  .venv/bin/python scripts/ui_viewport_gate.py --profile orbit --ephemeral
  .venv/bin/python scripts/ui_viewport_gate.py --url http://127.0.0.1:8097 --viewports 1440x900,390x844
"""

from __future__ import annotations

import argparse
import json
import os
import re
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_ORBIT_CABINS = ("login", "triage", "schedule", "work", "trips", "ledger", "life", "agents")

PROFILES: dict[str, dict[str, Any]] = {
    "orbit": {
        "urls": ["http://127.0.0.1:8097/"],
        "viewports": ["1440x900", "1120x860", "768x840", "430x860", "390x844", "344x882"],
    },
    "prism": {
        "urls": [
            "http://127.0.0.1:8088/prism",
            "http://127.0.0.1:8088/futures",
        ],
        "viewports": ["1440x900", "390x844"],
    },
    "studio": {
        "urls": ["http://127.0.0.1:8090/#hq"],
        "viewports": ["1440x900", "390x844"],
    },
    "ops": {
        "urls": ["http://127.0.0.1:18993/ops/#overview"],
        "viewports": ["1440x900", "390x844"],
    },
}

GEOMETRIC_AUDIT_JS = r"""() => {
  const vw = window.innerWidth;
  const vh = window.innerHeight;
  const docOverflowPx = Math.max(0, Math.round(document.documentElement.scrollWidth - vw));

  const isVisible = (el) => {
    const style = window.getComputedStyle(el);
    if (style.display === 'none' || style.visibility === 'hidden' || parseFloat(style.opacity || '1') === 0) {
      return false;
    }
    const r = el.getBoundingClientRect();
    return r.width > 0.5 && r.height > 0.5;
  };

  const describe = (el) => {
    const id = el.id ? '#' + el.id : '';
    const cls = typeof el.className === 'string' && el.className.trim()
      ? '.' + el.className.trim().split(/\s+/).slice(0, 2).join('.')
      : '';
    const txt = (el.innerText || el.textContent || '').trim().replace(/\s+/g, ' ').slice(0, 28);
    return `${el.tagName.toLowerCase()}${id}${cls}${txt ? `("${txt}")` : ''}`;
  };

  const viewportClip = [];
  const cardClip = [];
  const crushedText = [];
  const wrappedPills = [];
  const misalignedSelects = [];

  // Gate 1: viewport & parent card horizontal clipping
  const candidates = document.querySelectorAll('button, a.btn, input, select, .select-btn, .card, .modal, .badge, .chip, h1, h2, h3');
  for (const el of candidates) {
    if (!isVisible(el)) continue;
    const r = el.getBoundingClientRect();
    let scrollParent = el.parentElement;
    let inHorizontalScroller = false;
    while (scrollParent && scrollParent !== document.body) {
      const ox = window.getComputedStyle(scrollParent).overflowX;
      if ((ox === 'auto' || ox === 'scroll') && scrollParent.scrollWidth > scrollParent.clientWidth + 2) {
        inHorizontalScroller = true;
        break;
      }
      scrollParent = scrollParent.parentElement;
    }
    if (!inHorizontalScroller && (r.left < -1.5 || r.right > vw + 1.5)) {
      if (viewportClip.length < 10) {
        viewportClip.push({
          el: describe(el),
          left: Math.round(r.left),
          right: Math.round(r.right),
          vw,
        });
      }
    }
    const card = el.closest('.card, .modal');
    if (card && card !== el && !inHorizontalScroller) {
      const cr = card.getBoundingClientRect();
      if (cr.width > 10 && (r.right > cr.right + 2 || r.left < cr.left - 2)) {
        if (cardClip.length < 10) {
          cardClip.push({
            el: describe(el),
            card: describe(card),
            overflowRight: Math.round(r.right - cr.right),
          });
        }
      }
    }
  }

  // Gate 2: anti-vertical-noodle crushing inside cards
  const growNodes = document.querySelectorAll('.proj-head > .grow, .trip-head > .grow, .card h1, .card h2, .card h3');
  for (const el of growNodes) {
    if (!isVisible(el)) continue;
    const txt = (el.innerText || '').trim();
    if (txt.length < 4) continue;
    const r = el.getBoundingClientRect();
    const minW = (el.matches('.proj-head > .grow, .trip-head > .grow')) ? 200 : 110;
    if (r.width < minW && r.height > 44) {
      if (crushedText.length < 8) {
        crushedText.push({ el: describe(el), width: Math.round(r.width), height: Math.round(r.height) });
      }
    }
  }

  // Gate 3: single-line pill integrity
  for (const el of document.querySelectorAll('.badge, .chip')) {
    if (!isVisible(el)) continue;
    const r = el.getBoundingClientRect();
    const maxH = el.classList.contains('badge') ? 30 : 36;
    if (r.height > maxH) {
      if (wrappedPills.length < 8) {
        wrappedPills.push({ el: describe(el), height: Math.round(r.height), maxH });
      }
    }
  }

  // Gate 4: custom select vertical midpoint alignment
  for (const btn of document.querySelectorAll('.select-btn')) {
    if (!isVisible(btn)) continue;
    const br = btn.getBoundingClientRect();
    const bMid = br.top + br.height / 2;
    const lbl = btn.querySelector('.select-label');
    const chev = btn.querySelector('.select-chev');
    for (const part of [lbl, chev]) {
      if (!part || !isVisible(part)) continue;
      const pr = part.getBoundingClientRect();
      const delta = Math.abs((pr.top + pr.height / 2) - bMid);
      if (delta > 2.0 && misalignedSelects.length < 6) {
        misalignedSelects.push({ el: describe(btn), deltaPx: Number(delta.toFixed(2)) });
      }
    }
  }

  // Phone navigation reserves its rightmost slot for the companion, even above a secondary tab bar.
  const dockOverlap = [];
  const dock = document.querySelector('.bottom-dock');
  const slot = document.querySelector('.companion-perch[data-compact="true"][data-hidden="false"]');
  const pet = slot?.querySelector('.perch-stage, .perch-minimal-btn');
  if (vw < 640 && dock && pet && isVisible(dock) && isVisible(slot) && isVisible(pet)) {
    const bar = dock.getBoundingClientRect();
    const button = pet.getBoundingClientRect();
    const lastRight = Math.max(...Array.from(dock.querySelectorAll('button'), el => el.getBoundingClientRect().right));
    if (button.top < bar.top - 1 || button.bottom > bar.bottom + 1 || button.left < lastRight - 1) {
      dockOverlap.push({ el: describe(pet), top: button.top - bar.top, gap: button.left - lastRight });
    }
  }

  // A fully visible row can still lose its trailing action to a floating
  // companion. Check the actual hit target, including child amounts and icons.
  const floating = document.querySelector('.companion-perch[data-hidden="false"]');
  if (vw >= 640 && floating && isVisible(floating)) {
    const corner = floating.getBoundingClientRect();
    const actions = document.querySelectorAll('.main :is(button, a, input, summary, [role="button"])');
    for (const action of actions) {
      const box = action.getBoundingClientRect();
      if (box.right < corner.left || box.top > corner.bottom || box.bottom < corner.top || !isVisible(action)) continue;
      const points = [[box.right - Math.min(14, box.width / 2), box.top + box.height / 2]];
      for (const part of [action, ...action.querySelectorAll('svg, small, .tnum')]) {
        const rect = part.getBoundingClientRect();
        points.push([rect.left + rect.width / 2, rect.top + rect.height / 2]);
      }
      for (const [x,y] of points) {
        if (x < corner.left || x > corner.right || y < corner.top || y > corner.bottom) continue;
        const hits = document.elementsFromPoint(x, y);
        if (floating.contains(hits[0]) && action.contains(hits.find(hit => !floating.contains(hit)))) {
          dockOverlap.push({ el: describe(action), x: Math.round(x), y: Math.round(y) });
          break;
        }
      }
      if (dockOverlap.length >= 6) break;
    }
  }

  const stayActionLayout = [];
  for (const card of document.querySelectorAll('article.stay')) {
    const removeButton = card.querySelector('button.trip-del-btn');
    if (!removeButton || !isVisible(card)) continue;
    const editButton = removeButton.previousElementSibling;
    const edit = editButton?.getBoundingClientRect();
    const remove = removeButton.getBoundingClientRect();
    const box = card.getBoundingClientRect();
    const style = getComputedStyle(card);
    const right = box.right - parseFloat(style.paddingRight) - parseFloat(style.borderRightWidth);
    const bottom = box.bottom - parseFloat(style.paddingBottom) - parseFloat(style.borderBottomWidth);
    // A translateY during cabinEnter can shift a DOMRect by ~0.00012px.
    // Check layout size too, and keep catching visually scaled-down targets.
    const undersized = (button, rect) => button.offsetWidth < 44 || button.offsetHeight < 44
      || rect.width < 43.999 || rect.height < 43.999;
    if (!edit || undersized(editButton, edit) || undersized(removeButton, remove)
        || Math.abs(remove.right - right) > 2 || Math.abs(remove.bottom - bottom) > 2
        || Math.abs(edit.bottom - remove.bottom) > 2 || remove.left - edit.right < 7) {
      stayActionLayout.push({ item: describe(card), edit: [edit?.width, edit?.height], remove: [remove.width, remove.height] });
    }
  }

  return {
    title: document.title,
    url: location.href,
    viewport: { vw, vh },
    checkedCandidates: candidates.length,
    docOverflowPx,
    viewportClip,
    cardClip,
    crushedText,
    wrappedPills,
    misalignedSelects,
    stayActionLayout,
    dockOverlap,
  };
}"""


def _parse_vp(spec: str) -> tuple[int, int, bool]:
    w_s, h_s = spec.strip().lower().split("x", 1)
    w, h = int(w_s), int(h_s)
    return w, h, w <= 480


def _tcp_open(host: str, port: int, timeout: float = 0.3) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def _pick_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _origin_of(url: str) -> str:
    parsed = urlparse(url)
    return f"{parsed.scheme}://{parsed.netloc}"


def _safe_slug(text: str) -> str:
    return re.sub(r"[^a-zA-Z0-9._-]+", "_", text).strip("_")[:64] or "page"


def _launch_browser(playwright: Any) -> Any:
    try:
        return playwright.chromium.launch(channel="chrome", headless=True)
    except Exception:
        return playwright.chromium.launch(headless=True)


def _start_ephemeral_orbit() -> tuple[str, subprocess.Popen[str], tempfile.TemporaryDirectory[str]]:
    tmpdir = tempfile.TemporaryDirectory(prefix="orbit-vp-gate-")
    port = _pick_free_port()
    env = os.environ.copy()
    env["ORBIT_DEMO"] = "1"
    env["ORBIT_DATA_DIR"] = tmpdir.name
    proc = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "uvicorn",
            "server.app:app",
            "--no-access-log",
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
        ],
        cwd=str(ROOT),
        env=env,
        # Long mixed-language runs can fill an undrained access-log pipe.
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        text=True,
    )
    base_url = f"http://127.0.0.1:{port}"
    deadline = time.monotonic() + 10.0
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            _, stderr = proc.communicate(timeout=2)
            tmpdir.cleanup()
            raise RuntimeError(f"ephemeral uvicorn exited early ({proc.returncode}): {stderr.strip()}")
        try:
            with urllib.request.urlopen(f"{base_url}/api/health", timeout=0.5) as resp:
                if resp.status == 200:
                    return base_url, proc, tmpdir
        except (urllib.error.URLError, TimeoutError, OSError):
            time.sleep(0.15)
    proc.terminate()
    try:
        proc.wait(timeout=3)
    except subprocess.TimeoutExpired:
        proc.kill()
    tmpdir.cleanup()
    raise RuntimeError("ephemeral uvicorn did not become healthy within 10s")


def _stop_ephemeral_orbit(proc: subprocess.Popen[str], tmpdir: tempfile.TemporaryDirectory[str]) -> None:
    try:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=3)
    finally:
        tmpdir.cleanup()


def _audit_plan_on_context(
    context: Any,
    viewports: list[str],
    targets: list[tuple[str, str]],
    *,
    settle_ms: int,
    always_screenshot: bool,
    screenshot_dir: Path,
    allow_unauth_me_401: bool,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    checks: list[dict[str, Any]] = []
    failures: list[dict[str, Any]] = []
    if not viewports or not targets:
        return checks, failures

    page = context.new_page()
    console_errors: list[dict[str, Any]] = []
    http_errors: list[dict[str, Any]] = []
    unauth_me_401_seen = False

    def on_console(msg: Any) -> None:
        if msg.type == "error":
            console_errors.append({"level": "error", "text": msg.text})

    def on_pageerror(err: Any) -> None:
        console_errors.append({"level": "pageerror", "text": str(err)})

    def on_response(resp: Any) -> None:
        nonlocal unauth_me_401_seen
        status = resp.status
        url = resp.url
        if status < 400 or "favicon" in url:
            return
        if allow_unauth_me_401 and status == 401 and urlparse(url).path == "/api/me":
            unauth_me_401_seen = True
            return
        http_errors.append({"url": url, "status": status})

    page.on("console", on_console)
    page.on("pageerror", on_pageerror)
    page.on("response", on_response)

    current_base: str | None = None
    try:
        for vp in viewports:
            w, h, _ = _parse_vp(vp)
            page.set_viewport_size({"width": w, "height": h})

            for label, url in targets:
                console_errors.clear()
                http_errors.clear()
                unauth_me_401_seen = False

                parsed = urlparse(url)
                target_base = f"{parsed.scheme}://{parsed.netloc}{parsed.path}{('?' + parsed.query) if parsed.query else ''}"
                if current_base == target_base and parsed.fragment:
                    page.evaluate("(frag) => { window.location.hash = frag; }", parsed.fragment)
                    page.wait_for_timeout(max(180, settle_ms // 2))
                else:
                    # Never use wait_until="networkidle": Orbit opens persistent SSE (/api/events/stream).
                    page.goto(url, wait_until="load", timeout=15000)
                    current_base = target_base
                    page.wait_for_timeout(settle_ms)

                audit = page.evaluate(GEOMETRIC_AUDIT_JS)

                filtered_console = list(console_errors)
                if allow_unauth_me_401 and unauth_me_401_seen and not http_errors:
                    filtered_console = [
                        e
                        for e in filtered_console
                        if not (
                            e.get("level") == "error"
                            and "status of 401" in str(e.get("text") or "")
                        )
                    ]

                gate_issues: dict[str, Any] = {}
                if audit.get("docOverflowPx", 0) > 2:
                    gate_issues["docOverflowPx"] = audit["docOverflowPx"]
                for k in ("viewportClip", "cardClip", "crushedText", "wrappedPills", "misalignedSelects", "stayActionLayout", "dockOverlap"):
                    if audit.get(k):
                        gate_issues[k] = audit[k]
                if filtered_console:
                    gate_issues["consoleErrors"] = filtered_console[:5]
                if http_errors:
                    gate_issues["httpErrors"] = http_errors[:5]

                passed = not gate_issues
                rec: dict[str, Any] = {
                    "route": label,
                    "url": url,
                    "title": audit.get("title"),
                    "viewport": vp,
                    "measured": f"{audit['viewport']['vw']}x{audit['viewport']['vh']}",
                    "checked_nodes": audit.get("checkedCandidates", 0),
                    "doc_overflow_px": audit.get("docOverflowPx", 0),
                    "ok": passed,
                }
                if gate_issues:
                    rec["issues"] = gate_issues

                if not passed or always_screenshot:
                    screenshot_dir.mkdir(parents=True, exist_ok=True)
                    shot_path = screenshot_dir / f"{_safe_slug(label)}_{vp}.png"
                    page.screenshot(path=str(shot_path), full_page=False)
                    rec["screenshot"] = str(shot_path)

                checks.append(rec)
                if not passed:
                    failures.append(rec)
    finally:
        page.close()

    return checks, failures


def run_gate(
    urls: list[str],
    viewports: list[str],
    *,
    is_orbit_profile: bool = False,
    orbit_cabins: list[str] | None = None,
    demo_login: bool = True,
    settle_ms: int = 450,
    always_screenshot: bool = False,
    screenshot_dir: Path = Path("/tmp/orbit-viewport-gate"),
) -> dict[str, Any]:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as exc:
        return {
            "ok": False,
            "error": "playwright_not_installed",
            "detail": str(exc),
            "hint": "Install playwright into Orbit .venv: uv pip install --python .venv/bin/python playwright",
        }

    desktop_vps = [vp for vp in viewports if not _parse_vp(vp)[2]]
    mobile_vps = [vp for vp in viewports if _parse_vp(vp)[2]]

    checks: list[dict[str, Any]] = []
    failures: list[dict[str, Any]] = []

    with sync_playwright() as p:
        browser = _launch_browser(p)
        try:
            def _run_group(
                group_vps: list[str],
                *,
                is_mobile: bool,
                targets: list[tuple[str, str]],
                authenticate_origin: str | None,
                allow_unauth_me_401: bool,
            ) -> None:
                if not group_vps or not targets:
                    return
                first_w, first_h, _ = _parse_vp(group_vps[0])
                ctx = browser.new_context(
                    viewport={"width": first_w, "height": first_h},
                    device_scale_factor=2 if is_mobile else 1,
                    is_mobile=is_mobile,
                    has_touch=is_mobile,
                )
                try:
                    if authenticate_origin:
                        resp = ctx.request.post(f"{authenticate_origin}/api/auth/demo")
                        if resp.status != 200:
                            rec = {
                                "route": "demo_login",
                                "url": f"{authenticate_origin}/api/auth/demo",
                                "viewport": group_vps[0],
                                "ok": False,
                                "error": f"demo_login_failed_http_{resp.status}",
                            }
                            checks.append(rec)
                            failures.append(rec)
                            return
                    c, f = _audit_plan_on_context(
                        ctx,
                        group_vps,
                        targets,
                        settle_ms=settle_ms,
                        always_screenshot=always_screenshot,
                        screenshot_dir=screenshot_dir,
                        allow_unauth_me_401=allow_unauth_me_401,
                    )
                    checks.extend(c)
                    failures.extend(f)
                finally:
                    ctx.close()

            if is_orbit_profile and orbit_cabins:
                origin = _origin_of(urls[0])
                want_login = "login" in orbit_cabins
                auth_cabins = [c for c in orbit_cabins if c != "login"]

                demo_available = False
                if demo_login and auth_cabins:
                    probe_ctx = browser.new_context()
                    try:
                        h_resp = probe_ctx.request.get(f"{origin}/api/health")
                        if h_resp.status == 200:
                            demo_available = bool(h_resp.json().get("demo"))
                    except Exception:
                        demo_available = False
                    finally:
                        probe_ctx.close()

                if want_login or not demo_available:
                    login_targets = [("login", f"{origin}/")]
                    _run_group(
                        desktop_vps,
                        is_mobile=False,
                        targets=login_targets,
                        authenticate_origin=None,
                        allow_unauth_me_401=True,
                    )
                    _run_group(
                        mobile_vps,
                        is_mobile=True,
                        targets=login_targets,
                        authenticate_origin=None,
                        allow_unauth_me_401=True,
                    )

                if demo_available and auth_cabins:
                    cabin_targets = [(c, f"{origin}/#{c}") for c in auth_cabins]
                    _run_group(
                        desktop_vps,
                        is_mobile=False,
                        targets=cabin_targets,
                        authenticate_origin=origin,
                        allow_unauth_me_401=False,
                    )
                    _run_group(
                        mobile_vps,
                        is_mobile=True,
                        targets=cabin_targets,
                        authenticate_origin=origin,
                        allow_unauth_me_401=False,
                    )
            else:
                generic_targets = [(url, url) for url in urls]
                _run_group(
                    desktop_vps,
                    is_mobile=False,
                    targets=generic_targets,
                    authenticate_origin=None,
                    allow_unauth_me_401=True,
                )
                _run_group(
                    mobile_vps,
                    is_mobile=True,
                    targets=generic_targets,
                    authenticate_origin=None,
                    allow_unauth_me_401=True,
                )
        finally:
            browser.close()

    return {
        "ok": len(failures) == 0,
        "total_checks": len(checks),
        "failed_checks": len(failures),
        "checks": checks,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Orbit deterministic native Playwright multi-viewport UI gate")
    parser.add_argument("--profile", choices=sorted(PROFILES.keys()), default=None)
    parser.add_argument("--url", action="append", default=[], help="Custom URL(s) to check")
    parser.add_argument(
        "--cabins",
        default=",".join(DEFAULT_ORBIT_CABINS),
        help="Comma-separated Orbit cabins when using --profile orbit without --url",
    )
    parser.add_argument("--viewports", default=None, help="Comma-separated WxH list (e.g. 1440x900,390x844)")
    parser.add_argument("--settle-ms", type=int, default=450, help="Post-load settle delay in ms")
    parser.add_argument("--always-screenshot", action="store_true", help="Capture screenshots even when all gates pass")
    parser.add_argument("--screenshot-dir", default="/tmp/orbit-viewport-gate", help="Directory for failure screenshots")
    parser.add_argument("--no-demo-login", action="store_true", help="Skip POST /api/auth/demo authentication")
    parser.add_argument(
        "--ephemeral",
        action="store_true",
        help="Start a temporary isolated ORBIT_DEMO=1 uvicorn server for this gate run",
    )
    args = parser.parse_args()

    profile = args.profile or (None if args.url else "orbit")
    is_orbit_profile = profile == "orbit" and not args.url

    if profile:
        cfg = PROFILES[profile]
        urls = list(args.url) if args.url else list(cfg["urls"])
        viewports = [v.strip() for v in (args.viewports.split(",") if args.viewports else cfg["viewports"]) if v.strip()]
    else:
        urls = list(args.url)
        viewports = [v.strip() for v in (args.viewports or "1440x900,390x844").split(",") if v.strip()]

    ephemeral_proc: subprocess.Popen[str] | None = None
    ephemeral_dir: tempfile.TemporaryDirectory[str] | None = None

    try:
        if args.ephemeral:
            base_url, ephemeral_proc, ephemeral_dir = _start_ephemeral_orbit()
            urls = [f"{base_url}/"]
            is_orbit_profile = not args.url
        elif is_orbit_profile:
            if _tcp_open("127.0.0.1", 8097):
                urls = ["http://127.0.0.1:8097/"]
            elif _tcp_open("127.0.0.1", 8095):
                urls = ["http://127.0.0.1:8095/"]
            else:
                summary = {
                    "ok": False,
                    "error": "server_unreachable",
                    "hint": "Start Orbit preview on :8097/:8095 or pass --ephemeral",
                }
                print(json.dumps(summary, ensure_ascii=False, indent=2))
                return 1

        orbit_cabins = [c.strip() for c in args.cabins.split(",") if c.strip()] if is_orbit_profile else None
        summary = run_gate(
            urls,
            viewports,
            is_orbit_profile=is_orbit_profile,
            orbit_cabins=orbit_cabins,
            demo_login=not args.no_demo_login,
            settle_ms=args.settle_ms,
            always_screenshot=args.always_screenshot,
            screenshot_dir=Path(args.screenshot_dir),
        )
    finally:
        if ephemeral_proc is not None and ephemeral_dir is not None:
            _stop_ephemeral_orbit(ephemeral_proc, ephemeral_dir)

    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0 if summary.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
