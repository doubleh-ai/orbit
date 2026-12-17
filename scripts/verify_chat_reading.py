"""Exercise the built chat reader in Chrome. Optional screenshots via ORBIT_ACCEPTANCE_DIR.

ORBIT_CHAT_MINIMAL=1 runs the minimal skin matrix with additional scroll and layout checks.
Only the temporary demo database receives fixture turns. No model or system clipboard.
"""

import os
import sqlite3
import time
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from playwright.sync_api import expect, sync_playwright

from ui_viewport_gate import _start_ephemeral_orbit, _stop_ephemeral_orbit


MINIMAL_VIEWPORTS = ((974, 885), (1440, 900), (1120, 860), (430, 860), (390, 844))
PLAIN = {
    "zh": "今天先跟 Alex 确认是否延期，再安排接口对齐会。\n\n"
          "上海时间 18:00 开会，东京时间是 19:00。结束后留出 90 分钟整理 Orbit PRD。\n\n"
          "这些是建议，日历还没有改动。",
    "en": "Ask Alex about the delay before booking the API sync.\n\n"
          "The meeting is at 18:00 in Shanghai and 19:00 in Tokyo. Leave 90 minutes afterwards for the Orbit PRD.\n\n"
          "These are suggestions. Your calendar hasn't changed.",
}
PRIORITIES = {
    "zh": """今天（12 月 15 日）共有 3 项待确认，建议按以下顺序处理：

\U0001f534 P1｜Beta 上线延期申请

Alex 申请延期 2 天，原定 12 月 20 日上线，延期后为 12 月 22 日，正值京都旅行期间。建议优先评估交付风险和人员安排。

\U0001f7e0 P2｜接口对齐会

今天 18:00（上海时间），涉及 Alex、Lin。当前日程无明显冲突，建议尽早确认，方便其他人安排时间。

\U0001f7e1 P3｜Orbit PRD 专注块

需要 1.5 小时，属于个人工作安排，时间相对灵活，可在前两项确定后处理。

建议决策顺序：先定上线日期 → 再确认会议 → 最后安排专注时间。""",
    "en": """Three items need your attention today (December 15).

\U0001f534 P1｜Beta launch delay

Alex requested a two-day delay from December 20 to 22, during your Kyoto trip. Check delivery risks and staffing first.

\U0001f7e0 P2｜API sync

Alex and Lin can meet today at 18:00 Shanghai time. Your calendar looks clear.

\U0001f7e1 P3｜Orbit PRD focus block

This needs 90 minutes. You can schedule it after the other two decisions.

Suggested order: agree on the launch date → confirm the meeting → block focus time.""",
}
MARKDOWN = """## Orbit PRD

**Alex** · *Lin* · `Beta`

> 18:00 · Asia/Shanghai

1. API
2. PRD

- 12/20
- 12/22

| Task | Owner | Time | Notes |
| --- | --- | --- | --- |
| Beta | Alex | 18:00 | Asia/Shanghai |
| PRD | Lin | 19:30 | Asia/Tokyo |

```text
<task>**Beta**</task>
```

[Reference](https://example.invalid/notes)"""

MIXED = """### P1 | Beta

**P2｜API** - [Docs][guide]

[guide]: https://example.invalid/guide

| Task | Cost |
|---|---|
| Review | 180 |
P3 | Receipt | Verify before posting

No changes made."""

UNTRUSTED = """External content

[unsafe](javascript:window.probe=true) [inline](data:text/html,probe)

![remote](https://example.invalid/image.png)

<img src="https://example.invalid/raw.png" onerror="window.probe=true">

<script>window.probe=true</script>"""

# Pause between deltas without racing the typewriter. The app still decodes its own SSE.
STREAM = """
const realFetch = window.fetch.bind(window);
Object.defineProperty(navigator, 'clipboard', {value: {writeText: async text => {window.copied = text}}});
window.fetch = (url, options) => {
  if (url !== '/api/chat/stream') return realFetch(url, options);
  const stream = new ReadableStream({start(controller) {
    window.emit = packet => {
      controller.enqueue(new TextEncoder().encode('data: ' + JSON.stringify(packet) + '\\n\\n'));
      if (packet.type === 'done') {controller.close(); delete window.emit;}
    };
  }});
  return Promise.resolve(new Response(stream, {headers: {'Content-Type':'text/event-stream'}}));
};
"""


