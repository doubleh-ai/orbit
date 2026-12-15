import { useEffect, useState } from "react";
import { ChevronRight, Pencil } from "lucide-react";
import { api, ApiError } from "../api";
import { useApp } from "../ctx";
import { CATEGORIES, CURRENCIES, SPLIT_MODES, computeCross } from "../ledgerFields";
import type { LedgerBook, LedgerEntryDetailsItem, LedgerSplitMode } from "../types";
import { DatePill, Modal, Select } from "../ui";
import { DeferShares, ExpenseNote, ExpenseStatus, ItemEditor, StageChoice } from "./ExpenseWorkflow";
import "../styles/ledger-details.css";

export function EntryLink({ title, onOpen }: { title: string; onOpen: () => void }) {
  const { t } = useApp();
  return <button type="button" className="ledger-entry-link" onClick={onOpen} aria-label={t("entryDetails") + " · " + title}>
    {title || t("entryDetails")} <ChevronRight size={14} aria-hidden="true" />
  </button>;
}

type Entry = LedgerEntryDetailsItem;
const entryPath = (ledger: number, entry: number) => "/api/ledgers/" + ledger + "/entries/" + entry;

export function LedgerEntryDetails({ book, entryId, onClose }: { book: LedgerBook; entryId: number; onClose: () => void }) {
  const { locale, t, reload, toast } = useApp();
  const [entry, setEntry] = useState<Entry>();
  const [mode, setMode] = useState<"view" | "edit" | "confirm" | "items" | "discard">("view");
  const [busy, setBusy] = useState(false);
  const [failure, setFailure] = useState("");
  const [attempt, setAttempt] = useState(0);
  const path = entryPath(book.id, entryId);
  useEffect(() => {
    let active = true;
    api<Entry>(path).then(data => { if (active) setEntry(data); })
      .catch(() => { if (active) setFailure("entryUnavailable"); });
    return () => { active = false; };
  }, [path, attempt]);

  function refresh() {
    setMode("view");
    setFailure("");
    setEntry(undefined);
    setAttempt(n => n + 1);
    void reload().catch(() => undefined);
  }

  async function save(patch: Record<string, unknown>) {
    if (busy || !entry) return;
    setBusy(true);
    setFailure("");
    try {
      const updated = await api<Entry>(path, "PATCH", { ...patch, base_version: entry.version });
      setEntry(updated);
      setMode("view");
      toast(t(updated.stage === "estimate" ? "expenseEstimateSaved" : estimate ? "ledgerSavedToast" : "entrySaved"), { dismissOnAction: true });
      await reload().catch(() => toast(t("entryReloadFailed")));
    } catch (err) {
      setFailure(err instanceof ApiError && err.status === 409 ? "entryConflict"
        : err instanceof ApiError && [403, 404].includes(err.status) ? "entryUnavailable"
        : err instanceof ApiError && [400, 422].includes(err.status) ? "entryInvalid" : "ledgerEntryUnconfirmed");
    } finally {
      setBusy(false);
    }
  }

  const payment = entry?.entry_type === "settlement";
  const estimate = entry?.stage === "estimate";
  const refund = !!entry?.refund_of;
  const original = entry?.currency !== book.base_currency;
  const blocked = ["entryConflict", "entryUnavailable", "ledgerEntryUnconfirmed"].includes(failure);
  const cancel = () => { setMode("view"); if (!blocked) setFailure(""); };
  async function discard() {
    if (busy || !entry || !estimate || blocked) return;
    setBusy(true);
    try {
      await api(path + "?version=" + encodeURIComponent(entry.version), "DELETE");
      toast(t("expenseDiscardDone"), { dismissOnAction: true });
      onClose();
      await reload().catch(() => toast(t("entryReloadFailed")));
    } catch (error) {
      setFailure(error instanceof ApiError && error.status === 409 ? "entryConflict" : "entryUnavailable");
    } finally {
      setBusy(false);
    }
  }
  const titles = { view: "entryDetails", edit: "ledgerEditExpense", confirm: "expenseConfirm", items: "expenseItemize", discard: "expenseDiscard" };
  return <Modal title={t(titles[mode])} closeLabel={t("close")} onClose={() => { if (!busy) onClose(); }}>
    <div className="stack ledger-detail">
      {!entry && !failure && <p role="status">{t("loading")}</p>}
      {entry && (mode === "view" || mode === "discard") && <>
        <div className="entry-summary">
          <small>{entry.spent_date} · {t(payment ? "ledgerSettlementTag" : refund ? "entryRefund" : `ledgerCat_${entry.category}`)}</small>
          <strong>{entry.title[locale]}</strong>
          <b className="tnum">{estimate && t("expenseApprox")}{entry.currency} {entry.amount.toFixed(2)}</b>
          <ExpenseStatus entry={entry} />
          {entry.estimated_amount != null && <small>{t("expenseRecordedEstimate")} · {entry.estimated_currency ?? entry.currency} {entry.estimated_amount.toFixed(2)}</small>}
          {original && <small className="tnum">{book.base_currency} {entry.amount_base.toFixed(2)} · {t("ledgerFxRate")} {entry.fx_rate_to_base}</small>}
          {!!entry.refunded && <small>{t("ledgerRefunded")} {entry.currency} {entry.refunded.toFixed(2)}</small>}
        </div>
        <div className="entry-line"><span>{t(refund ? "entryRefundTo" : "ledgerPayer")}</span><strong>{entry.payer_name}</strong></div>
        {estimate || entry.allocation_pending ? <small className="muted">{t(estimate ? "expenseEstimateHint" : "expenseDeferredHint")}</small>
        : <div className="entry-line"><strong>{t(payment ? "entryRecipient" : refund ? "entryRefundSplit" : "tripExpenseOwed")}</strong>
          {!payment && <span className="muted small">{t(`ledgerSplit_${entry.split_mode}`)}</span>}
        </div>}
        {Object.entries(entry.owed).map(([key, amount]) =>
          <div key={key} className="entry-line">
            <span>{book.participants.find(person => person.member_key === key)?.display_name ?? key}</span>
            <span className="tnum">{entry.currency} {amount.toFixed(2)}
              {original && <small>{book.base_currency} {entry.owed_base[key].toFixed(2)}</small>}
            </span>
          </div>)}
        {!!entry.items?.length && <div className="entry-parts">
          <strong className="small">{t("expenseItemCount", { n: entry.items.length })}</strong>
          {entry.items.map((item, i) => <div key={i} className="entry-line">
            <span>{item.title}<small>{t(`ledgerCat_${item.category}`)}</small></span>
            <strong className="tnum">{entry.currency} {item.amount.toFixed(2)}</strong>
          </div>)}
        </div>}
        {entry.note && <p className="small entry-note-text"><strong>{t("entryNote")}</strong>　{entry.note}</p>}
        {mode === "discard" ? <>
          <p>{t("expenseDiscardAsk")}</p>
          <div className="row-gap end">
            <button className="btn" type="button" onClick={cancel} disabled={busy}>{t("cancel")}</button>
            <button className="btn trip-danger entry-discard-confirm" type="button" onClick={() => void discard()} disabled={busy || blocked}>{t("expenseDiscard")}</button>
          </div>
        </> : entry.can_edit ? <div className="entry-actions">
          {estimate ? <button type="button" className="btn primary entry-confirm" disabled={busy || blocked}
            onClick={() => setMode("confirm")}>{t("expenseConfirm")}</button>
          : <button type="button" className={"btn entry-itemize" + (entry.stage === "itemizing" ? " primary" : "")}
            disabled={busy || blocked} onClick={() => setMode("items")}>{t(entry.items?.length ? "expenseEditItems" : "expenseItemize")}</button>}
          <button type="button" className={"btn" + (estimate || entry.stage === "itemizing" ? "" : " primary")} disabled={busy || blocked} onClick={() => setMode("edit")}>
            <Pencil size={15} /> {t("ledgerEditExpense")}
          </button>
          {estimate && entry.can_delete && <button type="button" className="btn ghost entry-discard" disabled={busy || blocked}
            onClick={() => setMode("discard")}>{t("expenseDiscard")}</button>}
        </div> : <p className="muted small">{t(refund || entry.refunded || payment ? "entryLocked" : "entryReadOnly")}</p>}
      </>}
      {entry && mode === "items" && <ItemEditor entry={entry} save={save} busy={busy} blocked={blocked} cancel={cancel} />}
      {entry && (mode === "edit" || mode === "confirm") && <EntryEditor book={book} entry={entry} busy={busy}
        blocked={blocked} save={save} cancel={cancel} confirming={mode === "confirm"} />}
      {failure && <div className="notice warn" role="alert">{t(failure)}
        {blocked && <button type="button" className="btn sm" onClick={refresh}>{t("entryRefresh")}</button>}
      </div>}
    </div>
  </Modal>;
}

