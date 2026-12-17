import { ledgerPeople, memberValue } from "../ledgerPeople";
import { useEffect, useState } from "react";
import { ChevronRight, Pencil } from "lucide-react";
import { api, ApiError } from "../api";
import { CreationError } from "../creation";
import { useApp } from "../ctx";
import { CATEGORIES, CURRENCIES, SPLIT_MODES, canWriteLedger, computeCross } from "../ledgerFields";
import type { LedgerBook, LedgerEntryDetailsItem, LedgerEntryItem, LedgerSplitMode } from "../types";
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

type DetailProps = {
  book: LedgerBook;
  entryId: number;
  onClose: () => void;
  onRefund?: (entry: Entry) => void;
};

export function LedgerEntryDetails(props: DetailProps) {
  const { state } = useApp();
  const { book } = props;
  const writable = canWriteLedger(book, state);
  const [source, setSource] = useState<number>();
  const id = source ?? props.entryId;
  // Downgrading a book must drop open editors immediately, even while
  // the entry read is delayed or unavailable. Upgrades require a fresh read.
  return <EntryDialog key={book.id + ":" + id + ":" + writable} writable={writable} {...props} entryId={id} fromRefund={!!source} showSource={setSource} />;
}

function observeEntry(path: string, receive: (entry: Entry) => void, fail: (denied: boolean) => void) {
  const controller = new AbortController();
  const timeout = window.setTimeout(() => controller.abort(), 12_000);
  let active = true;
  api<Entry>(path, "GET", undefined, undefined, controller.signal).then(data => {
    if (active) receive(data);
  }).catch(error => {
    if (active) fail(error instanceof ApiError && [401, 403, 404].includes(error.status));
  }).finally(() => window.clearTimeout(timeout));
  return () => {
    active = false;
    window.clearTimeout(timeout);
    controller.abort();
  };
}

