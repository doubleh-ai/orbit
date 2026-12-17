"""Verify Orbit's Center icons and login palettes in an isolated Chrome demo.

Build first, then run this script. ORBIT_ACCEPTANCE_DIST selects a built client.
Set ORBIT_ACCEPTANCE_DIR for actual browser screenshots and a JSON report.
"""
from contextlib import closing
import json
import os
from pathlib import Path
import tempfile

from playwright.sync_api import expect, sync_playwright

from verify_account_session import sign_out
from verify_workspace_sync import ROOT, server


SIZES = ((1440, 900), (1120, 860), (430, 860), (390, 844))
COLORS = {
    "companion": {"light": "#faf8f3", "dark": "#131917"},
    "minimal": {"light": "#fafafa", "dark": "#101114"},
    "stone": {"light": "#faf8f5", "dark": "#131312"},
}

# Read what Chrome actually received, including the manifest served for this
# device. Decode each resource and sample pixels so a renamed duplicate or an
# empty but valid file cannot pass on its URL and dimensions alone.
INSPECT = """async shell => {
  const one = selector => {
    const els = document.querySelectorAll(selector);
    if (els.length !== 1) throw Error(selector + ': ' + els.length);
    return els[0];
  };
  const path = url => {
    const resource = new URL(url, location.href);
    if (resource.origin !== location.origin) throw Error('Non-local icon');
    return resource.pathname;
  };
  const manifestURL = one('link[rel="manifest"]').href;
  const response = await fetch(manifestURL, {credentials:'include', cache:'no-store'});
  if (!response.ok) throw Error('Manifest: ' + response.status);
  const manifest = await response.json();
  const marks = [...document.querySelectorAll(shell ? '#orbit-launch img' : '.orbit-mark')];
  const svg = one('link[rel="icon"][type="image/svg+xml"][sizes="any"]').href;
  const png = one('link[rel="icon"][type="image/png"][sizes="32x32"]').href;
  const apple = one('link[rel="apple-touch-icon"]').href;
  const icons = manifest.icons;
  const shortcuts = manifest.shortcuts.map(s => s.icons.map(i => path(i.src)));
  const images = {};
  for (const el of marks) await el.decode();
  const sources = [svg, apple, png, ...marks.map(el => el.currentSrc), ...icons.map(i => i.src),
                   ...manifest.shortcuts.flatMap(s => s.icons.map(i => i.src))];
  for (const url of new Set(sources.map(src => new URL(src, location.href).href))) {
    if (new URL(url).searchParams.get('v') !== 'center') throw Error('Stale artwork: ' + url);
    const img = new Image();
    img.src = url;
    await img.decode();
    const canvas = document.createElement('canvas');
    canvas.width = canvas.height = 32;
    const ctx = canvas.getContext('2d');
    ctx.drawImage(img,0,0,32,32);
    const pixels = ctx.getImageData(0,0,32,32).data;
    const colors = new Set(new Uint32Array(pixels.buffer));
    if (colors.size < 8) throw Error('Empty icon: ' + url);
    const digest = new Uint8Array(await crypto.subtle.digest('SHA-256',pixels));
    images[path(url)] = {size:[img.naturalWidth,img.naturalHeight],
      hash:[...digest.slice(0,8)].map(n => n.toString(16).padStart(2,'0')).join('')};
  }
  const clipped = [];
  for (const el of document.querySelectorAll('.login-topbar-brand,.login-topbar-word,.login-skin-btn,.rail-word,.page-title,h1')) {
    const r = el.getBoundingClientRect();
    if (!r.width || !r.height || getComputedStyle(el).visibility === 'hidden') continue;
    if (r.left < -1 || r.right > innerWidth + 1 || el.scrollWidth > el.clientWidth + 1 ||
        el.scrollHeight > el.clientHeight + 1) clipped.push(el.className || el.tagName);
  }
  const login = document.querySelector('.login-shell[data-skin="minimal"]');
  const palette = {};
  if (login) {
    const tokens = getComputedStyle(login);
    const color = document.createElement('canvas').getContext('2d');
    for (const [selector, token] of [
        ['.login-shell','--bg'], ['.login-stage-card','--surface'], ['.login-submit','--cta-bg']]) {
      const style = getComputedStyle(one(selector));
      color.fillStyle = style.backgroundColor;
      const actual = color.fillStyle;
      color.fillStyle = tokens.getPropertyValue(token).trim();
      palette[selector] = {actual, expected:color.fillStyle, image:style.backgroundImage};
    }
  }
  return {marks:marks.map(el => path(el.currentSrc)), svg:path(svg), png:path(png), apple:path(apple), palette,
    markThemes:marks.map(el => getComputedStyle(el).colorScheme),
    manifest:path(manifestURL), requestedTheme:new URL(manifestURL).searchParams.get('bg'),
    icons:icons.map(i=>[path(i.src),i.sizes,i.purpose]), shortcuts, images, clipped,
    theme:one('meta[name="theme-color"]').content, manifestTheme:manifest.theme_color,
    background:manifest.background_color};
}"""


