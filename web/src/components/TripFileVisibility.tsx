import { useId, useState } from "react";
import { api } from "../api";
import { useApp } from "../ctx";
import type { DocumentVisibility } from "../types";
import { Modal } from "../ui";
import "../styles/trip-visibility.css";

export interface TripUploadFile {
  file: File;
  visibility: DocumentVisibility;
}

export function TripVisibilityChoice({ label, value, onChange, disabled = false }: {
  label: string;
  value: DocumentVisibility;
  onChange: (visibility: DocumentVisibility) => void;
  disabled?: boolean;
}) {
  const { t } = useApp();
  const groupName = useId();
  return (
    <fieldset className="trip-visibility-choice" disabled={disabled}>
      <legend>{label}</legend>
      <div className="trip-visibility-options">
        {(["shared", "private"] as const).map((option) => (
          <label key={option} data-selected={option === value}>
            <input type="radio" name={groupName} value={option} checked={option === value}
              onChange={() => onChange(option)} />
            {t(option === "shared" ? "tripDocSharedBadge" : "tripDocPrivateBadge")}
          </label>
        ))}
      </div>
    </fieldset>
  );
}

export function TripVisibilityPreference() {
  const { state, t, run } = useApp();
  const [pending, setPending] = useState<DocumentVisibility | null>(null);
  async function save(value: DocumentVisibility) {
    setPending(value);
    try {
      await run(() => api("/api/me/preferences", "PATCH", { trip_document_visibility: value }));
    } finally {
      setPending(null);
    }
  }
  return (
    <div className="trip-visibility-preference">
      <TripVisibilityChoice label={t("tripAccountDefault")} disabled={pending !== null}
        value={pending ?? state.user.trip_document_visibility ?? "private"} onChange={(value) => void save(value)} />
      <small className="muted">{t("tripAccountDefaultHelp")}</small>
    </div>
  );
}

export function TripFileReview({ files, initial, acceptLabel, hint, onAccept, onClose }: {
  files: File[];
  initial: DocumentVisibility;
  acceptLabel: string;
  hint?: string;
  onAccept: (entries: TripUploadFile[]) => void;
  onClose: () => void;
}) {
  const { t } = useApp();
  const [entries, setEntries] = useState<TripUploadFile[]>(() => files.map((file) => ({ file, visibility: initial })));
  return (
    <Modal title={t("tripReviewUploads")} closeLabel={t("close")} onClose={onClose}>
      <div className="stack">
        {hint && <p className="muted small">{hint}</p>}
        {entries.map(({ file, visibility }, i) => (
          <TripVisibilityChoice key={i} label={file.name} value={visibility}
            onChange={(next) => setEntries((prev) => prev.map((row, index) =>
              index === i ? { ...row, visibility: next } : row))} />
        ))}
        <div className="row-gap end trip-file-review-actions">
          <button type="button" className="btn" onClick={onClose}>{t("cancel")}</button>
          <button type="button" className="btn primary" onClick={() => onAccept(entries)}>{acceptLabel}</button>
        </div>
      </div>
    </Modal>
  );
}
