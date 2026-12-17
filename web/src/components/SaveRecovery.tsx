import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { finishBookingSource, matchesBooking, readBooking, type BookingRetry } from "../bookingRecovery";
import { useApp } from "../ctx";
import { isTemporaryDevice, SAVE_PREFIX } from "../devicePrivacy";
import { canWriteLedger } from "../ledgerFields";
import { keepBookingNote } from "../privateInbox";
import { checkSave, forgetSave, retireBookingPayload, interruptedSaves, SAVE_CHECKED, type SaveStatus } from "../saveRecovery";
import type { AppState } from "../types";

type Interrupted = Awaited<ReturnType<typeof interruptedSaves>>[number];
type Notice = {
  ref: Interrupted; result: SaveStatus; count: number; noteKept?: boolean; booking?: BookingRetry;
  scope?: string | null;
};

// Mirror the receipt endpoint's write scope. A missing row in the recent
// ledger preview is inconclusive. Its history version covers older entries too.
function scopeOf(state: AppState, result: SaveStatus) {
  if (result.status !== "saved") return;
  const project = result.project_id ? state.projects.find(p => p.id === result.project_id) : undefined;
  if (result.project_id && project?.role !== "owner" &&
      (result.kind === "project" || project?.role !== "editor")) return null;
  if (result.ledger_id) {
    const book = state.ledgers?.find(b => b.id === result.ledger_id);
    if (!book || (result.kind === "book" ? !book.is_owner : !canWriteLedger(book, state))) return null;
    return book.history_version ?? String(state.revision);
  }
  if (result.kind === "task") return JSON.stringify(state.tasks.find(t => t.id === result.id &&
    (t.project_id ?? undefined) === result.project_id)?.title ?? null);
  if (result.kind === "tripItem") return state.trip_items.find(item =>
    item.id === result.id && item.project_id === result.project_id)?.version ?? "";
  return project?.version;
}

