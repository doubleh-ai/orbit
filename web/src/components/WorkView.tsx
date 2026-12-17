import { ProjectRoster } from "./ProjectRoster";
import { assistantOf } from "../assistant";
import { QuickTaskForm } from "./QuickTaskForm";
import { EntityPicker } from "./EntityPicker";
import { CabinSectionNav } from "./CabinSectionNav";
import { MissingScope } from "./MissingScope";
import { useEffect, useLayoutEffect, useRef, useState } from "react";
import {
  AlertTriangle,
  BookMarked,
  CalendarRange,
  CheckCircle2,
  Clock,
  Copy,
  Diamond,
  Ellipsis,
  FileText,
  List,
  ListChecks,
  NotebookText,
  Plus,
  Search,
  Settings,
  Share2,
  Trash2,
  UserRoundPlus,
  XCircle,
} from "lucide-react";
import { api, ApiError } from "../api";
import { useAgentPage, useApp, useRecordTarget } from "../ctx";
import { shortDate, tzCity } from "../time";
import type { Project, ProjectHealth, Task } from "../types";
import { Empty, Modal, Seg, Select } from "../ui";
import { fmtTaskEstimate, useUiState } from "../uiCache";
import { MascotAvatar, Monogram } from "./MascotAvatar";
import { ArrowRightIcon, FlagIcon, PaperclipIcon, PlusIcon } from "./Icons";
import { MarkdownPreview, stripMarkdown, TaskDrawer } from "./TaskDrawer";
import { ShareProgressModal } from "./ShareProgressModal";
import "../styles/work-inspector.css";

const COLS: { id: Task["status"]; key: string }[] = [
  { id: "backlog", key: "colBacklog" },
  { id: "in_progress", key: "colDoing" },
  { id: "review", key: "colReview" },
  { id: "done", key: "colDone" },
];
const NEXT: Record<string, Task["status"]> = { backlog: "in_progress", in_progress: "review", review: "done" };

function HealthIcon({ health }: { health: ProjectHealth }) {
  if (health === "on_track") return <CheckCircle2 size={14} strokeWidth={1.85} />;
  if (health === "at_risk") return <AlertTriangle size={14} strokeWidth={1.85} />;
  return <XCircle size={14} strokeWidth={1.85} />;
}

type HealthDraft = { health: ProjectHealth; body: string; sending?: boolean };

function useWorkScope() {
  const { state, toast, t } = useApp();
  const uid = state.user.id;
  const projects = state.projects.filter((p) => p.domain === "work");
  const [projectFilter, setProjectFilter] = useUiState<string>(uid, "work.projectFilter", "");
  const [milestoneFilter, setMilestoneFilter] = useUiState<string>(uid, "work.milestoneFilter", "");
  const [priorityFilter, setPriorityFilter] = useUiState<string>(uid, "work.priorityFilter", "");
  const [search, setSearch] = useUiState<string>(uid, "work.search", "");
  const [viewMode, setViewMode] = useUiState<"board" | "list" | "timeline">(uid, "work.viewMode", "board");

  // Pin the first selection too. Recomputing projects[0] on refresh
  // would silently move the editor to a new project after access loss.
  const scope = projectFilter || (projects[0] ? String(projects[0].id) : "all");
  useLayoutEffect(() => {
    if (!projectFilter) setProjectFilter(scope);
  }, [scope, projectFilter, setProjectFilter]);
  const projectIds = new Set(projects.map(p => p.id));
  const project = projects.find(p => String(p.id) === scope);
  const missing = !project && scope !== "all" && scope !== "unassigned";
  const [healthDrafts, setHealthDrafts] = useState(() => new Map<number, HealthDraft>());
  const lastMilestones = useRef(new Map<string, string>()).current;
  const [selection, setSelection] = useState<Pick<Task, "id" | "project_id">>();
  const activeTask = !missing && selection ? state.tasks.find(task =>
    task.id === selection.id && task.project_id === selection.project_id) : undefined;
  useLayoutEffect(() => {
    const writable = new Set(state.projects.filter(p => p.domain === "work" && p.role !== "viewer").map(p => p.id));
    if ([...healthDrafts.keys()].some(id => !writable.has(id))) {
      setHealthDrafts(new Map([...healthDrafts].filter(([id]) => writable.has(id))));
    }
    for (const key of lastMilestones.keys()) if (!writable.has(Number(key))) lastMilestones.delete(key);
    if (selection && !activeTask) setSelection(undefined);
  }, [state.projects, healthDrafts, lastMilestones, selection, activeTask]);

  function chooseScope(next: string) {
    if (project && project.role !== "viewer") lastMilestones.set(scope, milestoneFilter);
    setProjectFilter(next);
    setMilestoneFilter(lastMilestones.get(next) ?? "");
    setSelection(undefined);
  }

  function setTaskId(id: number | null) {
    const task = state.tasks.find(row => row.id === id);
    setSelection(task && { id: task.id, project_id: task.project_id });
  }

  function revealTask(id: number) {
    const task = state.tasks.find(row => row.id === id);
    if (!task) return null;
    // The drawer also supports linked tasks from other cabins.
    if (task.project_id == null || projectIds.has(task.project_id)) {
      chooseScope(task.project_id == null ? "unassigned" : String(task.project_id));
      setMilestoneFilter("");
      setPriorityFilter("");
      setSearch("");
    } else if (missing) return null;
    setTaskId(task.id);
  }

  useRecordTarget("work", target => {
    if (target.kind === "task") return revealTask(target.id);
    if (!projectIds.has(target.id)) return null;
    chooseScope(String(target.id));
    setMilestoneFilter("");
    setPriorityFilter("");
    setSearch("");
    return ".work-context-bar h2";
  });

  useEffect(() => {
    const url = new URL(window.location.href);
    const linked = Number(url.searchParams.get("task"));
    let focused = 0;
    try {
      focused = Number(sessionStorage.getItem("orbit.focus_task_id"));
      sessionStorage.removeItem("orbit.focus_task_id");
    } catch { /* storage is optional */ }
    if (linked > 0) {
      url.searchParams.delete("task");
      window.history.replaceState(null, "", url.pathname + url.search + url.hash);
    }
    const id = linked > 0 ? linked : focused;
    if (id > 0 && revealTask(id) === null) toast(t("searchRecordMissing"));
  }, []);

  return { uid, projects, projectIds, project, scope, missing, chooseScope, healthDrafts, setHealthDrafts, activeTask, setTaskId,
    milestoneFilter, setMilestoneFilter, priorityFilter, setPriorityFilter, search, setSearch, viewMode, setViewMode };
}

