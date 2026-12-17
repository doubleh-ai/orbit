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

from verify_assistant_tools import choose_files, open_tools

ROOT = Path(__file__).resolve().parents[1]
PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+aRe8AAAAASUVORK5CYII=")
MATRIX = [(1440, 900), (1120, 860), (430, 860), (390, 844)]

HARNESS = r"""
import { StrictMode, useEffect, useRef, useState } from "react";
import { createRoot } from "react-dom/client";
import { AppContext, type Ctx } from "./ctx";
import { setCsrf } from "./api";
import { makeT } from "./i18n/dictionary";
import { CreationAttempts } from "./creation";
import type { AppState, Cabin, Locale, Message } from "./types";
import { CopilotDock } from "./components/CopilotDock";
import { TriageView } from "./components/TriageView";
import { QuickIngestModal, type QuickIngestInitial } from "./components/QuickIngestModal";
import { OrbitActionBusProvider } from "./components/OrbitActionBus";
import { clearEphemeralDrafts } from "./chatDraft";
import { clearPrivateInbox, savePrivateInbox } from "./privateInbox";
import "./styles/prism-design.css";
import "./styles/premium.css";
import "./styles/conversation.css";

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
  const [creations] = useState(() => new CreationAttempts());
  const [cabin, setCabin] = useState<Cabin>("triage");
  const [mode, setMode] = useState<Message["mode"]>("router");
  const [target, setTarget] = useState("navi");
  const [dock, setDock] = useState(false);
  const [ready, setReady] = useState(false);
  useEffect(() => {
    setCsrf(`fixture-${uid}`);
    return () => setCsrf("");
  }, [uid]);
  const [capture, setCapture] = useState(false);
  const [initial, setInitial] = useState<QuickIngestInitial | null>(null);
  const [hideSamples, setHideSamples] = useState(false);
  const [status, setStatus] = useState("");
  const [quiet, setQuiet] = useState(params.get("quiet") === "1");
  const [remoteReply, setRemoteReply] = useState(false);
  const [candidate, setCandidate] = useState(33);
  const page = useRef<Ctx["agentPage"]["current"]>(null);
  const openDock: Ctx["openDock"] = (next, seat) => { if (next) setMode(next); setTarget(seat ?? "navi"); setDock(true); };
  const openQuickImport = () => { setInitial(null); setCapture(true); };
  const openShare = (input: QuickIngestInitial) => { setInitial(input); setCapture(true); };
  const fixture = { uid, cabin, openDock, openShare, openQuickImport, clearPrivateInbox, savePrivateInbox, setCabin, setQuiet, setCandidate, setRemoteReply,
    selectTrip: (id: number) => {
      page.current = id ? { userId: uid, cabin, selection: { project_id: id } } : null;
      window.dispatchEvent(new Event("orbit:selection"));
    },
    setUid: (id: number) => {
      clearEphemeralDrafts(); setDock(false); setReady(false); setCapture(false); setUid(id);
    },
  };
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
    messages: quiet ? [] : [...replies(100, "router"), ...replies(200, "roundtable"),
      message(300, "direct", "user", "roam", "Archived question"),
      message(301, "direct", "agent", "roam", "Private answer\n入境航班 / Arrival flight　HX718\n首晚住宿 / First hotel　Sample Hotel\n地址 / Address　—待核实\n申报 / Declaration　—未填写"),
      ...(remoteReply ? [message(400, "router", "user", "navi", "Other device"), message(401, "router", "agent", "navi", "A newer answer")] : [])],
    llm_gateway: engine,
  } as unknown as AppState;
  const context: Ctx = {
    chatJobs: { jobs:[], ready:true, refresh:() => {}, background:async () => {}, acknowledge:async () => {} },
    state, agentPage: page, locale, t, b: (value) => value[locale], reload: async () => undefined,
    drafts: { creations }, openRecord: () => undefined,
    run: async (task) => await task(), go: setCabin, cabin, scheduleDate: now, setScheduleDate: () => undefined,
    openDock, openQuickImport, openRitual: () => undefined, openTrash: () => undefined,
    setSecondary: () => undefined, setHome: () => undefined, toast: setStatus,
    toggleLang: () => undefined, toggleTheme: () => undefined, skin: "prism", setSkin: () => undefined,
    toggleSkin: () => undefined, minimalTone: "prism", setMinimalTone: () => undefined,
    deviceSkinPin: null, setDeviceSkinPin: () => undefined, dockMode: mode, offline: false, hideSamples, setHideSamples,
  };
  return <AppContext.Provider value={context}><OrbitActionBusProvider>
    <div className="app" data-ready={ready} data-dock={dock && innerWidth > 900 ? "split" : undefined}>
      <div className="col-main">{cabin === "triage" && <TriageView />}</div>
      <CopilotDock key={uid} onReady={setReady} open={dock} onClose={() => setDock(false)} mode={mode} setMode={setMode} target={target} setTarget={setTarget} />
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
    "evidence": ("Additional details and sources", "补充信息与依据"),
    "chat": ("Continue in Today chat", "在今天的聊天中继续"),
    "quick": ("Quick Import", "快捷导入"),
    "voice": ("Voice input", "语音输入"),
    "roundtable": ("Roundtable", "圆桌会诊"),
    "skip": ("Skip for today", "今天先跳过"),
    "today": ("Use today", "仅今天使用"),
    "budget": ("Time available", "可用时间"),
    "draft_reminder": ("Draft a first reminder", "起草第一个提醒"),
    "reply": ("Open reply draft", "查看回复草稿"),
    "restore": ("Restore today's skipped suggestions", "恢复今天跳过的建议"),
    "saved": ("Autosaved on device", "已自动暂存到本机"),
    "new_draft": ("New draft", "新建草稿"),
    "save": ("Save on device", "暂存到本机"),
    "file": ("Review and file", "核对后收录"),
    "confirm": ("Smart Import", "智能识别并导入"),
    "add_task": ("Add private task", "加入私人待办"),
    "task": ("Task", "待办任务"),
    "memory_only": ("Draft stays on this page", "草稿仅保留在本页"),
    "failed": ("Draft not fully saved. Back it up before leaving.", "草稿未完整保存，离开前请备份"),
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
        assert route.request.method == "PUT"
        meta = json.loads(unquote(route.request.headers["x-orbit-upload-meta"]))
        receipts.append({**meta, "session": route.request.headers["x-orbit-csrf"]})
        file_id = f"{len(receipts):032x}"
        route.fulfill(status=201, json={
            "id": file_id, "url": f"{path}/{file_id}", "mime_type": meta["mime_type"],
            "filename": meta["filename"], "byte_size": len(route.request.post_data_buffer), "width": 1, "height": 1, "visibility": meta["visibility"],
        })
    elif route.request.method == "GET" and path in {f"/api/chat/attachments/{n:032x}" for n in range(1, len(receipts) + 1)}:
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
        Object.defineProperty(navigator, "clipboard", { value: {writeText: async value => { window.copied = value; }} });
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
        expect(page.locator(".app")).to_have_attribute("data-ready", "true")
        expect(dock).to_have_attribute("data-mode", mode)
        expect(dock).to_have_attribute("data-state", "open")
    def switch_user(uid):
        # React replaces the keyed dock on account changes. Its mode, visibility and speaker
        # can match the old dock, so wait for the new fixture effect before touching the editor.
        page.evaluate("uid => fixture.setUid(uid)", uid)
        page.wait_for_function("uid => fixture.uid === uid", arg=uid)
        expect(dock).to_have_attribute("data-state", "closed")
    def move_to(cabin):
        page.evaluate("cabin => fixture.setCabin(cabin)", cabin)
        page.wait_for_function("cabin => fixture.cabin === cabin", arg=cabin)
        move("router")
        expect(dock.locator(".dock-identity strong")).to_have_text("navi")
    def capture(**initial):
        page.evaluate("initial => fixture.openShare(initial)", initial)
    def close_modal():
        page.get_by_role("dialog").get_by_role("button").first.click()
    def expect_photo(name):
        tile = modal.locator(".import-shot-bar[data-state=ready]")
        expect(tile).to_have_attribute("aria-label", name)
        expect(tile).to_be_visible()
        expect(tile.locator("img")).to_have_js_property("naturalWidth", 1)
        expect(tile.locator(".upload-job-x")).to_be_enabled()
    def photo(name):
        modal.locator('input[capture="environment"]').set_input_files({"name": name, "mimeType": "image/png", "buffer": PNG})
        expect_photo(name)

    try:
        page.goto(f"{origin}/?lang={lang}&theme={theme}")
        page.wait_for_function("!!window.fixture")
        modal = page.get_by_role("dialog")
        dock = page.locator(".copilot-shell")
        chat = dock.locator("textarea")
        if width in (1440, 390) and theme == "light":
            move("router")
            multiline = "Kyoto Station\nCentral entrance"
            chat.fill("Kyoto")
            page.evaluate("fixture.setRemoteReply(true)")
            expect(dock.get_by_text("A newer answer", exact=True)).to_be_visible()
            chat.fill(multiline)
            assert page.evaluate("JSON.parse(localStorage.getItem('orbit.chat.draft.1.router')).replyToId") == 106
            expect(dock.get_by_text(label("saved"), exact=True)).to_be_visible()
            page.reload()
            page.wait_for_function("!!window.fixture")
            expect(chat).to_have_value(multiline)
            move("router")
            assert chat.evaluate("el => el.scrollHeight <= el.clientHeight + 2"), "Restored draft is clipped"
            chat.fill("")
            expect(chat).to_have_value("")
            page.reload()
            page.wait_for_function("!!window.fixture")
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
        archive = dock.locator(".conversation-archive")
        expect(archive).not_to_have_attribute("open", "")
        expect(dock.get_by_text("Private answer", exact=True)).to_have_count(0)
        archive.locator("summary").click()
        archive.get_by_role("button", name="roam", exact=True).click()
        expect(chat).to_have_count(0)
        expect(dock.get_by_text("Private answer", exact=True)).to_be_visible()
        fields = dock.locator(".chat-entry-field")
        expect(fields).to_have_count(4)
        expect(fields.locator("button")).to_have_count(2)
        expect(fields.nth(2).locator("button")).to_have_count(0)
        expect(fields.nth(3).locator("button")).to_have_count(0)
        fields.first.locator("button").click()
        assert page.evaluate("window.copied") == "HX718"
        geometry(dock, width, height)
        dock.locator("footer.dock-composer button").click()
        expect(dock.get_by_text("Private answer", exact=True)).to_have_count(0)
        expect(dock.locator(".dock-identity strong")).to_have_text("navi")
        dock.locator(".conversation-choice").click()
        archive.locator("summary").click()
        archive.get_by_role("button", name=label("roundtable"), exact=True).click()
        expect(chat).to_have_count(0)
        expect(dock.locator(".msg.agent:visible")).to_have_count(1)
        expect(dock.get_by_text("One actionable answer", exact=True)).to_be_visible()
        dock.locator("footer.dock-composer button").click()
        expect(chat).to_be_enabled()
        if deep:
            move("router")
            chat.fill("Existing Today draft")
            expect(chat).to_have_value("Existing Today draft")
        capture(text="Shared ticket", filename="shared.png", imageDataUrl="data:image/png;base64," + base64.b64encode(PNG).decode())
        expect(modal.locator("textarea")).to_have_value("Shared ticket")
        expect_photo("shared.png")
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
            move_to("trips")
            expect(chat).to_have_value("")
            chat.fill("Trip draft")
            choose_files(page, {"name": "scoped.png", "mimeType": "image/png", "buffer": PNG}, camera=True)
            expect(dock.locator('.dock-attachments > li[data-state=done][aria-label*="scoped.png"]')).to_be_visible()
            assert uploads[-1]["visibility"] == "private"
            assert uploads[-1]["session"] == "fixture-1"
            move_to("work")
            expect(chat).to_have_value("")
            expect(dock.locator(".dock-attachments")).to_have_count(0)
            page.reload()
            page.wait_for_function("!!window.fixture")
            move_to("trips")
            expect(chat).to_have_value("Trip draft")
            expect(dock.locator('.dock-attachments > li[data-state=done][aria-label*="scoped.png"]')).to_be_visible()
            switch_user(2)
            move_to("trips")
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
            queued = dock.locator('.dock-upload-job[data-state=queued][aria-label*="capture.png"]')
            expect(queued).to_be_visible()
            assert len(uploads) == 1
            queued.locator(".upload-job-action").click()
            expect(dock.locator('.dock-attachments > li[data-state=done][aria-label*="capture.png"]')).to_be_visible()
            assert uploads[-1]["visibility"] == "private"
            assert uploads[-1]["session"] == "fixture-2"
            switch_user(3)
            page.evaluate("fixture.setQuiet(true)")
            button("draft_reminder").click()
            expect(chat).to_have_value("Remind me tomorrow morning to bring my ID." if lang == "en" else "明天上午提醒我带证件")
        if width in (1440, 390) and theme == "light":
            switch_user(11)
            page.evaluate("fixture.setCabin('triage')")
            move_to("trips")
            expect(chat).to_have_value("")
            chat.fill("Unfinished")
            expect(chat).to_have_value("Unfinished")
            chat.fill("Unfinished itinerary")
            expect(chat).to_have_value("Unfinished itinerary")
            expect(dock.locator('.chat-destination [role="status"]')).to_have_text(label("saved"))
            expect(button("save")).to_have_count(0)
            open_tools(dock)
            expect(button("file")).to_be_visible()
            page.reload()
            page.wait_for_function("!!window.fixture")
            switch_user(11)
            page.evaluate("fixture.openQuickImport()")
            editor = modal.locator("textarea")
            rows = modal.locator(".private-inbox-item")
            modal.locator(".private-inbox summary").click()
            expect(rows).to_have_count(1)
            expect(rows).to_contain_text("Unfinished itinerary")
            rows.get_by_role("button").first.click()
            expect(editor).to_have_value("Unfinished itinerary")
            editor.fill("Revised itinerary")
            button("new_draft").click()
            expect(editor).to_have_value("")
            editor.fill("Independent draft")
            expect(modal.get_by_text(label("saved"), exact=True)).to_be_visible()
            close_modal()
            move_to("trips")
            expect(chat).to_have_value("Revised itinerary")
            open_tools(dock)
            button("file").click()
            expect(editor).to_have_value("Revised itinerary")
            expect(modal.locator(".input-route")).to_be_visible()
            close_modal()
            chat.fill("")
            page.evaluate("fixture.openQuickImport()")
            modal.locator(".private-inbox summary").click()
            expect(rows).to_have_count(1)
            expect(rows).to_contain_text("Independent draft")
            rows.get_by_role("button").last.click()
            expect(rows).to_have_count(0)
            close_modal()
            filed = []
            def file_draft(route):
                filed.append(route.request.post_data_json)
                if filed[-1].get("review_tasks"):
                    route.fulfill(json={"ok": True, "kind": "task", "review_task": True})
                else:
                    route.fulfill(json={"ok": True, "kind": "task", "id": 452, "summary": "Filed"})
            page.route("**/api/pwa/quick-ingest", file_draft)
            page.evaluate("fixture.selectTrip(8)")
            expect(dock.locator(".chat-destination")).to_contain_text("Trip B")
            chat.fill("Confirm this task")
            open_tools(dock)
            button("file").click()
            geometry(modal, width, height)
            expect(modal.locator(".input-route .select-btn").nth(1)).to_contain_text("Trip B")
            modal.locator(".input-route .select-btn").first.click()
            page.get_by_role("option", name=label("task"), exact=True).click()
            assert not filed
            button("add_task").click()
            expect(modal).to_have_count(0)
            expect(chat).to_have_value("")
            assert [item["text"] for item in filed] == ["Confirm this task"]
            page.evaluate("fixture.selectTrip(0)")
            page.evaluate("fixture.openQuickImport()")
            expect(editor).to_be_enabled()
            expect(rows).to_have_count(0)
            close_modal()
            page.evaluate("fixture.savePrivateInbox('Imported mail', [], 11, 7)")
            page.evaluate("fixture.openQuickImport()")
            modal.locator(".private-inbox summary").click()
            expect(rows).to_have_count(1)
            rows.get_by_role("button").first.click()
            expect(editor).to_have_value("Imported mail")
            expect(rows).to_have_count(0)
            button("review").click()
            expect(modal.locator(".input-route .select-btn").nth(1)).to_contain_text("Trip A")
            button("confirm").click()
            expect(modal).to_have_count(0)
            assert len(filed) == 3
            assert filed[-2]["trip_id"] == 7 and filed[-2]["review_tasks"] is True
            assert filed[-1]["target"] == "task" and "trip_id" not in filed[-1]
            assert filed[-1]["text"] == "Imported mail" and filed[-1]["request_id"]
            page.evaluate("fixture.openQuickImport()")
            expect(editor).to_be_enabled()
            expect(rows).to_have_count(0)
            close_modal()
            chat.fill("Remove on sign-out")
            expect(dock.locator('.chat-destination [role="status"]')).to_have_text(label("saved"))
            page.evaluate("fixture.clearPrivateInbox(11)")
            page.reload()
            page.wait_for_function("!!window.fixture")
            switch_user(11)
            move_to("trips")
            expect(chat).to_have_value("")
            page.evaluate("fixture.openQuickImport()")
            expect(editor).to_be_enabled()
            expect(rows).to_have_count(0)
            close_modal()
            if deep:
                switch_user(1)
                move_to("trips")
                expect(chat).to_have_value("Trip draft")
            page.evaluate("localStorage.setItem('orbit.device.no-cache', '1')")
            switch_user(12)
            move_to("trips")
            chat.fill("Temporary input")
            expect(dock.get_by_text(label("memory_only"), exact=True)).to_be_visible()
            assert not page.evaluate("Object.keys(localStorage).some(key => key.startsWith('orbit.chat.draft.12.'))")
            page.evaluate("localStorage.removeItem('orbit.device.no-cache')")
            page.add_init_script("""
                Object.defineProperty(window, "indexedDB", { value: undefined });
                Storage.prototype.setItem = () => { throw new DOMException("Storage denied", "QuotaExceededError"); };
            """)
            page.reload()
            page.wait_for_function("!!window.fixture")
            switch_user(12)
            move_to("trips")
            expect(chat).to_have_value("")
            chat.fill("Unsaved draft")
            expect(dock.get_by_text(label("failed"), exact=True)).to_be_visible()
            expect(chat).to_have_value("Unsaved draft")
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
