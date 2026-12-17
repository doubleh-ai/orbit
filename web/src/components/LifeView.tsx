import { type BillingCycle, type ParsedVault, VAULT_CURRENCIES, VAULT_CYCLES, cycleDays, useVaultReview } from "./VaultReview";
import { LifeReview } from "./LifeReview";
import { assistantOf } from "../assistant";
import { QuickTaskForm } from "./QuickTaskForm";
import { CabinSectionNav } from "./CabinSectionNav";
import { Archive, ArchiveRestore, Check, Moon, Pencil, Shield, Sparkles, Sunrise, Trash2 } from "lucide-react";
import { useEffect, useLayoutEffect, useRef, useState, type FormEvent } from "react";
import { api, ApiError } from "../api";
import { MissingScope } from "./MissingScope";
import { useAgentPage, useApp, useRecordTarget } from "../ctx";
import type { Habit, JournalEntry, VaultItem } from "../types";
import { Empty, Modal, Seg, Select } from "../ui";
import { useUiState } from "../uiCache";
import { MascotAvatar, Monogram } from "./MascotAvatar";
import "../styles/life.css";

const ICON_STROKE = 1.65;
const MOODS: JournalEntry["mood"][] = ["energized", "calm", "focused", "tired", "stressed"];

export function LifeView() {
  const { state, t } = useApp();
  const [tab, setTab] = useUiState<"routines" | "habits" | "vault">(state.user.id, "life.tab", "routines");
  const [pid, setPid] = useUiState<number | null>(state.user.id, "life.pid", null);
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

  useRecordTarget("life", target => {
    if (target.kind === "project" || target.kind === "routine") {
      setPid(target.kind === "routine" ? target.projectId : target.id);
      setTab("routines");
    } else setTab(target.kind === "habit" ? "habits" : "vault");
    return `.life-view [data-${target.kind}-id="${CSS.escape(String(target.id))}"]`;
  });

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
      </div>
      <div role="tabpanel" aria-label={t("lifeTabRoutines")} hidden={tab !== "routines"}><Rhythm pid={pid} setPid={setPid} /></div>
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

// Keep edits private to the current session and ask the server to compare
// the exact snapshot the user reviewed, even before a refresh reaches us.
function reviewed(record: { version?: string }) {
  return { "If-Match": `"${record.version ?? "refresh"}"` };
}

function useLifeRun(inlineReview = false) {
  const { run, toast, t } = useApp();
  return <T,>(task: () => Promise<T>) => run(async () => {
    try { return await task(); }
    catch (error) {
      if (!(error instanceof ApiError) || ![404, 412].includes(error.status)) throw error;
      if (!inlineReview) toast(t("lifeRecordChanged"), { dismissOnAction: true });
      // Returning normally refreshes the snapshot. Undefined keeps the draft open.
      return undefined;
    }
  });
}

function Rhythm({ pid, setPid }: { pid: number | null; setPid: (id: number) => void }) {
  const { state, t, b, run, openRitual, toast } = useApp();
  const spaces = state.projects.filter((p) => p.domain === "life");
  const space = pid === null ? spaces[0] : spaces.find(p => p.id === pid);
  useLayoutEffect(() => {
    if (pid === null && space) setPid(space.id);
  }, [pid, setPid, space]);
  const [pending, setPending] = useState<number[]>([]);
  const canWrite = space?.role !== "viewer";
  const tasks = state.tasks.filter((x) => x.project_id === space?.id);
  const groups = [
    { id: "now", label: t("lifeNow"), items: tasks.filter((x) => x.status === "in_progress" || x.status === "review") },
    { id: "later", label: t("lifeLater"), items: tasks.filter((x) => x.status === "backlog") },
    { id: "done", label: t("lifeDone"), items: tasks.filter((x) => x.status === "done") },
  ];
  async function toggle(id: number, done: boolean) {
    if (!space || !canWrite || pending.includes(id)) return;
    setPending(current => [...current, id]);
    await run(async () => {
      try {
        return await api(`/api/tasks/${id}`, "PATCH", { status: done ? "done" : "backlog", expected_project_id: space.id });
      } catch (error) {
        if (!(error instanceof ApiError) || ![403, 404, 409].includes(error.status) || error.message === "session changed") throw error;
        toast(t(error.status === 403 ? "readOnly" : "lifeScopeChange"), { dismissOnAction: true });
      }
    });
    setPending(current => current.filter(item => item !== id));
  }
  const picker = <div className="chips">
    {spaces.map(p => <button type="button" key={p.id} className="chip pick" data-on={p.id === space?.id}
      aria-pressed={p.id === space?.id} onClick={() => setPid(p.id)} title={b(p.name)}><span>{b(p.name)}</span></button>)}
  </div>;

  return (
    <div className="stack-lg">
      <div className="toolbar life-rituals">
        <button type="button" className="btn" onClick={() => openRitual("kickoff")}>
          <Sunrise size={15} strokeWidth={ICON_STROKE} aria-hidden="true" /> {t("morningKickoff")}
        </button>
        <button type="button" className="btn" onClick={() => openRitual("shutdown")}>
          <Moon size={15} strokeWidth={ICON_STROKE} aria-hidden="true" /> {t("eveningShutdown")}
        </button>
      </div>
      {space ? (
        <>
          {spaces.length > 1 && picker}
          <section className="card proj-card">
            <div className="proj-head">
              <div className="grow">
                <h2 data-project-id={space.id}>{b(space.name)}</h2>
                <p className="muted">{b(space.description)}</p>
              </div>
            </div>
            {canWrite && <QuickTaskForm projectId={space.id} life />}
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
                  const agent = k.assignee_kind === "agent" ? assistantOf(state.agents) : undefined;
                  return (
                    <label key={k.id} data-routine-id={k.id} className="list-row check">
                      <input type="checkbox" checked={k.status === "done"} disabled={!canWrite || pending.includes(k.id)} onChange={(e) => void toggle(k.id, e.target.checked)} />
                      <span className="box"><Check size={14} strokeWidth={ICON_STROKE} aria-hidden="true" /></span>
                      <span className="grow" data-done={k.status === "done"}>{b(k.title)}</span>
                      {agent ? <MascotAvatar url={agent.avatar_url} animal={agent.animal_id} name={agent.name} size={22} ring={false} /> : <Monogram name={k.assignee || "?"} size={22} />}
                    </label>
                  );
                })}
              </section>
            ))}
          </div>
        </>
      ) : pid !== null && spaces.length ? <MissingScope kind="life">{picker}</MissingScope> : <Empty>{t("noLife")}</Empty>}
    </div>
  );
}