export function WorkView() {
  const board = useWorkScope();
  // Dialogs and pending requests belong to this exact editor. Navigation
  // and deliberate drafts are kept outside its lifetime.
  return <ProjectBoard key={board.uid + "/" + board.scope + "/" + board.project?.role} board={board} />;
}

function ProjectBoard({ board }: { board: ReturnType<typeof useWorkScope> }) {
  const { projects, projectIds, project, scope, missing, chooseScope, healthDrafts, setHealthDrafts, activeTask, setTaskId,
    milestoneFilter, setMilestoneFilter, priorityFilter, setPriorityFilter, search, setSearch, viewMode, setViewMode } = board;
  const { state, drafts, t, b, locale, run, toast, dockOpen, openDock } = useApp();
  const [moreOpen, setMoreOpen] = useState(false);
  const moreRef = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!moreOpen) return;
    const onPointer = (event: PointerEvent) => {
      if (moreRef.current && !moreRef.current.contains(event.target as Node)) setMoreOpen(false);
    };
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        setMoreOpen(false);
        moreRef.current?.querySelector("button")?.focus();
      }
    };
    window.addEventListener("keydown", onKey);
    window.addEventListener("pointerdown", onPointer, true);
    return () => {
      window.removeEventListener("keydown", onKey);
      window.removeEventListener("pointerdown", onPointer, true);
    };
  }, [moreOpen]);
  const [chatTask, setChatTask] = useState<Pick<Task, "id" | "project_id">>();
  const [newProject, setNewProject] = useState(false);
  const [creatingProject, setCreatingProject] = useState(false);
  const [inviteProject, setInviteProject] = useState<number | null>(null);
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [confirmDeleteProj, setConfirmDeleteProj] = useState(false);
  const [healthOpen, setHealthOpen] = useState(false);
  const draft = project && healthDrafts.get(project.id);
  const healthDraft = draft?.health ?? project?.health ?? "on_track";
  const healthSummary = draft?.body ?? "";
  function editHealth(next: HealthDraft) {
    if (!project || project.role === "viewer") return;
    setHealthDrafts(current => new Map(current).set(project.id, next));
  }
  const [msModalOpen, setMsModalOpen] = useState(false);
  const [shareOpen, setShareOpen] = useState<number>();

  const [drag, setDrag] = useState<Pick<Task, "id" | "project_id"> | null>(null);
  const [over, setOver] = useState<string | null>(null);
  const reportRequest = useRef(0);
  const [reportOpen, setReportOpen] = useState(false);
  const [reportBusy, setReportBusy] = useState(false);
  const [reportData, setReportData] = useState<{ report: { markdown: string; engine: string }; stats: { done_count: number; active_count: number; overdue_count: number; focus_min: number } } | null>(null);

  const milestones = project?.milestones ?? [];
  const milestoneMap = new Map(milestones.map((m) => [m.id, m]));
  const activeMsFilter = milestoneFilter && milestones.some((m) => String(m.id) === milestoneFilter) ? milestoneFilter : "";

  const workTasks = state.tasks.filter((task) => task.project_id == null || projectIds.has(task.project_id));
  const cycleTasks = workTasks.filter((task) => scope === "all" || (scope === "unassigned" ? task.project_id == null : task.project_id === project?.id));
  const keyword = search.trim().toLocaleLowerCase(locale);
  const tasks = cycleTasks.filter((task) =>
    (!priorityFilter || task.priority === priorityFilter)
    && (!activeMsFilter || String(task.milestone_id ?? "") === activeMsFilter)
    && (!keyword || [task.title.zh, task.title.en, task.notes_md ?? "", task.assignee_kind === "agent" ? assistantOf(state.agents)?.name ?? task.assignee : task.assignee].some((value) => value.toLocaleLowerCase(locale).includes(keyword))),
  );

  const done = cycleTasks.filter((task) => task.status === "done").length;
  const inProgress = cycleTasks.filter((task) => task.status === "in_progress").length;
  const inReview = cycleTasks.filter((task) => task.status === "review").length;
  const backlogCnt = cycleTasks.filter((task) => task.status === "backlog").length;
  const completion = cycleTasks.length ? Math.round((100 * done) / cycleTasks.length) : 0;
  const highPriority = cycleTasks.filter((task) => task.status !== "done" && task.priority !== "P2").length;
  const overdueCount = cycleTasks.filter((task) => task.status !== "done" && task.due_date && task.due_date < state.today).length;
  const focusMinTotal = cycleTasks.reduce((sum, tk) => sum + (tk.actual_focus_min ?? 0), 0);

  const taskId = activeTask?.id;
  const createRequest = useRef(0);
  useLayoutEffect(() => () => {
    reportRequest.current++;
    createRequest.current++;
  }, []);
  const contextTask = activeTask ?? (dockOpen && chatTask
    ? workTasks.find(task => task.id === chatTask.id && task.project_id === chatTask.project_id) : undefined);
  useEffect(() => {
    if (!dockOpen || taskId != null || !contextTask) setChatTask(undefined);
  }, [dockOpen, taskId, contextTask]);
  useAgentPage(missing ? null : {
    tab: viewMode,
    scope: scope === "all" || scope === "unassigned" ? scope : "project",
    project_id: contextTask ? contextTask.project_id ?? undefined : project?.id,
    task_id: contextTask?.id,
  });
  const hasFilters = priorityFilter !== "" || search !== "" || activeMsFilter !== "";
  const canWrite = (task: Task) => task.project_id == null || state.projects.some((p) => p.id === task.project_id && p.role !== "viewer");
  const move = (task: Pick<Task, "id" | "project_id">, status: Task["status"]) =>
    run(() => api(`/api/tasks/${task.id}`, "PATCH", { status, expected_project_id: task.project_id }));
  const retentionDays = state.trash_summary?.retention_days ?? state.user.trash_retention_days ?? 30;

  function closeWeeklyReport() {
    reportRequest.current++;
    setReportOpen(false);
    setReportData(null);
  }

  async function openWeeklyReport() {
    const request = ++reportRequest.current;
    setReportData(null);
    setReportOpen(true);
    setReportBusy(true);
    try {
      const res = await api<{ report: { markdown: string; engine: string }; stats: { done_count: number; active_count: number; overdue_count: number; focus_min: number } }>(
        "/api/work/weekly-report", "POST", { days: 7, project_id: project?.id ?? null, unassigned_only: scope === "unassigned" },
      );
      if (request === reportRequest.current) setReportData(res);
    } catch {
      if (request === reportRequest.current) {
        setReportOpen(false);
        toast(t("actionFailed"));
      }
    } finally {
      if (request === reportRequest.current) setReportBusy(false);
    }
  }

  async function createProject(form: HTMLFormElement) {
    const data = new FormData(form);
    const name = String(data.get("name")).trim();
    if (!name || creatingProject) return;
    const request = ++createRequest.current;
    setCreatingProject(true);
    try {
      const result = await run(() => drafts.creations.submit("/api/projects", {
        name,
        summary: String(data.get("summary")).trim(),
        target_date: String(data.get("target_date")),
        domain: "work",
        timezone: state.user.home_timezone,
      }));
      if (result && request === createRequest.current) {
        chooseScope(String(result.id));
        setPriorityFilter("");
        setSearch("");
        setNewProject(false);
      }
    } finally {
      setCreatingProject(false);
    }
  }

  async function saveProjectSettings(form: HTMLFormElement) {
    if (!project) return;
    const data = new FormData(form);
    const name = String(data.get("name")).trim();
    if (!name) return;
    const ok = await run(() => api(`/api/projects/${project.id}`, "PATCH", {
      name,
      summary: String(data.get("summary")).trim(),
      cycle: String(data.get("cycle")).trim(),
      target_date: String(data.get("target_date")),
      health: String(data.get("health")) as ProjectHealth,
    }));
    if (ok) {
      setSettingsOpen(false);
      toast(t("workSave"));
    }
  }

  async function deleteCurrentProject() {
    if (!project) return;
    const res = await run(() => api<{ ok: boolean; trash_id?: number }>(`/api/projects/${project.id}`, "DELETE"));
    if (res) {
      setSettingsOpen(false);
      setConfirmDeleteProj(false);
      toast(t("trashMovedToast", { n: retentionDays }), { undoTrashId: res.trash_id });
    }
  }

  async function createMilestone(form: HTMLFormElement) {
    if (!project) return;
    const data = new FormData(form);
    const title = String(data.get("title")).trim();
    if (!title) return;
    const ok = await run(() => api(`/api/projects/${project.id}/milestones`, "POST", {
      title,
      description: String(data.get("description")).trim(),
      target_date: String(data.get("target_date")),
    }));
    if (ok) setMsModalOpen(false);
  }

  async function deleteMilestone(msId: number) {
    if (!project) return;
    const res = await run(() => api<{ ok: boolean; trash_id?: number }>(`/api/projects/${project.id}/milestones/${msId}`, "DELETE"));
    if (res) {
      setMilestoneFilter(current => current === String(msId) ? "" : current);
      toast(t("trashMovedToast", { n: retentionDays }), { undoTrashId: res.trash_id });
    }
  }

  async function postHealthUpdate(e: React.FormEvent) {
    e.preventDefault();
    if (!project || !draft || draft.sending || !healthSummary.trim()) return;
    const pending = { ...draft, sending: true };
    editHealth(pending);
    const ok = await run(() => api(`/api/projects/${project.id}/updates`, "POST", {
      health: healthDraft,
      body: healthSummary.trim(),
    }));
    setHealthDrafts(current => {
      if (current.get(project.id) !== pending) return current;
      const next = new Map(current);
      if (ok) next.delete(project.id);
      else next.set(project.id, draft);
      return next;
    });
  }

  function openShareModal() {
    if (!project) return;
    setShareOpen(project.id);
  }

  const projHealth: ProjectHealth = project?.health ?? "on_track";
  const hasUnassigned = workTasks.some((tk) => tk.project_id == null);
  const hasChoices = projects.length > 1 || hasUnassigned || !project;
  const scopeName = project ? b(project.name) : scope === "unassigned" ? t("workNoProject") : t("workAllProjects");
  function closeProjectForm() {
    createRequest.current++;
    setNewProject(false);
  }

  const projectForm = newProject && (
    <Modal title={t("newProject")} closeLabel={t("close")} onClose={closeProjectForm}>
      <form className="stack work-project-form" onSubmit={(event) => { event.preventDefault(); void createProject(event.currentTarget); }}>
        <label className="field">{t("workProjectName")}<input name="name" required maxLength={60} autoFocus /></label>
        <label className="field">{t("workProjectSummary")}<textarea name="summary" rows={3} maxLength={2000} /></label>
        <label className="field">{t("workProjectTarget")}<input name="target_date" type="date" /></label>
        <div className="row-gap wrap end">
          <button type="button" className="btn" onClick={closeProjectForm}>{t("cancel")}</button>
          <button className="btn primary" disabled={creatingProject}>{t(creatingProject ? "workSaving" : "create")}</button>
        </div>
      </form>
    </Modal>
  );
  const projectItems = projects.map(entry => ({ id: entry.id, name: b(entry.name), date: entry.target_date || entry.start_date }));
  if (missing) return (
    <div className="work-view">
      <MissingScope kind="work">
        {!!projects.length && <EntityPicker label={t("workChooseProject")} items={projectItems}
          onPick={id => chooseScope(String(id))} maxVisible={2} />}
        <div className="row-gap wrap">
          <button type="button" className="btn sm work-all-projects" onClick={() => chooseScope("all")}>{t("workAllProjects")}</button>
          <button type="button" className="btn sm work-unassigned" onClick={() => chooseScope("unassigned")}>{t("workNoProject")}</button>
          <button type="button" className="btn sm work-new-proj-btn" onClick={() => setNewProject(true)}>
            <Plus size={15} strokeWidth={1.75} /> {t("newProject")}
          </button>
        </div>
      </MissingScope>
      {projectForm}
    </div>
  );

  // Timeline items: milestones + dated tasks sorted chronologically
  const timelineTasks = [...tasks].filter((tk) => tk.due_date || tk.milestone_id).sort((a, z) => (a.due_date || "9999").localeCompare(z.due_date || "9999"));
  // Display order used for J / K navigation inside the task detail view.
  const orderedTasks = COLS.flatMap((col) => tasks.filter((x) => x.status === col.id));

  return (
    <div className="stack-lg work-view">
      {/* Row 1: Unified Project Switcher & Compact Actions */}
      <section className="toolbar work-projects" data-aggregate={!project || undefined}>
        <div className="work-switcher">
          {(projects.length > 0 || hasUnassigned || scope === "unassigned") && <EntityPicker label={t("navWork")} activeId={project?.id}
            onPick={(id) => chooseScope(String(id))} compactLabel={hasChoices ? scopeName : undefined} maxVisible={hasUnassigned ? 1 : 2}
            leading={hasChoices && <>
              <button type="button" className="entity-pill work-all-projects" data-active={scope === "all"}
                aria-pressed={scope === "all"} onClick={() => chooseScope("all")}><span className="entity-pill-name">{t("workAllProjects")}</span></button>
              {hasUnassigned && <button type="button" className="entity-pill work-unassigned" data-active={scope === "unassigned"}
                aria-pressed={scope === "unassigned"} onClick={() => chooseScope("unassigned")}>{t("workNoProject")}</button>}
            </>}
            items={projectItems} />}
          <button type="button" className="btn sm work-new-proj-btn" onClick={() => setNewProject(true)}>
            <Plus size={15} strokeWidth={1.75} /> {t("newProject")}
          </button>
        </div>

        <div className="work-top-actions">
          <div className="work-collaboration">
            {project && project.members.length > 0 && (
              <div className="work-avatar-stack" aria-label={t("inviteTitle")}>
                {project.members.slice(0, 4).map((m) => (
                  <span
                    key={m.username}
                    className="work-avatar-item"
                    title={`${m.display_name} · ${tzCity(m.timezone, locale)} ${m.timezone.local_time} · ${t(`role_${m.role}`)}`}
                  >
                    <Monogram name={m.display_name} size={24} />
                  </span>
                ))}
                {project.members.length > 4 && (
                  <span className="work-avatar-more tnum">+{project.members.length - 4}</span>
                )}
              </div>
            )}
            {project && project.role === "owner" && (
              <button type="button" className="btn sm ghost work-invite-btn" onClick={() => setInviteProject(project.id)} title={t("invite")}>
                <UserRoundPlus size={15} strokeWidth={1.7} /> {t(project.members.length > 1 ? "workManageAccess" : "invite")}
              </button>
            )}
          </div>
          {project?.role === "owner" && project.share && (
            <button
              type="button"
              className="btn sm work-share-btn"
              data-live={project.share?.enabled || undefined}
              onClick={openShareModal}
            >
              <Share2 size={13} strokeWidth={1.75} />
              <span>{t("workShareProgress")}</span>
              {project.share?.enabled && <i className="work-live-dot" aria-hidden="true" />}
            </button>
          )}
          <button type="button" className="btn sm ghost work-act-2nd work-report-btn" onClick={() => void openWeeklyReport()}
            aria-label={t("workWeeklyReport")} title={t("workWeeklyReport")}>
            <FileText size={15} strokeWidth={1.65} aria-hidden="true" /> <span>{t("workWeeklyReport")}</span>
          </button>
          {project && project.role === "owner" && (
            <button
              type="button"
              className="btn sm ghost work-act-2nd work-settings-btn"
              onClick={() => { setConfirmDeleteProj(false); setSettingsOpen(true); }}
              aria-label={t("workProjectSettings")}
              title={t("workProjectSettings")}
            >
              <Settings size={16} strokeWidth={1.7} />
            </button>
          )}
          <div className="work-more" ref={moreRef}>
            <button
              type="button"
              className="btn sm ghost work-more-btn"
              aria-haspopup="menu"
              aria-expanded={moreOpen}
              aria-label={t("workMoreActions")}
              title={t("workMoreActions")}
              onClick={() => setMoreOpen((open) => !open)}
            >
              <Ellipsis size={16} strokeWidth={1.8} />
            </button>
            {moreOpen && (
              <div className="td-menu work-more-menu" role="menu">
                <button type="button" role="menuitem" className="td-menu-item" onClick={() => { setMoreOpen(false); void openWeeklyReport(); }}>
                  <FileText size={14} strokeWidth={1.7} /> <span>{t("workWeeklyReport")}</span>
                </button>
                {project && project.role === "owner" && (
                  <button type="button" role="menuitem" className="td-menu-item" onClick={() => { setMoreOpen(false); setConfirmDeleteProj(false); setSettingsOpen(true); }}>
                    <Settings size={14} strokeWidth={1.7} /> <span>{t("workProjectSettings")}</span>
                  </button>
                )}
              </div>
            )}
          </div>
        </div>
      </section>

      {projects.length === 0 && <Empty>{t("noProjects")}</Empty>}

      {/* Row 2: Slim Project Context, Inline Telemetry & Compact Milestone Pills */}
      {(project || cycleTasks.length > 0) && (
        <section className="proj-card work-context-bar" aria-label={t("workCycleVelocity")}>
          <div className="work-context-main">
            <div className="work-context-left">
              <h2>{scopeName}</h2>
              {project && (
                <button
                  type="button"
                  className="health-pill"
                  data-health={projHealth}
                  onClick={() => setHealthOpen(true)}
                  title={t("workHealthUpdates")}
                >
                  <HealthIcon health={projHealth} />
                  <span>{t(`workHealth_${projHealth}`)}</span>
                </button>
              )}
              {project && b(project.description) && (
                <span className="work-proj-desc muted" title={b(project.description)}>{b(project.description)}</span>
              )}
            </div>

            <div className="work-telemetry-inline tnum">
              {cycleTasks.length > 0 && (
                <span className="work-tel-progress" title={`${t("workCompletion")} ${completion}% (${done}/${cycleTasks.length})`}>
                  <span className="work-seg-bar work-seg-inline" aria-label={t("workCycleVelocity")}>
                    <span className="seg-done" style={{ width: `${(done / cycleTasks.length) * 100}%` }} />
                    <span className="seg-review" style={{ width: `${(inReview / cycleTasks.length) * 100}%` }} />
                    <span className="seg-doing" style={{ width: `${(inProgress / cycleTasks.length) * 100}%` }} />
                    <span className="seg-backlog" style={{ width: `${(backlogCnt / cycleTasks.length) * 100}%` }} />
                  </span>
                  <strong>{completion}%</strong>
                  <span className="muted">({done}/{cycleTasks.length})</span>
                </span>
              )}
              <span className="work-tel-item">
                <span className="muted">{t("colDoing")}</span> <strong>{inProgress + inReview}</strong>
              </span>
              {highPriority > 0 && (
                <span className="work-tel-item">
                  <span className="muted">P0/P1</span> <strong>{highPriority}</strong>
                </span>
              )}
              {overdueCount > 0 && (
                <span className="work-tel-warn">{t("workOverdue")} {overdueCount}</span>
              )}
              {focusMinTotal > 0 && (
                <span className="work-tel-item muted">{focusMinTotal}m</span>
              )}
              {project?.cycle && <span className="badge">{project.cycle}</span>}
              {project?.target_date && (
                <span className="work-tel-item muted">{shortDate(project.target_date, locale)}</span>
              )}
            </div>
          </div>

          {project && (
            <div className="milestone-strip">
              <span className="milestone-strip-lbl">
                <Diamond size={12} strokeWidth={1.9} /> {t("workMilestones")}
              </span>
              {milestones.map((ms) => {
                const selected = activeMsFilter === String(ms.id);
                const desc = ms.description ? b(ms.description) : "";
                return (
                  <div
                    key={ms.id}
                    className="milestone-pill"
                    role="button"
                    tabIndex={0}
                    data-current={ms.is_current || undefined}
                    data-selected={selected || undefined}
                    title={desc ? `${b(ms.title)} — ${desc}` : b(ms.title)}
                    onClick={() => setMilestoneFilter(selected ? "" : String(ms.id))}
                    onKeyDown={(e) => {
                      if (e.key === "Enter" || e.key === " ") {
                        e.preventDefault();
                        setMilestoneFilter(selected ? "" : String(ms.id));
                      }
                    }}
                  >
                    <Diamond size={11} strokeWidth={2} className="milestone-pill-ic" />
                    <strong className="milestone-pill-title">{b(ms.title)}</strong>
                    {desc && <span className="milestone-pill-desc">{desc}</span>}
                    {ms.target_date && <span className="milestone-pill-date tnum">{shortDate(ms.target_date, locale)}</span>}
                    <span className="milestone-pill-pct tnum">{ms.pct ?? 0}%</span>
                    {project.role !== "viewer" && (
                      <button
                        type="button"
                        className="milestone-pill-del"
                        aria-label={t("delete")}
                        title={t("delete")}
                        onClick={(e) => { e.stopPropagation(); void deleteMilestone(ms.id); }}
                      >
                        <Trash2 size={11} />
                      </button>
                    )}
                  </div>
                );
              })}
              {activeMsFilter && (
                <button type="button" className="link sm" onClick={() => setMilestoneFilter("")}>
                  {t("workAllMilestones")}
                </button>
              )}
              {project.role !== "viewer" && (
                <button type="button" className="btn ghost sm work-add-ms-btn" onClick={() => setMsModalOpen(true)}>
                  <Plus size={12} strokeWidth={1.85} /> {t("workAddMilestone")}
                </button>
              )}
            </div>
          )}
        </section>
      )}

      {/* Row 3: Unified View Switcher, Inline Quick-Add & Filter Toolbar */}
      <section className="toolbar work-toolbar" aria-label={t("navWork")}>
        <CabinSectionNav><Seg
          value={viewMode}
          onChange={setViewMode}
          label={t("navWork")}
          options={[
            { id: "board", label: t("workViewBoard") },
            { id: "list", label: t("workViewList") },
            { id: "timeline", label: t("workViewTimeline") },
          ]}
        /></CabinSectionNav>

        {project && project.role !== "viewer" && (
          <QuickTaskForm projectId={project.id} milestoneId={activeMsFilter ? Number(activeMsFilter) : undefined} />
        )}

        <div className="work-toolbar-right">
          <label className="work-search">
            <Search size={14} strokeWidth={1.65} aria-hidden="true" />
            <input type="search" value={search} onChange={(event) => setSearch(event.target.value)} aria-label={t("workSearch")} placeholder={t("workSearch")} />
          </label>
          <div className="work-filter-select">
            <Select
              value={priorityFilter}
              onChange={setPriorityFilter}
              ariaLabel={t("workPriority")}
              options={[
                { value: "", label: t("workAllPriorities") },
                ...["P0", "P1", "P2"].map((priority) => ({ value: priority, label: priority })),
              ]}
            />
          </div>
          {hasFilters && (
            <button
              type="button"
              className="btn ghost sm"
              onClick={() => {
                setMilestoneFilter("");
                setPriorityFilter("");
                setSearch("");
              }}
            >
              {t("workResetFilters")}
            </button>
          )}
        </div>
      </section>

      {viewMode === "board" && (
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
                  const agent = k.assignee_kind === "agent" ? assistantOf(state.agents) : undefined;
                  const title = b(k.title);
                  const subtaskTotal = k.subtasks_total ?? 0;
                  const subtaskDone = k.subtasks_done ?? 0;
                  const writable = canWrite(k);
                  const ms = k.milestone_id ? milestoneMap.get(k.milestone_id) : undefined;
                  const hasMeta = Boolean(k.is_milestone || ms || subtaskTotal > 0 || (k.actual_focus_min ?? 0) > 0 || k.notes_md?.trim() || k.due_date || k.artifact);
                  return (
                    <article
                      key={k.id}
                      data-task-id={k.id}
                      className="task work-task"
                      draggable={writable}
                      onClick={() => setTaskId(k.id)}
                      onDragStart={() => setDrag({ id: k.id, project_id: k.project_id })}
                      onDragEnd={() => { setDrag(null); setOver(null); }}
                    >
                      <div className="work-task-hd">
                        <button type="button" className="task-t work-task-title" aria-label={t("workOpenTask", { title })}>{title}</button>
                        <span className="badge tnum" data-prio={k.priority}>{k.priority}</span>
                      </div>
                      {hasMeta && (
                        <div className="task-top">
                          {k.is_milestone && <span className="badge pin"><FlagIcon size={11} /></span>}
                          {ms && <span className="badge"><Diamond size={10} /> {b(ms.title)}</span>}
                          {subtaskTotal > 0 && <span className="badge tnum" title={t("workSubtaskProgress", { done: subtaskDone, total: subtaskTotal })}><ListChecks size={11} strokeWidth={1.65} aria-hidden="true" /> {subtaskDone}/{subtaskTotal}</span>}
                          {(k.actual_focus_min ?? 0) > 0 && <span className="badge shield tnum" title={t("workActualFocus")}><Clock size={10} strokeWidth={1.65} aria-hidden="true" /> {k.actual_focus_min}/{k.estimate_min || 30}m</span>}
                          {k.notes_md?.trim() && <span className="work-task-note" role="img" aria-label={t("workNotes")} title={t("workNotes")}><NotebookText size={13} strokeWidth={1.65} /></span>}
                          {k.artifact && <span className="badge"><PaperclipIcon size={11} /> <span className="work-task-artifact">{b(k.artifact)}</span></span>}
                          {k.due_date && <span className="task-due tnum">{shortDate(k.due_date, locale)}</span>}
                        </div>
                      )}
                      <div className="task-foot">
                        <span className="who" data-agent={k.assignee_kind !== "human"}>
                          {agent ? <MascotAvatar url={agent.avatar_url} animal={agent.animal_id} name={agent.name} size={18} ring={false} /> : <Monogram name={k.assignee || "?"} size={18} />}
                          <span>{agent ? agent.name : k.assignee}</span>
                          <small className="muted tnum">· {t("appetite")} {fmtTaskEstimate(k.estimate_min, k.appetite_blocks)}</small>
                        </span>
                        {writable && NEXT[k.status] && (
                          <button type="button" className="link" onClick={(event) => { event.stopPropagation(); void move(k, NEXT[k.status]); }}>{t("advance")} <ArrowRightIcon size={13} /></button>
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
      )}

      {viewMode === "list" && (
        <section className="stack work-list-view" aria-label={t("workViewList")}>
          {tasks.length === 0 ? (
            <Empty>{t("workNoTasksMatch")}</Empty>
          ) : (
            COLS.map((col) => {
              const items = tasks.filter((x) => x.status === col.id);
              if (items.length === 0) return null;
              return (
                <div key={col.id} className="card work-list-group">
                  <header className="work-list-group-hd">
                    <span className="col-title"><i className="col-dot" data-col={col.id} /><strong>{t(col.key)}</strong></span>
                    <span className="badge tnum">{items.length}</span>
                  </header>
                  <ul className="work-list-rows">
                    {items.map((k) => {
                      const agent = k.assignee_kind === "agent" ? assistantOf(state.agents) : undefined;
                      const writable = canWrite(k);
                      const ms = k.milestone_id ? milestoneMap.get(k.milestone_id) : undefined;
                      return (
                        <li key={k.id} className="work-list-row" onClick={() => setTaskId(k.id)}>
                          <span className="badge tnum" data-prio={k.priority}>{k.priority}</span>
                          <span className="work-list-title">{b(k.title)}</span>
                          {ms && <span className="badge"><Diamond size={10} /> {b(ms.title)}</span>}
                          <span className="work-list-meta tnum">
                            <span className="muted">{t("appetite")} {fmtTaskEstimate(k.estimate_min, k.appetite_blocks)}</span>
                            {k.due_date && <span>{shortDate(k.due_date, locale)}</span>}
                            <span className="who-mini">{agent ? agent.name : k.assignee}</span>
                          </span>
                          {writable && NEXT[k.status] && (
                            <button
                              type="button"
                              className="link sm"
                              onClick={(e) => { e.stopPropagation(); void move(k, NEXT[k.status]); }}
                            >
                              {t("advance")} <ArrowRightIcon size={12} />
                            </button>
                          )}
                        </li>
                      );
                    })}
                  </ul>
                </div>
              );
            })
          )}
        </section>
      )}

      {viewMode === "timeline" && (
        <section className="card work-timeline-view" aria-label={t("workViewTimeline")}>
          <header className="work-timeline-hd">
            <h3><CalendarRange size={16} strokeWidth={1.7} /> {t("workViewTimeline")}</h3>
            <span className="muted small tnum">{milestones.length} {t("workMilestones")} · {timelineTasks.length} {t("workPortalDeliverables")}</span>
          </header>
          {milestones.length === 0 && timelineTasks.length === 0 ? (
            <Empty>{t("workTimelineEmpty")}</Empty>
          ) : (
            <div className="work-timeline-list">
              {milestones.map((ms) => {
                const msTasks = tasks.filter((tk) => tk.milestone_id === ms.id);
                return (
                  <div key={ms.id} className="work-timeline-band">
                    <div className="work-timeline-ms">
                      <Diamond size={14} strokeWidth={2} />
                      <strong>{b(ms.title)}</strong>
                      {ms.target_date && <span className="badge tnum">{shortDate(ms.target_date, locale)}</span>}
                      <span className="badge shield tnum">{ms.pct ?? 0}%</span>
                      <div className="milestone-bar work-timeline-bar"><span style={{ width: `${ms.pct ?? 0}%` }} /></div>
                    </div>
                    {ms.description && b(ms.description) && (
                      <p className="muted small work-timeline-desc">{b(ms.description)}</p>
                    )}
                    <div className="work-timeline-items">
                      {msTasks.map((tk) => (
                        <button key={tk.id} type="button" className="work-timeline-chip" data-status={tk.status} onClick={() => setTaskId(tk.id)}>
                          <span className="badge tnum" data-prio={tk.priority}>{tk.priority}</span>
                          <span className="work-timeline-chip-title">{b(tk.title)}</span>
                          <span className="muted small tnum">{tk.due_date ? shortDate(tk.due_date, locale) : fmtTaskEstimate(tk.estimate_min, tk.appetite_blocks)}</span>
                        </button>
                      ))}
                      {msTasks.length === 0 && <span className="muted small">{t("workNoTasksMatch")}</span>}
                    </div>
                  </div>
                );
              })}
              {timelineTasks.filter((tk) => !tk.milestone_id).length > 0 && (
                <div className="work-timeline-band">
                  <div className="work-timeline-ms">
                    <List size={14} strokeWidth={1.8} />
                    <strong>{t("workNoMilestone")}</strong>
                  </div>
                  <div className="work-timeline-items">
                    {timelineTasks.filter((tk) => !tk.milestone_id).map((tk) => (
                      <button key={tk.id} type="button" className="work-timeline-chip" data-status={tk.status} onClick={() => setTaskId(tk.id)}>
                        <span className="badge tnum" data-prio={tk.priority}>{tk.priority}</span>
                        <span className="work-timeline-chip-title">{b(tk.title)}</span>
                        <span className="muted small tnum">{tk.due_date ? shortDate(tk.due_date, locale) : fmtTaskEstimate(tk.estimate_min, tk.appetite_blocks)}</span>
                      </button>
                    ))}
                  </div>
                </div>
              )}
            </div>
          )}
        </section>
      )}

      {activeTask && (
        <TaskDrawer
          key={activeTask.id}
          task={activeTask}
          canWrite={canWrite(activeTask)}
          projects={projects}
          siblings={orderedTasks}
          onNavigate={setTaskId}
          onAsk={() => {
            setChatTask({ id: activeTask.id, project_id: activeTask.project_id });
            setTaskId(null);
            openDock("router");
          }}
          onClose={() => setTaskId(null)}
        />
      )}

      {healthOpen && project && (
        <Modal title={t("workHealthUpdates")} closeLabel={t("close")} onClose={() => setHealthOpen(false)}>
          <div className="stack">
            {project.role !== "viewer" && (
              <form className="stack" onSubmit={(e) => void postHealthUpdate(e)}>
                <Seg
                  value={healthDraft}
                  onChange={health => editHealth({ health, body: healthSummary })}
                  label={t("workProjectHealth")}
                  options={[
                    { id: "on_track", label: t("workHealth_on_track") },
                    { id: "at_risk", label: t("workHealth_at_risk") },
                    { id: "off_track", label: t("workHealth_off_track") },
                  ]}
                />
                <textarea
                  rows={3}
                  maxLength={2000}
                  value={healthSummary}
                  onChange={e => editHealth({ health: healthDraft, body: e.target.value })}
                  placeholder={t("workUpdatePh")}
                  required
                />
                <div className="row-gap end">
                  <button className="btn primary sm" disabled={draft?.sending || !healthSummary.trim()}>{t("workPostUpdate")}</button>
                </div>
              </form>
            )}
            {(project.updates?.length ?? 0) === 0 ? (
              <Empty>{t("workNoUpdates")}</Empty>
            ) : (
              <div className="health-update-list">
                {project.updates!.map((u) => (
                  <article key={u.id} className="health-update-item">
                    <div className="row-gap wrap">
                      <span className="health-pill sm" data-health={u.health}>
                        <HealthIcon health={u.health} />
                        <span>{t(`workHealth_${u.health}`)}</span>
                      </span>
                      <strong>{u.author_name}</strong>
                      <span className="muted small tnum">{new Date(u.created_at * 1000).toISOString().slice(0, 10)}</span>
                    </div>
                    <p>{u.body}</p>
                  </article>
                ))}
              </div>
            )}
          </div>
        </Modal>
      )}

      {msModalOpen && project && (
        <Modal title={t("workAddMilestone")} closeLabel={t("close")} onClose={() => setMsModalOpen(false)}>
          <form className="stack work-project-form" onSubmit={(e) => { e.preventDefault(); void createMilestone(e.currentTarget); }}>
            <label className="field">{t("workMilestoneTitle")}<input name="title" required maxLength={100} autoFocus /></label>
            <label className="field">{t("workMilestoneDesc")}<textarea name="description" rows={2} maxLength={1000} /></label>
            <label className="field">{t("workMilestoneTarget")}<input name="target_date" type="date" /></label>
            <div className="row-gap end">
              <button type="button" className="btn" onClick={() => setMsModalOpen(false)}>{t("cancel")}</button>
              <button className="btn primary">{t("create")}</button>
            </div>
          </form>
        </Modal>
      )}

      {project?.role === "owner" && project.share && shareOpen === project.id && (
        <ShareProgressModal
          key={project.id}
          project={project}
          stats={{ completion, done, total: cycleTasks.length, active: inProgress + inReview, overdue: overdueCount }}
          onClose={() => setShareOpen(undefined)}
        />
      )}

      {settingsOpen && project && (
        <Modal title={t("workProjectSettings")} closeLabel={t("close")} onClose={() => setSettingsOpen(false)}>
          <div className="stack-lg">
            <form className="stack work-project-form" onSubmit={(e) => { e.preventDefault(); void saveProjectSettings(e.currentTarget); }}>
              <label className="field">{t("workProjectName")}<input name="name" defaultValue={b(project.name)} required maxLength={60} /></label>
              <label className="field">{t("workProjectSummary")}<textarea name="summary" defaultValue={b(project.description)} rows={3} maxLength={2000} /></label>
              <div className="work-task-fields">
                <label className="field">{t("workProjectCycle")}<input name="cycle" defaultValue={project.cycle} maxLength={40} /></label>
                <label className="field">{t("workProjectTarget")}<input name="target_date" type="date" defaultValue={project.target_date ?? ""} /></label>
              </div>
              <div className="field">
                <span>{t("workProjectHealth")}</span>
                <Select
                  name="health"
                  ariaLabel={t("workProjectHealth")}
                  defaultValue={projHealth}
                  options={[
                    { value: "on_track", label: t("workHealth_on_track") },
                    { value: "at_risk", label: t("workHealth_at_risk") },
                    { value: "off_track", label: t("workHealth_off_track") },
                  ]}
                />
              </div>
              <div className="row-gap end">
                <button type="button" className="btn" onClick={() => setSettingsOpen(false)}>{t("cancel")}</button>
                <button className="btn primary">{t("workSave")}</button>
              </div>
            </form>

            <div className="work-danger-box">
              {confirmDeleteProj ? (
                <div className="stack">
                  <p className="small">{t("workDeleteProjectHint", { n: retentionDays })}</p>
                  <div className="row-gap end">
                    <button type="button" className="btn sm" onClick={() => setConfirmDeleteProj(false)}>{t("cancel")}</button>
                    <button type="button" className="btn sm danger" onClick={() => void deleteCurrentProject()}>
                      <Trash2 size={14} /> {t("workConfirmDelete")}
                    </button>
                  </div>
                </div>
              ) : (
                <div className="row-gap between wrap">
                  <span className="muted small">{t("workDeleteProjectHint", { n: retentionDays })}</span>
                  <button type="button" className="btn ghost sm danger" onClick={() => setConfirmDeleteProj(true)}>
                    <Trash2 size={14} /> {t("workDeleteProject")}
                  </button>
                </div>
              )}
            </div>
          </div>
        </Modal>
      )}

      {reportOpen && (
        <Modal title={t("workWeeklyReport")} closeLabel={t("close")} onClose={closeWeeklyReport}>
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
                    const ok = await run(() => drafts.creations.submit("/api/journal", {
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
                  onClick={() => { void navigator.clipboard.writeText(stripMarkdown(reportData.report.markdown)).then(() => toast(t("copiedGeneric"))); }}
                >
                  <Copy size={14} strokeWidth={1.65} aria-hidden="true" /> {t("workCopyPlain")}
                </button>
                <button
                  type="button"
                  className="btn sm"
                  onClick={() => { void navigator.clipboard.writeText(reportData.report.markdown).then(() => toast(t("copiedGeneric"))); }}
                >
                  {t("workCopyMd")}
                </button>
                <button type="button" className="btn primary sm" onClick={() => setReportOpen(false)}>{t("close")}</button>
              </div>
            </div>
          )}
        </Modal>
      )}

      {projectForm}

      {project?.role === "owner" && inviteProject === project.id && (
        <WorkInviteModal project={project} close={() => setInviteProject(null)} />
      )}
    </div>
  );
}

function WorkInviteModal({ project, close }: { project: Project; close: () => void }) {
  const { state, drafts, t, b, run, toast } = useApp();
  const [account, setAccount] = useState("");
  const [friendshipId, setFriendshipId] = useState<number>();
  const [role, setRole] = useState("viewer");
  const [failure, setFailure] = useState<"missing" | "changed" | null>(null);
  const [busy, setBusy] = useState(false);
  const members = new Set(project.members.map((m) => m.username.toLowerCase()));
  const friends = (state.connections?.friends ?? []).filter((f) => !members.has(f.username.toLowerCase()));
  const normalize = (value: string) => value.replace(/^[@\s]+/, "").trimEnd().toLowerCase();
  const username = normalize(account);
  const stale = failure === "changed" || (friendshipId !== undefined &&
    !friends.some((f) => f.friendship_id === friendshipId && f.username.toLowerCase() === username));
  const ready = username.length >= 2 && username.length <= 40 && !members.has(username) && !stale && !failure;
  const projectName = b(project.name);

  function choose(value: string, id?: number) {
    setAccount(value);
    const next = normalize(value);
    // Preserve the selected relationship across a refresh, even when it disappears.
    if (next === username && (id === undefined || id === friendshipId)) return;
    setFriendshipId(id ?? friends.find((f) => f.username.toLowerCase() === next)?.friendship_id);
    setRole("viewer");
    setFailure(null);
  }

  async function confirmAccess() {
    if (busy || !ready) return;
    setBusy(true);
    try {
      await api("/api/projects/" + project.id + "/members", "POST", {
        username, role, friendship_id: friendshipId, members_version: project.members_version,
      });
      close();
      toast(t("workInviteAdded", { user: username }), { dismissOnAction: true });
      await run(async () => undefined);
    } catch (error) {
      if (error instanceof ApiError && error.status === 404 && friendshipId === undefined) {
        setFailure("missing");
      } else if (error instanceof ApiError && (error.status === 409 || error.status === 404)) {
        setFailure("changed");
        setRole("viewer");
        await run(async () => undefined);
      } else {
        toast(t("inviteFailed"));
      }
    } finally {
      setBusy(false);
    }
  }

  async function saveExternal() {
    if (busy || failure !== "missing") return;
    setBusy(true);
    try {
      const saved = await run(() => drafts.creations.submit("/api/connections/contacts", {
        display_name: username, handle: "@" + username, circle: "work",
        timezone: project.timezone || state.user.home_timezone || "Asia/Shanghai",
      }));
      if (!saved) return;
      close();
      toast(t("connSavedExternalToast", { name: username }), { dismissOnAction: true });
    } catch {
      toast(t("actionFailed"));
    } finally {
      setBusy(false);
    }
  }

  return (
    <Modal title={t("inviteTitle")} closeLabel={t("close")} onClose={() => { if (!busy) close(); }}>
      <div className="stack conn-review work-invite-review" aria-busy={busy}>
        <strong>{projectName}</strong>
        <p className="muted">{t("inviteHint")}</p>
        {friends.length > 0 && (
          <div className="conn-quick-picker">
            <span className="conn-quick-picker-lbl">{t("connQuickPickFriends")}</span>
            <div className="conn-quick-chips">
              {friends.map((f) => (
                <button key={f.friendship_id} type="button" className="conn-quick-chip" disabled={busy}
                  aria-pressed={friendshipId === f.friendship_id} onClick={() => choose("@" + f.username, f.friendship_id)}>
                  {friendshipId === f.friendship_id ? <CheckCircle2 size={14} /> : <PlusIcon size={11} />}
                  <span>{f.alias || f.display_name}</span>
                  <small>@{f.username}</small>
                </button>
              ))}
            </div>
          </div>
        )}
        <label className="field">
          {t("inviteUser")}
          <input name="username" value={account} onChange={(e) => choose(e.target.value)} disabled={busy}
            maxLength={41} autoFocus autoCapitalize="none" autoComplete="off" spellCheck={false} />
        </label>
        {failure === "missing" ? (
          <div className="conn-fallback-box" role="status">
            <p>{t("connUserNotFoundFallback", { user: username })}</p>
            <button type="button" className="btn primary" disabled={busy} onClick={() => void saveExternal()}>
              {t("connSaveAsExternalBtn")}
            </button>
          </div>
        ) : (
          <>
            <div className="field">
              {t("workInviteAccess")}
              <Select name="role" ariaLabel={t("workInviteAccess")} value={role} onChange={setRole} disabled={busy || !ready}
                options={[{ value: "viewer", label: t("role_viewer") }, { value: "editor", label: t("role_editor") }]} />
            </div>
            <p role="status">
              {members.has(username) ? t("workInviteMember") : stale ? t("workInviteChanged") : ready &&
                t(role === "editor" ? "workInviteEdit" : "workInviteView", { user: username, project: projectName })}
            </p>
          </>
        )}
        <div className="row-gap end">
          <button type="button" className="btn" onClick={close} disabled={busy}>{t("cancel")}</button>
          {failure !== "missing" && (
            <button type="button" className="btn primary" disabled={busy || !ready} onClick={() => void confirmAccess()}>
              {t("workInviteConfirm")}
            </button>
          )}
        </div>
        {project.members.length > 1 && <ProjectRoster project={project} busy={busy} setBusy={setBusy} />}
      </div>
    </Modal>
  );
}
