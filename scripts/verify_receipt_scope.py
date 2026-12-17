"""Receipt banners after a second member changes a record or authorization.

Both accounts, ledger data and the recovery references are disposable. Simulate
an interrupted submit by making a real create request then seeding only its
opaque reference. Push a refresh event so the original tab stays mounted.
"""
from contextlib import closing
from datetime import date, timedelta
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import uuid

from playwright.sync_api import expect, sync_playwright

from verify_history_sync import register
from verify_ledger_history import populate
from verify_workspace_sync import ROOT, server


def exercise(browser, origin, db, width, height):
    mobile = width < 500
    lang = "zh" if mobile else "en"
    username = f"reviewer{width}"
    host = f"owner{width}"
    output = os.getenv("ORBIT_ACCEPTANCE_DIR")
    if output:
        Path(output).mkdir(parents=True, exist_ok=True)
    ctx = browser.new_context(viewport={"width": width, "height": height}, is_mobile=mobile,
                              has_touch=mobile, service_workers="block", reduced_motion="reduce",
                              locale="zh-CN" if mobile else "en-US")
    other = browser.new_context(service_workers="block")
    client = register(ctx, origin, username, lang)
    owner = register(other, origin, host, lang)
    client("me/preferences", "PATCH", skin="companion" if mobile else "minimal", theme="light" if mobile else "dark")
    user = client("me")
    uid = user["user"]["id"]
    session = hashlib.sha256(("orbit/save/v1/" + user["csrf"] + "/").encode()).hexdigest()
    start = date.fromisoformat(client("state")["today"])
    writes, errors, reads, results = [], [], [], {}
    hold, deferred = False, []

    def guard(route):
        req = route.request
        path = req.url.removeprefix(origin + "/api/")
        if not req.url.startswith(origin + "/"):
            return route.abort()
        if path == "creation-receipts/status":
            assert set(req.post_data_json) <= {"request_id", "ledger_id"}
            reads.append(req.post_data_json["request_id"])
            if hold:
                deferred.append((route, route.fetch()))
                return
        elif req.method != "GET" and path.startswith(("ledgers/", "projects/", "tasks", "trips/")):
            writes.append(path)
            return route.abort()
        route.continue_()

    ctx.route("**/*", guard)
    # Control the timing of a state refresh. The browser reads real responses.
    ctx.add_init_script("window.EventSource=class {constructor(){window.stream=this} close(){} }")
    page = ctx.new_page()
    page.set_default_timeout(5000)
    page.on("pageerror", lambda err: errors.append(str(err)))
    page.goto(origin + "/#triage", wait_until="domcontentloaded")
    expect(page.locator(".topbar")).to_be_visible()
    banner = page.locator(".save-recovery")

    def capture(label):
        if output:
            page.screenshot(path=Path(output) / f"{width}-{label}.png", animations="disabled")

    def mark(label, passed):
        results[label] = bool(passed)
        print(width, label, "PASS" if passed else "FAIL", flush=True)
        if not passed:
            capture(label)

    def refresh():
        with page.expect_response("**/api/state*") as event:
            page.evaluate("stream.onmessage(new MessageEvent('message',{data:JSON.stringify({revision:-1})}))")
        assert event.value.ok
        page.wait_for_timeout(150)

    def show(kind, rid, book=None):
        ref = dict(kind=kind, id=rid, session=session, signature=hashlib.sha256(rid.encode()).hexdigest())
        if book is not None:
            ref["book"] = book
        page.evaluate("""ref=>{
            for (const k of Object.keys(localStorage)) if(k.startsWith("orbit.save.pending.")) localStorage.removeItem(k);
            ref.at=Date.now();
            localStorage.setItem("orbit.save.pending."+ref.id,JSON.stringify(ref));
        }""", ref)
        reads.clear()
        page.reload(wait_until="domcontentloaded")
        if not hold:
            expect(banner).to_have_attribute("data-result", "saved")
            expect(banner).to_have_attribute("data-kind", kind)
        page.wait_for_timeout(190)

    def check_after(label, rid, secret, expected):
        for _ in range(18):
            if banner.count() and banner.get_attribute("data-result") == expected:
                break
            page.wait_for_timeout(40)
        mark(label, banner.count() and banner.get_attribute("data-result") == expected
             and secret not in banner.inner_text() and not banner.locator("button").filter(has_text="Open").count())
        mark(label + "-reference", page.evaluate("rid=>!!localStorage.getItem('orbit.save.pending.'+rid)", rid))
        mark(label + "-bounded-checks", len(reads) <= 2)
        capture(label + "-after")

    def new_book():
        lid = owner("ledgers", "POST", kind="shared", name="Test book")["id"]
        path = f"ledgers/{lid}"
        owner(path + "/participants", "POST", username=username, role="editor")
        return lid, path

    # An older valid snapshot can arrive before the first receipt. No negative
    # verdict until a fresh workspace has had the chance to include the new book.
    old_state = client("state")
    lid, path = new_book()
    rid = str(uuid.uuid4())
    title = "RecentGrant"
    client(path + "/entries", "POST", title=title, amount=10, payer_key=username, request_id=rid)
    page.route("**/api/state*", lambda route: route.fulfill(json=old_state), times=1)
    page.add_init_script("""window.premature=false;
      new MutationObserver(()=>{
        const badge=document.querySelector('.save-recovery');
        if (badge && ['removed','unavailable'].includes(badge.dataset.result)) window.premature=true;
      }).observe(document,{childList:true,subtree:true,attributes:true,attributeFilter:['data-result']});""")
    show("ledger", rid, lid)
    expect(banner).to_contain_text(title)
    mark("no-false-first-load-denial", not page.evaluate("window.premature") and len(reads) <= 2)

    # A missing row in a bounded ledger preview does not mean it was deleted.
    lid, path = new_book()
    populate(db, lid, uid, username)
    rid = str(uuid.uuid4())
    title = "ArchivePrivate"
    eid = client(path + "/entries", "POST", title=title, amount=70, payer_key=username,
                 spent_date="2023-01-01", request_id=rid)["id"]
    book = next(b for b in client("state")["ledgers"] if b["id"] == lid)
    assert eid not in [e["id"] for e in book["entries"]]
    show("ledger", rid, lid)
    expect(banner).to_contain_text(title)
    owner("ledgers", "POST", name="Another", kind="personal")
    refresh()
    mark("archive-visible-on-unrelated-change", title in banner.inner_text() and reads == [rid])
    entry = path + "/entries/" + str(eid)
    owner(entry + "?version=" + owner(entry)["version"], "DELETE")
    refresh()
    check_after("archive-deleted", rid, title, "removed")

    # Both ordinary ledger entries and settlements use ledger-scoped request IDs.
    # Refund IDs are generic, but the checked result still names a ledger.
    for kind in ("ledger", "refund", "settlement"):
        lid, path = new_book()
        rid = str(uuid.uuid4())
        title = "Private" + kind
        if kind == "refund":
            eid = client(path + "/entries", "POST", title=title, amount=30, payer_key=username)["id"]
            client(path + f"/entries/{eid}/refund", "POST", amount=5, request_id=rid)
        else:
            client(path + "/entries", "POST", title=title, amount=30, payer_key=username,
                   beneficiaries=[host], entry_type="settlement" if kind == "settlement" else "expense", request_id=rid)
        show(kind, rid, None if kind == "refund" else lid)
        expect(banner).to_contain_text(title)
        owner(path + "/participants/" + username, "DELETE")
        if kind == "ledger":
            owner(path + "/participants", "POST", username=username, role="viewer")
        refresh()
        check_after(kind + "-revoked", rid, title, "unavailable")
        if kind == "ledger":
            # Regaining write access allows a read-only manual recheck.
            owner(path + "/participants/" + username, "DELETE")
            owner(path + "/participants", "POST", username=username, role="editor")
            refresh()
            retry = banner.locator("button").first
            retry.tap() if mobile else retry.click()
            expect(banner).to_contain_text(title)
            mark("manual-recheck-after-grant", reads == [rid, rid])

    for kind in ("task", "tripTodo"):
        trip = kind == "tripTodo"
        project = owner("projects", "POST", domain="trip" if trip else "work", name="Shared",
                        start_date=start.isoformat(), end_date=(start + timedelta(days=5)).isoformat())["id"]
        members = f"projects/{project}/members"
        owner(members, "POST", username=username, role="editor")
        title = "Private" + kind
        rid = str(uuid.uuid4())
        if trip:
            client(f"trips/{project}/todos", "POST", title=title, request_id=rid)
        else:
            client("tasks", "POST", project_id=project, title=title, request_id=rid)
        show(kind, rid)
        expect(banner).to_contain_text(title)
        owner(members + "/" + username, "DELETE")
        refresh()
        check_after(kind + "-revoked", rid, title, "unavailable")

    # A successful response can still be in flight when permissions change.
    lid, path = new_book()
    rid = str(uuid.uuid4())
    title = "PrivateDelayed"
    client(path + "/entries", "POST", title=title, amount=10, payer_key=username, request_id=rid)
    hold = True
    show("ledger", rid, lid)
    assert len(deferred) == 1 and deferred[0][1].json()["status"] == "saved"
    hold = False
    owner(path + "/participants/" + username, "DELETE")
    refresh()
    page.evaluate("""() => {
      window.leak=false;
      new MutationObserver(()=>{
        if(document.querySelector('.save-recovery')?.textContent.includes('PrivateDelayed')) window.leak=true;
      }).observe(document.body,{childList:true,subtree:true,characterData:true});
    }""")
    route, response = deferred.pop()
    route.fulfill(response=response)
    check_after("late-revocation", rid, title, "unavailable")
    mark("no-transient-leak", not page.evaluate("window.leak"))
    mark("no-replay", not writes and not errors)
    if output:
        (Path(output) / f"{width}.json").write_text(json.dumps(dict(results=results, errors=errors, writes=writes), indent=2))
    ctx.close()
    other.close()
    return [k for k, ok in results.items() if not ok]


if __name__ == "__main__":
    dist = Path(os.getenv("ORBIT_ACCEPTANCE_DIST", ROOT / "web/dist"))
    with tempfile.TemporaryDirectory() as tmp, server(dist, Path(tmp)) as origin, sync_playwright() as pw, \
            closing(pw.chromium.launch(channel="chrome", args=["--disable-background-networking",
                    "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1"])) as browser, \
            closing(sqlite3.connect(Path(tmp) / "db/orbit.db")) as db:
        failures = {w: exercise(browser, origin, db, w, h) for w, h in ((1440, 900), (390, 844))}
        assert not any(failures.values()), failures
