import { useEffect, useRef, useState, type ClipboardEvent } from "react";
import { Camera, ClipboardPaste, FileText, ImagePlus, Sparkles, X } from "lucide-react";
import { isTemporaryDevice } from "../devicePrivacy";
import { downloadDraftBackup, localDrafts, readDraftBackup, removeLocalDraft, type LocalDraft } from "../privateInbox";
import { api, newUploadId } from "../api";
import { bookingFile, prepareBookingReview } from "../bookingImport";
import { chatDraftKey, clearDraftReview, discardInputDraft, requestedDraftReview, restoreInputBackup, stageSharedInput, useInboxDrafts, useInputDraft, type DraftRoute, type IngestTarget } from "../chatDraft";
import { currentOfflineEpoch } from "../offlineVault";
import { isTripPdf, TRIP_FILE_ACCEPT, tripVaultFileFailure } from "../tripVaultUpload";
import { useApp } from "../ctx";
import type { Cabin } from "../types";
import { Modal, Select } from "../ui";
import { TripVisibilityChoice } from "./TripFileVisibility";
import { VoiceMicButton } from "./VoiceMicButton";

export interface QuickIngestInitial {
  text?: string;
  filename?: string;
  imageDataUrl?: string;
}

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
    const bytes = Uint8Array.from(atob(parts[2]), (c) => c.charCodeAt(0));
    return new File([bytes], initial.filename || "attachment." + parts[1].split("/")[1], { type: parts[1] });
  } catch { return null; }
}

function IngestAttachment({ file, remove, disabled }: { file: File; remove: () => void; disabled: boolean }) {
  const { t } = useApp();
  const [url, setUrl] = useState("");
  useEffect(() => {
    if (isTripPdf(file)) return;
    const next = URL.createObjectURL(file);
    setUrl(next);
    return () => URL.revokeObjectURL(next);
  }, [file]);
  return <div className="import-shot-bar">
    {url ? <img src={url} alt="" className="import-shot-thumb" /> : <FileText size={18} aria-hidden="true" />}
    <div className="import-shot-meta">
      <strong>{file.name}</strong>
      <span className="muted small">{Math.max(1, Math.round(file.size / 1024))} KB</span>
    </div>
    <button type="button" className="icon-btn sm" disabled={disabled} onClick={remove}
      aria-label={t("chatRemoveImage", { name: file.name })}><X size={14} strokeWidth={1.65} /></button>
  </div>;
}

type Props = { initial?: QuickIngestInitial | null; onClose: () => void };

export function QuickIngestModal(props: Props) {
  const { state } = useApp();
  return <QuickIngestForm key={state.user.id} {...props} />;
}

