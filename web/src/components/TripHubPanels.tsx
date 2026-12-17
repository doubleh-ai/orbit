import { Fragment, useEffect, useRef, useState, useSyncExternalStore, type ReactNode } from "react";
import {
  Check, Cloud, Copy, Download, ExternalLink, Eye, FileText, FolderArchive, HardDrive,
  Image as ImageIcon, KeyRound, Link2, Lock, Pencil, Plus, RefreshCw, Share2, Trash2, Unlink, Upload, UserPlus, Users,
} from "lucide-react";
import { formatBytes } from "../formatBytes";
import { keepEdit, readEdit } from "../privateInbox";
import { ApiError, api, hasPendingUpload, SESSION_INVALIDATED } from "../api";
import { AttachmentTile } from "./AttachmentTile";
import { AttachmentUploadQueue } from "../attachmentUploadQueue";
import { ledgerPeople } from "../ledgerPeople";
import { bookingFile, pendingDocument, uploadTripDocument } from "../bookingImport";
import { isTemporaryDevice, subscribeDevicePrivacy } from "../devicePrivacy";
import { useApp } from "../ctx";
import { useTripDraft } from "./useTripDraft";
import { uploadStatusLabel, type UploadStatus } from "../uploadUi";
import { linkedTripItemIds } from "../tripDocuments";
import { TRIP_FILE_ACCEPT, isTripPdf, tripVaultFileFailure, tripVaultRequestFailure } from "../tripVaultUpload";
import {
  currentOfflineEpoch,
  OfflineSaveError,
  cacheFileUrl,
  cacheTripOfflinePack,
  canonicalFileCacheUrl,
  evictCachedFile,
  isFileCachedOffline,
  readOrFetchFileBlob,
  useOfflineVaultStats,
} from "../offlineVault";
import { copyTripPassLink } from "./copyTripPassLink";
import { ProjectRoster } from "./ProjectRoster";
import { TripFileReview, TripVisibilityPreference, type RestoredDocument, type TripUploadFile } from "./TripFileVisibility";
import type {
  Bi, Project, RecoverableTripAttachment, TripCoopSettings, TripDocKind, TripDocument, TripGDriveConfig, TripHubState, TripItem, TripLinkedDoc, TripTodo, TripTodoStage,
} from "../types";
import { Empty, Modal, Select, Switch } from "../ui";
import "../styles/trip-hub.css";

export const DOC_KIND_FILTERS: { id: "all" | TripDocKind; labelKey: string }[] = [
  { id: "all", labelKey: "tripDocKind_all" },
  { id: "flight", labelKey: "tripDocKind_flight" },
  { id: "train", labelKey: "tripDocKind_train" },
  { id: "hotel", labelKey: "tripDocKind_hotel" },
  { id: "ticket", labelKey: "tripDocKind_ticket" },
  { id: "visa", labelKey: "tripDocKind_visa" },
  { id: "receipt", labelKey: "tripDocKind_receipt" },
  { id: "other", labelKey: "tripDocKind_other" },
];

export function TripVaultFilters({ docs, filter, onChange, t }: {
  docs: TripDocument[];
  filter: "all" | TripDocKind;
  onChange: (kind: "all" | TripDocKind) => void;
  t: (key: string) => string;
}) {
  return (
    <div className="chips trip-vault-filters">
      {DOC_KIND_FILTERS.map(({ id, labelKey }) => {
        const count = id === "all" ? docs.length : docs.filter((doc) => doc.doc_kind === id).length;
        return (
          <button key={id} type="button" className="chip pick" data-on={filter === id} aria-pressed={filter === id}
            onClick={() => onChange(id)}>
            {t(labelKey)}{(count > 0 || id === "all") && <span className="tnum">{count}</span>}
          </button>
        );
      })}
    </div>
  );
}

export const TODO_STAGE_FILTERS: { id: "all" | TripTodoStage; labelKey: string }[] = [
  { id: "all", labelKey: "tripTodoStage_all" },
  { id: "pre_trip", labelKey: "tripTodoStage_pre_trip" },
  { id: "booking", labelKey: "tripTodoStage_booking" },
  { id: "on_trip", labelKey: "tripTodoStage_on_trip" },
  { id: "return", labelKey: "tripTodoStage_return" },
];

export function formatFreeGb(bytes: number): string {
  if (!Number.isFinite(bytes) || bytes <= 0) return "0";
  return (bytes / (1024 * 1024 * 1024)).toFixed(0);
}

export function TripDocumentSummary({ doc, itemById, b }: {
  doc: TripDocument;
  itemById: Map<number, Pick<TripItem, "id" | "badge" | "title">>;
  b: (text: Bi) => string;
}) {
  const linked = linkedTripItemIds(doc).flatMap((id) => itemById.get(id) ?? []);
  if (!linked.length) return doc.parsed_summary ? <div className="trip-doc-summary">{doc.parsed_summary}</div> : null;
  return (
    <ul className="trip-doc-summary trip-doc-links">
      {linked.map((item) => <li key={item.id}>{[item.badge, b(item.title)].filter(Boolean).join(" · ")}</li>)}
    </ul>
  );
}

export function TripStubButtons<T extends TripLinkedDoc>({ docs, label, onOpen }: {
  docs: T[]; label: string; onOpen: (doc: T) => void;
}) {
  if (!docs.length) return null;
  return (
    <span className="trip-stub-buttons">
      {docs.map((doc) => (
        <button key={doc.id} type="button" className="trip-stub-chip" title={doc.title} onClick={() => onOpen(doc)}>
          <FileText size={12} strokeWidth={1.8} /> <span>{docs.length === 1 ? label : doc.title}</span>
        </button>
      ))}
    </span>
  );
}

export function readFileAsDataUrl(file: File): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => (typeof reader.result === "string" ? resolve(reader.result) : reject(new Error("read")));
    reader.onerror = () => reject(reader.error);
    reader.readAsDataURL(file);
  });
}

