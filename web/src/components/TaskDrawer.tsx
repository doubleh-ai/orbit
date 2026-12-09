import { CalendarPlus, Check, Clock, ListChecks, LoaderCircle, MessageSquare, Play, Plus, Sparkles, Trash2, X } from "lucide-react";
import { useEffect, useState, type ReactNode } from "react";
import { createPortal } from "react-dom";
import { api } from "../api";
import { useApp } from "../ctx";
import { useSwipeDismiss } from "../swipeBack";
import type { Project, Task, TaskComment, TaskDetails, TaskSubtask } from "../types";
import { Seg, Select, useModalFocus } from "../ui";
import { FocusTimerModal } from "./FocusTimerModal";

const statuses = [
  { id: "backlog", key: "colBacklog" },
  { id: "in_progress", key: "colDoing" },
  { id: "review", key: "colReview" },
  { id: "done", key: "colDone" },
] as const;

type TaskFields = {
  title?: string;
  status?: Task["status"];
  priority?: Task["priority"];
  project_id?: number | null;
  milestone_id?: number | null;
  due_date?: string;
  estimate_min?: string;
};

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

export function TaskDrawer({ task, canWrite, projects, onClose }: {
  task: Task;
  canWrite: boolean;
  projects: Project[];
  onClose: () => void;
}) {
  const { b, locale, run, state, t, toast } = useApp();
  const [details, setDetails] = useState<TaskDetails | null>(null);
  const [loadFailed, setLoadFailed] = useState(false);
  const [retry, setRetry] = useState(0);
  const [fields, setFields] = useState<TaskFields>({});
  const [notes, setNotes] = useState<string | null>(null);
  const [notesMode, setNotesMode] = useState<"edit" | "preview">(task.notes_md ? "preview" : "edit");
  const [subtaskText, setSubtaskText] = useState("");
  const [commentText, setCommentText] = useState("");
  const [pending, setPending] = useState<"fields" | "notes" | "subtasks" | "forge" | "comments" | "delete" | "timebox" | null>(null);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [focusOpen, setFocusOpen] = useState(false);
  const drawerRef = useModalFocus(onClose);
  useSwipeDismiss(drawerRef, { enabled: true, interactive: true, onDismiss: onClose });
  const path = `/api/tasks/${task.id}`;

  useEffect(() => {
    let active = true;
    void api<TaskDetails>(`${path}/details`).then((result) => {
      if (active) setDetails(result);
    }).catch(() => {
      if (active) setLoadFailed(true);
    });
    return () => { active = false; };
  }, [path, retry]);

  async function mutate<T>(mode: NonNullable<typeof pending>, request: () => Promise<T>, apply: (result: T) => void) {
    if (pending) return;
    setPending(mode);
    try {
      const result = await run(request);
      if (result !== undefined) apply(result);
    } finally {
      setPending(null);
    }
  }

  function updateDetails(update: (value: TaskDetails) => TaskDetails) {
    setDetails((previous) => previous ? update(previous) : previous);
  }

  const current = details?.task ?? task;
  const projectId = fields.project_id === undefined ? current.project_id : fields.project_id;
  const milestoneId = fields.milestone_id === undefined ? (current.milestone_id ?? null) : fields.milestone_id;
  const targetProject = projects.find((project) => project.id === projectId);
  const projectMilestones = targetProject?.milestones ?? [];
  const noteText = notes ?? current.notes_md ?? "";
  const completed = details?.subtasks.filter((item) => item.done).length ?? 0;
  const total = details?.subtasks.length ?? 0;
  const editable = canWrite;
  const currentProject = projects.find((project) => project.id === current.project_id);
  const canMove = editable && (current.project_id == null || currentProject?.role === "owner");
  const busy = pending !== null;
  const title = fields.title ?? b(current.title);
  const status = fields.status ?? current.status;
  const priority = fields.priority ?? current.priority;
  const dueDate = fields.due_date ?? current.due_date ?? "";
  const estimate = fields.estimate_min ?? String(current.estimate_min ?? 30);
  const dateFormat = new Intl.DateTimeFormat(locale === "zh" ? "zh-CN" : "en", {
    dateStyle: "medium", timeStyle: "short", timeZone: state.user.home_timezone,
  });

  async function saveFields() {
    const trimmed = title.trim();
    if (!trimmed) return;
    const changes: Record<string, string | number | null> = {};
    if (trimmed !== b(current.title)) changes.title = trimmed;
    if (status !== current.status) changes.status = status;
    if (priority !== current.priority) changes.priority = priority;
    if (canMove && projectId !== current.project_id) changes.project_id = projectId;
    if (milestoneId !== (current.milestone_id ?? null)) changes.milestone_id = milestoneId;
    if (dueDate !== (current.due_date ?? "")) changes.due_date = dueDate;
    if (Number(estimate) !== (current.estimate_min ?? 30)) changes.estimate_min = Number(estimate);
    if (!Object.keys(changes).length) return;
    await mutate("fields", () => api<Task>(path, "PATCH", changes), (saved) => {
      updateDetails((value) => ({ ...value, task: saved }));
      setFields({});
    });
  }

  function saveNotes() {
    return mutate("notes", () => api<Task>(path, "PATCH", { notes_md: noteText }), (saved) => {
      updateDetails((value) => ({ ...value, task: saved }));
      setNotes(null);
    });
  }

  function addSubtask() {
    const value = subtaskText.trim();
    if (!value) return;
    void mutate("subtasks", () => api<TaskSubtask>(`${path}/subtasks`, "POST", { title: value }), (added) => {
      updateDetails((previous) => ({ ...previous, subtasks: [...previous.subtasks, added] }));
      setSubtaskText("");
    });
  }

  function addComment() {
    const body = commentText.trim();
    if (!body) return;
    void mutate("comments", () => api<TaskComment>(`${path}/comments`, "POST", { body }), (added) => {
      updateDetails((previous) => ({ ...previous, comments: [...previous.comments, added] }));
      setCommentText("");
    });
  }

  return createPortal(
    <div className="scrim work-task-scrim" onMouseDown={onClose}>
      <div ref={drawerRef} className="modal work-task-drawer" role="dialog" aria-modal="true" aria-labelledby="work-task-drawer-title" onMouseDown={(event) => event.stopPropagation()}>
        <header className="modal-hd work-task-drawer-header">
          <h2 id="work-task-drawer-title">{t("workInspector")}</h2>
          <button type="button" className="icon-btn" aria-label={t("close")} onClick={onClose}><X size={19} strokeWidth={1.65} /></button>
        </header>

        {!details ? <div className="work-drawer-section" role="status">
          <p className="muted">{t(loadFailed ? "workLoadFailed" : "workLoading")}</p>
          {loadFailed && <button type="button" className="btn" onClick={() => { setLoadFailed(false); setRetry((value) => value + 1); }}>{t("workRetry")}</button>}
        </div> : <>
          <form className="work-drawer-section" onSubmit={(event) => { event.preventDefault(); void saveFields(); }}>
            <fieldset className="work-task-fields" disabled={busy}>
              <label className="field work-field-wide">{t("workTaskTitle")}
                <input className="work-title-input" value={title} onChange={(event) => setFields({ ...fields, title: event.target.value })} maxLength={120} required readOnly={!editable} />
              </label>
              <div className="field">
                <span>{t("workTaskStatus")}</span>
                {editable ? <Select value={status} onChange={(value) => setFields({ ...fields, status: value as Task["status"] })} ariaLabel={t("workTaskStatus")} options={statuses.map((item) => ({ value: item.id, label: t(item.key) }))} /> :
                  <span className="work-read-field">{t(statuses.find((item) => item.id === status)?.key ?? "colBacklog")}</span>}
              </div>
              <div className="field">
                <span>{t("workPriority")}</span>
                {editable ? <Select value={priority} onChange={(value) => setFields({ ...fields, priority: value as Task["priority"] })} ariaLabel={t("workPriority")} options={["P0", "P1", "P2"].map((value) => ({ value, label: value }))} /> :
                  <span className="work-read-field">{priority}</span>}
              </div>
              <div className="field work-field-wide">
                <span>{t("workProject")}</span>
                {canMove ? <Select value={projectId == null ? "" : String(projectId)} onChange={(value) => setFields({ ...fields, project_id: value ? Number(value) : null, milestone_id: null })} ariaLabel={t("workProject")} options={[
                  { value: "", label: t("workNoProject") },
                  ...projects.filter((project) => project.role !== "viewer" || project.id === projectId).map((project) => ({ value: String(project.id), label: b(project.name) })),
                ]} /> : <span className="work-read-field">{currentProject ? b(currentProject.name) : t("workNoProject")}</span>}
              </div>
              {projectMilestones.length > 0 && (
                <div className="field work-field-wide">
                  <span>{t("workMilestoneLabel")}</span>
                  {editable ? (
                    <Select
                      value={milestoneId == null ? "" : String(milestoneId)}
                      onChange={(value) => setFields({ ...fields, milestone_id: value ? Number(value) : null })}
                      ariaLabel={t("workMilestoneLabel")}
                      options={[
                        { value: "", label: t("workNoMilestone") },
                        ...projectMilestones.map((ms) => ({ value: String(ms.id), label: b(ms.title) })),
                      ]}
                    />
                  ) : (
                    <span className="work-read-field">
                      {projectMilestones.find((m) => m.id === milestoneId) ? b(projectMilestones.find((m) => m.id === milestoneId)!.title) : t("workNoMilestone")}
                    </span>
                  )}
                </div>
              )}
              <label className="field">{t("workDueDate")}
                <input type="date" value={dueDate} onChange={(event) => setFields({ ...fields, due_date: event.target.value })} readOnly={!editable} />
              </label>
              <label className="field">{t("workEstimate")}
                <input type="number" min={1} max={1440} value={estimate} onChange={(event) => setFields({ ...fields, estimate_min: event.target.value })} required readOnly={!editable} />
              </label>
            </fieldset>
            {editable && <div className="work-drawer-actions"><button className="btn primary sm" disabled={busy || !Object.keys(fields).length}>{t(pending === "fields" ? "workSaving" : "workSave")}</button></div>}
          </form>

          <section className="work-drawer-section">
            <div className="sec-hd work-section-heading">
              <h3><Clock size={16} strokeWidth={1.65} aria-hidden="true" /> {t("workActualFocus")}</h3>
              <span className="badge shield tnum">{current.actual_focus_min ?? 0} / {current.estimate_min || 30}m</span>
            </div>
            <div className="work-subtask-progress" role="progressbar" aria-label={t("workActualFocus")} aria-valuenow={Math.min(100, Math.round(((current.actual_focus_min ?? 0) / Math.max(1, current.estimate_min || 30)) * 100))} aria-valuemin={0} aria-valuemax={100}>
              <span style={{ width: `${Math.min(100, ((current.actual_focus_min ?? 0) / Math.max(1, current.estimate_min || 30)) * 100)}%` }} />
            </div>
            <div className="row-gap wrap">
              <button type="button" className="btn sm" disabled={busy} onClick={() => {
                void mutate("timebox", () => api("/api/schedule/timebox", "POST", { task_id: current.id, date: state.today, start: "", end: "" }), () => toast(t("slottedOk")));
              }}>
                <CalendarPlus size={14} strokeWidth={1.65} aria-hidden="true" /> {t("workTimeboxToday")}
              </button>
              <button type="button" className="btn primary sm" disabled={busy} onClick={() => setFocusOpen(true)}>
                <Play size={14} strokeWidth={1.65} aria-hidden="true" /> {t("startFocus")}
              </button>
            </div>
          </section>

          <section className="work-drawer-section">
            <div className="sec-hd work-section-heading">
              <h3>{t("workNotes")}</h3>
              {editable && <Seg value={notesMode} onChange={setNotesMode} label={t("workNotes")} options={[
                { id: "edit", label: t("workEdit") }, { id: "preview", label: t("workPreview") },
              ]} />}
            </div>
            {editable && notesMode === "edit" ? <textarea className="work-notes" aria-label={t("workNotes")} value={noteText} onChange={(event) => setNotes(event.target.value)} maxLength={16000} rows={5} disabled={busy} /> :
              <div className="work-note-preview"><MarkdownPreview text={noteText} empty={t("workEmptyNotes")} /></div>}
            {editable && <div className="work-drawer-actions"><button type="button" className="btn sm" disabled={busy || noteText === (current.notes_md ?? "")} onClick={() => { void saveNotes(); }}>{t(pending === "notes" ? "workSaving" : "workSaveNotes")}</button></div>}
          </section>

          <section className="work-drawer-section">
            <div className="sec-hd work-section-heading">
              <h3><ListChecks size={17} strokeWidth={1.65} /> {t("workSubtasks")}</h3>
              <span className="badge tnum">{completed}/{total}</span>
            </div>
            <div className="work-subtask-progress" role="progressbar" aria-label={t("workSubtaskProgress", { done: completed, total })} aria-valuenow={total ? Math.round(completed / total * 100) : 0} aria-valuemin={0} aria-valuemax={100}>
              <span style={{ width: `${total ? completed / total * 100 : 0}%` }} />
            </div>
            {total > 0 && <ul className="work-subtasks">
              {details.subtasks.map((item) => <li key={item.id} className="work-subtask">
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
                {editable && <button type="button" className="icon-btn work-delete-icon" aria-label={t("workDeleteSubtask", { title: item.title })} disabled={busy} onClick={() => {
                  void mutate("subtasks", () => api(`${path}/subtasks/${item.id}`, "DELETE"), () => updateDetails((value) => ({
                    ...value, subtasks: value.subtasks.filter((subtask) => subtask.id !== item.id),
                  })));
                }}><Trash2 size={15} strokeWidth={1.65} /></button>}
              </li>)}
            </ul>}
            {editable && <>
              <form className="form-row" onSubmit={(event) => { event.preventDefault(); addSubtask(); }}>
                <input name="subtask" aria-label={t("workAddSubtask")} placeholder={t("workAddSubtask")} value={subtaskText} onChange={(event) => setSubtaskText(event.target.value)} required maxLength={120} disabled={busy} />
                <button className="btn" disabled={busy || !subtaskText.trim()}><Plus size={15} strokeWidth={1.65} /> {t("add")}</button>
              </form>
              <div className="work-drawer-actions work-forge">
                <button type="button" className="btn" disabled={busy} onClick={() => {
                  void mutate("forge", () => api<{ subtasks: TaskSubtask[]; source: "live" | "local" }>(`${path}/ai-subtasks`, "POST"), (result) => updateDetails((value) => ({
                    ...value, subtasks: [...value.subtasks, ...result.subtasks],
                  })));
                }}>{pending === "forge" ? <LoaderCircle className="work-spin" size={16} strokeWidth={1.65} /> : <Sparkles size={16} strokeWidth={1.65} />} {t(pending === "forge" ? "workForgeWorking" : "workForge")}</button>
              </div>
            </>}
          </section>

          <section className="work-drawer-section">
            <div className="sec-hd work-section-heading"><h3><MessageSquare size={16} strokeWidth={1.65} /> {t("workComments")}</h3></div>
            {!details.comments.length ? <p className="muted">{t("workEmptyComments")}</p> : <ol className="work-comments">
              {details.comments.map((item) => {
                const author = item.author_name || t(item.author_type === "agent" ? "workCommentAgent" : "workCommentYou");
                const addedAt = new Date(item.created_at);
                return <li key={item.id}>
                  <div className="work-comment-heading">
                    <strong>{author}</strong><time dateTime={item.created_at}>{Number.isNaN(addedAt.getTime()) ? item.created_at : dateFormat.format(addedAt)}</time>
                    {editable && <button type="button" className="icon-btn work-delete-icon" aria-label={t("workDeleteComment", { author })} disabled={busy} onClick={() => {
                      void mutate("comments", () => api(`${path}/comments/${item.id}`, "DELETE"), () => updateDetails((value) => ({
                        ...value, comments: value.comments.filter((comment) => comment.id !== item.id),
                      })));
                    }}><Trash2 size={15} strokeWidth={1.65} /></button>}
                  </div>
                  <p>{item.body}</p>
                </li>;
              })}
            </ol>}
            {editable && <form className="work-comment-form" onSubmit={(event) => { event.preventDefault(); addComment(); }}>
              <textarea aria-label={t("workCommentInput")} placeholder={t("workCommentInput")} value={commentText} onChange={(event) => setCommentText(event.target.value)} rows={2} maxLength={4000} disabled={busy} required />
              <div className="work-drawer-actions"><button className="btn sm" disabled={busy || !commentText.trim()}>{t("workPostComment")}</button></div>
            </form>}
          </section>

          {editable && <footer className="work-drawer-section work-delete-footer">
            {confirmDelete ? <>
              <p>{t("workDeleteTaskHint")}</p>
              <div className="work-drawer-actions">
                <button type="button" className="btn sm" onClick={() => setConfirmDelete(false)} disabled={busy}>{t("cancel")}</button>
                <button
                  type="button"
                  className="btn sm work-delete-button"
                  disabled={busy}
                  onClick={() => {
                    void mutate("delete", () => api<{ ok: boolean; trash_id?: number }>(path, "DELETE"), (res) => {
                      const days = state.trash_summary?.retention_days ?? state.user.trash_retention_days ?? 30;
                      toast(t("trashMovedToast", { n: days }), { undoTrashId: res?.trash_id });
                      onClose();
                    });
                  }}
                >
                  {t("workConfirmDelete")}
                </button>
              </div>
            </> : <div className="work-drawer-actions">
              <button type="button" className="btn ghost sm work-delete-button" disabled={busy} onClick={() => setConfirmDelete(true)}><Trash2 size={15} strokeWidth={1.65} /> {t("workDeleteTask")}</button>
            </div>}
          </footer>}
        </>}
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
