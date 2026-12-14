#!/usr/bin/env python3
"""Exercise Orbit's actual intake and Today components with a synthetic browser fixture."""
import argparse
import base64
from contextlib import contextmanager
import json
import mimetypes
from pathlib import Path
import shutil
import subprocess
import tempfile
from urllib.parse import unquote, urlparse

from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[1]
PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+aRe8AAAAASUVORK5CYII=")
MATRIX = [(1440, 900), (1120, 860), (430, 860), (390, 844)]

HARNESS = r"""
import { StrictMode, useEffect, useRef, useState } from "react";
import { createRoot } from "react-dom/client";
import { AppContext, type Ctx } from "./ctx";
import { makeT } from "./i18n/dictionary";
import type { AppState, Cabin, Locale, Message } from "./types";
import { CopilotDock } from "./components/CopilotDock";
import { TriageView } from "./components/TriageView";
import { QuickIngestModal, type QuickIngestInitial } from "./components/QuickIngestModal";
import { OrbitActionBusProvider } from "./components/OrbitActionBus";
import { clearEphemeralDrafts } from "./chatDraft";
import "./styles/prism-design.css";
import "./styles/premium.css";

const params = new URLSearchParams(location.search);
const locale: Locale = params.get("lang") === "zh" ? "zh" : "en";
const t = makeT(locale);
const bi = (en: string, zh = en) => ({ en, zh });
const avatar = "data:image/gif;base64,R0lGODlhAQABAIAAAAAAAP///yH5BAEAAAAALAAAAAABAAEAAAIBRAA7";
const now = "2026-12-14";
const engine = { mode: "local_planner", label: bi("Local"), provider: "fixture" };
const snap = { tz: "Asia/Tokyo", local_time: "09:00", date: now, offset: "+09:00", city: "Tokyo", state: "work" };
const seats = ["navi", "tempo", "forge", "roam", "iggy", "scout"];
function message(id: number, mode: Message["mode"], sender: Message["sender"], speaker: string, text: string): Message {
  return { id, mode, sender, speaker, speaker_name: bi(speaker), content: bi(text), action: null, action_state: "" };
}
const replies = (offset: number, mode: Message["mode"]) => [
  message(offset, mode, "user", "navi", "Request received"),
  ...seats.map((speaker, i) => ({
    ...message(offset + i + 1, mode, "agent", speaker, i === 5 ? "One actionable answer" : "Specialist note " + (i + 1)),
    meta: { evidence: [{ tool: "calendar", label: "Calendar source" }] },
  })),
];

function Harness() {
  const [uid, setUid] = useState(1);
  const [cabin, setCabin] = useState<Cabin>("triage");
  const [mode, setMode] = useState<Message["mode"]>("router");
  const [target, setTarget] = useState("scout");
  const [dock, setDock] = useState(false);
  const [capture, setCapture] = useState(false);
  const [initial, setInitial] = useState<QuickIngestInitial | null>(null);
  const [hideSamples, setHideSamples] = useState(false);
  const [status, setStatus] = useState("");
  const [quiet, setQuiet] = useState(params.get("quiet") === "1");
  const [candidate, setCandidate] = useState(33);
  const page = useRef(null);
  const openDock: Ctx["openDock"] = (next, seat) => { if (next) setMode(next); if (seat) setTarget(seat); setDock(true); };
  const openQuickImport = () => { setInitial(null); setCapture(true); };
  const openShare = (input: QuickIngestInitial) => { setInitial(input); setCapture(true); };
  const fixture = { openDock, openShare, setCabin, setQuiet, setCandidate, setUid: (id: number) => {
    clearEphemeralDrafts(); setDock(false); setCapture(false); setUid(id);
  } };
  useEffect(() => { Object.assign(window, { fixture }); });
  const trip = (id: number, name: string) => ({
    id, role: "owner", domain: "trip", visibility: "shared", name: bi(name),
    members: [{ display_name: name + " member" }],
  });
  const state = {
    user: { id: uid, display_name: "Fixture", locale, home_timezone: snap.tz, trip_document_visibility: "shared" },
    today: now, schedule_date: now, timezones: { home: snap, secondary: snap }, projects: [trip(7, "Trip A"), trip(8, "Trip B")],
    recommendation: quiet ? null : { ...(candidate < 0 ? { triage_id: 1 } : { task_id: candidate }),
      minutes: 12, title: bi("Review the draft"), reason: bi("A teammate is waiting") },
    focus_summary: { today_focus_min: 10, recent_sessions: [] },
    notification_policy: { summary_only: true, urgent: "travel" },
    today_schedule: [], schedule: [], channels: [], ledgers: [], tasks: [], snoozed: [],
    followups: quiet ? [] : [1, 2, 3].map(id => ({
      id, version: 1, status: "waiting", kind: "plan", agent: "scout", title: bi("Follow-up " + id), detail: bi("Details"), choices: [],
    })),
    triage: quiet ? [] : [1, 2, 3].map(id => ({
      id, tier: "action", stale: false, kind: "friend_request", agent: "scout", title: bi("Decision " + id), bullets: { en: [], zh: [] },
    })),
    agents: seats.map(slug => ({ slug, name: slug, role: bi(slug), avatar_url: avatar })),
    messages: quiet ? [] : [...replies(100, "router"), ...replies(200, "roundtable")],
    llm_gateway: engine,
  } as unknown as AppState;
  const context: Ctx = {
    state, agentPage: page, locale, t, b: (value) => value[locale], reload: async () => undefined,
    run: async (task) => await task(), go: setCabin, cabin, scheduleDate: now, setScheduleDate: () => undefined,
    openDock, openQuickImport, openRitual: () => undefined, openTrash: () => undefined,
    setSecondary: () => undefined, setHome: () => undefined, toast: setStatus,
    toggleLang: () => undefined, toggleTheme: () => undefined, skin: "prism", setSkin: () => undefined,
    toggleSkin: () => undefined, minimalTone: "prism", setMinimalTone: () => undefined,
    deviceSkinPin: null, setDeviceSkinPin: () => undefined, dockMode: mode, offline: false, hideSamples, setHideSamples,
  };
  return <AppContext.Provider value={context}><OrbitActionBusProvider>
    <div className="app" data-dock={dock && innerWidth > 900 ? "split" : undefined}>
      <div className="col-main">{cabin === "triage" && <TriageView />}</div>
      <CopilotDock key={uid} open={dock} onClose={() => setDock(false)} mode={mode} setMode={setMode} target={target} setTarget={setTarget} />
    </div>
    {capture && <QuickIngestModal initial={initial} onClose={() => { setCapture(false); setInitial(null); }} />}
    <output hidden>{status}</output>
  </OrbitActionBusProvider></AppContext.Provider>;
}
document.documentElement.classList.toggle("dark", params.get("theme") === "dark");
createRoot(document.getElementById("root")!).render(<StrictMode><Harness /></StrictMode>);
"""

