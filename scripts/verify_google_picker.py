"""Orbit's Picker HTML and CSP in Chrome with local SDK doubles and disposable grants."""
from contextlib import closing
import os
from pathlib import Path
import sys
import tempfile
from unittest.mock import patch

from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from playwright.sync_api import expect, sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
ORIGIN = "http://localhost"
PICKER = "/api/google/picker"
OPENER = """<button onclick="window.open('/api/google/picker','_blank')">Orbit</button>
<script>window.replies=[];onmessage=e=>{if(e.origin===location.origin)replies.push(e.data)}</script>"""
IDENTITY = """
window.google ??= {};
google.accounts={oauth2:{initTokenClient: options=>({requestAccessToken(){
    if(options.scope!=='https://www.googleapis.com/auth/drive.file'||options.include_granted_scopes!==false)
        return options.callback({error:'invalid_scope'});
    if(window.stage==='blocked')return options.error_callback({type:'popup_failed_to_open'});
    if(window.stage==='closed')return options.error_callback({type:'popup_closed'});
    if(window.stage==='denied')return options.callback({error:'access_denied'});
    if(['wait','stale'].includes(window.stage)){window.pending=options;return}
    options.callback({access_token:'fixture-oauth-token'});
}})}};
"""
GAPI = """
window.google ??= {};
window.gapi={load(name, options){
    if(window.stage==='timeout')return options.ontimeout?.();
    if(window.stage==='broken')return options.onerror?.();
    google.picker={ViewId:{DOCS:'docs'},Action:{PICKED:'picked',CANCEL:'cancel',ERROR:'error'},
        PickerBuilder:class{
            setOrigin(v){this.origin=v;return this}
            setAppId(v){return this}
            setLocale(v){this.locale=v;return this}
            setDeveloperKey(v){return this}
            setOAuthToken(v){this.token=v;return this}
            addView(v){return this}
            setCallback(v){this.callback=v;return this}
            build(){return this}
            dispose(){}
            setVisible(v){
                const expected=document.documentElement.lang==='zh'?'zh-CN':'en';
                if(this.origin!==location.origin||this.token!=='fixture-oauth-token'||this.locale!==expected)
                    throw Error('bad config');
                const response={
                    cancel:{action:'cancel'},malformed:{action:'picked',docs:[]},
                    badid:{action:'picked',docs:[{id:'https://not-a-file.invalid'}]},
                    error:{action:'error',detail:'fixture-provider-secret'}
                }[window.stage]||{action:'picked',docs:[{id:'example_ID-001',name:'not-to-share'}]};
                this.callback(response);
            }
        }};
    (options.callback||options)();
}};
"""


