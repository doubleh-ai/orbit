import { useState } from "react";
import { api } from "../api";
import { useApp } from "../ctx";
import { Empty, Seg, Select } from "../ui";
import { MascotAvatar, Monogram } from "./MascotAvatar";
import { CheckIcon, PlusIcon, ShieldIcon } from "./Icons";

export function LifeView() {
  const { state, t, b, run, toast } = useApp();
  const spaces = state.projects.filter((p) => p.domain === "life");
  const [pid, setPid] = useState<number | null>(null);
  const [tab, setTab] = useState<"routines" | "vault">("routines");
  const [vKind, setVKind] = useState<"document" | "subscription" | "routine">("document");
  const [vTitle, setVTitle] = useState("");
  const [vDate, setVDate] = useState(() => state.today);
  const [vNote, setVNote] = useState("");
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

  async function addVault() {
    if (!vTitle.trim() || !vDate) return;
    const ok = await run(() => api("/api/life/vault", "POST", {
      kind: vKind, title: vTitle.trim(), expiry_date: vDate, note: vNote.trim(), cadence_days: vKind === "document" ? 0 : 365,
    }));
    if (ok) {
      setVTitle("");
      setVNote("");
      toast(t("vaultAddBtn"));
    }
  }

  return (
    <div className="stack-lg">
      <div className="toolbar wrap">
        <Seg
          value={tab}
          label={t("navLife")}
          onChange={setTab}
          options={[
            { id: "routines", label: t("lifeTabRoutines") },
            { id: "vault", label: `${t("lifeTabVault")} (${state.life_vault.length})` },
          ]}
        />
        {spaces.length > 1 && tab === "routines" && (
          <div className="chips">
            {spaces.map((p) => <button type="button" key={p.id} className="chip pick" data-on={p.id === space.id} onClick={() => setPid(p.id)}>{b(p.name)}</button>)}
          </div>
        )}
      </div>

      {tab === "routines" ? (
        <>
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
        </>
      ) : (
        <div className="stack-lg">
          <div className="notice"><ShieldIcon size={15} /> {t("vaultCrossHint")}</div>
          <section className="card pad stack">
            <form className="vault-form" onSubmit={(e) => { e.preventDefault(); void addVault(); }}>
              <Select
                ariaLabel={t("lifeTabVault")}
                value={vKind}
                onChange={(v) => setVKind(v as "document" | "subscription" | "routine")}
                options={[
                  { value: "document", label: t("vaultKindDoc") },
                  { value: "subscription", label: t("vaultKindSub") },
                  { value: "routine", label: t("vaultKindRoutine") },
                ]}
              />
              <input value={vTitle} onChange={(e) => setVTitle(e.target.value)} placeholder={t("vaultAddTitlePh")} maxLength={100} />
              <input type="date" value={vDate} onChange={(e) => setVDate(e.target.value)} aria-label={t("end")} />
              <button className="btn primary">{t("vaultAddBtn")}</button>
            </form>
            <input value={vNote} onChange={(e) => setVNote(e.target.value)} placeholder={t("vaultNotePh")} maxLength={160} />
          </section>
          <section className="card list">
            {state.life_vault.map((v) => (
              <div key={v.id} className="list-row vault-row">
                <span className="badge">{v.kind === "document" ? t("vaultKindDoc") : v.kind === "subscription" ? t("vaultKindSub") : t("vaultKindRoutine")}</span>
                <div className="grow">
                  <strong>{b(v.title)}</strong>
                  {b(v.note) && <div className="small muted">{b(v.note)}</div>}
                </div>
                <span className="tnum small muted">{v.expiry_date}</span>
                <span className={`badge tnum ${v.status === "urgent" ? "pin" : v.status === "warn" ? "pin" : "shield"}`}>
                  {v.days_left >= 0 ? t("vaultDaysLeft", { n: v.days_left }) : t("vaultExpired")}
                </span>
                <button type="button" className="btn sm" onClick={() => void run(() => api(`/api/life/vault/${v.id}`, "PATCH", { renew_days: 365 }))}>
                  {t("vaultRenew1y")}
                </button>
              </div>
            ))}
          </section>
        </div>
      )}
    </div>
  );
}
