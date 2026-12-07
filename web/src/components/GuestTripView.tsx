import { useEffect, useState } from "react";
import { BedDouble, CalendarDays, Copy, MapPin, Moon, Orbit, Plane, Printer, Route, Sun } from "lucide-react";
import { api } from "../api";
import { longDate } from "../time";
import type { Bi, Locale, Theme } from "../types";
import { Empty } from "../ui";
import "../styles/trip-pass.css";

interface PassItem {
  title: Bi;
  kind: "transit" | "stay" | "activity";
  date: string;
  time: string;
  location: Bi;
  notes: Bi;
}

interface TripPass {
  trip: { title: Bi; destination: Bi; start_date: string; end_date: string; status: string; summary: Bi };
  items: PassItem[];
}

const ITEM_KIND = {
  transit: { Icon: Plane, label: "kindTransit" },
  stay: { Icon: BedDouble, label: "kindStay" },
  activity: { Icon: MapPin, label: "tripPassActivity" },
};

export async function copyTripPassLink(url: string): Promise<boolean> {
  try {
    if (navigator.clipboard) {
      await navigator.clipboard.writeText(url);
      return true;
    }
  } catch {
    // Fall through to selection-based copying on hosts without Clipboard API permission.
  }
  const previousFocus = document.activeElement;
  const text = document.createElement("textarea");
  text.value = url;
  text.readOnly = true;
  text.className = "trip-copy-buffer";
  document.body.append(text);
  try {
    text.select();
    return document.execCommand("copy");
  } catch {
    return false;
  } finally {
    text.remove();
    if (previousFocus instanceof HTMLElement) previousFocus.focus();
  }
}

export function GuestTripView({ token, t, locale, theme, toggleLang, toggleTheme }: {
  token: string;
  t: (key: string) => string;
  locale: Locale;
  theme: Theme;
  toggleLang: () => void;
  toggleTheme: () => void;
}) {
  const [pass, setPass] = useState<TripPass | null>(null);
  const [unavailable, setUnavailable] = useState(false);
  const [copyFeedback, setCopyFeedback] = useState<"tripPassCopied" | "actionFailed" | "">("");

  useEffect(() => {
    if (!token) return;
    let active = true;
    api<TripPass>(`/api/public/trip/${encodeURIComponent(token)}`)
      .then((data) => { if (active) setPass(data); })
      .catch(() => { if (active) setUnavailable(true); });
    return () => { active = false; };
  }, [token]);

  const bi = (value: Bi) => value[locale] || value[locale === "zh" ? "en" : "zh"];
  const trip = pass?.trip;
  const formatter = new Intl.DateTimeFormat(locale === "zh" ? "zh-CN" : "en-US", { timeZone: "UTC", dateStyle: "medium" });
  const dateRange = trip && [...new Set([trip.start_date, trip.end_date])]
    .map((day) => new Date(`${day}T00:00:00Z`))
    .filter((day) => Number.isFinite(day.getTime()))
    .map((day) => formatter.format(day))
    .join(" – ");
  const days = new Map<string, PassItem[]>();
  for (const item of pass?.items ?? []) {
    const day = days.get(item.date);
    if (day) day.push(item);
    else days.set(item.date, [item]);
  }

  return (
    <div className="guest-trip-screen">
      <header className="guest-trip-header">
        <a href="/" className="guest-trip-brand" aria-label={t("backToOrbit")}><Orbit size={22} strokeWidth={1.65} /> Orbit</a>
        <div className="row-gap wrap guest-trip-controls">
          <button type="button" className="top-pill" onClick={toggleLang} aria-label={t("language")}>{t("tripPassLanguage")}</button>
          <button type="button" className="icon-btn" onClick={toggleTheme} aria-label={t("theme")}>
            {theme === "dark" ? <Sun size={16} strokeWidth={1.65} /> : <Moon size={16} strokeWidth={1.65} />}
          </button>
        </div>
      </header>
      <main className="card guest-trip-card" aria-busy={Boolean(token) && !trip && !unavailable}>
        <div className="guest-trip-hero">
          <div className="guest-trip-kicker"><Route size={16} strokeWidth={1.65} /> {t("tripPass")}</div>
          {trip ? (
            <>
              <h1>{bi(trip.title) || t("tripPass")}</h1>
              <div className="guest-trip-facts">
                {bi(trip.destination) && <span><MapPin size={16} strokeWidth={1.65} /> {bi(trip.destination)}</span>}
                <span><CalendarDays size={16} strokeWidth={1.65} /> {dateRange || t("tripPassUndated")}</span>
              </div>
              {bi(trip.summary) && <p>{bi(trip.summary)}</p>}
              <div className="row-gap wrap guest-trip-controls">
                <button type="button" className="btn" onClick={async () => {
                  const copied = await copyTripPassLink(`${window.location.origin}/?trip=${encodeURIComponent(token)}`);
                  setCopyFeedback(copied ? "tripPassCopied" : "actionFailed");
                }}><Copy size={15} strokeWidth={1.65} /> {t("tripPassCopy")}</button>
                <button type="button" className="btn" onClick={() => window.print()}><Printer size={15} strokeWidth={1.65} /> {t("tripPassPrint")}</button>
                <span className="muted small" aria-live="polite">{copyFeedback && t(copyFeedback)}</span>
              </div>
            </>
          ) : (
            <h1 className="guest-trip-message" role="status">{t(unavailable || !token ? "tripPassUnavailable" : "tripPassLoading")}</h1>
          )}
        </div>
        {trip && (
          <section className="guest-trip-timeline">
            <h2>{t("itinerary")}</h2>
            {days.size === 0 && <Empty>{t("noStops")}</Empty>}
            {Array.from(days, ([day, items]) => (
              <section key={day} className="guest-trip-day">
                <h3>{day ? <time dateTime={day}>{longDate(day, locale)}</time> : t("tripPassUndated")}</h3>
                <ol>
                  {items.map((item, index) => {
                    const { Icon, label } = ITEM_KIND[item.kind];
                    return (
                      <li key={index}>
                        <span className="guest-trip-item-icon" aria-label={t(label)} role="img"><Icon size={16} strokeWidth={1.65} /></span>
                        <div className="guest-trip-stop">
                          <div className="guest-trip-stop-title">
                            <strong>{bi(item.title) || t(label)}</strong>
                            {item.time && <time className="tnum" dateTime={item.time}>{item.time}</time>}
                          </div>
                          {bi(item.location) && <small className="muted">{bi(item.location)}</small>}
                          {bi(item.notes) && <p>{bi(item.notes)}</p>}
                        </div>
                      </li>
                    );
                  })}
                </ol>
              </section>
            ))}
          </section>
        )}
      </main>
    </div>
  );
}
