import { CabinSectionNav } from "./CabinSectionNav";
import { Archive, ArchiveRestore, Check, Moon, Pencil, Plus, Shield, Sparkles, Sunrise, Trash2 } from "lucide-react";
import { useEffect, useState, type FormEvent } from "react";
import { api } from "../api";
import { useAgentPage, useApp } from "../ctx";
import type { Habit, JournalEntry, VaultItem } from "../types";
import { Empty, Modal, Seg, Select } from "../ui";
import { useUiState } from "../uiCache";
import { MascotAvatar, Monogram } from "./MascotAvatar";
import { TrashButton } from "./TrashModal";
import "../styles/life.css";

const ICON_STROKE = 1.65;
const MOODS: JournalEntry["mood"][] = ["energized", "calm", "focused", "tired", "stressed"];

export function LifeView() {
  const { state, t } = useApp();
  const [tab, setTab] = useUiState<"routines" | "habits" | "vault">(state.user.id, "life.tab", "routines");
  useAgentPage({ tab });

  useEffect(() => {
    try {
      const f = sessionStorage.getItem("orbit.focus_life_tab");
      if (f) {
        sessionStorage.removeItem("orbit.focus_life_tab");
        if (f === "habits") setTab("habits");
        else if (f === "vault" || f === "journal") setTab("vault");
        else if (f === "routines") setTab("routines");
      }
    } catch { /* ignore */ }
  }, [setTab]);

  return (
    <div className="stack-lg life-view">
      <div className="toolbar">
        <CabinSectionNav><Seg
          value={tab}
          label={t("navLife")}
          onChange={setTab}
          options={[
            { id: "routines", label: t("lifeTabRoutines") },
            { id: "habits", label: t("lifeTabHabits") },
            { id: "vault", label: t("lifeTabVaultJournal") },
          ]}
        /></CabinSectionNav>
        <div className="grow" />
        <TrashButton cabin="life" compact />
      </div>
      <div role="tabpanel" aria-label={t("lifeTabRoutines")} hidden={tab !== "routines"}><Rhythm /></div>
      <div role="tabpanel" aria-label={t("lifeTabHabits")} hidden={tab !== "habits"}><HabitMatrix /></div>
      <div role="tabpanel" aria-label={t("lifeTabVaultJournal")} hidden={tab !== "vault"}>
        <div className="life-vault-journal">
          <Vault />
          <ReflectionJournal />
        </div>
      </div>
    </div>
  );
}

