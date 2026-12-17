"""Check Orbit's own companion assets and controls in an isolated desktop/mobile browser.

Run after npm run build with .venv/bin/python scripts/verify_companion_gallery.py.
"""
import json
from threading import Thread
from pathlib import Path

from playwright.sync_api import expect, sync_playwright
from ui_viewport_gate import _launch_browser, _start_ephemeral_orbit, _stop_ephemeral_orbit


ROOT = Path(__file__).resolve().parents[1]
COMPANIONS = ROOT / "web/public/companions"
PROFILE = """async paths => {
  const rows = [];
  for (const path of paths) {
    const image = new Image();
    image.src = path;
    await image.decode();
    const w = image.width, h = image.height;
    const canvas = document.createElement('canvas');
    canvas.width = w;
    canvas.height = h;
    const ctx = canvas.getContext('2d');
    ctx.drawImage(image, 0, 0);
    const pixels = ctx.getImageData(0,0,w,h).data;
    let x0=w, y0=h, x1=0, y1=0;
    for (let i=3; i<pixels.length; i+=4) {
      if (pixels[i] <= 70) continue;
      const x=(i>>2)%w, y=Math.floor((i>>2)/w);
      x0=Math.min(x,x0); x1=Math.max(x,x1);
      y0=Math.min(y,y0); y1=Math.max(y,y1);
    }
    rows.push({path,w,h,box:[x0/w,y0/h,x1/w,y1/h].map(v=>Math.round(v*1000)/10)});
  }
  return rows;
}"""


def inventory(page, origin):
    page.goto(origin)
    animals = [entry["id"] for entry in json.loads((COMPANIONS / "manifest.json").read_text())["animals"]]
    paths = []
    for name in animals:
        for variant, shape in (("bust", "medallion"), ("full_sit", "medallion"), ("full_sit", "floating")):
            paths.extend((COMPANIONS / "cutouts" / shape).glob(f"{variant}_cel_{name}.*"))
        paths.extend((COMPANIONS / "motion" / name / "v1").glob("*.webp"))
        paths.extend((COMPANIONS / "motion" / name / "v1").glob("*.png"))
    report = page.evaluate(PROFILE, ["/companions/" + str(path.relative_to(COMPANIONS)) for path in paths])
    assert all(min(row["w"], row["h"]) >= 256 for row in report)
    assert all(0 <= row["box"][0] < row["box"][2] <= 100 for row in report)
    ink = [f"/companions/ink/{animal}/{kind}.webp" for animal in animals for kind in ("body", "portrait")]
    plates = page.evaluate(PROFILE, ink)
    for plate in plates:
        full = plate["path"].endswith("/body.webp")
        assert plate["w"] == plate["h"] == (640 if full else 320), plate
        x0, y0, x1, y1 = plate["box"]
        if full:
            assert abs(x0 + x1 - 100) < 2 and abs(y0 + y1 - 100) < 2, plate
            assert 86 < max(x1 - x0, y1 - y0) < 92, plate
        else:
            assert x1 - x0 > 50 and y1 - y0 > 50, plate
    print(f"decoded {len(plates)} illustrated portraits and full figures", flush=True)
    motions = [d for d in (COMPANIONS / "motion").glob("*/v1") if d.is_dir()]
    assert len(motions) == 6
    for folder in motions:
        clips = {d.stem.rsplit("-", 1)[0] for d in folder.glob("*-256.webm")}
        assert len(clips) == 3, folder
        for clip in clips:
            for size in [256, 512]:
                for ext in ["mov", "webm"]:
                    assert (folder / f"{clip}-{size}.{ext}").stat().st_size > 0
    print(f"decoded {len(report)} posters/portraits, {len(motions)} animals with 3 gestures × 2 sizes × 2 video formats", flush=True)
    return animals, {d.parent.name for d in motions}


