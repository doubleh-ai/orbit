import { useState } from "react";
import { api } from "../api";
import { useApp } from "../ctx";
import { Empty } from "../ui";
import { MascotAvatar, Monogram } from "./MascotAvatar";
import { CheckIcon, PlusIcon } from "./Icons";

export function LifeView() {
  const { state, t, b, run } = useApp();
  const spaces = state.projects.filter((p) => p.domain === "life");
  const [pid, setPid] = useState<number | null>(null);
  const space = spaces.find((p) => p.id === pid) ?? spaces[0];
  if (!space) return <Empty>{t("noLife")}</Empty>;
  const agents = Object.fromEntries(state.agents.map((a) => [a.slug, a]));
  const tasks = state.tasks.filter((x) => x.project_id === space.id);
  const groups = [
    { id: "now", label: t("lifeNow"), items: tasks.filter((x) => x.status === "in_progress" || x.status === "review") },
    { id: "later", label: t("lifeLater"), items: tasks.filter((x) => x.status === "backlog") },
    { id: "done", label: t("lifeDone"), items: tasks.filter((x) => x.status === "done") },
  ];
  const toggle = (id: number, done: boolean) => run(() => api(`/api/tasks/${id}`, "PATCH", { status: done ? "done" : "backlog" }));

  async function add(form: HTMLFormElement) {
    const title = String(new FormData(form).get("title") ?? "").trim();
    if (!title) return;
    await run(() => api("/api/tasks", "POST", { project_id: space.id, title }));
    form.reset();
  }

  return (
    <div className="stack-lg">
      {spaces.length > 1 && (
        <section className="toolbar wrap">
          <div className="chips">
            {spaces.map((p) => <button type="button" key={p.id} className="chip pick" data-on={p.id === space.id} onClick={() => setPid(p.id)}>{b(p.name)}</button>)}
          </div>
        </section>
      )}
      <section className="card proj-card">
        <div className="proj-head">
          <div className="grow">
            <h2>{b(space.name)}</h2>
            <p className="muted">{b(space.description)}</p>
          </div>
        </div>
        <form className="proj-quick-add" onSubmit={(e) => { e.preventDefault(); void add(e.currentTarget); }}>
          <PlusIcon size={15} />
          <input name="title" className="plain" placeholder={t("lifePh")} maxLength={120} aria-label={t("lifePh")} />
          <button className="btn primary sm">{t("add")}</button>
        </form>
      </section>
      <div className="grid-3">
        {groups.map((g) => (
          <section key={g.id} className="card list life-col">
            <header className="list-hd">
              <span className="col-title"><i className="col-dot" data-col={g.id} /><strong>{g.label}</strong></span>
              <span className="col-cnt tnum">{g.items.length}</span>
            </header>
            {g.items.length === 0 && <div className="col-empty">{t("lifeEmpty")}</div>}
            {g.items.map((k) => {
              const agent = agents[k.assignee];
              return (
                <label key={k.id} className="list-row check">
                  <input type="checkbox" checked={k.status === "done"} onChange={(e) => toggle(k.id, e.target.checked)} />
                  <span className="box"><CheckIcon size={14} /></span>
                  <span className="grow" data-done={k.status === "done"}>{b(k.title)}</span>
                  {agent ? <MascotAvatar url={agent.avatar_url} name={agent.name} size={22} ring={false} /> : <Monogram name={k.assignee || "?"} size={22} />}
                </label>
              );
            })}
          </section>
        ))}
      </div>
    </div>
  );
}
