"""Check model selection, inheritance and old receipts in isolated Chrome profiles.

Run after building the frontend. Set ORBIT_ACCEPTANCE_DIR for optional screenshots.
All data is synthetic. The temporary server has no real model or Google connection.
"""
from contextlib import closing
import os
from pathlib import Path
import secrets
import sqlite3
import tempfile

from playwright.sync_api import expect, sync_playwright

from ui_viewport_gate import ROOT
from verify_workspace_sync import server


ASTRA = "gpt-6.3-astra"
SOL = "gpt-6.2-sol"
BACKUP = "gpt-4.1-mini"
BUDGET = 15.55


def seed(db, uid, base):
    with db:
        db.executemany(
            "INSERT OR REPLACE INTO system_settings(key,value,updated_at) VALUES(?,?,unixepoch())",
            [("llm_api_key", "fixture-only"), ("llm_base_url", base + "/unused"),
             ("llm_provider", "openai-compatible"), ("llm_model", SOL)],
        )
        db.execute(
            "UPDATE personal_agents SET primary_model='', fallback_model=?, monthly_budget_cny=? "
            "WHERE user_id=? AND slug='navi'", (BACKUP, BUDGET, uid),
        )
        db.executemany(
            "INSERT INTO llm_ledger(user_id,agent_slug,model,summary,cost_cny,created_at) "
            "VALUES(?,'navi',?,?,?,unixepoch())",
            [(uid, SOL, "Intent · router", .0051), (uid, SOL, "Chat · router", .0171)],
        )


def check_bounds(page, selector):
    # Body overflow is hidden. Check individual controls, the enclosing card and
    # the cost columns so a long model ID cannot clip the rest of a receipt.
    bad = page.locator(selector).evaluate_all("""nodes => nodes.filter(el => {
      const rect = el.getBoundingClientRect();
      const parent = el.closest('.card,.modal,.select-menu')?.getBoundingClientRect();
      return rect.left < -1 || rect.right > innerWidth + 1 ||
        (parent && (rect.left < parent.left - 1 || rect.right > parent.right + 1)) ||
        (el.clientWidth > 0 && el.scrollWidth > el.clientWidth + 1);
    }).map(el => [el.className, el.clientWidth, el.scrollWidth])""")
    assert not bad, bad


