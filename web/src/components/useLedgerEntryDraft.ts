import { useLayoutEffect, useState } from "react";
import { useApp } from "../ctx";
import { memberValue } from "../ledgerPeople";
import { computeCross, canWriteLedger } from "../ledgerFields";
import { dropLedgerTab, hasLedgerTab, keepLedgerTab, readLedgerTab } from "../ledgerTab";
import { checkSave, forgetSave } from "../saveRecovery";
import { isTemporaryDevice } from "../devicePrivacy";
import type { LedgerBook, LedgerDraft, LedgerSplitMode } from "../types";
import { useExpenseOptions, type ExpenseOptionDraft } from "./ExpenseWorkflow";

type Recognition = { text: string } & (
  | { state: "reading"; controller: AbortController }
  | { state: "failed"; message: string; file?: File; retry: boolean }
  | { state: "offer" | "applied"; draft: LedgerDraft }
);

export interface EntryDraft {
  tab?: "writing" | "saved" | "error";
  restored?: boolean;
  title: string;
  amount: string;
  currency: string;
  fxInput: string;
  fxManual?: boolean;
  category: string;
  payerKey: string;
  beneficiaries: string[];
  splitMode: LedgerSplitMode;
  splits: Record<string, string>;
  spentDate: string;
  options: ExpenseOptionDraft;
  recognition?: Recognition;
  pending?: { fingerprint: string; id: string; defaultTitle?: string; reviewed?: boolean };
  busy?: "parse" | "save" | "restore" | "check";
  members: Record<string, number>;
  review: boolean | "recognition";
}

// A detached request can finish while this form is off screen, or after
// returning to the same book. Notify only the currently mounted editor.
export interface EntrySlot {
  value: EntryDraft;
  publish?: (next: EntryDraft, reset: boolean) => void;
}

function fresh(book: LedgerBook, username: string, today: string): EntryDraft {
  const active = book.participants.filter(p => !p.historical);
  const keys = active.map(p => p.member_key);
  return {
    title: "", amount: "", currency: book.base_currency, fxInput: "1", category: "dining",
    spentDate: today, payerKey: keys.includes(username) ? username : keys[0] ?? "",
    beneficiaries: keys, splitMode: "equal", splits: Object.fromEntries(keys.map(k => [k, "1"])),
    options: { stage: "posted", note: "", expanded: false },
    members: Object.fromEntries(active.map(p => [p.member_key, p.id])), review: false,
  };
}

