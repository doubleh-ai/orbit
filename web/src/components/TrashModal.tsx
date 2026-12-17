import { useCallback, useEffect, useRef, useState } from "react";
import { RotateCcw, Search, Trash2 } from "lucide-react";
import { api, ApiError } from "../api";
import { travelerName } from "../tripTracks";
import { useApp, type RecordTarget } from "../ctx";
import { currentOfflineEpoch } from "../offlineVault";
import type { Cabin, TrashItem, TrashListResponse } from "../types";
import { Empty, Modal, Select } from "../ui";

export function restoreErrorKey(error: unknown) {
  if (error instanceof ApiError && error.status === 409) {
    switch (error.message) {
      case "parent project is no longer writable":
      case "parent trip is no longer writable":
        return "trashParentUnavailable";
      case "parent ledger no longer exists":
      case "ledger is no longer writable":
        return "trashBookUnavailable";
      case "A retained attachment is missing or damaged.":
        return "trashAttachmentDamaged";
      case "settlement changed, check the latest balances":
      case "Repayments exceed advances between these participants.":
        return "trashSettlementChanged";
      case "This record already exists.":
      case "This submission has already been saved.":
        return "trashAlreadySaved";
      case "The original expense is missing or its refundable balance changed.":
        return "trashRefundChanged";
      case "The original debt participants must still belong to the ledger.":
      case "The ledger currency changed after this entry was deleted.":
        return "trashLedgerChanged";
    }
  }
  return "trashRestoreFailed";
}

const CABIN_TABS: { id: Cabin | "all"; key: string }[] = [
  { id: "all", key: "trashAllCabins" },
  { id: "work", key: "navWork" },
  { id: "trips", key: "navTrips" },
  { id: "schedule", key: "navSchedule" },
  { id: "ledger", key: "navLedger" },
  { id: "life", key: "navLife" },
  { id: "connections", key: "navConnections" },
  { id: "triage", key: "navTriage" },
  { id: "agents", key: "navAgents" },
];

type TripVersionFields = Record<string, string | number>;
type TripVersionPreview = {
  base_version: string;
  current: TripVersionFields;
  historical: TripVersionFields;
};
type TripRestorePreview = {
  kind: "trip" | "trip_attachment_recovery";
  base_version: string;
  available_attachments: number;
  unavailable_attachments: { name: string | null; title: string | null; reason: "missing" | "damaged" | "uploader" }[];
};

function versionFields(value: TripVersionFields, locale: string, t: (label: string) => string) {
  const day = value.date ? String(value.date) : String(value.day_index || "");
  const nights = value.end_day ? Math.max(0, Number(value.end_day) - Number(value.day_index)) : 0;
  let travelers = "";
  try {
    const parsed = JSON.parse(String(value.travelers_json || "[]"));
    if (Array.isArray(parsed)) travelers = parsed.filter((name) => typeof name === "string").map(key => travelerName(key, t)).join(", ");
  } catch { /* Legacy rows can omit the traveler list. */ }
  return [
    ["trashVersionTitle", value[`title_${locale}`] || value.title_en],
    ["tripLocalDepartureDate", day],
    ["trashVersionTime", [value.start_time, value.end_time].filter(Boolean).join(" – ")],
    ["tripPassOriginTimezone", value.origin_tz || value.timezone],
    ["tripPassDestinationTimezone", value.dest_tz || value.timezone],
    ["trashVersionDayOffset", value.day_offset || ""],
    ["trashVersionNights", nights || ""],
    ["trashVersionBooking", value.code_badge],
    ["tripTrackAssignLabel", travelers],
    ["trashVersionAssignee", value.assignee],
    ["trashVersionAddress", value.address],
    ["trashVersionNotes", value[`meta_${locale}`]],
  ] as const;
}

export function TrashButton({ cabin, compact = false }: { cabin: Cabin | "all"; compact?: boolean }) {
  const { state, t, openTrash } = useApp();
  const count = cabin === "all"
    ? (state.trash_summary?.total ?? 0)
    : (state.trash_summary?.by_cabin?.[cabin] ?? 0);
  return (
    <button
      type="button"
      className={compact ? "btn sm ghost trash-trigger-btn" : "btn sm trash-trigger-btn"}
      onClick={() => openTrash(cabin)}
      aria-label={t("trashTitle")}
      title={t("trashTitle")}
    >
      <Trash2 size={14} strokeWidth={1.65} aria-hidden="true" />
      <span>{t("trashBtn")}</span>
      {count > 0 && <span className="trash-trigger-cnt tnum">{count}</span>}
    </button>
  );
}

