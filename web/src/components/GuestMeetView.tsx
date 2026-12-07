import { useEffect, useState } from "react";
import { api } from "../api";
import type { Bi, Locale, Theme } from "../types";
import { Select } from "../ui";
import { CheckIcon, GlobeIcon, MoonIcon, OrbitMark, SunIcon } from "./Icons";

interface MeetSlot {
  host_start: string;
  host_end: string;
  guest_start: string;
  guest_end: string;
  day_delta: number;
  golden: boolean;
}
interface MeetData {
  token: string;
  host_name: string;
  host_tz: string;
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
  const [picked, setPicked] = useState<string>("");
  const [name, setName] = useState("");
  const [note, setNote] = useState("");
  const [done, setDone] = useState(false);
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    const qs = guestTz ? `?guest_tz=${encodeURIComponent(guestTz)}` : "";
    api<MeetData>(`/api/public/meet/${encodeURIComponent(token)}${qs}`)
      .then((res) => {
        setData(res);
        if (!guestTz) setGuestTz(res.guest_tz);
        if (res.slots.length > 0 && !res.slots.some((s) => s.host_start === picked)) {
          setPicked(res.slots[0].host_start);
        }
      })
      .catch(() => setErr(t("actionFailed")));
  }, [token, guestTz]);

  async function submit() {
    if (!data || !picked || !name.trim()) return;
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
    } catch {
      setErr(t("actionFailed"));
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
            <h1>{data ? data.title[locale] : "Orbit Meet"}</h1>
            <p className="muted small">{data ? `${data.host_name} · ${data.target_date} · ${data.duration_min}m` : t("guestMeetSubtitle")}</p>
          </div>
        </div>
        <p className="muted small">{t("guestMeetSubtitle")}</p>
        {err && <div className="notice warn">{err}</div>}
        {done && data ? (
          <div className="stack">
            <div className="notice"><CheckIcon size={16} /> {t("guestDone", { host: data.host_name })}</div>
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
              <div className="meet-slots">
                {data.slots.map((s) => (
                  <button
                    key={s.host_start}
                    type="button"
                    className="meet-slot"
                    data-on={picked === s.host_start}
                    onClick={() => setPicked(s.host_start)}
                  >
                    <strong className="tnum">{s.guest_start}–{s.guest_end} {data.guest_city}</strong>
                    <small className="tnum muted">{s.host_start} {data.host_city}{s.golden ? ` · ${t("guestGolden")}` : ""}</small>
                  </button>
                ))}
              </div>
            </div>
            <input value={name} onChange={(e) => setName(e.target.value)} placeholder={t("guestNamePh")} maxLength={40} />
            <input value={note} onChange={(e) => setNote(e.target.value)} placeholder={t("guestNotePh")} maxLength={160} />
            <button type="button" className="btn primary wide" disabled={busy || !name.trim() || !picked} onClick={() => void submit()}>
              {t("guestConfirm")}
            </button>
          </div>
        )}
      </main>
    </div>
  );
}
