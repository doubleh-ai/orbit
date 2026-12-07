import { useState } from "react";
import { api, ApiError } from "../api";
import { useApp } from "../ctx";
import { shortDate } from "../time";
import type { Task } from "../types";
import { Empty, Modal, Select, TzDot } from "../ui";
import { MascotAvatar, Monogram } from "./MascotAvatar";
import { ArrowRightIcon, FlagIcon, LockIcon, PaperclipIcon, PlusIcon, UsersIcon } from "./Icons";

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
  const [pid, setPid] = useState<number | null>(null);
  const [invite, setInvite] = useState(false);
  const [drag, setDrag] = useState<number | null>(null);
  const [over, setOver] = useState<string | null>(null);
  const project = projects.find((p) => p.id === pid) ?? projects[0];
  const agents = Object.fromEntries(state.agents.map((a) => [a.slug, a]));
  if (!project) return <Empty>{t("noProjects")}</Empty>;
  const tasks = state.tasks.filter((x) => x.project_id === project.id);
  const canWrite = project.role !== "viewer";
  const move = (id: number, status: Task["status"]) => run(() => api(`/api/tasks/${id}`, "PATCH", { status }));

  async function addTask(form: HTMLFormElement) {
    const title = String(new FormData(form).get("title") ?? "").trim();
    if (!title) return;
    await run(() => api("/api/tasks", "POST", { project_id: project.id, title }));
    form.reset();
  }
  async function sendInvite(form: HTMLFormElement) {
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
    <div className="stack-lg">
      <section className="toolbar wrap">
        <div className="chips" role="tablist" aria-label={t("navWork")}>
          {projects.map((p) => (
            <button type="button" key={p.id} role="tab" aria-selected={p.id === project.id} className="chip pick" data-on={p.id === project.id} onClick={() => setPid(p.id)}>
              {p.visibility === "private" ? <LockIcon size={14} /> : <UsersIcon size={14} />} {b(p.name)}
            </button>
          ))}
        </div>
      </section>

      <section className="card proj-card">
        <div className="proj-head">
          <div className="grow">
            <h2>{b(project.name)}</h2>
            <p className="muted">{b(project.description)}</p>
            <div className="row-gap wrap">
              {project.cycle && <span className="badge">{t("cycle")} {project.cycle}</span>}
              <span className="badge">{project.visibility === "private" ? t("private") : t("sharedLive")}</span>
              <span className="badge">{t("projectTz")} {project.timezone}</span>
            </div>
          </div>
          <div className="members">
            {project.members.map((m) => (
              <span key={m.username} className="member" title={`${m.display_name} · ${m.timezone.tz}`}>
                <Monogram name={m.display_name} size={28} />
                <span className="member-meta">
                  <strong>{m.display_name}</strong>
                  <small className="tnum"><TzDot state={m.timezone.state} /> {m.timezone.city} {m.timezone.local_time}</small>
                </span>
                <em>{t(`role_${m.role}`)}</em>
              </span>
            ))}
            {project.role === "owner" && <button type="button" className="btn sm" onClick={() => setInvite(true)}><PlusIcon size={14} /> {t("invite")}</button>}
          </div>
        </div>
        {canWrite && (
          <form className="proj-quick-add" onSubmit={(e) => { e.preventDefault(); void addTask(e.currentTarget); }}>
            <PlusIcon size={15} />
            <input name="title" className="plain" placeholder={t("taskPh")} maxLength={120} aria-label={t("newTask")} />
            <button className="btn primary sm">{t("newTask")}</button>
          </form>
        )}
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
              onDragOver={(e) => { if (canWrite) { e.preventDefault(); setOver(col.id); } }}
              onDragLeave={() => setOver(null)}
              onDrop={(e) => { e.preventDefault(); setOver(null); if (drag !== null && canWrite) void move(drag, col.id); setDrag(null); }}
            >
              <header>
                <span className="col-title"><i className="col-dot" data-col={col.id} /><strong>{t(col.key)}</strong></span>
                <span className="col-cnt tnum">{items.length}</span>
              </header>
              {items.map((k) => {
                const agent = agents[k.assignee];
                return (
                  <article key={k.id} className="task" draggable={canWrite} onDragStart={() => setDrag(k.id)} onDragEnd={() => { setDrag(null); setOver(null); }}>
                    <div className="task-top">
                      <span className="badge tnum" data-prio={k.priority}>{k.priority}</span>
                      {k.is_milestone && <span className="badge pin"><FlagIcon size={11} /></span>}
                      {k.due_date && <span className="task-due tnum">{shortDate(k.due_date, locale)}</span>}
                    </div>
                    <div className="task-t">{b(k.title)}</div>
                    {k.artifact && <div className="row-gap wrap"><span className="badge"><PaperclipIcon size={12} /> {b(k.artifact)}</span></div>}
                    <div className="task-foot">
                      <span className="who" data-agent={k.assignee_kind !== "human"}>
                        {agent ? <MascotAvatar url={agent.avatar_url} name={agent.name} size={18} ring={false} /> : <Monogram name={k.assignee || "?"} size={18} />}
                        <span>{agent ? agent.name : k.assignee}</span>
                        <small className="muted tnum">· {t("appetite")} {k.appetite_blocks}</small>
                      </span>
                      {canWrite && NEXT[k.status] && (
                        <button type="button" className="link" onClick={() => move(k.id, NEXT[k.status])}>{t("advance")} <ArrowRightIcon size={13} /></button>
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

      {invite && (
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
