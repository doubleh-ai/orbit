import { useEffect, useState } from "react";
import { Eye, EyeOff, Printer } from "lucide-react";
import { useApp } from "../ctx";
import { isTemporaryDevice } from "../devicePrivacy";
import { Modal } from "../ui";
import { shiftEntryDate } from "./entryPreparation";

export type PortableRow = { field: string; label: string; reference: string; value: string; private?: boolean };
type Travel = Partial<Record<"arrival" | "flight" | "origin" | "duration", string>>;
type Snapshot = { expiresAt: number; travel: Travel };
const offlineLabels = {
  arrival: "entryArrival", flight: "entryFlight", origin: "entryOrigin", duration: "entryDuration",
} as const;
const fields = Object.keys(offlineLabels) as Array<keyof Travel>;
const prefix = "orbit.entry.offline.v1.";
const lifetime = 7 * 24 * 60 * 60 * 1000;

function offlineTravel({ arrival, flight, origin, duration }: Travel): Travel {
  return {
    arrival: arrival && shiftEntryDate(arrival, 0) || undefined,
    flight: typeof flight === "string" && /^(?:[A-Z][A-Z0-9]|[0-9][A-Z])\d{1,4}[A-Z]?$/.test(flight) ? flight : undefined,
    origin: typeof origin === "string" && /^[A-Z]{3}$/.test(origin) ? origin : undefined,
    duration: typeof duration === "string" && /^[1-9]\d{0,2}$/.test(duration) ? duration : undefined,
  };
}

function readSnapshot(key: string): Snapshot | null {
  if (isTemporaryDevice()) return null;
  try {
    const raw = localStorage.getItem(key);
    if (!raw) return null;
    const parsed: Snapshot = JSON.parse(raw);
    if (!Number.isFinite(parsed.expiresAt) || parsed.expiresAt <= Date.now() || !parsed.travel) {
      localStorage.removeItem(key);
      return null;
    }
    const travel = offlineTravel(parsed.travel);
    return fields.some((field) => travel[field]) ? { expiresAt: parsed.expiresAt, travel } : null;
  } catch {
    return null;
  }
}

