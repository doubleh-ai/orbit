import { assistantOf } from "../assistant";
import {
  CalendarPlus,
  Check,
  ChevronDown,
  ChevronRight,
  ChevronUp,
  Clock,
  Columns2,
  Ellipsis,
  Link2,
  ListChecks,
  LoaderCircle,
  Maximize2,
  MessageSquare,
  Minimize2,
  PanelRight,
  Play,
  Plus,
  Sparkles,
  Trash2,
  X,
} from "lucide-react";
import { useEffect, useLayoutEffect, useRef, useState, type ReactNode } from "react";
import { createPortal } from "react-dom";
import { api } from "../api";
import { CreationError } from "../creation";
import { TimeboxReview } from "./TimeboxReview";
import { useTimebox } from "../timebox";
import { useApp } from "../ctx";
import { useSwipeDismiss } from "../swipeBack";
import type { Project, Task, TaskDetails, TaskSubtask } from "../types";
import { DatePill, Select, useModalFocus } from "../ui";
import { useUiState } from "../uiCache";
import { FocusTimerModal } from "./FocusTimerModal";

const statuses = [
  { id: "backlog", key: "colBacklog" },
  { id: "in_progress", key: "colDoing" },
  { id: "review", key: "colReview" },
  { id: "done", key: "colDone" },
] as const;

type TaskViewMode = "center" | "peek";

function inlineMarkdown(text: string): ReactNode[] {
  const pieces: ReactNode[] = [];
  let cursor = 0;
  for (const match of text.matchAll(/`([^`]+)`|\*\*([^*]+)\*\*/g)) {
    const index = match.index ?? 0;
    pieces.push(text.slice(cursor, index));
    pieces.push(match[1] ? <code key={index}>{match[1]}</code> : <strong key={index}>{inlineMarkdown(match[2])}</strong>);
    cursor = index + match[0].length;
  }
  pieces.push(text.slice(cursor));
  return pieces;
}

export function stripMarkdown(md: string): string {
  return md
    .split(/\r?\n/)
    .map((line) =>
      line
        .replace(/^#{1,6}\s+/, "")
        .replace(/^\s*[-*+]\s+/, "• ")
        .replace(/^\s*>\s+/, "")
        .replace(/\*\*([^*]+)\*\*/g, "$1")
        .replace(/`([^`]+)`/g, "$1")
        .trimEnd(),
    )
    .join("\n")
    .replace(/\n{3,}/g, "\n\n")
    .trim();
}

