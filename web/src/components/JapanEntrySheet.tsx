import { useEffect, useState, type ReactNode } from "react";
import { Copy, ExternalLink, Pencil, Check } from "lucide-react";
import { useApp } from "../ctx";
import { Seg, Select } from "../ui";
import type { Journey, Personal } from "./TripEntryHelper";
import { JapanEntryPortable } from "./JapanEntryPortable";

// Reference labels, not an official form. Keep links next to the layout they describe.
const paperGuide = "https://www.moj.go.jp/isa/content/930002134.pdf#page=1";
const webGuide = "https://www.vjw.digital.go.jp/manual/main/visitjapanweb_manual_en.pdf#page=84";
const labels = {
  family: ["Family name", "氏"], given: ["Given names", "名"], birth: ["Date of birth", "生年月日"],
  country: ["Country of residence", "現住所・国名"], city: ["City of residence", "現住所・都市名"],
  purpose: ["Purpose of visit", "渡航目的"], arrival: ["Arrival date", "日本到着予定日"],
  flight: ["Last flight / vessel", "航空機便名・船名"], origin: ["Point of embarkation", "出発地"],
  duration: ["Length of stay", "日本滞在予定期間"], stay: ["Hotel name", "滞在先・ホテル名"],
  address: ["Address in Japan", "日本の連絡先"], phone: ["Telephone", "電話番号"],
  postal: ["Postal code", "郵便番号"], prefecture: ["Prefecture", "都道府県"],
  municipality: ["City / ward", "市区町村"], street: ["Street and number", "町字・番地"],
} as const;
type Key = keyof typeof labels;
type DraftKey = Exclude<Key, keyof Journey | keyof Personal>;
type Identity = "family" | "given" | "birth";
type Mode = "paper" | "web" | "original";
const paper: Key[] = ["family", "given", "birth", "country", "city", "purpose", "flight", "duration", "stay", "address", "phone"];
const web: Key[] = ["arrival", "flight", "origin", "postal", "prefecture", "municipality", "street", "stay", "phone", "purpose", "duration"];
const privateFields: Key[] = ["family", "given", "birth", "country", "city"];
const purpose = [
  ["entryTourism", "Tourism", "観光"], ["entryBusiness", "Business", "商用"],
  ["entryRelatives", "Visiting relatives", "親族訪問"], ["entryOther", "Other", "その他"],
];
// Only translate exact place names. Never infer a traveler's residence from nationality or departure.
const places = [
  ["中国", "China", "中国"], ["日本", "Japan", "日本"], ["加拿大", "Canada", "カナダ"],
  ["美国", "United States", "アメリカ合衆国"], ["英国", "United Kingdom", "イギリス"],
  ["新加坡", "Singapore", "シンガポール"], ["上海", "Shanghai", "上海"], ["北京", "Beijing", "北京"],
  ["广州", "Guangzhou", "広州"], ["深圳", "Shenzhen", "深圳"], ["杭州", "Hangzhou", "杭州"],
  ["东京", "Tokyo", "東京"], ["大阪", "Osaka", "大阪"], ["京都", "Kyoto", "京都"],
  ["札幌", "Sapporo", "札幌"], ["温哥华", "Vancouver", "バンクーバー"], ["多伦多", "Toronto", "トロント"],
];