def inspect(page, skin, theme, name, *, shell=False, stone=False):
    html = page.locator("html")
    expect(html).to_have_attribute("data-skin", skin)
    expect(page.locator("html.dark")).to_have_count(int(theme == "dark"))
    if stone:
        expect(html).to_have_attribute("data-minimal-tone", "stone")
    page.evaluate("() => document.fonts.ready.then(() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r))))")
    data = page.evaluate(INSPECT, shell)
    svg = "/favicon.svg" if skin == "companion" else "/icons/dusk.svg"
    prefix = "/icons/" if skin == "companion" else "/icons/dusk-"
    favicon, apple = prefix + "icon-32.png", prefix + "apple-touch-icon.png"
    png = prefix + "icon-192.png"
    plain, mask = prefix + "icon-512.png", prefix + "icon-maskable-512.png"
    assert set(data["marks"]) == {svg} and data["svg"] == svg, (name, data)
    assert data["png"] == favicon and data["apple"] == apple, (name, data)
    assert sorted(data["icons"]) == sorted([
        [png, "192x192", "any"], [plain, "512x512", "any"], [mask, "512x512", "maskable"]
    ]), (name, data)
    assert len(data["shortcuts"]) >= 3 and all(s == [png] for s in data["shortcuts"]), (name, data)
    for url, size in ((favicon, 32), (png, 192), (apple, 180), (plain, 512), (mask, 512)):
        assert data["images"][url]["size"] == [size, size], (name, url, data)
    expected = COLORS["stone" if stone else skin][theme]
    assert set(data["markThemes"]) == {theme}, (name, data)
    assert data["manifest"] == "/manifest.webmanifest" and data["requestedTheme"] == expected[1:], (name, data)
    assert data["theme"] == data["manifestTheme"] == data["background"] == expected, (name, data)
    for selector, color in data["palette"].items():
        assert color["actual"] == color["expected"] and color["image"] == "none", (name, selector, color)
    assert not data["clipped"], (name, data["clipped"])
    width = page.viewport_size["width"]
    if not shell:
        title = page.locator(".login-card-titles h1,.topbar .page-title h1")
        box = title.bounding_box()
        assert box and box["x"] >= 0 and box["x"] + box["width"] <= width + 1, (name, box)
    label = f"{width}-{name}-{skin}-{theme}"
    print("PASS", label, flush=True)
    if folder := os.getenv("ORBIT_ACCEPTANCE_DIR"):
        directory = Path(folder)
        directory.mkdir(exist_ok=True, parents=True)
        page.screenshot(path=directory / f"{label}.png", animations="disabled")
    return {"step": label, **data}


