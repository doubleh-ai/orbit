"""Exercise photo cancel hit targets through the thirteenth saved receipt in real, isolated Chrome."""
from contextlib import closing
import json
import os
from pathlib import Path
import re
import tempfile
from urllib.parse import unquote

from playwright.sync_api import expect, sync_playwright

from verify_history_sync import register
from verify_workspace_sync import ROOT, server


def exercise(ctx, origin, width, lang, skin, theme, mode):
    key = f"{width}-{mode}"
    api = register(ctx, origin, f"batch{width}{mode}", lang)
    api("me/preferences", "PATCH", skin=skin, theme=theme, trip_document_visibility="private")
    day = api("state")["today"]
    trips = {name: api("projects", "POST", name=name, domain="trip", start_date=day, end_date=day)["id"]
             for name in ("Alpha", "Beta")}
    ctx.route("**/*", lambda r: r.continue_() if r.request.url.startswith(origin + "/") else r.abort())
    page = ctx.new_page()
    page.set_default_timeout(7000)
    errors, held, requests = [], {}, []
    page.on("pageerror", lambda e: errors.append(str(e)))
    names = [f"photo{i:02}.png" for i in range(1, 16)]
    paths = sorted((ROOT / "web/public/avatars/cats").glob("bust_print_*.png"))
    files = [dict(name=n, mimeType="image/png", buffer=paths[i].read_bytes()) for i,n in enumerate(names)]

    def intercept(route):
        req = route.request
        if req.method != "PUT":
            return route.continue_()
        meta = json.loads(unquote(req.headers["x-orbit-upload-meta"]))
        name = meta["filename"]
        destination = trips["Beta" if name == "side.png" else "Alpha"]
        assert req.url == f"{origin}/api/trips/{destination}/documents"
        assert not meta["auto_parse"] and not meta["auto_commit"] and not meta.get("transit_traveler"), meta
        assert name not in requests and len(held) < 2, (name, list(held))
        requests.append(name)
        held[name] = route

    def pending(*expected):
        for _ in range(100):
            if set(held) == set(expected):
                return
            page.wait_for_timeout(35)
        raise AssertionError((expected, list(held), requests, errors))

    def release(name):
        route = held.pop(name)
        response = route.fetch()
        assert response.ok, (name, response.status)
        route.fulfill(response=response)

    def vault(name):
        page.locator(f'.trip-toolbar .entity-pill[title="{name}"]').click()
        expect(page.locator(".trip-journey-title h2")).to_have_text(name)
        page.get_by_role("tab", name=re.compile("凭证网盘|存根|Vault")).first.click()
        expect(page.locator(".trip-vault-dropzone")).to_be_visible()
        page.locator(".trip-vault-autoextract input").uncheck()

    def choose(batch):
        page.locator(".trip-vault-dropzone input").set_input_files(batch)
        expect(page.locator(".trip-review-file")).to_have_count(len(batch))
        page.locator(".trip-file-review-actions .primary").click()

    def capture(stage):
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
        if output := os.getenv("ORBIT_ACCEPTANCE_DIR"):
            page.screenshot(path=Path(output) / f"vault-{key}-{stage}.png")

    page.route(re.compile(r"/api/trips/\d+/documents$"), intercept)
    page.goto(origin + "/#trips")
    vault("Alpha")
    other = mode == "cross"
    sequence = names[:12] + (["side.png"] if other else []) + names[12:]
    if mode == "one":
        choose(files)
    else:
        choose(files[:12])
        pending(*names[:2])
        if other:
            vault("Beta")
            choose([dict(files[0], name="side.png")])
            vault("Alpha")
        choose(files[12:])

    strip = page.locator(".trip-vault-photos")
    tiles = strip.locator(".attachment-tile")
    expect(tiles).to_have_count(15)
    for i in range(12):
        pending(*sequence[i:i+2])
        release(names[i])
    pending(*sequence[12:14])
    expect(page.locator(".trip-doc-card")).to_have_count(12)
    target = strip.locator(f'[aria-label^="{names[13]}"].attachment-tile')
    button = target.locator(".upload-job-x")
    strip.evaluate("""el => {
        el.scrollIntoView({block:'center', behavior:'instant'});
        el.scrollLeft = Math.max(0, el.scrollWidth - el.clientWidth - 71);
    }""")
    def cell_at(x,y):
        return page.evaluate("""([x,y]) => document.elementFromPoint(x,y)?.closest('.upload-job-x')
            ?.closest('.attachment-tile')?.getAttribute('aria-label')?.split(' · ')[0]""", [x, y])
    def xy(item):
        b = item.bounding_box()
        return [b["x"] + b["width"]/2, b["y"] + b["height"]/2]

    point, center = xy(button), xy(target)
    assert cell_at(*point) == names[13], (key, point, cell_at(*point))
    capture("before")
    release(sequence[12])
    pending(*sequence[13:15])
    expect(page.locator(".trip-doc-card")).to_have_count(12 if other else 13)
    if other:
        expect(strip.locator(f'[aria-label^="{names[13]}"].attachment-tile[data-state=queued]')).to_have_count(0)
    after, thumb = xy(button), xy(target)
    hit = cell_at(*point)
    capture("after")
    stable = hit == names[13] and all(abs(a-b)<1 for a,b in zip(point+center, after+thumb))
    result = dict(case=key, before=point, after=after, thumbnail=[center,thumb],
                  hit_before=names[13], hit_after=hit, count=tiles.count(), stable=stable)
    # Act on the original physical coordinate. Locator.click would follow the
    # moving node, overlooking an accidental cancellation of a different photo.
    keep = set(names)
    if mode == "one":
        if width < 500:
            page.touchscreen.tap(*point)
        else:
            page.mouse.click(*point)
        expect(strip.locator(".upload-job-x")).to_have_count(1)
        survivor = strip.locator(".attachment-tile:has(.upload-job-x)").get_attribute("aria-label").split(" · ")[0]
        assert survivor in names[13:], survivor
        cancelled, = [name for name in names[13:] if name != survivor]
        held.pop(cancelled).abort()
        release(survivor)
        keep.remove(cancelled)
        result.update(cancelled=cancelled, saved=survivor)
        assert hit == cancelled
    else:
        if other:
            release(names[12])
            pending(*names[13:])
        release(names[13])
        release(names[14])
    expect(tiles).to_have_count(0)
    expect(page.locator(".trip-doc-card")).to_have_count(len(keep))
    docs = api(f'trips/{trips["Alpha"]}/hub')["documents"]
    assert len(docs) == len(keep) and {d["original_name"]:d["visibility"] for d in docs} == {n:"private" for n in keep}
    result.update(total=len(docs))
    print(json.dumps(result), flush=True)
    beta = api(f'trips/{trips["Beta"]}/hub')["documents"]
    assert [d["original_name"] for d in beta] == (["side.png"] if other else [])
    assert sorted(requests) == sorted(sequence) and not errors, errors
    return stable


def main():
    dist = Path(os.getenv("ORBIT_ACCEPTANCE_DIST", ROOT / "web/dist"))
    failures = []
    with sync_playwright() as pw, \
            closing(pw.chromium.launch(channel="chrome", args=["--disable-background-networking",
                    "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1"])) as browser:
        for width, height, lang, skin, theme in (
            (390, 844, "en", "minimal", "dark"), (1440, 900, "zh", "companion", "light"),
            (430, 860, "zh", "companion", "light"), (1120, 860, "en", "minimal", "dark")
        ):
            # Each viewport gets an isolated fixture and independent registration limits.
            with tempfile.TemporaryDirectory() as tmp, server(dist, Path(tmp)) as origin:
                for mode in ("cross", "one", "extra"):
                    with closing(browser.new_context(viewport={"width":width,"height":height},locale=lang,
                                 is_mobile=width<500, has_touch=width<500, service_workers="block")) as ctx:
                        if not exercise(ctx, origin, width, lang, skin, theme, mode):
                            failures.append((width, mode))
    assert not failures, failures


if __name__ == "__main__":
    main()