type RestoreReceipt = {
  entity_kind: string;
  restored_id: number | string;
  project_id?: number;
  ledger_id?: number;
  date?: string;
  undo_id?: number;
  remaining_attachments?: number;
};

function restoredTarget(result: RestoreReceipt): RecordTarget | null {
  // IDs may be reassigned during recovery. Never navigate by title or old ID.
  const id = result.restored_id;
  const project = result.project_id;
  if (typeof id === "string") {
    switch (result.entity_kind) {
      case "habit": return { cabin: "life", kind: "habit", id };
      case "journal_entry": return { cabin: "life", kind: "journal", id };
      case "memory": return { cabin: "agents", kind: "memory", id };
      case "trip_document": return project ? { cabin: "trips", id: project, vault: true, documentId: id } : null;
    }
  } else {
    switch (result.entity_kind) {
      case "task": return { cabin: "work", kind: "task", id };
      case "project": return { cabin: "work", kind: "project", id };
      case "trip": return { cabin: "trips", id };
      case "trip_attachment_recovery": return { cabin: "trips", id, vault: true };
      case "trip_item": return project ? { cabin: "trips", id: project, itemId: id } : null;
      case "trip_todo": return project ? { cabin: "trips", id: project, todoId: id } : null;
      case "trip_expense": return project ? { cabin: "trips", id: project, expenseId: id } : null;
      case "ledger": return { cabin: "ledger", id };
      case "ledger_entry": return result.ledger_id ? { cabin: "ledger", id: result.ledger_id, entryId: id } : null;
      case "contact": return { cabin: "connections", kind: "external", id };
      case "vault_item": return { cabin: "life", kind: "vault", id };
    }
  }
  return null;
}

type TrashChange =
  | { kind: "one"; item: TrashItem; version: string }
  | { kind: "empty"; cabin: Cabin | "all"; count: number; version: string }
  | { kind: "ret"; from: number; to: number; expiring: number; version: string };

const PAGE_SIZE = 40;