export function JapanEntrySheet({ journey, personal, source, origin, hotelEnglish, setJourney, setPersonal, copy, children, tripId, travelerKey, flightId, stayId }: {
  journey: Journey; personal: Personal; origin?: string; hotelEnglish?: string;
  tripId: number; travelerKey: string; flightId?: number; stayId?: number;
  source: (field: keyof Journey) => string;
  setJourney: (field: keyof Journey, value: string) => void;
  setPersonal: (field: Identity, value: string) => void;
  copy: (value: string) => Promise<void>; children: ReactNode;
}) {
  const { t } = useApp();
  const [mode, setMode] = useState<Mode>("paper");
  const [language, setLanguage] = useState<"en" | "ja">("en");
  const [draft, setDraft] = useState<Partial<Record<DraftKey, string>>>({});
  const [editing, setEditing] = useState<Key | null>(null);
  const [missingOnly, setMissingOnly] = useState(false);
  useEffect(() => {
    setDraft(({ origin: _origin, ...details }) => details);
  }, [flightId]);
  useEffect(() => {
    setDraft(({ postal: _postal, prefecture: _prefecture, municipality: _municipality, street: _street, ...details }) => details);
  }, [stayId]);
  const lang = language === "en" ? 0 : 1;
  const isWeb = mode === "web";
  const keys = isWeb ? web : paper;
  const names: Record<Key, string> = {
    family: "entryFamily", given: "entryGiven", country: "entryHomeCountry", city: "entryHomeCity",
    purpose: "entryPurpose", birth: "entryBirth", flight: "entryFlight", duration: "entryDuration",
    stay: "entryStay", address: "entryAddress", phone: "entryPhone", arrival: "entryArrival",
    origin: "entryOrigin", postal: "entryPostal", prefecture: "entryPrefecture", municipality: "entryWard", street: "entryStreet",
  };
  function raw(key: Key): string {
    if (key === "family" || key === "given" || key === "birth") return personal[key];
    if (key in journey) return journey[key as keyof Journey];
    const value = draft[key as DraftKey];
    if (value !== undefined) return value;
    if (key === "origin") return origin || "";
    if (key === "postal") return journey.address.match(/(?:^\s*|〒\s*)([0-9]{3})-?([0-9]{4})(?![0-9-])/)?.slice(1).join("") || "";
    return "";
  }
  function update(key: Key, value: string) {
    if (key === "family" || key === "given" || key === "birth") setPersonal(key, value);
    else if (key in journey) setJourney(key as keyof Journey, value);
    else setDraft((prev) => ({ ...prev, [key]: value }));
  }
  function content(key: Key) {
    const v = raw(key).trim();
    if (key === "purpose") return purpose.find(p => p[0] === v)?.[lang + 1] || "";
    if (key === "birth") return v.split("-").reverse().join(" / ");
    if (key === "flight") return v.toUpperCase().replace(/\s+/g, "");
    if (key === "postal") return /^\d{3}-?\d{4}$/.test(v) ? v.replace("-", "") : "";
    if (key === "duration" && !/^[1-9]\d*$/.test(v)) return "";
    if (isWeb && key === "phone") {
      const digits = v.replace(/[\s()-]/g, "");
      return /^\d+$/.test(digits) ? digits : "";
    }
    if (isWeb && (key === "stay" || key === "street")) {
      const latin = (key === "stay" && hotelEnglish?.trim()) || v;
      return /^[ -~]+$/.test(latin) ? latin.toUpperCase() : "";
    }
    if (key === "stay" && language === "en" && hotelEnglish?.trim()) return hotelEnglish.trim();
    if (key === "country" || key === "city") {
      return places.find(row => row.some(place => place.toLowerCase() === v.toLowerCase()))?.[lang + 1] || v;
    }
    return v;
  }
  const missing = keys.filter(k => !content(k));
  const travelKeys: Key[] = ["arrival", "flight", "origin", "postal", "prefecture", "municipality", "street", "stay", "address", "phone", "duration"];
  const travel = keys.filter(k => travelKeys.includes(k))
    .filter(k => content(k)).map(k => labels[k][lang] + " · " + content(k)).join("\n");
  const paperUrl = isWeb ? webGuide : paperGuide;
  return <div className="jp-entry">
    <Seg<Mode> label={t("entryFormat")} value={mode} onChange={value => {
      setMode(value); setEditing(null); setMissingOnly(false);
    }} options={[
      { id: "paper", label: t("entrySheet") }, { id: "web", label: t("entryWeb") }, { id: "original", label: t("entryOriginal") },
    ]} />
    <JapanEntryPortable tripId={tripId} travelerKey={travelerKey} title={t(isWeb ? "entryOnlineHeading" : "entryPaperHeading")}
      rows={keys.map((key) => ({ field: key, label: t(names[key]), reference: labels[key][lang], value: content(key), private: privateFields.includes(key) }))}
      travel={{ arrival: content("arrival"), flight: content("flight"), origin: content("origin"), duration: content("duration") }} />
    {mode === "original" ? children : <>
      <div className="jp-entry-tools">
        <strong>{t(isWeb ? "entryOnlineHeading" : "entryPaperHeading")}</strong>
        <Seg<"en" | "ja"> label={t("entryLanguage")} value={language} onChange={setLanguage}
          options={[{ id: "en", label: "English" }, { id: "ja", label: "日本語" }]} />
      </div>
      <p className="muted small">{t(isWeb ? "entryOnlineHint" : "entryPaperHint")}</p>
      {isWeb && journey.address && <div className="jp-entry-address small">
        <span>{t("entryAddress")} · {journey.address}</span>
        <button type="button" className="btn sm" onClick={() => void copy(journey.address)}>{t("entryCopy")}</button>
      </div>}
      <div className="jp-entry-tools small">
        <button type="button" className="btn sm" aria-pressed={missingOnly} onClick={() => { setMissingOnly(!missingOnly); setEditing(null); }}>
          {t(missingOnly ? "entryAll" : "entryMissing")} · {missingOnly ? keys.length : missing.length}
        </button>
        <button type="button" disabled={!travel} className="btn sm" onClick={() => void copy(travel)}>
          <Copy size={14} />{t("entryCopyTrip")}
        </button>
      </div>
      <dl className="jp-entry-list">
        {keys.map((key, index) => {
          const label = t(names[key]);
          const value = content(key);
          if (missingOnly && value && editing !== key) return null;
          const active = editing === key;
          const input = key === "arrival" || key === "birth" ? "date" : key === "duration" ? "number" : "text";
          const originHint = key in journey ? source(key as keyof Journey)
            : draft[key as DraftKey] !== undefined ? t("entryManualSource")
            : key === "origin" ? source("flight") : key === "postal" ? source("address") : "";
          return <div key={key} className="jp-entry-row" data-field={key}>
            <dt><span>{String(index + 1).padStart(2, "0")}</span>
              <div>{label}<small lang={language}>{labels[key][lang]}</small></div>
            </dt>
            <dd>
              {active ? <>
                {key === "purpose" ? <Select ariaLabel={label} value={raw(key)} onChange={v => { update(key, v); setEditing(null); }}
                  options={[{value: "", label: t("entryUnconfirmed")}, ...purpose.map(p => ({ value: p[0], label: t(p[0]) + " · " + p[lang + 1] }))]} /> :
                  <input aria-label={label} type={input} autoComplete="off" autoFocus
                    value={key === "stay" && (isWeb || language === "en") && hotelEnglish?.trim() ? hotelEnglish : raw(key)}
                    min={key === "duration" ? 1 : undefined}
                    placeholder={key === "postal" ? "000-0000" : label}
                    onChange={e => update(key, e.target.value)}
                    onKeyDown={e => { if (e.key === "Enter") { e.preventDefault(); setEditing(null); } }} />}
                <button type="button" className="icon-btn" aria-label={t("entryDone")} onClick={() => setEditing(null)}><Check size={16} /></button>
              </> : <>
                <button type="button" className="jp-entry-value" aria-label={t("entryEdit") + " " + label} onClick={() => setEditing(key)}>
                  <span data-empty={!value} lang={value ? language : undefined}>{value || t("entryFill")}</span><Pencil size={13} />
                </button>
                {value && <button type="button" className="icon-btn" aria-label={t("entryCopy") + " " + label}
                  title={t("entryCopy")} onClick={() => void copy(value)}><Copy size={15} /></button>}
              </>}
              {originHint && raw(key) && <small>{originHint}</small>}
              {(key === "postal" && raw(key) && !value) ? <small>{t("entryPostalInvalid")}</small> : null}
              {isWeb && (key === "stay" || key === "street") && raw(key) && !value &&
                <small>{t("entryLatinRequired")} · {raw(key)}</small>}
              {isWeb && key === "phone" && raw(key) && !value && <small>{t("entryPhoneDigits")}</small>}
              {key === "purpose" && raw(key) === "entryOther" && <small>{t("entryOtherHint")}</small>}
            </dd>
          </div>;
        })}
      </dl>
      {missingOnly && !missing.length && <p className="small">{t("entryReview")}</p>}
      <p className="small muted">{t(isWeb ? "entryWebFormat" : "entryLanguageHint")}</p>
      <p className="small">{t("entryDeclaration")}</p>
      <a className="small" href={paperUrl} target="_blank" rel="noopener noreferrer">
        {t(isWeb ? "entryManual" : "entrySample")} <ExternalLink size={13} />
      </a>
    </>}
  </div>;
}