def check_reply(prose, source):
    if source in PLAIN.values():
        expect(prose.locator("p")).to_have_text(source.split("\n\n"))
        expect(prose.locator(".reply-rank, li")).to_have_count(0)
    elif source == UNTRUSTED:
        expect(prose).to_contain_text("<script>window.probe=true</script>")
        expect(prose).to_contain_text("unsafe inline")
        expect(prose.locator("a")).to_have_count(0)
    elif source == MIXED:
        expect(prose.locator(".reply-rank")).to_have_text(["P1", "P2", "P3"])
        expect(prose.locator(".reply-priority a")).to_have_attribute("href", "https://example.invalid/guide")
        expect(prose.locator(".reply-table tbody tr")).to_have_count(1)
        expect(prose.locator(".reply-priority").last).to_contain_text("Verify before posting")
        expect(prose).not_to_contain_text("**")
        expect(prose).to_contain_text("No changes made.")
    elif source == MARKDOWN:
        for selector, text in (("h3,h4", "Orbit PRD"), ("strong", "Alex"), ("em", "Lin"),
                               ("p code", "Beta"), ("blockquote", "18:00"), ("pre code", "<task>**Beta**</task>"),
                               (".reply-table > table", "Asia/Tokyo")):
            expect(prose.locator(selector).first).to_contain_text(text)
        for selector in ("ol > li", "ul > li", ".reply-table tbody tr"):
            expect(prose.locator(selector)).to_have_count(2)
        expect(prose.get_by_role("link", name="Reference")).to_have_attribute("href", "https://example.invalid/notes")
    else:
        intro, *items, advice = source.split("\n\n")
        expect(prose.locator(".reply-priority")).to_have_count(3)
        expect(prose.locator("p").first).to_have_text(intro)
        for index, title in enumerate(items[::2]):
            row = prose.locator(".reply-priority").nth(index)
            expect(row.locator(".reply-rank")).to_have_text(f"P{index + 1}")
            expect(row).to_contain_text(title.split("｜")[1])
            assert row.evaluate("""el => {
              const box = el.getBoundingClientRect(), rank = el.querySelector('.reply-rank').getBoundingClientRect();
              const reason = el.nextElementSibling, style = getComputedStyle(reason);
              const titleLeft = el.lastElementChild.getBoundingClientRect().left;
              const reasonLeft = reason.getBoundingClientRect().left + parseFloat(style.paddingInlineStart);
              return box.height <= rank.height + 10 && box.bottom <= reason.getBoundingClientRect().top + 1
                  && style.fontSize === '16px' && style.lineHeight === '26px' && Math.abs(titleLeft - reasonLeft) < 1;
            }"""), title
        expect(prose.locator(".reply-priority + p")).to_have_text(items[1::2])
        expect(prose.locator("p").last).to_have_text(advice)
    expect(prose.locator("img,script,iframe,[onerror]")).to_have_count(0)
    assert prose.evaluate("el => !window.probe && [...el.querySelectorAll('a')].every(a => a.protocol === 'https:')")
    assert prose.evaluate("""el => [el, el.closest('.dock-body')].every(node =>
      node.scrollWidth <= node.clientWidth + 1 && node.getBoundingClientRect().right <= innerWidth + 1)""")


def capture(page, label, kind):
    if folder := os.environ.get("ORBIT_ACCEPTANCE_DIR"):
        Path(folder).mkdir(parents=True, exist_ok=True)
        page.screenshot(path=str(Path(folder) / f"{label}-{kind}.png"), animations="disabled")