function VaultPrice({ amount, currency, cycle, setAmount, setCurrency, setCycle }: {
  amount: string; currency: string; cycle: BillingCycle;
  setAmount: (value: string) => void; setCurrency: (value: string) => void; setCycle: (value: BillingCycle) => void;
}) {
  const { t } = useApp();
  return (
    <div className="life-fields life-vault-price">
      <input type="number" inputMode="decimal" step="0.01" min="0" max="10000000" value={amount}
        onChange={(e) => setAmount(e.target.value)} placeholder={t("vaultAmountPh")} aria-label={t("vaultAmountPh")} />
      <Select ariaLabel={t("expenseCurrency")} value={currency} onChange={setCurrency}
        options={VAULT_CURRENCIES.map(value => ({ value, label: value }))} />
      <Select ariaLabel={t("vaultCycleLabel")} value={cycle} onChange={(v) => setCycle(v as BillingCycle)}
        options={VAULT_CYCLES.map(value => ({ value, label: t(`vaultCycle_${value}`) }))} />
    </div>
  );
}

function Vault() {
  const vaultReview = useVaultReview();
  const { state, t, b, locale, drafts, toast } = useApp();
  const run = useLifeRun();
  const [kind, setKind] = useState<"document" | "subscription" | "routine">("document");
  const [title, setTitle] = useState("");
  const [expiry, setExpiry] = useState("");
  const [note, setNote] = useState("");
  const [amount, setAmount] = useState("");
  const [currency, setCurrency] = useState("CNY");
  const [billingCycle, setBillingCycle] = useState<BillingCycle>("once");
  const [saving, setSaving] = useState(false);
  const [renewing, setRenewing] = useState<number | null>(null);
  const [renewedId, setRenewedId] = useState<number | null>(null);
  const [editing, setEditing] = useState<VaultItem | null>(null);
  const [deleting, setDeleting] = useState<VaultItem | null>(null);
  const [parseOpen, setParseOpen] = useState(false);
  const [parseText, setParseText] = useState("");
  const [parsing, setParsing] = useState(false);
  const parseRequest = useRef<AbortController | null>(null);
  useEffect(() => () => parseRequest.current?.abort(), []);
  function cancelParse() {
    vaultReview.reset();
    parseRequest.current?.abort();
    setParsing(false);
    setParseOpen(false);
  }

  const estimate = state.subscription_estimate;
  const amountFormat = new Intl.NumberFormat(locale, { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  const displayCny = (value?: number) => value === undefined ? "—" : `¥${amountFormat.format(value)}`;
  const urgentCount = state.life_vault.filter(v => v.days_left !== null && v.days_left >= 0 && v.days_left <= 30).length;

  async function addVault() {
    if (saving || !title.trim() || !expiry) return;
    setSaving(true);
    const amt = Math.max(0, Number(amount) || 0);
    const result = await run(() => drafts.creations.submit("/api/life/vault", {
      kind, title: title.trim(), expiry_date: expiry, note: note.trim(), cadence_days: cycleDays[billingCycle],
      amount: amt, currency, billing_cycle: billingCycle,
    }));
    setSaving(false);
    if (result !== undefined) {
      setTitle("");
      setNote("");
      setAmount("");
      toast(t("vaultAdded"));
    }
  }

  async function parseBill() {
    if (!parseText.trim() || parsing) return;
    const controller = new AbortController();
    parseRequest.current = controller;
    const timeout = window.setTimeout(() => {
      if (controller.signal.aborted) return;
      controller.abort();
      toast(t("vaultParseTimedOut"));
    }, 30000);
    setParsing(true);
    try {
      const res = await api<{ draft?: ParsedVault }>("/api/life/vault/parse", "POST",
        { text: parseText.trim() }, undefined, controller.signal);
      if (controller.signal.aborted) return;
      if (res.draft) {
        vaultReview.start({
          key: parseText, source: parseText, parsed: res.draft,
          complete: () => { setParseOpen(false); setParseText(""); },
        });
      } else {
        toast(t("actionFailed"));
      }
    } catch {
      if (!controller.signal.aborted) toast(t("actionFailed"));
    } finally {
      window.clearTimeout(timeout);
      if (parseRequest.current === controller) setParsing(false);
    }
  }

  useLayoutEffect(() => {
    if (renewedId === null) return;
    // Wait for React to commit the date-sorted list. The old row position may
    // still be on screen when the network promise or the next frame resolves.
    const footer = document.querySelector(`.life-vault [data-vault-id="${renewedId}"] .life-entry-footer`);
    if (footer?.getClientRects().length) footer.scrollIntoView({ block: "nearest", behavior: "instant" });
    setRenewedId(null);
  }, [renewedId]);

  async function renew(item: VaultItem) {
    if (renewing !== null) return;
    setRenewing(item.id);
    const result = await run(() => api<{ expiry_date: string }>(`/api/life/vault/${item.id}`, "PATCH", {
      renew: { expiry_date: item.expiry_date, billing_cycle: item.billing_cycle },
    }, reviewed(item)));
    setRenewing(null);
    if (result) {
      setRenewedId(item.id);
      toast(t("vaultRenewed", { date: result.expiry_date }), { dismissOnAction: true });
    }
  }

  const renewLabelFor = (v: VaultItem) => (v.billing_cycle === "monthly" ? t("vaultRenew1m") : v.billing_cycle === "quarterly" ? t("vaultRenew1q") : t("vaultRenew1y"));

  return (
    <section className="card pad stack life-vault">
      <div className="row-gap wrap">
        <h2 className="grow">{t("lifeTabVault")}</h2>
        <button type="button" className="btn sm" disabled={saving} onClick={() => setParseOpen(true)}>
          <Sparkles size={14} strokeWidth={ICON_STROKE} aria-hidden="true" /> {t("vaultSmartParse")}
        </button>
      </div>
      <div className="card metric-strip metric-strip-3">
        <div className="metric-cell">
          <div className="metric-lbl"><span>{t("vaultSubMonthly")}</span></div>
          <div className="metric-val tnum">{displayCny(estimate?.monthly_cny)}</div>
        </div>
        <div className="metric-cell">
          <div className="metric-lbl"><span>{t("vaultSubAnnual")}</span></div>
          <div className="metric-val tnum">{displayCny(estimate?.annual_cny)}</div>
        </div>
        <div className="metric-cell">
          <div className="metric-lbl"><span>{t("vaultExpiring30")}</span></div>
          <div className="metric-val tnum">{urgentCount}</div>
        </div>
      </div>
      {estimate?.has_fx && <p className="small muted">{t("vaultFxEstimate")}</p>}
      {!!estimate?.missing_rates.length && <p className="small muted">{t("vaultMissingRates", { list: estimate.missing_rates.join(", ") })}</p>}
      <div className="notice life-vault-notice"><Shield size={15} strokeWidth={ICON_STROKE} aria-hidden="true" /> {t("vaultCrossHint")}</div>
      <form onSubmit={(e) => { e.preventDefault(); void addVault(); }}>
        <fieldset className="stack life-fieldset" disabled={saving}>
          <input value={title} onChange={(e) => setTitle(e.target.value)} placeholder={t("vaultAddTitlePh")} aria-label={t("vaultAddTitlePh")} maxLength={100} required />
          <div className="life-fields">
            <Select
              ariaLabel={t("lifeTabVault")}
              value={kind}
              onChange={(v) => {
                const nk = v as typeof kind;
                setKind(nk);
                if (nk !== kind) setBillingCycle(nk === "subscription" ? "monthly" : nk === "routine" ? "yearly" : "once");
              }}
              options={[
                { value: "document", label: t("vaultKindDoc") },
                { value: "subscription", label: t("vaultKindSub") },
                { value: "routine", label: t("vaultKindRoutine") },
              ]}
            />
            <input type="date" value={expiry} onChange={(e) => setExpiry(e.target.value)} aria-label={t("vaultExpiryDate")} required />
          </div>
          <VaultPrice amount={amount} currency={currency} cycle={billingCycle} setAmount={setAmount} setCurrency={setCurrency} setCycle={setBillingCycle} />
          <input value={note} onChange={(e) => setNote(e.target.value)} placeholder={t("vaultNotePh")} aria-label={t("vaultNotePh")} maxLength={160} />
          <div className="toolbar"><button className="btn primary" disabled={saving || !title.trim() || !expiry}>{t("vaultAddBtn")}</button></div>
        </fieldset>
      </form>
      {state.life_vault.length === 0 ? <Empty>{t("lifeVaultEmpty")}</Empty> : (
        <div className="life-list stack">
          {state.life_vault.map((v) => (
            <article key={v.id} data-vault-id={v.id} className="life-entry stack">
              <div className="life-entry-head">
                <div className="toolbar">
                  <span className="badge">{v.kind === "document" ? t("vaultKindDoc") : v.kind === "subscription" ? t("vaultKindSub") : t("vaultKindRoutine")}</span>
                  <span className={`badge tnum ${v.status === "ok" ? "shield" : "pin"}`}>
                    {v.days_left === null ? t("vaultInvalidDate") : v.days_left >= 0 ? t("vaultDaysLeft", { n: v.days_left }) : t("vaultExpired")}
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
                <time dateTime={v.days_left === null ? undefined : v.expiry_date} className="tnum small muted">{v.expiry_date}</time>
                {v.days_left !== null && v.billing_cycle && v.billing_cycle !== "once" && (
                  <button type="button" className="btn sm" disabled={renewing !== null} onClick={() => void renew(v)}>
                    {renewLabelFor(v)}
                  </button>
                )}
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
          changed={state.life_vault.find(v => v.id === deleting.id)?.version !== deleting.version}
          path={`/api/life/vault/${deleting.id}`} record={deleting}
        />
      )}
      {vaultReview.dialog ?? (parseOpen && (
        <Modal title={t("vaultSmartParse")} closeLabel={t("close")} onClose={cancelParse}>
          <div className="stack">
            <p className="muted small">{t("vaultSmartParseHint")}</p>
            <textarea className="area" rows={4} maxLength={6000} value={parseText} readOnly={parsing} onChange={(e) => setParseText(e.target.value)} placeholder={t("vaultSmartParsePh")} />
            <div className="row-gap end">
              <button type="button" className="btn" onClick={cancelParse}>{t("cancel")}</button>
              <button type="button" className="btn primary" disabled={parsing || !parseText.trim()} onClick={() => void parseBill()}>
                {parsing ? t("parsing") : t("vaultParseRun")}
              </button>
            </div>
          </div>
        </Modal>
      ))}
    </section>
  );
}

function VaultEditModal({ item, onClose }: { item: VaultItem; onClose: () => void }) {
  const { state, t, b, toast } = useApp();
  const run = useLifeRun(true);
  const [saving, setSaving] = useState(false);
  const [base, setBase] = useState(item);
  const latest = state.life_vault.find(v => v.id === item.id);
  const stale = !latest || latest.version !== base.version;
  const [title, setTitle] = useState(b(item.title));
  const [kind, setKind] = useState<VaultItem["kind"]>(item.kind);
  const [expiry, setExpiry] = useState(item.days_left === null ? "" : item.expiry_date);
  const [amount, setAmount] = useState(item.amount ? String(item.amount) : "");
  const [currency, setCurrency] = useState(item.currency || "CNY");
  const [cycle, setCycle] = useState<BillingCycle>(item.billing_cycle || "once");
  const [note, setNote] = useState(b(item.note));

  function compare(keep: boolean) {
    if (!latest) return;
    if (!keep || title === b(base.title)) setTitle(b(latest.title));
    if (!keep || note === b(base.note)) setNote(b(latest.note));
    if (!keep || expiry === base.expiry_date) setExpiry(latest.days_left === null ? "" : latest.expiry_date);
    if (!keep || kind === base.kind) setKind(latest.kind);
    if (!keep || Number(amount) === (base.amount ?? 0)) setAmount(latest.amount ? String(latest.amount) : "");
    if (!keep || currency === base.currency) setCurrency(latest.currency || "CNY");
    if (!keep || cycle === base.billing_cycle) setCycle(latest.billing_cycle || "once");
    setBase(latest);
  }

  async function save(e: FormEvent) {
    e.preventDefault();
    if (saving || stale || !title.trim()) return;
    setSaving(true);
    const ok = await run(() => api(`/api/life/vault/${item.id}`, "PATCH", {
      ...(title.trim() !== b(base.title) && { title: title.trim() }),
      ...(note.trim() !== b(base.note) && { note: note.trim() }),
      kind, expiry_date: expiry,
      ...(cycle !== base.billing_cycle && { cadence_days: cycleDays[cycle] }),
      amount: Math.max(0, Number(amount) || 0), currency, billing_cycle: cycle,
    }, reviewed(base)));
    setSaving(false);
    if (ok) { toast(t("workSave")); onClose(); }
  }

  return (
    <Modal title={t("vaultEdit")} closeLabel={t("close")} onClose={() => { if (!saving) onClose(); }}>
      <form onSubmit={(e) => void save(e)}>
        <fieldset className="stack life-fieldset" disabled={saving}>
        {stale && <LifeReview choose={compare} text={latest && [
          b(latest.title), latest.expiry_date,
          t(latest.kind === "document" ? "vaultKindDoc" : latest.kind === "subscription" ? "vaultKindSub" : "vaultKindRoutine"),
          `${latest.amount ? latest.currency + " " + latest.amount + " · " : ""}${t(`vaultCycle_${latest.billing_cycle || "once"}`)}`,
          b(latest.note),
        ].filter(Boolean).join("\n")} />}
        <input value={title} onChange={(e) => setTitle(e.target.value)} aria-label={t("vaultAddTitlePh")} maxLength={100} required />
        <div className="life-fields">
          <Select ariaLabel={t("lifeTabVault")} value={kind} onChange={(v) => setKind(v as VaultItem["kind"])} options={[
            { value: "document", label: t("vaultKindDoc") },
            { value: "subscription", label: t("vaultKindSub") },
            { value: "routine", label: t("vaultKindRoutine") },
          ]} />
          <input type="date" value={expiry} onChange={(e) => setExpiry(e.target.value)} aria-label={t("vaultExpiryDate")} required />
        </div>
        <VaultPrice amount={amount} currency={currency} cycle={cycle} setAmount={setAmount} setCurrency={setCurrency} setCycle={setCycle} />
        <input value={note} onChange={(e) => setNote(e.target.value)} placeholder={t("vaultNotePh")} maxLength={160} />
        <div className="row-gap end">
          <button type="button" className="btn" onClick={onClose}>{t("cancel")}</button>
          <button className="btn primary" disabled={stale || !title.trim()}>{t("workSave")}</button>
        </div>
        </fieldset>
      </form>
    </Modal>
  );
}

function HabitMatrix() {
  const { state, locale, t, drafts } = useApp();
  const run = useLifeRun();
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
    const added = await mutate(() => drafts.creations.submit("/api/habits", {
      title: title.trim(), cadence, target_per_week: Number(target),
    }));
    if (added) setTitle("");
  }

  function setActive(habit: Habit, active: boolean) {
    return mutate(() => api(`/api/habits/${habit.id}`, "PATCH", { active }, reviewed(habit)));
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
          <article className="life-entry stack" key={habit.id} data-habit-id={habit.id}>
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
                        onClick={() => void mutate(() => api(`/api/habits/${habit.id}/toggle`, "POST", { log_date: day.date, done: !checked }))}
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
            <article className="life-entry life-entry-head" key={habit.id} data-habit-id={habit.id}>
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
          onClose={() => setDeleting(null)} changed={habits.find(h => h.id === deleting.id)?.version !== deleting.version}
          path={`/api/habits/${deleting.id}`} record={deleting}
        />
      )}
    </section>
  );
}

function DeleteLifeRecord({ title, hint, changed, onClose, path, record }: {
  title: string; hint: string; changed: boolean; onClose: () => void;
  path: string; record: Habit | JournalEntry | VaultItem;
}) {
  const { t, state, toast } = useApp();
  const run = useLifeRun(true);
  const days = state.trash_summary?.retention_days ?? state.user.trash_retention_days ?? 30;
  const [deleting, setDeleting] = useState(false);

  async function confirm() {
    if (deleting || changed) return;
    setDeleting(true);
    const result = await run(() => api<{ trash_id: number }>(path, "DELETE", undefined, reviewed(record)));
    if (!result) { setDeleting(false); return; }
    onClose();
    toast(t("trashMovedToast", { n: days }), { undoTrashId: result.trash_id });
  }

  return (
    <Modal title={title} closeLabel={t("close")} onClose={() => { if (!deleting) onClose(); }}>
      <p className="muted life-delete-hint">{hint} {t("lifeRecoverDays", { n: days })}</p>
      {changed && <p role="alert" className="notice warn">{t("lifeReviewAgain")}</p>}
      <div className="row-gap end wrap">
        <button type="button" className="btn" disabled={deleting} onClick={onClose}>{t("cancel")}</button>
        <button type="button" className="btn primary" disabled={deleting || changed} onClick={() => void confirm()}>{t("workConfirmDelete")}</button>
      </div>
    </Modal>
  );
}

function ReflectionJournal() {
  const { state, t } = useApp();
  const [editing, setEditing] = useState<JournalEntry | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const [deleting, setDeleting] = useState<JournalEntry | null>(null);
  const entries = state.journal_entries ?? [];

  return (
    <section className="card pad stack life-journal">
      <h2>{t("lifeJournal")}</h2>
      <JournalForm />
      {entries.length === 0 ? <Empty>{t("lifeJournalEmpty")}</Empty> : (
        <div className="life-list stack">
          {entries.map((entry) => (
            <article className="life-entry stack" key={entry.id} data-journal-id={entry.id}>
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
        <Modal title={t("lifeJournalEdit")} closeLabel={t("close")} onClose={() => { if (!submitting) setEditing(null); }}>
          <JournalForm entry={editing} onBusy={setSubmitting} onClose={() => setEditing(null)} />
        </Modal>
      )}
      {deleting && (
        <DeleteLifeRecord
          title={t("lifeJournalDelete")} hint={t("lifeJournalDeleteHint")}
          onClose={() => setDeleting(null)}
          changed={entries.find(j => j.id === deleting.id)?.version !== deleting.version}
          path={`/api/journal/${deleting.id}`} record={deleting}
        />
      )}
    </section>
  );
}

function JournalForm({ entry, onClose, onBusy }: {
  entry?: JournalEntry; onClose?: () => void; onBusy?: (value: boolean) => void;
}) {
  const { state, t, drafts } = useApp();
  const run = useLifeRun(true);
  const [base, setBase] = useState(entry);
  const latest = entry && state.journal_entries.find(row => row.id === entry.id);
  const stale = !!base && (!latest || latest.version !== base.version);
  const [title, setTitle] = useState(entry?.title ?? "");
  const [body, setBody] = useState(entry?.body ?? "");
  const [mood, setMood] = useState<JournalEntry["mood"]>(entry?.mood ?? "calm");
  const [date, setDate] = useState(entry?.entry_date ?? "");
  const [saving, setSaving] = useState(false);

  function compare(keep: boolean) {
    if (!base || !latest) return;
    if (!keep || title === base.title) setTitle(latest.title);
    if (!keep || body === base.body) setBody(latest.body);
    if (!keep || mood === base.mood) setMood(latest.mood);
    if (!keep || date === base.entry_date) setDate(latest.entry_date);
    setBase(latest);
  }

  async function submit(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    if (!body.trim() || saving || stale) return;
    setSaving(true);
    onBusy?.(true);
    const fields = { entry_date: date || state.today, mood, title: title.trim(), body: body.trim() };
    const result = await run(() => base
      ? api(`/api/journal/${base.id}`, "PATCH", fields, reviewed(base))
      : drafts.creations.submit("/api/journal", fields));
    onBusy?.(false);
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
        {stale && <LifeReview choose={compare} text={latest && [
          `${latest.entry_date} · ${t(`lifeMood_${latest.mood}`)}`, latest.title, latest.body,
        ].filter(Boolean).join("\n")} />}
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
          <button className="btn primary" disabled={stale || !body.trim()}>{entry ? t("workSave") : t("lifeJournalAdd")}</button>
          {onClose && <button type="button" className="btn" onClick={onClose}>{t("cancel")}</button>}
        </div>
      </fieldset>
    </form>
  );
}
