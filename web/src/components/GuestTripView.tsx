import { copyTripPassLink } from "./copyTripPassLink";
import { useEffect, useLayoutEffect, useState } from "react";
import { useGuestRefresh } from "../useGuestRefresh";
import { Copy, Moon, Printer, Route, Sun } from "lucide-react";
import { api } from "../api";
import { longDate } from "../time";
import type { Bi, Locale, Theme } from "../types";
import { OrbitMark } from "./Icons";
import { Empty } from "../ui";
import "../styles/trip-pass.css";

interface PassItem {
  title: Bi; kind: "transit" | "stay" | "activity"; date: string; time: string; location: Bi; notes: Bi;
  transport_mode?: "rail";
  traveler_ids?: string[]; end_time?: string; end_date?: string;
  origin_timezone?: string; destination_timezone?: string; origin?: Bi; destination?: Bi; flight_number?: string;
}
interface TripPass {
  trip: { title: Bi; display_title?: Bi; destination: Bi; start_date: string; end_date: string; shared_start_date?: string; shared_end_date?: string; status: string; summary: Bi };
  travelers?: { id: string; start_date: string; end_date: string }[];
  items: PassItem[];
}
const ITEM_KIND = { transit: "kindTransit", stay: "kindStay", activity: "tripPassActivity" } as const;

function PassEvent({ item, locale, t, format, showTravelers }: {
  item: PassItem;
  showTravelers: boolean;
  locale: Locale;
  t: (key: string) => string;
  format: (value?: string, short?: boolean) => string;
}) {
  const bi = (value?: Bi) => value?.[locale] || value?.[locale === "zh" ? "en" : "zh"] || "";
  const rail = item.transport_mode === "rail";
  const kind = rail ? "tripRail" : item.flight_number ? "tripFlight" : ITEM_KIND[item.kind] || "tripPassActivity";
  const owners = item.traveler_ids?.length ? item.traveler_ids.join(" + ") : item.traveler_ids ? t("tripPassAll") : "";
  const origin = bi(item.origin);
  const destination = bi(item.destination);
  const location = bi(item.location);
  const title = bi(item.title) || t(kind);
  const routeTitle = [origin, destination].filter(Boolean).join("→");
  const normalize = (text: string) => text.replace(/\s/g, "").replace(/[\u279c→]/g, "→").toLowerCase();
  const hasEndpoints = Boolean(origin && destination);
  const hasRoute = item.kind === "transit" && Boolean(origin || destination || item.end_time);
  const titleMatchesRoute = hasEndpoints && normalize(title) === normalize(routeTitle);
  const route = [item.time, origin].filter(Boolean).join(" ") +
    ((destination || item.end_time) ? " → " : "") +
    [item.end_date && item.end_date !== item.date ? format(item.end_date, true) : "", item.end_time, destination].filter(Boolean).join(" ");
  const locationParts = location.split(/[→\u279c]/).map(normalize).filter(Boolean);
  const routeText = normalize(`${origin} ${destination}`);
  const locationRepeated = hasEndpoints && locationParts.length > 0 && locationParts.every((part) => routeText.includes(part));
  const service = rail ? "" : item.flight_number;
  const metadata = [location && !locationRepeated ? location : "",
    service && !title.toUpperCase().includes(service.toUpperCase()) ? service : ""].filter(Boolean);
  const details = [
    item.kind === "stay" && item.time ? `${t("tripPassEarliestCheckin")} ${item.time}` : "",
    item.kind === "stay" && (item.end_date || item.end_time)
      ? `${t("tripPassCheckout")} ${[format(item.end_date), item.end_time].filter(Boolean).join(" ")}` : "",
    item.origin_timezone ? `${t("tripPassOriginTimezone")} ${item.origin_timezone}` : "",
    item.destination_timezone ? `${t("tripPassDestinationTimezone")} ${item.destination_timezone}` : "",
    bi(item.notes),
  ].filter(Boolean);
  const timeLabel = item.kind === "stay" ? (format(item.date) ? t("tripPassTonight") : "")
    : hasRoute ? t(rail || item.flight_number ? kind : "tripPassTransitShort") : item.time || "";

  return (
    <article className="guest-trip-event">
      <div className="guest-trip-time"><strong>{timeLabel}</strong></div>
      <div className="guest-trip-event-main">
        <div className="guest-trip-event-top">
          {showTravelers && owners && <span className="guest-trip-tag">{owners}</span>}
          {titleMatchesRoute ? <strong>{route}</strong> : <strong>{title}</strong>}
          {(item.kind !== "transit" || !hasRoute) && <span className="guest-trip-tag">{t(kind)}</span>}
        </div>
        {hasRoute && !titleMatchesRoute && <p className="guest-trip-route">{route}</p>}
        {!!metadata.length && <p className="guest-trip-meta">{metadata.join(" · ")}</p>}
        {!!details.length && (
          <details className="guest-trip-details">
            <summary>{t("tripPassDetails")}</summary>
            {details.map((detail, index) => <p key={index}>{detail}</p>)}
          </details>
        )}
      </div>
    </article>
  );
}

