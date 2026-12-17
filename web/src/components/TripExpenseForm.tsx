import { ledgerPeople } from "../ledgerPeople";
import { useId, useLayoutEffect, useRef, useState, type FormEvent, type ReactNode } from "react";
import { ApiError } from "../api";
import { useApp } from "../ctx";
import { CreationError, writeWithReceipt } from "../creation";
import { requestId } from "../ledgerFields";
import type { LedgerBook, TripTraveler } from "../types";
import { DatePill, Select } from "../ui";
import { ExpenseOptions, useExpenseOptions, type ExpenseOptionDraft } from "./ExpenseWorkflow";

type Receipt = "saved" | "entryInvalid" | "creationMoved" | "creationUnconfirmed" | "ledgerDraftRetry" | "expenseDraftMembersChanged" | "readOnly" | "actionFailed" | "discarded";

interface TripDraft {
  title: string;
  amount: string;
  category: string;
  currency: string;
  payer: string;
  split: string[];
  date: string;
  members: string;
  options?: ExpenseOptionDraft;
  request?: { book: number; entry: object; id: string; order: string[] };
  legacyOrder?: string[];
  savedId?: number;
  saving?: Promise<Receipt>;
}

export type ImportedReceipt = {
  title: string; category: string; amount: number | null; currency: string | null; spent_date?: string | null;
};

