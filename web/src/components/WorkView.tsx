import { useEffect, useState } from "react";
import { BookMarked, Clock, Copy, FileText, ListChecks, NotebookText, Plus, Search } from "lucide-react";
import { api, ApiError } from "../api";
import { useApp } from "../ctx";
import { shortDate, tzCity } from "../time";
import type { Task } from "../types";
import { Empty, Modal, Select, TzDot } from "../ui";
import { MascotAvatar, Monogram } from "./MascotAvatar";
import { ArrowRightIcon, FlagIcon, LockIcon, PaperclipIcon, PlusIcon, UsersIcon } from "./Icons";
import { MarkdownPreview, stripMarkdown, TaskDrawer } from "./TaskDrawer";
import "../styles/work-inspector.css";

const COLS: { id: Task["status"]; key: string }[] = [
  { id: "backlog", key: "colBacklog" },
  { id: "in_progress", key: "colDoing" },
  { id: "review", key: "colReview" },
  { id: "done", key: "colDone" },
];
const NEXT: Record<string, Task["status"]> = { backlog: "in_progress", in_progress: "review", review: "done" };

export function WorkView() {
  const { state, t, b, locale, run, toast } = useApp();
  const projects = state.projects.filter((p) => p.domain === "work");
  const [projectFilter, setProjectFilter] = useState<string | null>(null);
  const [priorityFilter, setPriorityFilter] = useState("");
  const [search, setSearch] = useState("");
  const [taskId, setTaskId] = useState<number | null>(null);
  const [newProject, setNewProject] = useState(false);
  const [creatingProject, setCreatingProject] = useState(false);
  const [invite, setInvite] = useState(false);
  const [drag, setDrag] = useState<number | null>(null);
  const [over, setOver] = useState<string | null>(null);
  const [reportOpen, setReportOpen] = useState(false);
  const [reportBusy, setReportBusy] = useState(false);
  const [reportData, setReportData] = useState<{ report: { markdown: string; engine: string }; stats: { done_count: number; active_count: number; overdue_count: number; focus_min: number } } | null>(null);

  useEffect(() => {
    try {
      const fid = sessionStorage.getItem("orbit.focus_task_id");
      if (fid) {
        sessionStorage.removeItem("orbit.focus_task_id");
        const num = Number(fid);
        if (Number.isFinite(num) && num > 0) setTaskId(num);
      }
    } catch { /* ignore */ }
  }, []);

  async function openWeeklyReport() {
    setReportOpen(true);
    setReportBusy(true);
    try {
      const res = await api<{ report: { markdown: string; engine: string }; stats: { done_count: number; active_count: number; overdue_count: number; focus_min: number } }>(
        "/api/work/weekly-report", "POST", { days: 7, project_id: project ? project.id : null },
      );
      setReportData(res);
    } catch {
      toast(t("actionFailed"));
    } finally {
      setReportBusy(false);
    }
  }
  const projectIds = new Set(projects.map((p) => p.id));
  const selectedScope = projectFilter ?? (projects[0] ? String(projects[0].id) : "all");
  const scope = selectedScope === "unassigned" || projectIds.has(Number(selectedScope)) ? selectedScope : "all";
  const project = projects.find((p) => String(p.id) === scope);
  const workTasks = state.tasks.filter((task) => task.project_id == null || projectIds.has(task.project_id));
  const cycleTasks = workTasks.filter((task) => scope === "all" || (scope === "unassigned" ? task.project_id == null : task.project_id === project?.id));
  const keyword = search.trim().toLocaleLowerCase(locale);
  const tasks = cycleTasks.filter((task) => (!priorityFilter || task.priority === priorityFilter) && (
    !keyword || [task.title.zh, task.title.en, task.notes_md ?? "", task.assignee].some((value) => value.toLocaleLowerCase(locale).includes(keyword))
  ));
  const done = cycleTasks.filter((task) => task.status === "done").length;
  const completion = cycleTasks.length ? Math.round(100 * done / cycleTasks.length) : 0;
  const highPriority = cycleTasks.filter((task) => task.status !== "done" && task.priority !== "P2").length;
  const activeTask = state.tasks.find((task) => task.id === taskId);
  const hasFilters = scope !== "all" || priorityFilter !== "" || search !== "";
  const agents = Object.fromEntries(state.agents.map((a) => [a.slug, a]));
  const canWrite = (task: Task) => task.project_id == null || state.projects.some((p) => p.id === task.project_id && p.role !== "viewer");
  const move = (id: number, status: Task["status"]) => run(() => api(`/api/tasks/${id}`, "PATCH", { status }));

  async function addTask(form: HTMLFormElement) {
    const title = String(new FormData(form).get("title") ?? "").trim();
    if (!title || !project) return;
    if (await run(() => api("/api/tasks", "POST", { project_id: project.id, title }))) form.reset();
  }

  async function createProject(form: HTMLFormElement) {
    const data = new FormData(form);
    const name = String(data.get("name")).trim();
    if (!name) return;
    setCreatingProject(true);
    try {
      const result = await run(() => api<{ id: number }>("/api/projects", "POST", {
        name, summary: String(data.get("summary")).trim(), target_date: String(data.get("target_date")),
        domain: "work", timezone: state.user.home_timezone,
      }));
      if (result) {
        setProjectFilter(String(result.id));
        setPriorityFilter("");
        setSearch("");
        setNewProject(false);
      }
    } finally {
      setCreatingProject(false);
    }
  }

  async function sendInvite(form: HTMLFormElement) {
    if (!project) return;
    const data = new FormData(form);
    try {
      await api(`/api/projects/${project.id}/members`, "POST", { username: String(data.get("username")).trim(), role: String(data.get("role")) });
      toast(t("inviteSent"));
      setInvite(false);
      await run(async () => undefined);
    } catch (e) {
      toast(e instanceof ApiError && e.status === 404 ? t("userNotFound") : t("inviteFailed"));
    }
  }

  return (
    <div className="stack-lg work-view">
      <section className="toolbar work-projects">
        <div className="chips" role="tablist" aria-label={t("navWork")}>
          {projects.map((p) => (
            <button type="button" key={p.id} role="tab" aria-selected={p.id === project?.id} className="chip pick" data-on={p.id === project?.id} onClick={() => setProjectFilter(String(p.id))}>
              {p.visibility === "private" ? <LockIcon size={14} /> : <UsersIcon size={14} />} <span>{b(p.name)}</span>
            </button>
          ))}
        </div>
        <div className="row-gap wrap">
          <button type="button" className="btn" onClick={() => void openWeeklyReport()}>
            <FileText size={15} strokeWidth={1.65} aria-hidden="true" /> {t("workWeeklyReport")}
          </button>
          <button type="button" className="btn primary" onClick={() => setNewProject(true)}><Plus size={15} strokeWidth={1.65} /> {t("newProject")}</button>
        </div>
      </section>

      {projects.length === 0 && <Empty>{t("noProjects")}</Empty>}
      {project && <section className="card proj-card">
        <div className="proj-head">
          <div className="grow">
            <h2>{b(project.name)}</h2>
            <p className="muted">{b(project.description)}</p>
            <div className="row-gap wrap">
              {project.cycle && <span className="badge">{t("cycle")} {project.cycle}</span>}
              <span className="badge">{project.visibility === "private" ? t("private") : t("sharedLive")}</span>
              <span className="badge">{t("projectTz")} {project.timezone}</span>
              {project.target_date && <span className="badge">{t("workProjectTarget")} {shortDate(project.target_date, locale)}</span>}
            </div>
          </div>
          <div className="members">
            {project.members.map((m) => (
              <span key={m.username} className="member" title={`${m.display_name} · ${m.timezone.tz}`}>
                <Monogram name={m.display_name} size={28} />
                <span className="member-meta">
                  <strong>{m.display_name}</strong>
                  <small className="tnum"><TzDot state={m.timezone.state} /> {tzCity(m.timezone, locale)} {m.timezone.local_time}</small>
                </span>
                <em>{t(`role_${m.role}`)}</em>
              </span>
            ))}
            {project.role === "owner" && <button type="button" className="btn sm" onClick={() => setInvite(true)}><PlusIcon size={14} /> {t("invite")}</button>}
          </div>
        </div>
        {project.role !== "viewer" && (
          <form className="proj-quick-add" onSubmit={(e) => { e.preventDefault(); void addTask(e.currentTarget); }}>
            <PlusIcon size={15} />
            <input name="title" className="plain" placeholder={t("taskPh")} maxLength={120} aria-label={t("newTask")} />
            <button className="btn primary sm">{t("newTask")}</button>
          </form>
        )}
      </section>}

      <section className="card work-board-tools" aria-label={t("workCycleVelocity")}>
        <div className="work-velocity">
          <h3>{t("workCycleVelocity")}</h3>
          <dl>
            <div><dt>{t("workTasksDone")}</dt><dd className="tnum">{done}/{cycleTasks.length}</dd></div>
            <div><dt>{t("workCompletion")}</dt><dd className="tnum">{completion}%</dd></div>
            <div><dt>{t("workHighPriority")}</dt><dd className="tnum">{highPriority}</dd></div>
          </dl>
        </div>
        <div className="toolbar work-filters">
          <div className="work-filter-select">
            <Select value={scope} onChange={setProjectFilter} ariaLabel={t("workProject")} options={[
              { value: "all", label: t("workAllProjects") },
              ...projects.map((p) => ({ value: String(p.id), label: b(p.name) })),
              { value: "unassigned", label: t("workNoProject") },
            ]} />
          </div>
          <div className="work-filter-select">
            <Select value={priorityFilter} onChange={setPriorityFilter} ariaLabel={t("workPriority")} options={[
              { value: "", label: t("workAllPriorities") },
              ...["P0", "P1", "P2"].map((priority) => ({ value: priority, label: priority })),
            ]} />
          </div>
          <label className="work-search">
            <Search size={15} strokeWidth={1.65} aria-hidden="true" />
            <input type="search" value={search} onChange={(event) => setSearch(event.target.value)} aria-label={t("workSearch")} placeholder={t("workSearch")} />
          </label>
          {hasFilters && <button type="button" className="btn ghost" onClick={() => { setProjectFilter("all"); setPriorityFilter(""); setSearch(""); }}>{t("workResetFilters")}</button>}
        </div>
      </section>

      <section className="kanban">
        {COLS.map((col) => {
          const items = tasks.filter((x) => x.status === col.id);
          return (
            <div
              key={col.id}
              className="col"
              data-col={col.id}
              data-over={over === col.id}
              onDragOver={(e) => { if (drag !== null) { e.preventDefault(); setOver(col.id); } }}
              onDragLeave={() => setOver(null)}
              onDrop={(e) => { e.preventDefault(); setOver(null); if (drag !== null) void move(drag, col.id); setDrag(null); }}
            >
              <header>
                <span className="col-title"><i className="col-dot" data-col={col.id} /><strong>{t(col.key)}</strong></span>
                <span className="col-cnt tnum">{items.length}</span>
              </header>
              {items.map((k) => {
                const agent = agents[k.assignee];
                const title = b(k.title);
                const subtaskTotal = k.subtasks_total ?? 0;
                const subtaskDone = k.subtasks_done ?? 0;
                const writable = canWrite(k);
                return (
                  <article key={k.id} data-task-id={k.id} className="task work-task" draggable={writable} onClick={() => setTaskId(k.id)} onDragStart={() => setDrag(k.id)} onDragEnd={() => { setDrag(null); setOver(null); }}>
                    <div className="task-top">
                      <span className="badge tnum" data-prio={k.priority}>{k.priority}</span>
                      {k.is_milestone && <span className="badge pin"><FlagIcon size={11} /></span>}
                      {subtaskTotal > 0 && <span className="badge tnum" title={t("workSubtaskProgress", { done: subtaskDone, total: subtaskTotal })}><ListChecks size={12} strokeWidth={1.65} aria-hidden="true" /> {subtaskDone}/{subtaskTotal}</span>}
                      {(k.actual_focus_min ?? 0) > 0 && <span className="badge shield tnum" title={t("workActualFocus")}><Clock size={11} strokeWidth={1.65} aria-hidden="true" /> {k.actual_focus_min}/{k.estimate_min || 30}m</span>}
                      {k.notes_md?.trim() && <span className="work-task-note" role="img" aria-label={t("workNotes")} title={t("workNotes")}><NotebookText size={14} strokeWidth={1.65} /></span>}
                      {k.due_date && <span className="task-due tnum">{shortDate(k.due_date, locale)}</span>}
                    </div>
                    <button type="button" className="task-t work-task-title" aria-label={t("workOpenTask", { title })}>{title}</button>
                    {k.artifact && <div className="row-gap wrap"><span className="badge"><PaperclipIcon size={12} /> <span className="work-task-artifact">{b(k.artifact)}</span></span></div>}
                    <div className="task-foot">
                      <span className="who" data-agent={k.assignee_kind !== "human"}>
                        {agent ? <MascotAvatar url={agent.avatar_url} name={agent.name} size={18} ring={false} /> : <Monogram name={k.assignee || "?"} size={18} />}
                        <span>{agent ? agent.name : k.assignee}</span>
                        <small className="muted tnum">· {t("appetite")} {k.appetite_blocks}</small>
                      </span>
                      {writable && NEXT[k.status] && (
                        <button type="button" className="link" onClick={(event) => { event.stopPropagation(); void move(k.id, NEXT[k.status]); }}>{t("advance")} <ArrowRightIcon size={13} /></button>
                      )}
                    </div>
                  </article>
                );
              })}
              {items.length === 0 && <div className="col-empty">{t("dropHere")}</div>}
            </div>
          );
        })}
      </section>

      {activeTask && <TaskDrawer key={activeTask.id} task={activeTask} canWrite={canWrite(activeTask)} projects={projects} onClose={() => setTaskId(null)} />}

      {reportOpen && (
        <Modal title={t("workWeeklyReport")} closeLabel={t("close")} onClose={() => setReportOpen(false)}>
          {reportBusy || !reportData ? (
            <p className="muted">{t("workWeeklyGenerating")}</p>
          ) : (
            <div className="stack">
              <div className="card metric-strip metric-strip-3">
                <div className="metric-cell"><div className="metric-lbl"><span>{t("workTasksDone")}</span></div><div className="metric-val tnum">{reportData.stats.done_count}</div></div>
                <div className="metric-cell"><div className="metric-lbl"><span>{t("colDoing")}</span></div><div className="metric-val tnum">{reportData.stats.active_count}</div></div>
                <div className="metric-cell"><div className="metric-lbl"><span>{t("workActualFocus")}</span></div><div className="metric-val tnum">{reportData.stats.focus_min}m</div></div>
              </div>
              <div className="report-doc">
                <MarkdownPreview text={reportData.report.markdown} empty="" />
              </div>
              <div className="row-gap wrap report-actions">
                <span className="badge">{reportData.report.engine}</span>
                <div className="grow" />
                <button
                  type="button"
                  className="btn sm"
                  onClick={async () => {
                    const ok = await run(() => api("/api/journal", "POST", {
                      entry_date: state.today,
                      mood: "focused",
                      title: t("workWeeklyJournalTitle", { d: state.today }),
                      body: stripMarkdown(reportData.report.markdown),
                    }));
                    if (ok) toast(t("workSavedToJournal"));
                  }}
                >
                  <BookMarked size={14} strokeWidth={1.65} aria-hidden="true" /> {t("workSaveToJournal")}
                </button>
                <button
                  type="button"
                  className="btn sm"
                  onClick={() => { void navigator.clipboard.writeText(stripMarkdown(reportData.report.markdown)).then(() => toast(t("copied"))); }}
                >
                  <Copy size={14} strokeWidth={1.65} aria-hidden="true" /> {t("workCopyPlain")}
                </button>
                <button
                  type="button"
                  className="btn ghost sm"
                  onClick={() => { void navigator.clipboard.writeText(reportData.report.markdown).then(() => toast(t("copied"))); }}
                >
                  {t("workCopyMd")}
                </button>
                <button type="button" className="btn primary sm" onClick={() => setReportOpen(false)}>{t("close")}</button>
              </div>
            </div>
          )}
        </Modal>
      )}

      {newProject && (
        <Modal title={t("newProject")} closeLabel={t("close")} onClose={() => setNewProject(false)}>
          <form className="stack work-project-form" onSubmit={(event) => { event.preventDefault(); void createProject(event.currentTarget); }}>
            <label className="field">{t("workProjectName")}<input name="name" required maxLength={60} autoFocus /></label>
            <label className="field">{t("workProjectSummary")}<textarea name="summary" rows={3} maxLength={2000} /></label>
            <label className="field">{t("workProjectTarget")}<input name="target_date" type="date" /></label>
            <div className="row-gap wrap end">
              <button type="button" className="btn" onClick={() => setNewProject(false)}>{t("cancel")}</button>
              <button className="btn primary" disabled={creatingProject}>{t(creatingProject ? "workSaving" : "create")}</button>
            </div>
          </form>
        </Modal>
      )}

      {invite && project && (
        <Modal title={t("inviteTitle")} closeLabel={t("close")} onClose={() => setInvite(false)}>
          <p className="muted">{t("inviteHint")}</p>
          <form className="stack" onSubmit={(e) => { e.preventDefault(); void sendInvite(e.currentTarget); }}>
            <input name="username" placeholder={t("inviteUser")} required minLength={3} maxLength={32} autoFocus />
            <Select name="role" ariaLabel={t("inviteTitle")} defaultValue="editor" options={[
              { value: "editor", label: t("role_editor") },
              { value: "viewer", label: t("role_viewer") },
            ]} />
            <div className="row-gap end"><button type="button" className="btn" onClick={() => setInvite(false)}>{t("cancel")}</button><button className="btn primary">{t("sendInvite")}</button></div>
          </form>
        </Modal>
      )}
    </div>
  );
}
