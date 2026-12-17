import { foldedName } from "../ledgerPeople";
import { useId, useLayoutEffect, useRef, useState } from "react";
import { Bell, Check, ReceiptText } from "lucide-react";
import { api, ApiError } from "../api";
import { useApp } from "../ctx";
import { CURRENCIES } from "../ledgerFields";
import type { Followup } from "../types";
import { Modal, Select } from "../ui";
import "../styles/ledger-details.css";

type Draft = NonNullable<Followup["expense"]>;

type ExpenseView = "summary" | "edit" | "review" | "discard";
type ExpenseProps = { item: Followup; initial?: ExpenseView; close?: () => void; onCloseDock?: () => void };

export function ExpenseSummary({ row, draft }: { row: Followup; draft: Draft }) {
  const { t, b } = useApp();
  const count = draft.headcount;
  const cents = Math.round(draft.amount * 100);
  const split = count && cents % count === 0
    ? t("expenseEqualShare", { n: count, price: draft.currency + " " + (cents / count / 100).toFixed(2) })
    : count ? t("expenseCardSplit", { n: count }) : t("followChoose");
  return <>
    <p>{row.status !== "waiting" || !row.choices.length ? b(row.description ?? row.detail)
      : row.choices.length === 1 ? b(row.choices[0].label)
      : [split, draft.participant_names?.join(", ")].filter(Boolean).join(" · ")}</p>
    {draft.reminder && <small className="muted expense-reminder">
      <Bell size={12} aria-hidden="true" /> {t("todayOnlyHere")} · {draft.reminder.title}
      <span className="tnum">{draft.reminder.at.replace("T", " ")} · {draft.reminder.timezone}</span>
    </small>}
  </>;
}

export function ExpenseDraftList({ rows, onCloseDock }: { rows: Followup[]; onCloseDock: () => void }) {
  const { t } = useApp();
  const [open, setOpen] = useState(false);
  const drafts = rows.filter(row => row.expense);
  if (!drafts.length || (!open && drafts.length < 2)) return null;
  return <>
    <button type="button" className="btn sm ghost expense-open-list" aria-haspopup="dialog" onClick={() => setOpen(true)}>
      <ReceiptText size={14} /> {t("expenseDraftList")} · {drafts.length}
    </button>
    {open && <Modal title={t("expenseDraftList")} closeLabel={t("close")} onClose={() => setOpen(false)}>
      <div className="modal-bd expense-draft-list">
        {drafts.map(row => <ExpenseReceipt key={row.id} item={row} onCloseDock={onCloseDock} />)}
      </div>
    </Modal>}
  </>;
}

export function ExpenseActions({ item }: { item: Followup }) {
  const { t, offline } = useApp();
  const [view, setView] = useState<ExpenseView>();
  const close = () => setView(undefined);
  const canEdit = item.choices.length > 0 || item.expense?.needs_members;
  const title = view === "review" ? "expenseCardReview" : view === "discard" ? "expenseDraftCancel" : "expenseDraftEdit";
  return <>
    {!!item.choices.length && <button type="button" className="btn sm" aria-haspopup="dialog"
      onClick={() => setView("review")}>{t("expenseCardReview")}</button>}
    {canEdit && <button type="button" className="btn sm ghost" aria-haspopup="dialog"
      onClick={() => setView("edit")}>{t("expenseDraftEdit")}</button>}
    <button type="button" className="btn sm ghost" aria-haspopup="dialog" disabled={offline}
      onClick={() => setView("discard")}>{t("expenseDraftCancel")}</button>
    {view && <Modal title={t(title)} closeLabel={t("close")} onClose={close}>
      <div className="modal-bd expense-draft-modal">
        <ExpenseReceipt item={item} initial={view} close={close} />
      </div>
    </Modal>}
  </>;
}

export function ExpenseReceipt({ item, initial, close, onCloseDock }: ExpenseProps) {
  const [saved, setSaved] = useState<Followup>();
  const [conflict, setConflict] = useState<number>();
  // The receipt from the write can arrive before the next full workspace snapshot.
  const row = saved && saved.id === item.id && saved.version > item.version ? saved : item;
  if (!row.expense) return null;
  return <ExpenseCard key={[row.id, row.version, row.expense.reminder?.at, ...row.choices.map(c => c.value)].join("-")}
    conflict={conflict != null && row.version > conflict} onConflict={setConflict}
    row={row} draft={row.expense} onChange={setSaved} initial={saved ? undefined : initial} close={close} onCloseDock={onCloseDock} />;
}