function QuickIngestForm({ initial, onClose }: Props) {
  const { state, locale, t, b, run, go, openDock, toast, offline } = useApp();
  const uid = state.user.id;
  const base = useInputDraft(chatDraftKey(uid));
  const [source] = useState(() => initial ? undefined : requestedDraftReview(uid));
  const [selected, setSelected] = useState<string>();
  const [importingShare, setImportingShare] = useState(!!initial);
  const [inbox, setInbox] = useState<LocalDraft[]>([]);
  const [submitting, setSubmitting] = useState(false);
  const [handlingBackup, setHandlingBackup] = useState(false);
  const [reviewing, setReviewing] = useState(!!source);
  const handledShare = useRef<QuickIngestInitial>();
  const active = useInputDraft(selected ?? source ?? base.key);
  const drafts = useInboxDrafts(uid, !source).filter((entry) => entry.key !== active.key);
  const { text, setText } = active;
  const temporaryDevice = isTemporaryDevice();
  const trips = state.projects.filter((p) => p.domain === "trip" && p.role !== "viewer");
  const originalTrip = active.key.match(/\.project\.(\d+)$/)?.[1];
  const route = active.info.route ?? (originalTrip && trips.some((trip) => String(trip.id) === originalTrip)
    ? { ...DEFAULT_ROUTE, tripId: originalTrip } : DEFAULT_ROUTE);
  const { target, tripId, visibility, inboxId } = route;
  const imports = inbox.filter((entry) => entry.id !== inboxId && !drafts.some((draft) => draft.inboxId === entry.id));
  const destination = trips.find((p) => String(p.id) === tripId);
  const files = active.info.files;
  const file = files[0]?.file;
  const hasInput = !!text.trim() || !!files.length;
  const locked = submitting || active.busy || !active.restored || importingShare;
  const acceptsTrip = target === "auto" || target === "booking" || target === "expense";
  const canChooseSharing = !!file && (target === "auto" || target === "booking");
  const choiceRequired = acceptsTrip && trips.length > 0 && !destination;
  const invalid = file && tripVaultFileFailure(file);
  const blocked = locked || offline || choiceRequired || !!invalid || (!!file && !canChooseSharing) || !hasInput
    || (temporaryDevice && !!file) || files.length > 1 || text.length > 6000 || (target === "expense" && !trips.length);
  const shareKeys = base.info.shares ?? [];
  const baseOccupied = !!base.text.trim() || !!base.info.files.length || !!base.info.route || base.busy;
  const fromShare = shareKeys.includes(active.key);
  const standalone = active.key.startsWith(base.key + ".capture.");
  const linkedChat = active.key !== base.key && !fromShare && !standalone && !source;
  const moveToToday = fromShare || standalone;

  useEffect(() => { clearDraftReview(uid); }, [uid]);
  useEffect(() => {
    if (!initial) { setImportingShare(false); return; }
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
    let live = true;
    void localDrafts(uid).then((rows) => { if (live) setInbox(rows); }).catch(() => undefined);
    return () => { live = false; };
  }, [uid]);

  function setRoute(patch: Partial<DraftRoute>) {
    active.update((current) => ({ ...current, route: { ...(current.route ?? route), ...patch } }));
  }

  function finish(sent: ReturnType<typeof active.snapshot>) {
    active.clearSent(sent, sent.details.files.map((entry) => entry.id));
    const remaining = active.snapshot();
    if (fromShare && !remaining.text && !remaining.details.files.length) {
      base.update((current) => ({ ...current, shares: current.shares?.filter((key) => key !== sent.key) }));
    }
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
    setSelected(key);
    setReviewing(false);
  }

  function onPickFile(picked: File | undefined) {
    if (!picked || locked || isTemporaryDevice()) return;
    const id = newUploadId();
    active.update((current) => {
      if (current.files.length) return current;
      return {
        ...current, files: [{ id, file: picked }],
        route: current.route && { ...current.route, visibility: "private" },
      };
    });
  }

  async function readFromClipboard() {
    const epoch = currentOfflineEpoch();
    function readText(value: string) {
      if (epoch !== currentOfflineEpoch() || !value.trim()) return false;
      setText((current) => current ? current + "\n" + value : value);
      return true;
    }
    try {
      if (navigator.clipboard && typeof navigator.clipboard.read === "function") {
        const items = await navigator.clipboard.read();
        for (const item of items) {
          const imgType = item.types.find((type) => TRIP_FILE_ACCEPT.split(",").includes(type));
          if (imgType) {
            if (isTemporaryDevice()) { toast(t("inputTemporaryNoUpload")); return; }
            const blob = await item.getType(imgType);
            if (epoch !== currentOfflineEpoch()) return;
            if (active.snapshot().details.files.length) { toast(t("inputOneFile")); return; }
            onPickFile(new File([blob], "clipboard." + imgType.split("/")[1], { type: imgType }));
            toast(t("pwaClipboardReadOk"));
            return;
          }
          if (item.types.includes("text/plain") && readText(await (await item.getType("text/plain")).text())) {
            toast(t("pwaClipboardReadOk"));
            return;
          }
        }
      }
      if (navigator.clipboard && typeof navigator.clipboard.readText === "function" && readText(await navigator.clipboard.readText())) {
        toast(t("pwaClipboardReadOk"));
        return;
      }
      toast(t("pwaClipboardEmpty"));
    } catch { toast(t("pwaClipboardDenied")); }
  }

  function onPaste(event: ClipboardEvent<HTMLTextAreaElement>) {
    const picked = Array.from(event.clipboardData.files).find((item) => item.type.startsWith("image/") || isTripPdf(item));
    if (!picked) return;
    if (!event.clipboardData.getData("text/plain")) event.preventDefault();
    if (active.snapshot().details.files.length) { toast(t("inputOneFile")); return; }
    onPickFile(picked);
  }

  async function downloadBackup() {
    if (locked || handlingBackup || isTemporaryDevice()) return;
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
    if (locked || handlingBackup || isTemporaryDevice()) return;
    const epoch = currentOfflineEpoch();
    const current = () => epoch === currentOfflineEpoch();
    const key = base.key + ".capture." + newUploadId();
    setHandlingBackup(true);
    try {
      const draft = await readDraftBackup(file);
      if (await restoreInputBackup(key, draft.text, draft.files.map((file) => ({ file, id: newUploadId() })), current)) {
        selectDraft(key);
        toast(t("inputBackupImported"));
      }
    } catch { toast(t("inputBackupInvalid")); }
    finally { setHandlingBackup(false); }
  }

  function continueInChat() {
    if (locked || linkedChat || !hasInput || text.length > 2000 || (moveToToday && (baseOccupied || !base.restored))) return;
    const sent = active.snapshot();
    if (moveToToday) {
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
    const release = active.reserve();
    if (!release) return;
    const sent = active.snapshot();
    const epoch = currentOfflineEpoch();
    setSubmitting(true);
    try {
      if (file && canChooseSharing) {
        let trip = destination?.id;
        if (!trip) {
          const created = await run(() => api<{ id: number }>("/api/projects", "POST", {
            domain: "trip", name: t("tripNewImportName"), timezone: state.timezones.home.tz,
          }));
          if (!created || epoch !== currentOfflineEpoch()) return;
          trip = created.id;
        }
        prepareBookingReview({ draftId: inboxId, uid, tripId: trip, upload: bookingFile(file), text: sent.text.trim(), visibility: destination ? visibility : "private" });
        finish(sent);
        onClose();
        go("trips");
        return;
      }
      const res = await run(() =>
        api<{ ok: boolean; kind: string; cabin: Cabin; summary: string; trip_id?: number; document_id?: string | null; ids?: number[] }>(
          "/api/pwa/quick-ingest", "POST",
          { text: sent.text.trim(), target, trip_id: acceptsTrip ? destination?.id ?? null : null, visibility: "private" },
        ),
      );
      if (res && epoch === currentOfflineEpoch()) {
        finish(sent);
        if (inboxId) await discard(inboxId);
        if (res.trip_id) {
          try { sessionStorage.setItem("orbit.focus_trip_id", String(res.trip_id)); } catch { /* browser storage unavailable */ }
        }
        toast(res.document_id && res.ids?.length === 0 ? t("pwaTripImageArchived") : t("pwaIngestSuccess", { summary: res.summary }));
        onClose();
        if (res.cabin) go(res.cabin);
      }
    } finally { release(); setSubmitting(false); }
  }

  return <Modal title={t("pwaQuickImportTitle")} closeLabel={t("close")} onClose={() => { if (!submitting) onClose(); }}>
    <div className="stack input-capture">
      {!hasInput && !isTemporaryDevice() && !offline && <button type="button" className="btn sm ghost" disabled={locked} onClick={() => {
        sessionStorage.setItem("orbit.focus_agents_tab", "time");
        sessionStorage.setItem("orbit.google.open", "1");
        onClose();
        go("agents");
        window.dispatchEvent(new Event("orbit:google"));
      }}>{t("gDetails")}</button>}
      {!source && !!shareKeys.length && <Select ariaLabel={t("inputDraftChoice")} value={active.key}
        disabled={locked} onChange={selectDraft}
        options={[{ value: base.key, label: t("inputTodayDraft") },
          ...(linkedChat || standalone ? [{ value: active.key, label: t("inputEditing") }] : []),
          ...shareKeys.map((key, index) => ({ value: key, label: t("inputSharedDraft", { n: index + 1 }) }))]} />}
      {!source && (imports.length > 0 || drafts.length > 0) && <details className="private-inbox small">
        <summary>{t("privateInboxTitle")}</summary>
        <p>{t("inputPrivateHint")}</p>
        <div className="private-inbox-list">
          {drafts.map((entry) => <div key={entry.key} className="private-inbox-item">
            <div><strong>{entry.label}</strong>{!!entry.created && <p className="muted">{new Date(entry.created).toLocaleString(locale)}</p>}</div>
            <button type="button" className="btn sm" disabled={locked}
              onClick={() => selectDraft(entry.key)}>{t("privateInboxOpen")}</button>
            <button type="button" className="btn ghost sm" disabled={locked}
              onClick={() => {
                discardInputDraft(uid, entry.key);
                if (entry.inboxId) void discard(entry.inboxId);
              }}>{t("privateInboxRemove")}</button>
          </div>)}
          {imports.map((entry) => <div key={entry.id} className="private-inbox-item">
            <div><strong>{entry.file?.name || entry.text.slice(0, 60)}</strong><p className="muted">{new Date(entry.created).toLocaleString(locale)}</p></div>
            <button type="button" className="btn sm" disabled={locked || hasInput || linkedChat} onClick={() => {
              setText(entry.text);
              active.update((current) => ({ ...current, files: entry.file ? [{ id: newUploadId(), file: entry.file }] : [],
                route: { ...DEFAULT_ROUTE, tripId: String(entry.tripId ?? ""), inboxId: entry.id } }));
            }}>{t("privateInboxOpen")}</button>
            <button type="button" className="btn ghost sm" disabled={locked} onClick={() => void discard(entry.id)}>{t("privateInboxRemove")}</button>
          </div>)}
        </div>
      </details>}
      <textarea className="area" rows={4} value={text} onChange={(event) => {
        const value = event.target.value;
        setText(value);
        if (!value.trim() && !files.length && inboxId) {
          active.update((current) => ({ ...current, route: undefined }));
          void discard(inboxId);
        }
      }} onPaste={onPaste}
        aria-label={t("pwaQuickImportTitle")} placeholder={t("pwaQuickImportPh")} maxLength={Math.max(6000, text.length)} disabled={locked} autoFocus />
      {files.map((entry) => <IngestAttachment key={entry.id} file={entry.file} disabled={locked} remove={() => {
        active.update((current) => ({ ...current, files: current.files.filter((item) => item.id !== entry.id),
          route: current.route && (text.trim() || current.files.length > 1)
            ? { ...current.route, visibility: "private" } : undefined }));
        if (inboxId && !text.trim() && files.length === 1) void discard(inboxId);
      }} />)}
      {invalid && <p role="alert" className="notice warn small">{t(invalid.reason)}</p>}
      {files.length > 1 && <p className="muted small">{t("inputOneFile")}</p>}
      <div className="row-gap wrap">
        {fromShare && !hasInput && <button type="button" className="btn sm" disabled={locked}
          onClick={() => { finish(active.snapshot()); setSelected(base.key); }}>{t("privateInboxRemove")}</button>}
        {!temporaryDevice && <><label className="btn sm upload-btn">
          <Camera size={14} strokeWidth={1.65} /> {t("cameraCapture")}
          <input type="file" accept="image/*" capture="environment" disabled={locked || !!files.length}
            onChange={(event) => { onPickFile(event.target.files?.[0]); event.target.value = ""; }} />
        </label>
        <label className="btn sm upload-btn">
          <ImagePlus size={14} strokeWidth={1.65} /> {t("importPdfOrImage")}
          <input type="file" accept={TRIP_FILE_ACCEPT} disabled={locked || !!files.length}
            onChange={(event) => { onPickFile(event.target.files?.[0]); event.target.value = ""; }} />
        </label></>}
        <VoiceMicButton key={active.key} locale={locale} contextHint="ingest" label={t("voiceStart")} t={t} disabled={locked}
          onTranscript={(transcript) => setText((current) => current ? current + "\n" + transcript : transcript)}
          onError={(message) => toast(message)} />
        <button type="button" className="btn sm" disabled={locked} onClick={() => void readFromClipboard()}>
          <ClipboardPaste size={14} strokeWidth={1.65} /> {t("pwaReadClipboard")}
        </button>
      </div>
      {reviewing && <section className="stack input-route" aria-label={t("inputReviewDestination")}>
        <div className="field">
          <span>{t("inputReviewDestination")}</span>
          <Select ariaLabel={t("inputReviewDestination")} value={target} disabled={locked}
            onChange={(value) => setRoute({ target: value as IngestTarget, tripId: "", visibility: "private" })}
            options={TARGETS.map((entry) => ({ value: entry.id, label: t(entry.label) }))} />
        </div>
        {acceptsTrip && trips.length > 0 && <div className="field">
          <span>{t("pwaTargetTrip")}</span>
          <Select ariaLabel={t("pwaTargetTrip")} value={tripId} disabled={locked}
            onChange={(value) => setRoute({ tripId: value, visibility: "private" })}
            options={[{ value: "", label: t("tripSelectFirst") }, ...trips.map((trip) => ({ value: String(trip.id), label: b(trip.name) }))]} />
        </div>}
        {acceptsTrip && destination && <p className="small muted">
          {destination.visibility === "private" ? t("tripOnlyPrivate") :
            t("tripTargetPeople") + " · " + destination.members.map((member) => member.display_name || member.username).join("、")}
        </p>}
        {target === "expense" && !trips.length && <p className="small muted">{t("noTrips")}</p>}
        {file && !canChooseSharing && <p role="alert" className="notice warn small">{t("tripTextOnlyTarget")}</p>}
        {canChooseSharing && (destination?.visibility === "shared" ?
          <TripVisibilityChoice label={t("tripFileVisibility")} value={visibility} disabled={locked}
            onChange={(value) => setRoute({ visibility: value })} /> : <p className="small muted">{t("tripDocPrivateBadge")}</p>)}
      </section>}
      {fromShare && baseOccupied && <p className="muted small">{t("inputCaptureOccupied")}</p>}
      {text.length > 2000 && <p className="muted small">{t("inputChatLength")}</p>}
      {hasInput && <div className="row-gap wrap">
        <span className="muted small" role="status">{t(active.saveLabel)}</span>
        {active.saveLabel === "inputSaveFailed" && <button type="button" className="btn sm ghost" disabled={locked}
          onClick={() => void active.retrySave()}>{t("inputRetrySave")}</button>}
        {!temporaryDevice && <button type="button" className="btn sm ghost" disabled={locked || handlingBackup}
          onClick={() => void downloadBackup()}>{t("inputBackupDownload")}</button>}
        {!source && !reviewing && !isTemporaryDevice() && <button type="button" className="today-text-link" disabled={locked}
          onClick={() => selectDraft(base.key + ".capture." + newUploadId())}>{t("inputNewDraft")}</button>}
      </div>}
      {temporaryDevice ? <p className="muted small">{t("inputTemporaryNoUpload")}</p> : (
        <div className="row-gap wrap">
          <p className="muted small">{t("inputLocalRisk")}</p>
          {!source && <label className="btn sm ghost upload-btn">
            {t("inputBackupImport")}
            <input type="file" accept=".json,application/json" disabled={locked || handlingBackup}
              onChange={(event) => {
                const file = event.currentTarget.files?.[0];
                event.currentTarget.value = "";
                if (file) void importBackup(file);
              }} />
          </label>}
        </div>
      )}
      <div className="row-gap wrap">
        {!linkedChat && <button type="button" className="btn sm" disabled={locked || !hasInput || text.length > 2000 || (moveToToday && (baseOccupied || !base.restored))}
          onClick={continueInChat}>{t(source ? "inputReturnChat" : "inputTodayChat")}</button>}
        {reviewing ? <button type="button" className="btn primary" disabled={blocked} onClick={() => void submit()}>
          <Sparkles size={14} strokeWidth={1.65} /> {submitting ? t("parsing") : file ? t(trips.length ? "tripOrderReview" : "tripCreateImport") : t("pwaQuickImportRun")}
        </button> : <button type="button" className="btn primary" disabled={locked || !hasInput}
          onClick={() => setReviewing(true)}>{t("inputReviewDestination")}</button>}
      </div>
    </div>
  </Modal>;
}
