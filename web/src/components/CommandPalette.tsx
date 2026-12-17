import { Fragment, useId, useLayoutEffect, useMemo, useRef, useState, type ReactNode } from "react";
import {
  ArrowRight,
  BellRing,
  BookOpen,
  Brain,
  CalendarPlus,
  Globe,
  Languages,
  ListChecks,
  Mail,
  FolderOpen,
  MapPin,
  Moon,
  Palette,
  RefreshCw,
  Repeat,
  ScanLine,
  ShieldCheck,
  Sparkles,
  Sunrise,
  Sunset,
  Trash2,
  Users,
} from "lucide-react";
import { useModalFocus } from "../ui";
import { searchRecords } from "../searchRecords";
import { useLedgerSearch } from "../useLedgerSearch";
import { api, ApiError } from "../api";
import { CreationError } from "../creation";
import { useApp, useChatSelection } from "../ctx";
import { isTemporaryDevice } from "../devicePrivacy";
import { GOOGLE_CONNECTIONS_OPEN } from "../googleAvailability";
import { ASSISTANT_CHAT, assistantOf, latestReplyId } from "../assistant";
import { CURRENT_VERSION } from "../releaseVersion";
import { useSwipeDismiss } from "../swipeBack";
import { clockIn, tzCity } from "../time";
import type { Cabin } from "../types";
import { CloseIcon, ConnectionsIcon, LedgerIcon, LifeIcon, ScheduleIcon, SearchIcon, SettingsIcon, TriageIcon, TripIcon, WorkIcon } from "./Icons";

const NAV_ICONS: Record<string, (p: { size?: number }) => JSX.Element> = {
  triage: TriageIcon, schedule: ScheduleIcon, work: WorkIcon, trips: TripIcon, ledger: LedgerIcon, life: LifeIcon, connections: ConnectionsIcon, agents: SettingsIcon,
};

function rowIcon(id: string, cabin?: Cabin): ReactNode {
  const p = { size: 15, strokeWidth: 1.75 };
  const Nav = NAV_ICONS[cabin ?? id];
  if (Nav) return <Nav size={16} />;
  if (id === "omni-retry") return <RefreshCw {...p} />;
  if (id.startsWith("omni-book") || id.startsWith("omni-entry")) return <LedgerIcon size={16} />;
  if (id.startsWith("omni-task") || id.startsWith("dyn-task")) return <ListChecks {...p} />;
  if (id.startsWith("omni-trip")) return <MapPin {...p} />;
  if (id.startsWith("dyn-tz")) return <Globe {...p} />;
  if (id.startsWith("dyn-block") || id.startsWith("omni-blk")) return <CalendarPlus {...p} />;
  if (id.startsWith("omni-vault")) return <ShieldCheck {...p} />;
  if (id.startsWith("omni-habit")) return <Repeat {...p} />;
  if (id.startsWith("omni-journal")) return <BookOpen {...p} />;
  if (id.startsWith("omni-mem")) return <Brain {...p} />;
  if (id.startsWith("omni-contact")) return <Users {...p} />;
  const fixed: Record<string, ReactNode> = {
    "pwa-quick-import": <ScanLine {...p} />,
    "google-mail": <Mail {...p} />,
    "google-files": <FolderOpen {...p} />,
    "google-busy": <ScheduleIcon size={16} />,
    "pwa-push-settings": <BellRing {...p} />,
    kickoff: <Sunrise {...p} />,
    shutdown: <Sunset {...p} />,
    assistant: <Sparkles {...p} />,
    reflow: <RefreshCw {...p} />,
    lang: <Languages {...p} />,
    theme: <Moon {...p} />,
    skin: <Palette {...p} />,
    "minimal-graphite": <Palette {...p} />,
    "minimal-stone": <Palette {...p} />,
    trash: <Trash2 {...p} />,
    whatsNew: <Sparkles {...p} />,
  };
  return fixed[id] ?? <ArrowRight {...p} />;
}