// Resolve only the first interrupted save. Multiple outstanding actions
// are reviewed one at a time, with no automatic mutation on mount or reconnect.
export function SaveRecovery() {
  const { offline, openRecord, openScheduleDay, reload, state, t, b } = useApp();
  const uid = state.user.id;
  const [attempt, setAttempt] = useState(0);
  const [notice, setNotice] = useState<Notice>();
  const [busy, setBusy] = useState(false);
  const deferred = useRef(new Set<string>());
  const workspace = useRef(state);
  useLayoutEffect(() => { workspace.current = state; }, [state]);

  useEffect(() => {
    if (offline || isTemporaryDevice()) { setNotice(undefined); return; }
    let current = true;
    const refresh = () => setAttempt(x => x + 1);
    let firstId: string | undefined;
    const cleared = (id?: string) => {
      if (id && id !== firstId) return;
      current = false;
      setNotice(undefined);
      refresh();
    };
    const changed = (event: StorageEvent) => {
      if (!event.key || event.key === "orbit.device.no-cache") cleared();
      else if (event.key.startsWith(SAVE_PREFIX) && !event.newValue) cleared(event.key.slice(SAVE_PREFIX.length));
    };
    const checked = (event: Event) => {
      const id = (event as CustomEvent<string>).detail;
      if (!id) deferred.current.clear();
      cleared(id);
    };
    window.addEventListener("storage", changed);
    window.addEventListener(SAVE_CHECKED, checked);
    window.addEventListener("pageshow", refresh);
    void (async () => {
      const refs = (await interruptedSaves()).filter(r => !deferred.current.has(r.id));
      if (!current || !refs.length) {
        if (current) { setBusy(false); setNotice(undefined); }
        return;
      }
      firstId = refs[0].id;
      const ref = refs[0];
      const requested = workspace.current;
      let result = await checkSave(ref);
      if (!current || isTemporaryDevice()) return;
      const booking = ref.trip ? await readBooking(ref) : undefined;
      if (!current || isTemporaryDevice()) return;
      const scope = scopeOf(requested, result);
      // A saved result can be newer than the first workspace snapshot.
      // Give new membership a chance to arrive before showing a denial.
      const refreshFirst = result.status === "saved" && (result.kind === "booking" || result.kind === "meetingLink" || scope === null);
      if (refreshFirst) await reload();
      if (!current || isTemporaryDevice()) return;
      let noteKept: boolean | undefined;
      if (ref.trip && result.status === "saved") {
        if (!matchesBooking(result, ref.trip, booking) || scopeOf(workspace.current, result) === null)
          result = { status: "unavailable" };
        else if (booking) {
          if (!booking.source && !booking.batch.items.length && booking.note?.trim()) {
            noteKept = await keepBookingNote(uid, ref.trip, ref.id, booking.note, () => current).catch(() => false);
          }
          if (!current || isTemporaryDevice()) return;
          await finishBookingSource(uid, booking);
          if (noteKept && current) retireBookingPayload(ref);
        }
      }
      if (!current || isTemporaryDevice()) return;
      setBusy(false);
      setNotice({ ref, result, count: refs.length, booking, noteKept, scope: result.status === "saved" ? scope : undefined });
      if (result.status === "saved" && !refreshFirst) void reload();
    })();
    return () => {
      current = false;
      window.removeEventListener("storage", changed);
      window.removeEventListener(SAVE_CHECKED, checked);
      window.removeEventListener("pageshow", refresh);
    };
  }, [offline, reload, attempt, uid]);

  // Hide stale content on this render, including when an old success response
  // arrives after revocation. Recheck only the affected receipt and never replay
  // its mutation, refresh the entire workspace or acknowledge its source twice.
  const scope = notice && scopeOf(state, notice.result);
  const stale = scope === null || scope !== notice?.scope;
  useEffect(() => {
    if (!notice || !stale || offline || isTemporaryDevice()) return;
    let current = true;
    const { ref, count } = notice;
    const requested = workspace.current;
    void (async () => {
      let result: SaveStatus = scope === null ? { status: "unavailable" } : await checkSave(ref);
      if (!current || isTemporaryDevice()) return;
      if (ref.trip && result.status === "saved" && !matchesBooking(result, ref.trip, notice.booking))
        result = { status: "unavailable" };
      const next = result.status === "saved"
        ? { ...notice, result, scope: scopeOf(requested, result) }
        : { ref, count, result };
      setNotice(previous => previous === notice ? next : previous);
    })();
    return () => { current = false; };
  }, [notice, scope, stale, offline]);

  if (!notice || stale || offline || isTemporaryDevice()) return null;
  const { ref, result, count, booking } = notice;
  const canResume = result.status === "unknown" && booking && ref.trip &&
    state.projects.some(p => p.domain === "trip" && p.id === ref.trip && p.role !== "viewer");
  const canCheck = result.status === "unknown" || result.status === "offline" || result.status === "unavailable";
  const done = () => {
    if (!canCheck) return forgetSave(ref.id);
    // Hiding an inconclusive check must never retire the retry identifier.
    deferred.current.add(ref.id);
    setNotice(undefined);
    setAttempt(n => n + 1);
  };
  const retry = () => { setBusy(true); setAttempt(n => n + 1); };
  const open = () => {
    if (result.status !== "saved") return;
    if (result.kind === "booking") openRecord({ cabin: "trips", id: result.project_id,
      itemId: result.ids[0], vault: !result.ids.length, documentId: result.ids.length ? undefined : result.document_id });
    else if (result.kind === "habit" || result.kind === "journal") openRecord({ cabin: "life", kind: result.kind, id: result.id });
    else if (result.kind === "vault") openRecord({ cabin: "life", kind: "vault", id: result.id });
    else if (result.kind === "contact") openRecord({ cabin: "connections", kind: "external", id: result.id });
    else if (result.ledger_id) openRecord({ cabin: "ledger", id: result.ledger_id, entryId: result.entry_id });
    else if (result.kind === "project" && result.domain === "trip") openRecord({ cabin: "trips", id: result.id });
    else if (result.kind === "project" && result.domain === "life") openRecord({ cabin: "life", kind: "project", id: result.id });
    else if (result.kind === "project") openRecord({ cabin: "work", kind: "project", id: result.id });
    else if (result.kind === "meetingLink" && result.date) openScheduleDay(result.date, undefined, result.id);
    else if (result.date) openScheduleDay(result.date, result.id);
    else if (result.kind === "tripItem" && result.project_id)
      openRecord({ cabin: "trips", id: result.project_id, itemId: result.id });
    else if (result.kind === "tripTodo" && result.project_id)
      openRecord({ cabin: "trips", id: result.project_id, todoId: result.id });
    else if (result.kind === "expense" && result.project_id) openRecord({ cabin: "trips", id: result.project_id });
    else if (result.domain === "life" && result.project_id)
      openRecord({ cabin: "life", kind: "routine", id: result.id, projectId: result.project_id });
    else openRecord({ cabin: "work", kind: "task", id: result.id });
    done();
  };
  function message() {
    if (result.status === "saved") {
      const title = b(result.title);
      if (result.kind !== "booking") return t("saveFound", { title });
      const n = result.ids.length;
      return t(n === 0 ? "bookingSavedFile" : n === 1 ? "bookingSavedOne" : "bookingSavedItems", { title, n });
    }
    if (ref.trip) {
      if (canResume) return t("bookingPending");
      if (result.status === "removed") return t("bookingRemoved");
      if (result.status === "unavailable") return t("bookingUnavailable");
    }
    return t(`saveCheck_${result.status}`);
  }
  return <div className="today-sync save-recovery" data-kind={ref.kind} data-result={result.status}>
    <div role="status" className={notice.noteKept === false ? "booking-note-backup" : undefined}>
      <strong>{t(`savedKind_${ref.kind}`)}</strong>
      <span>{notice.noteKept ? t("bookingNoteKept") : message()}</span>
      {notice.noteKept === false && <details>
        <summary>{t("inputSaveFailed")}</summary>
        <textarea readOnly className="area" aria-label={t("inputSaveFailed")} value={booking?.note} />
      </details>}
    </div>
    <div className="row-gap">
      {count > 1 && <span className="save-remaining">{t("saveRemaining", { n: count })}</span>}
      {result.status === "saved" && <button type="button" className="today-text-link" onClick={open}>{t("saveOpen")}</button>}
      {canResume && <button type="button" className="today-text-link booking-resume" disabled={busy} onClick={() => {
        openRecord({ cabin: "trips", id: ref.trip!, bookingRetry: booking });
        done();
      }}>{t("bookingResume")}</button>}
      {canCheck && <button type="button" className="today-text-link" disabled={busy} onClick={retry}>
        {t(busy ? "saveChecking" : ref.trip ? "bookingQuery" : "saveRecheck")}</button>}
      <button type="button" className="today-text-link" onClick={done}>{t(canCheck ? ref.trip ? "bookingLater" : "saveLater" : "saveDismiss")}</button>
    </div>
  </div>;
}
