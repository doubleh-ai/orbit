"""Time cold browser interactions using isolated Orbit demo data and installed Chrome.

.venv/bin/python scripts/verify_startup_journey.py --dist web/dist --runs 3
The slow profile is 120 ms latency and 6/2 Mbit/s, without CPU throttling.
Each navigation gets a separate context. Actions after Today reuse its tab.
Times are from navigation or pointer down to an enabled control's first
successful center hit-test. Byte counts cover requests completed in the
same window. journey_bytes also includes responses between interactions.
Use --allow-covered for old builds where the fading launcher blocked input.
"""

import argparse
from contextlib import closing
import json
from pathlib import Path
from statistics import median
import tempfile
from unittest.mock import patch
from urllib.parse import urlsplit

from playwright.sync_api import expect, sync_playwright
import verify_workspace_sync as local


# Hit-test from the first animation frame, independent of Python's polling.
# For transitions use the real pointer down, including the mobile tap.
PROBE = """
() => {
  const at = window.at = {};
  window.coveredFrames = 0;
  const targets = {
    login: '.login-form input[name=username]',
    today: '.today-heading-actions button',
    launcher: '.perch-stage',
    navi: '.copilot-shell[data-state=open] .dock-composer textarea',
    work: '.work-view .work-toolbar button',
    back: '.today-heading-actions button',
    reopened: '.copilot-shell[data-state=open] .dock-composer textarea'
  };
  const usable = node => {
    if (node.matches(':disabled,[readonly]')) return false;
    const b = node.getBoundingClientRect();
    if (!b.width || !b.height) return false;
    const hit = document.elementFromPoint(b.left+b.width/2,b.top+b.height/2);
    if (node.matches("textarea") && hit?.closest('.companion-perch[data-hidden=true]')) {
      window.coveredFrames++;
    }
    return node.contains(hit);
  };
  window.observe = name => {
    const tick = () => {
      if ([...document.querySelectorAll(targets[name])].some(usable)) at[name] = performance.now();
      else requestAnimationFrame(tick);
    };
    requestAnimationFrame(tick);
  };
  if (location.hash === '#triage') { observe('today'); observe('launcher'); }
  else observe('login');
  document.addEventListener('input', e => {
    if (e.target.matches('.dock-composer textarea') && !at.input) at.input = performance.now();
  }, true);
  document.addEventListener('pointerdown', e => {
    const btn = e.target.closest('button');
    const name = btn?.matches('.perch-stage') ? (at.navi ? 'reopened' : 'navi')
      : btn?.dataset.cabin === 'work' ? 'work' : btn?.dataset.cabin === 'triage' ? 'back' : '';
    if (name) { at[name + 'Start'] = performance.now(); observe(name); }
  }, true);
}
"""