export function TrashModal({
  initialCabin = "all",
  onClose,
}: {
  initialCabin?: Cabin | "all";
  onClose: () => void;
}) {
  const { t, b, locale, reload, toast, openRecord, openScheduleDay, state } = useApp();
  const [filterCabin, setFilterCabin] = useState<Cabin | "all">(initialCabin);
  const [query, setQuery] = useState("");
  const [data, setData] = useState<TrashListResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [limit, setLimit] = useState(PAGE_SIZE);
  const [restored, setRestored] = useState<RestoreReceipt | null>(null);
  const [notice, setNotice] = useState("");
  const [review, setReview] = useState<TrashChange | null>(null);
  const search = useRef<HTMLInputElement>(null);
  const listRequest = useRef(0);
  const [busyId, setBusyId] = useState<number | "empty" | "ret" | null>(null);
  const [preview, setPreview] = useState<{ id: number; data: TripVersionPreview } | null>(null);
  const [tripPreview, setTripPreview] = useState<{ id: number; data: TripRestorePreview } | null>(null);
  const [undoId, setUndoId] = useState<number | null>(null);
  const previewRegion = useRef<HTMLElement>(null);
  const previewRequest = useRef(0);

  useEffect(() => {
    if (!preview && !tripPreview) return;
    previewRegion.current?.focus({ preventScroll: true });
    previewRegion.current?.scrollIntoView({ block: "nearest" });
  }, [preview, tripPreview]);

  // Load the complete visible index once so a late request for a different
  // cabin can never replace the list the user is about to act on.
  const fetchTrash = useCallback(async () => {
    const request = ++listRequest.current;
    setLoading(true);
    try {
      const next = await api<TrashListResponse>("/api/trash");
      if (request === listRequest.current) setData(next);
    } catch {
      if (request === listRequest.current) setData(null);
    } finally {
      if (request === listRequest.current) setLoading(false);
    }
  }, []);

  useEffect(() => {
    void fetchTrash();
    return () => { listRequest.current++; previewRequest.current++; };
  }, [fetchTrash]);

  function filter(cabin: Cabin | "all", value: string) {
    previewRequest.current++;
    setPreview(null);
    setTripPreview(null);
    setRestored(null);
    setNotice("");
    setFilterCabin(cabin);
    setQuery(value);
    setLimit(PAGE_SIZE);
  }

  function subtitle(item: TrashItem) {
    const text = b(item.subtitle);
    if (item.entity_kind !== "task") return text;
    return text.replace(/\b(backlog|in_progress|review|done)$/, status => t(`chatTaskStatus_${status}`));
  }

  const kw = query.trim().toLocaleLowerCase(locale);
  const items = (data?.items ?? []).filter(it =>
    (filterCabin === "all" || it.cabin === filterCabin) &&
    (!kw || [it.title.zh, it.title.en, it.subtitle.zh, it.subtitle.en, it.entity_kind,
      t(`trashKind_${it.entity_kind}`), subtitle(it)].some(v => v.toLocaleLowerCase(locale).includes(kw)))
  );
  const disabled = busyId !== null || loading;
  const retentionDays = data?.retention_days ?? state.trash_summary?.retention_days ?? 30;
  const target = restored && restoredTarget(restored);
  const restoredDay = restored?.entity_kind === "schedule_block" && restored.date && typeof restored.restored_id === "number"
    ? { date: restored.date, id: restored.restored_id } : null;
  // Global index is sorted by deletion time, newest first. The server
  // checks this exact set and expiration count again in the write transaction.
  const expiring = review?.kind === "ret" && review.expiring ? data?.items.slice(-review.expiring) : null;
  const currentFields = preview ? versionFields(preview.data.current, locale, t) : [];
  const historicalFields = preview ? versionFields(preview.data.historical, locale, t) : [];
  const shownFields = new Set(currentFields.flatMap(([label, value], index) =>
    label === "trashVersionTitle" || label === "tripLocalDepartureDate" || value !== historicalFields[index]?.[1] ? [label] : [],
  ));
  const dateFmt = new Intl.DateTimeFormat(locale === "zh" ? "zh-CN" : "en-US", {
    month: "short", day: "numeric", hour: "2-digit", minute: "2-digit",
  });

  async function previewVersion(id: number) {
    const epoch = currentOfflineEpoch();
    const request = ++previewRequest.current;
    setBusyId(id);
    setPreview(null);
    setTripPreview(null);
    try {
      const data = await api<TripVersionPreview>(`/api/trash/${id}/preview`);
      if (epoch === currentOfflineEpoch() && request === previewRequest.current) setPreview({ id, data });
    } catch {
      toast(t("trashVersionUnavailable"));
    } finally {
      setBusyId(null);
    }
  }

  async function previewTrip(id: number) {
    const epoch = currentOfflineEpoch();
    const request = ++previewRequest.current;
    setBusyId(id);
    setPreview(null);
    setTripPreview(null);
    try {
      const data = await api<TripRestorePreview>(`/api/trash/${id}/preview`);
      if (epoch === currentOfflineEpoch() && request === previewRequest.current) setTripPreview({ id, data });
    } catch {
      toast(t("trashTripPreviewUnavailable"));
    } finally {
      setBusyId(null);
    }
  }

  async function restoreItem(id: number, baseVersion?: string, trip?: TripRestorePreview) {
    setRestored(null);
    setNotice("");
    setBusyId(id);
    try {
      const result = await api<RestoreReceipt>(`/api/trash/${id}/restore`, "POST",
        baseVersion ? { base_version: baseVersion, ...(trip && { allow_partial: trip.unavailable_attachments.length > 0 }) } : undefined);
      setPreview(null);
      setTripPreview(null);
      setUndoId(result.undo_id ?? null);
      await Promise.all([reload(), fetchTrash()]);
      if (!result.undo_id) setRestored(result);
    } catch (error) {
      if (error instanceof ApiError && error.status === 409) void reload();
      if (baseVersion) setPreview(null);
      if (!(error instanceof ApiError) || error.status >= 500) {
        setTripPreview(null);
        setNotice("trashRequestUnknown");
        await Promise.all([fetchTrash(), reload()]);
      } else if (trip) {
        setTripPreview(null);
        if (error instanceof ApiError && error.status === 404) {
          toast(t("trashTripPreviewUnavailable"));
          await fetchTrash();
        } else {
          toast(t(error instanceof ApiError && error.message === "trip_restore_preview_required"
            ? "trashTripPreviewChanged" : "trashRestoreFailed"));
        }
      } else if (error instanceof ApiError && error.status === 404) {
        setNotice("trashReviewChanged");
        await Promise.all([fetchTrash(), reload()]);
      } else toast(t(baseVersion
        ? error.status === 409 ? "trashVersionConflict" : "trashVersionUnavailable"
        : restoreErrorKey(error)));
    } finally {
      setBusyId(null);
    }
  }

  async function apply(change: TrashChange) {
    if (disabled) return;
    setBusyId(change.kind === "one" ? change.item.id : change.kind);
    const headers = { "X-Orbit-Expected": change.version };
    setRestored(null);
    setNotice("");
    try {
      if (change.kind === "ret") {
        await api("/api/trash/settings", "PATCH", { retention_days: change.to }, headers);
        toast(t("trashRetentionSaved", { n: change.to }));
      } else if (change.kind === "one") {
        await api(`/api/trash/${change.item.id}`, "DELETE", undefined, headers);
        toast(t("trashPurged"));
      } else {
        const qs = change.cabin === "all" ? "" : `?cabin=${change.cabin}`;
        await api(`/api/trash${qs}`, "DELETE", undefined, headers);
        toast(t("trashEmptied"));
      }
    } catch (error) {
      setNotice(error instanceof ApiError && [404, 412, 428].includes(error.status)
        ? "trashReviewChanged" : "trashRequestUnknown");
    } finally {
      setReview(null);
      setPreview(null);
      setTripPreview(null);
      setUndoId(null);
      await Promise.all([fetchTrash(), reload()]);
      setBusyId(null);
    }
  }

  function changeRetention(value: string) {
    const to = Number(value);
    const option = data?.retention_options[to];
    if (!option || to === retentionDays || disabled) return;
    const change: TrashChange = { kind: "ret", from: retentionDays, to,
      expiring: option.expires_now, version: option.version };
    if (to < retentionDays) setReview(change);
    else void apply(change);
  }

  const cancelReview = () => { if (!disabled) setReview(null); };
  const scopeName = (cabin: Cabin | "all") => t(CABIN_TABS.find(tab => tab.id === cabin)!.key);

  return (
    <Modal title={t("trashTitle")} closeLabel={t("close")} onClose={onClose}>
      <div className="trash-modal-body">
        <div className="trash-modal-top">
          <p className="muted small grow">{t("trashHint")}</p>
          <div className="trash-ret-select">
            <Select
              ariaLabel={t("trashRetentionLabel")}
              value={String(retentionDays)}
              disabled={disabled || !data}
              onChange={changeRetention}
              options={[
                { value: "7", label: t("trashRetDays", { n: 7 }) },
                { value: "14", label: t("trashRetDays", { n: 14 }) },
                { value: "30", label: t("trashRetDays", { n: 30 }) },
                { value: "90", label: t("trashRetDays", { n: 90 }) },
              ]}
            />
          </div>
        </div>

        {data && <div className="chips trash-cabin-tabs" role="tablist" aria-label={t("trashTitle")}>
          {CABIN_TABS.map((tab) => {
            const cnt = tab.id === "all" ? (data?.total ?? 0) : (data?.by_cabin?.[tab.id] ?? 0);
            if (!cnt && tab.id !== "all" && tab.id !== filterCabin) return null;
            return (
              <button
                key={tab.id}
                type="button"
                role="tab"
                aria-selected={filterCabin === tab.id}
                className="chip pick"
                data-on={filterCabin === tab.id}
                onClick={() => filter(tab.id, query)}
              >
                <span>{t(tab.key)}</span>
                {cnt > 0 && <em className="tnum">{cnt}</em>}
              </button>
            );
          })}
        </div>}

        <div className="row-gap wrap">
          <label className="work-search grow">
            <Search size={14} strokeWidth={1.65} aria-hidden="true" />
            <input
              type="search"
              disabled={!data}
              ref={search}
              value={query}
              onChange={(e) => filter(filterCabin, e.target.value)}
              placeholder={t("trashSearchPh")}
              aria-label={t("trashSearchPh")}
            />
          </label>
          {data && !kw && items.length > 0 && (
            <button
              type="button"
              className="btn sm ghost"
              disabled={disabled}
              onClick={() => setReview({ kind: "empty", cabin: filterCabin, count: items.length, version: data.versions[filterCabin] })}
            >
              <Trash2 size={13} strokeWidth={1.65} aria-hidden="true" /> {t("trashEmptyBtn")}
            </button>
          )}
        </div>

        {notice && <p className="trash-notice small" role="alert">{t(notice)}</p>}
        {restored && <div className="trash-notice row-gap wrap">
          <span className="grow small" role="status">
            {restored.remaining_attachments
              ? t("trashTripPartiallyRestored", { n: restored.remaining_attachments }) : t("trashRestored")}
          </span>
          {(target || restoredDay) && <button type="button" className="btn sm" disabled={disabled} onClick={() => {
            onClose();
            if (target) openRecord(target);
            else if (restoredDay) openScheduleDay(restoredDay.date, restoredDay.id);
          }}>{t("trashViewRestored")}</button>}
        </div>}
        {undoId !== null && <div className="row-gap wrap">
          <span role="status" className="muted small">{t("trashVersionRestored")}</span>
          <button type="button" className="btn sm" disabled={disabled} onClick={() => void previewVersion(undoId)}>
            {t("trashVersionUndo")}
          </button>
        </div>}
        {preview && <section ref={previewRegion} className="stack" aria-label={t("trashVersionPreview")} tabIndex={-1}>
          <div className="row-gap wrap">
            <strong>{t("trashVersionPreview")}</strong>
            <button type="button" className="btn sm ghost" onClick={() => setPreview(null)}>{t("cancel")}</button>
          </div>
          <div className="row-gap wrap">
            {(["current", "historical"] as const).map((version) => (
              <div className="grow" key={version} style={{ minWidth: 140, overflowWrap: "anywhere" }}>
                <strong>{t(version === "current" ? "trashVersionCurrent" : "trashVersionBefore")}</strong>
                <dl>
                  {(version === "current" ? currentFields : historicalFields).filter(([label]) => shownFields.has(label)).map(([label, value]) => (
                    <div key={label}><dt className="muted small">{t(label)}</dt><dd>{value || "—"}</dd></div>
                  ))}
                </dl>
              </div>
            ))}
          </div>
          <button type="button" className="btn sm primary" disabled={disabled}
            onClick={() => void restoreItem(preview.id, preview.data.base_version)}>{t("trashVersionApply")}</button>
        </section>}

        {tripPreview && <section ref={previewRegion} className="stack" aria-label={t("trashTripPreviewTitle")} tabIndex={-1}>
          <div className="row-gap wrap">
            <strong>{t("trashTripPreviewTitle")}</strong>
            <button type="button" className="btn sm ghost" onClick={() => setTripPreview(null)}>{t("cancel")}</button>
          </div>
          <p className="small">
            {t(tripPreview.data.kind === "trip" ? "trashTripRestoreSummary" : "trashAttachmentRetrySummary",
              { n: tripPreview.data.available_attachments })}
          </p>
          {tripPreview.data.unavailable_attachments.length > 0 && <>
            <p className="small">{t("trashTripUnavailable", { n: tripPreview.data.unavailable_attachments.length })}</p>
            <ul className="small" style={{ overflowWrap: "anywhere" }}>
              {tripPreview.data.unavailable_attachments.map(({ name, title, reason }, index) => (
                <li key={index}>{name || title || t("trashTripPrivateAttachment")}
                  {name && title && name !== title ? ` (${title})` : ""} · {t(`trashTripFile_${reason}`)}</li>
              ))}
            </ul>
            <p className="muted small">{t("trashTripRecoveryHint")}</p>
          </>}
          <div className="row-gap wrap">
            <button type="button" className="btn sm ghost" disabled={disabled}
              onClick={() => void previewTrip(tripPreview.id)}>{t("trashTripRecheck")}</button>
            {(tripPreview.data.kind === "trip" || tripPreview.data.available_attachments > 0) &&
              <button type="button" className="btn sm primary" disabled={disabled}
                onClick={() => void restoreItem(tripPreview.id, tripPreview.data.base_version, tripPreview.data)}>
                {t(tripPreview.data.unavailable_attachments.length ? "trashTripRestoreAvailable" : "trashRestoreBtn")}
              </button>}
          </div>
        </section>}

        {loading && !data ? (
          <p className="muted small" role="status">{t("loading")}</p>
        ) : !data ? (
          <div className="trash-feedback">
            <p role="alert">{t("trashLoadFailed")}</p>
            <button type="button" className="btn sm" onClick={() => void fetchTrash()}>{t("trashReload")}</button>
          </div>
        ) : items.length === 0 ? (
          <div className="trash-feedback">
            <Empty>{t(kw ? "trashNoMatches" : data.total ? "trashCabinEmpty" : "trashEmpty")}</Empty>
            {kw && <button type="button" className="btn sm" onClick={() => {
              filter(filterCabin, "");
              search.current?.focus();
            }}>{t("trashClearSearch")}</button>}
          </div>
        ) : (
          <ul className="trash-list" key={filterCabin}>
            {items.slice(0, limit).map((it) => (
              <li key={it.id} className="trash-item">
                <div className="trash-item-main">
                  <div className="trash-item-meta">
                    <span className="badge">{t(`trashKind_${it.entity_kind}`) !== `trashKind_${it.entity_kind}` ? t(`trashKind_${it.entity_kind}`) : it.entity_kind}</span>
                    <strong className="trash-item-title">{b(it.title)}</strong>
                  </div>
                  <p className="muted small tnum trash-item-sub">
                    {[subtitle(it), dateFmt.format(new Date(it.deleted_at * 1000)), t("trashDaysLeft", { n: it.days_left })]
                      .filter(Boolean)
                      .join(" · ")}
                  </p>
                </div>
                <div className="trash-item-actions">
                  <button
                    type="button"
                    className="btn sm primary"
                    disabled={disabled}
                    onClick={() => void (it.entity_kind === "trip_item_version" ? previewVersion(it.id)
                      : it.entity_kind === "trip" || it.entity_kind === "trip_attachment_recovery" ? previewTrip(it.id) : restoreItem(it.id))}
                  >
                    <RotateCcw size={13} strokeWidth={1.75} aria-hidden="true" /> {t(
                      it.entity_kind === "trip_item_version" ? "trashVersionPreview"
                        : it.entity_kind === "trip" ? "trashTripPreviewBtn"
                        : it.entity_kind === "trip_attachment_recovery" ? "trashAttachmentRetryBtn" : "trashRestoreBtn",
                    )}
                  </button>
                  <button
                    type="button"
                    className="icon-btn sm"
                    disabled={disabled}
                    onClick={() => setReview({ kind: "one", item: it, version: it.version })}
                    aria-label={t("trashPurgeBtn")}
                    title={t("trashPurgeBtn")}
                  >
                    <Trash2 size={14} strokeWidth={1.65} aria-hidden="true" />
                  </button>
                </div>
              </li>
            ))}
          </ul>
        )}
        {data && items.length > limit && (
          <button type="button" className="btn sm ghost" onClick={() => setLimit(limit + PAGE_SIZE)}>
            {t("trashMore", { n: items.length - limit })}
          </button>
        )}
      </div>

      {review && <Modal title={t(review.kind === "ret" ? "trashShorten" :
        review.kind === "empty" ? "trashEmptyBtn" : "trashOneConfirm")} onClose={cancelReview} closeLabel={t("close")}>
        <div className="trash-review">
          {review.kind === "ret" ? <>
            <p>{t("trashShortenScope", { from: review.from, to: review.to })}</p>
            {review.expiring > 0
              ? <strong>{t("trashShortenImpact", { n: review.expiring })}</strong>
              : <p className="muted small">{t("trashShortenNone")}</p>}
          </> : <>
            {review.kind === "one" ? <div className="trash-review-row">
              <strong>{b(review.item.title)}</strong>
              <span className="muted small">{[scopeName(review.item.cabin), subtitle(review.item),
                dateFmt.format(new Date(review.item.deleted_at * 1000))].filter(Boolean).join(" · ")}</span>
            </div> : <strong>{t("trashScopeConfirm", { scope: scopeName(review.cabin), n: review.count })}</strong>}
            <p className="muted small">{t("trashNoUndo")}</p>
          </>}
          {expiring && <ul className="trash-expiring">
            {expiring.map(row => <li key={row.id}>
              <span className="muted small">{scopeName(row.cabin)}</span> {b(row.title)}
            </li>)}
          </ul>}
          <div className="trash-review-actions">
            <button type="button" className="btn" autoFocus disabled={disabled} onClick={cancelReview}>{t("cancel")}</button>
            <button type="button" className="btn danger" disabled={disabled}
              onClick={() => void apply(review)}>{t(review.kind === "ret" ? "trashShortenApply" : "trashPurgeBtn")}</button>
          </div>
        </div>
      </Modal>}
    </Modal>
  );
}