def check_layout(page, phase):
    shell = page.locator('.copilot-shell[data-state="open"]')
    expect(shell.locator('.mascot-host, [data-animal], img[src*="/companions/"], video')).to_have_count(0)
    metrics = shell.evaluate("""el => {
      const rect = sel => el.querySelector(sel).getBoundingClientRect();
      const header = rect('.dock-hd'), body = rect('.dock-body'), editor = rect('.dock-composer');
      const controls = [...el.querySelectorAll('.dock-hd button,.dock-composer textarea,.dock-composer button')];
      const outside = controls.filter(c => {
        const r = c.getBoundingClientRect(), area = c.closest('.dock-hd') ? header : editor;
        return r.width && r.height && (r.left < area.left - 1 || r.right > area.right + 1 ||
          r.top < area.top - 1 || r.bottom > area.bottom + 1);
      });
      const clipped = [...el.querySelectorAll('.dock-hd,.dock-body,.dock-composer,.msg-prose,.msg.user')].filter(c =>
        c.scrollWidth > c.clientWidth + 1 || c.getBoundingClientRect().left < body.left - 1 ||
        c.getBoundingClientRect().right > body.right + 1);
      return {left:body.left, right:body.right, width:body.width, height:body.height,
        top:header.top, bottom:editor.bottom, gaps:[body.top-header.bottom, editor.top-body.bottom],
        overflow:document.documentElement.scrollWidth - innerWidth,
        errors:[...outside, ...clipped].map(c => c.className || c.tagName)};
    }""")
    width, height = page.viewport_size["width"], page.viewport_size["height"]
    assert not metrics["errors"] and metrics["overflow"] <= 1, (phase, metrics)
    assert metrics["left"] >= -1 and metrics["right"] <= width + 1 and metrics["width"] >= 320, (phase, metrics)
    assert metrics["top"] >= -1 and metrics["bottom"] <= height + 1, (phase, metrics)
    assert min(metrics["gaps"]) >= -1 and metrics["height"] > height / 2, (phase, metrics)
    return round(metrics["width"])


def check_scrolling(page, label):
    body = page.locator(".dock-body")
    assert body.evaluate("el => el.scrollHeight > el.clientHeight")
    body.evaluate("el => el.scrollTop = 0")
    expect(body.locator(".msg.user").first).to_be_in_viewport()
    check_layout(page, "top")
    body.evaluate("el => el.scrollTop = el.scrollHeight")
    expect(body.locator(".answer-copy").last).to_be_in_viewport()
    check_layout(page, "bottom")
    editor = page.locator(".dock-composer textarea")
    editor.fill("\n".join(["Beta", "API", "Orbit PRD"]))
    expect(page.locator(".dock-send-circle")).to_be_enabled()
    check_layout(page, "multiline")
    editor.fill("")
    print(label, "scroll and multiline editor OK", flush=True)


