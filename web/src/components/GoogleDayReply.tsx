import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { CalendarClock, ChevronDown } from "lucide-react";
import { api, ApiError } from "../api";
import { useApp } from "../ctx";
import { dayAccess, dayErrorKey, watchDayAccess } from "../googleDayAccess";
import { dayPreviewExpiry, rowsFor, type Day, type Query, type Row } from "../googleDay";
import "./google-day-reply.css";

type Preview = { state: "loading" } | { state: "error"; key: string } |
  { state: "ready"; rows: Row[]; revision: string; expires: number; demo: boolean };

export function GoogleDayReply({ query, onCloseDock }: { query: Query; onCloseDock: () => void }) {
  const { t, openRecord, reload, offline } = useApp();
  const [preview, setPreview] = useState<Preview>();
  const control = useRef<AbortController>();
  const root = useRef<HTMLElement>(null);
  const kind = query.details ? "events" : "busy";
  const opened = !!preview;

  // The dock keeps messages mounted while closed. Its parent explicitly unmounts this
  // component when the drawer closes or the viewer, conversation or request changes.
  useLayoutEffect(() => () => control.current?.abort(), []);
  useLayoutEffect(() => {
    if (!opened) return;
    const clear = () => { control.current?.abort(); setPreview(undefined); };
    if (offline) { clear(); return; }
    return watchDayAccess(kind, clear, () => {
      control.current?.abort();
      setPreview({ state: "error", key: "gDayAccess" });
    });
  }, [opened, kind, offline]);

  // Revalidate the permission only, never fetch events again without another click.
  useEffect(() => {
    if (preview?.state !== "ready") return;
    const controller = new AbortController();
    const expire = window.setTimeout(() => setPreview(undefined), preview.expires - Date.now());
    let next: number;
    const check = async () => {
      const timeout = window.setTimeout(() => controller.abort(), 10000);
      try {
        await dayAccess(kind, controller.signal, preview.revision);
        if (!controller.signal.aborted) next = window.setTimeout(check, 10000);
      } catch (error) {
        if (root.current) setPreview(current => current === preview ? { state: "error", key: dayErrorKey(error) } : current);
      } finally {
        window.clearTimeout(timeout);
      }
    };
    next = window.setTimeout(check, 10000);
    return () => { window.clearTimeout(next); window.clearTimeout(expire); controller.abort(); };
  }, [kind, preview]);

  async function show() {
    if (offline || document.hidden) return;
    const controller = new AbortController();
    control.current?.abort();
    control.current = controller;
    setPreview({ state: "loading" });
    const timeout = window.setTimeout(() => {
      if (!controller.signal.aborted) {
        controller.abort();
        setPreview({ state: "error", key: "google_unavailable" });
      }
    }, 20000);
    try {
      const before = await dayAccess(kind, controller.signal);
      const { day, zone, details } = query;
      const started = Date.now();
      const data = await api<Day>("/api/google/day", "POST", { day, zone, details, revision: before.revision, private_preview: true }, undefined, controller.signal);
      const grant = await dayAccess(kind, controller.signal, before.revision);
      if (controller.signal.aborted || document.hidden) return;
      const expires = dayPreviewExpiry(data.checked, started, grant.until);
      if (!(expires > Date.now())) throw new ApiError(409, "google_changed");
      const rows = rowsFor(data, query);
      setPreview({ state: "ready", rows, revision: grant.revision, expires, demo: grant.demo });
      if (!details) void reload();
    } catch (error) {
      if (!controller.signal.aborted) setPreview({ state: "error", key: dayErrorKey(error) });
    } finally {
      window.clearTimeout(timeout);
    }
  }

  useLayoutEffect(() => {
    if (!preview || preview.state === "loading") return;
    root.current?.scrollIntoView({ block: "nearest" });
  }, [preview]);

  function settings() {
    onCloseDock();
    openRecord({ cabin: "agents", kind: "google", section: kind });
  }

  return <section ref={root} className="google-day-reply" data-kind={kind}>
    <button className="google-day-toggle" type="button" disabled={offline} aria-expanded={opened}
      onClick={() => {
        if (opened) { control.current?.abort(); setPreview(undefined); }
        else void show();
      }}>
      <CalendarClock size={17} strokeWidth={1.65} aria-hidden="true" />
      {t(!preview ? query.details ? "gDayEvents" : "gDayBusy"
        : preview.state === "loading" ? "cancel" : preview.state === "error" ? "tripHistoryHide" : "gDayHide")}
      <ChevronDown size={15} strokeWidth={1.65} aria-hidden="true" />
    </button>
    {offline ? <small>{t("searchOffline")}</small> : !query.details && <small>{t("gDayBusyHint")}</small>}
    {preview?.state === "loading" && <small role="status">{t("gLoading")}</small>}
    {preview?.state === "error" && <>
      <span role="alert">{t(preview.key, { scope: t(query.details ? "gEvents" : "gBusy") })}</span>
      <div>
        <button type="button" className="btn sm" onClick={show}>{t("viewRetry")}</button>
        <button type="button" className="btn sm ghost" onClick={settings}>{t("gDaySettings")}</button>
      </div>
    </>}
    {preview?.state === "ready" && <>
      {preview.demo && <small>{t("gDemo")}</small>}
      {preview.rows.length === 0 ? <span role="status">{t(query.details ? "gDetailsNone" : "gClear")}</span>
        : <ul aria-label={t(query.details ? "gEvents" : "gBusy")}>
          {preview.rows.map(({ when, title }, index) => <li key={index}>
            <span className="tnum">{when || t("gDayAllDay")}</span>
            <bdi>{query.details ? title || t("gDayUntitled") : t("gOccupied")}</bdi>
          </li>)}
        </ul>}
    </>}
  </section>;
}
