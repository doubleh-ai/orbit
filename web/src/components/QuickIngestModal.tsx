import { useEffect, useState, type ClipboardEvent } from "react";
import { Camera, ClipboardPaste, FileText, ImagePlus, Sparkles, X } from "lucide-react";
import { isTemporaryDevice } from "../devicePrivacy";
import { localDrafts, removeLocalDraft, savePrivateInbox, type LocalDraft } from "../privateInbox";
import { api } from "../api";
import { bookingFile, prepareBookingReview } from "../bookingImport";
import { isTripPdf, TRIP_FILE_ACCEPT, tripVaultFileFailure } from "../tripVaultUpload";
import { useApp } from "../ctx";
import type { Cabin, DocumentVisibility } from "../types";
import { Modal, Select } from "../ui";
import { TripVisibilityChoice } from "./TripFileVisibility";
import { VoiceMicButton } from "./VoiceMicButton";

export interface QuickIngestInitial {
  text?: string;
  filename?: string;
  imageDataUrl?: string;
}

type IngestTarget = "auto" | "booking" | "expense" | "vault" | "task";

function sharedFile(initial?: QuickIngestInitial | null) {
  if (!initial?.imageDataUrl) return null;
  const parts = /^data:(image\/(?:png|jpeg|webp)|application\/pdf);base64,(.*)$/i.exec(initial.imageDataUrl);
  if (!parts) return null;
  try {
    const bytes = Uint8Array.from(atob(parts[2]), (c) => c.charCodeAt(0));
    return new File([bytes], initial.filename || "attachment." + parts[1].split("/")[1], { type: parts[1] });
  } catch { return null; }
}

