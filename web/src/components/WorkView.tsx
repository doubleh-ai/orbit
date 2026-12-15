import { EntityPicker } from "./EntityPicker";
import { CabinSectionNav } from "./CabinSectionNav";
import { useEffect, useRef, useState } from "react";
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
import { useAgentPage, useApp } from "../ctx";
import { shortDate, tzCity } from "../time";
import type { ProjectHealth, Task } from "../types";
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

export function WorkView() {
  const { state, t, b, locale, run, toast } = useApp();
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
  const uid = state.user.id;
  const projects = state.projects.filter((p) => p.domain === "work");
  const [projectFilter, setProjectFilter] = useUiState<string>(uid, "work.projectFilter", "");
  const [milestoneFilter, setMilestoneFilter] = useUiState<string>(uid, "work.milestoneFilter", "");
  const [priorityFilter, setPriorityFilter] = useUiState<string>(uid, "work.priorityFilter", "");
  const [search, setSearch] = useUiState<string>(uid, "work.search", "");
  const [viewMode, setViewMode] = useUiState<"board" | "list" | "timeline">(uid, "work.viewMode", "board");

  const [taskId, setTaskId] = useState<number | null>(null);
  const [newProject, setNewProject] = useState(false);
  const [creatingProject, setCreatingProject] = useState(false);
  const [invite, setInvite] = useState(false);
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [confirmDeleteProj, setConfirmDeleteProj] = useState(false);
  const [healthOpen, setHealthOpen] = useState(false);
  const [healthDraft, setHealthDraft] = useState<ProjectHealth>("on_track");
  const [healthSummary, setHealthSummary] = useState("");
  const [msModalOpen, setMsModalOpen] = useState(false);
  const [shareOpen, setShareOpen] = useState(false);

  const [drag, setDrag] = useState<number | null>(null);
  const [over, setOver] = useState<string | null>(null);
  const reportRequest = useRef(0);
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
    // Deep link: /?task=<id>#work opens that task directly.
    try {
      const params = new URLSearchParams(window.location.search);
      const linked = Number(params.get("task"));
      if (Number.isFinite(linked) && linked > 0) {
        setTaskId(linked);
        params.delete("task");
        const rest = params.toString();
        window.history.replaceState(null, "", `${window.location.pathname}${rest ? `?${rest}` : ""}${window.location.hash}`);
      }
    } catch { /* ignore */ }
  }, []);

  const projectIds = new Set(projects.map((p) => p.id));
  // Explicit "all" stays "all" across cabin switches; empty "" defaults to first project
  const selectedScope = projectFilter || (projects[0] ? String(projects[0].id) : "all");
  const scope = selectedScope === "all" || selectedScope === "unassigned" || projectIds.has(Number(selectedScope))
    ? selectedScope
    : (projects[0] ? String(projects[0].id) : "all");
  const project = projects.find((p) => String(p.id) === scope);
  const milestones = project?.milestones ?? [];
  const milestoneMap = new Map(milestones.map((m) => [m.id, m]));
  const activeMsFilter = milestoneFilter && milestones.some((m) => String(m.id) === milestoneFilter) ? milestoneFilter : "";

  const workTasks = state.tasks.filter((task) => task.project_id == null || projectIds.has(task.project_id));
  const cycleTasks = workTasks.filter((task) => scope === "all" || (scope === "unassigned" ? task.project_id == null : task.project_id === project?.id));
  const keyword = search.trim().toLocaleLowerCase(locale);
  const tasks = cycleTasks.filter((task) =>
    (!priorityFilter || task.priority === priorityFilter)
    && (!activeMsFilter || String(task.milestone_id ?? "") === activeMsFilter)
    && (!keyword || [task.title.zh, task.title.en, task.notes_md ?? "", task.assignee].some((value) => value.toLocaleLowerCase(locale).includes(keyword))),
  );

  const done = cycleTasks.filter((task) => task.status === "done").length;
  const inProgress = cycleTasks.filter((task) => task.status === "in_progress").length;
  const inReview = cycleTasks.filter((task) => task.status === "review").length;
  const backlogCnt = cycleTasks.filter((task) => task.status === "backlog").length;
  const completion = cycleTasks.length ? Math.round((100 * done) / cycleTasks.length) : 0;
  const highPriority = cycleTasks.filter((task) => task.status !== "done" && task.priority !== "P2").length;
  const overdueCount = cycleTasks.filter((task) => task.status !== "done" && task.due_date && task.due_date < state.today).length;
  const focusMinTotal = cycleTasks.reduce((sum, tk) => sum + (tk.actual_focus_min ?? 0), 0);

  const activeTask = state.tasks.find((task) => task.id === taskId);
  useAgentPage({
    tab: viewMode,
    scope: scope === "all" || scope === "unassigned" ? scope : "project",
    project_id: activeTask ? activeTask.project_id ?? undefined : project?.id,
    task_id: activeTask?.id,
  });
  const hasFilters = priorityFilter !== "" || search !== "" || activeMsFilter !== "";
  const agents = Object.fromEntries(state.agents.map((a) => [a.slug, a]));
  const canWrite = (task: Task) => task.project_id == null || state.projects.some((p) => p.id === task.project_id && p.role !== "viewer");
  const move = (id: number, status: Task["status"]) => run(() => api(`/api/tasks/${id}`, "PATCH", { status }));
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

  async function addTask(form: HTMLFormElement) {
    const title = String(new FormData(form).get("title") ?? "").trim();
    if (!title || !project) return;
    const payload: Record<string, unknown> = { project_id: project.id, title };
    if (activeMsFilter) payload.milestone_id = Number(activeMsFilter);
    if (await run(() => api("/api/tasks", "POST", payload))) form.reset();
  }

  async function createProject(form: HTMLFormElement) {
    const data = new FormData(form);
    const name = String(data.get("name")).trim();
    if (!name) return;
    setCreatingProject(true);
    try {
      const result = await run(() => api<{ id: number }>("/api/projects", "POST", {
        name,
        summary: String(data.get("summary")).trim(),
        target_date: String(data.get("target_date")),
        domain: "work",
        timezone: state.user.home_timezone,
      }));
      if (result) {
        setProjectFilter(String(result.id));
        setMilestoneFilter("");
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
      setProjectFilter("all");
      setMilestoneFilter("");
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
      if (activeMsFilter === String(msId)) setMilestoneFilter("");
      toast(t("trashMovedToast", { n: retentionDays }), { undoTrashId: res.trash_id });
    }
  }

  async function postHealthUpdate(e: React.FormEvent) {
    e.preventDefault();
    if (!project || !healthSummary.trim()) return;
    const ok = await run(() => api(`/api/projects/${project.id}/updates`, "POST", {
      health: healthDraft,
      body: healthSummary.trim(),
    }));
    if (ok) {
      setHealthSummary("");
    }
  }

  function openShareModal() {
    if (!project) return;
    setShareOpen(true);
  }

  const [workNotFoundUser, setWorkNotFoundUser] = useState("");

  async function sendInvite(form: HTMLFormElement, overrideUser?: string) {
    if (!project) return;
    const data = new FormData(form);
    const uname = (overrideUser ?? String(data.get("username") ?? "")).trim().replace(/^@/, "").trim();
    if (!uname) return;
    setWorkNotFoundUser("");
    try {
      await api(`/api/projects/${project.id}/members`, "POST", { username: uname, role: String(data.get("role") || "editor") });
      toast(t("inviteSent"));
      setInvite(false);
      await run(async () => undefined);
    } catch (e) {
      if (e instanceof ApiError && e.status === 404) {
        setWorkNotFoundUser(uname);
      } else {
        toast(t("inviteFailed"));
      }
    }
  }

  async function saveMissingWorkContact(uname: string) {
    try {
      await api("/api/connections/contacts", "POST", {
        display_name: uname,
        handle: `@${uname}`,
        circle: "work",
        timezone: project?.timezone || state.user.home_timezone || "Asia/Shanghai",
      });
      setWorkNotFoundUser("");
      setInvite(false);
      await run(async () => undefined);
      toast(t("connSavedExternalToast", { name: uname }));
    } catch {
      toast(t("actionFailed"));
    }
  }

  const projHealth: ProjectHealth = project?.health ?? "on_track";
  const hasUnassigned = workTasks.some((tk) => tk.project_id == null);
  const hasChoices = projects.length > 1 || hasUnassigned;
  const scopeName = project ? b(project.name) : scope === "unassigned" ? t("workNoProject") : t("workAllProjects");
  function chooseScope(next: string) {
    setProjectFilter(next);
    setMilestoneFilter("");
    setMoreOpen(false);
  }

  // Timeline items: milestones + dated tasks sorted chronologically
  const timelineTasks = [...tasks].filter((tk) => tk.due_date || tk.milestone_id).sort((a, z) => (a.due_date || "9999").localeCompare(z.due_date || "9999"));
  // Display order used for J / K navigation inside the task detail view.
  const orderedTasks = COLS.flatMap((col) => tasks.filter((x) => x.status === col.id));

  return (
    <div className="stack-lg work-view">
      {/* Row 1: Unified Project Switcher & Compact Actions */}
      <section className="toolbar work-projects" data-aggregate={!project || undefined}>
        <div className="work-switcher">
          {(projects.length > 0 || hasUnassigned) && <EntityPicker label={t("navWork")} activeId={project?.id}
            onPick={(id) => chooseScope(String(id))} compactLabel={hasChoices ? scopeName : undefined} maxVisible={hasUnassigned ? 1 : 2}
            leading={hasChoices && <>
              <button type="button" className="entity-pill work-all-projects" data-active={scope === "all"}
                aria-pressed={scope === "all"} onClick={() => chooseScope("all")}><span className="entity-pill-name">{t("workAllProjects")}</span></button>
              {hasUnassigned && <button type="button" className="entity-pill work-unassigned" data-active={scope === "unassigned"}
                aria-pressed={scope === "unassigned"} onClick={() => chooseScope("unassigned")}>{t("workNoProject")}</button>}
            </>}
            items={projects.map((entry) => ({ id: entry.id, name: b(entry.name), date: entry.target_date || entry.start_date }))} />}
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
              <button type="button" className="btn sm ghost work-invite-btn" onClick={() => setInvite(true)} title={t("invite")}>
                <UserRoundPlus size={15} strokeWidth={1.7} /> {t("invite")}
              </button>
            )}
          </div>
          {project && project.role !== "viewer" && (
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
                  onClick={() => { setHealthDraft(projHealth); setHealthOpen(true); }}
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
          <form className="proj-quick-add" onSubmit={(e) => { e.preventDefault(); void addTask(e.currentTarget); }}>
            <PlusIcon size={14} />
            <input name="title" className="plain" placeholder={t("taskPh")} maxLength={120} aria-label={t("newTask")} />
            <button className="btn primary sm">{t("newTask")}</button>
          </form>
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
                  const agent = agents[k.assignee];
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
                      onDragStart={() => setDrag(k.id)}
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
                          {agent ? <MascotAvatar url={agent.avatar_url} name={agent.name} size={18} ring={false} /> : <Monogram name={k.assignee || "?"} size={18} />}
                          <span>{agent ? agent.name : k.assignee}</span>
                          <small className="muted tnum">· {t("appetite")} {fmtTaskEstimate(k.estimate_min, k.appetite_blocks)}</small>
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
                      const agent = agents[k.assignee];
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
                              onClick={(e) => { e.stopPropagation(); void move(k.id, NEXT[k.status]); }}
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
                  onChange={setHealthDraft}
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
                  onChange={(e) => setHealthSummary(e.target.value)}
                  placeholder={t("workUpdatePh")}
                  required
                />
                <div className="row-gap end">
                  <button className="btn primary sm" disabled={!healthSummary.trim()}>{t("workPostUpdate")}</button>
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

      {shareOpen && project && (
        <ShareProgressModal
          project={project}
          stats={{ completion, done, total: cycleTasks.length, active: inProgress + inReview, overdue: overdueCount }}
          onClose={() => setShareOpen(false)}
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
        <Modal title={t("inviteTitle")} closeLabel={t("close")} onClose={() => { setInvite(false); setWorkNotFoundUser(""); }}>
          <p className="muted">{t("inviteHint")}</p>
          <form className="stack" onSubmit={(e) => { e.preventDefault(); void sendInvite(e.currentTarget); }}>
            <input
              name="username"
              placeholder={t("inviteUser")}
              required
              minLength={2}
              maxLength={40}
              autoFocus
              onChange={() => { if (workNotFoundUser) setWorkNotFoundUser(""); }}
            />
            <Select name="role" ariaLabel={t("inviteTitle")} defaultValue="editor" options={[
              { value: "editor", label: t("role_editor") },
              { value: "viewer", label: t("role_viewer") },
            ]} />
            {workNotFoundUser && (
              <div className="conn-fallback-box" role="status">
                <p>{t("connUserNotFoundFallback", { user: workNotFoundUser })}</p>
                <button type="button" className="btn sm primary" onClick={() => void saveMissingWorkContact(workNotFoundUser)}>
                  <span>{t("connWorkFallbackSaveBtn")}</span>
                </button>
              </div>
            )}
            {(() => {
              const curMembers = new Set(project.members.map((m) => m.username.toLowerCase()));
              const avail = (state.connections?.friends ?? []).filter((f) => !curMembers.has(f.username.toLowerCase()));
              if (!avail.length) return null;
              return (
                <div className="conn-quick-picker">
                  <span className="conn-quick-picker-lbl">{t("connQuickPickFriends")}</span>
                  <div className="conn-quick-chips">
                    {avail.map((f) => (
                      <button
                        key={f.friendship_id}
                        type="button"
                        className="conn-quick-chip"
                        onClick={(e) => {
                          const form = e.currentTarget.closest("form");
                          if (form) void sendInvite(form, f.username);
                        }}
                      >
                        <PlusIcon size={11} />
                        <span>{f.alias || f.display_name}</span>
                        <small>@{f.username}</small>
                      </button>
                    ))}
                  </div>
                </div>
              );
            })()}
            <div className="row-gap end"><button type="button" className="btn" onClick={() => { setInvite(false); setWorkNotFoundUser(""); }}>{t("cancel")}</button><button className="btn primary">{t("sendInvite")}</button></div>
          </form>
        </Modal>
      )}
    </div>
  );
}
