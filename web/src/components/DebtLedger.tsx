import { ledgerPeople } from "../ledgerPeople";
import { CreationError } from "../creation";
import { useEffect, useLayoutEffect, useState } from "react";
import { api, ApiError } from "../api";
import { useApp } from "../ctx";
import type { DebtSummary, LedgerBook, LedgerEntryItem, Locale, PublicLedgerData } from "../types";
import { DatePill, Modal, Select } from "../ui";
import { LedgerHistory } from "./LedgerHistory";
import { EntryLink } from "./LedgerEntryDetails";
import { useExpenseDeletion } from "./useExpenseDeletion";

type Translate = (key: string, vars?: Record<string, string | number>) => string;
type Mode = LedgerEntryItem["entry_type"];
type Props = { book: LedgerBook | PublicLedgerData; t: Translate; locale: Locale };

function namesFor(book: Props["book"], t: Translate) {
  if ("is_owner" in book) return ledgerPeople(book.participants, t).label;
  const publicNames = new Map(book.participants.map(p => [p.member_key, p.display_name]));
  return (key: string, fallback = key) => publicNames.get(key) ?? fallback;
}

function money(value: number, currency: string, locale: Locale) {
  return currency + " " + value.toLocaleString(locale === "zh" ? "zh-CN" : "en-US", {
    minimumFractionDigits: 2, maximumFractionDigits: 2,
  });
}

function DebtBalances({ book, t, locale, summary }: Props & { summary: DebtSummary }) {
  const label = namesFor(book, t);
  return (
    <>
      <div className="debt-total-grid">
        {([["debtAdvanced", summary.advanced_base], ["debtRepaid", summary.repaid_base], ["debtOutstanding", summary.outstanding_base]] as const).map(([label, value]) => (
          <div className="ledger-kpi-card" key={label}>
            <span className="ledger-kpi-label">{t(label)}</span>
            <strong className="ledger-kpi-value tnum">{money(value, book.base_currency, locale)}</strong>
          </div>
        ))}
      </div>
      {summary.pairs.length > 0 && <div className="ledger-balance-list">
        {summary.pairs.map((pair) => (
          <div className="ledger-balance-row" key={pair.debtor_key + "/" + pair.creditor_key}>
            <strong style={{ overflowWrap: "anywhere" }}>{t(pair.outstanding_base > 0 ? "debtPair" : "debtPairFull", {
              debtor: label(pair.debtor_key), creditor: label(pair.creditor_key),
            })}</strong>
            <span className="tnum" style={{ flexShrink: 0 }}>{money(pair.outstanding_base, book.base_currency, locale)}</span>
          </div>
        ))}
      </div>}
    </>
  );
}

export function DebtLedgerDetails({ book, t, locale, onOpen, onDelete, removing, historyBook }: Props & {
  historyBook?: LedgerBook;
  removing?: boolean;
  onOpen?: (id: number) => void; onDelete?: (entry: LedgerEntryItem) => void;
}) {
  const label = namesFor(book, t);
  const rows = (entries: typeof book.entries) => (
      <div className="ledger-entry-list">
        {entries.map((entry) => {
          const other = entry.beneficiaries[0];
          return (
            <div className="ledger-entry-row" key={entry.id}>
              <div className="ledger-entry-main">
                <div className="ledger-entry-title">
                  <span className="badge">{t(entry.entry_type === "settlement" ? "debtRepay" : "debtAdvance")}</span>
                  {onOpen ? <EntryLink title={entry.title[locale]} onOpen={() => onOpen(entry.id)} /> : <strong>{entry.title[locale]}</strong>}
                </div>
                <span>{t(entry.entry_type === "settlement" ? "debtRepaymentFlow" : "debtAdvanceFlow", {
                  from: label(entry.payer_key, entry.payer_name), to: label(other),
                })}</span>
                <small className="muted">{entry.spent_date}{"note" in entry && entry.note ? " · " + entry.note : ""}</small>
              </div>
              <div className="ledger-entry-amt">
                <strong className="tnum">{money(entry.amount_base, book.base_currency, locale)}</strong>
                {entry.currency !== book.base_currency && <small>{money(entry.amount, entry.currency, locale)}</small>}
                {onDelete && "can_delete" in entry && entry.can_delete && <div className="ledger-entry-actions">
                  <button className="btn ghost sm" type="button" disabled={removing} onClick={() => onDelete(entry)}>{t("delete")}</button>
                </div>}
              </div>
            </div>
          );
        })}
      </div>
  );
  return historyBook ? <LedgerHistory book={historyBook}>{rows}</LedgerHistory> : (
    <section className="ledger-panel">
      <h3 className="ledger-panel-title">{t("debtHistory")}</h3>
      {!book.entries.length && <p className="small muted">{t("debtEmpty")}</p>}
      {rows(book.entries)}
    </section>
  );
}

