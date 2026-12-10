import { useState, type ClipboardEvent } from "react";
import { Camera, ClipboardPaste, ImagePlus, Sparkles, X } from "lucide-react";
import { api } from "../api";
import { useApp } from "../ctx";
import type { Cabin, DocumentVisibility } from "../types";
import { Modal, Select, Switch } from "../ui";
import { VoiceMicButton } from "./VoiceMicButton";

export interface QuickIngestInitial {
  text?: string;
  filename?: string;
  imageDataUrl?: string;
}

type IngestTarget = "auto" | "booking" | "expense" | "vault" | "task";

const ALLOWED_MIMES = new Set(["image/png", "image/jpeg", "image/webp"]);

async function compressImage(file: File): Promise<string> {
  const raw = await new Promise<string>((resolve) => {
    const reader = new FileReader();
    reader.onload = () => resolve(typeof reader.result === "string" ? reader.result : "");
    reader.onerror = () => resolve("");
    reader.readAsDataURL(file);
  });
  if (!raw) return "";
  try {
    const img = await new Promise<HTMLImageElement>((resolve, reject) => {
      const el = new Image();
      el.onload = () => resolve(el);
      el.onerror = () => reject(new Error("decode"));
      el.src = raw;
    });
    const maxSide = 1920;
    if (raw.length <= 1_600_000 && img.naturalWidth <= maxSide && img.naturalHeight <= maxSide) return raw;
    const scale = Math.min(1, maxSide / Math.max(img.naturalWidth || 1, img.naturalHeight || 1));
    const canvas = document.createElement("canvas");
    canvas.width = Math.max(1, Math.round((img.naturalWidth || 1) * scale));
    canvas.height = Math.max(1, Math.round((img.naturalHeight || 1) * scale));
    const ctx = canvas.getContext("2d");
    if (!ctx) return raw;
    ctx.drawImage(img, 0, 0, canvas.width, canvas.height);
    const out = canvas.toDataURL("image/jpeg", 0.86);
    return out.length < raw.length ? out : raw;
  } catch {
    return raw;
  }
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
    const page = agentPage.current;
    const selected = cabin === "trips" && page?.userId === state.user.id && page.cabin === cabin
      ? trips.find((trip) => trip.id === page.selection.project_id) : undefined;
    return String(selected?.id ?? trips[0]?.id ?? "");
  });
  const [imageVisibility, setImageVisibility] = useState<DocumentVisibility | null>(null);
  const shareImage = (imageVisibility ?? state.user.trip_document_visibility) === "shared";
  const [text, setText] = useState(initial?.text || "");
  const [shotName, setShotName] = useState(initial?.filename || "");
  const [shotData, setShotData] = useState(initial?.imageDataUrl || "");
  const [submitting, setSubmitting] = useState(false);
  const canChooseSharing = !!shotData && (target === "auto" || target === "booking")
    && trips.some((trip) => String(trip.id) === tripId);

  async function onPickFile(file: File | undefined) {
    if (!file) return;
    if (file.type && !ALLOWED_MIMES.has(file.type)) {
      toast(t("chatImageFormat"));
      return;
    }
    setShotName(file.name || "capture.png");
    const dataUrl = await compressImage(file);
    if (!dataUrl) {
      toast(t("chatImageInvalid"));
      return;
    }
    setShotData(dataUrl);
  }

  async function readFromClipboard() {
    try {
      if (navigator.clipboard && typeof navigator.clipboard.read === "function") {
        const items = await navigator.clipboard.read();
        for (const item of items) {
          const imgType = item.types.find((tp) => ALLOWED_MIMES.has(tp));
          if (imgType) {
            const blob = await item.getType(imgType);
            const file = new File([blob], "clipboard.png", { type: imgType });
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
      if (item.type.startsWith("image/")) {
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
    if (submitting || (!text.trim() && !shotData)) return;
    setSubmitting(true);
    try {
      const res = await run(() =>
        api<{ ok: boolean; kind: string; cabin: Cabin; summary: string; trip_id?: number; document_id?: string | null; ids?: number[] }>(
          "/api/pwa/quick-ingest",
          "POST",
          {
            text: text.trim(),
            image_data_url: shotData,
            filename: shotName,
            target,
            trip_id: tripId ? Number(tripId) : null,
            visibility: canChooseSharing && shareImage ? "shared" : "private",
          },
        ),
      );
      if (res) {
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
        <p className="muted small">{t("pwaQuickImportHint")}</p>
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
        {(target === "auto" || target === "booking" || target === "expense") && trips.length > 0 && (
          <div className="field">
            <span>{t("pwaTargetTrip")}</span>
            <Select
              ariaLabel={t("pwaTargetTrip")}
              value={tripId}
              onChange={(id) => { setTripId(id); setImageVisibility(null); }}
              options={trips.map((p) => ({ value: String(p.id), label: b(p.name) }))}
            />
          </div>
        )}
        {canChooseSharing && (
          <label className="row-gap wrap">
            <span>{t("pwaShareTripImage")}</span>
            <Switch checked={shareImage} onChange={(shared) => setImageVisibility(shared ? "shared" : "private")} label={t("pwaShareTripImage")} />
            <span className="muted small">{t(shareImage ? "tripDocSharedBadge" : "tripDocPrivateBadge")}</span>
          </label>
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
        {shotData && (
          <div className="import-shot-bar">
            <img src={shotData} alt={shotName || t("pwaPickPhoto")} className="import-shot-thumb" />
            <div className="import-shot-meta">
              <strong>{shotName || t("pwaPickPhoto")}</strong>
              <span className="muted small">{Math.max(1, Math.round((shotData.length * 0.75) / 1024))} KB</span>
            </div>
            <button
              type="button"
              className="icon-btn sm"
              onClick={() => { setShotName(""); setShotData(""); }}
              aria-label={t("clearShot")}
            >
              <X size={14} strokeWidth={1.7} />
            </button>
          </div>
        )}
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
            <ImagePlus size={14} strokeWidth={1.75} /> {t("photoLibrary")}
            <input
              type="file"
              accept="image/png,image/jpeg,image/webp"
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
          <button
            type="button"
            className="btn primary"
            disabled={submitting || (!text.trim() && !shotData)}
            onClick={() => void submit()}
          >
            <Sparkles size={14} strokeWidth={1.75} /> {submitting ? t("parsing") : t("pwaQuickImportRun")}
          </button>
        </div>
      </div>
    </Modal>
  );
}