BOUNDS = """async (el) => {
  const img=el.querySelector("img");
  await img.decode();
  const parent=el.getBoundingClientRect(), rect=img.getBoundingClientRect();
  const w=img.naturalWidth,h=img.naturalHeight;
  const cn=document.createElement("canvas"); cn.width=w; cn.height=h;
  const ctx=cn.getContext("2d"); ctx.drawImage(img,0,0);
  const bytes=ctx.getImageData(0,0,w,h).data;
  let x0=w, y0=h, x1=0, y1=0;
  for (let i=3; i<bytes.length; i+=4) {
     if(bytes[i]<=70) continue;
     const x=(i>>2)%w,y=Math.floor((i>>2)/w);
     x0=Math.min(x,x0); y0=Math.min(y,y0); x1=Math.max(x,x1); y1=Math.max(y,y1);
  }
  const dx=rect.x+rect.width*(x0+x1)/(2*w)-parent.x-parent.width/2;
  const dy=rect.y+rect.height*(y0+y1)/(2*h)-parent.y-parent.height/2;
  return {dx:Math.abs(dx)/parent.width, dy:Math.abs(dy)/parent.height, size:Math.max((x1-x0)/w*rect.width,(y1-y0)/h*rect.height)/parent.height};
}"""


def check(context, origin, animals, motions, width):
    page = context.new_page()
    page.set_default_timeout(7500)
    errors = []
    page.on("pageerror", lambda err: errors.append(str(err)))
    page.goto(origin)
    page.locator(".login-meet-crew").click()
    cast = page.locator(".login-cast-btn")
    assert cast.count() == 6
    for btn in cast.all():
        thumbnail = btn.locator(".companion-portrait")
        animal = thumbnail.get_attribute("data-animal")
        portrait = thumbnail.evaluate(BOUNDS)
        assert max(portrait["dx"], portrait["dy"]) < .04, (animal, portrait)
        btn.click()
        page.locator(f'.login-crew-pet .mascot-host[data-animal="{animal}"]').wait_for()
    page.locator(".login-crew-close").click()
    login = context.request.post(origin + "/api/auth/demo")
    assert login.ok
    theme = "dark" if width < 640 else "light"
    headers = {"X-Orbit-CSRF": login.json()["csrf"]}
    assert context.request.patch(origin + "/api/me/preferences", headers=headers, data={"theme":theme}).ok
    page.goto(origin + "/#agents")
    page.reload()
    page.wait_for_selector(".seat")
    assert page.locator("html").evaluate("e=>e.classList.contains('dark')") == (theme == "dark")
    stage = page.locator(".perch-stage")
    active = stage.get_attribute("data-animal")
    seat = page.locator(".seat").filter(has=page.locator(f'header .mascot-host[data-animal="{active}"]')).first
    seat_index = seat.evaluate("s=>[...document.querySelectorAll('.seat')].indexOf(s)")
    seat = page.locator(".seat").nth(seat_index)
    seat.locator(".seat-toggle").click()
    assert page.locator(".animal").count() == len(animals)
    portraits = {}
    bodies = {}
    floating = {}
    for animal in animals:
        button = seat.locator(f'.animal:has(.companion-portrait[data-animal="{animal}"])')
        button.scroll_into_view_if_needed()
        portraits[animal] = button.locator(".companion-portrait").evaluate(BOUNDS)
        if button.get_attribute("aria-selected") != "true":
            button.click()
        seat.locator(f'header .mascot-host[data-animal="{animal}"]').wait_for()
        bodies[animal] = seat.locator("header .mascot-host").evaluate(BOUNDS)
        shape = page.locator(f'.perch-stage[data-animal="{animal}"]')
        shape.wait_for()
        if animal in motions:
            floating[animal] = shape.locator(".mascot-host").evaluate(BOUNDS)
            if width > 800:
                shape.locator("video[data-current]").first.wait_for()
        else:
            shape.locator("dh-companion").wait_for()
            page.wait_for_function("""() => {
              const root = document.querySelector('.perch-stage dh-companion')?.shadowRoot;
              const image = root?.querySelector('img'), canvas = root?.querySelector('canvas');
              return image?.naturalWidth || (canvas && !canvas.hidden && canvas.width > 0);
            }""")
        box = shape.bounding_box()
        assert box["x"] >= 0 and box["x"] + box["width"] <= width + .5, (animal, box)
        if width < 640:
            edge = page.locator(".bottom-dock").evaluate("el=>Math.max(...[...el.children].map(b=>b.getBoundingClientRect().right))")
            assert edge <= box["x"]+.5, (animal, edge, box)
    for kind, readings in [("portrait", portraits), ("full body", bodies), ("floating poster", floating)]:
        worst = max(max(v["dx"], v["dy"]) for v in readings.values())
        print(width, kind, len(readings), "max center deviation", round(100*worst, 2), "%", flush=True)
        for animal, reading in readings.items():
            assert max(reading["dx"], reading["dy"]) < .04 and .695 < reading["size"] < .98, (animal, reading)
    # On network loss the still must replace the video. A failed poster
    # falls back to the same animal and unavailable art to a neutral paw.
    page.route("**/companions/motion/devon/**", lambda route: route.abort())
    page.reload()
    page.wait_for_selector(".seat")
    seat.locator(".seat-toggle").click()
    seat.locator('.animal:has(.companion-portrait[data-animal="devon"])').click()
    page.wait_for_selector('.perch-stage[data-animal="devon"] img[data-fallback="true"]')
    assert seat.locator('.companion-portrait[data-animal="devon"] img').evaluate("async el=>{await el.decode();return el.src.includes('bust_cel_devon')}")
    page.route("**/*bust_cel_devon.webp", lambda route: route.abort())
    page.reload()
    page.wait_for_selector('.perch-stage[data-animal="devon"]')
    stage.click()
    portrait = page.locator('.conversation-choice .companion-portrait[data-animal="devon"]')
    portrait.locator(".companion-unavailable").wait_for()
    page.locator(".conversation-choice").click()
    expect(page.locator("#conversation-picker .companion-portrait")).to_have_count(0)
    page.unroute("**/*bust_cel_devon.webp")
    page.evaluate("window.dispatchEvent(new Event('online'))")
    portrait.locator("img").evaluate("el=>el.decode()")
    assert not errors, errors
    print(f"{width}: login crew, settings, floating figures, chat OK", flush=True)