export function DebtGuest({ book, t, locale }: Props) {
  return (
    <>
      <h2 className="ledger-panel-title">{t("ledgerKind_debt")}</h2>
      {book.debt_summary && <DebtBalances book={book} t={t} locale={locale} summary={book.debt_summary} />}
      <DebtLedgerDetails book={book} t={t} locale={locale} />
      <p className="small muted">{t("debtGuestReadOnly")} <a href="/#ledger">{t("signIn")}</a></p>
    </>
  );
}

type Party = Pick<LedgerBook["participants"][number], "member_key" | "display_name" | "id">;
function debtSelection(book: LedgerBook, mode: Mode, me: number, payerId?: number, recipientId?: number) {
  const repay = mode === "settlement";
  const open = book.debt_summary?.pairs.filter(p => p.outstanding_base > 0) ?? [];
  const people = book.participants.filter(p => !p.historical);
  const payers = people.filter(p => !repay || open.some(pair => pair.debtor_key === p.member_key));
  const from = payers.find(p => p.id === payerId) ?? payers.find(p => p.user_id === me) ?? payers[0];
  const recipients = people.filter(p => p.id !== from?.id && (!repay || open.some(pair =>
    pair.debtor_key === from?.member_key && pair.creditor_key === p.member_key)));
  const to = recipients.find(p => p.id === recipientId) ?? recipients[0];
  const pair = book.debt_summary?.pairs.find(p => p.debtor_key === (repay ? from : to)?.member_key &&
    p.creditor_key === (repay ? to : from)?.member_key);
  return {
    payers, recipients,
    selection: from && to ? {
      from, to, currency: book.base_currency,
      remaining: pair?.outstanding_base ?? 0,
      check: { payer_id: from.id, recipient_id: to.id, advanced_base: pair?.advanced_base ?? 0, repaid_base: pair?.repaid_base ?? 0 },
    } : undefined,
  };
}

interface DebtDraft {
  mode: Mode;
  amount: string;
  title: string;
  date: string;
  selection?: ReturnType<typeof debtSelection>["selection"];
  pending?: object;
  saving?: boolean;
  error?: string;
}

interface DebtSlot {
  value: DebtDraft;
  publish?: (value: DebtDraft) => void;
}