function Rhythm() {
  const { state, t, b, run, openRitual } = useApp();
  const spaces = state.projects.filter((p) => p.domain === "life");
  const [pid, setPid] = useUiState<number | null>(state.user.id, "life.pid", null);
  const space = spaces.find((p) => p.id === pid) ?? spaces[0];
  const canWrite = space?.role !== "viewer";
  const agents = Object.fromEntries(state.agents.map((a) => [a.slug, a]));
  const tasks = state.tasks.filter((x) => x.project_id === space?.id);
  const groups = [
    { id: "now", label: t("lifeNow"), items: tasks.filter((x) => x.status === "in_progress" || x.status === "review") },
    { id: "later", label: t("lifeLater"), items: tasks.filter((x) => x.status === "backlog") },
    { id: "done", label: t("lifeDone"), items: tasks.filter((x) => x.status === "done") },
  ];
  const toggle = (id: number, done: boolean) => run(() => api(`/api/tasks/${id}`, "PATCH", { status: done ? "done" : "backlog" }));

  async function add(form: HTMLFormElement) {
    const title = String(new FormData(form).get("title") ?? "").trim();
    if (!title || !space) return;
    const result = await run(() => api("/api/tasks", "POST", { project_id: space.id, title }));
    if (result !== undefined) form.reset();
  }

  return (
    <div className="stack-lg">
      <div className="toolbar">
        <button type="button" className="btn" onClick={() => openRitual("kickoff")}>
          <Sunrise size={15} strokeWidth={ICON_STROKE} aria-hidden="true" /> {t("morningKickoff")}
        </button>
        <button type="button" className="btn" onClick={() => openRitual("shutdown")}>
          <Moon size={15} strokeWidth={ICON_STROKE} aria-hidden="true" /> {t("eveningShutdown")}
        </button>
      </div>
      {space ? (
        <>
          {spaces.length > 1 && <div className="chips">
            {spaces.map((p) => <button type="button" key={p.id} className="chip pick" data-on={p.id === space.id} onClick={() => setPid(p.id)}>{b(p.name)}</button>)}
          </div>}
          <section className="card proj-card">
            <div className="proj-head">
              <div className="grow">
                <h2>{b(space.name)}</h2>
                <p className="muted">{b(space.description)}</p>
              </div>
            </div>
            {canWrite && <form className="proj-quick-add" onSubmit={(e) => { e.preventDefault(); void add(e.currentTarget); }}>
              <Plus size={15} strokeWidth={ICON_STROKE} aria-hidden="true" />
              <input name="title" className="plain" placeholder={t("lifePh")} maxLength={120} aria-label={t("lifePh")} />
              <button className="btn primary sm">{t("add")}</button>
            </form>}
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
                      <input type="checkbox" checked={k.status === "done"} disabled={!canWrite} onChange={(e) => void toggle(k.id, e.target.checked)} />
                      <span className="box"><Check size={14} strokeWidth={ICON_STROKE} aria-hidden="true" /></span>
                      <span className="grow" data-done={k.status === "done"}>{b(k.title)}</span>
                      {agent ? <MascotAvatar url={agent.avatar_url} name={agent.name} size={22} ring={false} /> : <Monogram name={k.assignee || "?"} size={22} />}
                    </label>
                  );
                })}
              </section>
            ))}
          </div>
        </>
      ) : <Empty>{t("noLife")}</Empty>}
    </div>
  );
}

