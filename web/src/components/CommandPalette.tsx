import { useEffect, useMemo, useRef, useState } from "react";
import { useApp } from "../ctx";
import type { Cabin } from "../types";
import { SearchIcon } from "./Icons";

export function CommandPalette({ onClose, onReflow }: { onClose: () => void; onReflow: () => void }) {
  const { t, go, toggleLang, toggleTheme, openDock } = useApp();
  const [q, setQ] = useState("");
  const ref = useRef<HTMLInputElement>(null);
  useEffect(() => ref.current?.focus(), []);
  const items = useMemo(() => {
    const nav = (cabin: Cabin, key: string) => ({ id: cabin, label: t(key), keywords: `${key} ${cabin}`, run: () => go(cabin) });
    return [
      nav("triage", "navTriage"), nav("schedule", "navSchedule"), nav("work", "navWork"), nav("trips", "navTrips"),
      nav("life", "navLife"), nav("agents", "navAgents"),
      { id: "round", label: t("cmdRound"), keywords: "roundtable 圆桌 会诊", run: () => openDock("roundtable") },
      { id: "reflow", label: t("reflow"), keywords: "reflow 重排 conflict", run: onReflow },
      { id: "lang", label: t("cmdLang"), keywords: "language 语言 中文 english", run: toggleLang },
      { id: "theme", label: t("cmdTheme"), keywords: "theme dark light 主题 深色", run: toggleTheme },
    ];
  }, [t, go, openDock, onReflow, toggleLang, toggleTheme]);
  const needle = q.trim().toLowerCase();
  const shown = items.filter((i) => !needle || i.label.toLowerCase().includes(needle) || i.keywords.toLowerCase().includes(needle) || t(i.id).toLowerCase().includes(needle));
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
