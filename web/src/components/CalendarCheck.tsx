import { useLayoutEffect, useRef, useState } from "react";
import { api, ApiError } from "../api";
import { useApp } from "../ctx";
import { busyIntervals, dayPreviewExpiry, type Day } from "../googleDay";
import { dayAccess, dayErrorKey, watchDayAccess } from "../googleDayAccess";
import { GOOGLE_CONNECTIONS_OPEN } from "../googleAvailability";
import "./CalendarCheck.css";

type Props = { day: string; zone?: string; disabled?: boolean; onChecked?: () => void };

// A check only reads availability. The caller must show the new plan before any write.
export function CalendarCheck({ day, zone, ...props }: Props) {
  const { state, t } = useApp();
  if (!GOOGLE_CONNECTIONS_OPEN) return <div className="calendar-check">{t("gCalendarOnHold", { day })}</div>;
  const tz = zone || state.user.home_timezone;
  return <Check key={[state.user.id, day, tz].join("/")} day={day} zone={tz} {...props} />;
}

function Check({ day, zone, disabled, onChecked }: Props) {
  const { t, offline, reload } = useApp();
  const [checking, setChecking] = useState(false);
  const [error, setError] = useState("");
  const active = useRef<AbortController>();
  useLayoutEffect(() => () => { active.current?.abort(); active.current = undefined; }, []);
  useLayoutEffect(() => {
    if (!checking) return;
    const stop = (message = "") => {
      active.current?.abort();
      active.current = undefined;
      setChecking(false);
      setError(message);
    };
    if (offline) { stop(); return; }
    return watchDayAccess("busy", () => stop(), () => stop("gDayAccess"));
  }, [checking, offline]);

  async function check() {
    if (disabled || offline || document.hidden || active.current) return;
    const controller = new AbortController();
    active.current = controller;
    const { signal } = controller;
    setChecking(true);
    setError("");
    const timeout = window.setTimeout(() => controller.abort(), 20000);
    try {
      const { revision } = await dayAccess("busy", signal);
      const started = Date.now();
      const result = await api<Day>("/api/google/day", "POST",
        { day, zone, details: false, revision }, undefined, signal);
      const grant = await dayAccess("busy", signal, revision);
      if (!signal.aborted && active.current === controller && !document.hidden) {
        if (!result.checked || !(dayPreviewExpiry(result.checked, started, grant.until) > Date.now())) {
          throw new ApiError(409, "google_changed");
        }
        busyIntervals(result);
        onChecked?.();
        void reload();
      }
    } catch (cause) {
      if (active.current === controller) setError(dayErrorKey(cause));
    } finally {
      window.clearTimeout(timeout);
      if (active.current === controller) {
        active.current = undefined;
        setChecking(false);
      }
    }
  }

  return <div className="calendar-check" aria-busy={checking}>
    <span>{t("checkCalendarDay", { day })}</span>
    <button className="btn sm" type="button" disabled={disabled || offline || checking} onClick={() => void check()}>
      {t(checking ? "loading" : error ? "viewRetry" : "checkCalendarNow")}
    </button>
    {error && <span role="alert">{t(error, { scope: t("gBusy") })}</span>}
  </div>;
}