export function MarkdownPreview({ text, empty }: { text: string; empty: string }) {
  if (!text.trim()) return <p className="muted">{empty}</p>;
  const blocks: ReactNode[] = [];
  let bullets: { index: number; text: string }[] = [];
  let ordered: { index: number; text: string }[] = [];
  function flushLists() {
    if (bullets.length) {
      blocks.push(<ul key={`ul-${bullets[0].index}`}>{bullets.map((item) => <li key={item.index}>{inlineMarkdown(item.text)}</li>)}</ul>);
      bullets = [];
    }
    if (ordered.length) {
      blocks.push(<ol key={`ol-${ordered[0].index}`}>{ordered.map((item) => <li key={item.index}>{inlineMarkdown(item.text)}</li>)}</ol>);
      ordered = [];
    }
  }
  text.split(/\r?\n/).forEach((line, index) => {
    const bullet = line.match(/^\s*[-*+]\s+(.+)$/);
    if (bullet) {
      if (ordered.length) flushLists();
      bullets.push({ index, text: bullet[1] });
      return;
    }
    const ord = line.match(/^\s*\d+\.\s+(.+)$/);
    if (ord) {
      if (bullets.length) flushLists();
      ordered.push({ index, text: ord[1] });
      return;
    }
    flushLists();
    if (/^\s*---+\s*$/.test(line)) {
      blocks.push(<hr key={index} />);
      return;
    }
    const quote = line.match(/^\s*>\s+(.+)$/);
    if (quote) {
      blocks.push(<blockquote key={index}>{inlineMarkdown(quote[1])}</blockquote>);
      return;
    }
    const heading = line.match(/^(#{1,6})\s+(.+)$/);
    if (heading) {
      const Heading = heading[1].length <= 2 ? "h4" : heading[1].length === 3 ? "h5" : "h6";
      blocks.push(<Heading key={index}>{inlineMarkdown(heading[2])}</Heading>);
    } else if (line.trim()) {
      blocks.push(<p key={index}>{inlineMarkdown(line)}</p>);
    }
  });
  flushLists();
  return <div className="work-markdown">{blocks}</div>;
}

export function TaskDrawer({
  task,
  canWrite,
  projects,
  onAsk,
  onClose,
  siblings = [],
  onNavigate,
}: {
  task: Task;
  canWrite: boolean;
  projects: Project[];
  onAsk: () => void;
  onClose: () => void;
  siblings?: Task[];
  onNavigate?: (id: number) => void;
}) {
  const { b, locale, run, state, t, toast, openScheduleDay, canStillEditTask, drafts } = useApp();
  const timebox = useTimebox(`${task.id}/${state.today}`);
  const scheduled = task.next_block ?? state.today_schedule?.find(block => block.track === "human" && block.task_id === task.id);
  const scheduledDate = scheduled?.date || state.today;
  const uid = state.user.id;
  const [viewMode, setViewMode] = useUiState<TaskViewMode>(uid, "work.taskView", "center");
  const [expanded, setExpanded] = useUiState<boolean>(uid, "work.taskExpanded", false);
  const [details, setDetails] = useState<TaskDetails | null>(null);
  const [loadFailed, setLoadFailed] = useState(false);
  const [retry, setRetry] = useState(0);
  const [titleDraft, setTitleDraft] = useState<string | null>(null);
  const [estimateDraft, setEstimateDraft] = useState<string | null>(null);
  const [notesDraft, setNotesDraft] = useState<string | null>(null);
  const [editingNotes, setEditingNotes] = useState(false);
  const prior = drafts.taskDetails.get(task.id);
  const [subtaskText, subtaskInput] = useState(prior?.projectId === task.project_id ? prior.subtask : "");
  const [commentText, commentInput] = useState(prior?.projectId === task.project_id ? prior.comment : "");
  function editDetail(field: "subtask" | "comment", text: string, submittedText?: string) {
    if (!canStillEditTask(task.id, task.project_id)) return;
    const entry = drafts.taskDetails.get(task.id) ?? { projectId: task.project_id, subtask: "", comment: "" };
    if (entry.projectId !== task.project_id || (submittedText !== undefined && entry[field] !== submittedText)) return;
    entry[field] = text;
    if (entry.comment || entry.subtask) drafts.taskDetails.set(task.id, entry);
    else drafts.taskDetails.delete(task.id);
    (field === "subtask" ? subtaskInput : commentInput)(text);
  }
  const [pending, setPending] = useState<"subtasks" | "forge" | "comments" | "delete" | null>(null);
  const [saving, setSaving] = useState(0);
  const [savedOnce, setSavedOnce] = useState(false);
  const [menuOpen, setMenuOpen] = useState(false);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [focusOpen, setFocusOpen] = useState(false);
  const drawerRef = useModalFocus(onClose);
  const titleRef = useRef<HTMLTextAreaElement>(null);
  const menuRef = useRef<HTMLDivElement>(null);
  useSwipeDismiss(drawerRef, { enabled: true, interactive: true, onDismiss: onClose });
  const path = `/api/tasks/${task.id}` as const;

  useEffect(() => {
    let active = true;
    void api<TaskDetails>(`${path}/details`).then((result) => {
      if (active) setDetails(result);
    }).catch(() => {
      if (active) setLoadFailed(true);
    });
    return () => { active = false; };
  }, [path, retry]);

  const current = details?.task ?? task;
  const assignee = current.assignee_kind === "agent" ? assistantOf(state.agents)?.name ?? current.assignee : current.assignee;
  const editable = canWrite && current.project_id === task.project_id;
  const currentProject = projects.find((project) => project.id === current.project_id);
  const canMove = editable && (current.project_id == null || currentProject?.role === "owner");
  const projectMilestones = currentProject?.milestones ?? [];
  const currentMilestone = projectMilestones.find((m) => m.id === current.milestone_id);
  const title = titleDraft ?? b(current.title);
  const noteText = notesDraft ?? current.notes_md ?? "";
  const estimate = estimateDraft ?? String(current.estimate_min ?? 30);
  const completed = details?.subtasks.filter((item) => item.done).length ?? 0;
  const total = details?.subtasks.length ?? 0;
  const focusMin = current.actual_focus_min ?? 0;
  const focusTarget = Math.max(1, current.estimate_min || 30);
  // A drawer may have been reopened while its original request is still in flight.
  const [resuming, setResuming] = useState(() => drafts.taskWrites.has(task.id));
  useEffect(() => {
    if (!resuming) return;
    let current = true;
    const resume = () => {
      if (!current) return;
      const entry = drafts.taskDetails.get(task.id);
      subtaskInput(entry?.subtask || "");
      commentInput(entry?.comment || "");
      setRetry(value => value + 1);
      setResuming(false);
    };
    void Promise.resolve(drafts.taskWrites.get(task.id)).then(resume, resume);
    return () => { current = false; };
  }, [drafts, task.id, resuming]);
  const busy = pending !== null || timebox.pending || resuming;
  const taskScope = { expected_project_id: task.project_id };
  const subtaskData = { ...taskScope, title: subtaskText.trim() };
  const commentData = { ...taskScope, body: commentText.trim() };
  const retrySubtask = !busy && drafts.creations.unresolvedId(`${path}/subtasks`, subtaskData);
  const retryComment = !busy && drafts.creations.unresolvedId(`${path}/comments`, commentData);
  const retryBreakdown = !busy && drafts.creations.unresolvedId(`${path}/ai-subtasks`, taskScope);
  const idx = siblings.findIndex((s) => s.id === task.id);
  const prevTask = idx > 0 ? siblings[idx - 1] : undefined;
  const nextTask = idx >= 0 && idx < siblings.length - 1 ? siblings[idx + 1] : undefined;
  const dateFormat = new Intl.DateTimeFormat(locale === "zh" ? "zh-CN" : "en", {
    dateStyle: "medium", timeStyle: "short", timeZone: state.user.home_timezone,
  });

  function updateDetails(update: (value: TaskDetails) => TaskDetails) {
    setDetails((previous) => previous ? update(previous) : previous);
  }

  async function mutate<T>(mode: NonNullable<typeof pending>, request: () => Promise<T>, apply: (result: T) => void) {
    if (busy || drafts.taskWrites.has(task.id) || !canStillEditTask(task.id, task.project_id)) return;
    setPending(mode);
    const job = run(async () => {
      try { return await request(); }
      catch (error) {
        // The original button becomes the retry action. Keep the draft visible.
        if (error instanceof CreationError && error.key === "creationUnconfirmed") return;
        throw error;
      }
    }).then(result => {
      if (result !== undefined && (mode === "delete" || canStillEditTask(task.id, task.project_id))) apply(result);
    });
    drafts.taskWrites.set(task.id, job);
    try { await job; } finally {
      drafts.taskWrites.delete(task.id);
      setPending(null);
    }
  }

  // Serialize saves per open task. A rapid edit back to the original value
  // is a new change when the previous value is still in flight.
  type Patch = Record<string, string | number | null>;
  const sending = useRef(new Map<string, Patch>());
  const queue = useRef(Promise.resolve());
  function submitted(key: string, fallback: string | number) {
    return sending.current.get(key)?.[key] ?? fallback;
  }
  async function patch(changes: Patch) {
    if (!editable || !Object.keys(changes).length) return false;
    for (const key of Object.keys(changes)) sending.current.set(key, changes);
    setSaving(n => n + 1);
    const job = queue.current.then(async () => {
      if (!canStillEditTask(task.id, task.project_id)) return false;
      const saved = await run(() => api<Task>(path, "PATCH", { ...changes, expected_project_id: task.project_id }));
      if (!saved) return false;
      updateDetails(value => ({ ...value, task: saved }));
      setSavedOnce(true);
      return Object.keys(changes).every(key => sending.current.get(key) === changes);
    });
    queue.current = job.then(() => undefined, () => undefined);
    try {
      return await job;
    } finally {
      for (const key of Object.keys(changes)) {
        if (sending.current.get(key) === changes) sending.current.delete(key);
      }
      setSaving(n => n - 1);
    }
  }

  const cancellingTitle = useRef(false);
  function commitTitle() {
    if (cancellingTitle.current || titleDraft === null) return;
    const value = titleDraft.trim();
    if (sending.current.get("title")?.title === value) return;
    if (!value || value === b(current.title) && !sending.current.has("title")) {
      setTitleDraft(null);
      return;
    }
    void patch({ title: value }).then(saved => {
      if (saved) setTitleDraft(draft => draft === titleDraft ? null : draft);
    });
  }

  function commitEstimate() {
    if (estimateDraft === null) return;
    const value = Math.round(Number(estimateDraft));
    if (sending.current.get("estimate_min")?.estimate_min === value) return;
    if (!Number.isFinite(value) || value < 1 || value > 1440 || (value === (current.estimate_min ?? 30) && !sending.current.has("estimate_min"))) {
      setEstimateDraft(null);
      return;
    }
    void patch({ estimate_min: value }).then(saved => {
      if (saved) setEstimateDraft(draft => draft === estimateDraft ? null : draft);
    });
  }

  function commitNotes() {
    setEditingNotes(false);
    if (notesDraft === null) return;
    if (sending.current.get("notes_md")?.notes_md === notesDraft) return;
    if (notesDraft === (current.notes_md ?? "") && !sending.current.has("notes_md")) {
      setNotesDraft(null);
      return;
    }
    void patch({ notes_md: notesDraft }).then(saved => {
      if (saved) setNotesDraft(draft => draft === notesDraft ? null : draft);
    });
  }

  // Flush any unsaved inline drafts when the dialog closes or navigates to another task.
  const flushRef = useRef<() => void>(() => undefined);
  flushRef.current = () => {
    if (!editable || !canStillEditTask(task.id, task.project_id)) return;
    const changes: Record<string, string> = {};
    const tv = cancellingTitle.current ? undefined : titleDraft?.trim();
    if (tv && tv !== submitted("title", b(current.title))) changes.title = tv;
    if (notesDraft !== null && notesDraft !== submitted("notes_md", current.notes_md ?? "")) changes.notes_md = notesDraft;
    if (Object.keys(changes).length) void patch(changes);
  };
  useEffect(() => () => flushRef.current(), []);

  // Auto-grow the inline title editor.
  useLayoutEffect(() => {
    const el = titleRef.current;
    if (!el) return;
    el.style.height = "auto";
    el.style.height = `${el.scrollHeight}px`;
  }, [title, viewMode, expanded]);

  // J / K keyboard navigation between tasks of the current board.
  useEffect(() => {
    function onKey(event: KeyboardEvent) {
      if (event.defaultPrevented || event.metaKey || event.ctrlKey || event.altKey || focusOpen) return;
      const target = event.target as HTMLElement | null;
      if (target?.closest("input, textarea, [contenteditable='true']")) return;
      if (document.querySelector(".select-menu")) return;
      const key = event.key.toLowerCase();
      if (key === "j" && nextTask && onNavigate) {
        event.preventDefault();
        onNavigate(nextTask.id);
      } else if (key === "k" && prevTask && onNavigate) {
        event.preventDefault();
        onNavigate(prevTask.id);
      }
    }
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [nextTask, prevTask, onNavigate, focusOpen]);

  // Close the "more" menu on outside pointer.
  useEffect(() => {
    if (!menuOpen) return;
    function onPointer(event: PointerEvent) {
      if (menuRef.current && !menuRef.current.contains(event.target as Node)) setMenuOpen(false);
    }
    window.addEventListener("pointerdown", onPointer, true);
    return () => window.removeEventListener("pointerdown", onPointer, true);
  }, [menuOpen]);

  function copyLink() {
    setMenuOpen(false);
    const link = `${window.location.origin}/?task=${current.id}#work`;
    const done = () => toast(t("workTaskLinkCopied"));
    if (navigator.clipboard?.writeText) {
      void navigator.clipboard.writeText(link).then(done).catch(() => toast(t("actionFailed")));
    } else {
      toast(link);
    }
  }

  function addSubtask() {
    if (!subtaskData.title) return;
    void mutate("subtasks", () => drafts.creations.submit(`${path}/subtasks`, subtaskData), (added) => {
      updateDetails((previous) => ({ ...previous, subtasks: [...previous.subtasks.filter(item => item.id !== added.id), added] }));
      editDetail("subtask", "", subtaskText);
    });
  }

  function addComment() {
    if (!commentData.body) return;
    void mutate("comments", () => drafts.creations.submit(`${path}/comments`, commentData), (added) => {
      updateDetails((previous) => ({ ...previous, comments: [...previous.comments.filter(item => item.id !== added.id), added] }));
      editDetail("comment", "", commentText);
    });
  }

  const dirty = titleDraft !== null || notesDraft !== null || estimateDraft !== null;
  const saveStatus = saving > 0 ? t("workSaving") : dirty ? t("workTaskUnsaved") : savedOnce ? t("workTaskAutoSaved") : t("workTaskAutoSaveHint");

  return createPortal(
    <div className="scrim work-task-scrim" data-view={viewMode} onMouseDown={onClose}>
      <div
        ref={drawerRef}
        className="modal work-task-drawer"
        tabIndex={-1}
        data-view={viewMode}
        data-expanded={(viewMode === "center" && expanded) || undefined}
        role="dialog"
        aria-modal="true"
        aria-label={title || t("workInspector")}
        onMouseDown={(event) => event.stopPropagation()}
      >
        <header className="modal-hd work-task-drawer-header td-hd">
          <h2 className="td-crumbs" id="work-task-drawer-title">
            <span className="td-crumb">{currentProject ? b(currentProject.name) : t("workNoProject")}</span>
            {currentMilestone && (
              <>
                <ChevronRight size={13} strokeWidth={1.8} aria-hidden="true" />
                <span className="td-crumb">{b(currentMilestone.title)}</span>
              </>
            )}
            <ChevronRight size={13} strokeWidth={1.8} aria-hidden="true" />
            <span className="td-crumb td-crumb-id tnum">#{current.id}</span>
          </h2>
          <div className="td-tools">
            {idx >= 0 && siblings.length > 1 && (
              <>
                <span className="td-pos tnum">{idx + 1} / {siblings.length}</span>
                <button
                  type="button"
                  className="td-tool"
                  disabled={!prevTask}
                  aria-label={t("workTaskPrev")}
                  title={`${t("workTaskPrev")} (K)`}
                  onClick={() => prevTask && onNavigate?.(prevTask.id)}
                >
                  <ChevronUp size={16} strokeWidth={1.8} />
                </button>
                <button
                  type="button"
                  className="td-tool"
                  disabled={!nextTask}
                  aria-label={t("workTaskNext")}
                  title={`${t("workTaskNext")} (J)`}
                  onClick={() => nextTask && onNavigate?.(nextTask.id)}
                >
                  <ChevronDown size={16} strokeWidth={1.8} />
                </button>
                <span className="td-sep" aria-hidden="true" />
              </>
            )}
            <button type="button" className="td-tool td-desk-only" aria-label={t("workTaskCopyLink")} title={t("workTaskCopyLink")} onClick={copyLink}>
              <Link2 size={15} strokeWidth={1.8} />
            </button>
            {viewMode === "center" && (
              <button
                type="button"
                className="td-tool td-desk-only"
                aria-label={expanded ? t("workTaskCollapse") : t("workTaskExpand")}
                title={expanded ? t("workTaskCollapse") : t("workTaskExpand")}
                onClick={() => setExpanded(!expanded)}
              >
                {expanded ? <Minimize2 size={15} strokeWidth={1.8} /> : <Maximize2 size={15} strokeWidth={1.8} />}
              </button>
            )}
            <div className="td-menu-wrap" ref={menuRef}>
              <button
                type="button"
                className="td-tool"
                aria-haspopup="menu"
                aria-expanded={menuOpen}
                aria-label={t("workTaskMore")}
                title={t("workTaskMore")}
                onClick={() => setMenuOpen((open) => !open)}
              >
                <Ellipsis size={16} strokeWidth={1.8} />
              </button>
              {menuOpen && (
                <div
                  className="td-menu"
                  role="menu"
                  onKeyDown={(event) => {
                    if (event.key === "Escape") {
                      event.preventDefault();
                      setMenuOpen(false);
                    }
                  }}
                >
                  <button
                    type="button"
                    role="menuitem"
                    className="td-menu-item td-desk-only"
                    onClick={() => { setViewMode(viewMode === "center" ? "peek" : "center"); setMenuOpen(false); }}
                  >
                    {viewMode === "center" ? <PanelRight size={14} strokeWidth={1.8} /> : <Columns2 size={14} strokeWidth={1.8} />}
                    <span>{viewMode === "center" ? t("workTaskViewPeek") : t("workTaskViewCenter")}</span>
                  </button>
                  <button type="button" role="menuitem" className="td-menu-item" onClick={copyLink}>
                    <Link2 size={14} strokeWidth={1.8} />
                    <span>{t("workTaskCopyLink")}</span>
                  </button>
                  {editable && (
                    <button
                      type="button"
                      role="menuitem"
                      className="td-menu-item danger"
                      onClick={() => { setConfirmDelete(true); setMenuOpen(false); }}
                    >
                      <Trash2 size={14} strokeWidth={1.8} />
                      <span>{t("workDeleteTask")}</span>
                    </button>
                  )}
                </div>
              )}
            </div>
            <button type="button" className="icon-btn td-close" aria-label={t("close")} onClick={onClose}>
              <X size={18} strokeWidth={1.7} />
            </button>
          </div>
        </header>

        <div className="td-body">
          <div className="td-main">
            {confirmDelete && (
              <div className="td-confirm" role="alert">
                <p>{t("workDeleteTaskHint")}</p>
                <div className="row-gap">
                  <button type="button" className="btn sm" onClick={() => setConfirmDelete(false)} disabled={busy}>{t("cancel")}</button>
                  <button
                    type="button"
                    className="btn sm work-delete-button td-danger-btn"
                    disabled={busy}
                    onClick={() => {
                      void mutate("delete", () => api<{ ok: boolean; trash_id?: number }>(path, "DELETE"), (res) => {
                        const days = state.trash_summary?.retention_days ?? state.user.trash_retention_days ?? 30;
                        toast(t("trashMovedToast", { n: days }), { undoTrashId: res?.trash_id });
                        onClose();
                      });
                    }}
                  >
                    <Trash2 size={14} strokeWidth={1.8} /> {t("workConfirmDelete")}
                  </button>
                </div>
              </div>
            )}

            {editable ? (
              <textarea
                ref={titleRef}
                className="td-title"
                rows={1}
                value={title}
                maxLength={120}
                aria-label={t("workTaskTitle")}
                onChange={(event) => setTitleDraft(event.target.value.replace(/\n/g, " "))}
                onBlur={commitTitle}
                onKeyDown={(event) => {
                  if (event.nativeEvent.isComposing || event.keyCode === 229) {
                    event.stopPropagation();
                    return;
                  }
                  if (event.key === "Enter") {
                    event.preventDefault();
                    event.currentTarget.blur();
                  } else if (event.key === "Escape") {
                    event.preventDefault();
                    event.stopPropagation();
                    cancellingTitle.current = true;
                    setTitleDraft(null);
                    event.currentTarget.blur();
                    cancellingTitle.current = false;
                  }
                }}
              />
            ) : (
              <h1 className="td-title td-title-ro">{title}</h1>
            )}

            <section className="td-section">
              <div className="td-sec-hd">
                <h3>{t("workTaskDescription")}</h3>
                {editingNotes && <span className="td-hint">{t("workTaskMdHint")}</span>}
              </div>
              {editable && editingNotes ? (
                <textarea
                  className="td-notes-input"
                  autoFocus
                  value={noteText}
                  maxLength={16000}
                  rows={8}
                  aria-label={t("workTaskDescription")}
                  placeholder={t("workTaskDescPh")}
                  onChange={(event) => setNotesDraft(event.target.value)}
                  onBlur={commitNotes}
                  onKeyDown={(event) => {
                    if (event.key === "Escape" || (event.key === "Enter" && (event.metaKey || event.ctrlKey))) {
                      event.preventDefault();
                      event.currentTarget.blur();
                    }
                  }}
                />
              ) : (
                <div
                  className="td-notes-view"
                  data-editable={editable || undefined}
                  role={editable ? "button" : undefined}
                  tabIndex={editable ? 0 : undefined}
                  aria-label={editable ? t("workTaskEditDesc") : undefined}
                  onClick={() => { if (editable) setEditingNotes(true); }}
                  onKeyDown={(event) => {
                    if (editable && event.key === "Enter") {
                      event.preventDefault();
                      setEditingNotes(true);
                    }
                  }}
                >
                  <MarkdownPreview text={noteText} empty={editable ? t("workTaskDescPh") : t("workEmptyNotes")} />
                </div>
              )}
            </section>

            <section className="td-section">
              <div className="td-sec-hd">
                <h3><ListChecks size={15} strokeWidth={1.75} aria-hidden="true" /> {t("workSubtasks")}</h3>
                {total > 0 && <span className="td-count tnum">{completed}/{total}</span>}
                {editable && details && (
                  <button
                    type="button"
                    className="btn ghost sm td-forge"
                    disabled={busy}
                    onClick={() => {
                      void mutate("forge", () => drafts.creations.submit(`${path}/ai-subtasks`, taskScope), (result) => updateDetails((value) => ({
                        ...value, subtasks: [...value.subtasks, ...result.subtasks.filter(row => !value.subtasks.some(item => item.id === row.id))],
                      })));
                    }}
                  >
                    {pending === "forge" ? <LoaderCircle className="work-spin" size={14} strokeWidth={1.7} /> : <Sparkles size={14} strokeWidth={1.7} />}
                    {t(pending === "forge" ? "workForgeWorking" : retryBreakdown ? "retryTaskSave" : "workForge")}
                  </button>
                )}
              </div>
              {total > 0 && (
                <div className="work-subtask-progress" role="progressbar" aria-label={t("workSubtaskProgress", { done: completed, total })} aria-valuenow={Math.round((completed / total) * 100)} aria-valuemin={0} aria-valuemax={100}>
                  <span style={{ width: `${(completed / total) * 100}%` }} />
                </div>
              )}
              {!details ? (
                <p className="muted small">{t(loadFailed ? "workLoadFailed" : "workLoading")}{loadFailed && <> · <button type="button" className="link" onClick={() => { setLoadFailed(false); setRetry((value) => value + 1); }}>{t("workRetry")}</button></>}</p>
              ) : (
                <>
                  {total > 0 && (
                    <ul className="work-subtasks td-subtasks">
                      {details.subtasks.map((item) => (
                        <li key={item.id} className="work-subtask">
                          <label className="check work-subtask-toggle">
                            <input type="checkbox" checked={item.done} disabled={busy || !editable} onChange={(event) => {
                              const done = event.target.checked;
                              void mutate("subtasks", () => api<TaskSubtask>(`${path}/subtasks/${item.id}`, "PATCH", { done }), (saved) => updateDetails((value) => ({
                                ...value, subtasks: value.subtasks.map((subtask) => subtask.id === saved.id ? saved : subtask),
                              })));
                            }} />
                            <span className="box" aria-hidden="true"><Check size={13} strokeWidth={1.65} /></span>
                            <span data-done={item.done}>{item.title}</span>
                          </label>
                          {editable && (
                            <button type="button" className="td-row-del" aria-label={t("workDeleteSubtask", { title: item.title })} disabled={busy} onClick={() => {
                              void mutate("subtasks", () => api(`${path}/subtasks/${item.id}`, "DELETE"), () => updateDetails((value) => ({
                                ...value, subtasks: value.subtasks.filter((subtask) => subtask.id !== item.id),
                              })));
                            }}>
                              <Trash2 size={13} strokeWidth={1.7} />
                            </button>
                          )}
                        </li>
                      ))}
                    </ul>
                  )}
                  {editable && (
                    <form className="td-inline-add" onSubmit={(event) => { event.preventDefault(); addSubtask(); }}>
                      <Plus size={14} strokeWidth={1.8} aria-hidden="true" />
                      <input
                        name="subtask"
                        className="plain"
                        aria-label={t("workAddSubtask")}
                        placeholder={t("workAddSubtask")}
                        value={subtaskText}
                        onChange={(event) => editDetail("subtask", event.target.value)}
                        maxLength={120}
                        disabled={busy}
                      />
                      {subtaskData.title && <button className="btn sm" disabled={busy}>{t(retrySubtask ? "retryTaskSave" : "add")}</button>}
                    </form>
                  )}
                </>
              )}
            </section>

            <section className="td-section td-activity">
              <div className="td-sec-hd">
                <h3><MessageSquare size={15} strokeWidth={1.75} aria-hidden="true" /> {t("workComments")}</h3>
                {details && details.comments.length > 0 && <span className="td-count tnum">{details.comments.length}</span>}
              </div>
              {details && (details.comments.length === 0 ? (
                <p className="muted small">{t("workEmptyComments")}</p>
              ) : (
                <ol className="td-comments">
                  {details.comments.map((item) => {
                    const author = item.author_name || t(item.author_type === "agent" ? "workCommentAgent" : "workCommentYou");
                    const addedAt = new Date(item.created_at);
                    return (
                      <li key={item.id} className="td-comment">
                        <span className="td-avatar" aria-hidden="true">{author.slice(0, 1).toUpperCase()}</span>
                        <div className="td-comment-body">
                          <div className="td-comment-hd">
                            <strong>{author}</strong>
                            <time dateTime={item.created_at}>{Number.isNaN(addedAt.getTime()) ? item.created_at : dateFormat.format(addedAt)}</time>
                            {editable && (
                              <button type="button" className="td-row-del" aria-label={t("workDeleteComment", { author })} disabled={busy} onClick={() => {
                                void mutate("comments", () => api(`${path}/comments/${item.id}`, "DELETE"), () => updateDetails((value) => ({
                                  ...value, comments: value.comments.filter((comment) => comment.id !== item.id),
                                })));
                              }}>
                                <Trash2 size={13} strokeWidth={1.7} />
                              </button>
                            )}
                          </div>
                          <p>{item.body}</p>
                        </div>
                      </li>
                    );
                  })}
                </ol>
              ))}
              {editable && details && (
                <form className="td-composer" onSubmit={(event) => { event.preventDefault(); addComment(); }}>
                  <textarea
                    aria-label={t("workCommentInput")}
                    placeholder={t("workCommentInput")}
                    value={commentText}
                    onChange={(event) => editDetail("comment", event.target.value)}
                    onKeyDown={(event) => {
                      if (event.key === "Enter" && (event.metaKey || event.ctrlKey)) {
                        event.preventDefault();
                        addComment();
                      }
                    }}
                    rows={2}
                    maxLength={4000}
                    disabled={busy}
                  />
                  <div className="td-composer-ft">
                    {retryComment ? <span className="td-hint" role="status">{t("taskSaveUncertain")}</span>
                      : <span className="td-hint td-shortcut">{t("workTaskSendHint")}</span>}
                    <button className="btn primary sm" disabled={busy || !commentData.body}>{t(retryComment ? "retryTaskSave" : "workPostComment")}</button>
                  </div>
                </form>
              )}
            </section>
          </div>

          <aside className="td-side" aria-label={t("workTaskProperties")}>
            <div className="td-props">
              <div className="td-prop">
                <span className="td-prop-k">{t("workTaskStatus")}</span>
                <div className="td-prop-v">
                  <i className="col-dot" data-col={current.status} aria-hidden="true" />
                  {editable ? (
                    <Select
                      variant="inline"
                      value={current.status}
                      onChange={(value) => void patch({ status: value })}
                      ariaLabel={t("workTaskStatus")}
                      options={statuses.map((item) => ({ value: item.id, label: t(item.key) }))}
                    />
                  ) : <span>{t(statuses.find((item) => item.id === current.status)?.key ?? "colBacklog")}</span>}
                </div>
              </div>
              <div className="td-prop">
                <span className="td-prop-k">{t("workPriority")}</span>
                <div className="td-prop-v">
                  {editable ? (
                    <Select
                      variant="inline"
                      value={current.priority}
                      onChange={(value) => void patch({ priority: value })}
                      ariaLabel={t("workPriority")}
                      options={["P0", "P1", "P2"].map((value) => ({ value, label: t(`workPrio_${value}`) }))}
                    />
                  ) : <span className="badge tnum" data-prio={current.priority}>{current.priority}</span>}
                </div>
              </div>
              <div className="td-prop">
                <span className="td-prop-k">{t("workProject")}</span>
                <div className="td-prop-v">
                  {canMove ? (
                    <Select
                      variant="inline"
                      value={current.project_id == null ? "" : String(current.project_id)}
                      onChange={(value) => void patch({ project_id: value ? Number(value) : null, milestone_id: null })}
                      ariaLabel={t("workProject")}
                      options={[
                        { value: "", label: t("workNoProject") },
                        ...projects.filter((project) => project.role !== "viewer" || project.id === current.project_id).map((project) => ({ value: String(project.id), label: b(project.name) })),
                      ]}
                    />
                  ) : <span>{currentProject ? b(currentProject.name) : t("workNoProject")}</span>}
                </div>
              </div>
              {projectMilestones.length > 0 && (
                <div className="td-prop">
                  <span className="td-prop-k">{t("workMilestoneLabel")}</span>
                  <div className="td-prop-v">
                    {editable ? (
                      <Select
                        variant="inline"
                        value={current.milestone_id == null ? "" : String(current.milestone_id)}
                        onChange={(value) => void patch({ milestone_id: value ? Number(value) : null })}
                        ariaLabel={t("workMilestoneLabel")}
                        options={[
                          { value: "", label: t("workNoMilestone") },
                          ...projectMilestones.map((ms) => ({ value: String(ms.id), label: b(ms.title) })),
                        ]}
                      />
                    ) : <span>{currentMilestone ? b(currentMilestone.title) : t("workNoMilestone")}</span>}
                  </div>
                </div>
              )}
              <div className="td-prop">
                <span className="td-prop-k">{t("workDueDate")}</span>
                <div className="td-prop-v">
                  <DatePill
                    className="td-date-pill"
                    value={current.due_date ?? ""}
                    ariaLabel={t("workDueDate")}
                    placeholder={t("datePick")}
                    locale={locale}
                    readOnly={!editable}
                    onChange={(next) => void patch({ due_date: next })}
                  />
                </div>
              </div>
              <div className="td-prop">
                <span className="td-prop-k">{t("workTaskEstimateShort")}</span>
                <div className="td-prop-v">
                  <input
                    type="number"
                    className="td-prop-input td-prop-num tnum"
                    min={1}
                    max={1440}
                    value={estimate}
                    aria-label={t("workEstimate")}
                    readOnly={!editable}
                    onChange={(event) => setEstimateDraft(event.target.value)}
                    onBlur={commitEstimate}
                    onKeyDown={(event) => {
                      if (event.key === "Enter") {
                        event.preventDefault();
                        event.currentTarget.blur();
                      }
                    }}
                  />
                  <span className="muted small">{t("workTaskMinutes")}</span>
                </div>
              </div>
            </div>

            <div className="td-focus">
              <div className="td-focus-hd">
                <span><Clock size={13} strokeWidth={1.8} aria-hidden="true" /> {t("workActualFocus")}</span>
                <span className="tnum">{focusMin} / {focusTarget}m</span>
              </div>
              <div className="work-subtask-progress" role="progressbar" aria-label={t("workActualFocus")} aria-valuenow={Math.min(100, Math.round((focusMin / focusTarget) * 100))} aria-valuemin={0} aria-valuemax={100}>
                <span style={{ width: `${Math.min(100, (focusMin / focusTarget) * 100)}%` }} />
              </div>
              <div className="td-focus-acts">
                {scheduled ? <button type="button" className="btn sm td-scheduled" onClick={() => {
                  onClose();
                  openScheduleDay(scheduledDate, scheduled.id);
                }}>
                  <CalendarPlus size={14} strokeWidth={1.7} aria-hidden="true" />
                  <span>{t("todaySlotCheck")} · {scheduledDate !== state.today && <>{scheduledDate} </>}<span className="tnum">{scheduled.start}–{scheduled.end}</span></span>
                </button> : current.status !== "done" && !timebox.review && <button type="button" className="btn sm td-timebox"
                  disabled={busy || saving > 0 || timebox.disabled} onClick={async () => {
                    if (await timebox.place(current.id, state.today)) setRetry((value) => value + 1);
                  }}>
                  <CalendarPlus size={14} strokeWidth={1.7} aria-hidden="true" /> {t("workTimeboxToday")}
                </button>}
                <button type="button" className="btn primary sm" disabled={busy} onClick={() => setFocusOpen(true)}>
                  <Play size={14} strokeWidth={1.7} aria-hidden="true" /> {t(state.focus_timer?.active ? "focusTimer" : "startFocus")}
                </button>
              </div>
              {!scheduled && <TimeboxReview box={timebox} day={state.today} disabled={busy || saving > 0} onPlaced={() => setRetry(value => value + 1)} />}
              <button type="button" className="btn sm" disabled={busy} onClick={onAsk}>
                <Sparkles size={14} strokeWidth={1.7} aria-hidden="true" /> {t("workAskPartner")}
              </button>
            </div>

            <div className="td-meta-card">
              <div className="td-meta-hd">{t("taskMetaTitle")}</div>
              <div className="td-meta-row">
                <span>{t("taskMetaAssignee")}</span>
                <strong className="td-meta-who">
                  <span className="td-avatar sm" aria-hidden="true">{(assignee || "?").slice(0, 1).toUpperCase()}</span>
                  {assignee || "—"}
                </strong>
              </div>
              <div className="td-meta-row">
                <span>{t("workSubtasks")}</span>
                <strong className="tnum">{details ? `${completed}/${total}` : `${current.subtasks_done ?? 0}/${current.subtasks_total ?? 0}`}</strong>
              </div>
              <div className="td-meta-row">
                <span>{t("taskMetaComments")}</span>
                <strong className="tnum">{details ? details.comments.length : current.comments_count ?? 0}</strong>
              </div>
            </div>

            <p className="td-foot-meta" aria-live="polite">
              <span>{editable ? saveStatus : t("readOnly")}</span>
              {siblings.length > 1 && idx >= 0 && <span className="td-desk-only">{t("workTaskKbdHint")}</span>}
            </p>
          </aside>
        </div>
      </div>
      {focusOpen && (
        <FocusTimerModal
          target={{ title: current.title, durationMin: Math.max(15, Math.min(90, current.estimate_min || 25)), taskId: current.id }}
          onClose={() => { setFocusOpen(false); setRetry((r) => r + 1); }}
        />
      )}
    </div>, document.body,
  );
}