function DebtForm({ book }: { book: LedgerBook }) {
  const { drafts, t, state, locale, reload, toast, offline } = useApp();
  const label = namesFor(book, t);
  const store = drafts.debt;
  const blank = (mode: Mode): DebtDraft => ({ mode, amount: "", title: "", date: state.today });
  const [slot] = useState<DebtSlot>(() => (store.get(book.id) as DebtSlot | undefined) ?? { value: blank("expense") });
  const [draft, setDraft] = useState(slot.value);
  useLayoutEffect(() => {
    slot.publish = setDraft;
    return () => { delete slot.publish; };
  }, [slot]);

  function put(next: DebtDraft) {
    if (!slot.publish && store.get(book.id) !== slot) return;
    slot.value = next;
    if (next.amount || next.title || next.saving || next.pending || next.date !== state.today) store.set(book.id, slot);
    else store.delete(book.id);
    slot.publish?.(next);
  }

  const { mode, amount, title, date, pending, saving, error } = draft;
  const repay = mode === "settlement";
  const select = (a?: number, b?: number) => debtSelection(book, mode, state.user.id, a, b);
  const { payers, recipients, selection: live } = select(draft.selection?.from.id, draft.selection?.to.id);
  // Pin both sides as soon as editing starts. A disappearing debtor must never
  // pass their amount or description to the next outstanding pair.
  const selected = draft.selection ?? live;
  const changedPair = selected?.from.id !== live?.from.id || selected?.to.id !== live?.to.id ||
    selected?.currency !== live?.currency;
  const changed = changedPair || selected?.check.advanced_base !== live?.check.advanced_base ||
    selected?.check.repaid_base !== live?.check.repaid_base;
  const review = !pending && (changed || error === "debtStale");
  const locked = !!pending || review;
  const badAmount = !/^\d+(?:\.\d{1,2})?$/.test(amount) || Number(amount) <= 0 || Number(amount) > 100_000_000;
  const overpaid = repay && !badAmount && Number(amount) > (selected?.remaining ?? 0);
  const edit = (change: Partial<DebtDraft>) => {
    if (!locked) put({ ...draft, selection: selected, error: undefined, ...change });
  };

  async function save(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (offline || slot.value.saving || review || !selected || badAmount || overpaid || !date) return;
    const entry = pending ?? {
      entry_type: mode, payer_key: selected.from.member_key, beneficiaries: [selected.to.member_key],
      amount: Number(amount), currency: selected.currency, fx_rate_to_base: 1, split_mode: "reimburse",
      title: title.trim() || t(repay ? "debtRepay" : "debtAdvance"), spent_date: date, debt_context: selected.check,
    };
    put({ ...draft, selection: selected, pending: entry, saving: true, error: undefined });
    try {
      await drafts.creations.submit(`/api/ledgers/${book.id}/entries`, entry);
    } catch (e) {
      const key = e instanceof CreationError ? e.key : e instanceof ApiError && e.status === 403 ? "readOnly"
        : e instanceof ApiError && e.status === 409 ? "debtStale"
        : e instanceof ApiError && e.status === 422 ? "entryInvalid" : "actionFailed";
      put({ ...draft, pending: key === "creationUnconfirmed" ? entry : undefined, error: key });
      if (key === "debtStale") await reload().catch(() => {});
      return;
    }
    // A failed refresh after a confirmed write is never a failed repayment.
    put(blank(mode));
    toast(t("ledgerSavedToast"), { dismissOnAction: true });
    await reload().catch(() => toast(t("entryReloadFailed")));
  }

  function choices(people: Party[], current: Party) {
    return (locked ? [current] : people).map(p => ({ value: String(p.id), label: label(p.member_key, p.display_name) }));
  }

  return <form className="ledger-panel" onSubmit={save}>
    <div className="ledger-chip-row">
      {(["expense", "settlement"] as const).map(kind =>
        <button type="button" className={`ledger-chip${mode === kind ? " is-active" : ""}`} key={kind}
          disabled={!!pending} aria-pressed={mode === kind} onClick={() => { if (kind !== mode) put(blank(kind)); }}>
          {t(kind === "expense" ? "debtRecordAdvance" : "debtRecordRepay")}
        </button>)}
    </div>
    {!selected ? <p className="small muted">{t(book.participants.length < 2 ? "debtNeedMember" : "debtNoRepay")}</p> :
      <><div className="ledger-form-grid">
        <div className="ledger-field"><span>{t(repay ? "debtRepayer" : "debtCreditor")}</span>
          <Select wrapLabels ariaLabel={t(repay ? "debtRepayer" : "debtCreditor")} value={String(selected.from.id)}
            disabled={locked} onChange={value => edit({ selection: select(Number(value)).selection, amount: "" })}
            options={choices(payers, selected.from)} />
        </div>
        <div className="ledger-field"><span>{t(repay ? "debtRecipient" : "debtDebtor")}</span>
          <Select wrapLabels ariaLabel={t(repay ? "debtRecipient" : "debtDebtor")} value={String(selected.to.id)}
            disabled={locked} onChange={value => edit({ selection: select(selected.from.id, Number(value)).selection, amount: "" })}
            options={choices(recipients, selected.to)} />
        </div>
        <label className="ledger-field">{t("ledgerAmount")} ({selected.currency})
          <input type="number" inputMode="decimal" step="0.01" min="0.01" max={repay ? selected.remaining : 100_000_000}
            required disabled={locked} value={amount} onChange={e => edit({ amount: e.target.value })} />
        </label>
        <div className="ledger-field"><span>{t("debtAmountDate")}</span>
          <DatePill readOnly={locked} value={date} onChange={next => edit({ date: next })}
            ariaLabel={t("debtAmountDate")} placeholder={t("datePick")} locale={locale} />
        </div>
        <label className="ledger-field span-2">{t("debtDescription")}
          <input maxLength={100} disabled={locked} value={title} onChange={e => edit({ title: e.target.value })} />
        </label>
      </div>
      {review ? <div className="workflow-hint" role="alert">
        <span>{changedPair ? t("debtPairChanged") : changed && live ?
          t("debtBalanceChanged", { amount: money(live.remaining, live.currency, locale) }) : t("debtStale")}</span>
        <button type="button" className="btn sm" onClick={() => {
          if (changedPair) put(blank(mode));
          else if (changed) put({ ...draft, selection: live, error: undefined });
          else void reload().then(() => put({ ...draft, error: undefined })).catch(() => toast(t("actionFailed")));
        }}>{t(changedPair ? "debtStartOver" : changed ? "debtReviewBalance" : "debtRefresh")}</button>
      </div> : <>
        {error && <p role="alert" className="small">{t(error)}</p>}
        {amount && (badAmount || overpaid) && <p role="alert" className="small">{t(overpaid ? "debtOverpaid" : "debtBadAmount")}</p>}
        <div className="row-gap wrap">
          {repay && !pending && <button type="button" className="btn sm" onClick={() => edit({ amount: selected.remaining.toFixed(2) })}>
            {t("debtAll")} · {money(selected.remaining, selected.currency, locale)}
          </button>}
          {pending && !saving && <button type="button" className="btn sm" onClick={() => put(blank(mode))}>{t("debtDiscard")}</button>}
          <button className="btn primary" type="submit" disabled={offline || saving || badAmount || overpaid || !date}>
            {t(saving ? "searchSaving" : pending ? "inputRetrySave" : repay ? "debtSaveRepay" : "debtSaveAdvance")}
          </button>
        </div>
      </>}
    </>}
  </form>;
}