function EntryDialog({ book, entryId, writable, onClose, onRefund, fromRefund, showSource }: DetailProps & {
  writable: boolean; fromRefund: boolean; showSource: (id?: number) => void;
}) {
  const { locale, t, reload, toast } = useApp();
  const [entry, setEntry] = useState<Entry>();
  const [mode, setMode] = useState<"view" | "edit" | "confirm" | "items" | "discard">("view");
  const [busy, setBusy] = useState(false);
  const [failure, setFailure] = useState("");
  const [checked, setChecked] = useState<string>();
  const [latest, setLatest] = useState<Entry>();
  const path = entryPath(book.id, entryId);
  // An open entry may be older than the preview. Recheck its own version
  // when this ledger changes, without reopening or replacing a live editor.
  const snapshot = path + ":" + (book.history_version ?? "");
  const checking = checked !== snapshot;
  const editing = mode === "edit" || mode === "confirm" || mode === "items";
  const version = entry?.version;
  useEffect(() => {
    if (!checking || busy) return;
    return observeEntry(path, data => {
      if (editing && data.can_edit) {
        // Preserve the original base_version and all unsaved inputs. Never
        // rebase an old edit onto a concurrent write without review.
        if (data.version !== version) {
          setLatest(data);
          setFailure("entryConflict");
        } else {
          setLatest(undefined);
          setFailure(current => current === "historyFailed" ? "" : current);
        }
      } else {
        if (editing || (mode === "discard" && (data.version !== version || !data.can_delete))) setMode("view");
        setLatest(undefined);
        setEntry(data);
        setFailure("");
      }
      setChecked(snapshot);
    }, denied => {
      setLatest(undefined);
      if (denied || !editing) {
        setEntry(undefined);
        setMode("view");
      }
      setFailure(denied ? "entryGone" : "historyFailed");
      setChecked(snapshot);
    });
  }, [path, snapshot, checking, busy, editing, mode, version]);

  function refresh() {
    setLatest(undefined);
    if (!editing || failure !== "historyFailed") {
      setMode("view");
      setEntry(undefined);
    }
    setFailure("");
    setChecked(undefined);
    void reload().catch(() => undefined);
  }

  function recheckRejectedWrite(error: unknown) {
    if (!(error instanceof ApiError) || ![403, 404, 409].includes(error.status)) return;
    setChecked(undefined);
    if (error.status !== 409 || !editing) {
      setEntry(undefined);
      setMode("view");
    }
  }

  async function save(patch: Record<string, unknown>) {
    if (busy || blocked || !writable || !entry?.can_edit) return;
    setBusy(true);
    setFailure("");
    try {
      const updated = await api<Entry>(path, "PATCH", { ...patch, base_version: entry.version });
      setEntry(updated);
      setMode("view");
      toast(t(updated.stage === "estimate" ? "expenseEstimateSaved" : estimate ? "ledgerSavedToast" : "entrySaved"), { dismissOnAction: true });
      await reload().catch(() => toast(t("entryReloadFailed")));
    } catch (err) {
      recheckRejectedWrite(err);
      setFailure(err instanceof ApiError && err.status === 409 ? "entryConflict"
        : err instanceof ApiError && [403, 404].includes(err.status) ? "entryUnavailable"
        : err instanceof ApiError && [400, 422].includes(err.status) ? "entryInvalid" : "ledgerEntryUnconfirmed");
    } finally {
      setBusy(false);
    }
  }

  const payment = entry?.entry_type === "settlement";
  const people = ledgerPeople(book.participants, t);
  const debt = book.kind === "debt";
  const other = entry?.beneficiaries[0];
  const pair = debt && book.debt_summary?.pairs.find(p => p.debtor_key === (payment ? entry?.payer_key : other)
    && p.creditor_key === (payment ? other : entry?.payer_key));
  const estimate = entry?.stage === "estimate";
  const refund = !!entry?.refund_of;
  const original = entry?.currency !== book.base_currency;
  const blocked = checking || ["entryConflict", "entryUnavailable", "entryGone", "historyFailed", "ledgerEntryUnconfirmed"].includes(failure);
  const hasItemWorkflow = entry?.stage === "itemizing" || !!entry?.items?.length;
  const cancel = () => {
    if (blocked && !checking) {
      setMode("view");
      setEntry(undefined);
      setFailure("");
      setChecked(undefined);
      return;
    }
    setMode(mode === "items" && !hasItemWorkflow ? "edit" : "view");
    if (!blocked) setFailure("");
  };
  async function discard() {
    if (busy || !entry?.can_delete || !estimate || blocked || !writable) return;
    setBusy(true);
    try {
      await api(path + "?version=" + encodeURIComponent(entry.version), "DELETE");
      toast(t("expenseDiscardDone"), { dismissOnAction: true });
      onClose();
      await reload().catch(() => toast(t("entryReloadFailed")));
    } catch (error) {
      recheckRejectedWrite(error);
      setFailure(error instanceof ApiError && error.status === 409 ? "entryConflict" : "entryUnavailable");
    } finally {
      setBusy(false);
    }
  }
  const titles = { view: "entryDetails", edit: "ledgerEditExpense", confirm: "expenseConfirm", items: "expenseItemize", discard: "expenseDiscard" };
  return <Modal title={t(titles[mode])} closeLabel={t("close")} onClose={() => { if (!busy) onClose(); }}>
    <div className="stack ledger-detail">
      {fromRefund && mode === "view" && <button type="button" className="btn sm ghost history-back"
        style={{ alignSelf: "start" }} onClick={() => showSource()}>{t("historyBackRefund")}</button>}
      {checking && <p role="status">{t("loading")}</p>}
      {!checking && blocked && <div className="notice warn entry-sync" role="alert">
        <div>
          {failure === "entryConflict" && latest && <strong className="tnum">
            {t("entryLatest")} · {latest.title[locale]} · <span>{latest.currency} {latest.amount.toFixed(2)}</span>
          </strong>}
          {t(failure)}
        </div>
        {failure === "entryGone" ? <button type="button" className="btn sm" onClick={onClose}>{t("close")}</button>
          : <button type="button" className="btn sm" onClick={refresh}>
            {t(failure === "historyFailed" ? "viewRetry" : "entryRefresh")}
          </button>}
      </div>}
      {!checking && entry && (mode === "view" || mode === "discard") && <>
        <div className="entry-summary">
          <small>{entry.spent_date} · {t(debt ? payment ? "debtRepay" : "debtAdvance"
            : payment ? "ledgerSettlementTag" : refund ? "entryRefund" : `ledgerCat_${entry.category}`)}</small>
          <strong>{entry.title[locale]}</strong>
          {entry.refund_of && <button className="history-source" type="button" onClick={() => showSource(entry.refund_of ?? undefined)}>
            {t("historyViewSource")} #{entry.refund_of} <ChevronRight size={14} />
          </button>}
          <b className="tnum">{estimate && t("expenseApprox")}{entry.currency} {entry.amount.toFixed(2)}</b>
          <ExpenseStatus entry={entry} showNote={false} />
          {entry.estimated_amount != null && <small>{t("expenseRecordedEstimate")} · {entry.estimated_currency ?? entry.currency} {entry.estimated_amount.toFixed(2)}</small>}
          {original && <small className="tnum">{book.base_currency} {entry.amount_base.toFixed(2)} · {t("ledgerFxRate")} {entry.fx_rate_to_base}</small>}
          {!!entry.refunded && <small className="tnum">
            {t("ledgerRefunded")} {entry.currency} {entry.refunded.toFixed(2)} · {t("entryNetCost")} {entry.currency} {((Math.round(entry.amount * 100) - Math.round(entry.refunded * 100)) / 100).toFixed(2)}
          </small>}
        </div>
        <div className="entry-line"><span style={debt ? { flexShrink: 0 } : undefined}>{t(debt ? payment ? "debtRepayer" : "debtCreditor"
          : refund ? "entryRefundTo" : "ledgerPayer")}</span><strong>{people.label(entry.payer_key, entry.payer_name)}</strong></div>
        {debt ? <>
          <div className="entry-line">
            <span style={{ flexShrink: 0 }}>{t(payment ? "debtRecipient" : "debtDebtor")}</span>
            <strong>{other && people.label(other)}</strong>
          </div>
          {pair && <div className="entry-line"><span>{t("debtCurrentBalance")}</span>
            <strong className="tnum">{book.base_currency} {pair.outstanding_base.toFixed(2)}</strong>
          </div>}
        </> : estimate || entry.allocation_pending ? <small className="muted">{t(estimate ? "expenseEstimateHint" : "expenseDeferredHint")}</small>
        : <div className="entry-line"><strong>{t(payment ? "entryRecipient" : refund ? "entryRefundSplit" : entry.refunded ? "entryGrossShares" : "entryParticipantShares")}</strong>
          {!payment && <span className="muted small">{t(`ledgerSplit_${entry.split_mode}`)}</span>}
        </div>}
        {!debt && Object.entries(entry.owed).map(([key, amount]) =>
          <div key={key} className="entry-line">
            <span>{people.label(key)}</span>
            <span className="tnum">{entry.currency} {amount.toFixed(2)}
              {original && memberValue(entry.owed_base, key) != null && <small>{book.base_currency} {entry.owed_base[key].toFixed(2)}</small>}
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
        </> : writable && entry.can_edit ? <div className="entry-actions">
          {estimate ? <button type="button" className="btn primary entry-confirm" disabled={busy || blocked}
            onClick={() => setMode("confirm")}>{t("expenseConfirm")}</button>
          : hasItemWorkflow && <button type="button" className={"btn entry-itemize" + (entry.stage === "itemizing" ? " primary" : "")}
            disabled={busy || blocked} onClick={() => setMode("items")}>{t(entry.items?.length ? "expenseEditItems" : "expenseItemize")}</button>}
          <button type="button" className={"btn" + (estimate || entry.stage === "itemizing" ? "" : " primary")} disabled={busy || blocked} onClick={() => setMode("edit")}>
            <Pencil size={15} /> {t("ledgerEditExpense")}
          </button>
          {estimate && entry.can_delete && <button type="button" className="btn ghost entry-discard" disabled={busy || blocked}
            onClick={() => setMode("discard")}>{t("expenseDiscard")}</button>}
        </div> : <p className="muted small">{t(debt ? "debtDetailsLocked" : refund || entry.refunded || payment ? "entryLocked" : "entryReadOnly")}</p>}
        {mode === "view" && writable && entry.can_refund && onRefund && <button type="button" className="btn sm history-refund"
          disabled={busy || blocked} onClick={() => onRefund(entry)}>{t("ledgerRefund")}</button>}
      </>}
      {entry && mode === "items" && <ItemEditor entry={latest ?? entry} save={save} busy={busy} blocked={blocked} cancel={cancel} />}
      {entry && (mode === "edit" || mode === "confirm") && <EntryEditor book={book} entry={entry} busy={busy}
        itemize={!estimate && !hasItemWorkflow ? () => setMode("items") : undefined}
        blocked={blocked} save={save} cancel={cancel} confirming={mode === "confirm"} />}
      {!checking && failure && !blocked && <div className="notice warn" role="alert">{t(failure)}</div>}
    </div>
  </Modal>;
}

export function RefundModal({ book, entry: original, onClose }: {
  book: LedgerBook; entry: LedgerEntryItem; onClose: () => void;
}) {
  const { drafts, reload, t, locale, toast } = useApp();
  const [entry, setEntry] = useState(original);
  const [amountText, setAmountText] = useState("");
  const [busy, setBusy] = useState(false);
  const [failure, setFailure] = useState("");
  // Keep a failed attempt bound to the exact version the user saw. Only
  // switch to a newer version after explicit review of a rejected request.
  const retry = failure === "ledgerRefundUnknown";
  const path = entryPath(book.id, entry.id);
  const snapshot = path + ":" + (book.history_version ?? "");
  const [checked, setChecked] = useState<{ snapshot: string; data: LedgerEntryItem } | undefined>(() => ({
    snapshot, data: book.entries.find(e => e.id === original.id) ?? original,
  }));
  // A lost receipt must be retried with the *same* payload, including its
  // original balance. In all other cases recheck even off-preview purchases.
  const checking = !busy && !retry && (!failure || failure === "ledgerRefundChanged") && checked?.snapshot !== snapshot;
  useEffect(() => {
    if (!checking) return;
    return observeEntry(path, data => setChecked({ snapshot, data }), denied => {
      setFailure(denied ? "ledgerRefundUnavailable" : "historyFailed");
    });
  }, [path, snapshot, checking]);
  const latest = !busy && !retry && checked?.snapshot === snapshot && checked.data.version !== entry.version
    ? checked.data : undefined;
  const warning = failure || (latest ? "ledgerRefundChanged" : "");
  const blocked = checking || (!!warning && !retry);
  const shown = latest ?? entry;
  const refunded = shown.refunded ?? 0;
  const balance = Number((shown.amount - refunded).toFixed(2));
  const amount = Number(amountText);
  const valid = /^(?:[0-9]+(?:\.[0-9]{1,2})?|\.[0-9]{1,2})$/.test(amountText) && amount > 0 && amount <= balance;
  async function submit() {
    if (!valid || busy || blocked || !entry.can_refund) return;
    setBusy(true);
    try {
      await drafts.creations.submit(path + "/refund", {
        amount, refunded: entry.refunded ?? 0, base_version: entry.version,
      });
      toast(t("ledgerRefundDone"), { dismissOnAction: true });
      onClose();
    } catch (err) {
      if (err instanceof CreationError && err.key === "creationMoved") setFailure(err.key);
      else if (err instanceof ApiError && [403, 404].includes(err.status)) setFailure("ledgerRefundUnavailable");
      else if (err instanceof ApiError && [409, 422].includes(err.status)) {
        setChecked(undefined);
        setFailure("ledgerRefundChanged");
      } else setFailure("ledgerRefundUnknown");
    } finally {
      setBusy(false);
      void reload().catch(() => undefined);
    }
  }
  return <Modal title={t("ledgerRefund")} closeLabel={t("close")} onClose={() => { if (!busy) onClose(); }}>
    <form className="stack" onSubmit={e => { e.preventDefault(); void submit(); }}>
      <div className="ledger-refund-order">
        {checking ? <span role="status">{t("loading")}</span> : (!warning || latest || retry) && <>
          <strong>{t("ledgerRefundFrom")} #{shown.id} · {shown.title[locale]}</strong>
          <span className="small muted">{shown.spent_date} · {ledgerPeople(book.participants, t).label(shown.payer_key, shown.payer_name)} · {shown.currency} {shown.amount.toFixed(2)}</span>
          {!retry && <span className="tnum">{t("ledgerRefunded")} {refunded.toFixed(2)} · {t("ledgerRefundRemaining")} {shown.currency} {balance.toFixed(2)}</span>}
        </>}
      </div>
      {!blocked && <label className="field">{t("ledgerRefundAmount")} · {entry.currency}
        <input type="text" inputMode="decimal" autoFocus required placeholder="0.00" value={amountText} disabled={busy || retry}
          onChange={e => setAmountText(e.target.value.trim().replace(",", "."))} aria-invalid={!!amountText && !valid} />
        {!!amountText && !valid && <span role="alert" className="small">{t("ledgerRefundInvalid")}</span>}
      </label>}
      {warning ? <p role="alert" className="notice warn">{t(warning)}</p> : <p className="small muted">{t("ledgerRefundDesc")}</p>}
      <div className="row-gap wrap end ledger-refund-actions">
        {warning === "historyFailed" && <button type="button" className="btn" onClick={() => setFailure("")}>{t("viewRetry")}</button>}
        {!blocked && !retry && <button type="button" className="btn ghost" disabled={busy} onClick={() => setAmountText(balance.toFixed(2))}>{t("ledgerRefundAll")}</button>}
        <button type="button" className="btn" disabled={busy} onClick={onClose}>{t(warning ? "close" : "cancel")}</button>
        {latest?.can_refund && <button type="button" className="btn primary" onClick={() => {
          setEntry(latest);
          setAmountText("");
          setFailure("");
        }}>{t("ledgerRefundReenter")}</button>}
        {!blocked && <button type="submit" className="btn primary" disabled={busy || !valid}>
          {t(busy ? "ledgerRefundSaving" : retry ? "ledgerRefundRetry" : "ledgerRefund")}
        </button>}
      </div>
    </form>
  </Modal>;
}

const positive = (text: string, decimals: number) => /^(?:\d+\.?\d*|\.\d+)$/.test(text)
  && (text.split(".")[1]?.length ?? 0) <= decimals && +text > 0 && +text <= 100_000_000;
const decimal = (value: string) => value.trim().replace(",", ".");

function EntryEditor({ book, entry, save, cancel, busy, blocked, confirming, itemize }: {
  confirming: boolean;
  itemize?: () => void;
  book: LedgerBook; entry: Entry; save: (patch: Record<string, unknown>) => Promise<void>;
  cancel: () => void; busy: boolean; blocked: boolean;
}) {
  const { t, locale, state } = useApp();
  const people = ledgerPeople(book.participants, t);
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
    Object.fromEntries(book.participants.map(({ member_key: key }) => [key, String(entry.split_mode === "shares" ? memberValue(entry.splits, key) ?? 1 : 1)])));
  const weighted = mode === "exact" || mode === "shares";
  const values = mode === "shares" ? shares : exact;
  const amountFor = (key: string) => memberValue(values, key) ?? "";
  const splits = weighted ? Object.fromEntries(selected.map(key => [key, Number(amountFor(key))])) : {};
  const left = Math.round(+amount * 100) - selected.reduce((sum, key) => sum + Math.round(Number(memberValue(exact, key) || 0) * 100), 0);
  const valid = title.trim() && date && payer && positive(amount, 2) && positive(rate, 12) && +rate <= 1_000_000
    && !belowItems && (unallocated || (selected.length && (!weighted || selected.every(key => positive(amountFor(key), mode === "exact" ? 2 : 4)))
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
        (weighted && splits[key] !== memberValue(mode === "exact" ? entry.owed : entry.splits, key))) ||
      (mode === "exact" && +amount !== entry.amount))) {
    Object.assign(patch, { split_mode: mode, beneficiaries: selected, splits });
  }
  const changed = Object.keys(patch).length > 0;
  const canSave = !!valid && !busy && !blocked && changed;
  return <form className="stack" onSubmit={e => { e.preventDefault(); if (canSave) void save(patch); }}>
    <fieldset className="entry-editor" disabled={busy || blocked}>
      {itemize && <div className="row-gap wrap">
        <button type="button" className="btn sm entry-itemize" disabled={blocked || changed} onClick={itemize}>{t("expenseItemize")}</button>
        <small className="muted">{t(changed ? "expenseItemSaveFirst" : "expenseItemHint")}</small>
      </div>}
      {(confirming || (entry.stage === "itemizing" && !entry.items?.length)) && <>
        <StageChoice value={stage} onChange={setStage} actualOnly />
        {stage === "itemizing" && <small className="muted">{t("expenseItemsHint")}</small>}
      </>}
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
          <DatePill compact value={date} onChange={setDate} ariaLabel={t("ledgerSpentDate")} placeholder={t("datePick")} locale={locale} />
        </div>
        <div className="field">{t("entryCategory")}
          <Select ariaLabel={t("entryCategory")} value={category} onChange={setCategory} options={CATEGORIES.map(cat => ({ value: cat, label: t(`ledgerCat_${cat}`) }))} />
        </div>
        <div className="field">{t("ledgerPayer")}
          <Select wrapLabels ariaLabel={t("ledgerPayer")} value={payer} onChange={setPayer}
            options={book.participants.filter(p => !p.historical || p.member_key === payer)
              .map(p => ({ value: p.member_key, label: people.label(p.member_key) }))} />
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
          .map(({ member_key: key }) => <div className="entry-line" key={key}>
          <label><input type="checkbox" checked={selected.includes(key)} onChange={e =>
            setSelected(e.target.checked ? [...selected, key] : selected.filter(k => k !== key))} /> {people.label(key)}</label>
          {weighted && selected.includes(key) && <input aria-label={people.label(key) + " · " + (mode === "shares" ? t("ledgerSplit_shares") : currency)}
            inputMode="decimal" required value={amountFor(key)} placeholder={mode === "shares" ? t("ledgerSplit_shares") : currency}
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