function Vault() {
  const { state, t, b, locale, run, toast } = useApp();
  const [kind, setKind] = useState<"document" | "subscription" | "routine">("document");
  const [title, setTitle] = useState("");
  const [expiry, setExpiry] = useState(state.today);
  const [note, setNote] = useState("");
  const [amount, setAmount] = useState("");
  const [currency, setCurrency] = useState("CNY");
  const [billingCycle, setBillingCycle] = useState<"once" | "monthly" | "quarterly" | "yearly">("once");
  const [editing, setEditing] = useState<VaultItem | null>(null);
  const [deleting, setDeleting] = useState<VaultItem | null>(null);
  const [parseOpen, setParseOpen] = useState(false);
  const [parseText, setParseText] = useState("");
  const [parsing, setParsing] = useState(false);

  const monthlySubCny = state.life_vault.reduce((acc, v) => acc + (v.monthly_cny ?? 0), 0);
  const annualSubCny = monthlySubCny * 12;
  const urgentCount = state.life_vault.filter((v) => v.days_left <= 30).length;

  async function addVault() {
    if (!title.trim() || !expiry) return;
    const amt = Math.max(0, Number(amount) || 0);
    const cycle = kind === "subscription" && billingCycle === "once" ? "monthly" : billingCycle;
    const cadence = cycle === "monthly" ? 30 : cycle === "quarterly" ? 90 : cycle === "yearly" ? 365 : (kind === "document" ? 0 : 365);
    const result = await run(() => api("/api/life/vault", "POST", {
      kind, title: title.trim(), expiry_date: expiry, note: note.trim(), cadence_days: cadence,
      amount: amt, currency, billing_cycle: cycle,
    }));
    if (result !== undefined) {
      setTitle("");
      setNote("");
      setAmount("");
      toast(t("vaultAddBtn"));
    }
  }

  async function parseBill() {
    if (!parseText.trim() || parsing) return;
    setParsing(true);
    try {
      const res = await api<{ draft?: { title_zh: string; title_en: string; kind: "document" | "subscription" | "routine"; expiry_date: string; amount: number; currency: string; billing_cycle: "once" | "monthly" | "quarterly" | "yearly" } }>("/api/life/vault/parse", "POST", { text: parseText.trim() });
      if (res.draft) {
        setTitle(locale === "en" ? res.draft.title_en : res.draft.title_zh);
        setKind(res.draft.kind || "subscription");
        if (res.draft.expiry_date) setExpiry(res.draft.expiry_date);
        if (res.draft.amount > 0) setAmount(String(res.draft.amount));
        if (res.draft.currency) setCurrency(res.draft.currency);
        if (res.draft.billing_cycle) setBillingCycle(res.draft.billing_cycle);
        setParseOpen(false);
        setParseText("");
        toast(t("vaultParseFilled"));
      } else {
        toast(t("actionFailed"));
      }
    } catch {
      toast(t("actionFailed"));
    } finally {
      setParsing(false);
    }
  }

  const renewDaysFor = (v: VaultItem) => (v.billing_cycle === "monthly" ? 30 : v.billing_cycle === "quarterly" ? 90 : 365);
  const renewLabelFor = (v: VaultItem) => (v.billing_cycle === "monthly" ? t("vaultRenew1m") : v.billing_cycle === "quarterly" ? t("vaultRenew1q") : t("vaultRenew1y"));

  return (
    <section className="card pad stack life-vault">
      <div className="row-gap wrap">
        <h2 className="grow">{t("lifeTabVault")}</h2>
        <button type="button" className="btn sm" onClick={() => setParseOpen(true)}>
          <Sparkles size={14} strokeWidth={ICON_STROKE} aria-hidden="true" /> {t("vaultSmartParse")}
        </button>
      </div>
      <div className="card metric-strip metric-strip-3">
        <div className="metric-cell">
          <div className="metric-lbl"><span>{t("vaultSubMonthly")}</span></div>
          <div className="metric-val tnum">¥{monthlySubCny.toFixed(0)}</div>
        </div>
        <div className="metric-cell">
          <div className="metric-lbl"><span>{t("vaultSubAnnual")}</span></div>
          <div className="metric-val tnum">¥{annualSubCny.toFixed(0)}</div>
        </div>
        <div className="metric-cell">
          <div className="metric-lbl"><span>{t("vaultExpiring30")}</span></div>
          <div className="metric-val tnum">{urgentCount}</div>
        </div>
      </div>
      <div className="notice life-vault-notice"><Shield size={15} strokeWidth={ICON_STROKE} aria-hidden="true" /> {t("vaultCrossHint")}</div>
      <form className="stack" onSubmit={(e) => { e.preventDefault(); void addVault(); }}>
        <input value={title} onChange={(e) => setTitle(e.target.value)} placeholder={t("vaultAddTitlePh")} aria-label={t("vaultAddTitlePh")} maxLength={100} required />
        <div className="life-fields">
          <Select
            ariaLabel={t("lifeTabVault")}
            value={kind}
            onChange={(v) => {
              const nk = v as typeof kind;
              setKind(nk);
              if (nk === "subscription" && billingCycle === "once") setBillingCycle("monthly");
            }}
            options={[
              { value: "document", label: t("vaultKindDoc") },
              { value: "subscription", label: t("vaultKindSub") },
              { value: "routine", label: t("vaultKindRoutine") },
            ]}
          />
          <input type="date" value={expiry} onChange={(e) => setExpiry(e.target.value)} aria-label={t("end")} required />
        </div>
        <div className="life-fields">
          <input type="number" step="0.01" min="0" value={amount} onChange={(e) => setAmount(e.target.value)} placeholder={t("vaultAmountPh")} aria-label={t("vaultAmountPh")} />
          <Select
            ariaLabel={t("vaultCycleLabel")}
            value={billingCycle}
            onChange={(v) => setBillingCycle(v as typeof billingCycle)}
            options={[
              { value: "once", label: t("vaultCycle_once") },
              { value: "monthly", label: t("vaultCycle_monthly") },
              { value: "quarterly", label: t("vaultCycle_quarterly") },
              { value: "yearly", label: t("vaultCycle_yearly") },
            ]}
          />
        </div>
        <input value={note} onChange={(e) => setNote(e.target.value)} placeholder={t("vaultNotePh")} aria-label={t("vaultNotePh")} maxLength={160} />
        <div className="toolbar"><button className="btn primary">{t("vaultAddBtn")}</button></div>
      </form>
      {state.life_vault.length === 0 ? <Empty>{t("lifeVaultEmpty")}</Empty> : (
        <div className="life-list stack">
          {state.life_vault.map((v) => (
            <article key={v.id} data-vault-id={v.id} className="life-entry stack">
              <div className="life-entry-head">
                <div className="toolbar">
                  <span className="badge">{v.kind === "document" ? t("vaultKindDoc") : v.kind === "subscription" ? t("vaultKindSub") : t("vaultKindRoutine")}</span>
                  <span className={`badge tnum ${v.status === "ok" ? "shield" : "pin"}`}>
                    {v.days_left >= 0 ? t("vaultDaysLeft", { n: v.days_left }) : t("vaultExpired")}
                  </span>
                  {(v.amount ?? 0) > 0 && (
                    <span className="badge tnum">
                      {v.currency || "CNY"} {v.amount} / {t(`vaultCycle_${v.billing_cycle || "once"}`)}
                    </span>
                  )}
                </div>
                <div className="toolbar">
                  <button type="button" className="icon-btn" title={t("vaultEdit")} aria-label={t("vaultEdit")} onClick={() => setEditing(v)}>
                    <Pencil size={15} strokeWidth={ICON_STROKE} aria-hidden="true" />
                  </button>
                  <button type="button" className="icon-btn life-delete" title={t("vaultDelete")} aria-label={t("vaultDelete")} onClick={() => setDeleting(v)}>
                    <Trash2 size={15} strokeWidth={ICON_STROKE} aria-hidden="true" />
                  </button>
                </div>
              </div>
              <h3>{b(v.title)}</h3>
              {b(v.note) && <p className="small muted">{b(v.note)}</p>}
              <div className="life-entry-footer toolbar">
                <time dateTime={v.expiry_date} className="tnum small muted">{v.expiry_date}</time>
                <button type="button" className="btn sm" onClick={() => void run(() => api(`/api/life/vault/${v.id}`, "PATCH", { renew_days: renewDaysFor(v) }))}>
                  {renewLabelFor(v)}
                </button>
              </div>
            </article>
          ))}
        </div>
      )}
      {editing && <VaultEditModal item={editing} onClose={() => setEditing(null)} />}
      {deleting && (
        <DeleteLifeRecord
          title={t("vaultDelete")}
          hint={t("vaultDeleteHint", { title: b(deleting.title) })}
          onClose={() => setDeleting(null)}
          onDelete={async () => await run(() => api(`/api/life/vault/${deleting.id}`, "DELETE")) !== undefined}
        />
      )}
      {parseOpen && (
        <Modal title={t("vaultSmartParse")} closeLabel={t("close")} onClose={() => setParseOpen(false)}>
          <div className="stack">
            <p className="muted small">{t("vaultSmartParseHint")}</p>
            <textarea className="area" rows={4} value={parseText} onChange={(e) => setParseText(e.target.value)} placeholder={t("vaultSmartParsePh")} />
            <div className="row-gap end">
              <button type="button" className="btn" onClick={() => setParseOpen(false)}>{t("cancel")}</button>
              <button type="button" className="btn primary" disabled={parsing || !parseText.trim()} onClick={() => void parseBill()}>
                {parsing ? t("parsing") : t("vaultParseRun")}
              </button>
            </div>
          </div>
        </Modal>
      )}
    </section>
  );
}

