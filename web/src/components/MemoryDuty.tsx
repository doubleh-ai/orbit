import { useRef, useState } from "react";
import { BookOpen, CalendarClock, Plus, Radar, Trash2, Undo2 } from "lucide-react";
import { api } from "../api";
import { useApp } from "../ctx";
import type { AutopilotRun, CompanionMemory, MemoryCategory, MemoryScope } from "../types";
import { wallTimeField, wallTimeSeconds } from "../time";
import { Empty, Select, Switch } from "../ui";

const CATEGORIES: MemoryCategory[] = ["preference", "schedule_rule", "fact", "style"];
const AGENT_SLUGS: Record<string, string> = { orbit: "navi", atlas: "tempo", voyager: "roam", pace: "iggy", hearth: "scout" };

export function MemoryDuty() {
  const { state, locale, t, b, run, toast } = useApp();
  const [agentKey, setAgentKey] = useState(state.agents[0]?.slug ?? "orbit");
  const [category, setCategory] = useState<MemoryCategory>("preference");
  const [content, setContent] = useState("");
  const [pending, setPending] = useState("");
  const [scope, setScope] = useState<MemoryScope>("global");
  const [project, setProject] = useState("");
  const [expires, setExpires] = useState("");
  const [exception, setException] = useState(false);
  const [editing, setEditing] = useState("");
  const form = useRef<HTMLFormElement>(null);
  const tz = state.user.home_timezone;
  const targets = state.projects.filter((p) => scope === "trip" ? p.domain === "trip" && p.start_date && p.end_date : p.domain !== "trip");
  const needsTarget = scope === "trip" || scope === "project";
  function editMemory(memory?: CompanionMemory) {
    setEditing(memory?.id ?? "");
    setScope(memory?.scope ?? "global");
    setExpires(memory?.expires_at ? wallTimeField(memory.expires_at, tz) : "");
    setException(!!memory?.exception);
    setProject(memory?.project_id ? String(memory.project_id) : "");
    setContent(memory?.content ?? "");
    if (memory) {
      setAgentKey(AGENT_SLUGS[memory.agent_key] ?? memory.agent_key);
      setCategory(memory.category);
      form.current?.scrollIntoView({ block:"center" });
      form.current?.querySelector<HTMLInputElement>('input[type="text"]')?.focus();
    }
  }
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
    const expiry = expires ? wallTimeSeconds(expires,tz) : null;
    if (expires && (!expiry || expiry <= Date.now()/1000)) { toast(t("todayNextTime")); return; }
    const saved = await mutate("add", () => api<CompanionMemory>(editing ? "/api/memories/" + editing : "/api/memories", editing ? "PATCH" : "POST", {
      agent_key: agentKey, category, content: value, scope, project_id: needsTarget ? Number(project) : null,
      expires_at: expiry, exception: category === "schedule_rule" && exception,
    }));
    if (saved) editMemory();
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
        <form ref={form} className="memory-form" onSubmit={(event) => { event.preventDefault(); void addMemory(); }}>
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
          <div className="memory-options">
            <div className="field">
              <span>{t("rememberScope")}</span>
              <Select ariaLabel={t("rememberScope")} value={scope} onChange={(v) => {setScope(v as MemoryScope);setProject("");}}
                options={["global", "once", "project", "trip"].map((value) => ({value, label:t(`remember_${value}`)}))} />
            </div>
            {needsTarget && <div className="field"><span>{t("rememberWhere")}</span>
              <Select ariaLabel={t("rememberWhere")} value={project} onChange={setProject}
                options={[{value:"",label:t("rememberWhere")}, ...targets.map((p) => ({value: String(p.id), label:b(p.name)}))]} /></div>}
            <label className="field care-wide"><span>{t("rememberExpires")} · {tz}</span>
              <input type="datetime-local" value={expires} onChange={(event) => setExpires(event.target.value)} />
            </label>
            {category === "schedule_rule" && <label className="switch care-wide"><Switch label={t("rememberExcept")} checked={exception} onChange={setException} /> {t("rememberExcept")}</label>}
            {category === "schedule_rule" && exception && <p className="muted small care-wide">{t("rememberExHint")}</p>}
          </div>
          <label className="field">
            <span>{t("memoryContent")}</span>
            <input type="text" value={content} onChange={(event) => setContent(event.target.value)} maxLength={2000}
              placeholder={t("memoryContentPh")} required />
          </label>
          <button className="btn primary memory-add" disabled={Boolean(pending) || !content.trim() || (needsTarget && !targets.some((p) => String(p.id) === project))}>
            {!editing && <Plus size={15} strokeWidth={1.65} aria-hidden="true" />} {t(editing ? "save" : "add")}
          </button>
          {editing && <button type="button" className="btn sm" onClick={() => editMemory()}>{t("cancel")}</button>}
        </form>

        {memories.length === 0 && <Empty>{t("memoryEmpty")}</Empty>}
        {memories.length > 0 && (
          <ul className="memory-list">
            {memories.map((memory) => (
              <li key={memory.id} className="memory-entry" data-active={memory.active}>
                <div className="chips">
                  <span className="badge">{agentName(memory.agent_key)}</span>
                  <span className="badge">{t(`memoryCategory_${memory.category}`)}</span>
                  {memory.active && !memory.expired && Object.keys(memory.rule_json).length > 0 && (
                    <span className="badge shield"><CalendarClock size={13} strokeWidth={1.65} aria-hidden="true" /> {t("memoryRuleActive")}</span>
                  )}
                </div>
                <small className="muted">{t(`remember_source_${memory.source}`)} · {t(`remember_${memory.scope ?? "global"}`)}
                  {state.projects.filter((p) => p.id === memory.project_id).map((p) => " · " + b(p.name))}
                  {memory.expires_at ? " · " + dateFormat.format(memory.expires_at * 1000) : ""}
                  {memory.expired && " · " + t("rememberExpired")}
                  {memory.exception && " · " + t("rememberExcept")}
                </small>
                <p>{memory.content}</p>
                <div className="memory-actions">
                  <button type="button" className="btn ghost sm" disabled={!!pending} onClick={() => editMemory(memory)}>{t("rememberChange")}</button>
                  <label className="switch">
                    <Switch label={t("memoryActive")} checked={memory.active} disabled={Boolean(pending)}
                      onChange={(active) => void mutate(memory.id, () => api(`/api/memories/${memory.id}`, "PATCH", { active }))} />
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