LABELS = {
    "prefs": ("Today preferences", "今天的偏好"),
    "review": ("Review destination", "核对收录位置"),
    "evidence": ("Specialist contributions and evidence", "伙伴分工与依据"),
    "chat": ("Continue in Today chat", "在今天的聊天中继续"),
    "upload": ("Upload to private chat", "上传到私人聊天"),
    "quick": ("Quick Import", "快捷导入"),
    "voice": ("Voice input", "语音输入"),
    "roundtable": ("Roundtable", "圆桌会诊"),
    "skip": ("Skip for today", "今天先跳过"),
    "today": ("Use today", "仅今天使用"),
    "budget": ("Time available", "可用时间"),
    "draft_reminder": ("Draft a first reminder", "起草第一个提醒"),
    "reply": ("Open reply draft", "查看回复草稿"),
    "restore": ("Restore today's skipped suggestions", "恢复今天跳过的建议"),
}


@contextmanager
def preview(keys: Path | None):
    with tempfile.TemporaryDirectory(prefix="orbit-assistant-intake-") as dirname:
        root = Path(dirname)
        shutil.copytree(ROOT / "web" / "src", root / "src")
        (root / "node_modules").symlink_to(ROOT / "web" / "node_modules", target_is_directory=True)
        dictionary = root / "src/i18n/dictionary.ts"
        current = dictionary.read_text()
        fragment = [line for line in (keys.read_text().splitlines() if keys else []) if line.strip() and line.strip().split(":")[0] + ":" not in current]
        mark = "const D: Record<string, Entry> = {"
        dictionary.write_text(current.replace(mark, mark + "\n" + "\n".join(fragment), 1))
        (root / "src/intake-harness.tsx").write_text(HARNESS)
        (root / "index.html").write_text('<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><div id="root"></div><script type="module" src="/src/intake-harness.tsx"></script>')
        (root / "vite.config.mjs").write_text('import react from "@vitejs/plugin-react"; export default { plugins: [react()], publicDir: false };')
        subprocess.run([root / "node_modules/.bin/vite", "build", "--logLevel", "error"], cwd=root, check=True)
        yield root / "dist"