function VaultEditModal({ item, onClose }: { item: VaultItem; onClose: () => void }) {
  const { t, b, run, toast } = useApp();
  const [title, setTitle] = useState(b(item.title));
  const [kind, setKind] = useState<VaultItem["kind"]>(item.kind);
  const [expiry, setExpiry] = useState(item.expiry_date);
  const [amount, setAmount] = useState(item.amount ? String(item.amount) : "");
  const [currency, setCurrency] = useState(item.currency || "CNY");
  const [cycle, setCycle] = useState<"once" | "monthly" | "quarterly" | "yearly">(item.billing_cycle || "once");
  const [note, setNote] = useState(b(item.note));

  async function save(e: FormEvent) {
    e.preventDefault();
    const ok = await run(() => api(`/api/life/vault/${item.id}`, "PATCH", {
      title: title.trim(), kind, expiry_date: expiry, note: note.trim(),
      amount: Math.max(0, Number(amount) || 0), currency, billing_cycle: cycle,
    }));
    if (ok) { toast(t("workSave")); onClose(); }
  }

  return (
    <Modal title={t("vaultEdit")} closeLabel={t("close")} onClose={onClose}>
      <form className="stack" onSubmit={(e) => void save(e)}>
        <input value={title} onChange={(e) => setTitle(e.target.value)} maxLength={100} required />
        <div className="life-fields">
          <Select ariaLabel={t("lifeTabVault")} value={kind} onChange={(v) => setKind(v as VaultItem["kind"])} options={[
            { value: "document", label: t("vaultKindDoc") },
            { value: "subscription", label: t("vaultKindSub") },
            { value: "routine", label: t("vaultKindRoutine") },
          ]} />
          <input type="date" value={expiry} onChange={(e) => setExpiry(e.target.value)} required />
        </div>
        <div className="life-fields">
          <input type="number" step="0.01" min="0" value={amount} onChange={(e) => setAmount(e.target.value)} placeholder={t("vaultAmountPh")} />
          <Select ariaLabel={t("vaultCycleLabel")} value={cycle} onChange={(v) => setCycle(v as typeof cycle)} options={[
            { value: "once", label: t("vaultCycle_once") },
            { value: "monthly", label: t("vaultCycle_monthly") },
            { value: "quarterly", label: t("vaultCycle_quarterly") },
            { value: "yearly", label: t("vaultCycle_yearly") },
          ]} />
        </div>
        <Select ariaLabel="Currency" value={currency} onChange={setCurrency} options={["CNY", "USD", "JPY", "EUR", "GBP", "HKD"].map((c) => ({ value: c, label: c }))} />
        <input value={note} onChange={(e) => setNote(e.target.value)} placeholder={t("vaultNotePh")} maxLength={160} />
        <div className="row-gap end">
          <button type="button" className="btn" onClick={onClose}>{t("cancel")}</button>
          <button className="btn primary">{t("workSave")}</button>
        </div>
      </form>
    </Modal>
  );
}