export function DebtLedger({ book, onMembers, onOpen }: { book: LedgerBook; onMembers: () => void; onOpen: (id: number) => void }) {
  const { t, state, locale, reload, toast, offline } = useApp();
  const [busy, setBusy] = useState(false);
  const { removing, removeExpense } = useExpenseDeletion();
  const [switchBack, setSwitchBack] = useState(false);
  const [switchError, setSwitchError] = useState("");
  const myRole = book.participants.find((p) => p.user_id === state.user.id)?.role;
  const canWrite = book.is_owner || myRole === "editor";

  return (
    <>
      <div className="ledger-panel-head">
        <h2 className="ledger-panel-title">{t("ledgerKind_debt")}</h2>
        <div className="row-gap wrap">
          {book.is_owner && !book.project_id && <button type="button" className="btn sm" disabled={offline} onClick={() => setSwitchBack(true)}>{t("debtToShared")}</button>}
          <a className="btn sm" href={`/api/ledgers/${book.id}/export.csv`} download>{t("ledgerExportCsv")}</a>
          <button type="button" className="btn sm" onClick={onMembers}>{t("ledgerMembersShare")}</button>
        </div>
      </div>
      {book.debt_summary && <DebtBalances book={book} t={t} locale={locale} summary={book.debt_summary} />}
      {canWrite && <DebtForm book={book} />}
      <DebtLedgerDetails book={book} historyBook={book} t={t} locale={locale} onOpen={onOpen} removing={removing}
        onDelete={canWrite ? entry => void removeExpense(
          `/api/ledgers/${book.id}/entries/${entry.id}`, entry.version, "debtDeleteLinked",
        ) : undefined} />
      {switchBack && <Modal title={t("debtToShared")} closeLabel={t("close")} onClose={() => { if (!busy) setSwitchBack(false); }}>
        <div className="stack"><p>{t("debtToSharedHint")}</p>{switchError && <p role="alert">{switchError}</p>}
          <div className="row-gap wrap"><button type="button" className="btn" disabled={busy} onClick={() => setSwitchBack(false)}>{t("cancel")}</button>
            <button type="button" className="btn primary" disabled={busy || offline} onClick={async () => {
              setBusy(true); setSwitchError("");
              try { await api(`/api/ledgers/${book.id}/shared-conversion`, "POST"); setSwitchBack(false); await reload(); toast(t("debtToSharedDone")); }
              catch (e) { setSwitchError(e instanceof ApiError ? e.message : t("actionFailed")); } finally { setBusy(false); }
            }}>{t("debtToShared")}</button></div>
        </div>
      </Modal>}
    </>
  );
}

interface Choice { entry_type: Mode | ""; counterparty_key: string; }
interface Preview { debt_summary: DebtSummary; preview_token: string; }

