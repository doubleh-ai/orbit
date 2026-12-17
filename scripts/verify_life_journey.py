"""Exercise habits and vault renewals in an isolated local Orbit and Chrome.

Run .venv/bin/python scripts/verify_life_journey.py after building the frontend.
Set ORBIT_ACCEPTANCE_DIR for screenshots or ORBIT_ACCEPTANCE_DIST for a separate web build.
"""

import os
import secrets
import sqlite3
from contextlib import closing
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlsplit

from playwright.sync_api import expect, sync_playwright

from ui_viewport_gate import _start_ephemeral_orbit, _stop_ephemeral_orbit
from verify_work_actions import capture, visible_controls


def verify(page, origin, database, lang, skin):
    width = page.viewport_size["width"]
    label = f"{width}-{lang}-{skin}"
    zh = lang == "zh"
    errors = []
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    client = page.context.request
    registration = client.post(origin + "/api/auth/register", data={
        "username": f"life{width}{lang}", "password": secrets.token_urlsafe(24), "locale": lang,
    })
    assert registration.ok, registration.status
    headers = {"X-Orbit-CSRF": registration.json()["csrf"]}
    assert client.patch(origin + "/api/me/preferences", headers=headers, data={
        "skin": skin, "theme": "light" if zh else "dark",
    }).ok
    path = origin + "/api/life/vault"
    broken = client.post(path, headers=headers, data={"title": "Passport", "expiry_date": "2032-02-29"})
    assert broken.ok
    with closing(sqlite3.connect(database.as_uri() + "?mode=rw", uri=True)) as db, db:
        db.execute("UPDATE life_vault SET expiry_date='2032-02-30' WHERE id=?", (broken.json()["id"],))

    def local_only(route):
        if not route.request.url.startswith(origin + "/"):
            return route.abort()
        route_path = urlsplit(route.request.url).path
        if (dist := os.getenv("ORBIT_ACCEPTANCE_DIST")) and (route_path == "/" or route_path.startswith("/assets/")):
            asset = (Path(dist) / (route_path.lstrip("/") or "index.html")).resolve()
            assert asset.is_relative_to(Path(dist).resolve())
            return route.fulfill(path=asset)
        route.continue_()

    def inspect(stage, controls):
        capture(page, label, stage)
        visible_controls(controls)
        overflow = page.locator("html, .life-view, .life-entry, .life-fields, .life-entry-head, .modal").evaluate_all(
            "els => els.filter(el => el.clientWidth && el.scrollWidth > el.clientWidth + 1).map(el => el.className)")
        assert not overflow, (stage, overflow)

    def choose(control, option):
        control.click()
        page.get_by_role("option", name=option, exact=True).click()

    page.route("**/*", local_only)
    page.goto(origin + "/#life")
    tabs = page.locator(".cabin-section-nav").get_by_role("tab")
    tabs.nth(1).click()
    matrix = page.locator(".life-habit-matrix")
    title = "散步" if zh else "Daily walk"
    matrix.locator(".life-habit-name input").fill(title)
    matrix.locator(".life-habit-add").click()
    active = matrix.locator("article:has(.life-habit-weeks)", has_text=title)
    today = active.locator('[aria-current="date"]')
    today.click()
    expect(today).to_have_attribute("aria-pressed", "true")
    active.get_by_role("button", name="归档习惯" if zh else "Archive habit").click()
    archived = matrix.locator(".life-habit-archived")
    archived.locator("summary").click()
    archived.get_by_role("button", name="恢复习惯" if zh else "Restore habit").click()
    expect(today).to_have_attribute("aria-pressed", "true")
    today.scroll_into_view_if_needed()
    inspect("habit", today)

    tabs.last.click()
    vault = page.locator(".life-vault")
    passport = vault.locator(".life-entry", has_text="Passport")
    expect(passport).to_contain_text("请编辑并修正到期日" if zh else "Edit to correct the date")
    edit = "编辑条目" if zh else "Edit item"
    passport.get_by_role("button", name=edit).click()
    modal = page.get_by_role("dialog")
    date_field = modal.locator('input[type="date"]')
    expect(date_field).to_have_value("")
    date_field.fill("2032-02-29")
    save = modal.get_by_role("button", name="保存" if zh else "Save", exact=True)
    inspect("repair", save)
    save.click()
    expect(passport.locator("time")).to_have_text("2032-02-29")

    form = vault.locator("form")
    form.locator("input").first.fill("Cloud 200 GB")
    choose(form.locator(".select-btn").first, "订阅与域名" if zh else "Subscription")
    form.locator('input[type="date"]').fill("2032-01-31")
    form.locator('input[type="number"]').fill("9.99")
    choose(form.get_by_role("button", name="币种" if zh else "Currency"), "SGD")
    cycle = "续费周期" if zh else "Billing cycle"
    choose(form.get_by_role("button", name=cycle), "一次性" if zh else "One-time")
    inspect("form", form.locator(".life-vault-price button"))
    with page.expect_response(path) as added:
        form.locator(".primary").click()
    assert added.value.ok and added.value.request.post_data_json["billing_cycle"] == "once"
    row = vault.locator(f'[data-vault-id="{added.value.json()["id"]}"]')
    expect(row).to_contain_text("SGD 9.99")
    renew = row.locator(".life-entry-footer button")
    expect(renew).to_have_count(0)
    row.get_by_role("button", name=edit).click()
    choose(modal.get_by_role("button", name=cycle), "按月" if zh else "Monthly")
    save.click()
    renew.click()
    expect(row.locator("time")).to_have_text("2032-02-29")
    page.evaluate("() => new Promise(done => requestAnimationFrame(() => requestAnimationFrame(done)))")
    inspect("renewed", renew)
    row.get_by_role("button", name="删除条目" if zh else "Delete item").click()
    with page.expect_response(lambda r: r.request.method == "DELETE" and r.url.startswith(path)) as removed:
        modal.get_by_role("button", name="确认删除" if zh else "Confirm delete").click()
    expect(row).to_have_count(0)
    assert client.post(f"{origin}/api/trash/{removed.value.json()['trash_id']}/restore", headers=headers).ok
    page.reload()
    tabs.last.click()
    expect(row.locator("time")).to_have_text("2032-02-29")
    expect(row).to_contain_text("SGD 9.99")
    assert not errors, errors
    print(label, "habit, legacy correction, one-time price, calendar renewal and restore OK", flush=True)


if __name__ == "__main__":
    clean = {k: os.environ[k] for k in ("HOME", "LANG", "PATH", "TMPDIR") if k in os.environ}
    with patch.dict(os.environ, {**clean, "ORBIT_HEARTBEAT_SEC": "0"}, clear=True):
        origin, process, folder = _start_ephemeral_orbit()
    try:
        with sync_playwright() as pw, closing(pw.chromium.launch(channel="chrome", headless=True)) as browser:
            for w, h in ((390, 844), (1440, 900), (430, 860), (1120, 860)):
                for lang, skin in (("zh", "companion"), ("en", "minimal")):
                    with closing(browser.new_context(viewport={"width": w, "height": h}, locale=lang, is_mobile=w < 500,
                                 has_touch=w < 500, service_workers="block", reduced_motion="reduce")) as ctx:
                        page = ctx.new_page()
                        page.set_default_timeout(6500)
                        try:
                            verify(page, origin, Path(folder.name) / "orbit.db", lang, skin)
                        except Exception:
                            capture(page, f"{w}-{lang}-{skin}", "failed")
                            raise
    finally:
        _stop_ephemeral_orbit(process, folder)
