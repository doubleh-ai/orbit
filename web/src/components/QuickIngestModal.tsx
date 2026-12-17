import { useEffect, useLayoutEffect, useRef, useState, type ClipboardEvent } from "react";
import { CalendarClock, Camera, ClipboardPaste, FolderOpen, ImagePlus, Mail, Sparkles } from "lucide-react";
import { isTemporaryDevice } from "../devicePrivacy";
import { downloadDraftBackup, isDriveDraft, localDrafts, savedDriveDraft, readDraftBackup, removeLocalDraft, watchInbox, type LocalDraft } from "../privateInbox";
import { api, newUploadId } from "../api";
import { bookingFile, prepareBookingReview } from "../bookingImport";
import { captureToResume, chatDraftKey, clearDraftReview, discardInputDraft, moveInputToToday, rememberCapture, requestedDraftReview, restoreInputBackup, stageInboxCopy, stageMailCopy, stageSharedInput, useInboxDrafts, useInputDraft, type DraftRoute, type IngestTarget } from "../chatDraft";
import { currentOfflineEpoch } from "../offlineVault";
import { AttachmentTile } from "./AttachmentTile";
import { TRIP_FILE_ACCEPT, tripVaultFileFailure } from "../tripVaultUpload";
import { useApp } from "../ctx";
import { useVaultReview, type ParsedVault } from "./VaultReview";
import { Modal, Select } from "../ui";
import { TripExpenseForm, type ImportedReceipt } from "./TripExpenseForm";
import { TripVisibilityChoice } from "./TripFileVisibility";
import { VoiceMicButton } from "./VoiceMicButton";

import { MailInboxReview, MailSummary } from "./MailInboxReview";
import { MailReview } from "./GoogleMailReview";
import { GOOGLE_CONNECTIONS_OPEN } from "../googleAvailability";

export interface QuickIngestInitial {
  mailId?: string;
  fileDraftId?: string;
  text?: string;
  filename?: string;
  imageDataUrl?: string;
}

type Imported = { ok: true; kind: "booking"; review_booking: true }
  | { ok: true; kind: "expense"; review_expense: true; trip_id: number; draft: ImportedReceipt }
  | { ok: true; kind: "vault"; review_vault: true; draft: ParsedVault }
  | { ok: true; kind: "task"; review_task: true }
  | { ok: true; kind: "expense"; choose_trip: true };

const DEFAULT_ROUTE: DraftRoute = { target: "auto", tripId: "", visibility: "private" };
const TARGETS: { id: IngestTarget; label: string }[] = [
  { id: "auto", label: "pwaTargetAuto" },
  { id: "booking", label: "pwaTargetBooking" },
  { id: "expense", label: "pwaTargetExpense" },
  { id: "vault", label: "pwaTargetVault" },
  { id: "task", label: "pwaTargetTask" },
];

function sharedFile(initial: QuickIngestInitial) {
  const parts = /^data:(image\/(?:png|jpeg|webp)|application\/pdf);base64,(.*)$/i.exec(initial.imageDataUrl ?? "");
  if (!parts) return null;
  try {
    const decoded = atob(parts[2]);
    const bytes = new Uint8Array(decoded.length);
    for (let i = 0; i < decoded.length; i++) bytes[i] = decoded.charCodeAt(i);
    return new File([bytes], initial.filename || "attachment." + parts[1].split("/")[1], { type: parts[1] });
  } catch { return null; }
}

type Props = { initial?: QuickIngestInitial | null; onClose: () => void };

export function QuickIngestModal(props: Props) {
  const { state } = useApp();
  return <QuickIngestForm key={state.user.id} {...props} />;
}