def geometry(locator, width, height=None):
    expect(locator).to_be_visible()
    locator.page.wait_for_function(
        "({ el, width }) => { const rect = el.getBoundingClientRect(); return rect.x >= -1 && rect.right <= width + 1; }",
        arg={"el": locator.element_handle(), "width": width},
    )
    box = locator.bounding_box()
    assert box and box["x"] >= -1 and box["x"] + box["width"] <= width + 1, box
    if height:
        assert box["y"] >= -1 and box["y"] + box["height"] <= height + 1, box


def serve_fixture(route, origin, dist, receipts, errors):
    if not route.request.url.startswith(origin + "/"):
        route.abort()
        return
    path = urlparse(route.request.url).path
    if path == "/api/chat/attachments":
        meta = json.loads(unquote(route.request.headers["x-orbit-upload-meta"]))
        receipts.append(meta)
        route.fulfill(status=201, json={
            "id": "a" * 32, "url": "/fixture-image", "mime_type": meta["mime_type"],
            "filename": meta["filename"], "byte_size": len(PNG), "width": 1, "height": 1, "visibility": meta["visibility"],
        })
    elif path == "/fixture-image":
        route.fulfill(content_type="image/png", body=PNG)
    elif path == "/companions/manifest.json":
        route.fulfill(json={})
    elif path.startswith("/api/"):
        errors.append(f"Unexpected API request: {path}")
        route.fulfill(status=418, json={})
    else:
        asset = dist / (path.lstrip("/") or "index.html")
        if asset.is_file():
            route.fulfill(content_type=mimetypes.guess_type(asset)[0] or "application/octet-stream", body=asset.read_bytes())
        else:
            route.fulfill(status=404, body="")