function HabitMatrix() {
  const { state, locale, t, run } = useApp();
  const [title, setTitle] = useState("");
  const [cadence, setCadence] = useState<Habit["cadence"]>("daily");
  const [target, setTarget] = useState("7");
  const [busy, setBusy] = useState(false);
  const [deleting, setDeleting] = useState<Habit | null>(null);
  const habits = state.habits ?? [];
  const active = habits.filter((habit) => habit.active);
  const archived = habits.filter((habit) => !habit.active);
  const weekday = new Intl.DateTimeFormat(locale, { weekday: "short", timeZone: "UTC" });
  const days = Array.from({ length: 14 }, (_, index) => {
    const day = new Date(`${state.today}T00:00:00Z`);
    day.setUTCDate(day.getUTCDate() + index - 13);
    return {
      date: day.toISOString().slice(0, 10),
      number: day.getUTCDate(),
      weekday: weekday.format(day),
      weekend: day.getUTCDay() === 0 || day.getUTCDay() === 6,
    };
  });
  const weeks = [days.slice(0, 7), days.slice(7)];

  async function mutate(action: () => Promise<unknown>) {
    if (busy) return false;
    setBusy(true);
    try {
      return await run(action) !== undefined;
    } finally {
      setBusy(false);
    }
  }

  async function addHabit(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    if (!title.trim()) return;
    const added = await mutate(() => api("/api/habits", "POST", {
      title: title.trim(), cadence, target_per_week: Number(target),
    }));
    if (added) setTitle("");
  }

  function setActive(habit: Habit, active: boolean) {
    return mutate(() => api(`/api/habits/${habit.id}`, "PATCH", { active }));
  }

  return (
    <section className="card pad stack life-habit-matrix">
      <h2>{t("lifeHabitMatrix")}</h2>
      <form onSubmit={(e) => void addHabit(e)}>
        <fieldset className="life-habit-form" disabled={busy}>
          <label className="field life-habit-name">
            <span>{t("lifeHabitName")}</span>
            <input value={title} onChange={(e) => setTitle(e.target.value)} maxLength={120} required />
          </label>
          <div className="field">
            <span>{t("lifeHabitCadence")}</span>
            <Select
              ariaLabel={t("lifeHabitCadence")}
              value={cadence}
              options={[
                { value: "daily", label: t("lifeHabitDaily") },
                { value: "weekdays", label: t("lifeHabitWeekdays") },
              ]}
              onChange={(value) => {
                const next = value as Habit["cadence"];
                setCadence(next);
                setTarget(next === "weekdays" ? "5" : "7");
              }}
            />
          </div>
          <label className="field">
            <span>{t("lifeHabitTarget")}</span>
            <input type="number" value={target} onChange={(e) => setTarget(e.target.value)} min={1} max={cadence === "weekdays" ? 5 : 7} required />
          </label>
          <button className="btn primary life-habit-add">{t("lifeHabitAdd")}</button>
        </fieldset>
      </form>
      {!active.length && <Empty>{t("lifeHabitEmpty")}</Empty>}
      {active.map((habit) => {
        const checkedDates = new Set(habit.logs.filter((log) => log.done).map((log) => log.log_date));
        const canCheck = (day: typeof days[number]) => habit.cadence === "daily" || !day.weekend;
        const done = weeks[1].filter((day) => canCheck(day) && checkedDates.has(day.date)).length;
        const rate = Math.min(100, Math.round(done / habit.target_per_week * 100));
        return (
          <article className="life-entry stack" key={habit.id}>
            <header className="life-entry-head">
              <h3>{habit.title}</h3>
              <div className="toolbar">
                <button type="button" className="icon-btn" title={t("lifeHabitArchive")} aria-label={t("lifeHabitArchive")} disabled={busy} onClick={() => void setActive(habit, false)}>
                  <Archive size={16} strokeWidth={ICON_STROKE} aria-hidden="true" />
                </button>
                <button type="button" className="icon-btn life-delete" title={t("lifeHabitDelete")} aria-label={t("lifeHabitDelete")} disabled={busy} onClick={() => setDeleting(habit)}>
                  <Trash2 size={16} strokeWidth={ICON_STROKE} aria-hidden="true" />
                </button>
              </div>
            </header>
            <div className="toolbar life-habit-stats">
              <span className="badge shield tnum">{t("lifeHabitStreak", { n: habit.current_streak })}</span>
              <span className="small muted tnum">{t("lifeHabitWeekRate", { done, target: habit.target_per_week, rate })}</span>
            </div>
            <div className="life-habit-weeks">
              {weeks.map((week) => (
                <div className="life-habit-week" key={week[0].date}>
                  {week.map((day) => {
                    const label = t("lifeHabitCell", { title: habit.title, date: day.date });
                    const checked = checkedDates.has(day.date);
                    return (
                      <button
                        type="button" className="life-habit-day" key={day.date}
                        aria-label={label} title={label} aria-pressed={checked}
                        aria-current={day.date === state.today ? "date" : undefined}
                        data-off={!canCheck(day)} disabled={busy || !canCheck(day)}
                        onClick={() => void mutate(() => api(`/api/habits/${habit.id}/toggle`, "POST", { log_date: day.date }))}
                      >
                        <span className="life-habit-weekday">{day.weekday}</span>
                        <span className="tnum">{day.number}</span>
                        {checked ? <Check size={12} strokeWidth={ICON_STROKE} aria-hidden="true" /> : <span className="life-habit-dot" aria-hidden="true" />}
                      </button>
                    );
                  })}
                </div>
              ))}
            </div>
          </article>
        );
      })}
      {!!archived.length && (
        <details className="life-habit-archived">
          <summary>{t("lifeHabitArchived")} ({archived.length})</summary>
          {archived.map((habit) => (
            <article className="life-entry life-entry-head" key={habit.id}>
              <h3>{habit.title}</h3>
              <div className="toolbar">
                <button type="button" className="icon-btn" title={t("lifeHabitRestore")} aria-label={t("lifeHabitRestore")} disabled={busy} onClick={() => void setActive(habit, true)}>
                  <ArchiveRestore size={16} strokeWidth={ICON_STROKE} aria-hidden="true" />
                </button>
                <button type="button" className="icon-btn life-delete" title={t("lifeHabitDelete")} aria-label={t("lifeHabitDelete")} disabled={busy} onClick={() => setDeleting(habit)}>
                  <Trash2 size={16} strokeWidth={ICON_STROKE} aria-hidden="true" />
                </button>
              </div>
            </article>
          ))}
        </details>
      )}
      {deleting && (
        <DeleteLifeRecord
          title={t("lifeHabitDelete")} hint={t("lifeHabitDeleteHint", { title: deleting.title })}
          onClose={() => setDeleting(null)} onDelete={() => mutate(() => api(`/api/habits/${deleting.id}`, "DELETE"))}
        />
      )}
    </section>
  );
}