export function GuestTripView({ token, t, locale, theme, toggleLang, toggleTheme }: {
  token: string; t: (key: string) => string; locale: Locale; theme: Theme;
  toggleLang: () => void; toggleTheme: () => void;
}) {
  const [pass, setPass] = useState<TripPass | null>(null);
  const [unavailable, setUnavailable] = useState(false);
  const [copyFeedback, setCopyFeedback] = useState<"tripPassCopied" | "actionFailed" | "">("");
  const [filter, setFilter] = useState("all");
  const [selectedDay, setSelectedDay] = useState("");
  const { attempt, retry } = useGuestRefresh();
  useLayoutEffect(() => {
    setFilter("all"); setSelectedDay("");
  }, [token]);
  useLayoutEffect(() => {
    let active = true;
    setPass(null); setUnavailable(!token);
    if (token) api<TripPass>(`/api/public/trip/${encodeURIComponent(token)}`)
      .then((data) => {
        if (!active) return;
        setPass(data);
        setFilter(current => data.travelers?.some(person => person.id === current) ? current : "all");
      })
      .catch(() => { if (active) setUnavailable(true); });
    return () => { active = false; };
  }, [token, attempt]);
  useEffect(() => {
    let states: [HTMLDetailsElement, boolean][] = [];
    const before = () => { states = Array.from(document.querySelectorAll<HTMLDetailsElement>(".guest-trip-details")).map((element) => [element, element.open]); states.forEach(([element]) => { element.open = true; }); };
    const after = () => { states.forEach(([element, wasOpen]) => { element.open = wasOpen; }); states = []; };
    window.addEventListener("beforeprint", before); window.addEventListener("afterprint", after);
    return () => { window.removeEventListener("beforeprint", before); window.removeEventListener("afterprint", after); };
  }, []);
  const bi = (value?: Bi) => value?.[locale] || value?.[locale === "zh" ? "en" : "zh"] || "";
  const format = (value?: string, short = false) => {
    if (!value || !/^\d{4}-\d{2}-\d{2}$/.test(value)) return "";
    const date = new Date(`${value}T00:00:00Z`);
    if (!Number.isFinite(date.getTime())) return "";
    return new Intl.DateTimeFormat(locale === "zh" ? "zh-CN" : "en-US", { timeZone: "UTC", ...(short ? { month: "numeric", day: "numeric" } as const : { dateStyle: "medium" } as const) }).format(date);
  };
  const range = (start?: string, end?: string) => {
    const compact = Boolean(start && end && start.slice(0, 4) === end.slice(0, 4));
    return [...new Set([format(start, compact), format(end, compact)].filter(Boolean))].join(" – ");
  };
  const trip = pass?.trip;
  const travelers = pass?.travelers ?? [];
  const days = new Map<string, PassItem[]>();
  for (const item of pass?.items ?? []) {
    if (filter !== "all" && (!item.traveler_ids || (item.traveler_ids.length > 0 && !item.traveler_ids.includes(filter)))) continue;
    const list = days.get(item.date) ?? []; list.push(item); days.set(item.date, list);
  }
  const orderedDays = Array.from(days.entries())
    .sort(([a], [b]) => a && b ? a.localeCompare(b) : a ? -1 : b ? 1 : 0)
    .map(([day, items]) => [day, [...items].sort((a, b) => {
      if ((a.kind === "stay") !== (b.kind === "stay")) return a.kind === "stay" ? 1 : -1;
      if (a.kind === "stay") return 0;
      return (a.time || "99:99").localeCompare(b.time || "99:99");
    })] as const);
  const sharedRange = range(trip?.shared_start_date, trip?.shared_end_date);
  const subtitle = trip ? [
    bi(trip.destination),
    `${t("tripPassOverall")} ${range(trip.start_date, trip.end_date) || t("tripPassUndated")}`,
    sharedRange ? `${t("tripPassSharedRange")} ${sharedRange}` : "",
  ].filter(Boolean).join(" · ") : "";

  return (
    <div className="guest-trip-screen">
      <header className="guest-trip-header">
        <a href="/" className="guest-trip-brand" aria-label={t("backToOrbit")}>
          <OrbitMark size={22} /> Orbit
        </a>
        <div className="guest-trip-actions">
          {trip && <>
            <button type="button" className="btn sm" onClick={async () => {
              const copied = await copyTripPassLink(`${window.location.origin}/?trip=${encodeURIComponent(token)}`);
              setCopyFeedback(copied ? "tripPassCopied" : "actionFailed");
            }}><Copy size={15} /> {t("tripPassCopy")}</button>
            <button type="button" className="btn sm" onClick={() => window.print()}>
              <Printer size={15} /> {t("tripPassPrint")}
            </button>
          </>}
          <button type="button" className="top-pill" onClick={toggleLang} aria-label={t("language")}>
            {t("tripPassLanguage")}
          </button>
          <button type="button" className="icon-btn" onClick={toggleTheme} aria-label={t("theme")}>
            {theme === "dark" ? <Sun size={16} /> : <Moon size={16} />}
          </button>
        </div>
      </header>
      <main className="guest-trip-main" aria-busy={Boolean(token) && !trip && !unavailable}>
        <section className="guest-trip-hero guest-trip-card">
          <div className="guest-trip-kicker"><Route size={15} /> {t("tripPass")}</div>
          {trip ? <>
            <h1>{bi(trip.display_title) || bi(trip.title) || t("tripPass")}</h1>
            <p className="guest-trip-subtitle">{subtitle}</p>
            {!!bi(trip.summary) && <p className="guest-trip-subtitle">{bi(trip.summary)}</p>}
            {!!travelers.length && <div className="guest-trip-travelers">
              {travelers.map((traveler) => (
                <div className="guest-trip-person" key={traveler.id}>
                  <span className="guest-trip-avatar">{traveler.id}</span>
                  <div>
                    <strong>{t("tripPassTraveler")} {traveler.id}</strong>
                    <small>{t("tripPassPersonalRange")} {range(traveler.start_date, traveler.end_date) || t("tripPassUndated")}</small>
                  </div>
                </div>
              ))}
            </div>}
            {!!travelers.length && <p className="guest-trip-legend">{t("tripPassRangeHelp")}</p>}
            <span className="muted small" aria-live="polite">{copyFeedback && t(copyFeedback)}</span>
          </> : <h1 role="status">{t(unavailable || !token ? "tripPassUnavailable" : "tripPassLoading")}</h1>}
          {unavailable && token && <button className="btn" type="button" onClick={retry}>{t("entryRefresh")}</button>}
        </section>
        {trip && <>
          <div className="guest-trip-nav">
            <h2>{t("tripPassByDate")}</h2>
            {!!travelers.length && <div className="guest-trip-filters" role="group" aria-label={t("tripPassFilter")}>
              <button type="button" aria-pressed={filter === "all"} onClick={() => { setFilter("all"); setSelectedDay(""); }}>
                {t("tripPassAll")}
              </button>
              {travelers.map((person) => (
                <button type="button" key={person.id} aria-pressed={filter === person.id}
                  onClick={() => { setFilter(person.id); setSelectedDay(""); }}>
                  {t("tripPassTraveler")} {person.id}
                </button>
              ))}
            </div>}
          </div>
          {!!orderedDays.length && <nav className="guest-trip-days" aria-label={t("tripPassChooseDay")}>
            {orderedDays.map(([day], index) => (
              <button type="button" key={day || "undated"}
                aria-current={(selectedDay || orderedDays[0][0]) === day ? "date" : undefined}
                onClick={() => {
                  setSelectedDay(day);
                  document.getElementById(`pass-day-${index}`)?.scrollIntoView({ behavior: "smooth", block: "start" });
                }}>
                <strong>{format(day, true) || t("tripPassUndated")}</strong>
                {format(day) && new Intl.DateTimeFormat(locale === "zh" ? "zh-CN" : "en-US", {
                  timeZone: "UTC", weekday: "short",
                }).format(new Date(`${day}T00:00:00Z`))}
              </button>
            ))}
          </nav>}
          <section className="guest-trip-card guest-trip-timeline" aria-live="polite">
            {!orderedDays.length && <div className="guest-trip-empty"><Empty>{t("noStops")}</Empty></div>}
            {orderedDays.map(([day, items], index) => (
              <section className="guest-trip-day" id={`pass-day-${index}`} key={day || "undated"}>
                <h3>{format(day) ? <time dateTime={day}>{longDate(day, locale)}</time> : t("tripPassUndated")}</h3>
                {items.map((item, itemIndex) => <PassEvent key={itemIndex} item={item} showTravelers={travelers.length > 1} locale={locale} t={t} format={format} />)}
              </section>
            ))}
          </section>
        </>}
      </main>
    </div>
  );
}
