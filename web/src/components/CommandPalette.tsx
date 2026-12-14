import { Fragment, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import {
  ArrowRight,
  BellRing,
  BookOpen,
  Brain,
  CalendarPlus,
  Globe,
  Languages,
  ListChecks,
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
import { api } from "../api";
import { useApp } from "../ctx";
import { CURRENT_VERSION } from "../releases";
import { useSwipeDismiss } from "../swipeBack";
import { clockIn, tzCity } from "../time";
import type { Cabin } from "../types";
import { CloseIcon, ConnectionsIcon, LedgerIcon, LifeIcon, ScheduleIcon, SearchIcon, SettingsIcon, TriageIcon, TripIcon, WorkIcon } from "./Icons";

const NAV_ICONS: Record<string, (p: { size?: number }) => JSX.Element> = {
  triage: TriageIcon, schedule: ScheduleIcon, work: WorkIcon, trips: TripIcon, ledger: LedgerIcon, life: LifeIcon, connections: ConnectionsIcon, agents: SettingsIcon,
};

function rowIcon(id: string): ReactNode {
  const p = { size: 15, strokeWidth: 1.75 };
  const Nav = NAV_ICONS[id];
  if (Nav) return <Nav size={16} />;
  if (id.startsWith("omni-task") || id === "dyn-task") return <ListChecks {...p} />;
  if (id.startsWith("omni-trip")) return <MapPin {...p} />;
  if (id.startsWith("dyn-tz")) return <Globe {...p} />;
  if (id.startsWith("dyn-block") || id.startsWith("omni-block")) return <CalendarPlus {...p} />;
  if (id.startsWith("omni-vault")) return <ShieldCheck {...p} />;
  if (id.startsWith("omni-habit")) return <Repeat {...p} />;
  if (id.startsWith("omni-journal")) return <BookOpen {...p} />;
  if (id.startsWith("omni-mem")) return <Brain {...p} />;
  if (id.startsWith("omni-contact")) return <Users {...p} />;
  const fixed: Record<string, ReactNode> = {
    "pwa-quick-import": <ScanLine {...p} />,
    "pwa-push-settings": <BellRing {...p} />,
    kickoff: <Sunrise {...p} />,
    shutdown: <Sunset {...p} />,
    round: <Users {...p} />,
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
  const { state, t, b, locale, cabin, go, toggleLang, toggleTheme, skin, toggleSkin, setMinimalTone, openDock, openRitual, openQuickImport, openTrash, setSecondary, setScheduleDate, run } = useApp();
  const [q, setQ] = useState("");
  const [activeIdx, setActiveIdx] = useState(0);
  const ref = useRef<HTMLInputElement>(null);
  const cardRef = useRef<HTMLDivElement>(null);
  useEffect(() => ref.current?.focus(), []);
  useSwipeDismiss(cardRef, { enabled: true, interactive: true, onDismiss: onClose });

  type PaletteRow = { id: string; label: string; sub?: string; badge?: string; keywords: string; run: () => void };

  const dynamicItems = useMemo(() => {
    const raw = q.trim();
    const out: PaletteRow[] = [];
    if (!raw) return out;

    // 1. "+ 15:00-16:00 Title" -> schedule block, or "+ Title" -> create task
    if (raw.startsWith("+") && raw.length > 2) {
      const body = raw.slice(1).trim();
      const tm = body.match(/^(\d{1,2}:\d{2})\s*[-–]\s*(\d{1,2}:\d{2})\s+(.+)$/);
      if (tm) {
        out.push({
          id: "dyn-block",
          label: t("cmdAddBlock", { q: body }),
          badge: t("navSchedule"),
          keywords: raw,
          run: () => { void run(() => api("/api/schedule/blocks", "POST", { title: tm[3], start: tm[1].padStart(5, "0"), end: tm[2].padStart(5, "0") })); go("schedule"); },
        });
      } else {
        const proj = state.projects.find((p) => p.domain === "work" && p.role !== "viewer") ?? state.projects[0];
        if (proj) {
          out.push({
            id: "dyn-task",
            label: t("cmdAddTask", { q: body }),
            badge: t("navWork"),
            keywords: raw,
            run: () => { void run(() => api("/api/tasks", "POST", { project_id: proj.id, title: body })); go("work"); },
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

    // 3. "@navi/@tempo/@forge/@roam/@iggy/@scout <prompt>" -> dispatch directly to companion
    const atm = raw.match(/^@(navi|tempo|forge|roam|iggy|scout)\s+(.+)$/i);
    if (atm) {
      const slug = atm[1].toLowerCase();
      const prompt = atm[2].trim();
      const ag = state.agents.find((a) => a.slug === slug);
      out.push({
        id: `dyn-ask-${slug}`,
        label: t("cmdAskAgent", { name: ag?.name ?? slug, q: prompt }),
        badge: ag?.name ?? slug,
        keywords: raw,
        run: () => {
          openDock("direct", slug);
          void run(() => api("/api/chat/send", "POST", { message: prompt, mode: "direct", cabin: "triage", target: slug }));
        },
      });
    }
    return out;
  }, [q, state, t, run, go, setSecondary, onTimezones, openDock]);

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
        run: () => {
          try { sessionStorage.setItem("orbit.focus_agents_tab", "time"); } catch { /* ignore */ }
          go("agents");
        },
      },
      { id: "kickoff", label: t("morningKickoff"), badge: t("cmdGroupAction"), keywords: "kickoff morning 晨间 开舱 仪式", run: () => openRitual("kickoff") },
      { id: "shutdown", label: t("eveningShutdown"), badge: t("cmdGroupAction"), keywords: "shutdown evening 晚间 收工 归档", run: () => openRitual("shutdown") },
      { id: "round", label: t("cmdRound"), badge: t("cmdGroupAction"), keywords: "roundtable 圆桌 会诊", run: () => openDock("roundtable") },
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
  }, [t, go, openDock, openRitual, openQuickImport, openTrash, onReflow, onOpenReleases, toggleLang, toggleTheme, skin, toggleSkin, setMinimalTone, state.trash_summary?.total, state.schedule, state.schedule_date, state.today, cabin]);

  const needle = q.trim().toLowerCase();

  const dataMatches = useMemo<PaletteRow[]>(() => {
    if (!needle || needle.startsWith("+") || needle.startsWith("@") || needle.startsWith("tz ")) return [];
    const out: PaletteRow[] = [];
    const hit = (s: string) => s.toLowerCase().includes(needle);

    for (const tk of state.tasks) {
      if (hit(tk.title.zh) || hit(tk.title.en) || hit(tk.priority)) {
        out.push({
          id: `omni-task-${tk.id}`,
          label: b(tk.title),
          sub: `${tk.priority}${tk.due_date ? ` · ${tk.due_date}` : ""}`,
          badge: t("navWork"),
          keywords: "",
          run: () => {
            try { sessionStorage.setItem("orbit.focus_task_id", String(tk.id)); } catch { /* ignore */ }
            go("work");
          },
        });
      }
      if (out.length >= 18) break;
    }
    for (const ti of state.trip_items) {
      if (hit(ti.title.zh) || hit(ti.title.en) || hit(ti.badge || "") || hit(ti.meta.zh) || hit(ti.meta.en)) {
        out.push({
          id: `omni-tripitem-${ti.id}`,
          label: `${ti.badge ? `${ti.badge} · ` : ""}${b(ti.title)}`,
          sub: `${ti.date || `D${ti.day}`}${ti.start ? ` ${ti.start}` : ""}`,
          badge: t("navTrips"),
          keywords: "",
          run: () => {
            try {
              sessionStorage.setItem("orbit.focus_trip_id", String(ti.project_id));
              sessionStorage.setItem("orbit.focus_trip_item_id", String(ti.id));
            } catch { /* ignore */ }
            go("trips");
            window.dispatchEvent(new Event("orbit:focus-trip"));
          },
        });
      }
      if (out.length >= 22) break;
    }
    for (const pr of state.projects) {
      if (hit(pr.name.zh) || hit(pr.name.en) || hit(pr.destination.zh) || hit(pr.destination.en)) {
        out.push({
          id: `omni-proj-${pr.id}`,
          label: b(pr.name),
          sub: pr.domain === "trip" ? `${b(pr.destination)} · ${pr.start_date}` : pr.cycle,
          badge: pr.domain === "trip" ? t("navTrips") : t("navWork"),
          keywords: "",
          run: () => {
            if (pr.domain === "trip") {
              try { sessionStorage.setItem("orbit.focus_trip_id", String(pr.id)); } catch { /* ignore */ }
              go("trips");
              window.dispatchEvent(new Event("orbit:focus-trip"));
            } else {
              go("work");
            }
          },
        });
      }
    }
    for (const blk of state.schedule) {
      if (hit(blk.title.zh) || hit(blk.title.en)) {
        out.push({
          id: `omni-blk-${blk.id}`,
          label: b(blk.title),
          sub: `${blk.date || state.schedule_date} ${blk.start}–${blk.end}`,
          badge: t("navSchedule"),
          keywords: "",
          run: () => {
            if (blk.date) setScheduleDate(blk.date);
            go("schedule");
          },
        });
      }
    }
    for (const v of state.life_vault) {
      if (hit(v.title.zh) || hit(v.title.en) || hit(v.note.zh) || hit(v.note.en)) {
        out.push({
          id: `omni-vault-${v.id}`,
          label: b(v.title),
          sub: v.expiry_date,
          badge: t("navLife"),
          keywords: "",
          run: () => {
            try { sessionStorage.setItem("orbit.focus_life_tab", "vault"); } catch { /* ignore */ }
            go("life");
          },
        });
      }
    }
    for (const h of state.habits) {
      if (hit(h.title)) {
        out.push({
          id: `omni-habit-${h.id}`,
          label: h.title,
          sub: `${h.current_streak}d`,
          badge: t("habitsTab"),
          keywords: "",
          run: () => {
            try { sessionStorage.setItem("orbit.focus_life_tab", "habits"); } catch { /* ignore */ }
            go("life");
          },
        });
      }
    }
    for (const j of state.journal_entries) {
      if (hit(j.title) || hit(j.body)) {
        out.push({
          id: `omni-journal-${j.id}`,
          label: j.title || j.body.slice(0, 48),
          sub: j.entry_date,
          badge: t("journalTab"),
          keywords: "",
          run: () => {
            try { sessionStorage.setItem("orbit.focus_life_tab", "journal"); } catch { /* ignore */ }
            go("life");
          },
        });
      }
    }
    for (const m of state.memories) {
      if (hit(m.content)) {
        out.push({
          id: `omni-mem-${m.id}`,
          label: m.content.slice(0, 64),
          sub: m.agent_key,
          badge: t("navAgents"),
          keywords: "",
          run: () => {
            try { sessionStorage.setItem("orbit.focus_agents_tab", "memory"); } catch { /* ignore */ }
            go("agents");
          },
        });
      }
    }
    for (const f of state.connections?.friends ?? []) {
      if (hit(f.display_name) || hit(f.username) || hit(f.alias) || hit(f.role_title)) {
        out.push({
          id: `omni-contact-f-${f.friendship_id}`,
          label: `${f.alias || f.display_name} (@${f.username})`,
          sub: `${tzCity(f.timezone, locale)} · ${f.timezone.local_time}`,
          badge: t("navConnections"),
          keywords: "",
          run: () => go("connections"),
        });
      }
    }
    for (const c of state.connections?.external_contacts ?? []) {
      if (hit(c.display_name) || hit(c.handle) || hit(c.role_title) || hit(c.preferences)) {
        out.push({
          id: `omni-contact-c-${c.id}`,
          label: `${c.display_name}${c.handle ? ` (${c.handle})` : ""}`,
          sub: `${c.role_title ? `${c.role_title} · ` : ""}${tzCity(c.timezone, locale)}`,
          badge: t("navConnections"),
          keywords: "",
          run: () => go("connections"),
        });
      }
    }
    return out.slice(0, 24);
  }, [needle, state, b, t, go, setScheduleDate]);

  const shown = [
    ...dynamicItems,
    ...dataMatches,
    ...items.filter((i) => !needle || i.label.toLowerCase().includes(needle) || i.keywords.toLowerCase().includes(needle) || t(i.id).toLowerCase().includes(needle)),
  ];

  useEffect(() => { setActiveIdx(0); }, [q]);

  const execAt = (idx: number) => {
    const item = shown[idx];
    if (!item) return;
    item.run();
    onClose();
  };

  return (
    <div className="scrim top" onMouseDown={onClose}>
      <div ref={cardRef} className="palette" role="dialog" aria-modal="true" aria-label={t("cmdk")} onMouseDown={(e) => e.stopPropagation()}>
        <div className="palette-in"><SearchIcon size={18} />
          <input ref={ref} value={q} onChange={(e) => setQ(e.target.value)} placeholder={t("cmdPh")} aria-label={t("cmdk")}
            onKeyDown={(e) => {
              if (e.key === "ArrowDown") { e.preventDefault(); setActiveIdx((i) => Math.min(shown.length - 1, i + 1)); }
              else if (e.key === "ArrowUp") { e.preventDefault(); setActiveIdx((i) => Math.max(0, i - 1)); }
              else if (e.key === "Enter" && shown[activeIdx]) { e.preventDefault(); execAt(activeIdx); }
            }} />
          <button type="button" className="icon-btn sm" onClick={onClose} aria-label={t("close")} title={t("close")}>
            <CloseIcon size={16} />
          </button>
        </div>
        <div className="palette-list">
          {shown.map((i, idx) => {
            const group = NAV_ICONS[i.id] ? "nav" : i.id.startsWith("omni-") || i.id.startsWith("dyn-") ? "match" : "cmd";
            const prevItem = idx > 0 ? shown[idx - 1] : undefined;
            const prevGroup = prevItem ? (NAV_ICONS[prevItem.id] ? "nav" : prevItem.id.startsWith("omni-") || prevItem.id.startsWith("dyn-") ? "match" : "cmd") : "";
            const groupLabel = group === "nav" ? t("cmdGroupNav") : group === "match" ? t("cmdGroupMatch") : t("cmdGroupAction");
            return (
              <Fragment key={i.id}>
                {group !== prevGroup && <div className="palette-group" aria-hidden="true">{groupLabel}</div>}
                <button type="button" className="palette-row" data-active={idx === activeIdx || undefined}
                  onMouseEnter={() => setActiveIdx(idx)}
                  onClick={() => execAt(idx)}>
                  <span className="palette-ic" aria-hidden="true">{rowIcon(i.id)}</span>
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
          {shown.length === 0 && <div className="empty">{t("noMatch")}</div>}
        </div>
        <div className="palette-foot" aria-hidden="true">
          <span><kbd>↑</kbd><kbd>↓</kbd>{t("cmdHintMove")}</span>
          <span><kbd>↵</kbd>{t("cmdHintRun")}</span>
          <span><kbd>esc</kbd>{t("close")}</span>
        </div>
      </div>
    </div>
  );
}