function DeleteLifeRecord({ title, hint, onClose, onDelete }: {
  title: string; hint: string; onClose: () => void; onDelete: () => Promise<boolean>;
}) {
  const { t } = useApp();
  const [deleting, setDeleting] = useState(false);

  async function confirm() {
    setDeleting(true);
    if (await onDelete()) onClose();
    else setDeleting(false);
  }

  return (
    <Modal title={title} closeLabel={t("close")} onClose={() => { if (!deleting) onClose(); }}>
      <p className="muted life-delete-hint">{hint}</p>
      <div className="row-gap end wrap">
        <button type="button" className="btn" disabled={deleting} onClick={onClose}>{t("cancel")}</button>
        <button type="button" className="btn primary" disabled={deleting} onClick={() => void confirm()}>{t("workConfirmDelete")}</button>
      </div>
    </Modal>
  );
}

function ReflectionJournal() {
  const { state, t, run } = useApp();
  const [editing, setEditing] = useState<JournalEntry | null>(null);
  const [deleting, setDeleting] = useState<JournalEntry | null>(null);
  const entries = state.journal_entries ?? [];

  return (
    <section className="card pad stack life-journal">
      <h2>{t("lifeJournal")}</h2>
      <JournalForm />
      {entries.length === 0 ? <Empty>{t("lifeJournalEmpty")}</Empty> : (
        <div className="life-list stack">
          {entries.map((entry) => (
            <article className="life-entry stack" key={entry.id}>
              <header className="life-entry-head">
                <div className="toolbar">
                  <time className="tnum small muted" dateTime={entry.entry_date}>{entry.entry_date}</time>
                  <span className={`badge ${entry.mood === "stressed" || entry.mood === "tired" ? "pin" : "shield"}`}>{t(`lifeMood_${entry.mood}`)}</span>
                  {entry.source === "shutdown" && <span className="badge">{t("lifeJournalShutdown")}</span>}
                </div>
                <div className="toolbar">
                  <button type="button" className="icon-btn" title={t("lifeJournalEdit")} aria-label={t("lifeJournalEdit")} onClick={() => setEditing(entry)}>
                    <Pencil size={16} strokeWidth={ICON_STROKE} aria-hidden="true" />
                  </button>
                  <button type="button" className="icon-btn life-delete" title={t("lifeJournalDelete")} aria-label={t("lifeJournalDelete")} onClick={() => setDeleting(entry)}>
                    <Trash2 size={16} strokeWidth={ICON_STROKE} aria-hidden="true" />
                  </button>
                </div>
              </header>
              {entry.title && <h3>{entry.title}</h3>}
              <p className="life-journal-body">{entry.body}</p>
            </article>
          ))}
        </div>
      )}
      {editing && (
        <Modal title={t("lifeJournalEdit")} closeLabel={t("close")} onClose={() => setEditing(null)}>
          <JournalForm entry={editing} onClose={() => setEditing(null)} />
        </Modal>
      )}
      {deleting && (
        <DeleteLifeRecord
          title={t("lifeJournalDelete")} hint={t("lifeJournalDeleteHint")}
          onClose={() => setDeleting(null)}
          onDelete={async () => await run(() => api(`/api/journal/${deleting.id}`, "DELETE")) !== undefined}
        />
      )}
    </section>
  );
}

