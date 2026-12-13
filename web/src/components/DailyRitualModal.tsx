import { useState } from "react";
import { api } from "../api";
import { useApp } from "../ctx";
import { Modal, Seg } from "../ui";
import { CheckIcon } from "./Icons";

export function DailyRitualModal({ initialMode, onClose }: { initialMode: "kickoff" | "shutdown"; onClose: () => void }) {
  const { state, t, b, run, toast } = useApp();
  const [mode, setMode] = useState<"kickoff" | "shutdown">(initialMode);
  const [cap, setCap] = useState<number>(state.capacity.limit || 5);
  const openTasks = state.tasks.filter((x) => x.status === "backlog" || x.status === "in_progress").slice(0, 8);
  const [selected, setSelected] = useState<number[]>(() => openTasks.slice(0, 2).map((x) => x.id));
  const [roll, setRoll] = useState(true);
  const [dnd, setDnd] = useState(true);
  const [note, setNote] = useState("");
  const recentMoods = (state.journal_entries ?? []).slice(0, 3).map((j) => j.mood);
  const tiredCount = recentMoods.filter((m) => m === "tired" || m === "stressed").length;
  const heavyWeekFocus = (state.focus_summary?.week_focus_min ?? 0) >= 600;
  const fatigueCue = tiredCount >= 2 || heavyWeekFocus;

  function toggleTask(id: number) {
    setSelected((prev) => (prev.includes(id) ? prev.filter((x) => x !== id) : prev.length < 3 ? [...prev, id] : prev));
  }

  async function submitKickoff() {
    const ok = await run(() => api<{ slotted: number; skipped: { id: number; reason: "no_slot" | "capacity" | "unavailable" }[] }>("/api/rituals/kickoff", "POST", { task_ids: selected, capacity_hours: cap }));
    if (ok) {
      const skipped = ok.skipped;
      const reasons = (["no_slot", "capacity", "unavailable"] as const)
        .map((reason) => ({ reason, count: skipped.filter((item) => item.reason === reason).length }))
        .filter((entry) => entry.count > 0)
        .map((entry) => t(`todayKickoffSkip_${entry.reason}`, { n: entry.count }));
      toast(t("todayKickoffResult", { n: ok.slotted }) + (reasons.length ? ` · ${reasons.join(" · ")}` : ""));
      onClose();
    }
  }

  async function submitShutdown() {
    const ok = await run(() => api<{ rolled: number; remaining: number; focus_dnd: boolean }>("/api/rituals/shutdown", "POST", { roll_unfinished: roll, enable_dnd: dnd, note }));
    if (ok) {
      toast(t("todayShutdownResult", { rolled: ok.rolled, remaining: ok.remaining }) + ` · ${t(ok.focus_dnd ? "todayQuietOn" : "todayQuietOff")}`);
      onClose();
    }
  }

  return (
    <Modal title={mode === "kickoff" ? t("morningKickoff") : t("eveningShutdown")} closeLabel={t("close")} onClose={onClose}>
      <Seg
        value={mode}
        label={t("morningKickoff")}
        onChange={setMode}
        options={[
          { id: "kickoff", label: t("morningKickoff") },
          { id: "shutdown", label: t("eveningShutdown") },
        ]}
      />
      {mode === "kickoff" ? (
        <div className="stack">
          <p className="muted small">{t("kickoffHint")}</p>
          {fatigueCue && (
            <div className="notice small">
              <strong>Iggy · {t("iggyFatigueTitle")}</strong> — {t("iggyFatigueBody")}
            </div>
          )}
          <div className="field">
            <span>{t("capacityTarget")}</span>
            <div className="chips">
              {[4, 5, 6, 7].map((h) => (
                <button key={h} type="button" className="chip pick tnum" data-on={cap === h} onClick={() => setCap(h)}>
                  {h}{t("hrs")}
                </button>
              ))}
            </div>
          </div>
          <div className="field">
            <span>{t("pickTopTasks")} ({selected.length}/3)</span>
            <div className="card list">
              {openTasks.map((tk) => (
                <label key={tk.id} className="list-row check">
                  <input type="checkbox" checked={selected.includes(tk.id)} onChange={() => toggleTask(tk.id)} />
                  <span className="box"><CheckIcon size={13} /></span>
                  <span className="grow">{b(tk.title)}</span>
                  <span className="badge tnum" data-prio={tk.priority}>{tk.priority}</span>
                </label>
              ))}
            </div>
          </div>
          <div className="row-gap end">
            <button type="button" className="btn" onClick={onClose}>{t("cancel")}</button>
            <button type="button" className="btn primary" onClick={() => void submitKickoff()}>{t("startDay")}</button>
          </div>
        </div>
      ) : (
        <div className="stack">
          <p className="muted small">{t("shutdownHint")}</p>
          <label className="list-row check">
            <input type="checkbox" checked={roll} onChange={(e) => setRoll(e.target.checked)} />
            <span className="box"><CheckIcon size={13} /></span>
            <span className="grow">{t("rollUnfinished")}</span>
          </label>
          <label className="list-row check">
            <input type="checkbox" checked={dnd} onChange={(e) => setDnd(e.target.checked)} />
            <span className="box"><CheckIcon size={13} /></span>
            <span className="grow">{t("enableQuietDnd")}</span>
          </label>
          <textarea className="area" rows={2} value={note} onChange={(e) => setNote(e.target.value)} placeholder={t("shutdownNotePh")} />
          <div className="row-gap end">
            <button type="button" className="btn" onClick={onClose}>{t("cancel")}</button>
            <button type="button" className="btn primary" onClick={() => void submitShutdown()}>{t("finishDay")}</button>
          </div>
        </div>
      )}
    </Modal>
  );
}