// Keyed by user and trip. Initialize before the first paint, including on search jumps.
export function TripExpenseForm({ tripId, roster, linked: available, onSaved, imported }: {
  tripId: number; roster: TripTraveler[]; linked?: LedgerBook;
  onSaved: (id: number, ledgerEntry: boolean) => void;
  imported?: { initial: ImportedReceipt; store: Map<number, unknown>; busy: (saving: boolean) => void };
}) {
  const { drafts, state, locale, t, toast, reload, offline } = useApp();
  const formId = useId();
  const store = imported?.store ?? drafts.trip;
  const [error, setError] = useState("");
  const saved = useRef(store.get(tripId) as TripDraft | undefined);
  // A book can appear on the next refresh after an old-style expense was
  // committed. Keep that draft on its original endpoint until confirmed.
  const [legacyPending, setLegacyPending] = useState(!!saved.current?.legacyOrder);
  const linked = legacyPending ? undefined : available;
  const people = roster.length ? roster : [state.user];
  const labels = ledgerPeople(available?.participants ?? [], t, roster);
  const payerOptions = people.map(m => ({ value: m.username, label: labels.label(m.username, m.display_name) }));
  // Reserve the row before opening the picker so changing the payer never moves Submit.
  const widePayer = payerOptions.some(p => p.label.replace(/[^\x00-\x7f]/g, "xx").length > 10);
  const keys = people.map(m => m.username);
  const members = JSON.stringify([linked?.id, keys.slice().sort().map(key => {
    const person = linked?.participants.find(p => !p.historical && p.member_key === key);
    return [key, person?.id, person?.user_id];
  })]);
  const blank: TripDraft = {
    title: "", amount: "", currency: "JPY", category: "dining", payer: state.user.username.toLowerCase(),
    date: state.today, members, split: [],
  };
  const [draft, setDraft] = useState<TripDraft>(() => saved.current ?? (imported ? {
    ...blank, title: imported.initial.title, category: imported.initial.category,
    amount: imported.initial.amount?.toFixed(2) ?? "", currency: imported.initial.currency ?? "",
    date: imported.initial.spent_date || state.today,
  } : blank));
  const options = useExpenseOptions(roster.length > 1, draft.options);
  const { stage, defer, note, expanded } = options.snapshot;
  const saving = draft.saving;
  const dirty = !!(draft.title || draft.amount || draft.request || draft.split.length || draft.category !== blank.category
    || draft.payer !== blank.payer || draft.currency !== blank.currency || draft.date !== blank.date
    || stage !== "posted" || defer !== undefined || note || expanded);
  // Keep the exact attempted body (including locale-derived labels, split
  // order and member IDs) until the outcome is known or the user unlocks it.
  const pending = draft.request;
  const locked = !!saving || !!pending;
  const review = !pending && dirty && draft.members !== members;
  const payer = keys.includes(draft.payer) ? draft.payer : keys.includes(blank.payer) ? blank.payer : keys[0];
  const split = draft.split.filter(key => keys.includes(key));
  const amount = Number(draft.amount);
  const title = options.title(draft.title);
  const canSave = !saving && !offline && !review && (pending ? pending.book === linked?.id : !!title && !!draft.currency && Number.isFinite(amount) && amount > 0 && amount <= 10000000 && Math.abs(amount * 100 - Math.round(amount * 100)) < 1e-6);

  // Keep only edited forms in this session. Never persist notes or amounts in browser storage.
  useLayoutEffect(() => {
    if (saving) return;
    if (!dirty) {
      if (store.get(tripId) === saved.current) store.delete(tripId);
      saved.current = undefined;
      if (legacyPending) setLegacyPending(false);
      if (draft.members !== members) setDraft(blank);
      return;
    }
    saved.current = { ...draft, options: { stage, defer, note, expanded } };
    store.set(tripId, saved.current);
  }, [draft, saving, dirty, stage, defer, note, expanded, members, tripId, store]);

  // Remounting a sending form subscribes to its original request, never a second POST.
  useLayoutEffect(() => {
    if (!saving) return;
    let mounted = true;
    saving.then(result => {
      if (!mounted || result === "discarded") return;
      imported?.busy(false);
      if (result === "saved") {
        setLegacyPending(false);
        setDraft(blank);
        options.reset();
        onSaved(draft.savedId!, !!linked);
        toast(t(options.estimate ? "expenseEstimateSaved" : "ledgerSavedToast"), { dismissOnAction: true });
      } else {
        setDraft({ ...draft, saving: undefined });
        if (imported) setError(t(result));
        else toast(t(result), { dismissOnAction: true });
      }
    });
    return () => { mounted = false; };
  }, [saving]);

  function edit(change: Partial<TripDraft>) {
    if (!saving) { setError(""); setDraft(prev => ({ ...prev, ...change })); }
  }

  function submit(event: FormEvent) {
    event.preventDefault();
    if (!canSave || (store.get(tripId) as TripDraft | undefined)?.saving) return;
    // The server receipt digest includes array order, even for the same people.
    const order = draft.request?.order ?? draft.legacyOrder;
    const all = order && order.length === keys.length && order.every(k => keys.includes(k)) ? order : keys;
    const body = {
      amount, currency: draft.currency, category: draft.category, title,
      beneficiaries: options.deferred ? [] : split.length ? split : all,
    };
    const retry = { ...draft, legacyOrder: linked ? undefined : all, options: options.snapshot };
    let post: Promise<{ id: number | string }>;
    if (linked) {
      const participant_ids = Object.fromEntries(linked.participants.filter(p => !p.historical).map(p => [p.member_key, p.id]));
      const entry = { ...body, payer_key: payer, spent_date: draft.date, ...options.payload, participant_ids };
      const request = retry.request = pending ?? { book: linked.id, entry, id: requestId(), order: all };
      post = writeWithReceipt(`/api/ledgers/${linked.id}/entries`, request.entry, request.id, async prior => {
        request.id = prior;
        return store.get(tripId) === sending;
      });
    } else {
      setLegacyPending(true);
      post = drafts.creations.submit(`/api/trips/${tripId}/expenses`, { ...body, payer });
    }
    const sending: TripDraft = { ...retry };
    imported?.busy(true);
    setError("");
    sending.saving = post.then<Receipt, Receipt>(async result => {
      if (store.get(tripId) !== sending) return "discarded";
      store.delete(tripId);
      sending.savedId = Number(result.id);
      const refresh = reload().catch(() => toast(t("entryReloadFailed")));
      if (imported) await refresh;
      return "saved";
    }, async error => {
      if (store.get(tripId) !== sending) return "discarded";
      if ((error instanceof CreationError && error.key === "creationMoved") ||
          (error instanceof ApiError && error.status !== 408 && error.status >= 400 && error.status < 500)) {
        retry.request = undefined;
        sending.request = undefined;
      }
      store.set(tripId, retry);
      if (error instanceof CreationError) return error.key;
      if (error instanceof ApiError && error.status === 409 && error.message === "ledger participants changed") {
        await reload();
        return "expenseDraftMembersChanged";
      }
      if (error instanceof ApiError && error.status === 422) return "entryInvalid";
      if (error instanceof ApiError && error.status === 403) return "readOnly";
      return linked ? "ledgerDraftRetry" : "actionFailed";
    });
    store.set(tripId, sending);
    setDraft(sending);
  }

  const field = (label: string, input: ReactNode) => imported
    ? <div className="quick-expense-field"><span>{label}</span>{input}</div> : input;

  return <section className={imported ? "stack quick-expense-fields" : "card pad stack"}>
    {pending && !saving && <div className="workflow-hint" role="status">
      <span>{t("ledgerDraftRetry")}</span>
      <button type="button" className="btn sm" onClick={() => edit({ request: undefined })}>{t("ledgerDraftUnlock")}</button>
    </div>}
    {linked && <ExpenseOptions options={options} disabled={locked} />}
    {review && <div className="notice warn row-gap" role="alert">
      <span className="grow">{t("expenseDraftMembersChanged")}</span>
      <button type="button" className="btn sm" disabled={locked}
        onClick={() => edit({ members, payer, split })}>{t("expenseDraftCheck")}</button>
    </div>}
    <form id={formId} className="expense-form" data-wide-payer={widePayer || undefined} onSubmit={submit}>
      {field(t("ledgerItemTitle"), <input value={draft.title} onChange={(e) => edit({ title: e.target.value })} placeholder={t("expenseTitlePh")} aria-label={t("expenseTitlePh")} maxLength={100} required={options.stage === "posted"} disabled={locked} />)}
      {field(t("expenseAmount"), <input type="number" inputMode="decimal" step="0.01" min="0.01" max="10000000" value={draft.amount} onChange={(e) => edit({ amount: e.target.value })} placeholder={imported ? t("expenseAmount") : "12000"} aria-label={t("expenseAmount")} required disabled={locked} />)}
      {field(t("expenseCurrency"), <Select ariaLabel={t("expenseCurrency")} value={draft.currency} onChange={currency => edit({ currency })} disabled={locked} options={[...(!draft.currency ? [{ value: "", label: t("expenseCurrency") }] : []),
        ...["JPY", "CNY", "USD", "EUR", "GBP", "HKD", "SGD"].map((c) => ({ value: c, label: c }))]} />)}
      {field(t("expenseCategory"), <Select ariaLabel={t("expenseCategory")} value={draft.category} onChange={category => edit({ category })} disabled={locked} options={[
        { value: "dining", label: t("expCat_dining") },
        { value: "transit", label: t("expCat_transit") },
        { value: "stay", label: t("expCat_stay") },
        { value: "tickets", label: t("expCat_tickets") },
        { value: "shopping", label: t("expCat_shopping") },
        { value: "other", label: t("expCat_other") },
      ]} />)}
      {field(t("expensePayer"), <Select wrapLabels ariaLabel={t("expensePayer")} value={payer} onChange={payer => edit({ payer })} disabled={locked} options={payerOptions} />)}
      {!imported && <button className="btn primary" disabled={!canSave}>{pending ? t("inputRetrySave") : options.action("addExpense")}</button>}
    </form>
    {linked && <div className="row-gap">
      {imported && <span className="small muted">{t("ledgerSpentDate")}</span>}
      <DatePill value={draft.date} readOnly={locked} onChange={date => edit({ date })} ariaLabel={t("ledgerSpentDate")} placeholder={t("datePick")} locale={locale} />
    </div>}
    {roster.length > 1 && !options.deferred && (
      <details className="trip-expense-advanced">
        <summary>{t("tripPayerSplit")} · {split.length
          ? roster.filter((m) => split.includes(m.username)).map((m) => labels.label(m.username)).join(", ")
          : t("expenseSplitAll")}</summary>
        <div className="chips">
          {roster.map((m) => {
            const active = split.includes(m.username);
            return (
              <button
                key={m.username}
                type="button"
                className="chip pick" disabled={locked}
                data-on={active} aria-pressed={active}
                onClick={() => edit({ split: active ? split.filter(x => x !== m.username) : [...split, m.username] })}
              >
                {labels.label(m.username)}
              </button>
            );
          })}
          {split.length > 0 && (
            <button type="button" className="btn ghost sm" disabled={locked} onClick={() => edit({ split: [] })}>{t("expenseSplitAll")}</button>
          )}
        </div>
      </details>
    )}
    {imported && <>
      {!draft.amount || !draft.currency ? <small className="muted">{t("quickFillAmount")}</small> : null}
      {(offline || error) && <p className="notice warn small" role="alert">{offline ? t("offlineBadge") : error}</p>}
      <button form={formId} type="submit" className="btn primary" disabled={!canSave} aria-busy={!!saving}>
        {saving ? t("quickReceiptSaving") : pending ? t("inputRetrySave") : options.action("addExpense")}
      </button>
    </>}
  </section>;
}