def exercise(browser, origin, width, height, locale):
    mobile = width < 500
    options = dict(viewport={"width": width, "height": height}, is_mobile=mobile, has_touch=mobile,
                   service_workers="block", reduced_motion="reduce", locale=locale)
    records, errors = [], []
    with closing(browser.new_context(**options)) as ctx, closing(browser.new_context(**options)) as peer:
        for context in (ctx, peer):
            context.set_default_timeout(8000)
            context.route("**/*", lambda r: r.continue_() if r.request.url.startswith(origin + "/") else r.abort())
        page, other = ctx.new_page(), peer.new_page()
        for tab in (page, other):
            tab.on("pageerror", lambda error: errors.append(str(error)))

        def press(control):
            control.tap() if mobile else control.click()

        def check(name, skin, theme, tab=page, **options):
            records.append(inspect(tab, skin, theme, name, **options))

        def refresh(name, skin, theme, ready, **options):
            # Inspect the static launch screen before the React entry can
            # replace it. Do not change the app, its storage or its cookies.
            entry = page.locator('script[type="module"][src]').first.evaluate("el => el.src")
            held = []
            page.route(entry, lambda route: held.append(route), times=1)
            with page.expect_request(entry):
                page.reload(wait_until="commit")
            try:
                expect(page.locator("#orbit-launch img")).to_be_visible()
                check(name + "-boot", skin, theme, shell=True, **options)
            finally:
                held.pop().continue_()
            expect(page.locator(ready)).to_be_visible()
            check(name, skin, theme, **options)

        def change(key, value):
            if mobile:
                press(page.locator(".topbar-more-btn"))
            selector = f'.topbar-more-item[data-action="{key}"]' if mobile else (
                ".topbar .skin-btn" if key == "skin" else ".icon-btn.topbar-desk-ctl")
            with page.expect_response(origin + "/api/me/preferences") as result:
                press(page.locator(selector))
            assert result.value.ok and result.value.json()["user"][key] == value
            expect(page.locator(".toast")).to_have_count(0)

        def choose(zh, en):
            press(page.get_by_role("tab", name=zh if locale == "zh-CN" else en, exact=True))

        def settings():
            page.goto(origin + "/#agents")
            press(page.locator(".agent-section-list .seg button").nth(1))
            expect(page.locator(".settings-zones")).to_be_visible()

        # A second real session on the same temporary demo account.
        auth = peer.request.post(origin + "/api/auth/demo")
        assert auth.ok
        init = peer.request.patch(origin + "/api/me/preferences", headers={"X-Orbit-CSRF": auth.json()["csrf"]},
                                  data={"locale": locale[:2], "skin": "companion", "theme": "light"})
        assert init.ok
        page.goto(origin + "/#triage")
        expect(page.locator(".login-demo-btn")).to_be_visible()
        check("login", "companion", "light")
        press(page.locator(".login-skin-btn"))
        check("login", "minimal", "light")
        press(page.locator(".login-pill-seg").last.locator("button").last)
        refresh("login-reload", "minimal", "dark", ".login-demo-btn")
        press(page.locator(".login-skin-btn"))
        check("login", "companion", "dark")
        press(page.locator(".login-skin-btn"))
        press(page.locator(".login-demo-btn"))
        expect(page.locator(".today-page")).to_be_visible()
        check("today", "companion", "light")
        change("skin", "minimal")
        check("today", "minimal", "light")
        change("theme", "dark")
        refresh("today-reload", "minimal", "dark", ".today-page")
        other.goto(origin + "/#triage")
        expect(other.locator(".today-page")).to_be_visible()
        check("peer", "minimal", "dark", other)
        change("skin", "companion")
        check("today", "companion", "dark")
        expect(other.locator("html")).to_have_attribute("data-skin", "companion", timeout=12000)
        check("peer", "companion", "dark", other)
        settings()
        # The second tab shares the device but the peer above does not.
        # A page reload would hide a missing storage notification.
        with closing(ctx.new_page()) as sibling:
            sibling.on("pageerror", lambda error: errors.append(str(error)))
            sibling.goto(origin + "/#triage")
            expect(sibling.locator(".today-page")).to_be_visible()
            check("same-device", "companion", "dark", sibling)
            started = sibling.evaluate("performance.timeOrigin")
            choose("仅固定当前设备", "Pin on this device")
            choose("简约办公", "Minimal Office")
            check("same-device", "minimal", "dark", sibling)
            assert sibling.evaluate("performance.timeOrigin") == started
        choose("温润纸感", "Warm Stone")
        refresh("pin", "minimal", "dark", ".agent-section-list", stone=True)
        state = peer.request.get(origin + "/api/state").json()["user"]
        assert (state["skin"], state["minimal_tone"]) == ("companion", "graphite")
        other.reload()
        expect(other.locator(".today-page")).to_be_visible()
        check("peer-after-pin", "companion", "dark", other)
        sign_out(page)
        expect(page.locator(".login-demo-btn")).to_be_visible()
        check("login-stone", "minimal", "dark", stone=True)
        press(page.locator(".login-pill-seg").last.locator("button").first)
        check("login-stone", "minimal", "light", stone=True)
        press(page.locator(".login-demo-btn"))
        expect(page.locator(".app")).to_be_visible()
        check("reenter-stone", "minimal", "dark", stone=True)
        settings()
        choose("跟随账号多端同步", "Sync across all devices")
        refresh("follow", "companion", "dark", ".agent-section-list")
        assert not errors, errors
        jade, dusk = records[:2]
        jade_hashes = {img["hash"] for img in jade["images"].values()}
        dusk_hashes = {img["hash"] for img in dusk["images"].values()}
        assert jade_hashes.isdisjoint(dusk_hashes), "Repeated artwork between skins"
    return records


if __name__ == "__main__":
    dist = Path(os.getenv("ORBIT_ACCEPTANCE_DIST", ROOT / "web/dist"))
    report = []
    with sync_playwright() as pw, closing(pw.chromium.launch(channel="chrome", headless=True,
            args=["--disable-background-networking", "--disable-notifications"])) as browser:
        for w, h in SIZES:
            with tempfile.TemporaryDirectory() as tmp, server(dist, Path(tmp)) as base:
                report.extend(exercise(browser, base, w, h, "zh-CN" if w in (1440, 390) else "en-US"))
    if output := os.getenv("ORBIT_ACCEPTANCE_DIR"):
        (Path(output) / "center.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print("PASS", len(report), "checks")
