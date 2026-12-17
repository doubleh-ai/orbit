"""Verify concurrent vault photos and safe roster retries against an isolated Orbit instance."""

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


def exercise(ctx, origin, width, lang, skin, theme):
    api = register(ctx, origin, f"vaultqa{width}", lang)
    api("me/preferences", "PATCH", skin=skin, theme=theme, trip_document_visibility="shared")
    day = api("state")["today"]
    first, other = [api("projects", "POST", name=name, domain="trip", start_date=day, end_date=day)["id"]
                    for name in ("Alpha", "Beta")]
    ctx.route("**/*", lambda r: r.continue_() if r.request.url.startswith(origin + "/") else r.abort())
    page = ctx.new_page()
    page.set_default_timeout(7000)
    errors, held, requests = [], {}, []
    traveler = None
    page.on("pageerror", lambda e: errors.append(str(e)))

    def intercept(route):
        req = route.request
        if req.method != "PUT":
            return route.continue_()
        assert req.url == f"{origin}/api/trips/{first}/documents"
        meta = json.loads(unquote(req.headers["x-orbit-upload-meta"]))
        name = meta["filename"]
        if name == "boarding.png" and name not in requests:
            assert meta["auto_parse"] and meta["auto_commit"] and meta["transit_traveler"] == traveler, meta
        else:
            assert not meta["auto_parse"] and not meta["auto_commit"] and not meta.get("transit_traveler"), meta
        assert name not in held and len(held) < 2, (name, list(held))
        requests.append(name)
        held[name] = route

    def pending(*names):
        for _ in range(100):
            if set(held) == set(names):
                return
            page.wait_for_timeout(50)
        raise AssertionError((names, list(held), requests, errors))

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

    def capture(stage):
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
        if output := os.getenv("ORBIT_ACCEPTANCE_DIR"):
            page.screenshot(path=Path(output) / f"vault-{stage}-{width}.png")

    page.route(re.compile(r"/api/trips/\d+/documents$"), intercept)
    page.goto(origin + "/#trips")
    vault("Alpha")
    auto = page.locator(".trip-vault-autoextract input")
    auto.uncheck()
    chooser = page.locator(".trip-vault-dropzone input")
    cats = ROOT / "web/public/avatars/cats"
    files = [{"name": f"{name}.png", "mimeType": "image/png",
              "buffer": (cats / f"bust_print_{name}.png").read_bytes()}
             for name in ("ginger", "bluegold", "devon", "ragdoll", "siamese")]
    chooser.set_input_files(files)
    reviews = page.locator(".trip-review-file")
    accept = page.locator(".trip-file-review-actions .primary")
    expect(reviews).to_have_count(5)
    reviews.last.locator(".upload-job-x").click()
    expect(reviews).to_have_count(4)
    scope = reviews.nth(1).locator(".trip-review-scope")
    expect(scope).to_have_attribute("aria-pressed", "true")
    scope.tap() if width < 500 else scope.click()
    expect(scope).to_have_attribute("aria-pressed", "false")
    assert reviews.evaluate_all("""els => els.every(el => {
        const box = el.getBoundingClientRect();
        return box.left >= 0 && box.right <= innerWidth && el.scrollWidth <= el.clientWidth + 1
          && el.parentElement.scrollWidth <= el.parentElement.clientWidth + 1;
    })""")
    page.wait_for_timeout(280)  # Let the native mobile tap highlight fade.
    capture("review")
    accept.click()

    # Keep both PUTs in flight, cancel the last queued photo and finish the second first.
    tiles = page.locator(".trip-vault-photos .attachment-tile")
    pending("ginger.png", "bluegold.png")
    expect(tiles).to_have_count(4)
    expect(chooser).to_be_enabled()
    expect(tiles.last).to_have_attribute("data-state", "queued")
    tiles.last.locator(".upload-job-x").click()
    expect(tiles).to_have_count(3)
    def cancel_position():
        return tiles.last.locator(".upload-job-x").evaluate("""b => {
            const r = b.getBoundingClientRect();
            return [r.x, r.y];
        }""")

    before = cancel_position()
    capture("parallel")
    release("bluegold.png")
    pending("ginger.png", "devon.png")
    expect(tiles.nth(1)).to_have_attribute("data-state", "done")
    expect(tiles.nth(1).locator(".upload-job-x")).to_have_count(0)
    expect(tiles.last).to_have_attribute("aria-label", re.compile(r"^devon\.png"))
    expect(page.locator(".trip-doc-card")).to_have_count(1)
    after = cancel_position()
    assert all(abs(a - b) < 1 for a, b in zip(before, after)), (before, after)

    # Simulate a server-side roster conflict. Retrying a shared original must not
    # silently enable itinerary writes, even when the default changes mid-flight.
    held.pop("ginger.png").fulfill(status=409, json={"detail": "project members changed"})
    failed = page.locator('.trip-vault-photos .attachment-tile[data-state="failed"]')
    expect(failed).to_have_count(1)
    auto.check()
    capture("retry")
    failed.locator(".upload-job-action").click()
    expect(reviews).to_have_count(1)
    expect(reviews.locator(".trip-review-scope")).to_have_attribute("aria-pressed", "true")
    accept.click()
    pending("ginger.png", "devon.png")
    vault("Beta")
    expect(tiles).to_have_count(0)
    release("ginger.png")
    release("devon.png")
    vault("Alpha")
    expect(tiles).to_have_count(0)
    expect(page.locator(".trip-doc-card")).to_have_count(3)
    docs = api(f"trips/{first}/hub")["documents"]
    assert {d["original_name"]: d["visibility"] for d in docs} == {
        "ginger.png": "shared", "bluegold.png": "private", "devon.png": "shared"}
    assert sorted(requests) == ["bluegold.png", "devon.png", "ginger.png", "ginger.png"], requests
    assert not api(f"trips/{other}/hub")["documents"] and not errors, errors
    page.locator(".trip-vault-settings summary").click()
    expect(page.locator(".trip-visibility-preference")).to_be_visible()
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
    # Exercise a real roster change before the server reads the upload.
    # The stale request must fail before recognition. The explicit fallback
    # stores only the original, never a booking for the newly active traveler.
    traveler = api(f"trips/{first}/companions", "POST", display_name="Casey", handle="casey")["companion"]["username"]
    page.reload()
    vault("Alpha")
    track = page.locator('.trip-phone-track:visible, .trip-track-tab:visible').filter(has_text="Casey").first
    track.click()
    expect(track).to_have_attribute("aria-pressed", "true")
    auto.check()
    chooser.set_input_files(dict(files[3], name="boarding.png"))
    expect(page.locator(".modal")).to_contain_text("Casey")
    accept.click()
    pending("boarding.png")
    api(f"trips/{first}/companions/{traveler}", "DELETE")
    stale = held.pop("boarding.png")
    response = stale.fetch()
    assert response.status == 409 and response.json()["detail"] == "project members changed"
    stale.fulfill(response=response)
    expect(track).to_have_count(0)
    expect(failed).to_have_count(1)
    failed.locator(".upload-job-action").click()
    expect(accept).to_have_text("只存凭证" if lang == "zh" else "Save file only")
    accept.click()
    pending("boarding.png")
    release("boarding.png")
    expect(tiles).to_have_count(0)
    expect(page.locator(".trip-doc-card")).to_have_count(4)
    assert not errors
    print(width, lang, skin, theme, "PASS parallel photos, queued cancel, roster retry, trip switch, removed traveler",
          "cancel position", before, after, flush=True)


def main():
    dist = Path(os.getenv("ORBIT_ACCEPTANCE_DIST", ROOT / "web/dist"))
    with tempfile.TemporaryDirectory() as tmp, server(dist, Path(tmp)) as origin, sync_playwright() as pw, \
            closing(pw.chromium.launch(channel="chrome", args=["--disable-background-networking",
                    "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1"])) as browser:
        for width, height, lang, skin, theme in (
            (1440, 900, "zh", "companion", "light"), (390, 844, "en", "minimal", "dark"),
            (430, 860, "zh", "companion", "light"), (1120, 860, "en", "minimal", "dark"),
        ):
            with closing(browser.new_context(viewport={"width": width, "height": height}, locale=lang,
                         is_mobile=width < 500, has_touch=width < 500, service_workers="block")) as ctx:
                exercise(ctx, origin, width, lang, skin, theme)


if __name__ == "__main__":
    main()