def verify(browser, client, width, height, lang, theme):
    client.patch("/api/me/preferences", json={"locale": lang, "theme": theme}).raise_for_status()
    errors = []
    with closing(browser.new_context(viewport={"width": width, "height": height},
                 locale="en-US" if lang == "zh" else "zh-CN", service_workers="block",
                 is_mobile=width < 500, has_touch=width < 500)) as ctx:
        ctx.set_default_timeout(4000)
        ctx.on("page", lambda p: p.on("pageerror", lambda e: errors.append(str(e))))

        def intercept(route):
            url = route.request.url
            if url == ORIGIN + "/":
                return route.fulfill(content_type="text/html", body=OPENER)
            if url == ORIGIN + PICKER:
                with patch.dict(os.environ, {"ORBIT_GOOGLE_PICKER_KEY": ""} if stage == "unconfigured" else {}):
                    reply = client.get(PICKER)
                assert reply.status_code == {"revoked": 403, "unconfigured": 503}.get(stage, 200)
                assert "never-share" not in reply.text
                assert "no-store" in reply.headers["Cache-Control"] and "nonce-" in reply.headers["Content-Security-Policy"]
                if reply.status_code != 200:
                    assert "fixture" not in reply.text
                return route.fulfill(status=reply.status_code, headers=dict(reply.headers), body=reply.content)
            if stage in {"revoked", "unconfigured"}:
                errors.append(url)
                return route.abort()
            if url == "https://accounts.google.com/gsi/client":
                if stage == "offline":
                    return route.abort()
                return route.fulfill(content_type="application/javascript", body=IDENTITY)
            if url == "https://apis.google.com/js/api.js":
                return route.fulfill(content_type="application/javascript", body=f"window.stage='{stage}';"+GAPI)
            errors.append(url)
            route.abort()

        ctx.route("**/*", intercept)
        parent = ctx.new_page()
        parent.goto(ORIGIN)
        stages = ["offline", "blocked", "cancel", "picked", "closed", "malformed"]
        if width == 390:
            stages += ["timeout", "broken", "badid", "denied", "wait", "stale", "error", "unconfigured", "revoked"]
        for stage in stages:
            parent.evaluate("window.replies=[]")
            if stage == "revoked":
                client.post("/api/google/manage", json={"kind": "files", "action": "pause"}).raise_for_status()
            with parent.expect_popup() as opened:
                parent.get_by_role("button").click()
            page = opened.value
            go, back = page.locator("#go"), page.locator("#back")
            if stage == "stale":
                page.clock.install()
            if stage not in {"offline", "timeout", "broken", "unconfigured", "revoked"}:
                go.click()
            if stage == "stale":
                page.clock.fast_forward(181000)
                page.evaluate("window.pending.callback({access_token:'fixture-oauth-token'})")
            if stage in {"cancel", "picked"}:
                reply = {"orbitDrive": "example_ID-001" if stage == "picked" else None}
            elif stage == "wait":
                expect(go).to_be_disabled()
                back.click()
                reply = {"orbitDrive": None}
            else:
                expect(go).to_be_enabled()
                expect(go).to_have_text("重试" if lang == "zh" else "Retry")
                expect(page.locator("html")).to_have_attribute("lang", lang)
                expect(page.locator("html")).to_have_attribute("data-theme", theme)
                assert "fixture-provider-secret" not in page.locator("body").inner_text()
                for el in (go, back):
                    rect = el.bounding_box()
                    assert rect and rect["height"] >= 44 and rect["x"] >= 0 and rect["y"] >= 0
                    assert rect["x"] + rect["width"] <= width + 1 and rect["y"] + rect["height"] <= height + 1
                if stage in {"offline", "blocked", "revoked"} and (out := os.getenv("ORBIT_ACCEPTANCE_DIR")):
                    Path(out).mkdir(parents=True, exist_ok=True)
                    page.screenshot(path=Path(out)/f"picker-{width}-{lang}-{theme}-{stage}.png")
                assert parent.evaluate("window.replies") == []
                if stage == "offline":
                    stage = "picked"
                    go.click()
                    expect(go).not_to_have_text("重试" if lang == "zh" else "Retry")
                    go.click()
                    reply = {"orbitDrive": "example_ID-001"}
                else:
                    back.click()
                    reply = {"orbitDrive": None} if stage in {"closed", "denied"} else {"orbitDriveError": True}
            parent.wait_for_function("window.replies.length>0")
            assert parent.evaluate("window.replies") == [reply], stage
            if not page.is_closed():
                page.wait_for_event("close")
        assert not errors, errors
        print(width, lang, theme, len(stages), "Picker cases OK", flush=True)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as root, patch.dict(os.environ, {
        "ORBIT_DATA_DIR": root, "ORBIT_DEMO": "1", "ORBIT_HEARTBEAT_SEC": "0",
        "ORBIT_GOOGLE_CLIENT_ID": "client", "ORBIT_GOOGLE_CLIENT_SECRET": "never-share-secret",
        "ORBIT_GOOGLE_REDIRECT_URI": ORIGIN + "/api/google/callback",
        "ORBIT_GOOGLE_APP_ID": "123", "ORBIT_GOOGLE_PICKER_KEY": "fixture",
        "ORBIT_GOOGLE_TOKEN_KEY": Fernet.generate_key().decode(),
    }):
        from server.app import app
        from server import google_link as gl
        from server.db import get_db
        with TestClient(app, base_url=ORIGIN) as c, sync_playwright() as pw, closing(
            pw.chromium.launch(channel="chrome", args=["--disable-background-networking",
                                                       "--host-resolver-rules=MAP * ~NOTFOUND"])
        ) as browser:
            csrf = c.post("/api/auth/demo").json()["csrf"]
            c.headers["X-Orbit-CSRF"] = csrf
            user = c.get("/api/me").json()["user"]
            os.environ["ORBIT_DEMO"] = "0"
            for w, h in [(390, 844), (1440, 900), (430, 860), (1120, 860)]:
                for locale, color in [("zh", "light"), ("en", "dark"), ("zh", "dark"), ("en", "light")]:
                    with get_db() as db:
                        gl.save(db, {"user": user, "csrf": csrf}, "files",
                                {"sub": "fixture", "email": "never-share@example.invalid"},
                                {"access_token": "never-share-orbit", "scope": gl.SCOPE+gl.SCOPES["files"],
                                 "expiry": gl.now()+3600}, 0, False)
                    verify(browser, c, w, h, locale, color)
