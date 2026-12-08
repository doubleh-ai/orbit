import { useEffect, useMemo, useRef, useState } from "react";
import { api } from "../api";
import { useApp } from "../ctx";
import { CURRENT_VERSION } from "../releases";
import { clockIn } from "../time";
import type { Cabin } from "../types";
import { SearchIcon } from "./Icons";

export function CommandPalette({ onClose, onReflow, onOpenReleases }: { onClose: () => void; onReflow: () => void; onOpenReleases: () => void }) {
  const { state, t, go, toggleLang, toggleTheme, openDock, openRitual, setSecondary, run, toast } = useApp();
  const [q, setQ] = useState("");
  const ref = useRef<HTMLInputElement>(null);
  useEffect(() => ref.current?.focus(), []);

  const dynamicItems = useMemo(() => {
    const raw = q.trim();
    const out: { id: string; label: string; keywords: string; run: () => void }[] = [];
    if (!raw) return out;

    // 1. "+ 15:00-16:00 Title" -> schedule block, or "+ Title" -> create task
    if (raw.startsWith("+") && raw.length > 2) {
      const body = raw.slice(1).trim();
      const tm = body.match(/^(\d{1,2}:\d{2})\s*[-–]\s*(\d{1,2}:\d{2})\s+(.+)$/);
      if (tm) {
        out.push({
          id: "dyn-block",
          label: t("cmdAddBlock", { q: body }),
          keywords: raw,
          run: () => { void run(() => api("/api/schedule/blocks", "POST", { title: tm[3], start: tm[1].padStart(5, "0"), end: tm[2].padStart(5, "0") })); go("schedule"); },
        });
      } else {
        const proj = state.projects.find((p) => p.domain === "work" && p.role !== "viewer") ?? state.projects[0];
        if (proj) {
          out.push({
            id: "dyn-task",
            label: t("cmdAddTask", { q: body }),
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
        if (c.city.toLowerCase().includes(needle) || c.tz.toLowerCase().includes(needle)) {
          out.push({
            id: `dyn-tz-${c.tz}`,
            label: t("cmdTzSwitch", { city: c.city, time: clockIn(Date.now(), c.tz), off: c.offset }),
            keywords: raw,
            run: () => { setSecondary(c.tz); go("schedule"); },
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
        keywords: raw,
        run: () => {
          openDock("direct", slug);
          void run(() => api("/api/chat/send", "POST", { message: prompt, mode: "direct", cabin: "triage", target: slug }));
        },
      });
    }
    return out;
  }, [q, state, t, run, go, setSecondary, openDock]);

  const items = useMemo(() => {
    const nav = (cabin: Cabin, key: string) => ({ id: cabin, label: t(key), keywords: `${key} ${cabin}`, run: () => go(cabin) });
    return [
      nav("triage", "navTriage"), nav("schedule", "navSchedule"), nav("work", "navWork"), nav("trips", "navTrips"),
      nav("life", "navLife"), nav("agents", "navAgents"),
      { id: "kickoff", label: t("morningKickoff"), keywords: "kickoff morning 晨间 开舱 仪式", run: () => openRitual("kickoff") },
      { id: "shutdown", label: t("eveningShutdown"), keywords: "shutdown evening 晚间 收工 归档", run: () => openRitual("shutdown") },
      { id: "prism", label: t("syncPrism"), keywords: "prism sync 投研 同步 脉搏", run: () => { void run(() => api("/api/bridge/prism/demo-sync", "POST")).then((ok) => { if (ok) toast(t("prismSynced")); }); } },
      { id: "round", label: t("cmdRound"), keywords: "roundtable 圆桌 会诊", run: () => openDock("roundtable") },
      { id: "reflow", label: t("reflow"), keywords: "reflow 重排 conflict", run: onReflow },
      { id: "lang", label: t("cmdLang"), keywords: "language 语言 中文 english", run: toggleLang },
      { id: "theme", label: t("cmdTheme"), keywords: "theme dark light 主题 深色", run: toggleTheme },
      { id: "whatsNew", label: t("cmdWhatsNew", { v: CURRENT_VERSION }), keywords: "version release changelog whats new 版本 更新 日志 新功能", run: onOpenReleases },
    ];
  }, [t, go, openDock, openRitual, onReflow, onOpenReleases, toggleLang, toggleTheme, run, toast]);

  const needle = q.trim().toLowerCase();
  const shown = [
    ...dynamicItems,
    ...items.filter((i) => !needle || i.label.toLowerCase().includes(needle) || i.keywords.toLowerCase().includes(needle) || t(i.id).toLowerCase().includes(needle)),
  ];

  return (
    <div className="scrim top" onMouseDown={onClose}>
      <div className="palette" role="dialog" aria-modal="true" aria-label={t("cmdk")} onMouseDown={(e) => e.stopPropagation()}>
        <label className="palette-in"><SearchIcon size={18} />
          <input ref={ref} value={q} onChange={(e) => setQ(e.target.value)} placeholder={t("cmdPh")}
            onKeyDown={(e) => { if (e.key === "Enter" && shown[0]) { shown[0].run(); onClose(); } }} />
        </label>
        <div className="palette-list">
          {shown.map((i) => <button type="button" key={i.id} onClick={() => { i.run(); onClose(); }}>{i.label}</button>)}
          {shown.length === 0 && <div className="empty">{t("noMatch")}</div>}
        </div>
      </div>
    </div>
  );
}
