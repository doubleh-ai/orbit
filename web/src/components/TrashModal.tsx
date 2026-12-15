import { useCallback, useEffect, useRef, useState } from "react";
import { RotateCcw, Search, Trash2 } from "lucide-react";
import { api, ApiError } from "../api";
import { useApp } from "../ctx";
import { currentOfflineEpoch } from "../offlineVault";
import type { Cabin, TrashListResponse } from "../types";
import { Empty, Modal, Select } from "../ui";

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

function versionFields(value: TripVersionFields, locale: string) {
  const day = value.date ? String(value.date) : String(value.day_index || "");
  const nights = value.end_day ? Math.max(0, Number(value.end_day) - Number(value.day_index)) : 0;
  let travelers = "";
  try {
    const parsed = JSON.parse(String(value.travelers_json || "[]"));
    if (Array.isArray(parsed)) travelers = parsed.filter((name) => typeof name === "string").join(", ");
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

export function TrashModal({
  open,
  initialCabin = "all",
  onClose,
}: {
  open: boolean;
  initialCabin?: Cabin | "all";
  onClose: () => void;
}) {
  const { t, b, locale, reload, toast } = useApp();
  const [filterCabin, setFilterCabin] = useState<Cabin | "all">(initialCabin);
  const [query, setQuery] = useState("");
  const [data, setData] = useState<TrashListResponse | null>(null);
  const [loading, setLoading] = useState(false);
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

  useEffect(() => {
    if (open) setFilterCabin(initialCabin);
    else {
      previewRequest.current++;
      setPreview(null);
      setTripPreview(null);
      setUndoId(null);
    }
  }, [open, initialCabin]);

  const fetchTrash = useCallback(async (cab: Cabin | "all") => {
    const epoch = currentOfflineEpoch();
    setLoading(true);
    try {
      const qs = cab !== "all" ? `?cabin=${encodeURIComponent(cab)}` : "";
      const res = await api<TrashListResponse>(`/api/trash${qs}`);
      if (epoch === currentOfflineEpoch()) setData(res);
    } catch {
      toast(t("actionFailed"));
    } finally {
      setLoading(false);
    }
  }, [t, toast]);

  useEffect(() => {
    if (!open) return;
    void fetchTrash(filterCabin);
  }, [open, filterCabin, fetchTrash]);

  if (!open) return null;

  const kw = query.trim().toLocaleLowerCase(locale);
  const items = (data?.items ?? []).filter((it) => (
    !kw || [it.title.zh, it.title.en, it.subtitle.zh, it.subtitle.en, it.entity_kind]
      .some((v) => v.toLocaleLowerCase(locale).includes(kw))
  ));

  const retentionDays = data?.retention_days ?? 30;
  const currentFields = preview ? versionFields(preview.data.current, locale) : [];
  const historicalFields = preview ? versionFields(preview.data.historical, locale) : [];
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
    setBusyId(id);
    try {
      const result = await api<{ undo_id?: number; remaining_attachments?: number }>(`/api/trash/${id}/restore`, "POST",
        baseVersion ? { base_version: baseVersion, ...(trip && { allow_partial: trip.unavailable_attachments.length > 0 }) } : undefined);
      setPreview(null);
      setTripPreview(null);
      setUndoId(result.undo_id ?? null);
      if (!result.undo_id) toast(result.remaining_attachments
        ? t("trashTripPartiallyRestored", { n: result.remaining_attachments })
        : t("trashRestored"));
      await reload();
      await fetchTrash(filterCabin);
    } catch (error) {
      if (baseVersion) setPreview(null);
      if (trip) {
        setTripPreview(null);
        if (error instanceof ApiError && error.status === 404) {
          toast(t("trashTripPreviewUnavailable"));
          await fetchTrash(filterCabin);
        } else {
          toast(t(error instanceof ApiError && error.message === "trip_restore_preview_required"
            ? "trashTripPreviewChanged" : "trashRestoreFailed"));
        }
      } else toast(t(baseVersion && error instanceof ApiError
        ? error.status === 409 ? "trashVersionConflict" : "trashVersionUnavailable"
        : "trashRestoreFailed"));
    } finally {
      setBusyId(null);
    }
  }

  async function purgeOne(id: number) {
    setBusyId(id);
    try {
      await api(`/api/trash/${id}`, "DELETE");
      toast(t("trashPurged"));
      await reload();
      await fetchTrash(filterCabin);
    } catch {
      toast(t("actionFailed"));
    } finally {
      setBusyId(null);
    }
  }

  async function emptyCurrent() {
    setBusyId("empty");
    try {
      const qs = filterCabin !== "all" ? `?cabin=${encodeURIComponent(filterCabin)}` : "";
      await api(`/api/trash${qs}`, "DELETE");
      toast(t("trashEmptied"));
      await reload();
      await fetchTrash(filterCabin);
    } catch {
      toast(t("actionFailed"));
    } finally {
      setBusyId(null);
    }
  }

  async function changeRetention(val: string) {
    const days = Number(val);
    if (![7, 14, 30, 90].includes(days)) return;
    setBusyId("ret");
    try {
      await api("/api/trash/settings", "PATCH", { retention_days: days });
      toast(t("trashRetentionSaved", { n: days }));
      await reload();
      await fetchTrash(filterCabin);
    } catch {
      toast(t("actionFailed"));
    } finally {
      setBusyId(null);
    }
  }

  return (
    <Modal title={t("trashTitle")} closeLabel={t("close")} onClose={onClose}>
      <div className="trash-modal-body">
        <div className="trash-modal-top">
          <p className="muted small grow">{t("trashHint")}</p>
          <div className="trash-ret-select">
            <Select
              ariaLabel={t("trashRetentionLabel")}
              value={String(retentionDays)}
              onChange={(v) => void changeRetention(v)}
              options={[
                { value: "7", label: t("trashRetDays", { n: 7 }) },
                { value: "14", label: t("trashRetDays", { n: 14 }) },
                { value: "30", label: t("trashRetDays", { n: 30 }) },
                { value: "90", label: t("trashRetDays", { n: 90 }) },
              ]}
            />
          </div>
        </div>

        <div className="chips trash-cabin-tabs" role="tablist" aria-label={t("trashTitle")}>
          {CABIN_TABS.map((tab) => {
            const cnt = tab.id === "all" ? (data?.total ?? 0) : (data?.by_cabin?.[tab.id] ?? 0);
            return (
              <button
                key={tab.id}
                type="button"
                role="tab"
                aria-selected={filterCabin === tab.id}
                className="chip pick"
                data-on={filterCabin === tab.id}
                onClick={() => setFilterCabin(tab.id)}
              >
                <span>{t(tab.key)}</span>
                {cnt > 0 && <em className="tnum">{cnt}</em>}
              </button>
            );
          })}
        </div>

        <div className="row-gap wrap">
          <label className="work-search grow">
            <Search size={14} strokeWidth={1.65} aria-hidden="true" />
            <input
              type="search"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder={t("trashSearchPh")}
              aria-label={t("trashSearchPh")}
            />
          </label>
          {items.length > 0 && (
            <button
              type="button"
              className="btn sm ghost"
              disabled={busyId !== null}
              onClick={() => void emptyCurrent()}
            >
              <Trash2 size={13} strokeWidth={1.65} aria-hidden="true" /> {t("trashEmptyBtn")}
            </button>
          )}
        </div>

        {undoId !== null && <div className="row-gap wrap">
          <span role="status" className="muted small">{t("trashVersionRestored")}</span>
          <button type="button" className="btn sm" disabled={busyId !== null} onClick={() => void previewVersion(undoId)}>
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
          <button type="button" className="btn sm primary" disabled={busyId !== null}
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
            <button type="button" className="btn sm ghost" disabled={busyId !== null}
              onClick={() => void previewTrip(tripPreview.id)}>{t("trashTripRecheck")}</button>
            {(tripPreview.data.kind === "trip" || tripPreview.data.available_attachments > 0) &&
              <button type="button" className="btn sm primary" disabled={busyId !== null}
                onClick={() => void restoreItem(tripPreview.id, tripPreview.data.base_version, tripPreview.data)}>
                {t(tripPreview.data.unavailable_attachments.length ? "trashTripRestoreAvailable" : "trashRestoreBtn")}
              </button>}
          </div>
        </section>}

        {loading && !data ? (
          <p className="muted small" role="status">{t("loading")}</p>
        ) : items.length === 0 ? (
          <Empty>{t("trashEmpty")}</Empty>
        ) : (
          <ul className="trash-list">
            {items.map((it) => (
              <li key={it.id} className="trash-item">
                <div className="trash-item-main">
                  <div className="trash-item-meta">
                    <span className="badge">{t(`trashKind_${it.entity_kind}`) !== `trashKind_${it.entity_kind}` ? t(`trashKind_${it.entity_kind}`) : it.entity_kind}</span>
                    <strong className="trash-item-title">{b(it.title)}</strong>
                  </div>
                  <p className="muted small tnum trash-item-sub">
                    {[b(it.subtitle), dateFmt.format(new Date(it.deleted_at * 1000)), t("trashDaysLeft", { n: it.days_left })]
                      .filter(Boolean)
                      .join(" · ")}
                  </p>
                </div>
                <div className="trash-item-actions">
                  <button
                    type="button"
                    className="btn sm primary"
                    disabled={busyId !== null}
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
                    disabled={busyId !== null}
                    onClick={() => void purgeOne(it.id)}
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
      </div>
    </Modal>
  );
}
