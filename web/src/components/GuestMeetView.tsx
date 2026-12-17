import { useLayoutEffect, useState } from "react";
import { api, ApiError } from "../api";
import { useGuestRefresh } from "../useGuestRefresh";
import type { Bi, Locale, Theme } from "../types";
import { Select } from "../ui";
import { CheckIcon, GlobeIcon, MoonIcon, OrbitMark, SunIcon } from "./Icons";

interface MeetSlot {
  host_start: string;
  guest_start: string;
  guest_end: string;
  day_delta: number;
  golden: boolean;
}
interface MeetData {
  host_city: string;
  guest_tz: string;
  guest_city: string;
  title: Bi;
  target_date: string;
  duration_min: number;
  slots: MeetSlot[];
  catalog: { tz: string; city: string; offset: string }[];
}

export function GuestMeetView({
  token,
  t,
  locale,
  theme,
  toggleLang,
  toggleTheme,
}: {
  token: string;
  t: (k: string, vars?: Record<string, string | number>) => string;
  locale: Locale;
  theme: Theme;
  toggleLang: () => void;
  toggleTheme: () => void;
}) {
  const [data, setData] = useState<MeetData | null>(null);
  const [guestTz, setGuestTz] = useState<string>("");
  const [picked, setPicked] = useState<string>();
  const [name, setName] = useState("");
  const [note, setNote] = useState("");
  const [done, setDone] = useState(false);
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);

  const { attempt, retry } = useGuestRefresh();
  useLayoutEffect(() => {
    setData(null);
    setErr("");
  }, [token, attempt]);

  useLayoutEffect(() => {
    let active = true;
    const qs = guestTz ? `?guest_tz=${encodeURIComponent(guestTz)}` : "";
    api<MeetData>(`/api/public/meet/${encodeURIComponent(token)}${qs}`)
      .then((res) => {
        if (!active) return;
        setData(res);
        setErr("");
        // A previously selected slot may have been taken while this tab was away.
        setPicked(selected => selected === undefined ? res.slots[0]?.host_start
          : res.slots.some(slot => slot.host_start === selected) ? selected : "");
      })
      .catch(err => {
        if (!active) return;
        setData(null);
        setErr(err instanceof ApiError && [403, 404, 410].includes(err.status) ? "portalUnavailable" : "actionFailed");
      });
    return () => { active = false; };
  }, [token, guestTz, attempt]);

  const loadingSlots = !!data && !!guestTz && data.guest_tz !== guestTz;

  async function submit() {
    if (!data || loadingSlots || !picked || !name.trim()) return;
    setBusy(true);
    setErr("");
    try {
      await api(`/api/public/meet/${encodeURIComponent(token)}/book`, "POST", {
        guest_name: name.trim(),
        slot_start: picked,
        guest_tz: guestTz || data.guest_tz,
        note: note.trim(),
      });
      setDone(true);
    } catch (err) {
      setErr("actionFailed");
      if (err instanceof ApiError && [403, 404, 409, 410].includes(err.status)) retry();
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="login">
      <div className="login-tools">
        <button type="button" className="top-pill" onClick={toggleLang}>{locale === "zh" ? "中 / EN" : "EN / 中"}</button>
        <button type="button" className="icon-btn" onClick={toggleTheme} aria-label={t("theme")}>{theme === "dark" ? <SunIcon size={16} /> : <MoonIcon size={16} />}</button>
      </div>
      <main className="card pad meet-card stack">
        <div className="login-brand">
          <span className="brand-mark"><OrbitMark size={26} /></span>
          <div>
            <h1>{data?.title[locale] || data?.title[locale === "zh" ? "en" : "zh"] || t("guestMeetTitle")}</h1>
            {data && <p className="muted small">{data.target_date} · {t("guestMeetDuration", { min: data.duration_min })}</p>}
          </div>
        </div>
        {data && !done && <p className="muted small">{t("guestMeetSubtitle")}</p>}
        {err && <div className="notice warn" role="status">{t(err)} {!data && <button type="button" className="btn sm" onClick={retry}>{t("entryRefresh")}</button>}</div>}
        {!data && !err && <p role="status">{t("loading")}</p>}
        {done && data ? (
          <div className="stack">
            <div className="notice"><CheckIcon size={16} /> {t("guestDone")}</div>
            <a className="btn wide" href="/">{t("backToOrbit")}</a>
          </div>
        ) : data && (
          <div className="stack">
            <div className="field">
              <span><GlobeIcon size={13} /> {t("guestYourTz")}</span>
              <Select
                ariaLabel={t("guestYourTz")}
                value={guestTz || data.guest_tz}
                onChange={setGuestTz}
                options={data.catalog.map((c) => ({ value: c.tz, label: `${c.city} · ${c.tz} · ${c.offset}` }))}
              />
            </div>
            <div className="field">
              <span>{t("guestPickSlot")}</span>
              {data.slots.length === 0 && <p className="muted small">{t("guestNoSlots")}</p>}
              {data.slots.length > 0 && picked === "" && <p role="status" className="muted small">{t("todaySlotConflict")}</p>}
              <div className="meet-slots" aria-busy={loadingSlots}>
                {data.slots.map((s) => (
                  <button
                    key={s.host_start}
                    type="button"
                    className="meet-slot"
                    data-on={picked === s.host_start}
                    disabled={loadingSlots}
                    onClick={() => setPicked(s.host_start)}
                  >
                    <strong className="tnum">{s.guest_start}–{s.guest_end} {data.guest_city}</strong>
                    {s.day_delta !== 0 && <small className="tnum">{t("guestSlotDayOffset", { days: s.day_delta > 0 ? `+${s.day_delta}` : s.day_delta })}</small>}
                    <small className="tnum muted">{s.host_start} {data.host_city}{s.golden ? ` · ${t("guestGolden")}` : ""}</small>
                  </button>
                ))}
              </div>
            </div>
            <input value={name} onChange={(e) => setName(e.target.value)} placeholder={t("guestNamePh")} maxLength={40} />
            <input value={note} onChange={(e) => setNote(e.target.value)} placeholder={t("guestNotePh")} maxLength={160} />
            <button type="button" className="btn primary wide" disabled={busy || loadingSlots || !name.trim() || !picked} onClick={() => void submit()}>
              {t("guestConfirm")}
            </button>
          </div>
        )}
      </main>
    </div>
  );
}