export function DebtConversion({ book, onClose }: { book: LedgerBook; onClose: () => void }) {
  const { t, locale, reload } = useApp();
  const label = namesFor(book, t);
  const [entries, setEntries] = useState<LedgerEntryItem[] | null>(null);
  const [choices, setChoices] = useState<Record<number, Choice>>({});
  const [preview, setPreview] = useState<Preview | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [revision, setRevision] = useState(0);

  useEffect(() => {
    let active = true;
    setEntries(null);
    api<{ entries: LedgerEntryItem[] }>(`/api/ledgers/${book.id}/conversion-entries`)
      .then((result) => { if (active) setEntries(result.entries); })
      .catch((e) => { if (active) setError(e instanceof ApiError ? e.message : t("actionFailed")); });
    return () => { active = false; };
  }, [book.id, revision, t]);

  function update(id: number, value: Partial<Choice>) {
    setPreview(null); setError("");
    setChoices((old) => ({ ...old, [id]: { ...(old[id] ?? { entry_type: "", counterparty_key: "" }), ...value } }));
  }

  async function submit() {
    if (!entries || busy) return;
    setBusy(true); setError("");
    try {
      const result = await api<Preview>(`/api/ledgers/${book.id}/debt-conversion`, "POST", {
        entries: entries.map((entry) => ({ entry_id: entry.id, ...choices[entry.id] })),
        confirm: !!preview, ...(preview ? { preview_token: preview.preview_token } : {}),
      });
      if (preview) { onClose(); await reload(); } else setPreview(result);
    } catch (e) {
      setPreview(null);
      if (e instanceof ApiError && e.status === 409) {
        setChoices({}); setRevision((n) => n + 1); setError(t("debtStale"));
      } else setError(e instanceof ApiError ? e.message : t("actionFailed"));
    } finally { setBusy(false); }
  }

  const ready = entries && entries.every((entry) => choices[entry.id]?.entry_type && choices[entry.id]?.counterparty_key);
  return (
    <Modal title={t("debtConvert")} closeLabel={t("close")} onClose={() => { if (!busy) onClose(); }}>
      <div className="stack">
        <p className="muted small">{t("debtPreviewHint")}</p>
        {entries === null && !error && <p role="status">{t("loading")}</p>}
        {entries?.length === 0 && <p>{t("debtNoEntriesToConvert")}</p>}
        {entries?.map((entry) => {
          const choice = choices[entry.id];
          return <div className="ledger-panel debt-conversion-entry" key={entry.id}>
            <strong>{entry.title[locale]}</strong>
            <small>{entry.spent_date} · {label(entry.payer_key, entry.payer_name)} · {money(entry.amount, entry.currency, locale)}
              {entry.currency !== book.base_currency && " · " + money(entry.amount_base, book.base_currency, locale)}</small>
            <div className="ledger-form-grid">
              <div className="ledger-field"><span>{t("debtChooseType")}</span>
                <Select ariaLabel={t("debtChooseType")} value={choice?.entry_type || ""} disabled={busy}
                  onChange={(value) => update(entry.id, { entry_type: value as Mode | "", counterparty_key: "" })}
                  options={[{ value: "", label: t("debtChooseType") }, { value: "expense", label: t("debtAdvance") }, { value: "settlement", label: t("debtRepay") }]} />
              </div>
              <div className="ledger-field"><span>{t(choice?.entry_type === "settlement" ? "debtRecipient" : "debtDebtor")}</span>
                <Select wrapLabels ariaLabel={t(choice?.entry_type === "settlement" ? "debtRecipient" : "debtDebtor")} value={choice?.counterparty_key || ""}
                  disabled={busy || !choice?.entry_type} onChange={(value) => update(entry.id, { counterparty_key: value })}
                  options={[{ value: "", label: t("debtChoosePerson") }, ...book.participants.filter((p) => !p.historical && p.member_key !== entry.payer_key)
                    .map((p) => ({ value: p.member_key, label: label(p.member_key, p.display_name) }))]} />
              </div>
            </div>
            {choice?.counterparty_key && <span className="small">{t(choice.entry_type === "settlement" ? "debtRepaymentFlow" : "debtAdvanceFlow", {
              from: label(entry.payer_key, entry.payer_name), to: label(choice.counterparty_key),
            })}</span>}
          </div>;
        })}
        {preview && <><h3>{t("debtPreviewReady")}</h3><DebtBalances book={book} t={t} locale={locale} summary={preview.debt_summary} /></>}
        {error && <p role="alert">{error}</p>}
        <div className="row-gap end">
          <button type="button" className="btn" disabled={busy} onClick={onClose}>{t("cancel")}</button>
          <button type="button" className="btn primary" disabled={!ready || busy} onClick={() => void submit()}>{t(preview ? "debtConfirm" : "debtPreview")}</button>
        </div>
      </div>
    </Modal>
  );
}
