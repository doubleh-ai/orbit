import { useEffect, useState } from "react";
import { Eye, EyeOff, Printer } from "lucide-react";
import { useApp } from "../ctx";
import { isTemporaryDevice } from "../devicePrivacy";
import { Modal } from "../ui";
import { shiftEntryDate } from "./entryPreparation";

export type PortableRow = { field: string; label: string; reference: string; value: string; private?: boolean };
type Travel = Partial<Record<"arrival" | "flight" | "origin" | "duration", string>>;
type Snapshot = { expiresAt: number; travel: Travel };
const prefix = "orbit.entry.offline.v1.";
const lifetime = 7 * 24 * 60 * 60 * 1000;

function offlineTravel({ arrival, flight, origin, duration }: Travel): Travel {
  return {
    arrival: arrival && shiftEntryDate(arrival, 0) || undefined,
    flight: flight && /^[A-Z0-9]{2}\d{1,4}[A-Z]?$/.test(flight) ? flight : undefined,
    origin: origin && /^[A-Z]{3}$/.test(origin) ? origin : undefined,
    duration: duration && /^[1-9]\d{0,2}$/.test(duration) ? duration : undefined,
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
    return { expiresAt: parsed.expiresAt, travel: offlineTravel(parsed.travel) };
  } catch {
    return null;
  }
}

export function JapanEntryPortable({ tripId, title, rows, travel }: {
  tripId: number; title: string; rows: PortableRow[]; travel: Travel;
}) {
  const { locale, state, t, toast } = useApp();
  const [open, setOpen] = useState<"preview" | "offline" | null>(null);
  const [reveal, setReveal] = useState(false);
  const [snapshot, setSnapshot] = useState<Snapshot | null>(null);
  const key = `${prefix}${state.user.id}.${tripId}`;
  const temporary = isTemporaryDevice();
  const safeTravel = offlineTravel(travel);
  const canSave = Object.values(safeTravel).some(Boolean);
  const currentSnapshot = !temporary && snapshot && snapshot.expiresAt > Date.now() ? snapshot : null;

  useEffect(() => {
    if (temporary) return;
    setSnapshot(readSnapshot(key));
    function refresh(event: StorageEvent) {
      if (event.key === key || event.key === null) setSnapshot(readSnapshot(key));
    }
    window.addEventListener("storage", refresh);
    return () => window.removeEventListener("storage", refresh);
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

  function save() {
    if (isTemporaryDevice() || !canSave) return;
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
    if (isTemporaryDevice()) return;
    try {
      localStorage.removeItem(key);
      setSnapshot(null);
      setOpen(null);
    } catch {
      toast(t("entryOfflineFailed"));
    }
  }

  const offlineLabels: Record<keyof Travel, string> = {
    arrival: "entryArrival", flight: "entryFlight", origin: "entryOrigin", duration: "entryDuration",
  };
  const offline = open === "offline";
  const visibleRows = offline && currentSnapshot ? (Object.keys(offlineLabels) as Array<keyof Travel>)
    .filter((field) => currentSnapshot.travel[field])
    .map((field): PortableRow => ({ field, label: t(offlineLabels[field]), value: currentSnapshot.travel[field] || "", reference: "" })) : rows;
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
        if (!isTemporaryDevice()) setOpen("offline");
      }}>{t("entryOfflineOpen")}</button>}
    </div>
    {open && (!offline || currentSnapshot) && <Modal title={t(offline ? "entryOfflineOpen" : "entryPreviewOpen")} closeLabel={t("entryPreviewClose")} onClose={close}>
      <div className="entry-portable">
        <article className="entry-portable-page">
          <h3>{offline ? t("entryOfflineTitle") : title}</h3>
          {offline && <p className="small">{t("entryOfflineExpiry", { expiry })}</p>}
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
        <div className="entry-portable-controls">
          {hasPrivate && <button type="button" className="btn sm" aria-pressed={reveal} onClick={() => setReveal(!reveal)}>
            {reveal ? <EyeOff size={15} /> : <Eye size={15} />}{t(reveal ? "entryPreviewHide" : "entryPreviewReveal")}
          </button>}
          <button type="button" className="btn sm" onClick={() => window.print()}><Printer size={15} />{t("entryPreviewPrint")}</button>
          {!temporary && (offline
            ? <button type="button" className="btn sm" onClick={remove}>{t("entryOfflineRemove")}</button>
            : <button type="button" className="btn sm" disabled={!canSave} onClick={save}>{t("entryOfflineSave")}</button>)}
        </div>
        <p className="entry-portable-note small muted">{t(temporary ? "entryOfflineTemporary" : "entryOfflineHint")}</p>
        {!offline && currentSnapshot && <p className="entry-portable-note small muted">{t("entryOfflineExpiry", { expiry })}</p>}
      </div>
    </Modal>}
  </>;
}
