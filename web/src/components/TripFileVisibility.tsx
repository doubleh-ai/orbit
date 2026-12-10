import { useId, useState } from "react";
import { api } from "../api";
import { useApp } from "../ctx";
import type { DocumentVisibility } from "../types";
import { Modal, Switch } from "../ui";

export interface TripUploadFile {
  file: File;
  visibility: DocumentVisibility;
}

export function TripVisibilityPreference() {
  const { state, t, run } = useApp();
  const [pending, setPending] = useState<DocumentVisibility | null>(null);
  const groupName = useId();
  async function save(value: DocumentVisibility) {
    setPending(value);
    try {
      await run(() => api("/api/me/preferences", "PATCH", { trip_document_visibility: value }));
    } finally {
      setPending(null);
    }
  }
  return (
    <div className="field">
      <span>{t("tripAccountDefault")}</span>
      <div className="row-gap wrap" role="radiogroup" aria-label={t("tripAccountDefault")}>
        {(["shared", "private"] as const).map((visibility) => (
          <label key={visibility} className="row-gap small">
            <input type="radio" name={groupName} value={visibility} disabled={pending !== null}
              checked={(pending ?? state.user.trip_document_visibility ?? "private") === visibility}
              onChange={() => void save(visibility)} />
            {t(visibility === "shared" ? "tripDocSharedBadge" : "tripDocPrivateBadge")}
          </label>
        ))}
      </div>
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
          <div key={i} className="list-row">
            <strong className="grow">{file.name}</strong>
            <label className="row-gap">
              <span>{t(visibility === "shared" ? "tripDocSharedBadge" : "tripDocPrivateBadge")}</span>
              <Switch checked={visibility === "shared"} label={t("tripShareFile", { name: file.name })}
                onChange={(share) => setEntries((prev) => prev.map((row, index) => index === i
                  ? { ...row, visibility: share ? "shared" : "private" } : row))} />
            </label>
          </div>
        ))}
        <div className="row-gap end">
          <button type="button" className="btn" onClick={onClose}>{t("cancel")}</button>
          <button type="button" className="btn primary" onClick={() => onAccept(entries)}>{acceptLabel}</button>
        </div>
      </div>
    </Modal>
  );
}