function JournalForm({ entry, onClose }: { entry?: JournalEntry; onClose?: () => void }) {
  const { state, t, run } = useApp();
  const [title, setTitle] = useState(entry?.title ?? "");
  const [body, setBody] = useState(entry?.body ?? "");
  const [mood, setMood] = useState<JournalEntry["mood"]>(entry?.mood ?? "calm");
  const [date, setDate] = useState(entry?.entry_date ?? "");
  const [saving, setSaving] = useState(false);

  async function submit(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    if (!body.trim() || saving) return;
    setSaving(true);
    const result = await run(() => api(entry ? `/api/journal/${entry.id}` : "/api/journal", entry ? "PATCH" : "POST", {
      entry_date: date || state.today, mood, title: title.trim(), body: body.trim(),
    }));
    setSaving(false);
    if (result === undefined) return;
    if (onClose) onClose();
    else {
      setDate("");
      setMood("calm");
      setTitle("");
      setBody("");
    }
  }

  return (
    <form onSubmit={(e) => void submit(e)}>
      <fieldset className="stack life-fieldset" disabled={saving}>
        <input value={title} onChange={(e) => setTitle(e.target.value)} placeholder={t("lifeJournalTitle")} aria-label={t("lifeJournalTitle")} maxLength={120} />
        <textarea className="area" rows={3} value={body} onChange={(e) => setBody(e.target.value)} placeholder={t("lifeJournalBody")} aria-label={t("lifeJournalBody")} maxLength={4000} required />
        <div className="life-fields">
          <label className="field">
            <span>{t("lifeJournalDate")}</span>
            <input type="date" value={date || state.today} onChange={(e) => setDate(e.target.value)} required />
          </label>
          <div className="field">
            <span>{t("lifeJournalMood")}</span>
            <Select ariaLabel={t("lifeJournalMood")} value={mood} onChange={(value) => setMood(value as JournalEntry["mood"])} options={MOODS.map((value) => ({ value, label: t(`lifeMood_${value}`) }))} />
          </div>
        </div>
        <div className="toolbar">
          <button className="btn primary">{entry ? t("workSave") : t("lifeJournalAdd")}</button>
          {onClose && <button type="button" className="btn" onClick={onClose}>{t("cancel")}</button>}
        </div>
      </fieldset>
    </form>
  );
}