function ExpenseCard({ row, draft, onChange, initial, close, onCloseDock, conflict, onConflict }: Omit<ExpenseProps, "item"> & {
  row: Followup; draft: Draft; onChange: (row: Followup) => void;
  conflict: boolean; onConflict: (version?: number) => void;
}) {
  const { b, t, state, reload, offline, toast, openRecord } = useApp();
  const [view, changeView] = useState<ExpenseView>(initial ?? "summary");
  function setView(next: ExpenseView) {
    onConflict();
    changeView(next);
  }
  const [query, setQuery] = useState("");
  const [unconfirmed, setUnconfirmed] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [choice, setChoice] = useState("");
  const [amount, setAmount] = useState(String(draft.amount));
  const [currency, setCurrency] = useState(draft.currency);
  const [count, setCount] = useState(String(draft.headcount ?? ""));
  const [names, setNames] = useState(draft.participant_names?.join(", ") ?? "");
  const [at, setAt] = useState(draft.reminder?.at ?? "");
  const listId = useId();
  const card = useRef<HTMLElement>(null);
  const waiting = row.status === "waiting";
  const editing = view === "edit";
  const summary = view === "summary";
  const discard = view === "discard";
  const options = row.choices.filter(o => b(o.label).toLocaleLowerCase().includes(query.trim().toLocaleLowerCase()));
  useLayoutEffect(() => {
    if (view === "summary") return;
    const root = card.current;
    root?.scrollIntoView({ block: "nearest" });
    root?.querySelector<HTMLElement>("input:not(:disabled), .orbit-plan-ft button")?.focus({ preventScroll: true });
  }, [view]);
  const canReview = row.choices.length > 0;
  const participants = names.split(/[,，、]/).map(s => s.trim()).filter(Boolean);
  const namesChanged = JSON.stringify(participants) !== JSON.stringify(draft.participant_names ?? []);
  const countChanged = count !== String(draft.headcount ?? "");
  const changes = {
    ...(Number(amount) !== draft.amount && { amount: Number(amount) }),
    ...(currency !== draft.currency && { currency }),
    ...(draft.can_split && (countChanged || namesChanged) && count && { headcount: Number(count) }),
    ...(draft.can_split && namesChanged && { participant_names: participants }),
    ...(draft.reminder && at !== draft.reminder.at && { remind_at: at }),
  };
  const project = row.expense_scope?.project_id;
  const suggestedNames = editing && draft.can_split ? new Set((state.ledgers ?? [])
    .filter(book => !row.expense_scope?.ledger_id || book.id === row.expense_scope.ledger_id)
    .filter(book => !project || book.project_id == null || book.project_id === project)
    .filter(book => book.is_owner || book.participants.some(p => p.user_id === state.user.id && p.role === "editor"))
    .flatMap(book => book.participants.filter(p => !p.historical && p.user_id !== state.user.id)
      .map(p => book.participants.filter(other => foldedName(other.display_name) === foldedName(p.display_name)).length > 1
        ? "@" + p.member_key : p.display_name))) : [];
  const canSubmit = editing ? Object.keys(changes).length > 0 && Number(amount) > 0 : discard || !!choice;

  async function recheck() {
    setBusy(true);
    try {
      const latest = await api<Followup>("/api/followups/" + row.id + "/expense");
      if (latest?.id !== row.id || latest.version < row.version || !latest.expense) throw new Error("receipt");
      onChange(latest);
      await reload();
      if (latest.version !== row.version || latest.status !== "waiting") return;
      setUnconfirmed(false);
      setChoice("");
      setError(t("expenseDraftChecked"));
    } catch {
      setError(t("expenseDraftVerify"));
    } finally {
      setBusy(false);
    }
  }

  async function submit() {
    if (busy || offline || summary || !waiting || !canSubmit || unconfirmed) return;
    setError("");
    setBusy(true);
    try {
      const path = "/api/followups/" + row.id + (editing ? "/expense" : "");
      const result = await api<Followup>(path, "POST", {
        version: row.version, ...(editing ? changes : { choice: discard ? "cancel" : choice }),
      });
      if (result?.id !== row.id || result.version !== row.version + 1 ||
        result.status !== (editing ? "waiting" : discard ? "cancelled" : "done")) throw new Error("receipt");
      onChange(result);
      if (close) toast(t(editing ? "expenseDraftChanged" : discard ? "expenseDraftRemoved" : "expenseDraftPosted"));
      await reload().catch(() => toast(t("entryReloadFailed")));
    } catch (err) {
      const code = err instanceof ApiError ? err.status : 0;
      if (code === 422) {
        setError(t("expenseCardInvalid"));
      } else {
        // A lost response can still mean success. Only refresh, never resubmit a payment.
        const message = t(code === 409 ? "followConflict" : "expenseDraftVerify");
        setUnconfirmed(true);
        setChoice("");
        setError(message);
        if (code === 409) {
          // Today's dialog closes with a new version. In chat keep the notice on the card.
          if (close) toast(message);
          else onConflict(row.version);
        }
        await reload().catch(() => {});
      }
    } finally {
      setBusy(false);
    }
  }

  function back() {
    if (close) { close(); return; }
    setQuery("");
    setChoice("");
    setError("");
    setAmount(String(draft.amount));
    setCurrency(draft.currency);
    setCount(String(draft.headcount ?? ""));
    setNames(draft.participant_names?.join(", ") ?? "");
    setAt(draft.reminder?.at ?? "");
    setView("summary");
  }

  return <section ref={card} className="orbit-plan-card expense-receipt" data-state={row.status === "done" ? "applied" : undefined}
    style={{ marginTop: 8, minWidth: 0, overflowWrap: "anywhere" }} aria-busy={busy}>
    <header className="orbit-plan-hd" style={{ flexWrap: "wrap" }}>
      <span className="orbit-plan-status">
        {row.status === "done" ? <Check size={14} /> : <ReceiptText size={14} />}
        {t(waiting ? "expenseCardPending" : "follow_" + row.status)} · {draft.label}
      </span>
      <strong className="tnum" style={{ color: "var(--accent)" }}>{draft.currency} {draft.amount.toFixed(2)}</strong>
    </header>
    <form className={close ? "today-form" : undefined} onSubmit={e => { e.preventDefault(); void submit(); }}>
      <div className="expense-receipt-body small" style={{ display: "grid", gridTemplateColumns: "minmax(0,1fr)", gap: 8, padding: "10px 12px" }}>
        {summary && <>
          {conflict && <span role="status" className="muted">{t("followConflict")}</span>}
          <ExpenseSummary row={row} draft={draft} />
        </>}
        {discard && <p>{t("expenseDraftCancelHint")}</p>}
        {editing && <fieldset className="entry-editor" disabled={busy}>
          <div className="entry-pair">
            <label className="field">{t("ledgerAmount")}
              <input required inputMode="decimal" pattern="[0-9]{1,8}([.][0-9]{1,2})?" value={amount}
                onChange={e => setAmount(e.target.value)} />
            </label>
            <div className="field">{t("ledgerCurrency")}
              <Select ariaLabel={t("ledgerCurrency")} value={currency} onChange={setCurrency}
                options={CURRENCIES.map(c => ({ value: c, label: c }))} />
            </div>
          </div>
          {draft.can_split && <>
            <label className="field">{t("expenseCardCount")}
              <input type="number" inputMode="numeric" min={2} max={30} value={count} required={!!draft.headcount}
                onChange={e => setCount(e.target.value)} />
            </label>
            <label className="field">{t("expenseCardPeople")}
              <input list={listId} placeholder={t("expenseCardNames")} value={names} onChange={e => setNames(e.target.value)} />
              <datalist id={listId}>{Array.from(suggestedNames).map(name => <option value={name} key={name} />)}</datalist>
            </label>
          </>}
          {draft.reminder && <label className="field">{t("expenseCardReminder")} · {draft.reminder.title} · {draft.reminder.timezone}
            <input type="datetime-local" required value={at} onChange={e => setAt(e.target.value)} />
          </label>}
        </fieldset>}
        {view === "review" && <>
          {row.choices.length > 4 && <input type="search" aria-label={t("followSearch")} placeholder={t("followSearch")}
            value={query} disabled={busy} onChange={e => { setQuery(e.target.value); setChoice(""); }} />}
          <div className="follow-options" role="radiogroup" aria-label={t("followChoose")}>
            {!options.length && <p>{t("followNone")}</p>}
            {options.map(option => <label key={option.value}>
              <input type="radio" name="choice" required checked={option.value === choice} value={option.value}
                disabled={busy} onChange={() => setChoice(option.value)} />
              <span>{b(option.label)}</span>
            </label>)}
          </div>
          <small className="muted">{t("followVisibility")}</small>
        </>}
        {error && <span role="alert" style={{ color: "var(--danger)" }}>{error}</span>}
      </div>
      {row.status === "done" && row.ledger_id && <footer className="orbit-plan-ft">
        <button type="button" className="btn sm ghost" onClick={() => {
          openRecord({ cabin: "ledger", id: row.ledger_id!, entryId: draft.entry_id });
          if (window.innerWidth <= 900) onCloseDock?.();
        }}>{t(draft.entry_id ? "expenseOpenEntry" : "followBook")}</button>
      </footer>}
      {waiting && <footer className="orbit-plan-ft" style={{ justifyContent: "flex-end", flexWrap: "wrap" }}>
        {unconfirmed ? <button type="button" className="btn sm" disabled={busy}
          onClick={() => void recheck()}>{t("expenseDraftRecheck")}</button> : summary ? <>
          <button type="button" className="btn sm ghost" disabled={offline || busy}
            onClick={() => setView("discard")}>{t("expenseDraftCancel")}</button>
          {(canReview || draft.needs_members) && <button type="button" className={"btn sm " + (canReview ? "ghost" : "primary")} disabled={offline || busy}
            onClick={() => setView("edit")}>{t("expenseCardEdit")}</button>}
          {canReview && <button type="button" className="btn sm primary" disabled={offline || busy}
            onClick={() => setView("review")}>{t("expenseCardReview")}</button>}
        </> : <>
          <button type="button" className="btn sm ghost" disabled={busy} onClick={back}>{t(discard ? "expenseDraftKeep" : "cancel")}</button>
          <button type="submit" className={"btn sm " + (discard ? "danger" : "primary")} disabled={offline || busy || !canSubmit}>
            {t(editing ? "expenseCardSave" : discard ? "expenseDraftCancel" : "followRecord")}
          </button>
        </>}
      </footer>}
    </form>
  </section>;
}
