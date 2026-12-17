import { useEffect, useId, useRef, useState } from "react";
import { ChevronDown, ChevronRight, History } from "lucide-react";
import { api } from "../api";
import { useApp } from "../ctx";
import { isTemporaryDevice } from "../devicePrivacy";
import type { Bi } from "../types";
import "../styles/recent-bookings.css";

type Props = {
  tripId: number;
  onOpen: (itemId?: number, documentId?: string) => void;
};

type Receipt = {
  project_id: number;
  title: Bi;
  label?: Bi;
  ids: number[];
  document_id?: string;
  saved_at: number;
};

export function RecentBookingImports(props: Props) {
  const { state } = useApp();
  if (isTemporaryDevice()) return null;
  return <ImportHistory key={state.user.id + "/" + props.tripId} {...props} />;
}

function ImportHistory({ tripId, onOpen }: Props) {
  const { t, b, locale, reload } = useApp();
  const panelId = useId();
  const toggle = useRef<HTMLButtonElement>(null);
  const [result, setResult] = useState<"closed" | "loading" | "error" | Receipt[]>("closed");
  const expanded = result !== "closed";

  useEffect(() => {
    if (result !== "loading") return;
    const controller = new AbortController();
    let current = true;
    const timeout = window.setTimeout(() => controller.abort(), 12_000);
    void api<{ imports: Receipt[] }>(`/api/trips/${tripId}/ingest/recent`, "GET", undefined, undefined, controller.signal)
      .then(async ({ imports }) => {
        // History may be newer than this device's itinerary, especially if a
        // background tab was suspended while another device saved a booking.
        if (current && imports.length) await reload();
        if (current) setResult(imports.every(row => row.project_id === tripId) ? imports : "error");
      })
      .catch(() => { if (current) setResult("error"); });
    return () => {
      current = false;
      window.clearTimeout(timeout);
      controller.abort();
    };
  }, [result, tripId, reload]);

  const localTime = new Intl.DateTimeFormat(locale === "zh" ? "zh-CN" : "en-GB", {
    month: "short", day: "numeric", hour: "2-digit", minute: "2-digit", hourCycle: "h23",
  });
  return <div className="recent-bookings">
    <button type="button" ref={toggle} className="recent-bookings-toggle" aria-expanded={expanded} aria-controls={panelId}
      onClick={() => setResult(expanded ? "closed" : "loading")}>
      <History aria-hidden="true" size={16} strokeWidth={1.65} />
      <span>{t("tripRecentImports")}</span>
      <ChevronDown aria-hidden="true" size={16} strokeWidth={1.65} />
    </button>
    <div id={panelId} hidden={!expanded}>
      {result === "error" ? <div role="alert" className="row-gap wrap small">
        <span className="grow">{t("tripRecentError")}</span>
        <button type="button" className="btn sm" onClick={() => {
          toggle.current?.focus();
          setResult("loading");
        }}>{t("tripRetry")}</button>
      </div> : expanded && <p role="status" className="muted small">
        {t(result === "loading" ? "loading" : result.length ? "tripRecentScope" : "tripRecentEmpty")}
      </p>}
      {Array.isArray(result) && result.map((row, index) => {
        const count = row.ids.length;
        const savedAt = new Date(row.saved_at * 1000);
        return <button key={index} type="button" className="recent-bookings-row"
          onClick={() => count ? onOpen(row.ids[0]) : onOpen(undefined, row.document_id)}>
          <span>
            <strong>{b(row.label ?? row.title)}</strong>
            <small className="tnum">
              <time dateTime={savedAt.toISOString()}>{localTime.format(savedAt)}</time>
              <span>{!count ? t("tripRecentFile") : count === 1 ? t("tripRecentOne") : t("tripRecentMany", { n: count })}</span>
              {!!count && row.document_id && <span>{t("tripRecentAttached")}</span>}
            </small>
          </span>
          <ChevronRight aria-hidden="true" size={16} strokeWidth={1.65} />
        </button>;
      })}
    </div>
  </div>;
}