MOTION = """async (canvas, name) => {
  const sample = document.createElement("canvas");
  sample.width = sample.height = 96;
  const ctx = sample.getContext("2d", {willReadFrequently: true});
  const snapshot = () => {
    ctx.clearRect(0, 0, 96, 96);
    ctx.drawImage(canvas, 0, 0, 96, 96);
    return ctx.getImageData(0, 0, 96, 96).data;
  };
  const first = snapshot();
  const checkFeet = name === 'westie' || name === 'polarbear';
  const checkEars = name === 'devon';
  // Native-pixel crops across the moving seams. In these areas both the
  // drawing and the background should stay connected to the crop edge.
  // Avoid intentional gaps between legs and the ink marks beside a paw.
  const seam = {
    westie: [328, 292, 100, 80], snowleopard: [250, 220, 260, 140],
    polarbear: [175, 214, 137, 164],
    siamese: [55, 85, 210, 160], cheetahcub: [390, 146, 110, 100],
    schnauzer: [370, 224, 150, 120], ragdoll: [25, 340, 154, 122],
    tiger: [110, 226, 146, 160], bengal: [32, 14, 340, 280],
  }[name];
  const checkSeam = (x, y, w, h) => {
    const pixels = canvas.getContext("2d").getImageData(x, y, w, h).data;
    const seen = new Uint8Array(w * h);
    const solid = i => pixels[4 * i + 3] > 100;
    for (let i = 0; i < seen.length; ++i) {
      if (seen[i]) continue;
      const ink = solid(i), stack = [i];
      let edge = false, size = 0;
      seen[i] = 1;
      while (stack.length) {
        const j = stack.pop();
        ++size;
        edge ||= j < w || j >= w * (h - 1) || j % w === 0 || j % w === w - 1;
        for (const k of [j - 1, j + 1, j - w, j + w]) {
          if (k < 0 || k >= seen.length || seen[k] || solid(k) !== ink) continue;
          if (Math.abs(j % w - k % w) > 1) continue;
          seen[k] = 1;
          stack.push(k);
        }
      }
      if (!edge && size > 12) {
        throw new Error(name + (ink ? " detached fur" : " gap in fur") + " at " + [x + i % w, y + Math.floor(i / w)]);
      }
    }
  };
  let moved = false, snow = false;
  // Compare the full-resolution paws. A second read of the main canvas
  // can change the browser's sampling filter on a 96px thumbnail.
  const readPaws = () => canvas.getContext("2d").getImageData(0, 532, 640, 108).data;
  const paws = checkFeet && readPaws();
  const start = performance.now();
  // Include Devon's second ear flick and the Bengal's return swing near
  // the ear, both about three seconds into the cycle at normal speed.
  const end = start + (checkEars || name === "bengal" ? 4300 : 1800);
  while (performance.now() < end) {
    await new Promise(resolve => setTimeout(resolve, 65));
    if (canvas.hidden) continue;
    const frame = snapshot();
    if (name === 'polarbear' && !snow) {
      // Blue ice above the white paw, sampled after scaling to perch size.
      snow = frame.some((v, i) => i % 4 === 0 && frame[i + 3] > 80 && frame[i + 2] - v > 50);
    }
    if (seam) checkSeam(...seam);
    if (checkFeet && readPaws().some((v, i) => v !== paws[i])) {
      throw new Error(name + " grounded paws moved");
    }
    if (checkEars) {
      // Inspect at native resolution so a one-pixel slit cannot disappear
      // when the motion sample is downscaled to thumbnail size.
      const layer = canvas.getContext("2d");
      for (const x of [99, 368]) {
        const fur = layer.getImageData(x, 193, 60, 61).data;
        if (fur.some((value, i) => i % 4 === 3 && value < 95)) {
          throw new Error("Devon ear separated from the head");
        }
      }
    }
    moved ||= frame.some((v, i) => Math.abs(v - first[i]) > 18);
    if (moved && !checkEars && !seam) return true;
  }
  if (name === 'polarbear' && !snow) throw new Error("Missing snowflake");
  return moved;
}"""


