import { useId, useState } from "react";
import { Lock, Users } from "lucide-react";
import { api } from "../api";
import { expectedSettings } from "../preferenceSync";
import { useApp } from "../ctx";
import type { DocumentVisibility } from "../types";
import { Modal } from "../ui";
import { AttachmentTile } from "./AttachmentTile";
import { isTripPdf, tripVaultFileFailure } from "../tripVaultUpload";
import "../styles/trip-visibility.css";

export interface TripUploadFile {
  file: File;
  visibility: DocumentVisibility;
}

export type RestoredDocument = {
  visibility: DocumentVisibility;
  fileOnly: boolean;
  matches: boolean;
  accessChanged: boolean;
};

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
      const patch = { trip_document_visibility: value };
      await run(() => api("/api/me/preferences", "PATCH", patch, expectedSettings(state.user, patch)));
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

export function TripFileReview({ files, initial, restored, extract, acceptLabel, hint, audience, sharedHint, members, accessChanged, onRefresh, onAccept, onClose }: {
  files: File[];
  initial: DocumentVisibility;
  restored?: ReadonlyMap<File, RestoredDocument>;
  extract: boolean;
  acceptLabel: string;
  hint: (entries: TripUploadFile[], mixed: boolean) => string;
  audience: Record<DocumentVisibility, string | undefined>;
  sharedHint: string;
  members: string[];
  accessChanged?: boolean;
  onRefresh: () => Promise<void>;
  onAccept: (entries: TripUploadFile[]) => void;
  onClose: () => void;
}) {
  const { t } = useApp();
  const [reviewed, setReviewed] = useState(audience);
  const [entries, setEntries] = useState(() => files.map((file, index) => ({
    file, index, visibility: restored?.get(file)?.visibility ?? initial,
  })));
  const mixed = extract && entries.some(entry => restored?.get(entry.file)?.fileOnly)
    && entries.some(entry => !restored?.get(entry.file)?.fileOnly);
  const scopes = (["private", "shared"] as const).filter(scope => entries.some(entry =>
    entry.visibility === scope && !tripVaultFileFailure(entry.file) &&
    (scope === "shared" || (extract && !restored?.get(entry.file)?.fileOnly))));
  const shared = scopes.includes("shared");
  const missing = scopes.some(scope => !audience[scope]);
  const changed = scopes.some(scope => reviewed[scope] && reviewed[scope] !== audience[scope]);
  const previousAccessChanged = accessChanged || entries.some(entry => restored?.get(entry.file)?.accessChanged);
  return (
    <Modal title={t(previousAccessChanged ? "tripUploadAccessChanged" : "tripReviewUploads")} closeLabel={t("close")} onClose={onClose}>
      <div className="stack">
        <p className="muted small" style={{overflowWrap: "anywhere", whiteSpace: "pre-line"}}>{hint(entries, mixed)}</p>
        <div className="trip-review-files">
          {entries.map(({ file, visibility, index }) => {
            const invalid = tripVaultFileFailure(file);
            const shared = visibility === "shared";
            const remove = () => entries.length === 1 ? onClose() : setEntries(prev => prev.filter(row => row.index !== index));
            return <div className="trip-review-file" key={index} data-wide={!!invalid || isTripPdf(file) || undefined}>
              {invalid ? <div className="small">
                <strong>{file.name}</strong>
                <p role="alert">{t(invalid.reason)}</p>
                <button type="button" className="btn sm" onClick={remove}>{t("uploadDismiss")}</button>
              </div> : <>
                <ul className="attachment-strip">
                  <AttachmentTile file={file} label={file.name} state="ready" onRemove={remove}
                    removeLabel={t("uploadDismiss") + " · " + file.name} />
                </ul>
                {isTripPdf(file) && <span className="small">{file.name}</span>}
                {mixed && <span className="small">{t(restored?.get(file)?.fileOnly ? "tripFileOnly" : "tripVaultAutoExtract")}</span>}
                <button type="button" className="trip-review-scope" aria-pressed={shared}
                  aria-label={t("tripDocMakeShared") + " · " + file.name}
                  title={t(shared ? "tripDocMakePrivate" : "tripDocMakeShared")}
                  onClick={() => setEntries(prev => prev.map(row =>
                    row.index === index ? { ...row, visibility: shared ? "private" : "shared" } : row))}>
                  {shared ? <Users size={13} /> : <Lock size={13} />}
                  {t(shared ? "tripDocSharedBadge" : "tripDocPrivateBadge")}
                </button>
              </>}
            </div>;
          })}
        </div>
        {!missing && <div className="trip-review-access small" aria-live="polite">
          <div className="row-gap wrap" aria-hidden={!shared}>
            {members.length > 1 ? <details>
              <summary>{t("tripUploadAudience")} ({members.length})</summary>
              <span className="muted">{members.join(" · ")}</span>
            </details> : <span>{t("tripUploadAudience")}</span>}
            {sharedHint && <strong>{sharedHint}</strong>}
          </div>
          {!shared && <span className="muted">{t("tripUploadPrivateOnly")}</span>}
        </div>}
        {(missing || changed) && <div className="notice warn row-gap wrap" role="alert">
          <span className="grow">{t(missing ? "tripSharingUnavailable" : "tripReviewSharing")}</span>
          {missing ? <button type="button" className="btn sm" onClick={() => void onRefresh()}>{t("workspaceRetry")}</button>
            : <button type="button" className="btn sm" onClick={() => setReviewed(audience)}>{t("tripConfirmSharing")}</button>}
        </div>}
        <div className="row-gap end trip-file-review-actions">
          <button type="button" className="btn" onClick={onClose}>{t("cancel")}</button>
          <button type="button" className="btn primary" disabled={missing || changed || entries.some(row => tripVaultFileFailure(row.file))} onClick={() => onAccept(entries)}>{acceptLabel}</button>
        </div>
      </div>
    </Modal>
  );
}
