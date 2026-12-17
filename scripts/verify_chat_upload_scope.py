"""Delay the attachment receipt in an isolated workspace. Never send the test files to a model."""
from contextlib import closing
import json
import os
import re
from pathlib import Path
import tempfile
from playwright.sync_api import expect, sync_playwright

from verify_assistant_tools import choose_files, PNG
from verify_attachment_review import PDF
from verify_history_sync import register
from verify_workspace_sync import ROOT, server


def exercise(ctx, origin, width, locale):
    mobile = width < 500
    zh = locale == "zh"
    api = register(ctx, origin, f"files{width}", locale)
    api("me/preferences", "PATCH", skin="companion" if zh else "minimal", theme="light" if mobile else "dark")
    page = ctx.new_page()
    page.set_default_timeout(4500)
    errors, ids, held, messages = [], [], {}, []
    sending = False
    pending_reply = []
    hold_reply = False

    def guard(route):
        request = route.request
        if sending and request.url == origin + "/api/chat/stream" and request.method == "POST":
            # Use real upload receipts and inspect the final client payload without calling a model.
            if hold_reply:
                pending_reply.append(route)
                return
            messages.append(request.post_data_json)
            packet = dict(type="done", messages=[], action_results=[],
                          engine={"mode": "local_planner", "label": {"en": "Demo", "zh": "演示"}})
            return route.fulfill(content_type="text/event-stream", body="data: " + json.dumps(packet) + "\n\n")
        if not request.url.startswith(origin + "/") or request.url.endswith("/api/chat/stream"):
            errors.append(request.method)
            return route.abort()
        if request.url.endswith("/api/chat/attachments") and request.method == "PUT":
            ids.append(request.headers["x-orbit-upload-id"])
            response = route.fetch()
            assert response.ok, response.status
            name = response.json()["filename"]
            assert name not in held, f"Concurrent duplicate: {name}"
            held[name] = (route, response)
            return
        route.continue_()

    def press(el):
        el.tap() if mobile else el.click()

    page.on("pageerror", lambda exc: errors.append(str(exc)))
    page.route("**/*", guard)
    page.goto(origin + "/#work", wait_until="domcontentloaded")
    area = page.locator(".dock-composer")
    field = area.locator("textarea")
    files = area.locator(".dock-attachments > li[data-state=done]")
    items = area.locator("ul.dock-attachments > li[data-state]")
    pending = area.locator(".dock-upload-job")
    close = page.locator(".dock-back-btn:visible, .dock-close-btn:visible").first
    first, second = "Review order", "Check inventory"
    tasks = page.locator(".work-task")

    def snapshot(label):
        if folder := os.getenv("ORBIT_ACCEPTANCE_DIR"):
            path = Path(folder) / f"{width}-chat-upload-{label}.png"
            path.parent.mkdir(exist_ok=True, parents=True)
            page.screenshot(path=path, animations="disabled")

    def ask(title):
        if mobile and area.is_visible():
            press(close)
        press(tasks.filter(has_text=title).first)
        press(page.locator(".work-task-drawer").get_by_role("button", name="交给伙伴" if zh else "Ask about this task"))
        expect(page.locator(".chat-destination")).to_contain_text(title)
        expect(field).to_be_editable()

    def attach(*names):
        choose_files(page, [{**PDF, "name": name} if name.endswith(".pdf")
                            else {"name": name, "mimeType": "image/png", "buffer": PNG} for name in names])
        expect(pending.first).to_be_visible()
        return wait_for_upload(names[0])

    def wait_for_upload(name):
        for _ in range(150):
            if name in held:
                return held.pop(name)
            page.wait_for_timeout(20)
        raise AssertionError(f"Upload not received: {name}")

    def check_row(*names):
        expect(items).to_have_count(len(names))
        expect(area.locator(".dock-upload-controls:visible, .dock-upload-jobs:visible")).to_have_count(0)
        expect(area).not_to_contain_text("24 小时" if zh else "24 hours")
        for i, name in enumerate(names):
            item = items.nth(i)
            expect(item).to_have_attribute("aria-label", re.compile(re.escape(name)))
            expect(item).to_have_attribute("title", re.compile(re.escape(name)))
            expect(item).to_be_in_viewport(ratio=0.98)
            expect(item.locator(".upload-job-x")).to_be_in_viewport(ratio=0.98)
            action = item.locator("button.upload-job-action")
            expect(action).to_be_in_viewport(ratio=0.98)
            if name.endswith(".png"):
                expect(action.locator("img")).to_have_count(1)
                expect(action).to_have_text("")
                expect(action.locator("svg:not(.upload-ring)")).to_have_count(0)
        # On mobile the entire dock slides into view. Read all rectangles
        # on the same animation frame, with CSS pixel dimensions from DOMRect.
        layout = items.evaluate_all("""els => els.map(tile => [
            tile.getBoundingClientRect().toJSON(),
            tile.querySelector('.upload-job-x').getBoundingClientRect().toJSON(),
            tile.querySelector('.upload-job-action').getBoundingClientRect().toJSON()
        ])""")
        assert len(layout) == len(names)
        for i, (box, remove, center) in enumerate(layout):
            if i:
                previous = layout[i-1][0]
                assert abs(box["y"] - previous["y"]) < 2 and box["x"] >= previous["right"] - 1, layout
            assert min(remove["width"], remove["height"]) >= 44, remove
            assert min(center["width"], center["height"]) >= 40, center
            assert remove["x"] + remove["width"] / 2 > box["x"] + box["width"] / 2, layout
            assert remove["y"] + remove["height"] / 2 < box["y"] + box["height"] / 2, layout
        assert area.evaluate("el => el.scrollWidth <= el.clientWidth + 1")

    for title in (first, second):
        quick = page.locator(".proj-quick-add input")
        quick.fill(title)
        quick.press("Enter")
        expect(tasks.filter(has_text=title)).to_be_visible()
    task_id = tasks.filter(has_text=first).first.get_attribute("data-task-id")
    ask(first)
    field.fill("First task only")
    route, response = attach("order.png")
    expect(pending.locator(".upload-job-action")).to_be_enabled()
    ask(second)
    prior = field.input_value()
    field.fill("Second task only")
    route.fulfill(response=response)
    expect(pending).to_have_count(0)
    page.wait_for_timeout(150)
    assert not prior, "Task B inherited task A text"
    expect(files).to_have_count(0)
    expect(field).to_have_value("Second task only")
    ask(first)
    expect(files).to_have_count(1)
    expect(field).to_have_value("First task only")
    page.reload(wait_until="domcontentloaded")
    ask(first)
    expect(files).to_have_count(1)
    expect(field).to_have_value("First task only")
    ask(second)
    expect(files).to_have_count(0)
    expect(field).to_have_value("Second task only")

    # The server committed the first file, the second must not start until requested.
    route, response = attach("stock.png", "queued.pdf")
    expect(pending).to_have_count(2)
    check_row("stock.png", "queued.pdf")
    expect(pending.first).to_have_attribute("data-state", re.compile(r"^(uploading|processing)$"))
    expect(pending.first.locator(".upload-ring-value")).to_have_count(1)
    pause = pending.first.locator(".upload-job-action")
    expect(pause).to_be_in_viewport()
    expect(pending.last).to_have_attribute("data-state", "queued")
    assert len(ids) == 2, ids
    snapshot("pending")
    press(pending.last.locator(".upload-job-x"))
    expect(pending).to_have_count(1)
    press(pause)
    expect(pending.first).to_have_attribute("data-state", "paused")
    retry = pending.first.locator(".upload-job-action")
    expect(retry).to_be_enabled()
    expect(area.locator(".dock-send-circle")).to_be_disabled()
    route.fulfill(response=response)
    expect(files).to_have_count(0)
    assert len(ids) == 2, ids
    check_row("stock.png")
    snapshot("paused")
    with page.expect_response(origin + "/api/chat/attachments") as actual:
        press(retry)
        again, reply = wait_for_upload("stock.png")
        expect(pending.first).to_have_attribute("data-state", "retrying")
        ring = pending.first.locator(".upload-ring[data-moving] path.upload-ring-value")
        expect(ring).to_have_attribute("pathLength", "100")
        light = pending.first.locator(".upload-ring-light")
        if page.evaluate("matchMedia('(prefers-reduced-motion: reduce)').matches"):
            expect(light).to_be_hidden()
            assert not ring.evaluate("el => el.getAnimations().length")
        else:
            expect(light).to_be_visible()
            for part in (ring, light):
                assert part.evaluate("""async el => {
                  const start = getComputedStyle(el).strokeDashoffset;
                  for (let i = 0; i < 8; ++i) {
                    await new Promise(requestAnimationFrame);
                    if (getComputedStyle(el).strokeDashoffset !== start) return true;
                  }
                  return false;
                }"""), "Retry ring stalled"
        snapshot("retrying")
        again.fulfill(response=reply)
    assert actual.value.ok and actual.value.json()["url"] == response.json()["url"]
    assert ids[1] == ids[2] and len(ids) == 3, ids
    expect(files).to_have_count(1)
    check_row("stock.png")
    expect(pending).to_have_count(0)
    expect(area.locator(".dock-send-circle")).to_be_enabled()
    choose_files(page, {"name": "stock.png", "mimeType": "image/png", "buffer": PNG})
    page.wait_for_timeout(250)
    expect(files).to_have_count(1)
    assert len(ids) == 3, ids

    # The server received two files without either browser receipt. Removing
    # one must free just its slot while the other request is still outstanding.
    press(files.locator(".chat-remove.upload-job-x"))
    expect(items).to_have_count(0)
    names = ("remove.png", "keep-1.png", "keep-2.png")
    active = re.compile(r"^(uploading|processing)$")
    canceled, old = attach(*names)
    second_route, second_reply = wait_for_upload(names[1])
    assert len(ids) == 5, ids
    check_row(*names)
    expect(pending).to_have_count(3)
    for tile in (items.first, items.nth(1)):
        expect(tile).to_have_attribute("data-state", active)
    expect(items.last).to_have_attribute("data-state", "queued")
    snapshot("cancel-first")
    press(items.first.locator(".upload-job-x"))
    third_route, third_reply = wait_for_upload(names[2])
    assert len(ids) == 6 and len(set(ids[3:])) == 3, ids
    assert len({reply.json()["id"] for reply in (old, second_reply, third_reply)}) == 3
    canceled.fulfill(response=old)
    check_row(*names[1:])
    expect(items.first).to_have_attribute("data-state", active)
    expect(items.last).to_have_attribute("data-state", active)
    expect(field).to_have_value("Second task only")

    # Pause just the second transfer. Finishing the third first cannot reorder
    # the draft, reinsert the removed file or resume the paused one.
    press(items.first.locator(".upload-job-action"))
    expect(items.first).to_have_attribute("data-state", "paused")
    expect(area.locator(".dock-send-circle")).to_be_disabled()
    expect(items.last).to_have_attribute("data-state", active)
    second_route.fulfill(response=second_reply)
    third_route.fulfill(response=third_reply)
    expect(items.last).to_have_attribute("data-state", "done")
    expect(items.first).to_have_attribute("data-state", "paused")
    check_row(*names[1:])
    assert len(ids) == 6, ids
    snapshot("independent")
    press(items.first.locator(".upload-job-action"))
    resumed, saved = wait_for_upload(names[1])
    assert resumed.request.headers["x-orbit-upload-id"] == second_route.request.headers["x-orbit-upload-id"]
    assert saved.json()["url"] == second_reply.json()["url"]
    resumed.fulfill(response=saved)
    expect(files).to_have_count(2)
    expect(pending).to_have_count(0)
    page.reload(wait_until="domcontentloaded")
    ask(second)
    expect(field).to_have_value("Second task only")
    expect(files).to_have_count(2)
    check_row(*names[1:])
    # B's pending reply must not expose a Stop control beside A's draft.
    sending = hold_reply = True
    send, stop = area.locator(".dock-send-circle"), area.locator(".dock-stop-btn")
    with page.expect_request("**/api/chat/stream") as sent:
        press(send)
    request_id = sent.value.post_data_json["request_id"]
    expect(stop).to_be_visible()
    expect(items).to_have_count(0)
    press(area.locator(".dock-more-btn"))
    expect(area.locator(".dock-web-btn")).to_be_disabled()
    press(area.locator(".dock-more-btn"))
    ask(first)
    expect(field).to_have_value("First task only")
    check_row("order.png")
    expect(stop).to_have_count(0)
    expect(send).to_be_disabled()
    expect(area.locator(".dock-wait-other")).to_be_visible()
    field.press("Enter")
    expect(field).to_have_value("First task only")
    # A can keep preparing its own files while B is still replying.
    if mobile:
        added, saved = attach("another.png")
    else:
        field.evaluate("""(el, [bytes, paste]) => {
          const data = new DataTransfer();
          data.items.add(new File([new Uint8Array(bytes)], "another.png", {type:"image/png"}));
          el.dispatchEvent(paste
            ? new ClipboardEvent("paste", {clipboardData:data, bubbles:true, cancelable:true})
            : new DragEvent("drop", {dataTransfer:data, bubbles:true, cancelable:true}));
        }""", [list(PNG), width == 1120])
        added, saved = wait_for_upload("another.png")
    added.fulfill(response=saved)
    expect(files).to_have_count(2)
    check_row("order.png", "another.png")
    expect(send).to_be_disabled()
    press(items.last.locator(".upload-job-x"))
    expect(files).to_have_count(1)
    ask(second)
    expect(area.locator(".dock-wait-other")).to_have_count(0)
    expect(items).to_have_count(0)
    with page.expect_response(origin + "/api/chat/requests/" + request_id + "/cancel") as stopped:
        press(stop)
    assert stopped.value.json()["status"] == "cancelled"
    expect(field).to_have_value("Second task only")
    expect(send).to_be_enabled()
    check_row(*names[1:])
    assert len(pending_reply) == 1
    pending_reply.pop().abort()
    hold_reply = False
    press(send)
    expect(field).to_have_value("")
    expect(items).to_have_count(0)
    assert len(messages) == 1 and messages[0]["message"] == "Second task only", messages
    assert messages[0]["request_id"] != request_id
    assert messages[0]["attachment_ids"] == [second_reply.json()["id"], third_reply.json()["id"]], messages
    assert len(ids) == 8 and not held, ids

    # A late navigation suggestion from B must not take over A after the
    # normal recent-interaction guard expires.
    if width == 1440:
        hold_reply = True
        field.fill("Open connections")
        with page.expect_request("**/api/chat/stream"):
            press(send)
        expect(stop).to_be_visible()
        ask(first)
        expect(area.locator(".dock-wait-other")).to_be_visible()
        page.wait_for_timeout(2500)
        label = dict(zh="打开联络舱", en="Open connections")
        intent = dict(protocol="orbit.ui_intent.v1", action_id="cabin.switch", change_kind="write",
                      cabin="connections", target_kind="cabin", label=label)
        reply = dict(id=789, mode="router", sender="agent", speaker="navi", speaker_name=label,
                     content=label, action_state="", meta={"ui_intents": [intent]})
        packet = dict(type="done", messages=[reply], action_results=[],
                      engine={"mode": "local_planner", "label": label})
        pending_reply.pop().fulfill(content_type="text/event-stream", body="data: " + json.dumps(packet) + "\n\n")
        expect(send).to_be_enabled()
        page.wait_for_timeout(600)
        assert page.url.endswith("#work"), page.url
        expect(field).to_have_value("First task only")
        check_row("order.png")
        press(close)
    sending = False

    # The vanished task's original draft must be recoverable without leaking into the project.
    ask(first)
    expect(field).to_have_value("First task only")
    assert api(f"tasks/{task_id}", "DELETE")["ok"]
    page.evaluate("window.dispatchEvent(new Event('focus'))")
    expect(page.locator(".chat-destination")).not_to_contain_text(first, timeout=8500)
    expect(files).to_have_count(0)
    expect(field).to_have_value("")
    press(close)
    page.goto(origin + "/#triage", wait_until="domcontentloaded")
    press(page.locator(".today-heading-actions button").first)
    press(page.locator(".private-inbox summary"))
    entry = page.locator(".private-inbox-item").filter(has_text="order.png")
    press(entry.locator("button").first)
    expect(page.locator(".input-capture textarea").first).to_have_value("First task only")
    assert len(ids) == 8, ids
    snapshot("recovered")
    assert not errors, errors
    print(width, "separate drafts, recovery, parallel slots, pause, receipt replay and single-file cancel OK", flush=True)


def main():
    dist = Path(os.environ.get("ORBIT_ACCEPTANCE_DIST", ROOT / "web/dist"))
    with sync_playwright() as pw, closing(pw.chromium.launch(channel="chrome", headless=True,
            args=["--disable-background-networking", "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1"])) as browser:
        for width, height, locale in ((1440, 900, "en"), (390, 844, "zh"), (1120, 860, "zh"), (430, 860, "en")):
            with tempfile.TemporaryDirectory() as temp, server(dist, Path(temp)) as origin, closing(browser.new_context(
                  viewport={"width": width, "height": height}, is_mobile=width < 500, has_touch=width < 500,
                  service_workers="block", locale=locale, reduced_motion="reduce" if width in (430, 1120) else "no-preference")) as ctx:
                exercise(ctx, origin, width, locale)


if __name__ == "__main__":
    main()