export function JapanEntryPortable({ tripId, travelerKey, title, rows, travel }: {
  tripId: number; travelerKey: string; title: string; rows: PortableRow[]; travel: Travel;
}) {
  const { locale, state, t, toast, offline: disconnected } = useApp();
  const [open, setOpen] = useState<"preview" | "offline" | null>(null);
  const [reveal, setReveal] = useState(false);
  const [snapshot, setSnapshot] = useState<Snapshot | null>(null);
  // An older trip-wide copy has no reliable traveler. Never attribute it
  // to the currently selected person.
  const key = `${prefix}${state.user.id}.${tripId}.${encodeURIComponent(travelerKey)}`;
  const temporary = isTemporaryDevice();
  const safeTravel = offlineTravel(travel);
  const currentSnapshot = !temporary && snapshot && snapshot.expiresAt > Date.now() ? snapshot : null;
  const changes = currentSnapshot ? fields.filter((field) => currentSnapshot.travel[field] !== safeTravel[field]) : [];
  const differs = changes.length > 0;
  const missing = changes.some((field) => !safeTravel[field]);
  const canSave = !temporary && Object.values(safeTravel).some(Boolean) && !missing
    && !(currentSnapshot && disconnected);
  const warning = t("entryCopyDiff", { n: changes.length });

  useEffect(() => {
    function refresh() {
      const stored = readSnapshot(key);
      setSnapshot(stored);
      if (!stored) setOpen((active) => active === "offline" ? null : active);
    }
    function storage(event: StorageEvent) {
      if (event.key === key || event.key === "orbit.device.no-cache" || event.key === null) refresh();
    }
    refresh();
    window.addEventListener("storage", storage);
    window.addEventListener("pageshow", refresh);
    document.addEventListener("visibilitychange", refresh);
    return () => {
      window.removeEventListener("storage", storage);
      window.removeEventListener("pageshow", refresh);
      document.removeEventListener("visibilitychange", refresh);
    };
  }, [key, temporary]);
  useEffect(() => {
    if (temporary || !snapshot) return;
    const timeout = window.setTimeout(() => {
      const stored = readSnapshot(key);
      setSnapshot(stored);
      if (!stored) setOpen((active) => active === "offline" ? null : active);
    }, Math.max(0, snapshot.expiresAt - Date.now()));
    return () => window.clearTimeout(timeout);
  }, [key, snapshot, temporary]);

  // The storage event can arrive after the click. Re-read before replacing or
  // deleting a copy reviewed in this tab so other tabs' edits aren't lost.
  function stillCurrent() {
    if (isTemporaryDevice()) return false;
    const stored = readSnapshot(key);
    if (stored?.expiresAt === currentSnapshot?.expiresAt &&
      fields.every((field) => stored?.travel[field] === currentSnapshot?.travel[field])) return true;
    setSnapshot(stored);
    if (!stored) close();
    toast(t("entryCopyRefresh"));
    return false;
  }

  function save() {
    if (!canSave || !stillCurrent()) return;
    const next = { expiresAt: Date.now() + lifetime, travel: safeTravel };
    try {
      localStorage.setItem(key, JSON.stringify(next));
      setSnapshot(next);
      toast(t("entryOfflineSaved"));
    } catch {
      toast(t("entryOfflineFailed"));
    }
  }

  function remove() {
    if (!stillCurrent()) return;
    try {
      localStorage.removeItem(key);
      setSnapshot(null);
      setOpen(null);
    } catch {
      toast(t("entryOfflineFailed"));
    }
  }

  const offline = open === "offline";
  const visibleRows = offline && currentSnapshot ? fields
    .filter((field) => currentSnapshot.travel[field] && !changes.includes(field))
    .map((field): PortableRow => ({ field, label: t(offlineLabels[field]), value: currentSnapshot.travel[field] || "", reference: "" })) : rows;
  const comparison = differs && currentSnapshot && <section className="entry-copy-diff" data-entry-diff="">
    <strong role="status">{warning}</strong>
    {changes.map((field) => <div className="entry-copy-change" data-offline-diff={field} key={field}>
      <span className="small">{t(offlineLabels[field])}</span>
      <dl>
        <div data-portable-field={offline ? field : undefined}>
          <dt>{t("entryCopySavedValue")}</dt><dd>{currentSnapshot.travel[field] || t("entryUnconfirmed")}</dd>
        </div>
        <div>
          <dt>{t("entryCopyCurrentValue")}</dt><dd>{safeTravel[field] || t("entryUnconfirmed")}</dd>
        </div>
      </dl>
    </div>)}
    <p className="small">{t(missing ? "entryCopyIncomplete" : disconnected ? "entryCopyReconnect" : "entryCopyReplace")}</p>
  </section>;
  const expiry = currentSnapshot ? new Intl.DateTimeFormat(locale === "zh" ? "zh-CN" : "en-GB", {
    dateStyle: "medium", timeStyle: "short", timeZone: "Asia/Tokyo",
  }).format(currentSnapshot.expiresAt) : "";
  const hasPrivate = visibleRows.some((row) => row.private && row.value);
  function close() {
    setReveal(false);
    setOpen(null);
  }

  return <>
    <div className="entry-portable-actions">
      <button type="button" className="btn sm" onClick={() => setOpen("preview")}><Printer size={15} />{t("entryPreviewOpen")}</button>
      {currentSnapshot && <button type="button" className="btn sm" onClick={() => {
        if (stillCurrent()) setOpen("offline");
      }}>{t("entryOfflineOpen")}</button>}
      {differs && !open && <span className="entry-copy-flag small" role="status" data-entry-diff="">{warning}</span>}
    </div>
    {open && (!offline || currentSnapshot) && <Modal title={t(offline ? "entryOfflineOpen" : "entryPreviewOpen")} closeLabel={t("entryPreviewClose")} onClose={close}>
      <div className="entry-portable">
        <article className="entry-portable-page">
          <h3>{offline ? t("entryOfflineTitle") : title}</h3>
          {offline && <p className="small">{t("entryOfflineExpiry", { expiry })}</p>}
          {offline && comparison}
          <dl>
            {visibleRows.map((row) => <div key={row.field} className="entry-portable-row" data-portable-field={row.field}>
              <dt>{row.label}{row.reference && row.reference !== row.label && <small>{row.reference}</small>}</dt>
              <dd>
                {row.private && row.value
                  ? <><span className="entry-portable-masked">{t("entryPreviewMasked")}</span>{reveal && <span className="entry-portable-private">{row.value}</span>}</>
                  : row.value || t("entryUnconfirmed")}
              </dd>
            </div>)}
          </dl>
          <p className="small">{t("entryDeclaration")}</p>
        </article>
        {!offline && comparison}
        <div className="entry-portable-controls">
          {hasPrivate && <button type="button" className="btn sm" aria-pressed={reveal} onClick={() => setReveal(!reveal)}>
            {reveal ? <EyeOff size={15} /> : <Eye size={15} />}{t(reveal ? "entryPreviewHide" : "entryPreviewReveal")}
          </button>}
          <button type="button" className="btn sm" disabled={offline && differs} onClick={() => window.print()}><Printer size={15} />{t("entryPreviewPrint")}</button>
          {!temporary && (!offline || differs) && <button type="button" className={differs ? "btn sm primary" : "btn sm"}
            disabled={!canSave} onClick={save}>{t(differs ? "entryCopyUpdate" : "entryOfflineSave")}</button>}
          {offline && <button type="button" className="btn sm ghost" onClick={remove}>{t("entryOfflineRemove")}</button>}
        </div>
        <p className="entry-portable-note small muted">{t(temporary ? "entryOfflineTemporary" : "entryOfflineHint")}</p>
        {!offline && currentSnapshot && <p className="entry-portable-note small muted">{t("entryOfflineExpiry", { expiry })}</p>}
      </div>
    </Modal>}
  </>;
}