function renderInlineMd(text: string, prefix: string): ReactNode[] {
  const tokenRe = /(\[[^\]\n]+\]\(https?:\/\/[^\s)]+\)|\*\*[^*\n]+\*\*|`[^`\n]+`)/g;
  return text.split(tokenRe).map((part, idx) => {
    if (!part) return null;
    const k = `${prefix}-${idx}`;
    const link = part.match(/^\[([^\]\n]+)\]\((https?:\/\/[^\s)]+)\)$/);
    if (link) {
      return <a key={k} href={link[2]} target="_blank" rel="noopener noreferrer">{link[1]}</a>;
    }
    if (part.startsWith("**") && part.endsWith("**") && part.length > 4) {
      return <strong key={k}>{part.slice(2, -2)}</strong>;
    }
    if (part.startsWith("`") && part.endsWith("`") && part.length > 2) {
      return <code key={k}>{part.slice(1, -1)}</code>;
    }
    return <Fragment key={k}>{part}</Fragment>;
  });
}

export function TripMemoMarkdown({ markdown }: { markdown: string }) {
  const lines = (markdown || "").replace(/\r\n/g, "\n").split("\n");
  const nodes: ReactNode[] = [];
  let listItems: { ordered: boolean; items: string[] } | null = null;

  const flushList = (idxKey: number) => {
    if (!listItems) return;
    if (listItems.ordered) {
      nodes.push(
        <ol key={`ol-${idxKey}`}>
          {listItems.items.map((it, i) => <li key={i}>{renderInlineMd(it, `oli-${idxKey}-${i}`)}</li>)}
        </ol>,
      );
    } else {
      nodes.push(
        <ul key={`ul-${idxKey}`}>
          {listItems.items.map((it, i) => <li key={i}>{renderInlineMd(it, `uli-${idxKey}-${i}`)}</li>)}
        </ul>,
      );
    }
    listItems = null;
  };

  lines.forEach((raw, idx) => {
    const trimmed = raw.trim();
    if (!trimmed) {
      flushList(idx);
      return;
    }
    const hMatch = trimmed.match(/^(#{1,4})\s+(.+)$/);
    if (hMatch) {
      flushList(idx);
      nodes.push(<h3 key={`h-${idx}`}>{renderInlineMd(hMatch[2], `h-${idx}`)}</h3>);
      return;
    }
    const quoteMatch = trimmed.match(/^>\s*(.+)$/);
    if (quoteMatch) {
      flushList(idx);
      nodes.push(<blockquote key={`q-${idx}`}>{renderInlineMd(quoteMatch[1], `q-${idx}`)}</blockquote>);
      return;
    }
    const ulMatch = trimmed.match(/^[-*•]\s+(.+)$/);
    if (ulMatch) {
      if (!listItems || listItems.ordered) {
        flushList(idx);
        listItems = { ordered: false, items: [] };
      }
      listItems.items.push(ulMatch[1]);
      return;
    }
    const olMatch = trimmed.match(/^\d+[.)]\s+(.+)$/);
    if (olMatch) {
      if (!listItems || !listItems.ordered) {
        flushList(idx);
        listItems = { ordered: true, items: [] };
      }
      listItems.items.push(olMatch[1]);
      return;
    }
    flushList(idx);
    nodes.push(<p key={`p-${idx}`}>{renderInlineMd(trimmed, `p-${idx}`)}</p>);
  });
  flushList(lines.length + 1);

  return <div className="trip-memo-md">{nodes}</div>;
}

type PreviewProps = {
  doc: { title: string; ext: string; mime_type: string; file_url: string; original_name?: string; gdrive_web_url?: string } | null;
  codeParam?: string;
  t: (k: string, vars?: Record<string, string | number>) => string;
  onClose: () => void;
};

export function TripDocPreviewModal(props: PreviewProps) {
  if (!props.doc) return null;
  return <TripFilePreview key={props.doc.file_url} {...props} />;
}

function TripFilePreview({doc, codeParam = "", t, onClose}: PreviewProps) {
  const [saved, setSaved] = useState(false);
  const [blobUrl, setBlobUrl] = useState<string>("");
  const [cachedBlob, setCachedBlob] = useState<Blob | null>(null);
  const [loadingBlob, setLoadingBlob] = useState<boolean>(true);
  const [offlineMiss, setOfflineMiss] = useState<boolean>(false);

  const previewUrl = doc?.file_url || "";
  const guestFile = previewUrl.startsWith("/api/public/");
  const [retryFile, setRetryFile] = useState(0);
  useEffect(() => {
    if (!previewUrl) {
      setBlobUrl("");
      setCachedBlob(null);
      setOfflineMiss(false);
      return;
    }
    let alive = true;
    let createdUrl = "";
    setLoadingBlob(true);
    setSaved(false);
    setOfflineMiss(false);
    setBlobUrl("");
    setCachedBlob(null);
    void readOrFetchFileBlob(previewUrl, codeParam)
      .then(({ blob }) => {
        if (!alive) return;
        createdUrl = URL.createObjectURL(blob);
        setCachedBlob(blob);
        setBlobUrl(createdUrl);
        if (previewUrl.startsWith("/api/trips/")) {
          void isFileCachedOffline(previewUrl).then(cached => { if (alive) setSaved(cached); });
        }
      })
      .catch(() => {
        if (!alive) return;
        setCachedBlob(null);
        setBlobUrl("");
        if (typeof navigator !== "undefined" && navigator.onLine === false) {
          setOfflineMiss(true);
        }
      })
      .finally(() => {
        if (alive) setLoadingBlob(false);
      });
    return () => {
      alive = false;
      if (createdUrl) URL.revokeObjectURL(createdUrl);
    };
  }, [previewUrl, codeParam, retryFile]);

  if (!doc) return null;
  const isPdf = doc.mime_type === "application/pdf" || doc.ext === "pdf";
  const fileName = doc.original_name || `${doc.title}.${doc.ext}`;
  const canSystemShare = Boolean(
    cachedBlob &&
    typeof navigator !== "undefined" &&
    typeof navigator.share === "function" &&
    typeof navigator.canShare === "function",
  );

  async function shareNativeFile() {
    if (!cachedBlob || !doc) return;
    try {
      const f = new File([cachedBlob], fileName, { type: cachedBlob.type || doc.mime_type || "application/pdf" });
      if (navigator.canShare?.({ files: [f] })) {
        await navigator.share({ files: [f], title: doc.title });
      }
    } catch {
      /* user cancelled share sheet */
    }
  }

  return (
    <Modal title={`${doc.title}.${doc.ext}`} closeLabel={t("close")} onClose={onClose}>
      <div className="trip-doc-preview-box">
        <div className="row-gap wrap end">
          {saved && (
            <span className="badge shield">
              <Check size={11} strokeWidth={2.2} /> {t("offlineReadyBadge")}
            </span>
          )}
          <div className="grow" />
          {canSystemShare && (
            <button type="button" className="btn sm" onClick={() => void shareNativeFile()}>
              <Share2 size={13} strokeWidth={1.7} /> {t("offlineNativeShareBtn")}
            </button>
          )}
          {doc.gdrive_web_url && (
            <a className="btn sm" href={doc.gdrive_web_url} target="_blank" rel="noopener noreferrer">
              <Cloud size={14} strokeWidth={1.7} /> {t("tripGdriveOpenLink")}
            </a>
          )}
          {blobUrl && <a className="btn primary sm" href={blobUrl} download={fileName}>
            <Download size={14} strokeWidth={1.7} /> {t("tripDocDownload")}
          </a>}
        </div>
        {!blobUrl ? (
          loadingBlob ? <p className="muted small" role="status">{t("loading")}</p> :
            <div className="stack" role="alert">
              <Empty>{t(guestFile ? "guestFileRetry" : offlineMiss ? "offlineFileNotCachedYet" : "tripDocRetry")}</Empty>
              <button type="button" className="btn" onClick={() => setRetryFile(n => n + 1)}>{t("workspaceRetry")}</button>
            </div>
        ) : isPdf ? (
          <iframe className="trip-doc-iframe" src={blobUrl} title={doc.title} />
        ) : (
          <img className="trip-doc-preview-img" src={blobUrl} alt={doc.title} />
        )}
      </div>
    </Modal>
  );
}

type VaultSharing = {
  scope?: string;
  additionalAccess: string;
};

function sharingError(error: unknown) {
  if (!(error instanceof ApiError)) return;
  if (error.message === "project members changed") return "tripReviewRoster";
  if (error.message === "trip sharing changed") return "tripReviewSharing";
}

// Ordinary member sharing takes one tap. Surface access beyond the roster
// before sharing either a stored original or a recovered chat attachment.
function ShareOriginal({ sharing, name, disabled, onShare }: {
  sharing: VaultSharing; name: string; disabled: boolean; onShare: () => void;
}) {
  const { t } = useApp();
  const [review, setReview] = useState<string>();
  const label = t("tripDocMakeShared");
  return <>
    <button type="button" className="btn ghost sm" disabled={disabled || !sharing.scope}
      title={sharing.scope ? label : t("tripSharingUnavailable")}
      onClick={() => sharing.additionalAccess ? setReview(sharing.scope) : onShare()}>
      <Users size={13} strokeWidth={1.75} /> <span>{label}</span>
    </button>
    {review && <Modal title={label} closeLabel={t("close")} onClose={() => setReview(undefined)}>
      <div className="stack">
        <strong style={{overflowWrap: "anywhere"}}>{name}</strong>
        <p>{t("tripUploadAudience")} · {sharing.additionalAccess || t("tripDocSharedBadge")}</p>
        {review !== sharing.scope && <p role="alert">{t("tripReviewSharing")}</p>}
        <div className="row-gap wrap end">
          <button type="button" className="btn" onClick={() => setReview(undefined)}>{t("cancel")}</button>
          <button type="button" className="btn primary" disabled={disabled || !sharing.scope}
            onClick={() => {
              if (review !== sharing.scope) { setReview(sharing.scope); return; }
              setReview(undefined);
              onShare();
            }}>{review === sharing.scope ? label : t("tripConfirmSharing")}</button>
        </div>
      </div>
    </Modal>}
  </>;
}

function RecoverableTripDocuments({ tripId, membersVersion, sharing, attachments, onArchived, onReloadState }: {
  sharing: VaultSharing;
  tripId: number;
  membersVersion?: string;
  onReloadState: () => Promise<void>;
  attachments: RecoverableTripAttachment[];
  onArchived: () => Promise<void>;
}) {
  const { t, toast } = useApp();
  const [saving, setSaving] = useState<string | null>(null);
  const [preview, setPreview] = useState<RecoverableTripAttachment | null>(null);

  async function archive(id: string, visibility: "private" | "shared") {
    if (saving) return;
    setSaving(id);
    try {
      await api(`/api/chat/attachments/${encodeURIComponent(id)}/archive-to-trip`, "POST", {
        project_id: tripId, visibility, members_version: visibility === "shared" ? membersVersion : undefined,
        vault_scope: visibility === "shared" ? sharing.scope : undefined,
      });
      await onArchived();
      toast(t("chatSavedToVaultToast"));
    } catch (error) {
      const issue = sharingError(error);
      toast(t(issue || "actionFailed"));
      if (issue) await onReloadState().catch(() => undefined);
    } finally {
      setSaving(null);
    }
  }

  const doc = preview && attachments.some((att) => att.id === preview.id) ? {
    title: preview.original_name.replace(/\.[^.]+$/, "") || t("chatImage"),
    ext: preview.mime_type.split("/")[1],
    original_name: preview.original_name,
    mime_type: preview.mime_type,
    file_url: `/api/chat/attachments/${encodeURIComponent(preview.id)}?recovery=1`,
  } : null;
  return (
    <section className="card pad stack">
      <h3>{t("tripRecoverHeading")}</h3>
      <p className="muted small">{t("tripRecoverOwnerHelp")}</p>
      {attachments.map((att) => (
        <div key={att.id} className="list-row">
          <span className="grow">
            <strong>{att.original_name}</strong> <small>{formatBytes(att.byte_size)}</small>
            {att.match === "suggested" && <small className="block muted">{t("tripRecoverPossible")}</small>}
          </span>
          <div className="row-gap wrap">
            <button type="button" className="btn ghost sm" onClick={() => setPreview(att)}>{t("tripDocPreview")}</button>
            <button type="button" className="btn sm" disabled={saving !== null} onClick={() => void archive(att.id, "private")}>{t("tripRecoverPrivate")}</button>
            <ShareOriginal sharing={sharing} name={att.original_name} disabled={saving !== null}
              onShare={() => void archive(att.id, "shared")} />
          </div>
        </div>
      ))}
      <TripDocPreviewModal doc={doc} t={t} onClose={() => setPreview(null)} />
    </section>
  );
}

type VaultUploadJob = {
  uid: number;
  id: string;
  epoch: string;
  file?: File;
  name: string;
  pdf: boolean;
  visibility: TripUploadFile["visibility"];
  tripId: number;
  autoExtract: boolean;
  transitTraveler?: string;
  membersVersion?: string;
  vaultScope?: string;
  progress: number;
  status: UploadStatus;
  retrying?: boolean;
  controller?: AbortController;
  reason?: string;
};

// Keep upload state across tabs and trips, isolated by user and sign-in epoch.
let queue: VaultUploadJob[] = [];
const transfers = new AttachmentUploadQueue();
function discardVaultUploads() {
  const stale = queue;
  setUploadJobs(() => []);
  for (const job of stale) transfers.stop(job.id);
}
if (typeof window !== "undefined") {
  window.addEventListener(SESSION_INVALIDATED, discardVaultUploads);
  const checkOwner = () => {
    if (queue.length && (queue[0].epoch !== currentOfflineEpoch() || isTemporaryDevice())) discardVaultUploads();
  };
  window.addEventListener("storage", checkOwner);
  window.addEventListener("orbit:offline-vault-changed", checkOwner);
  subscribeDevicePrivacy(checkOwner);
}
const watchers = new Set<() => void>();
const subscribe = (notify: () => void) => { watchers.add(notify); return () => { watchers.delete(notify); }; };
function setUploadJobs(update: (jobs: VaultUploadJob[]) => VaultUploadJob[]) {
  const epoch = currentOfflineEpoch();
  const next = update(queue).filter(j => j.epoch === epoch);
  // Keep settled photos in place while neighbors are uploading, so a
  // late receipt never slides a different cancel target under the finger.
  const active = new Set(next.filter(j => !j.pdf && j.status !== "done" && j.status !== "failed").map(j => j.tripId));
  const keepTile = (j: VaultUploadJob) => !j.pdf && !!j.file && active.has(j.tripId);
  // Limit only the invisible receipt history. Even completions from a
  // different trip must never evict an on-screen thumbnail during a batch.
  const finished = new Set(next.filter(j => j.status === "done" && !keepTile(j)).slice(-12));
  queue = next.filter(j => j.status !== "done" || keepTile(j) || finished.has(j))
    .map(j => j.status === "done" && j.file && !keepTile(j) ? { ...j, file: undefined } : j);
  watchers.forEach(notify => notify());
}
function useUploads(uid: number) {
  const jobs = useSyncExternalStore(subscribe, () => queue);
  const epoch = currentOfflineEpoch();
  return jobs.filter(j => j.uid === uid && j.epoch === epoch);
}

export function TripUploadSummary({ visibleTrip }: { visibleTrip: number | null }) {
  const { state, t, b } = useApp();
  const jobs = useUploads(state.user.id).filter(j => j.tripId !== visibleTrip && j.status !== "done");
  const projects = state.projects.filter(p => jobs.some(j => j.tripId === p.id));
  if (!projects.length) return null;
  return <div className="notice small" role="status">
    <strong>{t(visibleTrip ? "tripUploadElsewhere" : "tripVaultUploading")}</strong>
    {projects.map(p => {
      const current = jobs.filter(j => j.tripId === p.id);
      const stopped = current.filter(j => j.status === "failed").length;
      return <p key={p.id} style={{ overflowWrap: "anywhere" }}>{[b(p.name),
        current.length > stopped && t("tripUploadCount", { n: current.length - stopped }),
        stopped > 0 && t("tripUploadStopped", { n: stopped })].filter(Boolean).join(" · ")}</p>;
    })}
  </div>;
}

export function TripVaultPanel({
  loadFailed,
  trip,
  hub,
  items,
  transitTraveler,
  canWrite,
  retentionDays,
  t,
  b,
  toast,
  onRefreshHub,
  onReloadState,
  onPreviewDoc,
}: {
  trip: Project;
  hub: TripHubState | null;
  loadFailed: boolean;
  items: TripItem[];
  transitTraveler?: string;
  canWrite: boolean;
  retentionDays: number;
  t: (k: string, vars?: Record<string, string | number>) => string;
  b: (v: Bi) => string;
  toast: (msg: string, opts?: { undoTrashId?: number }) => void;
  onRefreshHub: () => Promise<void>;
  onReloadState: () => Promise<void>;
  onPreviewDoc: (doc: TripDocument) => void;
}) {
  const [filter, setFilter] = useState<"all" | TripDocKind>("all");
  const [autoExtract, setAutoExtract] = useState(true);
  const [resumable, setResumable] = useState(false);
  const [selection, setSelection] = useState<{ files: File[]; epoch: string }>();
  const checking = !!selection;
  const [review, setReview] = useState<{
    files: File[]; epoch: string; autoExtract: boolean; traveler?: string;
    visibility: TripUploadFile["visibility"]; retryId?: string; accessChanged?: boolean;
    restored?: Map<File, RestoredDocument>;
  }>();
  const roster = trip.travelers?.length ? trip.travelers : trip.members;
  const travelers = ledgerPeople([], t, roster, "tripTrackNameOnly");
  const missingTraveler = review?.autoExtract && review.traveler && !roster.some(person => person.username === review.traveler);
  const extract = !!review?.autoExtract && !missingTraveler;
  const [togglingVisId, setTogglingVisId] = useState<string | null>(null);
  const { state: appState } = useApp();
  const myUid = appState.user.id;
  const temporary = isTemporaryDevice();
  const uploadJobs = useUploads(myUid).filter(j => j.tripId === trip.id);
  const pending = uploadJobs.filter(job => job.status !== "done");
  const photos = uploadJobs.filter((job): job is VaultUploadJob & { file: File } => !job.pdf && !!job.file);
  const pdfs = pending.filter(job => job.pdf);
  const epoch = currentOfflineEpoch();
  useEffect(() => {
    if (temporary || !canWrite || pending.length) { setResumable(false); return; }
    let active = true;
    const refresh = () => {
      void hasPendingUpload(String(myUid), `/api/trips/${trip.id}/documents`).then(found => {
        if (active) setResumable(found);
      });
    };
    refresh();
    window.addEventListener("storage", refresh);
    window.addEventListener("focus", refresh);
    return () => {
      active = false;
      window.removeEventListener("storage", refresh);
      window.removeEventListener("focus", refresh);
    };
  }, [myUid, trip.id, epoch, temporary, canWrite, pending.length]);
  useEffect(() => {
    if (!canWrite || temporary || review?.epoch !== epoch) setReview(undefined);
  }, [canWrite, temporary, epoch, review]);
  const completed = uploadJobs.filter(j => j.status === "done").map(j => j.id).join(",");
  const lastCompleted = useRef("");
  useEffect(() => {
    if (completed && lastCompleted.current !== completed) {
      lastCompleted.current = completed;
      void Promise.all([onRefreshHub(), onReloadState()]).catch(() => undefined);
    }
  }, [completed, onRefreshHub, onReloadState]);
  const [dragging, setDragging] = useState(false);
  const [gdriveOpen, setGdriveOpen] = useState(false);
  const [syncingAll, setSyncingAll] = useState(false);
  const [syncingDocId, setSyncingDocId] = useState<string | null>(null);
  const [cachingTrip, setCachingTrip] = useState(false);
  const [cachingDocId, setCachingDocId] = useState<string | null>(null);
  const offlineStats = useOfflineVaultStats();

  const gd: TripGDriveConfig = {
    configured: false,
    auth_mode: "oauth_refresh",
    folder_id: "",
    folder_name: "",
    auto_sync: false,
    last_sync_at: 0,
    last_error: "",
    ...hub?.storage.gdrive,
  };

  const [authMode, setAuthMode] = useState<"oauth_refresh" | "access_token">(gd.auth_mode || "oauth_refresh");
  const [folderInput, setFolderInput] = useState(gd.folder_id || "");
  const [folderName, setFolderName] = useState(gd.folder_name || "");
  const [autoSync, setAutoSync] = useState(gd.auto_sync);
  const [clientId, setClientId] = useState("");
  const [clientSecret, setClientSecret] = useState("");
  const [refreshToken, setRefreshToken] = useState("");
  const [accessToken, setAccessToken] = useState("");
  const [savingGd, setSavingGd] = useState(false);

  const docs = hub?.documents ?? [];
  const visibleDocs = filter === "all" ? docs : docs.filter((d) => d.doc_kind === filter);
  const itemById = new Map(items.map((it) => [it.id, it]));

  const defaultVisibility = appState.user.trip_document_visibility || "private";
  const linkAccess = hub?.coop?.enabled && hub.coop.include_vault ? t("tripUploadLinkAudience") : "";
  const sharing = {
    scope: hub?.vault_scope?.shared,
    additionalAccess: [linkAccess, gd.configured ? t("tripSharedBackups") : ""].filter(Boolean).join(" · "),
  };
  const audience = (visibility: TripUploadFile["visibility"]) => {
    const version = hub?.vault_scope?.[visibility];
    return version && JSON.stringify([trip.members_version, version, extract, review?.traveler]);
  };
  async function refreshAudience() {
    await Promise.all([onRefreshHub(), onReloadState()]).catch(() => undefined);
  }

  function pickFiles(fileList: FileList | null) {
    if (!fileList?.length || !canWrite || checking || review || isTemporaryDevice()) return;
    setSelection({ files: Array.from(fileList), epoch });
  }

  useEffect(() => {
    if (!selection) return;
    if (!canWrite || temporary || selection.epoch !== epoch || review) {
      setSelection(undefined);
      return;
    }
    // The local resume hint may appear before the trip's audience arrives.
    // Keep the selection while loading. Missing data is not a changed scope.
    if (!hub && !loadFailed) return;
    let active = true;
    const { files } = selection;
    const check = async () => {
      const restored = new Map<File, RestoredDocument>();
      // Check sequentially so selecting a batch never loads every PDF into memory at once.
      for (const file of files) {
        if (tripVaultFileFailure(file)) continue;
        const match = await pendingDocument(file, myUid, trip.id, transitTraveler, trip.members_version, hub?.vault_scope);
        if (!active || epoch !== currentOfflineEpoch() || isTemporaryDevice()) return;
        if (!match) continue;
        // Never widen the current preference or carry a previous audience into a new context.
        const visibility = match.exact && match.choice.visibility === "shared" ? defaultVisibility : "private";
        const fileOnly = !match.exact || !match.choice.auto_parse;
        const matches = match.exact && visibility === match.choice.visibility && (fileOnly || autoExtract);
        restored.set(file, { visibility, fileOnly, matches, accessChanged: !!hub && !match.exact && !match.conflict });
      }
      setReview({ files, epoch, autoExtract: autoExtract && files.some(file => !restored.get(file)?.fileOnly),
        traveler: transitTraveler, visibility: defaultVisibility, restored });
    };
    void check().catch(() => {
      if (active) toast(t("tripVaultErrorRetry"));
    }).finally(() => {
      if (active) setSelection(undefined);
    });
    return () => { active = false; };
  }, [selection, canWrite, temporary, epoch, review, hub, loadFailed, myUid, trip.id, trip.members_version,
    transitTraveler, defaultVisibility, autoExtract]);

  function reviewHint(entries: TripUploadFile[], mixed: boolean) {
    const options = (file: File) => review?.restored?.get(file);
    const prior = entries.filter(entry => options(entry.file));
    const changed = prior.some(entry => {
      const previous = options(entry.file);
      return !previous?.matches || previous.visibility !== entry.visibility;
    });
    const parse = extract && entries.some(entry => !options(entry.file)?.fileOnly);
    const summary = [
      b(trip.name),
      mixed ? "" : t(missingTraveler ? "tripUploadMissingTraveler" : parse ? "tripVaultAutoExtract" : "tripFileOnly"),
      parse && review?.traveler ? t("tripFlightFor", { name: travelers.label(review.traveler) }) : "",
    ].filter(Boolean).join(" · ");
    return [
      summary,
      prior.length ? t(changed ? "tripVaultResumeChanged" : "tripVaultResumeCheck") : "",
      parse && (trip.visibility === "shared" || hub?.coop.enabled) ? t("tripItineraryAudience") : "",
    ].filter(Boolean).join("\n");
  }

  function handleFiles(files: TripUploadFile[]) {
    setReview(undefined);
    if (!review || !canWrite || review.epoch !== currentOfflineEpoch() || isTemporaryDevice()) return;
    const jobs: VaultUploadJob[] = files.map((entry) => {
      const parse = extract && !review.restored?.get(entry.file)?.fileOnly;
      return {
        uid: myUid, ...bookingFile(entry.file), visibility: entry.visibility, name: entry.file.name,
        pdf: isTripPdf(entry.file), tripId: trip.id, autoExtract: parse,
        transitTraveler: parse ? review.traveler : undefined,
        membersVersion: parse || entry.visibility === "shared" ? trip.members_version : undefined,
        vaultScope: parse || entry.visibility === "shared" ? hub?.vault_scope?.[entry.visibility] : undefined,
        progress: 0, status: "queued", retrying: !!review.retryId,
      };
    });
    setUploadJobs(current => [...current.filter(j => j.id !== review.retryId), ...jobs]);
    schedule(jobs);
  }

  function schedule(jobs: VaultUploadJob[]) {
    transfers.add(jobs.map(job => ({
      id: job.id, exclusive: job.pdf || job.autoExtract,
      // Two re-selections of a large file may resume the same chunk stream.
      // Serialize only possible collisions. The server still compares content.
      resource: job.file && job.file.size > 1024 * 1024
        ? JSON.stringify([job.tripId, job.visibility, job.name, job.file.size]) : undefined,
      run: slot => uploadOne(job, slot.controller),
    })));
  }

  function retry(job: VaultUploadJob) {
    if (!job.file || !canWrite || isTemporaryDevice() || job.epoch !== currentOfflineEpoch() || transfers.has(job.id)) return;
    if (job.reason === "tripReviewRoster" || job.reason === "tripReviewSharing") {
      // Only refresh the audience. Never inherit the new tab's extraction mode or traveler.
      setReview({ files: [job.file], epoch: job.epoch, retryId: job.id, visibility: job.visibility,
        autoExtract: job.autoExtract, traveler: job.transitTraveler, accessChanged: job.reason === "tripReviewSharing" });
      return;
    }
    if (job.reason && ["uploadCheckTrip", "uploadErrorSize", "uploadErrorPermission"].includes(job.reason)) {
      toast(t(job.reason));
      return;
    }
    const queued: VaultUploadJob = { ...job, status: "queued", retrying: true, reason: "", progress: 0 };
    setUploadJobs(all => all.map(item => item.id === job.id ? queued : item));
    schedule([queued]);
  }

  function dismiss(job: VaultUploadJob) {
    setUploadJobs(all => all.filter(item => item.id !== job.id));
    transfers.stop(job.id);
    if (job.controller || job.reason === "uploadPaused") {
      toast(t("tripUploadStopHint"));
      void Promise.all([onRefreshHub(), onReloadState()]).catch(() => undefined);
    }
  }

  async function uploadOne(job: VaultUploadJob, controller: AbortController) {
    if (!job.file || job.epoch !== currentOfflineEpoch() || !queue.some(item => item.id === job.id)) return;
    const update = (patch: Partial<VaultUploadJob>) => {
      setUploadJobs(all => all.map(item => item.id === job.id ? { ...item, ...patch } : item));
    };
    if (isTemporaryDevice()) { update({ status: "failed", reason: "uploadTemporary" }); return; }
    const { file, visibility } = job;
    update({ status: "uploading", controller });
    try {
      await uploadTripDocument({ file, id: job.id, epoch: job.epoch }, job.uid, job.tripId, visibility,
        progress => update({ progress, status: progress >= 100 ? "processing" : "uploading", retrying: false }),
        job.autoExtract, job.transitTraveler, job.membersVersion, controller.signal,
        () => update({ status: "uploading", retrying: true }), job.vaultScope);
      update({ status: "done", progress: 100, controller: undefined, retrying: false });
    } catch (error) {
      const reason = controller.signal.aborted ? "uploadPaused" : tripVaultRequestFailure(file, error).reason;
      update({ status: "failed", reason, controller: undefined, retrying: false });
      if ((reason === "tripReviewRoster" || reason === "tripReviewSharing") && job.epoch === currentOfflineEpoch()) {
        await refreshAudience();
      }
    }
  }

  function jobLabel(job: VaultUploadJob) {
    return [job.name, t(job.visibility === "private" ? "tripDocPrivateBadge" : "tripDocSharedBadge"),
      job.retrying && job.controller ? t("uploadRetrying") : uploadStatusLabel(job, t, "tripVaultErrorRetry")].join(" · ");
  }

  function retryLabel(job: VaultUploadJob) {
    return t(job.reason === "tripReviewRoster" || job.reason === "tripReviewSharing" ? "tripReviewUploads" : job.reason === "uploadPaused" ? "uploadResume" : "weekRetry");
  }

  async function toggleVisibility(doc: TripDocument) {
    const next = doc.visibility === "private" ? "shared" : "private";
    setTogglingVisId(doc.id);
    try {
      await api(`/api/trips/${trip.id}/documents/${doc.id}`, "PATCH", {
        visibility: next, members_version: next === "shared" ? trip.members_version : undefined,
        vault_scope: next === "shared" ? sharing.scope : undefined,
      });
      await Promise.all([onRefreshHub(), onReloadState()]);
      toast(next === "private" ? t("tripDocNowPrivateToast") : t("tripDocNowSharedToast"));
    } catch (error) {
      const issue = sharingError(error);
      toast(t(issue || "actionFailed"));
      if (issue) await refreshAudience();
    } finally {
      setTogglingVisId(null);
    }
  }

  async function deleteDoc(doc: TripDocument) {
    try {
      const res = await api<{ ok: boolean; trash_id?: number }>(`/api/trips/${trip.id}/documents/${doc.id}`, "DELETE");
      void evictCachedFile(doc.file_url);
      await Promise.all([onRefreshHub(), onReloadState()]);
      toast(t("trashMovedToast", { n: retentionDays }), { undoTrashId: res.trash_id });
    } catch {
      toast(t("actionFailed"));
    }
  }

  async function cacheOneOffline(doc: TripDocument) {
    setCachingDocId(doc.id);
    try {
      await cacheFileUrl(doc.file_url);
      toast(t("offlineOneSavedToast"));
    } catch (error) {
      toast(t(error instanceof OfflineSaveError ? error.key : "actionFailed"));
    } finally {
      setCachingDocId(null);
    }
  }

  async function cacheAllOfflineForTrip() {
    setCachingTrip(true);
    try {
      const res = await cacheTripOfflinePack(trip.id, (p) => api(p));
      toast(t("offlineTripPackSavedToast", { n: res.cachedDocs }));
    } catch (error) {
      toast(t(error instanceof OfflineSaveError ? error.key : "actionFailed"));
    } finally {
      setCachingTrip(false);
    }
  }

  async function downloadDocWithOfflineCache(e: React.MouseEvent<HTMLAnchorElement>, doc: TripDocument) {
    e.preventDefault();
    try {
      const { blob } = await readOrFetchFileBlob(doc.file_url);
      const objUrl = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = objUrl;
      a.download = doc.original_name || `${doc.title}.${doc.ext}`;
      document.body.appendChild(a);
      a.click();
      a.remove();
      window.setTimeout(() => URL.revokeObjectURL(objUrl), 1500);
    } catch {
      toast(t("offlineFileNotCachedYet"));
    }
  }

  async function syncOneDoc(doc: TripDocument) {
    setSyncingDocId(doc.id);
    try {
      await api(`/api/trips/${trip.id}/documents/${doc.id}/sync-gdrive`, "POST", {vault_scope: sharing.scope});
      await onRefreshHub();
      toast(t("tripGdriveSyncedToast", { n: 1 }));
    } catch (error) {
      toast(t(sharingError(error) || "actionFailed"));
      await refreshAudience();
    } finally {
      setSyncingDocId(null);
    }
  }

  async function syncAllDocs() {
    setSyncingAll(true);
    try {
      const selected = docs.filter(d => d.visibility === "shared" && !d.gdrive_file_id).map(d => d.id);
      const res = await api<{ synced: number; total_pending: number }>(`/api/trips/${trip.id}/gdrive/sync-all`, "POST", {
        vault_scope: sharing.scope, document_ids: selected,
      });
      await onRefreshHub();
      toast(t(res.synced < res.total_pending ? "tripSyncPartial" : "tripGdriveSyncedToast",
        { n: res.synced, total: res.total_pending }));
    } catch (error) {
      toast(t(sharingError(error) || "actionFailed"));
      await refreshAudience();
    } finally {
      setSyncingAll(false);
    }
  }

  function openGdriveModal() {
    setAuthMode(gd.auth_mode || "oauth_refresh");
    setFolderInput(gd.folder_id || "");
    setFolderName(gd.folder_name || "");
    setAutoSync(gd.auto_sync);
    setGdriveOpen(true);
  }

  async function saveGdrive() {
    setSavingGd(true);
    try {
      await api("/api/trips/gdrive/config", "PUT", {
        auth_mode: authMode,
        folder_input: folderInput.trim(),
        folder_name: folderName.trim(),
        auto_sync: autoSync,
        client_id: clientId.trim(),
        client_secret: clientSecret.trim(),
        refresh_token: refreshToken.trim(),
        access_token: accessToken.trim(),
      });
      await onRefreshHub();
      setGdriveOpen(false);
      toast(t("tripGdriveSavedToast"));
    } catch {
      toast(t("actionFailed"));
    } finally {
      setSavingGd(false);
    }
  }

  async function disconnectGdrive() {
    setSavingGd(true);
    try {
      await api("/api/trips/gdrive/config", "DELETE");
      await onRefreshHub();
      setGdriveOpen(false);
      toast(t("tripGdriveDisconnectedToast"));
    } catch {
      toast(t("actionFailed"));
    } finally {
      setSavingGd(false);
    }
  }

  const usedStr = formatBytes(hub?.storage.trip_used_bytes ?? 0);
  const freeGbStr = formatFreeGb(hub?.storage.server_free_bytes ?? 0);
  const isDocCached = (d: TripDocument) => offlineStats.urls.has(canonicalFileCacheUrl(d.file_url));
  const cachedInTripCount = docs.filter(isDocCached).length;
  const allTripDocsCached = docs.length > 0 && cachedInTripCount === docs.length;

  return (
    <div className="stack-lg">
      <div className="trip-vault-tools">
        <details className="trip-vault-settings">
          <summary>{t("tripVaultPreferences")}</summary>
          <section className="trip-storage-bar">
            <div className="trip-storage-info">
              <span className="trip-storage-ic"><HardDrive size={18} strokeWidth={1.75} /></span>
              <div className="trip-storage-copy">
                <strong>
                  <span>{t("tripStorageTitle")}</span>
                  {!temporary && <span className={`badge${allTripDocsCached ? " shield" : ""}`}>
                    <Check size={11} strokeWidth={2} /> {t("offlineTripVaultStatus", { cached: cachedInTripCount, total: docs.length })}
                  </span>}
                  <span className={`badge${gd.configured ? " shield" : ""}`}>
                    <Cloud size={12} strokeWidth={1.75} /> {gd.configured ? t("tripGdriveConnected") : t("tripGdriveNotSet")}
                  </span>
                </strong>
                <p className="tnum">{t("tripStorageFreeSummary", { count: docs.length, used: usedStr, free: freeGbStr })}</p>
              </div>
            </div>
            <div className="trip-storage-actions">
              {gd.configured && docs.some((d) => d.visibility === "shared" && !d.gdrive_file_id) && canWrite && (
                <button type="button" className="btn sm primary" disabled={syncingAll || !!syncingDocId || !sharing.scope} onClick={() => void syncAllDocs()}>
                  <RefreshCw size={13} strokeWidth={1.75} /> {syncingAll ? t("tripGdriveSyncing") : t("tripGdriveSyncAllBtn")}
                </button>
              )}
              {trip.role === "owner" && (
                <button type="button" className="btn sm" onClick={openGdriveModal}>
                  <Cloud size={14} strokeWidth={1.75} /> {t("tripGdriveConfigBtn")}
                </button>
              )}
            </div>
          </section>
          {canWrite && !temporary && <TripVisibilityPreference />}
        </details>
        {!temporary && <button
          type="button"
          className="btn sm"
          title={t("offlineTripVaultStatus", { cached: cachedInTripCount, total: docs.length })}
          disabled={cachingTrip}
          onClick={() => void cacheAllOfflineForTrip()}
        >
          <Download size={13} strokeWidth={1.75} />
          <span>{cachingTrip ? t("offlineCachingBtn") : allTripDocsCached ? t("offlineTripReadyBtn", { n: cachedInTripCount }) : t("offlineSaveTripBtn")}</span>
        </button>}
      </div>

      <section className="card pad stack"
        onDragOver={temporary ? e => e.preventDefault() : undefined}
        onDrop={temporary ? e => e.preventDefault() : undefined}>
        <div className="row-gap wrap">
          <div className="grow">
            <h3>{t("tripVaultTitle")}</h3>
          </div>
          {canWrite && !temporary && (
            <label className="row-gap small trip-vault-autoextract">
              <span>{t("tripVaultAutoExtract")}</span>
              <Switch checked={autoExtract} onChange={setAutoExtract} label={t("tripVaultAutoExtract")} />
            </label>
          )}
        </div>
        {canWrite && !temporary && (
          <label
            className="trip-vault-dropzone"
            data-dragging={dragging || undefined}
            onDragOver={(e) => { e.preventDefault(); setDragging(true); }}
            onDragLeave={() => setDragging(false)}
            onDrop={(e) => {
              e.preventDefault();
              setDragging(false);
              pickFiles(e.dataTransfer.files);
            }}
          >
            <span className="trip-vault-drop-ic"><Upload size={18} strokeWidth={1.8} /></span>
            <strong>{t(checking ? "loading" : "tripVaultUploadBtn")}</strong>
            <span className="muted small">{t(resumable ? "tripVaultResume" : "tripVaultDropHint")}</span>
            <input
              type="file"
              disabled={checking}
              accept={TRIP_FILE_ACCEPT}
              multiple
              onChange={(e) => {
                pickFiles(e.currentTarget.files);
                e.currentTarget.value = "";
              }}
            />
          </label>
        )}

        {canWrite && temporary && <p className="muted small">{t("uploadTemporary")}</p>}
        {photos.length > 0 && <ul className="attachment-strip trip-vault-photos" aria-label={t("tripVaultUploading")}>
          {photos.map(job => {
            const failed = job.status === "failed";
            const paused = job.reason === "uploadPaused";
            const state = paused ? "paused" : job.retrying && job.controller ? "retrying" : job.status;
            const action = job.controller ? t(job.status === "processing" ? "uploadPauseWait" : "uploadPause")
              : failed && canWrite && !temporary ? retryLabel(job) : undefined;
            return <AttachmentTile key={job.id} file={job.file} state={state} progress={job.progress} label={jobLabel(job)}
              action={action} onAction={job.controller ? () => job.controller?.abort() : () => retry(job)}
              removeLabel={state === "done" ? undefined : t(failed ? "uploadDismiss" : "cancel") + " · " + job.name} onRemove={() => dismiss(job)} />;
          })}
        </ul>}
        {pdfs.length > 0 && <div className="notice small" aria-live="polite">
          {pdfs.map(job => <div key={job.id} className="row-gap wrap trip-upload-actions">
            <span className="grow">{jobLabel(job)}</span>
            {job.status === "uploading" && <progress max={100} value={job.progress} aria-label={job.name} />}
            {job.controller && <button type="button" className="btn sm" onClick={() => job.controller?.abort()}>
              {t(job.status === "processing" ? "uploadPauseWait" : "uploadPause")}
            </button>}
            {job.status === "failed" && job.reason !== "uploadCheckTrip" && canWrite && !temporary &&
              <button type="button" className="btn sm" onClick={() => retry(job)}>{retryLabel(job)}</button>}
            {(job.status === "queued" || job.status === "failed") && <button type="button" className="btn sm ghost"
              onClick={() => dismiss(job)}>{t(job.status === "queued" ? "cancel" : "uploadDismiss")}</button>}
          </div>)}
        </div>}
        {pending.some(job => job.status === "failed" && job.file && job.file.size > 1024 * 1024) &&
          <p className="muted small">{t("uploadResumeTripHint")}</p>}
        {hub && docs.length > 0 && <TripVaultFilters docs={docs} filter={filter} onChange={setFilter} t={t} />}

        {!hub ? (
          <div role="status">
            <Empty>{t(loadFailed ? "tripVaultLoadFailed" : "tripVaultLoading")}</Empty>
            {loadFailed && <button type="button" className="btn sm" onClick={() => void onRefreshHub()}>{t("weekRetry")}</button>}
          </div>
        ) : visibleDocs.length === 0 && docs.length > 0 ? (
          <div role="status">
            <Empty>{t("tripVaultFilterEmpty")}</Empty>
            <button type="button" className="btn sm" onClick={() => setFilter("all")}>{t("tripVaultShowAll")}</button>
          </div>
        ) : !visibleDocs.length ? (
          pending.length === 0 && <Empty>{t("tripVaultEmpty")}</Empty>
        ) : (
          <div className="trip-doc-grid">
            {visibleDocs.map((doc) => {
              const isPdf = doc.ext === "pdf" || doc.mime_type === "application/pdf";
              return (
                <article key={doc.id} className="trip-doc-card">
                  <div>
                    <div className="trip-doc-top">
                      <span className="trip-doc-icon" data-ext={isPdf ? "pdf" : "img"}>
                        {isPdf ? <FileText size={18} strokeWidth={1.75} /> : <ImageIcon size={18} strokeWidth={1.75} />}
                      </span>
                      <div className="trip-doc-body">
                        <strong>{doc.title}</strong>
                        <div className="trip-doc-sub tnum">
                          {doc.ext.toUpperCase()} · {formatBytes(doc.byte_size)} · {t("tripDocUploadedBy", { who: doc.uploader_name })}
                        </div>
                      </div>
                    </div>
                    <TripDocumentSummary doc={doc} itemById={itemById} b={b} />
                    <div className="trip-doc-badges">
                      <span className="badge">{t(`tripDocKind_${doc.doc_kind}`)}</span>
                      {doc.visibility === "private" ? (
                        <span className="badge"><Lock size={11} strokeWidth={2} /> {t("tripDocPrivateBadge")}</span>
                      ) : (
                        <span className="badge pin"><Users size={11} strokeWidth={2} /> {t("tripDocSharedBadge")}</span>
                      )}
                      {!temporary && isDocCached(doc) && (
                        <span className="badge shield">
                          <Check size={11} strokeWidth={2.2} /> {t("offlineReadyBadge")}
                        </span>
                      )}
                      {linkedTripItemIds(doc).length > 0 && <span className="badge pin"><Link2 size={11} /> {t("tripDocLinkedBadge")}</span>}
                      {doc.gdrive_file_id && (
                        <span className="badge shield"><Cloud size={11} /> {t("tripGdriveSyncedBadge")}</span>
                      )}
                    </div>
                  </div>
                  <footer className="trip-doc-foot">
                    <div className="row-gap wrap">
                      <button type="button" className="btn sm" onClick={() => onPreviewDoc(doc)}>
                        <Eye size={13} strokeWidth={1.75} /> {t("tripDocPreview")}
                      </button>
                      <a
                        className="btn sm"
                        href={`${doc.file_url}?download=1`}
                        download={doc.original_name}
                        onClick={(e) => void downloadDocWithOfflineCache(e, doc)}
                      >
                        <Download size={13} strokeWidth={1.75} /> {t("tripDocDownload")}
                      </a>
                      {!temporary && !isDocCached(doc) && (
                        <button
                          type="button"
                          className="btn ghost sm"
                          disabled={cachingDocId === doc.id}
                          onClick={() => void cacheOneOffline(doc)}
                        >
                          <HardDrive size={13} strokeWidth={1.75} /> {cachingDocId === doc.id ? t("offlineCachingBtn") : t("offlineCacheOneBtn")}
                        </button>
                      )}
                    </div>
                    <div className="row-gap">
                      {canWrite && doc.uploader_user_id === myUid && (doc.visibility === "private"
                        ? <ShareOriginal sharing={sharing} name={doc.title} disabled={togglingVisId === doc.id}
                            onShare={() => void toggleVisibility(doc)} />
                        : <button type="button" className="btn ghost sm" disabled={togglingVisId === doc.id}
                            onClick={() => void toggleVisibility(doc)} title={t("tripDocMakePrivate")}>
                            <Lock size={13} strokeWidth={1.75} /> <span>{t("tripDocMakePrivate")}</span>
                          </button>
                      )}
                      {gd.configured && doc.visibility === "shared" && !doc.gdrive_file_id && canWrite && (
                        <button
                          type="button"
                          className="btn ghost sm"
                          disabled={syncingAll || !!syncingDocId || !sharing.scope}
                          onClick={() => void syncOneDoc(doc)}
                          title={t("tripGdriveSyncOne")}
                        >
                          <Cloud size={14} strokeWidth={1.75} />
                        </button>
                      )}
                      {doc.gdrive_web_url && (
                        <a className="icon-btn sm" href={doc.gdrive_web_url} target="_blank" rel="noopener noreferrer" title={t("tripGdriveOpenLink")} aria-label={t("tripGdriveOpenLink")}>
                          <ExternalLink size={14} strokeWidth={1.75} />
                        </a>
                      )}
                      {canWrite && (
                        <button
                          type="button"
                          className="icon-btn sm trip-del-btn"
                          onClick={() => void deleteDoc(doc)}
                          aria-label={t("deleteBooking")}
                          title={t("deleteBooking")}
                        >
                          <Trash2 size={14} strokeWidth={1.65} />
                        </button>
                      )}
                    </div>
                  </footer>
                </article>
              );
            })}
          </div>
        )}
      </section>

      {canWrite && !temporary && review && review.epoch === epoch && (
        <TripFileReview files={review.files} initial={review.visibility} restored={review.restored}
          acceptLabel={t(missingTraveler ? "tripFileOnly" : "tripUploadConfirmed")}
          audience={{shared: audience("shared"), private: audience("private")}}
          onRefresh={refreshAudience}
          hint={reviewHint} extract={extract}
          accessChanged={review.accessChanged}
          members={trip.members.map(m => travelers.label(m.username))}
          sharedHint={[linkAccess, hub?.vault_auto_sync ? t("tripUploadDriveAudience")
            : gd.configured ? t("tripSharedBackups") : ""].filter(Boolean).join(" · ")}
          onAccept={handleFiles} onClose={() => setReview(undefined)} />
      )}
      {canWrite && !!hub?.recoverable_attachments?.length && (
        <RecoverableTripDocuments tripId={trip.id} membersVersion={trip.members_version} sharing={sharing} onReloadState={refreshAudience}
          attachments={hub.recoverable_attachments} onArchived={onRefreshHub} />
      )}

      {gdriveOpen && (
        <Modal title={t("tripGdriveModalTitle")} closeLabel={t("close")} onClose={() => setGdriveOpen(false)}>
          <form className="stack" onSubmit={(e) => { e.preventDefault(); void saveGdrive(); }}>
            <p className="muted small">{t("tripGdriveModalHint")}</p>
            <div className="field">
              <span>{t("tripGdriveAuthMode")}</span>
              <Select
                ariaLabel={t("tripGdriveAuthMode")}
                value={authMode}
                onChange={(v) => setAuthMode(v as "oauth_refresh" | "access_token")}
                options={[
                  { value: "oauth_refresh", label: t("tripGdriveModeRefresh") },
                  { value: "access_token", label: t("tripGdriveModeToken") },
                ]}
              />
            </div>
            <label className="field">
              {t("tripGdriveFolderInput")}
              <input value={folderInput} onChange={(e) => setFolderInput(e.target.value)} placeholder={t("tripGdriveFolderPh")} required />
            </label>
            <label className="field">
              {t("tripGdriveFolderName")}
              <input value={folderName} onChange={(e) => setFolderName(e.target.value)} maxLength={80} placeholder="Orbit Trip Vault" />
            </label>
            {authMode === "oauth_refresh" ? (
              <>
                <label className="field">
                  {t("tripGdriveClientId")}
                  <input value={clientId} onChange={(e) => setClientId(e.target.value)} placeholder="xxxx.apps.googleusercontent.com" />
                </label>
                <label className="field">
                  {t("tripGdriveClientSecret")}
                  <input type="password" value={clientSecret} onChange={(e) => setClientSecret(e.target.value)} placeholder="GOCSPX-..." />
                </label>
                <label className="field">
                  {t("tripGdriveRefreshToken")}
                  <input type="password" value={refreshToken} onChange={(e) => setRefreshToken(e.target.value)} placeholder="1//0g..." />
                </label>
              </>
            ) : (
              <label className="field">
                {t("tripGdriveAccessToken")}
                <input type="password" value={accessToken} onChange={(e) => setAccessToken(e.target.value)} placeholder="ya29...." />
              </label>
            )}
            <label className="trip-coop-switch-row">
              <span>{t("tripGdriveAutoSync")}</span>
              <Switch checked={autoSync} onChange={setAutoSync} label={t("tripGdriveAutoSync")} />
            </label>
            {gd.last_error && <p className="notice warn small">{gd.last_error}</p>}
            <div className="row-gap wrap end">
              {gd.configured && (
                <button type="button" className="btn trip-danger" disabled={savingGd} onClick={() => void disconnectGdrive()}>
                  <Unlink size={14} strokeWidth={1.65} /> {t("tripGdriveDisconnect")}
                </button>
              )}
              <button type="button" className="btn" onClick={() => setGdriveOpen(false)}>{t("cancel")}</button>
              <button type="submit" className="btn primary" disabled={savingGd || !folderInput.trim()}>{t("saveChanges")}</button>
            </div>
          </form>
        </Modal>
      )}
    </div>
  );
}

export function TripConflict({ latest, adopt, retain, t }: {
  latest: string; adopt: () => void; retain: () => void; t: (key: string) => string;
}) {
  return <div className="notice warn stack" role="alert">
    <strong>{t("tripVersionConflict")}</strong>
    <p style={{ maxHeight: "26vh", overflow: "auto", overflowWrap: "anywhere", whiteSpace: "pre-wrap" }}>{latest}</p>
    <div className="row-gap wrap">
      <button type="button" className="btn sm" onClick={adopt}>{t("tripCompareUseNew")}</button>
      <button type="button" className="btn sm" onClick={retain}>{t("tripCompareKeepMine")}</button>
    </div>
  </div>;
}

export function TripTodoEditModal({ todo, latest, t, onSave, onClose }: {
  latest?: TripTodo;
  todo: TripTodo; t: (key: string, vars?: Record<string, string | number>) => string;
  onSave: (changes: { base_version?: string; title: string; stage: TripTodoStage; assignee: string; due_date: string }) => Promise<void>;
  onClose: () => void;
}) {
  const [base, setBase] = useState(todo.version);
  const stale = !!latest && !!base && latest.version !== base;
  const [title, setTitle] = useState(todo.title);
  const [stage, setStage] = useState(todo.stage);
  const [assignee, setAssignee] = useState(todo.assignee);
  const [dueDate, setDueDate] = useState(todo.due_date);
  const [saving, setSaving] = useState(false);
  const [failed, setFailed] = useState(false);
  return <Modal title={t("tripTodoEdit")} closeLabel={t("close")} onClose={() => { if (!saving) onClose(); }}>
    <form className="stack" onSubmit={async (event) => {
      event.preventDefault();
      if (saving || stale || !title.trim()) return;
      setSaving(true); setFailed(false);
      try { await onSave({ base_version: base, title: title.trim(), stage, assignee: assignee.trim(), due_date: dueDate }); onClose(); }
      catch { setFailed(true); }
      finally { setSaving(false); }
    }}>
      {stale && <TripConflict t={t} latest={[latest.title, t(TODO_STAGE_FILTERS.find(option => option.id === latest.stage)!.labelKey), latest.assignee, latest.due_date].filter(Boolean).join(" · ")}
        adopt={() => { setBase(latest.version); setTitle(latest.title); setStage(latest.stage); setAssignee(latest.assignee); setDueDate(latest.due_date); setFailed(false); }}
        retain={() => { setBase(latest.version); setFailed(false); }} />}
      <label className="field"><span>{t("tripTodoTitleLabel")}</span><input value={title} onChange={(event) => setTitle(event.target.value)} maxLength={160} required autoFocus /></label>
      <div className="field"><span>{t("tripTodoStageLabel")}</span><Select ariaLabel={t("tripTodoStageLabel")} value={stage} onChange={(v) => setStage(v as TripTodoStage)}
        options={TODO_STAGE_FILTERS.filter((item) => item.id !== "all").map((item) => ({ value: item.id, label: t(item.labelKey) }))} /></div>
      <label className="field"><span>{t("tripTodoAssigneePh")}</span><input value={assignee} onChange={(event) => setAssignee(event.target.value)} maxLength={60} /></label>
      <label className="field"><span>{t("tripTodoDueLabel")}</span><input type="date" value={dueDate} onChange={(event) => setDueDate(event.target.value)} /></label>
      {failed && !stale && <p role="alert" className="small">{t("tripTodoSaveFailed")}</p>}
      <div className="row-gap end"><button type="button" className="btn" disabled={saving} onClick={onClose}>{t("cancel")}</button><button className="btn primary" disabled={saving || stale || !title.trim()}>{t("saveChanges")}</button></div>
    </form>
  </Modal>;
}

export function TripTodosMemoPanel({
  tripId, focusTodo, clearFocus,
  hub,
  canWrite,
  retentionDays,
  t,
  toast,
  onRefreshHub,
}: {
  tripId: number;
  focusTodo: number | null;
  clearFocus: (id: null) => void;
  hub: TripHubState | null;
  canWrite: boolean;
  retentionDays: number;
  t: (k: string, vars?: Record<string, string | number>) => string;
  toast: (msg: string, opts?: { undoTrashId?: number }) => void;
  onRefreshHub: () => Promise<void>;
}) {
  const [stageFilter, setStageFilter] = useState<"all" | TripTodoStage>("all");
  const todo = useTripDraft<{ title: string; stage: TripTodoStage; assignee: string }>(tripId, "todo");
  const { title: todoTitle = "", stage: todoStage = "pre_trip", assignee: todoAssignee = "" } = todo.fields ?? {};
  const addingTodo = todo.busy;
  function editTodo(changes: Partial<NonNullable<typeof todo.fields>>) {
    const next = { title: todoTitle, stage: todoStage, assignee: todoAssignee, ...changes };
    todo.change(next.title || next.assignee || next.stage !== "pre_trip" ? next : undefined);
  }
  const [editingTodo, setEditingTodo] = useState<TripTodo | null>(null);

  const memo = hub?.memo ?? { body_md: "", updated_by: "", updated_at: 0 };
  type Draft = { draft: string; base?: string };
  const memoEdit = useTripDraft<Draft>(tripId, "memo");
  const editingMemo = canWrite && !!memoEdit.fields;
  const memoDraft = memoEdit.fields?.draft ?? memo.body_md;
  const memoBase = memoEdit.fields?.base;
  const savingMemo = memoEdit.busy;
  const memoConflict = !!memoBase && !!hub && memoBase !== hub.memo.version;
  const { state, drafts, run } = useApp();
  const uid = state.user.id;
  const memoKey = "memo." + tripId;
  const [recovered, setRecovered] = useState<Draft>();
  useEffect(() => {
    let live = true;
    void readEdit<Draft>(uid, memoKey).then(d => { if (live) setRecovered(d); }).catch(() => undefined);
    return () => { live = false; };
  }, [uid, memoKey]);
  function adoptMemo() {
    memoEdit.change({ base: hub?.memo.version, draft: memo.body_md });
  }

  const todos = hub?.todos ?? [];
  const openCount = todos.filter((td) => !td.done).length;
  const visibleTodos = stageFilter === "all" ? todos : todos.filter((td) => td.stage === stageFilter);

  useEffect(() => {
    if (!focusTodo || !hub) return;
    if (stageFilter !== "all") { setStageFilter("all"); return; }
    const row = document.querySelector<HTMLElement>(`[data-trip-todo-id="${focusTodo}"]`);
    if (row) {
      row.scrollIntoView({ block: "center" });
      row.focus({ preventScroll: true });
    } else toast(t("searchRecordMissing"));
    clearFocus(null);
  }, [focusTodo, hub, stageFilter, clearFocus, toast, t]);

  function addTodo() {
    if (!canWrite || !todoTitle.trim() || addingTodo) return;
    const payload = { title: todoTitle.trim(), stage: todoStage, assignee: todoAssignee.trim() };
    todo.submit(async () => {
      const saved = await run(() => drafts.creations.submit(`/api/trips/${tripId}/todos`, payload));
      if (saved) await onRefreshHub();
      return !!saved;
    });
  }

  async function toggleTodo(td: TripTodo) {
    if (!canWrite) return;
    try {
      await api(`/api/trips/${tripId}/todos/${td.id}`, "PATCH", { done: !td.done, base_version: td.version });
      await onRefreshHub();
    } catch (e) {
      if (e instanceof ApiError && e.status === 409) {
        await onRefreshHub();
        toast(t("tripVersionConflict"));
      } else toast(t("actionFailed"));
    }
  }

  async function removeTodo(td: TripTodo) {
    try {
      const res = await api<{ ok: boolean; trash_id?: number }>(`/api/trips/${tripId}/todos/${td.id}`, "DELETE");
      await onRefreshHub();
      toast(t("trashMovedToast", { n: retentionDays }), { undoTrashId: res.trash_id });
    } catch {
      toast(t("actionFailed"));
    }
  }

  async function saveMemo() {
    if (!canWrite || memoConflict || !hub) return false;
    try {
      await api(`/api/trips/${tripId}/memo`, "PUT", { body_md: memoDraft, base_version: memoBase });
      await keepEdit(uid, memoKey, null).catch(() => undefined);
      setRecovered(undefined);
      await onRefreshHub();
      toast(t("tripMemoSavedToast"));
      return true;
    } catch (err) {
      if (err instanceof ApiError && err.status === 409) await onRefreshHub();
      else if (err instanceof TypeError || !navigator.onLine || (err instanceof ApiError && !err.status)) {
        const saved = { draft: memoDraft, base: memoBase };
        try {
          await keepEdit(uid, memoKey, saved);
          setRecovered(saved);
          toast(t("tripDraftKept"));
        } catch { toast(t("tripDraftNotStored")); }
      } else toast(t("actionFailed"));
      return false;
    }
  }

  return (
    <div className="trip-todos-memo-grid">
      {editingTodo && <TripTodoEditModal todo={editingTodo} latest={todos.find(td => td.id === editingTodo.id)} t={t} onClose={() => setEditingTodo(null)} onSave={async (changes) => {
        try { await api(`/api/trips/${tripId}/todos/${editingTodo.id}`, "PATCH", changes); }
        catch (err) { if (err instanceof ApiError && err.status === 409) await onRefreshHub(); throw err; }
        await onRefreshHub();
      }} />}
      <section className="card pad stack">
        <div className="row-gap wrap">
          <div className="grow">
            <h3>{t("tripTodosTitle")}</h3>
            <p className="muted small">{t("tripTodosSubtitle")}</p>
          </div>
          <span className="badge tnum">{t("tripTodoOpenCount", { open: openCount, total: todos.length })}</span>
        </div>

        <div className="chips">
          {TODO_STAGE_FILTERS.map((st) => (
            <button
              key={st.id}
              type="button"
              className="chip pick"
              data-on={stageFilter === st.id}
              onClick={() => setStageFilter(st.id)}
            >
              {t(st.labelKey)}
            </button>
          ))}
        </div>

        {canWrite && (
          <form className="trip-todo-form" onSubmit={(e) => { e.preventDefault(); void addTodo(); }}>
            <input
              value={todoTitle}
              readOnly={addingTodo}
              onChange={(e) => editTodo({ title: e.target.value })}
              placeholder={t("tripTodoAddPh")}
              aria-label={t("tripTodoAddPh")}
              maxLength={160}
              required
            />
            <Select
              ariaLabel={t("tripTodosTitle")}
              value={todoStage}
              disabled={addingTodo}
              onChange={(v) => editTodo({ stage: v as TripTodoStage })}
              options={[
                { value: "pre_trip", label: t("tripTodoStage_pre_trip") },
                { value: "booking", label: t("tripTodoStage_booking") },
                { value: "on_trip", label: t("tripTodoStage_on_trip") },
                { value: "return", label: t("tripTodoStage_return") },
              ]}
            />
            <input
              value={todoAssignee}
              readOnly={addingTodo}
              onChange={(e) => editTodo({ assignee: e.target.value })}
              placeholder={t("tripTodoAssigneePh")}
              aria-label={t("tripTodoAssigneePh")}
              maxLength={40}
            />
            <button type="submit" className="btn primary sm" disabled={addingTodo || !todoTitle.trim()}>
              <Plus size={14} strokeWidth={1.8} /> {t("tripTodoAddBtn")}
            </button>
          </form>
        )}

        <div className="card list">
          {visibleTodos.length === 0 ? (
            <Empty>{t("tripTodoEmpty")}</Empty>
          ) : (
            visibleTodos.map((td) => (
              <div key={td.id} className="trip-todo-row" data-trip-todo-id={td.id} tabIndex={-1}>
                <label className="check">
                  <input type="checkbox" checked={td.done} disabled={!canWrite} onChange={() => void toggleTodo(td)} />
                  <span className="box"><Check size={13} strokeWidth={2} /></span>
                </label>
                <div className="trip-todo-main">
                  <div className="trip-todo-title" data-done={td.done}>{td.title}</div>
                  <div className="trip-todo-meta">
                    <span className="badge">{t(`tripTodoStage_${td.stage}`)}</span>
                    {td.assignee && <span>@{td.assignee}</span>}
                    {td.due_date && <span className="tnum">{td.due_date}</span>}
                  </div>
                </div>
                {canWrite && <button type="button" className="icon-btn sm" onClick={() => setEditingTodo(td)} aria-label={t("tripTodoEdit")} title={t("tripTodoEdit")}><Pencil size={14} strokeWidth={1.65} /></button>}
                {canWrite && (
                  <button
                    type="button"
                    className="icon-btn sm trip-del-btn"
                    onClick={() => void removeTodo(td)}
                    aria-label={t("deleteBooking")}
                    title={t("deleteBooking")}
                  >
                    <Trash2 size={13} strokeWidth={1.65} />
                  </button>
                )}
              </div>
            ))
          )}
        </div>
      </section>

      <section className="card pad stack">
        <div className="row-gap wrap">
          <div className="grow">
            <h3>{t("tripMemoTitle")}</h3>
            <p className="muted small">
              {memo.updated_by ? t("tripMemoUpdatedMeta", { who: memo.updated_by }) : t("tripMemoSubtitle")}
            </p>
          </div>
          {canWrite && !!hub && !editingMemo && (
            <button
              type="button"
              className="btn sm"
              onClick={adoptMemo}
            >
              <Pencil size={13} strokeWidth={1.75} /> {t("tripMemoEditBtn")}
            </button>
          )}
        </div>

        {canWrite && hub && recovered && !editingMemo && <button type="button" className="btn sm" onClick={() => {
          memoEdit.change(recovered);
        }}>{t("tripDraftRestore")}</button>}
        {editingMemo ? (
          <div className="stack">
            {memoConflict && <TripConflict t={t} latest={memo.body_md} adopt={adoptMemo} retain={() => memoEdit.change({ draft: memoDraft, base: hub?.memo.version })} />}
            <textarea
              className="area trip-memo-area"
              rows={9}
              value={memoDraft}
              readOnly={savingMemo}
              onChange={(e) => memoEdit.change({ draft: e.target.value, base: memoBase })}
              placeholder={t("tripMemoPlaceholder")}
            />
            <div className="row-gap end">
              <button type="button" className="btn sm" onClick={() => memoEdit.change()} disabled={savingMemo}>{t("cancel")}</button>
              <button type="button" className="btn primary sm" onClick={() => memoEdit.submit(saveMemo)} disabled={savingMemo || memoConflict || !hub}>
                <Check size={14} strokeWidth={1.9} /> {t("tripMemoSaveBtn")}
              </button>
            </div>
          </div>
        ) : (
          <div className="trip-memo-pad">
            {memo.body_md.trim() ? (
              <TripMemoMarkdown markdown={memo.body_md} />
            ) : (
              <p className="muted small">{t("tripMemoEmpty")}</p>
            )}
          </div>
        )}
      </section>
    </div>
  );
}

export function TripPassShareModal({ tripId, onClose }: { tripId: number; onClose: () => void }) {
  const { t, toast } = useApp();
  const endpoint = `/api/trips/${tripId}/share`;
  const [share, setShare] = useState<{ share_path: string } | "failed" | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    let current = true;
    api<{ share_path: string }>(endpoint)
      .then((data) => { if (current) setShare(data); })
      .catch(() => { if (current) setShare("failed"); });
    return () => { current = false; };
  }, [endpoint]);

  async function createLink() {
    setBusy(true);
    try {
      setShare(await api<{ share_path: string }>(endpoint, "POST", { include_details: true }));
    } catch {
      toast(t("actionFailed"));
    } finally {
      setBusy(false);
    }
  }

  async function revokeLink() {
    setBusy(true);
    try {
      await api(endpoint, "DELETE");
      setShare({ share_path: "" });
      toast(t("tripPassRevoked"));
    } catch {
      toast(t("actionFailed"));
    } finally {
      setBusy(false);
    }
  }

  return (
    <Modal title={t("tripCoopReadOnlyPass")} closeLabel={t("close")} onClose={onClose}>
      <div className="stack">
        <p className="muted small">{t("tripPassReadOnly")}</p>
        {share === null ? <p className="muted small" role="status">{t("loading")}</p>
          : share === "failed" ? <p className="muted small" role="alert">{t("actionFailed")}</p>
          : share.share_path ? (
            <>
              <input type="url" readOnly value={`${window.location.origin}${share.share_path}`} aria-label={t("tripShareUrl")} />
              <div className="row-gap wrap">
                <button type="button" className="btn sm primary" disabled={busy} onClick={async () => {
                  const ok = await copyTripPassLink(`${window.location.origin}${share.share_path}`);
                  toast(t(ok ? "tripPassCopied" : "actionFailed"));
                }}>
                  <Copy size={13} /> {t("tripPassCopy")}
                </button>
                <a className="btn sm" href={share.share_path} target="_blank" rel="noopener noreferrer">
                  <ExternalLink size={13} /> {t("previewTripPass")}
                </a>
                <button type="button" className="btn sm trip-danger" disabled={busy} onClick={() => void revokeLink()}>
                  <Unlink size={13} /> {t("revokeTripPass")}
                </button>
              </div>
            </>
          ) : (
            <div className="row-gap">
              <button type="button" className="btn primary" disabled={busy} onClick={() => void createLink()}>
                <Link2 size={14} /> {t("shareTripPass")}
              </button>
            </div>
          )}
      </div>
    </Modal>
  );
}

export function TripCoopShareModal({
  trip,
  coop,
  t,
  toast,
  onClose,
  onCoopChange,
  onReloadState,
}: {
  trip: Project;
  coop: TripCoopSettings | null;
  t: (k: string, vars?: Record<string, string | number>) => string;
  toast: (msg: string) => void;
  onClose: () => void;
  onCoopChange: (next: TripCoopSettings) => void;
  onReloadState: () => Promise<void>;
}) {
  const { state, b } = useApp();
  const [busy, setBusy] = useState(false);
  const [passInput, setPassInput] = useState("");
  const [inviteUser, setInviteUser] = useState("");
  const [inviteRole, setInviteRole] = useState<"editor" | "viewer">("viewer");
  const [fromFriend, setFromFriend] = useState<number>();
  const [inviteChanged, setInviteChanged] = useState("");
  const [review, setReview] = useState<{ name: string; saveHandle?: string } | null>(null);
  const [reviewError, setReviewError] = useState("");
  const memberInput = useRef<HTMLInputElement>(null);
  const [notFoundHandle, setNotFoundHandle] = useState("");

  const memberUsernames = new Set(trip.members.map((m) => m.username.toLowerCase()));
  const uninvitedFriends = (state.connections?.friends ?? []).filter(
    (f) => !memberUsernames.has(f.username.toLowerCase()),
  );
  const invitedAccount = inviteUser.trim().replace(/^@/, "").trim().toLowerCase();
  const staleFriend = !!inviteChanged || (fromFriend !== undefined && !uninvitedFriends.some(
    f => f.friendship_id === fromFriend && f.username === invitedAccount));
  const included = memberUsernames.has(invitedAccount);
  const takenNames = new Set([...trip.members, ...(trip.companions ?? [])].map(p => p.display_name.trim().toLowerCase()));
  const externalContacts = (state.connections?.external_contacts ?? []).filter(c =>
    !takenNames.has(c.display_name.trim().toLowerCase()));

  const cur: TripCoopSettings = coop ?? {
    enabled: false,
    token: "",
    share_path: "",
    allow_write: true,
    has_passcode: false,
    include_vault: true,
    include_memo: true,
  };
  const fullCoopUrl = cur.share_path ? `${window.location.origin}${cur.share_path}` : "";

  async function patchCoop(payload: Record<string, unknown>) {
    setBusy(true);
    try {
      const res = await api<{ coop: TripCoopSettings }>(`/api/trips/${trip.id}/coop`, "PATCH", payload);
      onCoopChange(res.coop);
    } catch {
      toast(t("actionFailed"));
    } finally {
      setBusy(false);
    }
  }

  async function inviteMember() {
    const uname = invitedAccount;
    if (!uname || busy || staleFriend || included) return;
    setBusy(true);
    setNotFoundHandle("");
    try {
      await api(`/api/projects/${trip.id}/members`, "POST", { username: uname, role: inviteRole, friendship_id: fromFriend, members_version: trip.members_version });
      setInviteUser("");
      setFromFriend(undefined);
      setInviteRole("viewer");
      await onReloadState();
      toast(t("tripCoopMemberInvited"));
    } catch (err) {
      if (err instanceof ApiError && err.status === 404 && fromFriend === undefined && err.message === "user not found") {
        setNotFoundHandle(uname);
      } else if (err instanceof ApiError && [403, 404, 409].includes(err.status)) {
        setInviteChanged(err.message === "traveler key conflict" ? "tripTrackConflict" : "memberRosterChanged");
        setInviteRole("viewer");
        await onReloadState();
      } else {
        toast(t("actionFailed"));
      }
    } finally {
      setBusy(false);
    }
  }

  function reviewCompanion(name: string, saveHandle?: string) {
    setReviewError("");
    setReview({ name, saveHandle });
  }

  async function addCompanion() {
    if (busy || !review || !review.name.trim()) return;
    setBusy(true);
    setReviewError("");
    try {
      await api(`/api/trips/${trip.id}/companions`, "POST", {
        display_name: review.name.trim(), require_new: true, save_contact_handle: review.saveHandle, members_version: trip.members_version,
      });
      setReview(null);
      setNotFoundHandle("");
      setInviteUser("");
      setFromFriend(undefined);
      setInviteRole("viewer");
      await onReloadState();
      toast(t("connCompanionSaved"));
    } catch (err) {
      if (err instanceof ApiError && [403, 404, 409].includes(err.status)) {
        setReviewError(t(err.status === 409 && err.message !== "project members changed" ? "connCompanionConflict" : "memberRosterChanged"));
        await onReloadState();
      } else setReviewError(t("actionFailed"));
    } finally {
      setBusy(false);
    }
  }

  return (
    <Modal title={`${t("tripCoopModalTitle")} · ${b(trip.name)}`} closeLabel={t("close")} onClose={() => !busy && onClose()}>
      <div className="stack">
        <p className="muted small">{t(cur.enabled ? "connCoopOnHint" : "connCoopOffHint")}</p>

        <label className="trip-coop-switch-row">
          <span><Share2 size={14} strokeWidth={1.75} /> {t("tripCoopEnableLink")}</span>
          <Switch checked={cur.enabled} disabled={busy} onChange={next => void patchCoop(next
            ? { enabled: true, allow_write: false, include_vault: false, include_memo: false, rotate_token: true }
            : { enabled: false })} label={t("tripCoopEnableLink")} />
        </label>

        {cur.enabled && fullCoopUrl && (
          <div className="stack">
            <div className="trip-coop-url-box">
              <input type="url" readOnly value={fullCoopUrl} aria-label={t("tripCoopModalTitle")} onFocus={(e) => e.currentTarget.select()} />
              <button
                type="button"
                className="btn primary sm"
                onClick={async () => {
                  const ok = await copyTripPassLink(fullCoopUrl);
                  toast(t(ok ? "tripPassCopied" : "actionFailed"));
                }}
              >
                <Copy size={13} strokeWidth={1.75} /> {t("tripPassCopy")}
              </button>
              <a className="btn sm" href={cur.share_path} target="_blank" rel="noopener noreferrer">
                <ExternalLink size={13} strokeWidth={1.75} /> {t("previewTripPass")}
              </a>
              <button type="button" className="btn sm" disabled={busy} onClick={() => void patchCoop({ rotate_token: true })}>
                <RefreshCw size={13} strokeWidth={1.75} /> {t("tripCoopRotateBtn")}
              </button>
            </div>

            <div className="field">
              <span>{t("tripCoopModeLabel")}</span>
              <Select
                ariaLabel={t("tripCoopModeLabel")}
                value={cur.allow_write ? "write" : "read"}
                disabled={busy}
                onChange={(v) => void patchCoop({ allow_write: v === "write" })}
                options={[
                  { value: "write", label: t("tripCoopModeWrite") },
                  { value: "read", label: t("tripCoopModeRead") },
                ]}
              />
            </div>

            <label className="trip-coop-switch-row">
              <span><FolderArchive size={14} strokeWidth={1.75} /> {t("tripCoopIncludeVault")}</span>
              <Switch checked={cur.include_vault} disabled={busy} onChange={(next) => void patchCoop({ include_vault: next })} label={t("tripCoopIncludeVault")} />
            </label>

            <label className="trip-coop-switch-row">
              <span><FileText size={14} strokeWidth={1.75} /> {t("tripCoopIncludeMemo")}</span>
              <Switch checked={cur.include_memo} disabled={busy} onChange={(next) => void patchCoop({ include_memo: next })} label={t("tripCoopIncludeMemo")} />
            </label>

            <div className="field">
              <div className="row-gap">
                <span><KeyRound size={13} strokeWidth={1.75} /> {t("tripCoopPasscodeLabel")}</span>
                {cur.has_passcode && <span className="badge shield"><Lock size={11} /> {t("tripCoopPasscodeSetBadge")}</span>}
              </div>
              <div className="row-gap wrap">
                <input
                  type="password"
                  className="grow"
                  value={passInput}
                  minLength={4}
                  maxLength={32}
                  placeholder={t("tripCoopPasscodePh")}
                  onChange={(e) => setPassInput(e.target.value)}
                />
                <button
                  type="button"
                  className="btn sm"
                  disabled={busy || passInput.trim().length < 4}
                  onClick={async () => {
                    await patchCoop({ passcode: passInput.trim() });
                    setPassInput("");
                  }}
                >
                  {t("tripCoopSavePassBtn")}
                </button>
                {cur.has_passcode && (
                  <button type="button" className="btn ghost sm" disabled={busy} onClick={() => void patchCoop({ clear_passcode: true })}>
                    {t("tripCoopClearPassBtn")}
                  </button>
                )}
              </div>
            </div>
          </div>
        )}

        <div className="trip-coop-divider" />

        <div className="stack">
          <strong className="trip-coop-sec-hd"><Users size={14} strokeWidth={1.75} /> {t("tripCoopMembersTitle")}</strong>
          <form className="trip-coop-invite-row" onSubmit={(e) => { e.preventDefault(); void inviteMember(); }}>
            <input
              ref={memberInput} disabled={busy}
              value={inviteUser}
              onChange={(e) => {
                setInviteUser(e.target.value);
                const next = e.target.value.trim().replace(/^@/, "").trim().toLowerCase();
                if (next === invitedAccount) return;
                setInviteChanged("");
                setFromFriend(uninvitedFriends.find(f => f.username === next)?.friendship_id);
                setReview(null);
                setInviteRole("viewer");
                if (notFoundHandle) setNotFoundHandle("");
              }}
              placeholder={t("tripCoopInviteUserPh")}
              aria-label={t("tripCoopInviteUserPh")}
              maxLength={40}
            />
            <Select
              ariaLabel={t("tripCoopMembersTitle")}
              value={inviteRole} disabled={busy || staleFriend || included || !invitedAccount}
              onChange={(v) => setInviteRole(v as "editor" | "viewer")}
              options={[
                { value: "editor", label: t("role_editor") },
                { value: "viewer", label: t("role_viewer") },
              ]}
            />
            <button type="submit" className="btn sm primary" disabled={busy || !invitedAccount || staleFriend || included}>
              <UserPlus size={13} strokeWidth={1.75} /> {t("tripCoopInviteBtn")}
            </button>
          </form>

          {invitedAccount && !notFoundHandle && (staleFriend || included
            ? <p className="small" role="alert">{t(included ? "connReviewIncluded" : inviteChanged || "memberRosterChanged")}</p>
            : <p className="small muted access-preview" role="status">
                @{invitedAccount} · {t(`role_${inviteRole}`)} · {t("connReviewTrip")} {inviteRole === "editor" && t("connReviewEdit")}
              </p>)}
          {notFoundHandle && (
            <div className="conn-fallback-box" role="status">
              <p>{t("connTripFallbackCard", { user: notFoundHandle })}</p>
              <button
                type="button"
                className="btn sm primary"
                disabled={busy}
                onClick={() => reviewCompanion(notFoundHandle, "@" + notFoundHandle)}
              >
                <Share2 size={13} strokeWidth={1.8} />
                <span>{t("connTripFallbackSaveBtn")}</span>
              </button>
            </div>
          )}

          {(uninvitedFriends.length > 0 || externalContacts.length > 0) && (
            <div className="conn-quick-picker">
              {uninvitedFriends.length > 0 && (
                <>
                  <span className="conn-quick-picker-lbl">{t("connQuickPickFriends")}</span>
                  <div className="conn-quick-chips">
                    {uninvitedFriends.map((f) => (
                      <button
                        key={f.friendship_id}
                        type="button"
                        className="conn-quick-chip"
                        disabled={busy}
                        onClick={() => {
                          setInviteUser(f.username);
                          setInviteChanged("");
                          setFromFriend(f.friendship_id);
                          setNotFoundHandle("");
                          setReview(null);
                          setInviteRole("viewer");
                          memberInput.current?.focus();
                        }}
                      >
                        <Plus size={12} strokeWidth={2} />
                        <span>{f.alias || f.display_name}</span>
                        <small>@{f.username}</small>
                      </button>
                    ))}
                  </div>
                </>
              )}
              {externalContacts.length > 0 && (
                <>
                  <span className="conn-quick-picker-lbl">{t("connQuickPickExternalHint")}</span>
                  <div className="conn-quick-chips">
                    {externalContacts.map((c) => (
                      <button
                        key={c.id}
                        type="button"
                        className="conn-quick-chip is-external"
                        disabled={busy}
                        onClick={() => { setInviteUser(""); setNotFoundHandle(""); setFromFriend(undefined); setInviteChanged(""); reviewCompanion(c.display_name); }}
                      >
                        <Plus size={12} strokeWidth={1.85} />
                        <span>{c.display_name}</span>
                        {c.handle && <small>{c.handle}</small>}
                      </button>
                    ))}
                  </div>
                </>
              )}
            </div>
          )}
          {review && <form className="stack conn-companion-review" onSubmit={e => { e.preventDefault(); void addCompanion(); }}>
            <label className="field">
              <span>{t("connCompanionName")}</span>
              <input autoFocus value={review.name} maxLength={48} required disabled={busy}
                onChange={e => { setReview({ ...review, name: e.target.value }); setReviewError(""); }} />
            </label>
            <p className="muted small">{t("connCompanionPreview")}</p>
            {reviewError && <p role="alert">{reviewError}</p>}
            <div className="row-gap end">
              <button className="btn sm" type="button" disabled={busy} onClick={() => setReview(null)}>{t("cancel")}</button>
              <button className="btn sm primary" type="submit" disabled={busy || !review.name.trim() || review.name.length > 48}>
                {t("connCompanionOk")}
              </button>
            </div>
          </form>}
          <ProjectRoster project={trip} busy={busy} setBusy={setBusy} />
        </div>
      </div>
    </Modal>
  );
}