def verify(ctx, origin, db, lang, theme, minimal=False):
    auth = ctx.request.post(origin + "/api/auth/demo").json()
    assert ctx.request.patch(origin + "/api/me/preferences", headers={"X-Orbit-CSRF": auth["csrf"]},
                             data={"locale": lang, "theme": theme, **({"skin": "minimal"} if minimal else {})}).ok
    page = ctx.new_page()
    page.set_default_timeout(6000)
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))

    def local_only(route):
        url = route.request.url
        if not url.startswith(origin + "/") or url.startswith(origin + "/api/chat/stream"):
            errors.append(url)
            return route.abort()
        route.continue_()

    ctx.route("**/*", local_only)
    page.add_init_script(STREAM)
    page.goto(origin + "/#triage")
    page.locator(".perch-stage").first.click()
    expect(page.locator("html")).to_have_attribute("lang", "zh-CN" if lang == "zh" else "en")
    assert page.evaluate("document.documentElement.classList.contains('dark')") == (theme == "dark")
    history = []
    label = f"{'minimal' if minimal else 'reading'}-{page.viewport_size['width']}-{lang}-{theme}"
    if minimal:
        expect(page.locator("html")).to_have_attribute("data-skin", "minimal")
        expect(page.locator(".chat-welcome h2")).to_be_visible()
        expect(page.locator(".companion-perch.is-minimal")).to_have_count(1)
        check_layout(page, "welcome")
        capture(page, label, "welcome")
    cases = [
        ("priorities", "帮我把今天的待确认事项排个优先级" if lang == "zh" else "Rank today's pending items", PRIORITIES[lang]),
        ("markdown", "列一下细节" if lang == "zh" else "Show the details", MARKDOWN),
        ("mixed", "核对账单" if lang == "zh" else "Check the bill", MIXED),
        ("untrusted", "外部内容" if lang == "zh" else "External content", UNTRUSTED),
    ]
    if minimal:
        cases.insert(2, ("plain", "简单说一下" if lang == "zh" else "Just the essentials", PLAIN[lang]))
    for kind, question, reply in cases:
        page.locator(".dock-composer textarea").fill(question)
        page.locator(".dock-send-circle").click()
        page.wait_for_function("!!window.emit")
        live = page.locator(".dock-body .msg.agent:not([data-message-id]) .msg-prose")
        first, rest = reply.split("\n", 1)
        page.evaluate("text => emit({type:'delta',seat:'navi',text})", first + "\n")
        expect(live).to_contain_text(first.removeprefix("## ").removeprefix("### P1 | "))
        page.evaluate("text => emit({type:'delta',seat:'navi',text})", rest)
        expect(page.locator(".dock-stop-btn")).to_be_visible()
        check_reply(live, reply)
        if minimal:
            check_layout(page, kind + "-stream")

        # Persist only in this throwaway demo, then read the real serialized messages back.
        with db:
            db.executemany("""INSERT INTO agent_messages
                (user_id,mode,sender_kind,speaker_slug,content_zh,content_en,created_at)
                VALUES (?,'router',?,'navi',?,?,?)""",
                [(auth["user"]["id"], role, text, text, int(time.time())) for role, text in
                 (("user", question), ("agent", reply))])
        state = ctx.request.get(origin + "/api/state").json()
        messages = state["messages"][-2:]
        page.evaluate("packet => emit(packet)", {"type": "done", "messages": messages,
                                                "engine": state["llm_gateway"], "action_results": []})
        expect(page.locator(".dock-stop-btn")).to_be_hidden()
        answer = page.locator(f'.dock-body .msg.agent[data-message-id="{messages[-1]["id"]}"]')
        prose = answer.locator(".msg-prose")
        check_reply(prose, reply)
        history.append((answer, reply))
        if minimal:
            dock_width = check_layout(page, kind)
        if kind != "untrusted" and os.environ.get("ORBIT_ACCEPTANCE_DIR"):
            prose.evaluate("el => el.scrollIntoView({block:'start',behavior:'instant'})")
            capture(page, label, kind)
    if minimal:
        check_scrolling(page, label)
    for answer, reply in history:
        if reply == MARKDOWN:
            answer.get_by_role("button", name="复制代码" if lang == "zh" else "Copy code", exact=True).click()
            assert page.evaluate("window.copied") == "<task>**Beta**</task>"
        answer.locator(".answer-copy").click()
        assert page.evaluate("window.copied") == reply
    page.reload()
    page.locator(".perch-stage").first.click()
    for answer, reply in history:
        check_reply(answer.locator(".msg-prose"), reply)
    if minimal:
        assert check_layout(page, "reloaded") == dock_width
        print(label, "chat width", dock_width, flush=True)
    assert not errors, errors
    print(label, "stream, priorities, Markdown, blocked content, copy and reload OK", flush=True)


def main():
    minimal = os.environ.get("ORBIT_CHAT_MINIMAL") == "1"
    clean = {k: os.environ[k] for k in ("PATH", "LANG", "HOME", "TMPDIR") if k in os.environ}
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel="chrome", headless=True)
        for width, height in MINIMAL_VIEWPORTS if minimal else ((1440, 900), (390, 844)):
            for lang in ("zh", "en"):
                for theme in ("light", "dark"):
                    with patch.dict(os.environ, clean, clear=True):
                        origin, proc, directory = _start_ephemeral_orbit()
                    try:
                        with browser.new_context(
                            viewport={"width": width, "height": height}, locale=lang, reduced_motion="reduce",
                            is_mobile=width < 500, has_touch=width < 500, service_workers="block",
                        ) as ctx, closing(sqlite3.connect(Path(directory.name) / "orbit.db")) as db:
                            verify(ctx, origin, db, lang, theme, minimal)
                    finally:
                        _stop_ephemeral_orbit(proc, directory)
        browser.close()


if __name__ == "__main__":
    main()
