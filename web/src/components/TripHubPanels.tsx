import { Fragment, useEffect, useRef, useState, useSyncExternalStore, type ReactNode } from "react";
import {
  Check, Cloud, Copy, Download, ExternalLink, Eye, FileText, FolderArchive, HardDrive,
  Image as ImageIcon, KeyRound, Link2, Lock, Pencil, Plus, RefreshCw, Share2, Trash2, Unlink, Upload, UserPlus, Users,
} from "lucide-react";
import { keepEdit, readEdit } from "../privateInbox";
import { ApiError, api } from "../api";
import { bookingFile, uploadTripDocument } from "../bookingImport";
import { useApp } from "../ctx";
import { uploadStatusLabel, type UploadStatus } from "../uploadUi";
import { linkedTripItemIds } from "../tripDocuments";
import { TRIP_FILE_ACCEPT, isTripPdf, tripVaultFileFailure, tripVaultRequestFailure } from "../tripVaultUpload";
import {
  currentOfflineEpoch,
  cacheFileUrl,
  cacheTripOfflinePack,
  canonicalFileCacheUrl,
  evictCachedFile,
  readOrFetchFileBlob,
  useOfflineVaultStats,
} from "../offlineVault";
import { copyTripPassLink } from "./GuestTripView";
import { Monogram } from "./MascotAvatar";
import { TripFileReview, TripVisibilityPreference, type TripUploadFile } from "./TripFileVisibility";
import type {
  Bi, Locale, Project, RecoverableTripAttachment, TripCoopSettings, TripDocKind, TripDocument, TripGDriveConfig, TripHubState, TripItem, TripLinkedDoc, TripTodo, TripTodoStage,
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

export function formatBytes(bytes: number): string {
  if (!Number.isFinite(bytes) || bytes <= 0) return "0 KB";
  if (bytes < 1024 * 1024) return `${Math.max(1, Math.round(bytes / 1024))} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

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

export function TripDocPreviewModal({
  doc,
  codeParam = "",
  t,
  onClose,
}: {
  doc: { title: string; ext: string; mime_type: string; file_url: string; original_name?: string; gdrive_web_url?: string } | null;
  codeParam?: string;
  t: (k: string, vars?: Record<string, string | number>) => string;
  onClose: () => void;
}) {
  const [blobUrl, setBlobUrl] = useState<string>("");
  const [cachedBlob, setCachedBlob] = useState<Blob | null>(null);
  const [loadingBlob, setLoadingBlob] = useState<boolean>(false);
  const [offlineMiss, setOfflineMiss] = useState<boolean>(false);

  const sep = doc ? (doc.file_url.includes("?") ? "&" : "?") : "?";
  const authQs = doc && codeParam ? `${sep}code=${encodeURIComponent(codeParam)}` : "";
  const previewUrl = doc ? `${doc.file_url}${authQs}` : "";

  useEffect(() => {
    if (!doc || !previewUrl) {
      setBlobUrl("");
      setCachedBlob(null);
      setOfflineMiss(false);
      return;
    }
    let alive = true;
    let createdUrl = "";
    setLoadingBlob(true);
    setOfflineMiss(false);
    void readOrFetchFileBlob(previewUrl)
      .then(({ blob }) => {
        if (!alive) return;
        createdUrl = URL.createObjectURL(blob);
        setCachedBlob(blob);
        setBlobUrl(createdUrl);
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
  }, [doc, previewUrl]);

  if (!doc) return null;
  const dlSep = previewUrl.includes("?") ? "&" : "?";
  const downloadUrl = `${previewUrl}${dlSep}download=1`;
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
          {cachedBlob && (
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
          <a className="btn primary sm" href={blobUrl || downloadUrl} download={fileName}>
            <Download size={14} strokeWidth={1.7} /> {t("tripDocDownload")}
          </a>
        </div>
        {offlineMiss ? (
          <Empty>{t("offlineFileNotCachedYet")}</Empty>
        ) : loadingBlob && !blobUrl ? (
          <p className="muted small" role="status">{t("loading")}</p>
        ) : isPdf ? (
          <iframe className="trip-doc-iframe" src={blobUrl || previewUrl} title={doc.title} />
        ) : (
          <img className="trip-doc-preview-img" src={blobUrl || previewUrl} alt={doc.title} />
        )}
      </div>
    </Modal>
  );
}

function RecoverableTripDocuments({ tripId, attachments, onArchived }: {
  tripId: number;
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
      await api(`/api/chat/attachments/${encodeURIComponent(id)}/archive-to-trip`, "POST", { project_id: tripId, visibility });
      await onArchived();
      toast(t("chatSavedToVaultToast"));
    } catch {
      toast(t("actionFailed"));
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
            <button type="button" className="btn sm" disabled={saving !== null} onClick={() => void archive(att.id, "shared")}>{t("tripRecoverShared")}</button>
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
  progress: number;
  status: UploadStatus;
  reason?: string;
};

// Keep upload state across tabs and trips, isolated by user and sign-in epoch.
let queue: VaultUploadJob[] = [];
const watchers = new Set<() => void>();
const subscribe = (notify: () => void) => { watchers.add(notify); return () => { watchers.delete(notify); }; };
function setUploadJobs(update: (jobs: VaultUploadJob[]) => VaultUploadJob[]) {
  const epoch = currentOfflineEpoch();
  const next = update(queue).filter(j => j.epoch === epoch);
  const finished = new Set(next.filter(j => j.status === "done").slice(-12));
  queue = next.filter(j => j.status !== "done" || finished.has(j));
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
    {projects.map(p => <p key={p.id} style={{ overflowWrap: "anywhere" }}>{b(p.name)} · {jobs.filter(j => j.tripId === p.id)
      .map(job => uploadStatusLabel(job, t, "tripVaultErrorRetry")).join(" · ")}</p>)}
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
  const [reviewFiles, setReviewFiles] = useState<File[]>([]);
  const [togglingVisId, setTogglingVisId] = useState<string | null>(null);
  const { state: appState } = useApp();
  const myUid = appState.user.id;
  const uploadJobs = useUploads(myUid).filter(j => j.tripId === trip.id);
  const uploading = uploadJobs.some(j => j.status !== "failed" && j.status !== "done");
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

  function pickFiles(fileList: FileList | null) {
    if (!fileList?.length || !canWrite || uploading) return;
    setReviewFiles(Array.from(fileList));
  }

  async function handleFiles(files: TripUploadFile[]) {
    setReviewFiles([]);
    const jobs: VaultUploadJob[] = files.map((entry) => ({
      uid: myUid, ...bookingFile(entry.file), visibility: entry.visibility, name: entry.file.name,
      pdf: isTripPdf(entry.file),
      tripId: trip.id, autoExtract, transitTraveler,
      progress: 0, status: "queued",
    }));
    setUploadJobs((current) => [...current, ...jobs]);
    for (const job of jobs) await uploadOne(job);
  }
  async function uploadOne(job: VaultUploadJob) {
    if (!job.file) return;

    const update = (patch: Partial<VaultUploadJob>) => {
      setUploadJobs((all) => all.map((item) => item.id === job.id ? { ...item, ...patch } : item));
    };
    update({ status: "uploading", progress: 0, reason: "" });
    const { file, visibility } = job;
    const invalid = tripVaultFileFailure(file);
    if (invalid) { update({ status: "failed", reason: invalid.reason }); return; }
    try {
      const doc = await uploadTripDocument({ file, id: job.id, epoch: job.epoch }, myUid, job.tripId, visibility,
        (progress) => update({ progress, status: progress >= 100 ? "processing" : "uploading" }),
        job.autoExtract, job.transitTraveler);
      if (filter !== "all" && doc.doc_kind !== filter) setFilter("all");
      update({ status: "done", progress: 100, file: undefined });
    } catch (error) { update({ status: "failed", reason: tripVaultRequestFailure(file, error).reason }); }
  }

  async function toggleVisibility(doc: TripDocument) {
    const next = doc.visibility === "private" ? "shared" : "private";
    setTogglingVisId(doc.id);
    try {
      await api(`/api/trips/${trip.id}/documents/${doc.id}`, "PATCH", { visibility: next });
      await Promise.all([onRefreshHub(), onReloadState()]);
      toast(next === "private" ? t("tripDocNowPrivateToast") : t("tripDocNowSharedToast"));
    } catch {
      toast(t("actionFailed"));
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
    } catch {
      toast(t("actionFailed"));
    } finally {
      setCachingDocId(null);
    }
  }

  async function cacheAllOfflineForTrip() {
    setCachingTrip(true);
    try {
      const res = await cacheTripOfflinePack(trip.id, (p) => api(p));
      toast(t("offlineTripPackSavedToast", { n: res.cachedDocs }));
    } catch {
      toast(t("actionFailed"));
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
      await api(`/api/trips/${trip.id}/documents/${doc.id}/sync-gdrive`, "POST", {});
      await onRefreshHub();
      toast(t("tripGdriveSyncedToast", { n: 1 }));
    } catch {
      toast(t("actionFailed"));
    } finally {
      setSyncingDocId(null);
    }
  }

  async function syncAllDocs() {
    setSyncingAll(true);
    try {
      const res = await api<{ synced: number }>(`/api/trips/${trip.id}/gdrive/sync-all`, "POST", {});
      await onRefreshHub();
      toast(t("tripGdriveSyncedToast", { n: res.synced }));
    } catch {
      toast(t("actionFailed"));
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
      <section className="trip-storage-bar">
        <div className="trip-storage-info">
          <span className="trip-storage-ic"><HardDrive size={18} strokeWidth={1.75} /></span>
          <div className="trip-storage-copy">
            <strong>
              <span>{t("tripStorageTitle")}</span>
              <span className={`badge${allTripDocsCached ? " shield" : ""}`}>
                <Check size={11} strokeWidth={2} /> {t("offlineTripVaultStatus", { cached: cachedInTripCount, total: docs.length })}
              </span>
              <span className={`badge${gd.configured ? " shield" : ""}`}>
                <Cloud size={12} strokeWidth={1.75} /> {gd.configured ? t("tripGdriveConnected") : t("tripGdriveNotSet")}
              </span>
            </strong>
            <p className="tnum">{t("tripStorageFreeSummary", { count: docs.length, used: usedStr, free: freeGbStr })}</p>
          </div>
        </div>
        <div className="trip-storage-actions">
          <button
            type="button"
            className={`btn sm${allTripDocsCached ? "" : " primary"}`}
            disabled={cachingTrip}
            onClick={() => void cacheAllOfflineForTrip()}
          >
            <Download size={13} strokeWidth={1.75} />
            <span>{cachingTrip ? t("offlineCachingBtn") : allTripDocsCached ? t("offlineTripReadyBtn", { n: cachedInTripCount }) : t("offlineSaveTripBtn")}</span>
          </button>
          {gd.configured && docs.some((d) => !d.gdrive_file_id) && canWrite && (
            <button type="button" className="btn sm primary" disabled={syncingAll} onClick={() => void syncAllDocs()}>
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

      <section className="card pad stack">
        <div className="row-gap wrap">
          <div className="grow">
            <h3>{t("tripVaultTitle")}</h3>
            <p className="muted small">{t("tripMemberVaultScope")}</p>
          </div>
          {canWrite && (
            <label className="row-gap small trip-vault-autoextract">
              <span>{t("tripVaultAutoExtract")}</span>
              <Switch checked={autoExtract} onChange={setAutoExtract} label={t("tripVaultAutoExtract")} />
            </label>
          )}
        </div>
        {canWrite && <TripVisibilityPreference />}

        {canWrite && (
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
            <strong>{uploading ? t("tripVaultUploading") : t("tripVaultUploadBtn")}</strong>
            <span className="muted small">{t("tripVaultDropHint")}</span>
            <input
              type="file"
              accept={TRIP_FILE_ACCEPT}
              multiple
              disabled={uploading}
              onChange={(e) => {
                pickFiles(e.currentTarget.files);
                e.currentTarget.value = "";
              }}
            />
          </label>
        )}

        <p className="muted small">{t("uploadResumeTripHint")}</p>
        {uploadJobs.length > 0 && <div className="notice small" aria-live="polite">
          {uploadJobs.map((job) => <div key={job.id} style={{ overflowWrap: "anywhere", marginBottom: 8 }}>
            <strong>{job.name}</strong> · {t(job.visibility === "private" ? "tripDocPrivateBadge" : "tripDocSharedBadge")} · {job.pdf ? "PDF" : t("uploadKindImage")} · {uploadStatusLabel(job, t, "tripVaultErrorRetry")}
            {job.status === "uploading" && <progress max={100} value={job.progress} aria-label={job.name} />}
            {job.status === "failed" && canWrite && <button type="button" className="btn sm" disabled={uploading} onClick={() => void uploadOne(job)}>{t("weekRetry")}</button>}
          </div>)}
        </div>}
        {hub && <TripVaultFilters docs={docs} filter={filter} onChange={setFilter} t={t} />}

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
          <Empty>{t("tripVaultEmpty")}</Empty>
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
                      ) : trip.members.length > 1 ? (
                        <span className="badge pin"><Users size={11} strokeWidth={2} /> {t("tripDocSharedBadge")}</span>
                      ) : null}
                      {isDocCached(doc) && (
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
                      {!isDocCached(doc) && (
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
                      {canWrite && doc.uploader_user_id === myUid && (
                        <button
                          type="button"
                          className="btn ghost sm"
                          disabled={togglingVisId === doc.id}
                          onClick={() => void toggleVisibility(doc)}
                          title={doc.visibility === "private" ? t("tripDocMakeShared") : t("tripDocMakePrivate")}
                        >
                          {doc.visibility === "private" ? <Users size={13} strokeWidth={1.75} /> : <Lock size={13} strokeWidth={1.75} />}
                          <span>{doc.visibility === "private" ? t("tripDocMakeShared") : t("tripDocMakePrivate")}</span>
                        </button>
                      )}
                      {gd.configured && !doc.gdrive_file_id && canWrite && (
                        <button
                          type="button"
                          className="btn ghost sm"
                          disabled={syncingDocId === doc.id}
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

      {reviewFiles.length > 0 && (
        <TripFileReview files={reviewFiles} initial={defaultVisibility} acceptLabel={t("tripUploadConfirmed")}
          hint={[t("pwaTargetTrip"), b(trip.name), t(autoExtract ? "tripVaultAutoExtract" : "tripTabVaultShort"),
            trip.visibility === "shared" ? trip.members.map(m => m.display_name || m.username).join("、") : t("tripOnlyPrivate"),
            autoExtract && trip.visibility === "shared" ? t("tripPrivateFileHint") : ""].filter(Boolean).join(" · ")}
          onAccept={(entries) => void handleFiles(entries)} onClose={() => setReviewFiles([])} />
      )}
      {canWrite && !!hub?.recoverable_attachments?.length && (
        <RecoverableTripDocuments tripId={trip.id} attachments={hub.recoverable_attachments} onArchived={onRefreshHub} />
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
  tripId,
  hub,
  canWrite,
  retentionDays,
  t,
  toast,
  onRefreshHub,
}: {
  tripId: number;
  hub: TripHubState | null;
  canWrite: boolean;
  retentionDays: number;
  t: (k: string, vars?: Record<string, string | number>) => string;
  toast: (msg: string, opts?: { undoTrashId?: number }) => void;
  onRefreshHub: () => Promise<void>;
}) {
  const [stageFilter, setStageFilter] = useState<"all" | TripTodoStage>("all");
  const [todoTitle, setTodoTitle] = useState("");
  const [todoStage, setTodoStage] = useState<TripTodoStage>("pre_trip");
  const [todoAssignee, setTodoAssignee] = useState("");
  const [addingTodo, setAddingTodo] = useState(false);
  const [editingTodo, setEditingTodo] = useState<TripTodo | null>(null);

  const memo = hub?.memo ?? { body_md: "", updated_by: "", updated_at: 0 };
  const [editingMemo, setEditingMemo] = useState(false);
  const [memoDraft, setMemoDraft] = useState(memo.body_md);
  const [savingMemo, setSavingMemo] = useState(false);
  const [memoBase, setMemoBase] = useState(hub?.memo?.version);
  const memoConflict = !!memoBase && !!hub && memoBase !== hub.memo.version;
  const { state } = useApp();
  const uid = state.user.id;
  const memoKey = "memo." + tripId;
  type Draft = { draft: string; base?: string };
  const [recovered, setRecovered] = useState<Draft>();
  useEffect(() => {
    let live = true;
    void readEdit<Draft>(uid, memoKey).then(d => { if (live) setRecovered(d); }).catch(() => undefined);
    return () => { live = false; };
  }, [uid, memoKey]);
  function adoptMemo() {
    setMemoBase(hub?.memo.version); setMemoDraft(memo.body_md); setEditingMemo(true);
  }

  const todos = hub?.todos ?? [];
  const openCount = todos.filter((td) => !td.done).length;
  const visibleTodos = stageFilter === "all" ? todos : todos.filter((td) => td.stage === stageFilter);

  async function addTodo() {
    if (!todoTitle.trim() || addingTodo) return;
    setAddingTodo(true);
    try {
      await api(`/api/trips/${tripId}/todos`, "POST", {
        title: todoTitle.trim(),
        stage: todoStage,
        assignee: todoAssignee.trim(),
      });
      setTodoTitle("");
      setTodoAssignee("");
      await onRefreshHub();
    } catch {
      toast(t("actionFailed"));
    } finally {
      setAddingTodo(false);
    }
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
    if (memoConflict || !hub) return;
    setSavingMemo(true);
    try {
      await api(`/api/trips/${tripId}/memo`, "PUT", { body_md: memoDraft, base_version: memoBase });
      await keepEdit(uid, memoKey, null).catch(() => undefined);
      setRecovered(undefined);
      await onRefreshHub();
      setEditingMemo(false);
      toast(t("tripMemoSavedToast"));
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
    } finally {
      setSavingMemo(false);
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
              onChange={(e) => setTodoTitle(e.target.value)}
              placeholder={t("tripTodoAddPh")}
              aria-label={t("tripTodoAddPh")}
              maxLength={160}
              required
            />
            <Select
              ariaLabel={t("tripTodosTitle")}
              value={todoStage}
              onChange={(v) => setTodoStage(v as TripTodoStage)}
              options={[
                { value: "pre_trip", label: t("tripTodoStage_pre_trip") },
                { value: "booking", label: t("tripTodoStage_booking") },
                { value: "on_trip", label: t("tripTodoStage_on_trip") },
                { value: "return", label: t("tripTodoStage_return") },
              ]}
            />
            <input
              value={todoAssignee}
              onChange={(e) => setTodoAssignee(e.target.value)}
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
              <div key={td.id} className="trip-todo-row">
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
          setMemoDraft(recovered.draft); setMemoBase(recovered.base); setEditingMemo(true);
        }}>{t("tripDraftRestore")}</button>}
        {editingMemo ? (
          <div className="stack">
            {memoConflict && <TripConflict t={t} latest={memo.body_md} adopt={adoptMemo} retain={() => setMemoBase(hub?.memo.version)} />}
            <textarea
              className="area trip-memo-area"
              rows={9}
              value={memoDraft}
              onChange={(e) => setMemoDraft(e.target.value)}
              placeholder={t("tripMemoPlaceholder")}
            />
            <div className="row-gap end">
              <button type="button" className="btn sm" onClick={() => setEditingMemo(false)} disabled={savingMemo}>{t("cancel")}</button>
              <button type="button" className="btn primary sm" onClick={() => void saveMemo()} disabled={savingMemo || memoConflict || !hub}>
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
  locale,
  toast,
  onClose,
  onCoopChange,
  onReloadState,
}: {
  trip: Project;
  coop: TripCoopSettings | null;
  t: (k: string, vars?: Record<string, string | number>) => string;
  locale: Locale;
  toast: (msg: string) => void;
  onClose: () => void;
  onCoopChange: (next: TripCoopSettings) => void;
  onReloadState: () => Promise<void>;
}) {
  const { state, b } = useApp();
  const [busy, setBusy] = useState(false);
  const [passInput, setPassInput] = useState("");
  const [inviteUser, setInviteUser] = useState("");
  const [inviteRole, setInviteRole] = useState<"editor" | "viewer">("editor");
  const [notFoundHandle, setNotFoundHandle] = useState("");

  const memberUsernames = new Set(trip.members.map((m) => m.username.toLowerCase()));
  const uninvitedFriends = (state.connections?.friends ?? []).filter(
    (f) => !memberUsernames.has(f.username.toLowerCase()),
  );
  const externalContacts = state.connections?.external_contacts ?? [];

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

  async function inviteMember(overrideUsername?: string) {
    const uname = (overrideUsername ?? inviteUser).trim().replace(/^@/, "").trim().toLowerCase();
    if (!uname || busy) return;
    setBusy(true);
    setNotFoundHandle("");
    try {
      await api(`/api/projects/${trip.id}/members`, "POST", { username: uname, role: inviteRole });
      setInviteUser("");
      await onReloadState();
      toast(t("tripCoopMemberInvited"));
    } catch (err) {
      if (err instanceof ApiError && err.status === 404) {
        setNotFoundHandle(uname);
      } else {
        toast(t("actionFailed"));
      }
    } finally {
      setBusy(false);
    }
  }

  async function saveExternalAndCopyCoop(displayName: string, handleRaw = "") {
    if (busy) return;
    setBusy(true);
    try {
      if (handleRaw) {
        await api("/api/connections/contacts", "POST", {
          display_name: displayName,
          handle: `@${handleRaw.replace(/^@/, "")}`,
          circle: "travel",
          timezone: trip.timezone || state.user.home_timezone || "Asia/Shanghai",
        });
      }
      await api(`/api/trips/${trip.id}/companions`, "POST", {
        display_name: displayName,
        handle: handleRaw ? `@${handleRaw.replace(/^@/, "")}` : "",
      }).catch(() => undefined);
      let activeCoop = cur;
      if (!activeCoop.enabled || !activeCoop.share_path) {
        const res = await api<{ coop: TripCoopSettings }>(`/api/trips/${trip.id}/coop`, "PATCH", { enabled: true });
        activeCoop = res.coop;
        onCoopChange(res.coop);
      }
      const shareUrl = `${window.location.origin}${activeCoop.share_path}`;
      await copyTripPassLink(shareUrl);
      await onReloadState();
      setNotFoundHandle("");
      setInviteUser("");
      toast(t("connExternalTripLinkCopied", { name: displayName, trip: b(trip.name) }));
    } catch {
      toast(t("actionFailed"));
    } finally {
      setBusy(false);
    }
  }

  async function removeMember(username: string) {
    setBusy(true);
    try {
      await api(`/api/projects/${trip.id}/members/${encodeURIComponent(username)}`, "DELETE");
      await onReloadState();
      toast(t("tripCoopMemberRemoved"));
    } catch {
      toast(t("actionFailed"));
    } finally {
      setBusy(false);
    }
  }

  return (
    <Modal title={t("tripCoopModalTitle")} closeLabel={t("close")} onClose={onClose}>
      <div className="stack">
        <p className="muted small">{t("tripCoopModalHint")}</p>

        <label className="trip-coop-switch-row">
          <span><Share2 size={14} strokeWidth={1.75} /> {t("tripCoopEnableLink")}</span>
          <Switch checked={cur.enabled} disabled={busy} onChange={(next) => void patchCoop({ enabled: next })} label={t("tripCoopEnableLink")} />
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
              value={inviteUser}
              onChange={(e) => {
                setInviteUser(e.target.value);
                if (notFoundHandle) setNotFoundHandle("");
              }}
              placeholder={t("tripCoopInviteUserPh")}
              aria-label={t("tripCoopInviteUserPh")}
              maxLength={40}
            />
            <Select
              ariaLabel={t("tripCoopMembersTitle")}
              value={inviteRole}
              onChange={(v) => setInviteRole(v as "editor" | "viewer")}
              options={[
                { value: "editor", label: t("role_editor") },
                { value: "viewer", label: t("role_viewer") },
              ]}
            />
            <button type="submit" className="btn sm primary" disabled={busy || !inviteUser.trim()}>
              <UserPlus size={13} strokeWidth={1.75} /> {t("tripCoopInviteBtn")}
            </button>
          </form>

          {notFoundHandle && (
            <div className="conn-fallback-box" role="status">
              <p>{t("connTripFallbackCard", { user: notFoundHandle })}</p>
              <button
                type="button"
                className="btn sm primary"
                disabled={busy}
                onClick={() => void saveExternalAndCopyCoop(notFoundHandle, notFoundHandle)}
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
                        onClick={() => void inviteMember(f.username)}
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
                        onClick={() => void saveExternalAndCopyCoop(c.display_name, "")}
                      >
                        <Link2 size={12} strokeWidth={1.85} />
                        <span>{c.display_name}</span>
                        {c.handle && <small>{c.handle}</small>}
                      </button>
                    ))}
                  </div>
                </>
              )}
            </div>
          )}
          <div className="chips">
            {trip.members.map((m) => (
              <span key={m.username} className="chip">
                <Monogram name={m.display_name} size={18} />
                <span>{m.display_name}</span>
                <small className="muted">({locale === "zh" ? t(`role_${m.role}`) : m.role})</small>
                {m.role !== "owner" && (
                  <button
                    type="button"
                    className="icon-btn sm"
                    disabled={busy}
                    onClick={() => void removeMember(m.username)}
                    aria-label={t("deleteBooking")}
                  >
                    <Trash2 size={12} strokeWidth={1.65} />
                  </button>
                )}
              </span>
            ))}
            {(trip.companions ?? []).map((comp) => (
              <span key={`comp-${comp.username}`} className="chip">
                <Monogram name={comp.display_name} size={18} />
                <span>{comp.display_name}</span>
                <small className="muted">({t("connBadgeExternal")})</small>
                <button
                  type="button"
                  className="icon-btn sm"
                  disabled={busy}
                  onClick={async () => {
                    setBusy(true);
                    try {
                      await api(`/api/trips/${trip.id}/companions/${encodeURIComponent(comp.username)}`, "DELETE");
                      await onReloadState();
                      toast(t("tripCompanionRemovedToast"));
                    } catch {
                      toast(t("actionFailed"));
                    } finally {
                      setBusy(false);
                    }
                  }}
                  aria-label={t("deleteBooking")}
                >
                  <Trash2 size={12} strokeWidth={1.65} />
                </button>
              </span>
            ))}
          </div>
        </div>
      </div>
    </Modal>
  );
}