def verify(ctx, base, db, width, lang, theme):
    zh = lang == "zh"
    name = f"model{width}{lang}{theme}"
    credentials = {"username": name, "password": secrets.token_urlsafe(24)}
    result = ctx.request.post(base + "/api/auth/register", data={
        **credentials, "display_name": "Avery", "locale": lang, "timezone": "Asia/Shanghai",
    })
    assert result.ok, result.status
    headers = {"X-Orbit-CSRF": result.json()["csrf"]}
    uid = result.json()["user"]["id"]
    assert ctx.request.patch(base + "/api/me/preferences", headers=headers,
                             data={"theme": theme, "skin": "companion"}).ok
    seed(db, uid, base)

    def state():
        return ctx.request.get(base + "/api/state").json()

    original = state()["llm_ledger"]
    page = ctx.new_page()
    errors, patches = [], []
    page.set_default_timeout(7500)
    page.on("pageerror", lambda err: errors.append(str(err)))
    responses = []
    page.on("response", lambda r: responses.append((r.url, r.status)) if r.status >= 400 else None)

    def local(route):
        req = route.request
        if not req.url.startswith(base + "/"):
            errors.append("nonlocal request")
            return route.abort()
        if req.method == "PATCH" and "/api/agents/" in req.url:
            patches.append(req.post_data_json)
        route.continue_()

    page.route("**/*", local)
    page.goto(base + "/#agents")
    tabs = page.locator(".agent-section-list .seg button")
    panel = page.locator(".assistant-finops")
    edit = page.get_by_role("button", name="模型与预算" if zh else "Model & Budget", exact=True)
    modal = page.locator(".modal")
    trigger = modal.locator(".select-btn")
    menu = page.get_by_role("listbox")
    save = modal.locator("button.primary")
    rows = page.locator(".assistant-cost-row")

    def capture(step):
        folder = os.environ.get("ORBIT_ACCEPTANCE_DIR")
        if not folder or not zh or theme != "light":
            return
        path = Path(folder) / f"{width}-{step}.png"
        path.parent.mkdir(parents=True, exist_ok=True)
        page.evaluate("() => document.fonts.ready")
        page.mouse.move(1, 1)
        page.screenshot(path=str(path), animations="disabled")

    def verify_model(personal):
        active = ASTRA if personal else SOL
        source = ("个人指定" if zh else "Personal choice") if personal else ("运维设置" if zh else "Ops setting")
        expect(panel.locator("strong").first).to_have_text("GPT-6.3 Astra" if personal else SOL)
        expect(panel).to_contain_text(source)
        expect(panel.locator("strong").last).to_have_text(f"¥{BUDGET}")
        nav = next(a for a in state()["agents"] if a["slug"] == "navi")
        assert nav["effective_model"] == active and nav["primary_model"] == (ASTRA if personal else "")
        assert nav["fallback_model"] == BACKUP and nav["monthly_budget_cny"] == BUDGET
        check_bounds(page, ".assistant-finops, .assistant-finops > div, .assistant-cost-row, .assistant-cost-row > span")

    def choose(astra):
        edit.click()
        expect(save).to_be_disabled()
        expect(modal.locator("input").first).to_have_value(BACKUP)
        expect(modal.locator("input[type=number]")).to_have_value(str(BUDGET))
        trigger.click()
        expect(menu.get_by_role("option")).to_have_count(3)
        expect(menu.get_by_role("option").first).to_contain_text(SOL)
        expect(menu.get_by_role("option").nth(1)).to_have_text("GPT-6.3 Astra")
        check_bounds(page, ".modal, .modal .select-btn, .select-menu, .select-menu [role=option]")
        box, options = trigger.bounding_box(), menu.bounding_box()
        assert 0 <= options["y"] and options["y"] + options["height"] <= page.viewport_size["height"]
        assert abs(options["y"] - box["y"] - box["height"] - 6) < 2, (box, options)
        if astra:
            capture("model-menu")
        menu.get_by_role("option").nth(1 if astra else 0).click()
        expect(save).to_be_enabled()
        save.click()
        expect(modal).to_be_hidden()
        verify_model(astra)
        assert patches[-1] == {"primary_model": ASTRA if astra else ""}

    expect(page.locator(".seat-portrait .story-avatar")).to_be_visible()
    expect(page.locator(".companion-edition")).to_have_count(0)
    assert page.locator("html").evaluate("el => el.classList.contains('dark')") == (theme == "dark")
    capture("companion")
    tabs.nth(1).click()
    google = page.locator(".og-summary")
    expect(google).to_be_disabled()
    expect(google).to_contain_text("暂未开放" if zh else "Not available yet")
    capture("google")
    tabs.last.click()
    verify_model(False)
    choose(True)
    page.reload()
    tabs.last.click()
    verify_model(True)
    capture("model-selected")
    assert state()["llm_ledger"] == original

    # Exercise a real logout and a fresh UI login without editing app storage.
    page.goto("about:blank")
    assert ctx.request.post(base + "/api/auth/logout", headers=headers).ok
    page.goto(base + "/#agents")
    page.locator("input[name=username]").fill(name)
    page.locator("input[name=password]").fill(credentials["password"])
    page.locator(".login-submit").click()
    tabs.last.click()
    verify_model(True)
    choose(False)
    assert len(patches) == 2 and state()["llm_ledger"] == original

    long_model = "deployment-" + "x" * 100
    with db:
        db.executemany(
            "INSERT INTO llm_ledger(user_id,agent_slug,model,requested_model,model_source,model_route,"
            "summary,cost_cny,created_at) VALUES(?,'navi',?,?,?,?,'Chat · router',.0123,unixepoch())",
            [(uid, BACKUP, ASTRA, "reported", "fallback"), (uid, ASTRA, ASTRA, "requested", ""),
             (uid, long_model, ASTRA, "reported", "vision")],
        )
    page.reload()
    tabs.last.click()
    expect(rows.first).to_contain_text(long_model)
    expect(rows.first).to_contain_text("独立视觉模型" if zh else "Vision override")
    expect(rows.nth(1)).to_contain_text("网关未回报型号" if zh else "Model unconfirmed")
    expect(rows.nth(2)).to_contain_text("已用备用模型" if zh else "Fallback used")
    expect(rows.nth(2)).to_contain_text(ASTRA)
    verify_model(False)
    assert not errors, errors
    assert responses == [(base + "/api/me", 401)], responses  # Only the logged-out session probe.
    print(width, lang, theme, "Ops → Astra → reload → sign in → inherit; receipts and bounds passed", flush=True)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="orbit-model-") as temp, server(ROOT / "web/dist", Path(temp)) as origin:
        with closing(sqlite3.connect(Path(temp) / "db" / "orbit.db")) as db, sync_playwright() as pw, \
                closing(pw.chromium.launch(channel="chrome", headless=True)) as browser:
            for lang, theme in (("zh", "light"), ("en", "dark"), ("zh", "dark"), ("en", "light")):
                for width, height in ((1440, 900), (390, 844)):
                    with closing(browser.new_context(viewport={"width": width, "height": height}, locale=lang,
                                 is_mobile=width < 500, has_touch=width < 500, service_workers="block",
                                 reduced_motion="reduce")) as context:
                        verify(context, origin, db, width, lang, theme)