def scenario(browser, dist, width, height, lang, theme, deep=False):
    origin = "http://127.0.0.1:39321"
    context = browser.new_context(viewport={"width": width, "height": height}, service_workers="block")
    context.add_init_script("""
        Object.defineProperty(window, "MediaRecorder", { value: undefined });
        window.SpeechRecognition = class {
          start() {
            queueMicrotask(() => {
              this.onresult?.({ results: [[{ transcript: "Synthetic voice note" }]] });
              this.onend?.();
            });
          }
        };
    """)
    page = context.new_page()
    errors, uploads = [], []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.route("**/*", lambda route: serve_fixture(route, origin, dist, uploads, errors))
    def label(name):
        return LABELS[name][lang == "zh"]
    def button(name):
        return page.get_by_role("button", name=label(name), exact=True)
    def move(mode, target=None):
        page.evaluate("([mode, target]) => fixture.openDock(mode, target)", [mode, target])
        expect(dock).to_have_attribute("data-mode", mode)
        expect(dock).to_have_attribute("data-state", "open")
    def capture(**initial):
        page.evaluate("initial => fixture.openShare(initial)", initial)
    def close_modal():
        page.get_by_role("dialog").get_by_role("button").first.click()
    def photo(name):
        modal.locator('input[capture="environment"]').set_input_files({"name": name, "mimeType": "image/png", "buffer": PNG})
        expect(modal.get_by_text(name, exact=True)).to_be_visible()

    try:
        page.goto(f"{origin}/?lang={lang}&theme={theme}")
        page.wait_for_function("!!window.fixture")
        modal = page.get_by_role("dialog")
        dock = page.locator(".copilot-shell")
        chat = dock.locator("textarea")
        geometry(page.locator(".today-hero"), width)
        assert page.locator(".today-decision").count() == 2
        assert page.locator(".today-follow").count() == 2
        button("prefs").click()
        geometry(modal, width, height)
        modal.get_by_role("button", name=label("budget")).click()
        page.get_by_role("option", name="8 分钟" if lang == "zh" else "8m", exact=True).click()
        button("today").click()
        expect(page.locator("#today-now")).to_have_text("Decision 1")
        button("skip").click()
        expect(page.locator("#today-now")).to_have_text("Decision 2")
        button("skip").click()
        expect(page.locator(".today-hero")).to_have_attribute("data-quiet", "true")
        assert page.locator(".today-decision").count() == 2
        if deep:
            page.evaluate("fixture.setCandidate(-1)")
            button("prefs").click()
            button("restore").click()
            button("reply").click()
            expect(modal.locator("textarea")).to_have_value(
                "Thanks for flagging this. I’ll confirm once I’ve had a chance to review it." if lang == "en"
                else "收到了，多谢提醒。我核对后再给你确认。"
            )
            close_modal()

        move("router")
        geometry(dock, width, height)
        expect(dock.locator(".msg.agent:visible")).to_have_count(1)
        expect(dock.get_by_text("One actionable answer", exact=True)).to_be_visible()
        expect(dock.get_by_text("Calendar source", exact=True).first).to_be_hidden()
        dock.locator("summary").get_by_text(label("evidence"), exact=True).click()
        expect(dock.get_by_text("Specialist note 1", exact=True)).to_be_visible()
        dock.locator(".conversation-choice").click()
        dock.get_by_role("button", name=label("roundtable"), exact=False).click()
        expect(dock.locator(".msg.agent:visible")).to_have_count(1)
        expect(dock.get_by_text("One actionable answer", exact=True)).to_be_visible()
        if deep:
            move("router")
            chat.fill("Existing Today draft")
            expect(chat).to_have_value("Existing Today draft")
        capture(text="Shared ticket", filename="shared.png", imageDataUrl="data:image/png;base64," + base64.b64encode(PNG).decode())
        expect(modal.locator("textarea")).to_have_value("Shared ticket")
        expect(modal.get_by_text("shared.png", exact=True)).to_be_visible()
        geometry(modal, width, height)
        assert not uploads
        button("review").click()
        trip = modal.locator(".input-route .select-btn").nth(1)
        trip.click()
        page.get_by_role("option", name="Trip A", exact=True).click()
        expect(modal.locator('input[value="private"]')).to_be_checked()
        modal.locator('label:has(input[value="shared"])').click()
        trip.click()
        page.get_by_role("option", name="Trip B", exact=True).click()
        expect(modal.locator('input[value="private"]')).to_be_checked()
        assert not uploads
        close_modal()

        if deep:
            expect(chat).to_have_value("Existing Today draft")
            move("direct", "roam")
            expect(chat).to_have_value("")
            chat.fill("Roam draft")
            dock.locator('input[capture="environment"]').set_input_files({"name": "scoped.png", "mimeType": "image/png", "buffer": PNG})
            expect(dock.locator(".dock-attachments").get_by_role("button", name="scoped.png", exact=False).first).to_be_visible()
            assert uploads[-1]["visibility"] == "private"
            move("direct", "forge")
            expect(chat).to_have_value("")
            expect(dock.locator(".dock-attachments")).to_have_count(0)
            page.reload()
            page.wait_for_function("!!window.fixture")
            move("direct", "roam")
            expect(chat).to_have_value("Roam draft")
            expect(dock.locator(".dock-attachments").get_by_role("button", name="scoped.png", exact=False).first).to_be_visible()
            page.evaluate("fixture.setUid(2)")
            move("direct", "roam")
            expect(chat).to_have_value("")
            expect(dock.locator(".dock-attachments")).to_have_count(0)
            page.evaluate("fixture.setCabin('trips')")
            capture()
            expect(modal.locator("textarea")).to_have_value("")
            photo("capture.png")
            modal.locator("textarea").fill("Camera draft")
            modal.get_by_role("button", name=label("voice"), exact=True).click()
            expect(modal.locator("textarea")).to_have_value("Camera draft\nSynthetic voice note")
            button("chat").click()
            expect(chat).to_have_value("Camera draft\nSynthetic voice note")
            expect(dock.get_by_text("capture.png", exact=False)).to_be_visible()
            assert len(uploads) == 1
            button("upload").click()
            expect(dock.locator(".dock-attachments").get_by_role("button", name="capture.png", exact=False).first).to_be_visible()
            assert uploads[-1]["visibility"] == "private"
            page.evaluate("fixture.setUid(3); fixture.setQuiet(true)")
            button("draft_reminder").click()
            expect(chat).to_have_value("Remind me tomorrow morning to bring my ID." if lang == "en" else "明天上午提醒我带证件")
        assert not errors, errors
    finally:
        context.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--keys", type=Path, help="Optional dictionary fragment for isolated UI work")
    parser.add_argument("--case", choices=["matrix", "smoke"], default="matrix")
    args = parser.parse_args()
    with preview(args.keys) as dist, sync_playwright() as p:
        try:
            browser = p.chromium.launch(channel="chrome")
        except Exception:
            browser = p.chromium.launch()
        cases = [(w, h, lang, theme) for w, h in MATRIX for lang in ("en", "zh") for theme in ("light", "dark")]
        selected = cases[:1] if args.case == "smoke" else cases
        for w, h, lang, theme in selected:
            scenario(browser, dist, w, h, lang, theme, deep=(w == 1440 and theme == "light"))
            print(f"PASS {w}x{h} {lang} {theme}", flush=True)
        print(f"{len(selected)} isolated browser scenarios passed")


if __name__ == "__main__":
    main()