def check_illustrations(context, origin, animals, width):
    page = context.new_page()
    page.set_default_timeout(7500)
    errors, updates = [], []
    page.on("pageerror", lambda err: errors.append(str(err)))
    page.on("request", lambda r: updates.append(r.url) if r.method == "PATCH" and "/api/agents/" in r.url else None)
    page.goto(origin)
    page.locator(".login-meet-crew").click()
    expect(page.locator(".login-cast-btn .companion-portrait[data-edition=story]")).to_have_count(6)
    page.locator(".login-crew-pet .story-avatar img").first.evaluate("el => el.decode()")
    page.locator(".login-crew-close").click()
    page.locator(".login-demo-btn").click()
    page.locator(".perch-stage .story-avatar").wait_for()
    page.goto(origin + "/#agents")
    page.wait_for_selector(".seat")
    stage = page.locator(".perch-stage")
    initial = stage.get_attribute("data-animal")
    seat = page.locator(".seat").filter(has=page.locator(f'header [data-animal="{initial}"]')).first
    seat = page.locator(".seat").nth(seat.evaluate("s=>[...document.querySelectorAll('.seat')].indexOf(s)"))
    seat.locator(".seat-portrait").click()
    picker = page.locator(".illustrated-picker")
    expect(picker.locator(".animal")).to_have_count(len(animals))
    canvas = picker.locator(".companion-closeup canvas")
    if width < 640:
        expect(canvas).to_have_count(1)
        page.wait_for_timeout(450)
        expect(canvas).to_be_hidden()
        page.emulate_media(reduced_motion="no-preference")
        expect(canvas).to_be_visible()
    for name in animals:
        button = picker.locator(f'.animal:has([data-animal="{name}"])')
        button.click()
        expect(button).to_have_attribute("aria-pressed", "true")
        img = picker.locator(".companion-closeup img")
        src = img.evaluate("async el => {await el.decode();return el.src}")
        assert src.endswith(f"/ink/{name}/body.webp"), src
        expect(canvas).to_be_visible()
        assert canvas.evaluate(MOTION, name), f"{name} has no frame changes"
        rect = img.bounding_box()
        assert 0 <= rect["x"] and rect["x"] + rect["width"] <= width + .5, rect
        assert abs(rect["height"] - rect["width"]) < 1, rect
    picker.locator(".illustrated-actions button").first.click()
    expect(stage).to_have_attribute("data-animal", initial)
    assert not updates
    seat.locator(".seat-toggle").click()
    other = "polarbear" if initial != "polarbear" else "westie"
    picker.locator(f'.animal:has([data-animal="{other}"])').click()
    picker.locator(".illustrated-actions button").last.click()
    expect(stage).to_have_attribute("data-animal", other)
    expect(picker).to_have_count(0)
    assert len(updates) == 1
    expect(page.locator(".seats .seat")).to_have_count(1)
    expect(seat).to_have_attribute("data-assistant", "navi")
    page.goto(origin + "/#schedule")
    expect(seat).to_have_count(0)
    expect(stage).to_have_attribute("data-animal", other)
    page.goto(origin + "/#agents")
    expect(seat).to_be_visible()
    page.reload()
    expect(stage).to_have_attribute("data-animal", other)
    page.emulate_media(reduced_motion="reduce")
    expect(stage.locator("canvas")).to_be_hidden()
    expect(stage.locator("img")).to_be_visible()
    page.emulate_media(reduced_motion="no-preference")
    expect(stage.locator("canvas")).to_be_visible()
    page.locator(".companion-edition .seg button").last.click()
    expect(stage).to_have_attribute("data-edition", "classic")
    page.reload()
    expect(stage).to_have_attribute("data-edition", "classic")
    page.locator(".companion-edition .seg button").first.click()
    expect(stage).to_have_attribute("data-edition", "story")
    assert len(updates) == 1
    page.route(f"**/ink/{other}/body.webp", lambda route: route.abort())
    page.reload()
    stage.locator('img[data-fallback="true"]').wait_for()
    expect(stage.locator("canvas")).to_be_hidden()
    assert stage.locator("img").evaluate("el=>el.src").endswith(f"/ink/{other}/portrait.webp")
    page.route(f"**/ink/{other}/portrait.webp", lambda route: route.abort())
    page.reload()
    stage.locator(".companion-unavailable").wait_for()
    page.unroute(f"**/ink/{other}/body.webp")
    page.unroute(f"**/ink/{other}/portrait.webp")
    page.evaluate("window.dispatchEvent(new Event('online'))")
    expect(stage.locator("canvas")).to_be_visible()
    assert not errors, errors
    print(f"{width}: preview all {len(animals)}, dismiss, apply once, reload, switch editions and fallback OK", flush=True)


def main():
    with sync_playwright() as playwright:
        browser = _launch_browser(playwright)
        origin, proc, tmp = _start_ephemeral_orbit()
        try:
            for stream in (proc.stdout, proc.stderr):
                if stream is not None:
                    Thread(target=stream.read, daemon=True).start()
            page = browser.new_page()
            animals, motions = inventory(page, origin)
            page.close()
            for width, height in [(1440,900), (390,844)]:
                context = browser.new_context(viewport={"width":width,"height":height},
                                              reduced_motion="reduce" if width < 640 else "no-preference",
                                              service_workers="block")
                if width < 640:
                    context.add_init_script("localStorage.setItem('orbit.theme','dark')")
                check_illustrations(context, origin, animals, width)
                context.close()
                context = browser.new_context(viewport={"width":width,"height":height},
                                              reduced_motion="reduce" if width < 640 else "no-preference",
                                              service_workers="block")
                context.add_init_script("localStorage.setItem('orbit.companionEdition','classic')")
                if width < 640:
                    context.add_init_script("localStorage.setItem('orbit.theme','dark')")
                check(context, origin, animals, motions, width)
                context.close()
        finally:
            browser.close()
            _stop_ephemeral_orbit(proc, tmp)


if __name__ == "__main__":
    main()
