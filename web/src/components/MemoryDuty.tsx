import { useState } from "react";
import { BookOpen, CalendarClock, Plus, Radar, Trash2, Undo2 } from "lucide-react";
import { api } from "../api";
import { useApp } from "../ctx";
import type { AutopilotRun, CompanionMemory, MemoryCategory } from "../types";
import { Empty, Select } from "../ui";

const CATEGORIES: MemoryCategory[] = ["preference", "schedule_rule", "fact", "style"];
const AGENT_SLUGS: Record<string, string> = { orbit: "navi", atlas: "tempo", voyager: "roam", pace: "iggy", hearth: "scout" };

export function MemoryDuty() {
  const { state, locale, t, run, toast } = useApp();
  const [agentKey, setAgentKey] = useState(state.agents[0]?.slug ?? "orbit");
  const [category, setCategory] = useState<MemoryCategory>("preference");
  const [content, setContent] = useState("");
  const [pending, setPending] = useState("");
  const memories = state.memories ?? [];
  const runs = state.autopilot_runs ?? [];
  const dateFormat = new Intl.DateTimeFormat(locale === "zh" ? "zh-CN" : "en-US", {
    timeZone: state.user.home_timezone, dateStyle: "medium", timeStyle: "short",
  });
  const agentName = (key: string) => state.agents.find((agent) => agent.slug === (AGENT_SLUGS[key] ?? key))?.name ?? key;

  async function mutate<T>(key: string, request: () => Promise<T>) {
    if (pending) return;
    setPending(key);
    try {
      return await run(request);
    } finally {
      setPending("");
    }
  }

  async function addMemory() {
    const value = content.trim();
    if (!value) return;
    const saved = await mutate("add", () => api<CompanionMemory>("/api/memories", "POST", {
      agent_key: agentKey, category, content: value,
    }));
    if (saved) setContent((current) => current.trim() === value ? "" : current);
  }

  async function runDuty() {
    const result = await mutate("duty", () => api<{ runs: AutopilotRun[] }>("/api/agents/run-duty", "POST"));
    if (result) toast(t(result.runs.length ? "dutyRunDone" : "dutyNothingNew"));
  }

  return (
    <div className="memory-duty">
      <section className="card pad stack memory-bank" aria-labelledby="memory-bank-title">
        <header className="memory-section-head">
          <BookOpen size={18} strokeWidth={1.65} aria-hidden="true" />
          <h2 id="memory-bank-title">{t("memoryBank")}</h2>
        </header>
        <form className="memory-form" onSubmit={(event) => { event.preventDefault(); void addMemory(); }}>
          <div className="memory-options">
            <div className="field">
              <span>{t("memoryCompanion")}</span>
              <Select ariaLabel={t("memoryCompanion")} value={agentKey} onChange={setAgentKey}
                options={state.agents.map((agent) => ({ value: agent.slug, label: agent.name }))} />
            </div>
            <div className="field">
              <span>{t("memoryCategory")}</span>
              <Select ariaLabel={t("memoryCategory")} value={category} onChange={(value) => setCategory(value as MemoryCategory)}
                options={CATEGORIES.map((value) => ({ value, label: t(`memoryCategory_${value}`) }))} />
            </div>
          </div>
          <label className="field">
            <span>{t("memoryContent")}</span>
            <input value={content} onChange={(event) => setContent(event.target.value)} maxLength={2000}
              placeholder={t("memoryContentPh")} required />
          </label>
          <button className="btn primary memory-add" disabled={Boolean(pending) || !content.trim()}>
            <Plus size={15} strokeWidth={1.65} aria-hidden="true" /> {t("add")}
          </button>
        </form>

        {memories.length === 0 && <Empty>{t("memoryEmpty")}</Empty>}
        {memories.length > 0 && (
          <ul className="memory-list">
            {memories.map((memory) => (
              <li key={memory.id} className="memory-entry" data-active={memory.active}>
                <div className="chips">
                  <span className="badge">{agentName(memory.agent_key)}</span>
                  <span className="badge">{t(`memoryCategory_${memory.category}`)}</span>
                  {memory.active && Object.keys(memory.rule_json).length > 0 && (
                    <span className="badge shield"><CalendarClock size={13} strokeWidth={1.65} aria-hidden="true" /> {t("memoryRuleActive")}</span>
                  )}
                </div>
                <p>{memory.content}</p>
                <div className="memory-actions">
                  <label className="switch">
                    <input type="checkbox" role="switch" aria-label={t("memoryActive")} checked={memory.active} disabled={Boolean(pending)}
                      onChange={(event) => {
                        const active = event.target.checked;
                        void mutate(memory.id, () => api(`/api/memories/${memory.id}`, "PATCH", { active }));
                      }} />
                    {t(memory.active ? "memoryActive" : "memoryPaused")}
                  </label>
                  <button
                    type="button"
                    className="icon-btn memory-delete"
                    aria-label={t("memoryDelete")}
                    title={t("memoryDelete")}
                    disabled={Boolean(pending)}
                    onClick={() => void mutate(String(memory.id), () => api<{ ok: boolean; trash_id?: number }>(`/api/memories/${memory.id}`, "DELETE")).then((res) => {
                      const days = state.trash_summary?.retention_days ?? state.user.trash_retention_days ?? 30;
                      if (res) toast(t("trashMovedToast", { n: days }), { undoTrashId: res.trash_id });
                    })}
                  >
                    <Trash2 size={16} strokeWidth={1.65} aria-hidden="true" />
                  </button>
                </div>
              </li>
            ))}
          </ul>
        )}
      </section>

      <section className="card pad stack duty-panel" aria-labelledby="duty-timeline-title">
        <header className="memory-section-head">
          <Radar size={18} strokeWidth={1.65} aria-hidden="true" />
          <h2 id="duty-timeline-title">{t("dutyTimeline")}</h2>
          <button type="button" className="btn primary duty-run" disabled={Boolean(pending)} aria-busy={pending === "duty"} onClick={() => void runDuty()}>
            {t(pending === "duty" ? "dutyRunning" : "dutyRunNow")}
          </button>
        </header>
        {runs.length === 0 && <Empty>{t("dutyEmpty")}</Empty>}
        {runs.length > 0 && (
          <ol className="duty-timeline">
            {runs.map((entry) => (
              <li className="duty-entry" data-status={entry.status} key={entry.id}>
                <div className="chips">
                  <span className="badge">{agentName(entry.agent_key)}</span>
                  <span className="badge">{t(`gear_${entry.gear}`)}</span>
                  <span className={`badge${entry.status === "completed" ? " shield" : ""}`}>{t(`dutyStatus_${entry.status}`)}</span>
                </div>
                <h3>{entry[`title_${locale}`] || entry.title}</h3>
                <p className="small muted">{entry[`summary_${locale}`] || entry.summary}</p>
                <div className="duty-entry-foot">
                  <time className="small muted tnum" dateTime={entry.created_at}>{dateFormat.format(new Date(entry.created_at))}</time>
                  {entry.status === "completed" && Object.keys(entry.undo_payload).length > 0 && (
                    <button type="button" className="btn sm" disabled={Boolean(pending)}
                      onClick={() => void mutate(entry.id, () => api(`/api/agents/runs/${entry.id}/undo`, "POST"))}>
                      <Undo2 size={15} strokeWidth={1.65} aria-hidden="true" /> {t("dutyUndo")}
                    </button>
                  )}
                </div>
              </li>
            ))}
          </ol>
        )}
      </section>
    </div>
  );
}