export function QuickIngestModal({
  initial,
  onClose,
}: {
  initial?: QuickIngestInitial | null;
  onClose: () => void;
}) {
  const { agentPage, state, cabin, locale, t, b, run, go, toast } = useApp();
  const trips = state.projects.filter((p) => p.domain === "trip" && p.role !== "viewer");
  const [target, setTarget] = useState<IngestTarget>("auto");
  const [tripId, setTripId] = useState<string>(() => {
    if (initial) return "";
    const page = agentPage.current;
    const selected = cabin === "trips" && page?.userId === state.user.id && page.cabin === cabin
      ? trips.find((trip) => trip.id === page.selection.project_id) : undefined;
    return String(selected?.id ?? (trips.length === 1 ? trips[0].id : ""));
  });
  const [imageVisibility, setImageVisibility] = useState<DocumentVisibility | null>(null);
  const effectiveVisibility = imageVisibility ?? state.user.trip_document_visibility ?? "private";
  const [text, setText] = useState(initial?.text || "");
  const [file, setFile] = useState(() => sharedFile(initial));
  const [shotUrl, setShotUrl] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [inbox, setInbox] = useState<LocalDraft[]>([]);
  const [activeDraft, setActiveDraft] = useState("");
  const uid = state.user.id;
  const destination = trips.find(p => String(p.id) === tripId);
  useEffect(() => {
    let live = true;
    void localDrafts(uid).then(rows => { if (live) setInbox(rows); }).catch(() => undefined);
    return () => { live = false; };
  }, [uid]);
  async function saveLocal() {
    setSubmitting(true);
    try {
      await savePrivateInbox(text, file ? [file] : [], uid, acceptsTrip ? destination?.id : undefined);
      toast(t("privateInboxSaved"));
      onClose();
    } catch { toast(t("tripDraftNotStored")); }
    finally { setSubmitting(false); }
  }
  async function discard(id: string) {
    try {
      await removeLocalDraft(uid, id);
      setInbox(rows => rows.filter(d => d.id !== id));
      setActiveDraft("");
    } catch { toast(t("actionFailed")); }
  }
  const canChooseSharing = !!file && (target === "auto" || target === "booking");
  const acceptsTrip = target === "auto" || target === "booking" || target === "expense";
  const choiceRequired = acceptsTrip && trips.length > 0 && !trips.some((trip) => String(trip.id) === tripId);
  const invalid = file && tripVaultFileFailure(file);
  const blocked = submitting || choiceRequired || !!invalid || (!!file && !canChooseSharing) || (!text.trim() && !file)
    || (target === "expense" && !trips.length);

  useEffect(() => {
    if (!file || isTripPdf(file)) { setShotUrl(""); return; }
    const url = URL.createObjectURL(file);
    setShotUrl(url);
    return () => URL.revokeObjectURL(url);
  }, [file]);

  function onPickFile(picked: File | undefined) {
    if (!picked || submitting) return;
    setActiveDraft("");
    setImageVisibility(null);
    setFile(picked);
  }

  async function readFromClipboard() {
    try {
      if (navigator.clipboard && typeof navigator.clipboard.read === "function") {
        const items = await navigator.clipboard.read();
        for (const item of items) {
          const imgType = item.types.find((tp) => TRIP_FILE_ACCEPT.split(",").includes(tp));
          if (imgType) {
            const blob = await item.getType(imgType);
            const file = new File([blob], "clipboard." + imgType.split("/")[1], { type: imgType });
            await onPickFile(file);
            toast(t("pwaClipboardReadOk"));
            return;
          }
          if (item.types.includes("text/plain")) {
            const blob = await item.getType("text/plain");
            const str = (await blob.text()).trim();
            if (str) {
              setText(str);
              toast(t("pwaClipboardReadOk"));
              return;
            }
          }
        }
      }
      if (navigator.clipboard && typeof navigator.clipboard.readText === "function") {
        const str = (await navigator.clipboard.readText()).trim();
        if (str) {
          setText(str);
          toast(t("pwaClipboardReadOk"));
          return;
        }
      }
      toast(t("pwaClipboardEmpty"));
    } catch {
      toast(t("pwaClipboardDenied"));
    }
  }

  function onPaste(e: ClipboardEvent<HTMLTextAreaElement>) {
    const items = e.clipboardData?.items;
    if (!items) return;
    for (const item of Array.from(items)) {
      if (item.type.startsWith("image/") || item.type === "application/pdf") {
        const file = item.getAsFile();
        if (file) {
          e.preventDefault();
          void onPickFile(file);
          return;
        }
      }
    }
  }

  async function submit() {
    if (blocked) return;
    setSubmitting(true);
    try {
      if (file && canChooseSharing) {
        let selected = Number(tripId);
        if (!selected) {
          const created = await run(() => api<{ id: number }>("/api/projects", "POST", {
            domain: "trip", name: t("tripNewImportName"), timezone: state.timezones.home.tz,
          }));
          if (!created) return;
          selected = created.id;
        }
        prepareBookingReview({ draftId: activeDraft, uid: state.user.id, tripId: selected, upload: bookingFile(file), text: text.trim(), visibility: effectiveVisibility });
        onClose();
        go("trips");
        return;
      }
      const res = await run(() =>
        api<{ ok: boolean; kind: string; cabin: Cabin; summary: string; trip_id?: number; document_id?: string | null; ids?: number[] }>(
          "/api/pwa/quick-ingest",
          "POST",
          {
            text: text.trim(),
            target,
            trip_id: acceptsTrip && tripId ? Number(tripId) : null,
            visibility: "private",
          },
        ),
      );
      if (res) {
        if (activeDraft && !inbox.find(d => d.id === activeDraft)?.file) await discard(activeDraft);
        if (res.trip_id) {
          try { sessionStorage.setItem("orbit.focus_trip_id", String(res.trip_id)); } catch { /* ignore */ }
        }
        toast(res.document_id && res.ids?.length === 0
          ? t("pwaTripImageArchived")
          : t("pwaIngestSuccess", { summary: res.summary }));
        onClose();
        if (res.cabin) go(res.cabin);
      }
    } finally {
      setSubmitting(false);
    }
  }

  const targets: { id: IngestTarget; label: string }[] = [
    { id: "auto", label: t("pwaTargetAuto") },
    { id: "booking", label: t("pwaTargetBooking") },
    { id: "expense", label: t("pwaTargetExpense") },
    { id: "vault", label: t("pwaTargetVault") },
    { id: "task", label: t("pwaTargetTask") },
  ];

  return (
    <Modal title={t("pwaQuickImportTitle")} closeLabel={t("close")} onClose={onClose}>
      <div className="stack">
        <p className="muted small">{t("tripQuickHint")}</p>
        {inbox.length > 0 && <details className="private-inbox small">
          <summary>{t("privateInboxTitle")} · {inbox.length}</summary>
          <p>{t("privateInboxHint")}</p>
          <div className="private-inbox-list">
            {inbox.map(d => <div key={d.id} className="private-inbox-item">
              <div>
                <strong>{d.file?.name || d.text.slice(0, 60)}</strong>
                <p className="muted">{new Date(d.created).toLocaleString(locale)}</p>
              </div>
              <button type="button" className="btn sm" disabled={submitting || !!file || !!text.trim()} onClick={() => {
                setText(d.text); setFile(d.file ?? null); setTripId(String(d.tripId ?? ""));
                setTarget("auto"); setImageVisibility("private"); setActiveDraft(d.id);
              }}>{t("privateInboxOpen")}</button>
              <button type="button" className="btn ghost sm" disabled={submitting} onClick={() => void discard(d.id)}>{t("privateInboxRemove")}</button>
            </div>)}
          </div>
        </details>}
        <div className="chips">
          {targets.map((tg) => (
            <button
              key={tg.id}
              type="button"
              className="chip pick"
              data-on={target === tg.id}
              onClick={() => setTarget(tg.id)}
            >
              {tg.label}
            </button>
          ))}
        </div>
        {acceptsTrip && trips.length > 0 && (
          <div className="field">
            <span>{t("pwaTargetTrip")}</span>
            <Select
              ariaLabel={t("pwaTargetTrip")}
              value={tripId}
              onChange={(id) => { setTripId(id); setImageVisibility(null); }}
              options={[{ value: "", label: t("tripSelectFirst") }, ...trips.map((p) => ({ value: String(p.id), label: b(p.name) + (p.start_date ? " · " + p.start_date : "") }))]}
            />
          </div>
        )}
        {acceptsTrip && destination && <p className="small muted">
          {destination.visibility === "private" ? t("tripOnlyPrivate") :
            t("tripTargetPeople") + " · " + destination.members.map(m => m.display_name || m.username).join("、")}
          {canChooseSharing && <> · {t("tripPrivateFileHint")}</>}
        </p>}
        {target === "expense" && !trips.length && <p className="small muted">{t("noTrips")}</p>}
        {canChooseSharing && <p className="small muted">{t("tripFileQuickHint")}</p>}
        {canChooseSharing && (
          <TripVisibilityChoice label={t("tripFileVisibility")} value={effectiveVisibility} onChange={setImageVisibility} />
        )}
        <textarea
          className="area"
          rows={4}
          value={text}
          onChange={(e) => setText(e.target.value)}
          onPaste={onPaste}
          placeholder={t("pwaQuickImportPh")}
          autoFocus
        />
        {file && (
          <div className="import-shot-bar">
            {shotUrl ? <img src={shotUrl} alt={file.name} className="import-shot-thumb" /> : <FileText size={18} />}
            <div className="import-shot-meta">
              <strong>{file.name}</strong>
              <span className="muted small">{Math.max(1, Math.round(file.size / 1024))} KB</span>
            </div>
            <button
              type="button"
              className="icon-btn sm"
              onClick={() => { setFile(null); setImageVisibility(null); }}
              aria-label={t("clearShot")}
            >
              <X size={14} strokeWidth={1.7} />
            </button>
          </div>
        )}
        {invalid && <p role="alert" className="notice warn small">{t(invalid.reason)}</p>}
        {file && !canChooseSharing && <p role="alert" className="notice warn small">{t("tripTextOnlyTarget")}</p>}
        <div className="row-gap wrap">
          <label className="btn sm upload-btn">
            <Camera size={14} strokeWidth={1.75} /> {t("cameraCapture")}
            <input
              type="file"
              accept="image/*"
              capture="environment"
              onChange={(e) => { void onPickFile(e.target.files?.[0]); e.target.value = ""; }}
            />
          </label>
          <label className="btn sm upload-btn">
            <ImagePlus size={14} strokeWidth={1.75} /> {t("importPdfOrImage")}
            <input
              type="file"
              accept={TRIP_FILE_ACCEPT}
              onChange={(e) => { void onPickFile(e.target.files?.[0]); e.target.value = ""; }}
            />
          </label>
          <VoiceMicButton
            locale={locale}
            contextHint="ingest"
            label={t("voiceStart")}
            t={t}
            onTranscript={(tr) => setText((cur) => (cur ? `${cur}\n${tr}` : tr))}
            onError={(msg) => toast(msg)}
          />
          <button type="button" className="btn sm" onClick={() => void readFromClipboard()}>
            <ClipboardPaste size={14} strokeWidth={1.75} /> {t("pwaReadClipboard")}
          </button>
          <div className="grow" />
          {!isTemporaryDevice() && <button type="button" className="btn sm" title={t("privateInboxHint")}
            disabled={submitting || (!file && !text.trim()) || !!invalid} onClick={() => void saveLocal()}>{t("privateInboxSave")}</button>}
          <button
            type="button"
            className="btn primary"
            disabled={blocked}
            onClick={() => void submit()}
          >
            <Sparkles size={14} strokeWidth={1.75} /> {submitting ? t("parsing") : file ? t(trips.length ? "tripOrderReview" : "tripCreateImport") : t("pwaQuickImportRun")}
          </button>
        </div>
      </div>
    </Modal>
  );
}
