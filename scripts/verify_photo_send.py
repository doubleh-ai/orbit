"""Exercise pending photo sends against disposable Orbit servers. Never contact a model."""

from contextlib import closing
import json
import os
from pathlib import Path
import tempfile
from urllib.parse import unquote, urlsplit

from playwright.sync_api import expect, sync_playwright

from verify_assistant_tools import PNG
from verify_draft_handoff import FULL
from verify_history_sync import register
from verify_workspace_sync import ROOT, server


def exercise(ctx, origin, width, locale, recovery, sibling_case=None):
    mobile = width < 500
    api = register(ctx, origin, f"photos{width}", locale)
    api("me/preferences", "PATCH", skin="companion" if locale == "zh" else "minimal",
        theme="light" if mobile else "dark")
    page = ctx.new_page()
    page.set_default_timeout(5000)
    errors, sent, held, receipts = [], [], {}, {}
    page.on("pageerror", lambda exc: errors.append(str(exc)))

    def intercept(route):
        req = route.request
        path = urlsplit(req.url).path
        if req.url.startswith(origin + "/"):
            if path == "/api/chat/attachments" and req.method == "PUT":
                name = json.loads(unquote(req.headers["x-orbit-upload-meta"]))["filename"]
                # Complete the real local write, then control only when the browser sees it.
                response = route.fetch()
                assert response.ok, (name, response.status)
                receipt = req.headers["x-orbit-upload-id"], response.json()["id"]
                assert name not in held and receipts.setdefault(name, receipt) == receipt, name
                held[name] = route, response
                return
            if path == "/api/chat/stream" and req.method == "POST":
                sent.append(req.post_data_json)
                packet = dict(type="done", messages=[], action_results=[],
                              engine={"mode": "local_planner", "label": {"en": "Demo", "zh": "演示"}})
                if sibling_case == "receipt":
                    held["ack"] = route, packet
                    return
                return route.fulfill(content_type="text/event-stream", body="data: " + json.dumps(packet) + "\n\n")
            if req.method == "GET" and not path.startswith("/api/audio"):
                return route.continue_()
        errors.append((req.method, path))
        route.abort()

    ctx.route("**/*", intercept)
    page.goto(origin + "/#triage", wait_until="domcontentloaded")
    area = page.locator(".dock-composer")
    field = area.locator("textarea")
    send = area.locator(".dock-send-circle")
    cancel = area.locator(".dock-stop-btn")
    tiles = area.locator(".attachment-tile")

    def press(button):
        button.tap() if mobile else button.click()

    def choose(*names, buffers=None):
        press(area.locator(".dock-more-btn"))
        picker = area.locator(".dock-attach-btn:not(.dock-camera-btn) input")
        expect(picker).to_be_enabled()
        with page.expect_file_chooser() as selection:
            press(picker)
        # A camera original can be larger than the PDF limit and still fit after
        # JPEG normalization. A re-selection gives us a new File each time.
        selection.value.set_files([{
            "name": name, "mimeType": "image/png",
            "buffer": buffers[i] if buffers else PNG + bytes(12 * 1024 * 1024) if name == "camera.jpg" else PNG,
        } for i, name in enumerate(names)])

    def wait_for(*names):
        for _ in range(200):
            if all(name in held for name in names):
                return
            page.wait_for_timeout(20)
        raise AssertionError((names, list(held), errors))

    def release(name, fail=False):
        wait_for(name)
        route, response = held.pop(name)
        if fail:
            route.fulfill(status=422, json={"detail": "simulated upload failure"})
        else:
            route.fulfill(response=response)

    def submit():
        expect(send).to_be_enabled()
        if mobile:
            send.tap()
        else:
            field.press("Enter")
        expect(cancel).to_be_visible()
        expect(cancel).to_have_accessible_name("图片传完后发送，点此取消发送" if locale == "zh"
                                               else "Sending after upload. Cancel send")

    press(page.locator(".perch-stage:visible").first)
    expect(field).to_be_editable()
    if sibling_case:
        # A finished uploading. B saves newer edits while storage events are
        # unavailable. Check both the outgoing request and the durable draft.
        saved = ".chat-destination [role=status][title]"
        initial = ["allow.png", "withdraw.png"]
        if sibling_case == "remove":
            initial.insert(1, "also-remove.png")
        field.fill("First version")
        choose(*initial)
        for name in initial:
            release(name)
        expect(area.locator('.attachment-tile[data-state="done"]')).to_have_count(len(initial))
        expect(area.locator(saved)).to_be_attached()
        other = ctx.new_page()
        other.goto(origin + "/#triage", wait_until="domcontentloaded")
        other.evaluate(FULL)
        press(other.locator(".perch-stage:visible").first)
        another = other.locator(".dock-composer")
        expect(another.locator("textarea")).to_have_value("First version")
        expect(another.locator(".attachment-tile")).to_have_count(len(initial))
        if sibling_case == "receipt":
            # A submitted the original version before B edited it.
            press(send)
            wait_for("ack")
        caption = "First version" if sibling_case == "files" else "Edited elsewhere"
        another.locator("textarea").fill(caption)
        press(another.locator(".upload-job-x").last)
        expect(another.locator(".attachment-tile")).to_have_count(len(initial) - 1)
        expect(another.locator(saved)).to_be_attached()
        page.bring_to_front()
        expected = ["allow.png"]

        if sibling_case == "receipt":
            route, packet = held.pop("ack")
            route.fulfill(content_type="text/event-stream", body="data: " + json.dumps(packet) + "\n\n")
            expected = []
        elif sibling_case == "append":
            choose("extra.png")
            release("extra.png")
            expected.append("extra.png")
        elif sibling_case == "remove":
            press(area.locator('.attachment-tile[aria-label^="also-remove.png"] .upload-job-x'))
        else:
            if sibling_case == "read-error":
                # A failed reconciliation must not grant permission to send.
                page.evaluate("""() => {
                    const open = IDBDatabase.prototype.transaction;
                    window.failures = 0;
                    IDBDatabase.prototype.transaction = function(name, mode) {
                        if (this.name === 'orbit-chat-drafts' && mode === 'readonly') {
                            ++window.failures;
                            throw new DOMException('Test read failure', 'UnknownError');
                        }
                        return open.apply(this, arguments);
                    };
                    window.restoreDraftReads = () => { IDBDatabase.prototype.transaction = open };
                }""")
                press(send)
                page.wait_for_function("window.failures || !document.querySelector('.attachment-tile')")
                expect(send).to_be_enabled()
                assert page.evaluate("window.failures") and not sent, sent
                page.evaluate("window.restoreDraftReads()")
            # The first successful read reveals the changed draft. It must
            # take another explicit press to approve that new version.
            press(send)
        expect(field).to_have_value(caption)
        expect(tiles).to_have_count(len(expected))
        for i, name in enumerate(expected):
            expect(tiles.nth(i)).to_have_attribute("data-state", "done")
            assert tiles.nth(i).get_attribute("aria-label").startswith(name)
        expect(area.locator(saved)).to_be_attached()
        expect(send).to_be_enabled()
        if sibling_case != "receipt":
            assert not sent, sent
            press(send)
            expect(field).to_have_value("")
            expect(tiles).to_have_count(0)
        else:
            assert len(sent) == 1
        other.reload(wait_until="domcontentloaded")
        if not another.locator("textarea").is_visible():
            press(other.locator(".perch-stage:visible").first)
        expect(another.locator("textarea")).to_be_editable()
        expect(another.locator("textarea")).to_have_value(caption if sibling_case == "receipt" else "")
        expect(another.locator(".attachment-tile")).to_have_count(0)
        names = initial if sibling_case == "receipt" else expected
        assert len(sent) == 1 and sent[0]["attachment_ids"] == [receipts[name][1] for name in names], sent
        assert sent[0]["message"] == ("First version" if sibling_case == "receipt" else caption)
        assert not held and not errors, (held, errors)
        print(width, sibling_case, "OK", flush=True)
        return

    if not recovery:
        starters = page.locator(".starter-pills")
        expect(starters).to_be_visible()
        field.focus()
        initial = field.bounding_box()
        field.fill("Draft")
        expect(starters).to_be_hidden()
        expect(field).to_be_focused()
        assert abs(field.bounding_box()["y"] - initial["y"]) < 1
        field.fill("")
        expect(starters).to_be_visible()
        camera_name = "camera.jpg" if width in (390, 1440) else "d.png"
        for caption, names in (("Read in order", ["a.png", "b.png", "c.png"]), ("", [camera_name, "e.png"])):
            before = len(sent)
            field.fill(caption)
            choose(*names[:2])
            wait_for(*names[:2])
            if len(names) == 3:
                choose(names[2])  # + remains usable even with both transfer slots occupied.
            expect(tiles).to_have_count(len(names))
            expect(starters).to_be_hidden()
            submit()
            # A full or partially filled outbox must reject the whole excess
            # batch, regardless of how it came in. The original send is intact.
            if len(names) == 2:
                # Re-selection also works without SubtleCrypto on a local preview.
                if width in (430, 1120):
                    page.evaluate("Object.defineProperty(crypto, 'subtle', {value: undefined, configurable: true})")
                choose(names[0])
                if width in (430, 1120):
                    page.evaluate("delete crypto.subtle")
                expect(tiles).to_have_count(2)
                expect(cancel).to_be_visible()
                choose("too-many-1.png", "too-many-2.png")
                expect(tiles).to_have_count(2)
                expect(cancel).to_be_visible()
            for source in ("paste", "drop"):
                field.evaluate("""(field, [source, count]) => {
                    const data = new DataTransfer();
                    for (let i = 0; i < count; i++)
                        data.items.add(new File(['photo'], 'extra' + i + '.png', {type: 'image/png'}));
                    const init = { bubbles: true, cancelable: true };
                    const event = source === 'drop'
                        ? new DragEvent(source, {...init, dataTransfer: data})
                        : new ClipboardEvent(source, {...init, clipboardData: data});
                    if (field.dispatchEvent(event)) throw Error('unhandled ' + source);
                }""", [source, 4 - len(names)])
                expect(cancel).to_be_visible()
                expect(tiles).to_have_count(len(names))
                expect(field).to_have_value(caption)
            # A clipboard caption must not land on an incomplete set or
            # disarm an already queued send when the photos would overflow.
            field.evaluate("""(field, count) => {
                const data = new DataTransfer();
                data.setData('text/plain', 'Unrelated caption');
                for (let i = 0; i < count; i++)
                    data.items.add(new File(['photo'], 'overflow' + i + '.png', {type: 'image/png'}));
                if (field.dispatchEvent(new ClipboardEvent('paste',
                    {bubbles: true, cancelable: true, clipboardData: data}))) throw Error('partial paste');
            }""", 4 - len(names))
            expect(field).to_have_value(caption)
            expect(tiles).to_have_count(len(names))
            expect(cancel).to_be_visible()
            if len(names) == 3:
                # The server saved b, but its acknowledgement failed. No second
                # send tap or duplicate original should be required on retry.
                original = receipts[names[1]]
                held.pop(names[1])[0].fulfill(status=503, json={"detail": "unavailable"})
                wait_for(names[1])
                assert receipts[names[1]] == original and len(sent) == before
                expect(cancel).to_be_visible()
            for i, name in enumerate(names[1:], 1):
                release(name)
                expect(tiles.nth(i)).to_have_attribute("data-state", "done")
                expect(cancel).to_be_visible()
                assert len(sent) == before, "Sent before all receipts arrived"
            with page.expect_request(origin + "/api/chat/stream"):
                release(names[0])
            expect(tiles).to_have_count(0)
            expect(cancel).to_be_hidden()
            expect(field).to_have_value("")
            assert len(sent) == before + 1 and sent[-1]["message"] == caption, sent
            ids = [receipts[name][1] for name in names]
            assert len(set(ids)) == len(names) and sent[-1]["attachment_ids"] == ids, sent

        for case in ("cancel", "edit", "remove", "pause", "failure", "leave", "add"):
            caption = "Keep " + case
            field.fill(caption)
            first, second = f"{case}-1.png", f"{case}-2.png"
            choose(first, second)
            wait_for(first, second)
            submit()
            if case == "cancel":
                press(cancel)
            elif case == "leave":
                page.evaluate("""() => {
                  window.dispatchEvent(new Event('pagehide'));
                  window.dispatchEvent(new Event('pageshow'));
                }""")
            elif case == "edit":
                field.fill(caption + " edited")
            elif case == "remove":
                press(tiles.first.locator(".upload-job-x"))
                expect(tiles).to_have_count(1)
            elif case == "add":
                choose("added.png")
                expect(tiles).to_have_count(3)
            elif case == "pause":
                press(tiles.first.locator(".upload-job-action"))
                expect(tiles.first).to_have_attribute("data-state", "paused")
            else:
                release(first, fail=True)
                expect(tiles.first).to_have_attribute("data-state", "failed")
            expect(cancel).to_be_hidden()
            if case == "edit":
                field.fill(caption)  # Even undoing an edit must not silently re-arm Send.
            if case != "failure":
                release(first)
            release(second)
            if case == "add":
                release("added.png")
            expect(tiles.last).to_have_attribute("data-state", "done")
            if case in ("pause", "failure"):
                press(tiles.first.locator(".upload-job-action"))
                release(first)
            expect(area.locator('.attachment-tile[data-state="done"]')).to_have_count({"remove": 1, "add": 3}.get(case, 2))
            expect(send).to_be_enabled()
            page.wait_for_timeout(150)
            expect(field).to_have_value(caption)
            assert len(sent) == 2 and not held, (case, sent, list(held))
            for _ in range(tiles.count()):
                press(tiles.last.locator(".upload-job-x"))
            expect(tiles).to_have_count(0)
        print(width, "ordered sends, lost receipt, caption, images only, edit, pause, retry and leave OK", flush=True)
        return

    # A queued third photo can be paused before the first free slot, then
    # resumed independently. Its upload must not begin on slot release.
    choose("a.png", "b.png", "waiting.png")
    wait_for("a.png", "b.png")
    waiting_tile = tiles.last
    expect(waiting_tile).to_have_attribute("data-state", "queued")
    action = waiting_tile.locator(".upload-job-action")
    expect(action).to_be_enabled()
    submit()
    press(action)
    expect(waiting_tile).to_have_attribute("data-state", "paused")
    expect(cancel).to_be_hidden()
    release("b.png")
    expect(tiles.nth(1)).to_have_attribute("data-state", "done")
    assert "waiting.png" not in receipts
    # Adding a replacement alongside the same photo must respect the pause.
    press(tiles.nth(1).locator(".upload-job-x"))
    choose("waiting.png", "instead.png")
    expect(tiles).to_have_count(3)
    wait_for("instead.png")
    expect(tiles.nth(1)).to_have_attribute("data-state", "paused")
    assert "waiting.png" not in receipts
    release("instead.png")
    press(tiles.nth(1).locator(".upload-job-action"))
    wait_for("waiting.png")
    release("waiting.png")
    release("a.png")
    expect(area.locator('.attachment-tile[data-state="done"]')).to_have_count(3)
    assert not sent and not held
    for _ in range(3):
        press(tiles.last.locator(".upload-job-x"))
    expect(tiles).to_have_count(0)

    # Both slots are full after a failure. A retry must acknowledge the tap
    # immediately, yet remain cancellable before it transmits any bytes.
    choose("retry.png", "busy.png", "next.png")
    wait_for("retry.png", "busy.png")
    release("retry.png", fail=True)
    wait_for("next.png")
    expect(tiles.first).to_have_attribute("data-state", "failed")
    retry = tiles.first.locator(".upload-job-action")
    press(retry)
    expect(tiles.first).to_have_attribute("data-state", "retrying")
    assert set(held) == {"busy.png", "next.png"}
    press(retry)
    expect(tiles.first).to_have_attribute("data-state", "paused")
    press(retry)
    expect(tiles.first).to_have_attribute("data-state", "retrying")
    release("busy.png")
    wait_for("retry.png")
    release("next.png")
    release("retry.png")
    expect(area.locator('.attachment-tile[data-state="done"]')).to_have_count(3)
    assert not errors and not sent and not held, (errors, sent)
    for _ in range(3):
        press(tiles.last.locator(".upload-job-x"))
    expect(tiles).to_have_count(0)

    # The user can retry just the failed photo and send in a single action.
    # A second failure must stop again, with no repeat PUT for the other photo.
    field.fill("Retry and send")
    choose("unstable.png", "ready.png")
    wait_for("unstable.png", "ready.png")
    release("ready.png")
    for _ in range(2):
        submit()
        wait_for("unstable.png")
        held.pop("unstable.png")[0].fulfill(status=507, json={"detail": "storage unavailable"})
        expect(tiles.first).to_have_attribute("data-state", "failed")
        expect(cancel).to_be_hidden()
        expect(tiles.last).to_have_attribute("data-state", "done")
        expect(send).to_have_accessible_name("重试失败的照片并发送" if locale == "zh" else "Retry failed photos and send")
        assert not held and not sent
    submit()
    with page.expect_request(origin + "/api/chat/stream"):
        release("unstable.png")
    expect(tiles).to_have_count(0)
    assert len(sent) == 1 and sent[0]["attachment_ids"] == [receipts[n][1] for n in ("unstable.png", "ready.png")]

    # Offline and restored drafts require an explicit user action. One Send
    # starts only the missing photos without disturbing any in-flight upload.
    saved = area.locator('.chat-destination [role=status][title]')
    waiting = area.locator('.attachment-tile[data-state=queued]')
    # Two camera files may have the same name and size. Compare through
    # the last chunk, including within a single selection, before coalescing.
    ctx.set_offline(True)
    expect(area.locator(".chat-destination small")).to_be_visible()
    prefix = PNG + bytes(530_000)
    choose("same.png", "same.png", "same.png", buffers=(prefix + b"a", prefix + b"b", prefix + b"a"))
    expect(waiting).to_have_count(2)
    for _ in range(2):
        press(tiles.last.locator(".upload-job-x"))
    expect(tiles).to_have_count(0)
    assert not held
    print(width, "same name and size, two different tails preserved, exact repeat ignored", flush=True)

    for restored in (False, True):
        before = len(sent)
        caption = "Reopened" if restored else "Offline"
        first, second, third = names = [f"{caption}-{i}.png" for i in range(3)]
        field.fill(caption)
        ctx.set_offline(True)
        expect(area.locator(".chat-destination small")).to_be_visible()
        choose(*names)
        expect(waiting).to_have_count(3)
        expect(saved).to_be_attached()
        expect(send).to_be_disabled()
        ctx.set_offline(False)
        expect(area.locator(".chat-destination small")).to_be_hidden()
        expect(send).to_be_enabled()
        assert not held and len(sent) == before, "Reconnection alone must not transmit a draft"
        if restored:
            page.reload(wait_until="domcontentloaded")
            if not field.is_visible():
                press(page.locator(".perch-stage:visible").first)
            expect(field).to_have_value(caption)
            expect(waiting).to_have_count(3)
            expect(send).to_be_enabled()
            assert not held and len(sent) == before
            press(tiles.first.locator(".upload-job-action"))
            wait_for(first)
            expect(tiles.nth(1).locator(".upload-job-action")).to_be_enabled()
            assert list(held) == [first], "Starting one tile should not implicitly upload the rest"
        submit()
        wait_for(first, second)
        assert third not in held
        release(second)
        wait_for(third)
        release(third)
        expect(tiles.last).to_have_attribute("data-state", "done")
        assert len(sent) == before
        release(first)
        expect(tiles).to_have_count(0)
        expect(field).to_have_value("")
        assert len(sent) == before + 1 and sent[-1]["message"] == caption
        assert sent[-1]["attachment_ids"] == [receipts[name][1] for name in names]

    # Simulate another tab with no storage event (quota exhausted). Its edits
    # must win even if two upload responses arrive back-to-back.
    before = len(sent)
    field.fill("First version")
    choose("shared.png", "remove.png")
    wait_for("shared.png", "remove.png")
    expect(saved).to_be_attached()
    submit()
    other = ctx.new_page()
    other.goto(origin + "/#triage", wait_until="domcontentloaded")
    other.evaluate(FULL)
    press(other.locator(".perch-stage:visible").first)
    another = other.locator(".dock-composer")
    expect(another.locator("textarea")).to_have_value("First version")
    expect(another.locator(".attachment-tile")).to_have_count(2)
    another.locator("textarea").fill("Updated elsewhere")
    press(another.locator(".upload-job-x").last)
    expect(another.locator(".attachment-tile")).to_have_count(1)
    expect(another.locator(".chat-destination [role=status][title]")).to_be_attached()
    release("shared.png")
    release("remove.png")
    expect(field).to_have_value("Updated elsewhere")
    expect(tiles).to_have_count(1)
    expect(tiles).to_have_attribute("data-state", "done")
    expect(cancel).to_be_hidden()
    expect(send).to_be_enabled()
    expect(saved).to_be_attached()
    other.reload(wait_until="domcontentloaded")
    if not another.locator("textarea").is_visible():
        press(other.locator(".perch-stage:visible").first)
    expect(another.locator("textarea")).to_have_value("Updated elsewhere")
    expect(another.locator(".attachment-tile")).to_have_count(1)
    other.close()
    assert len(sent) == before and not held and not errors, (sent, held, errors)
    print(width, "offline, restore, parallel and stale receipts OK", flush=True)


def main():
    dist = Path(os.environ.get("ORBIT_ACCEPTANCE_DIST", ROOT / "web/dist"))
    with sync_playwright() as pw, closing(pw.chromium.launch(channel="chrome", headless=True,
            args=["--disable-background-networking", "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1"])) as browser:
        for width, height, locale in ((1440, 900, "en"), (390, 844, "zh"), (1120, 860, "zh"), (430, 860, "en")):
            # Separate accounts keep both flows within the real upload quota.
            conflicts = ("send", "files", "append", "remove", "read-error", "receipt") if width in (390, 1440) else ()
            for flow in (True, False, *conflicts):
                with tempfile.TemporaryDirectory() as temp, server(dist, Path(temp)) as origin, closing(browser.new_context(
                        viewport={"width": width, "height": height}, is_mobile=width < 500, has_touch=width < 500,
                        service_workers="block", locale=locale, reduced_motion="reduce")) as ctx:
                    exercise(ctx, origin, width, locale, flow is True, flow if isinstance(flow, str) else None)


if __name__ == "__main__":
    main()
