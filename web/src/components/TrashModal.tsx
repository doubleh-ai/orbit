import { useCallback, useEffect, useState } from "react";
import { RotateCcw, Search, Trash2 } from "lucide-react";
import { api } from "../api";
import { useApp } from "../ctx";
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

  useEffect(() => {
    if (open) setFilterCabin(initialCabin);
  }, [open, initialCabin]);

  const fetchTrash = useCallback(async (cab: Cabin | "all") => {
    setLoading(true);
    try {
      const qs = cab !== "all" ? `?cabin=${encodeURIComponent(cab)}` : "";
      const res = await api<TrashListResponse>(`/api/trash${qs}`);
      setData(res);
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
  const dateFmt = new Intl.DateTimeFormat(locale === "zh" ? "zh-CN" : "en-US", {
    month: "short", day: "numeric", hour: "2-digit", minute: "2-digit",
  });

  async function restoreItem(id: number) {
    setBusyId(id);
    try {
      await api(`/api/trash/${id}/restore`, "POST");
      toast(t("trashRestored"));
      await reload();
      await fetchTrash(filterCabin);
    } catch {
      toast(t("trashRestoreFailed"));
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
                    onClick={() => void restoreItem(it.id)}
                  >
                    <RotateCcw size={13} strokeWidth={1.75} aria-hidden="true" /> {t("trashRestoreBtn")}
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