const positive = (text: string, decimals: number) => /^(?:\d+\.?\d*|\.\d+)$/.test(text)
  && (text.split(".")[1]?.length ?? 0) <= decimals && +text > 0 && +text <= 100_000_000;
const decimal = (value: string) => value.trim().replace(",", ".");

function EntryEditor({ book, entry, save, cancel, busy, blocked, confirming }: {
  confirming: boolean;
  book: LedgerBook; entry: Entry; save: (patch: Record<string, unknown>) => Promise<void>;
  cancel: () => void; busy: boolean; blocked: boolean;
}) {
  const { t, locale, state } = useApp();
  const members = book.participants.filter(p => !p.historical);
  const [initialTitle] = useState(entry.title[locale]);
  const [title, setTitle] = useState(initialTitle);
  const [date, setDate] = useState(entry.spent_date);
  const [note, setNote] = useState(entry.note);
  const [amount, setAmount] = useState(String(entry.amount));
  const [currency, setCurrency] = useState(entry.currency);
  const [rate, setRate] = useState(String(entry.fx_rate_to_base));
  const [category, setCategory] = useState(entry.category);
  const [payer, setPayer] = useState(entry.payer_key);
  const [stage, setStage] = useState(confirming ? "posted" as const : entry.stage ?? "posted");
  const [pending, setPending] = useState(confirming ? members.length > 1 : !!entry.allocation_pending);
  const unallocated = pending || stage === "estimate";
  const belowItems = (entry.items ?? []).reduce((sum, i) => sum + Math.round(i.amount * 100), 0) > Math.round(+amount * 100);
  const [mode, setMode] = useState(entry.split_mode);
  const [selected, setSelected] = useState(entry.beneficiaries.length ? entry.beneficiaries : members.map(p => p.member_key));
  const [exact, setExact] = useState<Record<string, string>>(() =>
    Object.fromEntries(Object.entries(entry.owed).map(([key, value]) => [key, String(value)])));
  const [shares, setShares] = useState<Record<string, string>>(() =>
    Object.fromEntries(book.participants.map(({ member_key: key }) => [key, String(entry.split_mode === "shares" ? entry.splits[key] ?? 1 : 1)])));
  const weighted = mode === "exact" || mode === "shares";
  const values = mode === "shares" ? shares : exact;
  const splits = weighted ? Object.fromEntries(selected.map(key => [key, Number(values[key])])) : {};
  const left = Math.round(+amount * 100) - selected.reduce((sum, key) => sum + Math.round(Number(exact[key] || 0) * 100), 0);
  const valid = title.trim() && date && payer && positive(amount, 2) && positive(rate, 12) && +rate <= 1_000_000
    && !belowItems && (unallocated || (selected.length && (!weighted || selected.every(key => positive(values[key] ?? "", mode === "exact" ? 2 : 4)))
    && (mode !== "exact" || left === 0)));

  function changeCurrency(next: string) {
    setCurrency(next);
    const rates = state.fx_rates?.rates;
    const base = book.base_currency;
    setRate(next === entry.currency ? String(entry.fx_rate_to_base) : next === base ? "1"
      : rates?.[next] && rates[base] ? String(computeCross(next, base, rates)) : "");
  }

  // Preserve both translations and legacy split rules when only unrelated fields changed.
  const patch: Record<string, unknown> = {};
  if (confirming) Object.assign(patch, { stage, amount: +amount });
  else if (stage !== entry.stage && entry.stage) patch.stage = stage;
  if (confirming || pending !== !!entry.allocation_pending) patch.allocation_pending = pending;
  if (title.trim() !== initialTitle.trim()) patch.title = title.trim();
  if (note !== entry.note) patch.note = note;
  if (date !== entry.spent_date) patch.spent_date = date;
  if (payer !== entry.payer_key) patch.payer_key = payer;
  if (category !== entry.category) patch.category = category;
  if (+amount !== entry.amount) patch.amount = +amount;
  if (currency !== entry.currency) patch.currency = currency;
  if (currency !== entry.currency || +rate !== entry.fx_rate_to_base) patch.fx_rate_to_base = +rate;
  if (!unallocated && (confirming || entry.allocation_pending || mode !== entry.split_mode || selected.length !== entry.beneficiaries.length ||
      selected.some(key => !entry.beneficiaries.includes(key) ||
        (weighted && splits[key] !== (mode === "exact" ? entry.owed[key] : entry.splits[key]))) ||
      (mode === "exact" && +amount !== entry.amount))) {
    Object.assign(patch, { split_mode: mode, beneficiaries: selected, splits });
  }
  const canSave = !!valid && !busy && !blocked && Object.keys(patch).length > 0;
  return <form className="stack" onSubmit={e => { e.preventDefault(); if (canSave) void save(patch); }}>
    <fieldset className="entry-editor" disabled={busy}>
      {(confirming || (entry.stage === "itemizing" && !entry.items?.length)) &&
        <StageChoice value={stage} onChange={setStage} actualOnly />}
      {confirming && <>
        <small className="muted">{t("expenseRecordedEstimate")} · {entry.currency} {entry.amount.toFixed(2)}</small>
      </>}
      <label className="field">{t("ledgerItemTitle")}
        <input required maxLength={100} value={title} onChange={e => setTitle(e.target.value)} />
      </label>
      <div className="entry-pair">
        <label className="field">{t("ledgerAmount")}
          <input required inputMode="decimal" value={amount} onChange={e => setAmount(decimal(e.target.value))} aria-invalid={!positive(amount, 2)} />
        </label>
        <div className="field">{t("ledgerCurrency")}
          <Select ariaLabel={t("ledgerCurrency")} value={currency} onChange={changeCurrency} options={CURRENCIES.map(cur => ({ value: cur, label: cur }))} />
        </div>
      </div>
      {belowItems && <small role="alert">{t("expenseBelowItems")}</small>}
      {currency !== book.base_currency && <label className="field">{t("ledgerFxRate")} · 1 {currency} → {book.base_currency}
        <input required inputMode="decimal" value={rate} onChange={e => setRate(decimal(e.target.value))} />
      </label>}
      <div className="entry-pair">
        <div className="field">{t("ledgerSpentDate")}
          <DatePill value={date} onChange={setDate} ariaLabel={t("ledgerSpentDate")} placeholder={t("datePick")} locale={locale} />
        </div>
        <div className="field">{t("entryCategory")}
          <Select ariaLabel={t("entryCategory")} value={category} onChange={setCategory} options={CATEGORIES.map(cat => ({ value: cat, label: t(`ledgerCat_${cat}`) }))} />
        </div>
        <div className="field">{t("ledgerPayer")}
          <Select ariaLabel={t("ledgerPayer")} value={payer} onChange={setPayer}
            options={book.participants.filter(p => !p.historical || p.member_key === payer)
              .map(p => ({ value: p.member_key, label: p.display_name }))} />
        </div>
        {!unallocated && <div className="field">{t("ledgerSplitMode")}
          <Select ariaLabel={t("ledgerSplitMode")} value={mode} options={SPLIT_MODES.map(value => ({ value, label: t(`ledgerSplit_${value}`) }))}
            onChange={value => {
              setMode(value as LedgerSplitMode);
              if (value === "reimburse") setSelected(keys => keys.filter(k => k !== payer));
            }} />
        </div>}
      </div>
      {stage !== "estimate" && (members.length > 1 || pending) && <DeferShares checked={pending} change={setPending} />}
      {!unallocated && <div>
        <strong className="small">{t("ledgerParticipants")}</strong>
        {book.participants.filter(p => !p.historical || selected.includes(p.member_key))
          .map(({ member_key: key, display_name: name }) => <div className="entry-line" key={key}>
          <label><input type="checkbox" checked={selected.includes(key)} onChange={e =>
            setSelected(e.target.checked ? [...selected, key] : selected.filter(k => k !== key))} /> {name}</label>
          {weighted && selected.includes(key) && <input aria-label={name + " · " + (mode === "shares" ? t("ledgerSplit_shares") : currency)}
            inputMode="decimal" required value={values[key] ?? ""} placeholder={mode === "shares" ? t("ledgerSplit_shares") : currency}
            onChange={e => (mode === "exact" ? setExact : setShares)({ ...values, [key]: decimal(e.target.value) })} />}
        </div>)}
        {!selected.length && <p className="small" role="status">{t("entrySelectMember")}</p>}
        {mode === "exact" && Number.isFinite(left) && <p className="small tnum" role="status">
          {t(left < 0 ? "entryOver" : "entryRemaining")} {currency} {(Math.abs(left) / 100).toFixed(2)}</p>}
      </div>}
      <ExpenseNote value={note} onChange={setNote} showLabel />
    </fieldset>
    <div className="row-gap end">
      <button type="button" className="btn" onClick={cancel} disabled={busy}>{t("cancel")}</button>
      <button type="submit" className="btn primary" disabled={!canSave}>{t(confirming ? stage === "itemizing" ? "expenseSaveTotal" : "expenseConfirm" : "save")}</button>
    </div>
  </form>;
}