function QuickIngestForm({ initial, onClose }: Props) {
  const { state, locale, t, b, run, go, openDock, openRecord, toast, offline, drafts: workspaceDrafts } = useApp();
  const vaultReview = useVaultReview();
  const uid = state.user.id;
  const base = useInputDraft(chatDraftKey(uid));
  const [source] = useState(() => initial ? undefined : requestedDraftReview(uid));
  const [selected, setSelected] = useState(() => initial || source ? undefined : captureToResume(base.key));
  const [mailId, setMailId] = useState(initial?.mailId || "");
  const [pasteMail, setPasteMail] = useState(false);
  const [driveId, setDriveId] = useState(initial?.fileDraftId);
  const [driveError, setDriveError] = useState("");
  const [fromMail, setFromMail] = useState(false);
  const [importingShare, setImportingShare] = useState(!!initial && !initial.mailId && !initial.fileDraftId);
  const [inbox, setInbox] = useState<LocalDraft[]>([]);
  const [submitting, setSubmitting] = useState(false);
  const [dictating, setDictating] = useState(false);
  const [handlingBackup, setHandlingBackup] = useState(false);
  const [moveError, setMoveError] = useState("");
  const [reviewing, setReviewing] = useState(!!source);
  const handledShare = useRef<QuickIngestInitial>();
  const active = useInputDraft(selected ?? source ?? base.key);
  const inboxDrafts = useInboxDrafts(uid, !source);
  const sharePrefix = base.key + ".share.";
  const shares = inboxDrafts.filter((entry) => entry.key.startsWith(sharePrefix));
  const drafts = inboxDrafts.filter((entry) => entry.key !== active.key && !entry.key.startsWith(sharePrefix));
  const { text, setText } = active;
  const [receipt, setReceipt] = useState<{
    sent: ReturnType<typeof active.snapshot>; tripId: number; initial: ImportedReceipt; store: Map<number, unknown>;
  }>();
  const lastReview = useRef<typeof receipt>();
  const temporaryDevice = isTemporaryDevice();
  const trips = state.projects.filter((p) => p.domain === "trip" && p.role !== "viewer");
  const originalTrip = active.key.match(/\.project\.(\d+)$/)?.[1];
  const route = active.info.route ?? (originalTrip && trips.some((trip) => String(trip.id) === originalTrip)
    ? { ...DEFAULT_ROUTE, tripId: originalTrip } : DEFAULT_ROUTE);
  const { target, tripId, visibility, inboxId } = route;
  // A Drive receipt has a dedicated editor. Clearing and retyping should
  // reset its destination while keeping edits attached to the same receipt.
  const driveRoute = inboxId && isDriveDraft(uid, inboxId) ? { ...DEFAULT_ROUTE, inboxId } : undefined;
  const imports = inbox.filter((entry) => entry.id !== inboxId && !drafts.some((draft) => draft.inboxId === entry.id));
  const destination = trips.find((p) => String(p.id) === tripId);
  const files = active.info.files;
  const file = files[0]?.file;
  const hasInput = !!text.trim() || !!files.length;
  const locked = submitting || active.busy || !active.restored || importingShare || !!driveId;
  // Typing into this draft remains available while recording or waiting for
  // transcription. A camera, second draft or external import must wait.
  const inputLocked = locked || dictating;
  const pickerKey = JSON.stringify([active.key, inboxId, inputLocked, reviewing]);
  const acceptsTrip = target === "auto" || target === "booking" || target === "expense";
  const canChooseSharing = !!file && (target === "auto" || target === "booking");
  const reviewOrder = canChooseSharing || target === "booking";
  const choiceRequired = acceptsTrip && (target !== "auto" || !!file || !!tripId)
    && (trips.length > 0 || !!tripId) && !destination;
  const invalid = file && tripVaultFileFailure(file);
  const blocked = inputLocked || offline || choiceRequired || !!invalid || (!!file && !canChooseSharing) || !hasInput
    || (temporaryDevice && !!file) || files.length > 1 || text.length > 6000 || (target === "expense" && !trips.length);
  const baseOccupied = !!base.text.trim() || !!base.info.files.length || !!base.info.route || base.busy;
  const fromShare = active.key.startsWith(sharePrefix);
  const standalone = active.key.startsWith(base.key + ".capture.");
  const linkedChat = active.key !== base.key && !fromShare && !standalone && !source;
  const moveToToday = fromShare || standalone;
  // A private inbox original is removed on handoff. Do not consume it
  // until its editable copy, including any attachment, is durable.
  const chatBlocked = inputLocked || linkedChat || !hasInput || text.length > 2000 ||
    (!!inboxId && active.saveLabel !== "inputAutosaved") || (moveToToday && (baseOccupied || !base.restored));

  useEffect(() => { clearDraftReview(uid); rememberCapture(); }, [uid]);
  useEffect(() => {
    if (!driveId || driveError) return;
    let live = true;
    const epoch = currentOfflineEpoch();
    const current = () => live && epoch === currentOfflineEpoch() && !isTemporaryDevice();
    void savedDriveDraft(uid, driveId).then(async entry => {
      if (!live) return;
      if (!entry || !current()) { setDriveError("gCopyMissing"); return; }
      const key = await stageInboxCopy(base.key, entry.text,
        entry.file ? [{ id: newUploadId(), file: entry.file }] : [],
        { ...DEFAULT_ROUTE, inboxId: driveId }, current);
      if (!live) return;
      if (!current() || !key) { setDriveError("gCopyReadFailed"); return; }
      setSelected(key);
      setReviewing(false);
      setDriveId(undefined);
    }).catch(() => { if (live) setDriveError("gCopyReadFailed"); });
    return () => { live = false; };
  }, [driveId, driveError, base.key, uid, temporaryDevice]);
  useEffect(() => {
    if (!initial || initial.mailId || initial.fileDraftId) { setImportingShare(false); return; }
    if (handledShare.current === initial) return;
    let live = true;
    const epoch = currentOfflineEpoch();
    const current = () => live && epoch === currentOfflineEpoch();
    setImportingShare(true);
    const original = temporaryDevice ? null : sharedFile(initial);
    const id = newUploadId();
    void stageSharedInput(base.key, id, initial.text ?? "", original ? [{ id, file: original }] : [], current)
      .then((key) => {
        if (!current()) return;
        if (key) { setSelected(key); setReviewing(false); }
        handledShare.current = initial;
        setImportingShare(false);
        if (initial.imageDataUrl && !original) toast(t(temporaryDevice ? "inputTemporaryNoUpload" : "inputShareUnreadable"));
      });
    return () => { live = false; };
  }, [base.key, initial, t, toast, temporaryDevice]);
  useEffect(() => {
    let seq = 0;
    function refresh() {
      const request = ++seq;
      void localDrafts(uid).then(rows => { if (request === seq) setInbox(rows); })
        .catch(() => { if (request === seq) setInbox([]); });
    }
    refresh();
    const stop = watchInbox(refresh);
    return () => { ++seq; stop(); };
  }, [uid]);

  function setRoute(patch: Partial<DraftRoute>) {
    active.update((current) => ({ ...current, route: { ...(current.route ?? route), ...patch } }));
  }

  function finish(sent: ReturnType<typeof active.snapshot>) {
    active.clearSent(sent, sent.details.files.map((entry) => entry.id));
  }

  async function discard(id: string) {
    try {
      await removeLocalDraft(uid, id);
      setInbox((rows) => rows.filter((row) => row.id !== id));
      active.update((current) => current.route?.inboxId === id
        ? { ...current, route: { ...current.route, inboxId: undefined } } : current);
    } catch { toast(t("actionFailed")); }
  }

  function selectDraft(key: string) {
    if (inputLocked) return;
    setMoveError("");
    setSelected(key);
    setReviewing(false);
  }

  function onPickFile(picked: File | undefined) {
    if (!picked || inputLocked || isTemporaryDevice()) return;
    const id = newUploadId();
    active.update((current) => {
      if (current.files.length) return current;
      return {
        ...current, files: [{ id, file: picked }],
        route: current.route && { ...current.route, visibility: "private" },
      };
    });
  }

  // Clipboard permission and file decoding can finish out of order. A late
  // result belongs only to the requesting editor, including its inbox source.
  const inputRead = useRef(0);
  useLayoutEffect(() => () => { inputRead.current++; }, [active.key, inboxId, inputLocked, reviewing]);
  function beginRead() {
    const request = ++inputRead.current;
    const epoch = currentOfflineEpoch();
    const before = active.snapshot();
    return () => {
      if (request !== inputRead.current || epoch !== currentOfflineEpoch()) return false;
      const now = active.snapshot();
      return before.version === now.version && before.details.version === now.details.version;
    };
  }

  async function readFromClipboard() {
    if (inputLocked) return;
    const pending = beginRead();
    try {
      const items = await navigator.clipboard?.read?.() ?? [];
      if (!pending()) return;
      const types = TRIP_FILE_ACCEPT.split(",");
      const attachments = items.filter(item => item.types.some(type => types.includes(type)));
      if (attachments.length > 1 || (attachments.length && active.snapshot().details.files.length)) {
        toast(t("inputOneFile"), { dismissOnAction: true });
        return;
      }
      if (attachments.length && isTemporaryDevice()) { toast(t("inputTemporaryNoUpload")); return; }
      const parts: string[] = [];
      let picked: File | undefined;
      for (const item of items) {
        // Formats on one clipboard item are alternatives. Read one image
        // representation and its plain caption, never duplicate HTML text.
        const type = item.types.find(type => types.includes(type));
        if (type) {
          const blob = await item.getType(type);
          if (!pending()) return;
          picked = new File([blob], "clipboard." + type.split("/")[1], { type });
        }
        if (item.types.includes("text/plain")) {
          const value = await (await item.getType("text/plain")).text();
          if (!pending()) return;
          if (value.trim()) parts.push(value);
        }
      }
      if (!parts.length && !picked && navigator.clipboard?.readText) {
        const value = await navigator.clipboard.readText();
        if (!pending()) return;
        if (value.trim()) parts.push(value);
      }
      // Validate the entire paste before changing either part of the draft.
      if (parts.length) setText(current => [current, ...parts].filter(Boolean).join("\n"));
      if (picked) onPickFile(picked);
      toast(t(parts.length || picked ? "pwaClipboardReadOk" : "pwaClipboardEmpty"), { dismissOnAction: true });
    } catch { if (pending()) toast(t("pwaClipboardDenied"), { dismissOnAction: true }); }
  }

  function onPaste(event: ClipboardEvent<HTMLTextAreaElement>) {
    // Keep native text paste (including undo) unless the field would silently
    // truncate it. Mixed pastes need explicit handling for both representations.
    const value = event.clipboardData.getData("text/plain");
    const { selectionStart, selectionEnd, maxLength } = event.currentTarget;
    if (!event.clipboardData.files.length) {
      if (text.length - (selectionEnd - selectionStart) + value.length <= maxLength) return;
      event.preventDefault();
      if (!locked) setText(current => current.slice(0, selectionStart) + value + current.slice(selectionEnd));
      return;
    }
    event.preventDefault();
    if (inputLocked) return;
    if (isTemporaryDevice()) { toast(t("inputTemporaryNoUpload")); return; }
    if (event.clipboardData.files.length > 1 || active.snapshot().details.files.length) {
      toast(t("inputOneFile"), { dismissOnAction: true });
      return;
    }
    const picked = event.clipboardData.files[0];
    if (value) setText(current => current.slice(0, selectionStart) + value + current.slice(selectionEnd));
    onPickFile(picked);
  }

  async function downloadBackup() {
    if (inputLocked || handlingBackup || isTemporaryDevice()) return;
    const sent = active.snapshot();
    const epoch = currentOfflineEpoch();
    setHandlingBackup(true);
    try {
      if (await downloadDraftBackup(sent.text, sent.details.files.map((entry) => entry.file),
        () => epoch === currentOfflineEpoch())) toast(t("inputBackupDownloadStarted"));
    } catch { toast(t("inputBackupFailed")); }
    finally { setHandlingBackup(false); }
  }

  async function importBackup(file: File) {
    if (inputLocked || handlingBackup || isTemporaryDevice()) return;
    const current = beginRead();
    const key = base.key + ".capture." + newUploadId();
    setHandlingBackup(true);
    try {
      const draft = await readDraftBackup(file);
      if (!current()) return;
      if (await restoreInputBackup(key, draft.text, draft.files.map((file) => ({ file, id: newUploadId() })), current)) {
        selectDraft(key);
        toast(t("inputBackupImported"), { dismissOnAction: true });
      }
    } catch { if (current()) toast(t("inputBackupInvalid")); }
    finally { setHandlingBackup(false); }
  }

  async function continueInChat() {
    if (chatBlocked) return;
    const sent = active.snapshot();
    if (moveToToday && !temporaryDevice) {
      const releaseSource = active.reserve();
      if (!releaseSource) return;
      const releaseTarget = base.reserve();
      if (!releaseTarget) { releaseSource(); return; }
      const epoch = currentOfflineEpoch();
      const current = () => currentOfflineEpoch() === epoch;
      setSubmitting(true);
      setMoveError("");
      try {
        const error = await moveInputToToday(uid, sent, base.snapshot(), current);
        if (!current()) return;
        if (error) { setMoveError(error); return; }
      } finally {
        releaseSource();
        releaseTarget();
        setSubmitting(false);
      }
    } else if (moveToToday) {
      base.setText(sent.text);
      base.update((current) => ({ ...current, files: sent.details.files }));
      finish(sent);
    } else {
      active.update((current) => ({ ...current, route: undefined }));
    }
    if (inboxId) void discard(inboxId);
    onClose();
    if (!source) { go("triage"); openDock("router"); }
  }

  async function submit() {
    if (blocked || (file && isTemporaryDevice())) return;
    inputRead.current++;
    const release = active.reserve();
    if (!release) return;
    const sent = active.snapshot();
    const epoch = currentOfflineEpoch();
    setSubmitting(true);
    try {
      const conflict = await active.checkSubmission(sent);
      if (epoch !== currentOfflineEpoch()) return;
      if (conflict) { toast(t(conflict)); return; }
      const reviewInTrips = async () => {
        let trip = destination?.id;
        if (!trip) {
          const created = await run(() => workspaceDrafts.creations.submit("/api/projects", {
            domain: "trip", name: t("tripNewImportName"), timezone: state.timezones.home.tz,
          }));
          if (!created || epoch !== currentOfflineEpoch()) return;
          trip = created.id;
        }
        if (moveToToday) rememberCapture(sent.key);
        prepareBookingReview({
          draftId: inboxId, uid, tripId: trip, upload: file ? bookingFile(file) : null,
          source: { key: sent.key, version: sent.version, detailsVersion: sent.details.version,
            fileIds: sent.details.files.map(entry => entry.id) },
          text: sent.text.trim(), visibility: destination ? visibility : "private",
          onConfirmed: (fileOnly, reviewText) => {
            if (epoch !== currentOfflineEpoch()) return;
            if (!fileOnly) { finish(sent); return; }
            // File-only receipts do not acknowledge the note or a later edit.
            if (reviewText.trim() && reviewText !== sent.text.trim() && active.snapshot().version === sent.version) {
              active.revise(sent.version, reviewText, sent);
            }
            active.clearSent(sent, sent.details.files.map((entry) => entry.id), false, true);
          },
        });
        onClose();
        go("trips");
      };
      if (reviewOrder) {
        await reviewInTrips();
        return;
      }
      const res: Imported = target === "task" ? { ok: true, kind: "task", review_task: true }
        : await api<Imported>("/api/pwa/quick-ingest", "POST", {
          text: sent.text.trim(), target, trip_id: acceptsTrip ? destination?.id ?? null : null,
          visibility: "private", review_bookings: true, review_expenses: true, review_vault: true, review_tasks: true,
        });
      if (epoch === currentOfflineEpoch()) {
        if ("choose_trip" in res) {
          setRoute({ target: "expense" });
          return;
        }
        if ("review_vault" in res) {
          vaultReview.start({
            key: JSON.stringify([sent.key, sent.version, sent.details.version]),
            source: sent.text, parsed: res.draft,
            complete: () => {
              finish(sent);
              if (inboxId) void discard(inboxId);
              onClose();
            },
          });
          return;
        }
        if ("review_expense" in res) {
          // Going back to check the source must not discard corrections or
          // the receipt ID for an uncertain write. Never reuse across versions.
          const previous = lastReview.current;
          const same = previous && previous.tripId === res.trip_id && previous.sent.key === sent.key
            && previous.sent.version === sent.version && previous.sent.details.version === sent.details.version;
          setReceipt(same ? previous : { tripId: res.trip_id, initial: res.draft, sent, store: new Map() });
          return;
        }
        if ("review_booking" in res) {
          if (destination) await reviewInTrips();
          else setRoute({ target: "booking" }); // Confirm creation of a private trip first.
          return;
        }
        if (!("review_task" in res)) throw new Error("Unknown import destination");
        const task = await run(() => workspaceDrafts.creations.submit("/api/pwa/quick-ingest", {
          text: sent.text.trim(), target: "task",
        }));
        if (!task || epoch !== currentOfflineEpoch()) return;
        finish(sent);
        if (inboxId) void discard(inboxId);
        onClose();
        openRecord({ cabin: "work", kind: "task", id: task.id });
        toast(t("quickTaskSaved"), { dismissOnAction: true });
      }
    } catch {
      if (epoch === currentOfflineEpoch()) toast(t("actionFailed"));
    } finally { release(); setSubmitting(false); }
  }

  if (driveId) return <Modal title={t("pwaQuickImportTitle")} closeLabel={t("close")} onClose={onClose}>
    <p role={driveError ? "alert" : "status"}>{t(driveError || "gLoading")}</p>
    {driveError === "gCopyReadFailed" && <button type="button" className="btn primary"
      onClick={() => setDriveError("")}>{t("viewRetry")}</button>}
    {driveError === "gCopyMissing" && <button type="button" className="btn" onClick={onClose}>{t("close")}</button>}
  </Modal>;

  if (pasteMail) return <Modal key="paste" title={t("gPaste")} closeLabel={t("close")}
    onClose={() => { if (!submitting) setPasteMail(false); }}>
    <p className="muted small">{t("gPasteHelp")}</p>
    <MailReview onSaving={setSubmitting} onLeave={onClose}
      onOpen={id => { setPasteMail(false); setMailId(id); }} />
  </Modal>;
  if (mailId) return <Modal title={t("gMailDraft")} closeLabel={t("close")} onClose={onClose}>
    <MailInboxReview key={mailId} id={mailId} close={onClose} targets={TARGETS}
      show={id => { setMailId(id); setFromMail(!id); }}
      onCopy={async (entry, target, current) => {
        const copy = await stageMailCopy(base.key + ".capture." + newUploadId(), entry.text,
          { ...DEFAULT_ROUTE, target }, current);
        if (!copy || !current()) return;
        setSelected(copy); setMailId(""); setReviewing(true);
      }}/>
  </Modal>;
  if (vaultReview.dialog) return vaultReview.dialog;
  if (receipt) {
    const trip = destination?.id === receipt.tripId ? destination : undefined;
    const back = () => {
      if (submitting && trip) return;
      lastReview.current = trip ? receipt : undefined;
      setSubmitting(false);
      setReceipt(undefined);
    };
    const ledger = state.ledgers?.find(book => book.project_id === trip?.id);
    return <Modal key="expense" title={t("quickReceiptReview")} closeLabel={t("close")} onClose={back}>
      <div className="stack quick-expense-review">
        {trip ? <>
          <div className="quick-expense-source">
            <strong>{b(trip.name)}</strong>
            <details><summary>{t("quickReceiptSource")}</summary><p>{receipt.sent.text}</p></details>
          </div>
          <TripExpenseForm tripId={trip.id} linked={ledger}
            roster={trip.travelers?.length ? trip.travelers : trip.members.map(m => ({
              username: m.username.toLowerCase(), display_name: m.display_name, role: m.role,
            }))}
            imported={{ initial: receipt.initial, store: receipt.store, busy: setSubmitting }}
            onSaved={(id, ledgerEntry) => {
              finish(receipt.sent);
              if (inboxId) void discard(inboxId);
              onClose();
              openRecord({ cabin: "trips", id: trip.id, ...(ledgerEntry ? { entryId: id } : { expenseId: id }) });
            }} />
        </> : <p className="notice warn small" role="alert">{t("quickTripMissing")}</p>}
        <button type="button" className="btn ghost" disabled={submitting && !!trip} onClick={back}>{t("quickReceiptBack")}</button>
      </div>
    </Modal>;
  }

  return <Modal title={t("pwaQuickImportTitle")} closeLabel={t("close")} onClose={() => { if (!submitting) onClose(); }}>
    <div className="stack input-capture">
      {!GOOGLE_CONNECTIONS_OPEN && !hasInput && !source && !temporaryDevice && <div className="import-sources">
        <button type="button" disabled={inputLocked} onClick={() => setPasteMail(true)}>
          <Mail size={16} strokeWidth={1.65} aria-hidden="true"/>{t("gPaste")}
        </button>
      </div>}
      {GOOGLE_CONNECTIONS_OPEN && !hasInput && !temporaryDevice && !offline && (
        <div className="import-sources" role="group" aria-label={t("gTitle")}>
          {([["mail", "Gmail", Mail], ["files", "Drive", FolderOpen], ["busy", t("gBusy"), CalendarClock]] as const)
            .map(([section, label, Icon]) => <button key={section} type="button" disabled={inputLocked}
              data-google-kind={section} onClick={() => {
                onClose();
                openRecord({ cabin: "agents", kind: "google", section });
              }}>
              <Icon size={16} strokeWidth={1.7} />{label}
            </button>)}
        </div>
      )}
      {!source && (shares.length > 0 || fromShare) && <Select ariaLabel={t("inputDraftChoice")} value={active.key}
        disabled={inputLocked} onChange={selectDraft}
        options={[{ value: base.key, label: t("inputTodayDraft") },
          ...(linkedChat || standalone || (fromShare && !shares.some(entry => entry.key === active.key)) ? [{ value: active.key, label: t("inputEditing") }] : []),
          ...shares.map((entry, index) => ({ value: entry.key, label: t("inputSharedDraft", { n: index + 1 }) + " · " + entry.label }))]} />}
      {!source && (imports.length > 0 || drafts.length > 0) && <details className="private-inbox small" open={fromMail || undefined}>
        <summary>{t("privateInboxTitle")}</summary>
        <p>{t(imports.length && !drafts.length ? "privateInboxHint" : "inputPrivateHint")}</p>
        <div className="private-inbox-list">
          {drafts.map((entry) => <div key={entry.key} className="private-inbox-item">
            <div><strong>{entry.label}</strong>{!!entry.created && <p className="muted">{new Date(entry.created).toLocaleString(locale)}</p>}</div>
            <button type="button" className="btn sm" disabled={inputLocked}
              onClick={() => selectDraft(entry.key)}>{t("privateInboxOpen")}</button>
            <button type="button" className="btn ghost sm" disabled={inputLocked}
              onClick={() => {
                discardInputDraft(uid, entry.key);
                if (entry.inboxId) void discard(entry.inboxId);
              }}>{t("privateInboxRemove")}</button>
          </div>)}
          {imports.map((entry) => <div key={entry.id} className="private-inbox-item" data-mail={entry.mail?.source}>
            <div>{entry.mail && <MailSummary mail={entry.mail}/>}
              <strong>{entry.file?.name || entry.text.slice(0, 60)}</strong><p className="muted">{new Date(entry.created).toLocaleString(locale)}</p></div>
            <button type="button" className="btn sm" disabled={inputLocked || (!entry.mail && !isDriveDraft(uid, entry.id) && (hasInput || linkedChat))} onClick={() => {
              if (entry.mail) { setMailId(entry.id); return; }
              if (isDriveDraft(uid, entry.id)) { setDriveError(""); setDriveId(entry.id); return; }
              const files = entry.file ? [{ id: newUploadId(), file: entry.file }] : [];
              const route = { ...DEFAULT_ROUTE, tripId: String(entry.tripId ?? ""), inboxId: entry.id };
              if (driveRoute) {
                // Don't reuse an emptied Drive editor for an unrelated local note.
                const current = beginRead();
                void stageInboxCopy(base.key, entry.text, files, route, current).then(key => {
                  if (current() && key) selectDraft(key);
                });
                return;
              }
              setText(entry.text);
              active.update((current) => ({ ...current, files, route }));
            }}>{t("privateInboxOpen")}</button>
            <button type="button" className="btn ghost sm" disabled={inputLocked} onClick={() => void discard(entry.id)}>{t("privateInboxRemove")}</button>
          </div>)}
        </div>
      </details>}
      <textarea className="area" rows={4} value={text} onChange={(event) => {
        const value = event.target.value;
        setText(value);
        if (!value.trim() && !files.length && inboxId) {
          // Clearing the edit must not delete its original private inbox item.
          active.update((current) => ({ ...current, route: driveRoute }));
        }
      }} onPaste={onPaste}
        aria-label={t("pwaQuickImportTitle")} placeholder={t("pwaQuickImportPh")} maxLength={Math.max(6000, text.length)} disabled={locked} autoFocus />
      {!!files.length && <ul className="attachment-strip">
        {files.map(entry => <AttachmentTile key={entry.id} importing file={entry.file}
          label={entry.file.name} state={submitting ? "processing" : "ready"} disabled={inputLocked}
          removeLabel={t("chatRemoveImage", { name: entry.file.name })} onRemove={() => {
            active.update(current => ({ ...current, files: current.files.filter(item => item.id !== entry.id),
              route: current.route && (text.trim() || current.files.length > 1)
                ? { ...current.route, visibility: "private" } : driveRoute }));
          }} />)}
      </ul>}
      {invalid && <p role="alert" className="notice warn small">{t(invalid.reason)}</p>}
      {files.length > 1 && <p className="muted small">{t("inputOneFile")}</p>}
      <div className="row-gap wrap">
        {fromShare && !hasInput && <button type="button" className="btn sm" disabled={inputLocked}
          onClick={() => { finish(active.snapshot()); setSelected(base.key); }}>{t("privateInboxRemove")}</button>}
        {!temporaryDevice && <><label className="btn sm upload-btn">
          <Camera size={14} strokeWidth={1.65} /> {t("cameraCapture")}
          <input key={pickerKey} type="file" onClick={() => { inputRead.current++; }} accept="image/*" capture="environment" disabled={inputLocked || !!files.length}
            onChange={(event) => { onPickFile(event.target.files?.[0]); event.target.value = ""; }} />
        </label>
        <label className="btn sm upload-btn">
          <ImagePlus size={14} strokeWidth={1.65} /> {t("importPdfOrImage")}
          <input key={pickerKey} type="file" onClick={() => { inputRead.current++; }} accept={TRIP_FILE_ACCEPT} disabled={inputLocked || !!files.length}
            onChange={(event) => { onPickFile(event.target.files?.[0]); event.target.value = ""; }} />
        </label></>}
        <VoiceMicButton key={active.key} locale={locale} contextHint="ingest" onActivity={setDictating} label={t("voiceStart")} t={t} disabled={offline || locked}
          onTranscript={(transcript) => setText((current) => current ? current + "\n" + transcript : transcript)}
          onError={(message) => toast(message)} />
        <button type="button" className="btn sm" disabled={inputLocked} onClick={() => void readFromClipboard()}>
          <ClipboardPaste size={14} strokeWidth={1.65} /> {t("pwaReadClipboard")}
        </button>
      </div>
      {dictating && <p className="muted small" role="status">{t("inputFinishVoice")}</p>}
      {reviewing && <section className="stack input-route" aria-label={t("inputReviewDestination")}>
        <div className="field">
          <span>{t("inputReviewDestination")}</span>
          <Select ariaLabel={t("inputReviewDestination")} value={target} disabled={inputLocked}
            onChange={(value) => setRoute({ target: value as IngestTarget,
              tripId: ["auto", "booking", "expense"].includes(value) ? tripId : "", visibility: "private" })}
            options={TARGETS.map((entry) => ({ value: entry.id, label: t(entry.label) }))} />
        </div>
        {acceptsTrip && trips.length > 0 && <div className="field">
          <span>{t("pwaTargetTrip")}</span>
          <Select ariaLabel={t("pwaTargetTrip")} value={tripId} disabled={inputLocked}
            onChange={(value) => setRoute({ tripId: value, visibility: "private" })}
            options={[{ value: "", label: t(target === "auto" && !file ? "quickOptionalTrip" : "tripSelectFirst") }, ...trips.map((trip) => ({ value: String(trip.id), label: b(trip.name) }))]} />
        </div>}
        {target === "auto" && !file && !tripId && trips.length > 0 && <p className="small muted">{t("vaultNoTripHint")}</p>}
        {acceptsTrip && destination && <p className="small muted">
          {destination.visibility === "private" ? t("tripOnlyPrivate") :
            t("tripTargetPeople") + " · " + destination.members.map((member) => member.display_name || member.username).join("、")}
        </p>}
        {acceptsTrip && tripId && !destination && <p className="notice warn small" role="alert">{t("quickTripMissing")}</p>}
        {target === "expense" && !trips.length && <p className="small muted">{t("noTrips")}</p>}
        {file && !canChooseSharing && <p role="alert" className="notice warn small">{t("tripTextOnlyTarget")}</p>}
        {canChooseSharing && (destination?.visibility === "shared" ?
          <TripVisibilityChoice label={t("tripFileVisibility")} value={visibility} disabled={inputLocked}
            onChange={(value) => setRoute({ visibility: value })} /> : <p className="small muted">{t("tripDocPrivateBadge")}</p>)}
      </section>}
      {moveError && <p className="notice warn small" role="alert">{t(moveError)}</p>}
      {moveToToday && baseOccupied && !submitting && <p className="muted small">{t("inputCaptureOccupied")}</p>}
      {text.length > 2000 && <p className="muted small">{t(text.length > 6000 ? "inputLongDraft" : "inputChatLength")}</p>}
      {hasInput && <div className="row-gap wrap">
        <span className="muted small" role="status">{t(active.saveLabel)}</span>
        {active.saveLabel === "inputSaveFailed" && <button type="button" className="btn sm ghost" disabled={inputLocked}
          onClick={() => void active.retrySave()}>{t("inputRetrySave")}</button>}
        {!temporaryDevice && <button type="button" className="btn sm ghost" disabled={inputLocked || handlingBackup}
          onClick={() => void downloadBackup()}>{t("inputBackupDownload")}</button>}
        {!source && !reviewing && !isTemporaryDevice() && <button type="button" className="today-text-link" disabled={inputLocked}
          onClick={() => selectDraft(base.key + ".capture." + newUploadId())}>{t("inputNewDraft")}</button>}
      </div>}
      {temporaryDevice ? <p className="muted small">{t("inputTemporaryNoUpload")}</p> : (
        <div className="row-gap wrap">
          <p className="muted small">{t("inputLocalRisk")}</p>
          {!source && <label className="btn sm ghost upload-btn">
            {t("inputBackupImport")}
            <input key={pickerKey} type="file" onClick={() => { inputRead.current++; }} accept=".json,application/json" disabled={inputLocked || handlingBackup}
              onChange={(event) => {
                const file = event.currentTarget.files?.[0];
                event.currentTarget.value = "";
                if (file) void importBackup(file);
              }} />
          </label>}
        </div>
      )}
      <div className="row-gap wrap">
        {!linkedChat && <button type="button" className="btn sm" disabled={chatBlocked}
          onClick={continueInChat}>{t(source ? "inputReturnChat" : "inputTodayChat")}</button>}
        {reviewing ? <button type="button" className="btn primary" disabled={blocked} onClick={() => void submit()}>
          {target !== "task" && <Sparkles size={14} strokeWidth={1.65} />}
          {target === "task" ? t(submitting ? "workSaving" : "quickPrivateTaskAdd")
            : submitting ? t("parsing")
            : reviewOrder ? t(trips.length ? "tripOrderReview" : "tripCreateImport")
            : t(target === "expense" ? "quickReceiptReview" : target === "vault" ? "quickVaultReviewBtn" : "pwaQuickImportRun")}
        </button> : <button type="button" className="btn primary" disabled={inputLocked || !hasInput}
          onClick={() => setReviewing(true)}>{t("inputReviewDestination")}</button>}
      </div>
    </div>
  </Modal>;
}
