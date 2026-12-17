"""Check Settings in local Chrome using isolated users and no outbound deliveries.

Run .venv/bin/python scripts/verify_settings_journey.py after building web/dist.
Set ORBIT_ACCEPTANCE_DIR for screenshots.
"""

import os
import secrets
from contextlib import closing
from unittest.mock import patch
from urllib.parse import urlsplit

from playwright.sync_api import expect, sync_playwright

from ui_viewport_gate import _start_ephemeral_orbit, _stop_ephemeral_orbit
from verify_work_actions import VIEWS, capture, visible_controls


def verify(page, base, lang):
    width = page.viewport_size["width"]
    label = f"{width}-{lang}"
    zh = lang == "zh"
    ctx = page.context
    reg = ctx.request.post(base + "/api/auth/register", data={
        "username": f"settings{width}{lang}", "password": secrets.token_urlsafe(24), "locale": lang,
    })
    assert reg.ok, reg.status
    headers = {"X-Orbit-CSRF": reg.json()["csrf"]}
    assert ctx.request.patch(base + "/api/me/preferences", headers=headers,
                             data={"skin": "companion" if zh else "minimal", "theme": "light" if zh else "dark"}).ok
    errors, writes = [], []
    page.on("pageerror", lambda e: errors.append(str(e)))

    def state():
        return ctx.request.get(base + "/api/state").json()

    def agent():
        return next(s for s in state()["agents"] if s["slug"] == "navi")

    def local(route):
        request = route.request
        if not request.url.startswith(base + "/"):
            return route.abort()
        path = urlsplit(request.url).path
        if request.method == "PATCH":
            writes.append(path)
        if path == "/api/notifications/test-briefing":
            # Only run a real local receipt when every channel is blank and no push device exists.
            assert not any(c.get("webhook_url") for c in state()["channels"])
        route.continue_()

    def reject_next(path):
        page.route(base + path, lambda r: r.fulfill(status=503, json={"detail": "unavailable"}), times=1)

    def inspect(stage, container):
        container.evaluate("el => el.scrollIntoView({block:'start'})")
        capture(page, label, stage)
        overflow = page.locator("html,.settings-view,.settings-grid,.settings-view .card,.modal,.settings-channel").evaluate_all(
            "els => els.filter(e=> e.clientWidth && e.scrollWidth > e.clientWidth + 1).map(e=>e.className)")
        assert not overflow, (label, stage, overflow)

    page.route("**/*", local)
    page.goto(base + "/#agents")
    tabs = page.locator(".agent-section-list .seg button")
    gear = page.locator(".assistant-permissions .seg button")
    expect(gear.nth(1)).to_have_attribute("aria-selected", "true")
    visible_controls(gear)
    capture(page, label, "assistant")
    agent_path = f"/api/agents/{agent()['id']}"
    gear.nth(1).press("ArrowLeft")
    expect(gear.first).to_be_focused()
    assert agent_path not in writes
    reject_next(agent_path)
    gear.first.press("Enter")
    expect(page.locator(".assistant-profile [role=alert]")).to_be_visible()
    expect(gear.nth(1)).to_have_attribute("aria-selected", "true")
    assert agent()["gear"] == "copilot"
    gear.first.press("Space")
    expect(gear.first).to_have_attribute("aria-selected", "true")
    assert agent()["gear"] == "shadow"
    if zh:
        initial = agent()["animal_id"]
        picker = page.locator(".illustrated-picker")
        page.locator(".seat-toggle").click()
        current = picker.locator(".animal[aria-pressed=true]")
        expect(current).to_be_focused()
        current.press("ArrowRight")
        expect(current).to_be_focused()
        chosen = current.locator("[data-animal]").first.get_attribute("data-animal")
        assert chosen != initial and agent()["animal_id"] == initial
        apply = picker.locator(".illustrated-actions button").last
        reject_next(agent_path)
        apply.click()
        expect(picker.get_by_role("alert")).to_be_visible()
        assert agent()["animal_id"] == initial
        apply.click()
        expect(picker).to_be_hidden()
        assert agent()["animal_id"] == chosen
        edition = page.locator(".companion-edition .seg button")
        edition.first.press("ArrowRight")
        expect(edition.last).to_be_focused()
        expect(edition.first).to_have_attribute("aria-selected", "true")
        edition.last.press("Enter")
        page.locator(".seat-toggle").click()
        animals = page.locator(".seat-drawer .animal")
        selected = page.locator('.seat-drawer .animal[aria-selected="true"]')
        selected.press("ArrowLeft")
        target = page.locator(".seat-drawer .animal:focus")
        assert target.locator("[data-animal]").get_attribute("data-animal") == initial
        assert agent()["animal_id"] == chosen
        target.press("Space")
        expect(selected.locator("[data-animal]")).to_have_attribute("data-animal", initial)
        assert agent()["animal_id"] == initial and animals.count() > 1
        inspect("classic", page.locator(".assistant-profile"))
        edition.first.click()
    tabs.first.press("ArrowRight")
    expect(tabs.nth(1)).to_have_attribute("aria-selected", "true")
    channels = page.locator(".channels-card")
    zones = page.locator(".settings-zones")
    expect(channels).to_be_visible()
    expect(zones).to_be_visible()
    assert channels.bounding_box()["y"] < page.viewport_size["height"] - 130
    capture(page, label, "time")
    home, secondary = (zones.locator(".select-btn").nth(i) for i in (0, 1))
    page.locator(".toast").wait_for(state="hidden")
    reject_next("/api/me/preferences")
    home.click()
    page.get_by_role("option").filter(has_text="Asia/Tokyo").click()
    expect(page.locator(".toast")).to_contain_text("未能确认保存" if zh else "confirm the change")
    expect(home).to_contain_text("Asia/Shanghai")
    assert state()["user"]["home_timezone"] == "Asia/Shanghai"
    home.click()
    page.get_by_role("option").filter(has_text="Asia/Tokyo").click()
    expect(home).to_contain_text("Asia/Tokyo")
    secondary.click()
    page.get_by_role("option").filter(has_text="Asia/Shanghai").click()
    expect(secondary).to_contain_text("Asia/Shanghai")
    expect(zones.locator("input[readonly]")).to_have_count(0)
    zones.locator("button[aria-expanded]").last.click()
    expect(zones.locator("input[readonly]")).to_be_visible()
    zones.locator("button[aria-expanded]").last.click()
    focus, summary = (channels.locator(".channel-policy input").nth(i) for i in (0, 1))
    dnd = focus.is_checked()
    focus.press("Space")
    expect(focus).to_be_checked(checked=not dnd)
    assert state()["user"]["focus_dnd"] == (not dnd)
    expect(summary).to_be_enabled()
    reject_next("/api/notifications/policy")
    summary.press("Space")
    expect(channels.get_by_role("alert")).to_be_visible()
    expect(summary).not_to_be_checked()
    summary.press("Space")
    expect(summary).to_be_checked()
    urgent = channels.locator(".channel-policy button")
    urgent.evaluate("el => el.scrollIntoView({block:'center'})")
    urgent.click()
    page.get_by_role("option").nth(1).click()
    expect(urgent).to_contain_text("出行" if zh else "travel")
    assert state()["notification_policy"] == {"summary_only": True, "urgent": "travel"}
    page.locator(".toast").wait_for(state="hidden")
    test = channels.locator("button").first
    test.click()
    expect(channels.get_by_role("status")).to_contain_text("待汇总" if zh else "Queued for summary")
    inspect("notifications", channels)
    row = channels.locator(".settings-channel").filter(has_text="WeCom")
    channel = next(c for c in state()["channels"] if c["label"] == "WeCom")
    path = f"/api/channels/{channel['id']}"
    row.locator("button").click()
    url = row.locator(".webhook-in")
    submit = row.locator("button.primary")
    url.fill("not a url")
    expect(submit).to_be_disabled()
    sample = "https://example.invalid/no-delivery"
    url.fill(sample)
    url.press("Tab")
    expect(test).to_be_disabled()
    assert path not in writes
    reject_next(path)
    submit.click()
    expect(row.get_by_role("alert")).to_be_visible()
    expect(url).to_have_value(sample)
    expect(test).to_be_disabled()
    assert not any(c["webhook_url"] for c in state()["channels"])
    inspect("retry", row)
    visible_controls(row.locator("button"))
    submit.click()
    expect(url).to_be_hidden()
    assert writes.count(path) == 1 and any(c["webhook_url"] == sample for c in state()["channels"])
    page.reload()
    tabs.nth(1).click()
    expect(home).to_contain_text("Asia/Tokyo")
    expect(secondary).to_contain_text("Asia/Shanghai")
    expect(summary).to_be_checked()
    expect(focus).to_be_checked(checked=not dnd)
    expect(urgent).to_contain_text("出行" if zh else "travel")
    row.locator("button").click()
    expect(url).to_have_value(sample)
    url.fill("")
    submit.click()
    expect(url).to_be_hidden()
    assert not any(c["webhook_url"] for c in state()["channels"])
    tabs.nth(1).press("Home")
    expect(gear.first).to_have_attribute("aria-selected", "true")
    assert not errors, errors
    print(label, "passed", flush=True)


if __name__ == "__main__":
    clean = {k: os.environ[k] for k in ("HOME", "LANG", "PATH", "TMPDIR") if k in os.environ}
    with patch.dict(os.environ, {**clean, "ORBIT_HEARTBEAT_SEC": "0"}, clear=True):
        origin, process, folder = _start_ephemeral_orbit()
    try:
        with sync_playwright() as pw, closing(pw.chromium.launch(channel="chrome", headless=True)) as browser:
            for w, h in VIEWS:
                for lang in ("zh", "en"):
                    with closing(browser.new_context(viewport={"width": w, "height": h}, locale=lang,
                                 is_mobile=w < 500, has_touch=w < 500, service_workers="block",
                                 reduced_motion="reduce")) as context:
                        page = context.new_page()
                        page.set_default_timeout(6500)
                        try:
                            verify(page, origin, lang)
                        except Exception:
                            capture(page, f"{w}-{lang}", "failed")
                            raise
    finally:
        _stop_ephemeral_orbit(process, folder)