def measure(browser, origin, width, slow, signed_in):
    mobile = width == 390
    with closing(browser.new_context(viewport={"width": width, "height": 844 if mobile else 900},
                 is_mobile=mobile, has_touch=mobile, service_workers="block")) as ctx:
        if signed_in:
            assert ctx.request.post(origin + "/api/auth/demo").ok
        ctx.route("**/*", lambda r: r.continue_() if r.request.url.startswith(origin + "/") else r.abort())
        page = ctx.new_page()
        page.set_default_timeout(20000)
        errors = []
        page.on("pageerror", lambda err: errors.append(str(err)))
        cdp = ctx.new_cdp_session(page)
        cdp.send("Network.enable")
        cdp.send("Network.setCacheDisabled", {"cacheDisabled": True})
        if slow:
            cdp.send("Network.emulateNetworkConditions", {
                "offline": False, "latency": 120, "downloadThroughput": 750000, "uploadThroughput": 250000,
            })
        page.add_init_script(f"({PROBE})()")
        page.goto(origin + ("/#triage" if signed_in else "/"), wait_until="commit")

        def ready(stage):
            page.wait_for_function("name => !!window.at?.[name]", arg=stage)

        def activate(selector):
            item = page.locator(selector + ":visible").first
            item.tap() if mobile else item.click()

        if signed_in:
            ready("today")
            ready("launcher")
            activate(".perch-stage")
            ready("navi")
            editor = page.locator(".dock-composer textarea")
            draft = "预留半小时整理本周计划"
            editor.fill(draft)
            expect(editor).to_have_value(draft)
            activate(".dock-close-btn")
            activate('[data-cabin="work"]')
            ready("work")
            expect(page.locator(".work-view")).to_be_visible()
            activate('[data-cabin="triage"]')
            ready("back")
            activate(".perch-stage")
            ready("reopened")
            expect(editor).to_have_value(draft)
        else:
            ready("login")
            field = page.locator(".login-form input[name=username]")
            field.fill("localjourney")
            expect(field).to_have_value("localjourney")
        page.wait_for_function("() => performance.getEntriesByName('first-contentful-paint').length > 0")
        assert not errors, errors
        at, paints, resources = page.evaluate("""() => [
          window.at, performance.getEntriesByType('paint'),
          [...performance.getEntriesByType('navigation'), ...performance.getEntriesByType('resource')]
            .map(e => [e.name, e.startTime, e.responseEnd, e.transferSize, e.encodedBodySize, e.decodedBodySize])
        ]""")
        first = "today" if signed_in else "login"
        metrics = {name + "_ms": round(value - at.get(name + "Start", 0), 1)
                   for name, value in at.items() if not name.endswith("Start")}
        if signed_in:
            # The first input includes the automation round trip. Keep it
            # separate from the in-browser timestamp for a usable composer.
            metrics["input_ms"] = round(at["input"] - at["naviStart"], 1)
            metrics["covered_frames"] = page.evaluate("window.coveredFrames")
        for paint in paints:
            if paint["name"] == "first-contentful-paint":
                metrics["fcp_ms"] = round(paint["startTime"], 1)
        # Count completed requests only, including the document. Keep both
        # encoded and decoded body sizes to distinguish gzip from code splitting.
        stages = [first] + (["navi", "work", "back", "reopened"] if signed_in else [])
        for stage in stages:
            group = [r for r in resources if at.get(stage + "Start", 0) <= r[2] <= at[stage]]
            metrics[stage + "_requests"] = len(group)
            metrics[stage + "_bytes"] = sum(r[3] for r in group)
            for extension in ("js", "css"):
                sub = [r for r in group if urlsplit(r[0]).path.endswith("." + extension)]
                metrics[stage + "_" + extension] = sum(r[4] for r in sub)
                metrics[stage + "_" + extension + "_raw"] = sum(r[5] for r in sub)
        # Includes responses completed between interactions (e.g., hover preloads).
        metrics["journey_bytes"] = sum(r[3] for r in resources if r[2] <= at[stages[-1]])
        return metrics


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--dist", type=Path, default=local.ROOT / "web/dist")
    p.add_argument("--server-root", type=Path, default=local.ROOT)
    p.add_argument("--runs", type=int, default=3)
    p.add_argument("--output", type=Path)
    p.add_argument("--allow-covered", action="store_true", help="Record blocked input on old builds without failing")
    args = p.parse_args()
    assert args.runs > 0 and (args.dist / "index.html").is_file()
    report = {}
    with tempfile.TemporaryDirectory() as tmp, patch.object(local, "ROOT", args.server_root.resolve()), \
            local.server(args.dist, Path(tmp)) as origin, sync_playwright() as pw, \
            closing(pw.chromium.launch(channel="chrome", headless=True)) as browser:
        for slow in (False, True):
            for width in (1440, 390):
                for signed_in in (False, True):
                    key = f"{width}-{'slow' if slow else 'local'}-{'today' if signed_in else 'login'}"
                    samples = [measure(browser, origin, width, slow, signed_in) for _ in range(args.runs)]
                    summary = {k: round(median(s[k] for s in samples), 1) for k in samples[0]}
                    report[key] = {"median": summary, "samples": samples}
                    print(key, {k: v for k, v in summary.items() if k.endswith(("_ms", "_bytes", "_frames"))}, flush=True)
                    if args.output:
                        args.output.write_text(json.dumps(report, indent=2) + "\n")
    if not args.allow_covered:
        for key, series in report.items():
            assert all(not s.get("covered_frames") for s in series["samples"]), f"{key}: fading launcher blocked Navi"


if __name__ == "__main__":
    main()