/** Memory by default. Only an explicit choice seals the current form for a tab refresh. */
export function useLedgerEntryDraft(book: LedgerBook) {
  const { drafts: { ledger }, state, t, b, toast, reload, offline } = useApp();
  const uid = state.user.id;
  const writable = book.kind !== "debt" && canWriteLedger(book, state);
  const temporary = isTemporaryDevice();
  const empty = () => fresh(book, state.user.username, state.today);
  const [slot] = useState<EntrySlot>(() => writable && ledger.get(book.id) || {
    value: { ...empty(), busy: writable && hasLedgerTab(book.id) ? "restore" : undefined },
  });
  const [form, setForm] = useState(slot.value);
  const activeMembers = book.participants.filter(p => !p.historical);
  const options = useExpenseOptions(activeMembers.length > 1, form.options);
  useLayoutEffect(() => {
    slot.publish = (next, reset) => {
      setForm(next);
      if (reset) options.restore(next.options);
    };
    return () => { delete slot.publish; };
  }, [slot]);

  function publish(next: EntryDraft, replace = false) {
    slot.value = next;
    ledger.set(book.id, slot);
    slot.publish?.(next, replace);
  }

  function update(fields: Partial<EntryDraft>) {
    if (!writable || (!slot.publish && ledger.get(book.id) !== slot)) return;
    const next = { ...slot.value, ...fields };
    const keep = next.tab && !isTemporaryDevice();
    if (!keep && slot.value.tab) dropLedgerTab(book.id);
    next.tab = keep ? "writing" : undefined;
    publish(next);
    if (!keep) return;
    // A later keystroke, cancellation, logout or revocation supersedes this encryption.
    const active = () => ledger.get(book.id) === slot && slot.value === next;
    return keepLedgerTab(uid, book.id, next, active).then(() => {
      if (active()) publish({ ...next, tab: isTemporaryDevice() ? undefined : "saved" });
    }).catch(() => {
      if (!active()) return;
      dropLedgerTab(book.id);
      publish({ ...next, tab: "error" });
    });
  }

  function clear() {
    dropLedgerTab(book.id);
    ledger.delete(book.id);
    slot.value = empty();
    slot.publish?.(slot.value, true);
  }

  useLayoutEffect(() => {
    if (!writable) {
      if (slot.value.recognition?.state === "reading") slot.value.recognition.controller.abort();
      if (slot.value.busy || ledger.has(book.id) || slot.value !== form || form.title || form.amount || form.options.note) clear();
      return;
    }
    if (temporary && slot.value.tab) update({ tab: undefined });
    if (slot.value.busy !== "restore") return;
    let mounted = true;
    void readLedgerTab(uid, book.id).catch(() => undefined).then(value => {
      if (!mounted || slot.value.busy !== "restore") return;
      if (!value) {
        clear();
        toast(t("ledgerTabExpired"));
        return;
      }
      publish({ ...value, tab: "saved", restored: true }, true);
    });
    return () => { mounted = false; };
  }, [writable, temporary]);

  async function verifySave() {
    const pending = slot.value.pending;
    if (!pending || offline || slot.value.busy || !writable) return;
    update({ busy: "check" });
    const result = await checkSave({ id: pending.id, book: book.id });
    if (ledger.get(book.id) !== slot || slot.value.pending !== pending || slot.value.busy !== "check") return;
    if (result.status === "saved" && result.kind === "ledger" && result.ledger_id === book.id) {
      clear();
      forgetSave(pending.id);
      toast(t("saveFound", { title: b(result.title) }));
      void reload();
      return;
    }
    if (result.status === "removed" || result.status === "unavailable") {
      clear();
      forgetSave(pending.id);
      toast(t(result.status === "removed" ? "creationMoved" : "readOnly"));
      void reload();
      return;
    }
    update({ busy: undefined, restored: false });
    toast(t(result.status === "offline" ? "saveCheck_offline" : "saveCheck_unknown"));
  }

  useLayoutEffect(() => {
    if (form.restored && form.pending && !form.pending.reviewed && !offline) void verifySave();
  }, [form.restored, offline]);

  const { stage, defer, note, expanded } = options.snapshot;
  useLayoutEffect(() => {
    const old = slot.value.options;
    if (old.stage !== stage || old.defer !== defer || old.note !== note || old.expanded !== expanded)
      update({ options: { stage, defer, note, expanded } });
  }, [stage, defer, note, expanded]);

  // Never silently reassign an old amount to a new participant, even if the
  // new participant uses a previously removed member's key.
  useLayoutEffect(() => {
    if (!writable || slot.value.busy === "restore") return;
    const previous = slot.value;
    const { members, beneficiaries: keys } = empty();
    const same = (key: string) => memberValue(members, key) != null && members[key] === previous.members[key];
    if (keys.length === Object.keys(previous.members).length && keys.every(same)) {
      if (ledger.get(book.id) !== slot && previous.spentDate !== state.today) clear();
      return;
    }
    if (ledger.get(book.id) !== slot) return clear();
    update({
      members, review: true,
      beneficiaries: previous.beneficiaries.filter(same),
      payerKey: same(previous.payerKey) ? previous.payerKey : "",
      splits: Object.fromEntries(keys.map(key => [key, same(key) ? memberValue(previous.splits, key) ?? "1" : "1"])),
    });
  }, [book, state.today, form.members]);

  function money(currency: string) {
    return { currency, fxManual: false, fxInput: String(computeCross(currency, book.base_currency, state.fx_rates?.rates)) };
  }
  // A background refresh must not change the payload of a retry, or overwrite
  // a rate the user has explicitly entered.
  useLayoutEffect(() => {
    const current = slot.value;
    if (!writable || current.fxManual || current.pending || current.busy) return;
    const next = money(current.currency);
    if (current.fxInput !== next.fxInput) update(next);
  }, [state.fx_rates?.rates, book.base_currency, form.currency, form.busy]);

  function cancelRecognition() {
    const prior = slot.value.recognition;
    update({ recognition: undefined, ...(slot.value.busy === "parse" && { busy: undefined }) });
    if (prior?.state === "reading") prior.controller.abort();
  }

  function startRecognition(text: string, file?: File) {
    if (!slot.publish || slot.value.busy || slot.value.pending || slot.value.recognition?.state === "offer") return;
    const controller = new AbortController();
    const before = slot.value;
    update({ busy: "parse", recognition: { state: "reading", controller, text } });
    const isCurrent = () => ledger.get(book.id) === slot && slot.value.recognition?.state === "reading"
      && slot.value.recognition.controller === controller;
    return {
      controller, current: isCurrent,
      fail(message: string, retry: boolean) {
        if (!isCurrent()) return;
        update({ busy: undefined, recognition: { state: "failed", message, text, file: retry ? file : undefined, retry } });
      },
      accept(draft: LedgerDraft) {
        if (!isCurrent()) return;
        // An existing expense may be a different purchase. Never silently replace
        // the payer, notes, custom split, date or an amount entered while dictating.
        const blank = empty();
        const untouched = (!before.title || (text && before.title === text)) && !before.amount
          && !before.fxManual && before.currency === blank.currency && before.category === blank.category
          && before.payerKey === blank.payerKey && before.splitMode === blank.splitMode
          && before.spentDate === blank.spentDate && !before.options.note && !before.options.defer
          && before.options.stage === blank.options.stage && !slot.value.review
          && JSON.stringify(before.beneficiaries) === JSON.stringify(blank.beneficiaries);
        if (!untouched) {
          update({ busy: undefined, recognition: { state: "offer", draft, text } });
          return;
        }
        const current = slot.value;
        const valid = (k: string) => Object.prototype.hasOwnProperty.call(current.members, k);
        const payer = draft.payer_key || current.payerKey;
        const people = draft.beneficiaries?.length ? draft.beneficiaries : current.beneficiaries;
        update({
          busy: undefined, recognition: { state: "applied", draft, text },
          title: draft.title || "", amount: String(draft.amount),
          ...money(draft.currency), category: draft.category || "other",
          spentDate: draft.spent_date || current.spentDate, splitMode: draft.split_mode || "equal",
          payerKey: valid(payer) ? payer : "", beneficiaries: people.filter(valid),
          splits: Object.fromEntries(Object.keys(current.members).map(key => [key, String(memberValue(draft.splits, key) ?? 1)])),
          review: draft.review || !valid(payer) || !people.every(valid) ? "recognition" : false,
        });
      },
    };
  }

  function acceptPrice() {
    const { recognition, currency } = slot.value;
    if (recognition?.state !== "offer" || slot.value.busy) return;
    const { draft } = recognition;
    update({ amount: String(draft.amount), ...(currency !== draft.currency && money(draft.currency)),
      recognition: { ...recognition, state: "applied" } });
  }

  function finishSave(request: string, status: "confirmed" | "invalid" | "unknown") {
    if (ledger.get(book.id) !== slot || slot.value.pending?.id !== request || slot.value.busy !== "save") return false;
    if (status === "confirmed") clear();
    else update({ busy: undefined, pending: status === "invalid" ? undefined : slot.value.pending });
    return !!slot.publish;
  }

  return { form, options, activeMembers, update, verifySave, temporary, startRecognition, cancelRecognition, acceptPrice, money, finishSave,
    canSubmit: (id: string) => ledger.get(book.id) === slot && slot.value.pending?.id === id && slot.value.busy === "save",
    canStart: () => !!slot.publish && !slot.value.busy && slot.value.recognition?.state !== "offer" };
}