export function CommandPalette({ onClose, onReflow, onTimezones, onOpenReleases }: {
  onClose: () => void; onReflow: () => void; onTimezones: () => void; onOpenReleases: () => void;
}) {
  const { drafts, offline, state, t, b, locale, cabin, go, toggleLang, toggleTheme, skin, toggleSkin, setMinimalTone, openDock, openRitual, openQuickImport, openTrash, setSecondary, scheduleDate, openScheduleDay, openRecord, run } = useApp();
  const selection = useChatSelection();
  const [q, setQ] = useState("");
  const [composing, setComposing] = useState(false);
  const advanceTo = useRef<number>();
  const [saving, setSaving] = useState(false);
  const [failure, setFailure] = useState("");
  const submitting = useRef(false);
  const [replyToId, setReplyToId] = useState<number>();
  function editQuery(next: string) {
    if (!q.trim() && next.trim()) setReplyToId(latestReplyId(state.messages));
    cursor.current = "keyboard";
    setPickedId(null);
    advanceTo.current = undefined;
    setLimit(24);
    setFailure("");
    setQ(next);
  }
  const [pickedId, setPickedId] = useState<string | null>(null);
  const listId = useId();
  const listRef = useRef<HTMLDivElement>(null);
  const cursor = useRef<"keyboard" | "pointer">("keyboard");
  const cardRef = useModalFocus(onClose);
  useLayoutEffect(() => {
    const layer = cardRef.current?.parentElement;
    const view = window.visualViewport;
    if (!layer || !view) return;
    const fit = () => {
      layer.style.setProperty("--search-height", view.height + "px");
      layer.style.setProperty("--search-top", view.offsetTop + "px");
      layer.toggleAttribute("data-kbd", Math.abs(view.scale - 1) < .02 && window.innerHeight - view.height > 100);
    };
    fit();
    view.addEventListener("resize", fit);
    view.addEventListener("scroll", fit);
    return () => {
      view.removeEventListener("resize", fit);
      view.removeEventListener("scroll", fit);
    };
  }, [cardRef]);
  useSwipeDismiss(cardRef, { enabled: true, interactive: true, onDismiss: onClose });

  type PaletteRow = { id: string; label: string; sub?: string; badge?: string; keywords: string } & (
    | { run: () => void }
    | { create: { path: string; data: { title: string; [key: string]: string | number } }; afterSave: (id: number) => void }
  );

  const dynamicItems = useMemo(() => {
    const raw = q.trim();
    const out: PaletteRow[] = [];
    if (!raw) return out;

    // 1. "+ 15:00-16:00 Title" -> schedule block, or "+ Title" -> create task
    if (raw.startsWith("+") && raw.length > 2) {
      const body = raw.slice(1).trim();
      const clock = body.replace(/^(\d{1,2})：(\d{2})/, "$1:$2")
        .replace(/([-–—~～]\s*\d{1,2})：(\d{2})/, "$1:$2");
      const tm = clock.match(/^(\d{1,2}:\d{2})\s*[-–—~～]\s*(\d{1,2}:\d{2})\s+(.+)$/);
      if (!tm && /^\d{1,2}:\d*\s*[-–—~～]/.test(clock)) return out;
      if (tm) {
        const start = tm[1].padStart(5, "0");
        const end = tm[2].padStart(5, "0");
        const valid = /^(?:[01]\d|2[0-3]):[0-5]\d$/;
        if (!valid.test(start) || !valid.test(end) || start >= end) return out;
        const date = cabin === "schedule" ? selection.date || scheduleDate : state.today;
        out.push({
          id: "dyn-block",
          label: t("cmdAddBlock", { q: body }), sub: date,
          badge: t("navSchedule"),
          keywords: raw,
          create: { path: "/api/schedule/blocks", data: { title: tm[3], start, end, date } },
          afterSave: id => openScheduleDay(date, id),
        });
      } else {
        const projects = state.projects.filter(p => p.domain === "work" && p.role !== "viewer");
        const selected = cabin === "work" ? projects.find(p => p.id === selection.project_id) : undefined;
        for (const project of selected ? [selected, ...projects.filter(p => p !== selected)] : projects) {
          out.push({
            id: `dyn-task-${project.id}`,
            label: t("cmdAddTask", { q: body }), sub: b(project.name),
            badge: t("navWork"),
            keywords: raw,
            create: { path: "/api/tasks", data: { project_id: project.id, title: body } },
            afterSave: id => openRecord({ cabin: "work", kind: "task", id }),
          });
        }
      }
    }

    // 2. "tz <city>" -> live clock preview + switch secondary timezone
    const tzm = raw.match(/^tz\s+(.+)$/i);
    if (tzm) {
      const needle = tzm[1].toLowerCase();
      for (const c of state.timezones.catalog) {
        if (c.city.toLowerCase().includes(needle) || c.tz.toLowerCase().includes(needle) || (c.city_name?.zh || "").includes(needle)) {
          out.push({
            id: `dyn-tz-${c.tz}`,
            label: t("cmdTzSwitch", { city: tzCity(c, locale), time: clockIn(Date.now(), c.tz), off: c.offset }),
            badge: t("navSchedule"),
            keywords: raw,
            run: () => { setSecondary(c.tz); onTimezones(); },
          });
        }
      }
    }

    // A quick message uses exactly the same assistant and page as the dock.
    const atm = raw.match(/^[@＠](?:navi|orbit)\s+(.+)$/i);
    const assistant = assistantOf(state.agents);
    if (atm && assistant) {
      const prompt = atm[1].trim();
      out.push({
        id: "dyn-ask-navi",
        label: t("cmdAskAgent", { name: assistant.name, q: prompt }),
        badge: assistant.name,
        keywords: raw,
        run: () => {
          openDock("router");
          void run(() => api("/api/chat/send", "POST", {
            ...ASSISTANT_CHAT, message: prompt, cabin, project_id: selection.project_id,
            page_context: selection, reply_to_id: replyToId,
          }));
        },
      });
    }
    return out;
  }, [q, state, t, b, locale, run, scheduleDate, openScheduleDay, openRecord, setSecondary, onTimezones, openDock, cabin, selection, replyToId]);

  const items = useMemo<PaletteRow[]>(() => {
    const nav = (cabin: Cabin, key: string): PaletteRow => ({ id: cabin, label: t(key), keywords: `${key} ${cabin}`, run: () => go(cabin) });
    return [
      nav("triage", "navTriage"), nav("schedule", "navSchedule"), nav("work", "navWork"), nav("trips", "navTrips"),
      nav("ledger", "navLedger"), nav("life", "navLife"), nav("connections", "navConnections"), nav("agents", "navAgents"),
      {
        id: "pwa-quick-import",
        label: t("pwaQuickImportTitle"),
        badge: t("cmdGroupAction"),
        keywords: "import share photo booking receipt 导入 截图 订单 小票",
        run: () => openQuickImport(),
      },
      {
        id: "pwa-push-settings",
        label: t("pwaCenterTitle"),
        badge: t("navAgents"),
        keywords: "pwa push notification ios android shortcut 推送 桌面 通知 快捷指令",
        run: () => openRecord({ cabin: "agents", kind: "notifications" }),
      },
      { id: "kickoff", label: t("morningKickoff"), badge: t("cmdGroupAction"), keywords: "kickoff morning 晨间 开舱 仪式", run: () => openRitual("kickoff") },
      { id: "shutdown", label: t("eveningShutdown"), badge: t("cmdGroupAction"), keywords: "shutdown evening 晚间 收工 归档", run: () => openRitual("shutdown") },
      { id: "assistant", label: t("perchOpenDock"), badge: t("cmdGroupAction"), keywords: "navi assistant 助手 伙伴", run: () => openDock("router") },
      ...(state.schedule.some((block) => block.conflict) ? [{
        id: "reflow", label: t("reflow"), badge: state.schedule_date || state.today, keywords: "reflow 重排 conflict", run: onReflow,
      }] : []),
      { id: "lang", label: t("cmdLang"), badge: t("cmdGroupAction"), keywords: "language 语言 中文 english", run: toggleLang },
      { id: "theme", label: t("cmdTheme"), badge: t("cmdGroupAction"), keywords: "theme dark light 主题 深色", run: toggleTheme },
      { id: "skin", label: t(skin === "minimal" ? "skinSwitchToCompanion" : "skinSwitchToMinimal"), badge: t("cmdGroupAction"), keywords: "skin minimal office companion 皮肤 简约 办公 灵动", run: toggleSkin },
      { id: "minimal-graphite", label: t("cmdMinimalGraphite"), badge: t("skinShortMinimal"), keywords: "minimal graphite obsidian linear vercel 曜石 精工 简约 配色", run: () => setMinimalTone("graphite") },
      { id: "minimal-stone", label: t("cmdMinimalStone"), badge: t("skinShortMinimal"), keywords: "minimal stone warm attio notion 温润 纸感 简约 配色", run: () => setMinimalTone("stone") },
      { id: "trash", label: t("cmdOpenTrash", { n: state.trash_summary?.total ?? 0 }), badge: t("trashBtn"), keywords: "trash recycle bin restore deleted 垃圾站 回收站 恢复 误删", run: () => openTrash(cabin) },
      { id: "whatsNew", label: t("cmdWhatsNew", { v: CURRENT_VERSION }), badge: CURRENT_VERSION, keywords: "version release changelog whats new 版本 更新 日志 新功能", run: onOpenReleases },
    ];
  }, [t, go, openRecord, openDock, openRitual, openQuickImport, openTrash, onReflow, onOpenReleases, toggleLang, toggleTheme, skin, toggleSkin, setMinimalTone, state.trash_summary?.total, state.schedule, state.schedule_date, state.today, cabin]);

  const needle = q.trim().toLowerCase();

  const [limit, setLimit] = useState(24);
  const history = useLedgerSearch(composing ? "" : needle, state, offline, limit);
  const dataMatches = useMemo(() => searchRecords(needle, { state, locale, t, b, openRecord, openScheduleDay }, history.items),
    [needle, state, locale, t, b, openRecord, openScheduleDay, history.items]);
  // Preserve an explicit keyboard/pointer choice when older matches arrive above it.
  const visible = pickedId ? Math.max(limit, dataMatches.findIndex(item => item.id === pickedId) + 1) : limit;
  useLayoutEffect(() => {
    const idx = advanceTo.current;
    if (idx === undefined || history.pending) return;
    advanceTo.current = undefined;
    setPickedId(dataMatches[idx]?.id ?? (history.failed ? "omni-retry" : null));
  }, [history.pending, history.failed, dataMatches, limit]);

  // Search-only shortcuts keep the default action list short. Navigation
  // never requests access or reads the user's messages, files or calendar.
  const sources: PaletteRow[] = !GOOGLE_CONNECTIONS_OPEN || !needle || offline || isTemporaryDevice() ? [] :
    ([["mail", "gMail", "google gmail email flight changes mailbox 谷歌 邮箱 机票 航班 改签邮件"],
      ["files", "gFiles", "google drive docs sheets 谷歌 云端硬盘 云盘 文件 文档 表格"],
      ["busy", "gBusy", "google calendar availability 谷歌 日历 忙闲"]] as const)
      .map(([section, key, keywords]) => ({
        id: "google-" + section, label: t(key), keywords, badge: t("gTitle"),
        run: () => openRecord({ cabin: "agents", kind: "google", section }),
      }))
      .filter(i => i.label.toLowerCase().includes(needle) || i.keywords.includes(needle));
  const shown = [
    ...dynamicItems,
    ...dataMatches.slice(0, visible),
    ...(dataMatches.length > visible || history.more ? [{ id: "omni-more", label: t("searchMore"), sub: undefined, badge: undefined,
      run: () => setLimit(visible + 24) }] : []),
    ...(history.failed ? [{ id: "omni-retry", label: t("searchHistoryRetry"), sub: undefined,
      badge: t("navLedger"), run: history.retry }] : []),
    ...sources,
    ...items.filter(i => !needle || i.label.toLowerCase().includes(needle) || i.keywords.toLowerCase().includes(needle)),
  ];
  // Never infer another project's consent from a read-only or aggregate page.
  // Pin explicit choices by ID so a background refresh can't retarget Enter.
  const needsProject = dynamicItems[0]?.id.startsWith("dyn-task-") &&
    (cabin === "work" ? dynamicItems[0].id !== `dyn-task-${selection.project_id}` : dynamicItems.length > 1);
  const activeIdx = pickedId !== null ? shown.findIndex(row => row.id === pickedId)
    : needsProject || !shown.length ? -1 : 0;
  const activeId = shown[activeIdx]?.id;
  useLayoutEffect(() => {
    const list = listRef.current;
    if (!list || typeof ResizeObserver === "undefined") return;
    // The keyboard or a validation message can shrink the results without a
    // new keystroke. Keep the selected row visible without chasing the mouse.
    const observer = new ResizeObserver(() => {
      if (cursor.current === "keyboard") list.querySelector("[data-active]")?.scrollIntoView({ block: "nearest" });
    });
    observer.observe(list);
    return () => observer.disconnect();
  }, []);
  useLayoutEffect(() => {
    if (cursor.current === "pointer") return;
    const list = listRef.current;
    if (!list) return;
    if (activeIdx <= 0) list.scrollTop = 0;
    else list.querySelector("[data-active]")?.scrollIntoView({ block: "nearest" });
  }, [activeIdx, activeId, q]);

  const execAt = async (idx: number) => {
    const item = shown[idx];
    if (!item || submitting.current) return;
    if ("create" in item) {
      const { path, data } = item.create;
      if (Array.from(data.title).length > 120) return setFailure("searchTooLong");
      if (!navigator.onLine) return setFailure("searchOffline");
      submitting.current = true;
      setSaving(true);
      setFailure("");
      try {
        const result = await run(async () => {
          try {
            const saved = await drafts.creations.submit(path, data);
            if (path === "/api/tasks") {
              for (const [scope, draft] of drafts.task) {
                if (draft.unconfirmed === saved.requestId) drafts.task.delete(scope);
              }
            }
            return saved;
          } catch (error) {
            setFailure(error instanceof CreationError ? error.key
              : error instanceof ApiError && error.status === 403 ? "readOnly" : "actionFailed");
            return null;
          }
        });
        // Escape, logout or a new overlay must not be followed by a late redirect.
        if (!result || !cardRef.current?.isConnected) return;
        item.afterSave(result.id);
        onClose();
      } finally {
        submitting.current = false;
        setSaving(false);
      }
      return;
    }
    if (item.id === "omni-more" || item.id === "omni-retry") {
      if (history.pending && advanceTo.current !== undefined) return;
      cursor.current = "keyboard";
      advanceTo.current = item.id === "omni-more" ? visible : (history.items?.length ?? 0);
      setPickedId(item.id);
      cardRef.current?.querySelector("input")?.focus({ preventScroll: true });
      item.run();
      return;
    }
    item.run();
    onClose();
  };

  return (
    <div className="scrim top search-layer" onMouseDown={onClose}>
      <div ref={cardRef} className="palette" role="dialog" aria-modal="true" aria-label={t("cmdk")} onMouseDown={(e) => e.stopPropagation()}>
        <div className="palette-in"><SearchIcon size={18} />
          <input role="combobox" aria-expanded="true" aria-autocomplete="list" aria-controls={listId}
            aria-activedescendant={activeId ? `${listId}-${activeId}` : undefined}
            onCompositionStart={() => setComposing(true)} onCompositionEnd={() => setComposing(false)}
            readOnly={saving} autoComplete="off" enterKeyHint="go" value={q} onChange={(e) => editQuery(e.target.value)} placeholder={t("cmdPh")} aria-label={t("cmdk")}
            onKeyDown={(e) => {
              if (composing || e.nativeEvent.isComposing || e.keyCode === 229) {
                e.stopPropagation();
                return;
              }
              if (saving) return;
              if (e.key === "ArrowDown" || e.key === "ArrowUp") {
                e.preventDefault();
                cursor.current = "keyboard";
                advanceTo.current = undefined;
                const next = activeIdx < 0 ? (e.key === "ArrowDown" ? 0 : shown.length - 1)
                  : Math.max(0, Math.min(shown.length - 1, activeIdx + (e.key === "ArrowDown" ? 1 : -1)));
                setPickedId(shown[next]?.id ?? null);
              }
              else if (e.key === "Enter" && shown[activeIdx]) { e.preventDefault(); void execAt(activeIdx); }
            }} />
          <button type="button" className="icon-btn sm" onClick={onClose} aria-label={t("close")} title={t("close")}>
            <CloseIcon size={16} />
          </button>
        </div>
        <div id={listId} ref={listRef} className="palette-list" role="listbox" aria-label={t("cmdk")}>
          {shown.map((i, idx) => {
            const group = NAV_ICONS[i.id] ? "nav" : i.id.startsWith("omni-") || i.id.startsWith("dyn-") ? "match" : "cmd";
            const prevItem = idx > 0 ? shown[idx - 1] : undefined;
            const prevGroup = prevItem ? (NAV_ICONS[prevItem.id] ? "nav" : prevItem.id.startsWith("omni-") || prevItem.id.startsWith("dyn-") ? "match" : "cmd") : "";
            const groupLabel = group === "nav" ? t("cmdGroupNav") : group === "match" ? t("cmdGroupMatch") : t("cmdGroupAction");
            return (
              <Fragment key={i.id}>
                {group !== prevGroup && <div className="palette-group" aria-hidden="true">{groupLabel}</div>}
                <button type="button" id={`${listId}-${i.id}`} role="option" aria-selected={idx === activeIdx}
                  tabIndex={-1} className="palette-row" data-active={idx === activeIdx || undefined}
                  onMouseDown={event => event.preventDefault()}
                  onMouseMove={() => { if (!saving && !needsProject) { cursor.current = "pointer"; advanceTo.current = undefined; setPickedId(i.id); } }}
                  disabled={saving} onClick={() => void execAt(idx)}>
                  <span className="palette-ic" aria-hidden="true">{rowIcon(i.id, "cabin" in i ? i.cabin : undefined)}</span>
                  <span className="palette-row-main">
                    <strong>{i.label}</strong>
                    {i.sub && <small className="muted tnum">{i.sub}</small>}
                  </span>
                  {i.badge && i.badge !== groupLabel && <span className="badge">{i.badge}</span>}
                  {idx === activeIdx && <kbd className="palette-enter" aria-hidden="true">↵</kbd>}
                </button>
              </Fragment>
            );
          })}
          {shown.length === 0 && !history.pending && !history.offline && <div className="empty" role="status">{t(needle.startsWith("+") && needle.length > 2
            ? (/^\+\s*\d{1,2}[:：]/.test(needle) ? "searchTimeInvalid" : "searchNoProject") : "noMatch")}</div>}
        </div>
        {(history.pending || history.offline) &&
          <div className="palette-feedback" role="status">{t(history.offline ? "searchHistoryOffline" : "searchHistoryLoading")}</div>}
        {(saving || failure || (needsProject && !activeId)) &&
          <div className="palette-feedback" role="status">{t(saving ? "searchSaving" : failure || "searchChooseProject")}</div>}
        <div className="palette-foot" aria-hidden="true">
          <span><kbd>↑</kbd><kbd>↓</kbd>{t("cmdHintMove")}</span>
          <span><kbd>↵</kbd>{t("cmdHintRun")}</span>
          <span><kbd>esc</kbd>{t("close")}</span>
        </div>
      </div>
    </div>
  );
}
