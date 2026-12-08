import { useEffect, useState } from "react";
import { ArrowUpRight, Check, Sparkles } from "lucide-react";
import { CURRENT_VERSION, RELEASES, type ReleaseVisualId } from "../releases";
import type { Cabin, Locale } from "../types";
import { CloseIcon } from "./Icons";
import { MascotAvatar } from "./MascotAvatar";
import "../styles/release-notes.css";

interface Props {
  open: boolean;
  onClose: () => void;
  locale: Locale;
  t: (key: string, vars?: Record<string, string | number>) => string;
  buildRev?: string;
  onJumpCabin?: (cabin: Cabin) => void;
}

function ReleaseVisualStage({ visual, locale }: { visual: ReleaseVisualId; locale: Locale }) {
  const zh = locale === "zh";
  switch (visual) {
    case "smart_booking_llm":
      return (
        <svg viewBox="0 0 360 156" className="rn-svg" role="img" aria-hidden="true">
          <rect x="12" y="14" width="136" height="128" rx="10" className="rn-panel" />
          <text x="24" y="32" className="rn-label">{zh ? "订单截图 / 粘贴文本" : "SCREENSHOT / TEXT"}</text>
          <rect x="22" y="42" width="116" height="58" rx="7" className="rn-card-surface" />
          <rect x="30" y="52" width="52" height="8" rx="4" className="rn-card-tint" />
          <rect x="30" y="66" width="96" height="7" rx="3.5" className="rn-card-tint" />
          <rect x="30" y="80" width="76" height="7" rx="3.5" className="rn-card-tint" />
          <rect x="22" y="42" width="46" height="58" rx="7" className="rn-shimmer" />
          <rect x="22" y="110" width="116" height="22" rx="6" className="rn-pill-accent" />
          <text x="80" y="124" textAnchor="middle" className="rn-pill-txt">{zh ? "Roam · 视觉大模型" : "Roam · Vision LLM"}</text>

          <path d="M 154 78 L 182 78" className="rn-flow-line" />
          <polygon points="182,74 190,78 182,82" className="rn-accent-fill" />

          <rect x="196" y="14" width="152" height="128" rx="10" className="rn-panel" />
          <text x="208" y="32" className="rn-label">{zh ? "已识别 · 联程多段草稿" : "PARSED · MULTI-LEG"}</text>
          <g className="rn-slide-a">
            <rect x="206" y="40" width="132" height="32" rx="7" className="rn-card-surface" />
            <text x="214" y="54" className="rn-code">CA725</text>
            <text x="256" y="54" className="rn-txt-sm">HGH → KIX</text>
            <text x="214" y="66" className="rn-mono-sm">08:00 SHA → 11:15 TYO</text>
          </g>
          <g className="rn-slide-b">
            <rect x="206" y="78" width="132" height="32" rx="7" className="rn-card-surface" />
            <text x="214" y="92" className="rn-code">MM111</text>
            <text x="256" y="92" className="rn-txt-sm">KIX → CTS</text>
            <text x="214" y="104" className="rn-mono-sm">13:55 TYO → 15:50 TYO</text>
          </g>
          <rect x="206" y="116" width="132" height="18" rx="6" className="rn-accent-fill" />
          <text x="272" y="128" textAnchor="middle" className="rn-pin-code">{zh ? "一键确认写入（2 项）" : "Add 2 items to trip"}</text>
        </svg>
      );

    case "booking_editor":
      return (
        <svg viewBox="0 0 360 156" className="rn-svg" role="img" aria-hidden="true">
          <rect x="14" y="14" width="214" height="128" rx="10" className="rn-card-surface" />
          <text x="28" y="34" className="rn-label">{zh ? "登机牌 · 可直接编辑或删除" : "BOARDING PASS · EDIT / DELETE"}</text>
          <text x="28" y="60" className="rn-txt-bold">HGH → KIX</text>
          <rect x="116" y="47" width="46" height="16" rx="5" className="rn-pill-accent" />
          <text x="139" y="58" textAnchor="middle" className="rn-pill-txt">CA725</text>
          <text x="28" y="80" className="rn-mono-accent">08:00 SHA → 11:15 TYO</text>
          <line x1="22" y1="98" x2="220" y2="98" stroke="var(--border2)" strokeWidth="1" strokeDasharray="4 3" />
          <text x="28" y="118" className="rn-mono-sm">{zh ? "杭州萧山 T4 → 大阪关西 T1" : "Hangzhou T4 → Osaka T1"}</text>
          <g className="rn-slide-a">
            <rect x="166" y="106" width="22" height="22" rx="6" className="rn-pill-accent" />
            <text x="177" y="120" textAnchor="middle" className="rn-pill-txt">{zh ? "改" : "Ed"}</text>
          </g>
          <g className="rn-slide-b">
            <rect x="194" y="106" width="22" height="22" rx="6" fill="var(--danger-bg)" stroke="var(--danger)" strokeOpacity="0.45" strokeWidth="1" />
            <text x="205" y="120" textAnchor="middle" fill="var(--danger)" fontSize="8.5" fontWeight="700">{zh ? "删" : "Rm"}</text>
          </g>

          <path d="M 234 78 L 256 78" className="rn-flow-line" />
          <rect x="262" y="24" width="84" height="48" rx="8" className="rn-panel" />
          <text x="304" y="45" textAnchor="middle" className="rn-txt-bold">{zh ? "周/日日程" : "Schedule"}</text>
          <text x="304" y="60" textAnchor="middle" className="rn-mono-accent">{zh ? "实时同步" : "Live sync"}</text>
          <rect x="262" y="84" width="84" height="48" rx="8" className="rn-panel" />
          <text x="304" y="105" textAnchor="middle" className="rn-txt-bold">{zh ? "航线地图" : "Route Map"}</text>
          <text x="304" y="120" textAnchor="middle" className="rn-mono-accent">{zh ? "自动重算" : "Auto-update"}</text>
        </svg>
      );

    case "flight_schedule":
      return (
        <svg viewBox="0 0 360 156" className="rn-svg" role="img" aria-hidden="true">
          <rect x="12" y="16" width="146" height="124" rx="10" className="rn-panel" />
          <text x="24" y="34" className="rn-label">{zh ? "出行舱 · 航班" : "TRIPS · FLIGHTS"}</text>
          <rect x="22" y="44" width="126" height="36" rx="7" className="rn-card-tint" />
          <text x="30" y="59" className="rn-code">CA725</text>
          <text x="72" y="59" className="rn-txt-sm">{zh ? "杭州 → 大阪" : "HGH → KIX"}</text>
          <text x="30" y="73" className="rn-mono-sm">08:00 SHA → 11:15 TYO</text>
          <rect x="22" y="88" width="126" height="36" rx="7" className="rn-card-tint" />
          <text x="30" y="103" className="rn-code">MM111</text>
          <text x="72" y="103" className="rn-txt-sm">{zh ? "大阪 → 札幌" : "KIX → CTS"}</text>
          <text x="30" y="117" className="rn-mono-sm">13:55–15:50 TYO</text>

          <path d="M 164 78 L 196 78" className="rn-flow-line" />
          <polygon points="196,74 204,78 196,82" className="rn-accent-fill" />

          <rect x="210" y="16" width="138" height="124" rx="10" className="rn-panel" />
          <text x="222" y="33" className="rn-txt-bold">{zh ? "周五 12/11" : "Fri Dec 11"}</text>
          <rect x="290" y="21" width="48" height="16" rx="5" className="rn-pill-accent" />
          <text x="314" y="32" textAnchor="middle" className="rn-pill-txt">250m</text>
          <rect x="220" y="42" width="118" height="18" rx="5" className="rn-trip-bar" />
          <text x="228" y="54" className="rn-trip-txt">{zh ? "日本札幌 · D1" : "Sapporo · D1"}</text>

          <g className="rn-slide-a">
            <rect x="220" y="66" width="118" height="30" rx="6" className="rn-trip-block" />
            <rect x="220" y="66" width="3" height="30" rx="1.5" className="rn-cyan-fill" />
            <text x="229" y="79" className="rn-mono-sm">08:00–10:15 SHA</text>
            <text x="229" y="91" className="rn-txt-sm">CA725 · HGH → KIX</text>
          </g>
          <g className="rn-slide-b">
            <rect x="220" y="102" width="118" height="30" rx="6" className="rn-trip-block" />
            <rect x="220" y="102" width="3" height="30" rx="1.5" className="rn-cyan-fill" />
            <text x="229" y="115" className="rn-mono-sm">12:55–14:50 SHA</text>
            <text x="229" y="127" className="rn-txt-sm">MM111 · KIX → CTS</text>
          </g>
        </svg>
      );

    case "flight_corridor":
      return (
        <svg viewBox="0 0 360 156" className="rn-svg" role="img" aria-hidden="true">
          <defs>
            <pattern id="rnMapGrid" width="24" height="24" patternUnits="userSpaceOnUse">
              <path d="M 24 0 L 0 0 0 24" fill="none" stroke="currentColor" strokeOpacity="0.08" strokeWidth="1" />
            </pattern>
          </defs>
          <rect x="8" y="10" width="344" height="136" rx="10" className="rn-panel" />
          <rect x="8" y="10" width="344" height="136" rx="10" fill="url(#rnMapGrid)" />

          <path d="M 58 118 Q 112 72 178 96" className="rn-arc-path" />
          <path d="M 178 96 Q 222 52 288 38" className="rn-arc-path rn-arc-delay-1" />
          <path d="M 288 38 Q 312 68 266 94" className="rn-arc-path rn-arc-delay-2" />
          <path d="M 266 94 Q 168 144 58 118" className="rn-arc-path rn-arc-delay-3" />

          <text x="112" y="78" textAnchor="middle" className="rn-mono-accent">CA725</text>
          <text x="220" y="54" textAnchor="middle" className="rn-mono-accent">MM111</text>
          <text x="308" y="72" textAnchor="middle" className="rn-mono-sm">MM578</text>
          <text x="166" y="135" textAnchor="middle" className="rn-mono-sm">CA146</text>

          <g className="rn-pin-pulse">
            <circle cx="58" cy="118" r="10" className="rn-accent-fill" />
            <text x="58" y="121" textAnchor="middle" className="rn-pin-code">HGH</text>
          </g>
          <circle cx="178" cy="96" r="10" className="rn-accent-fill" />
          <text x="178" y="99" textAnchor="middle" className="rn-pin-code">KIX</text>
          <circle cx="288" cy="38" r="11" className="rn-accent-fill" />
          <text x="288" y="41" textAnchor="middle" className="rn-pin-code">CTS</text>
          <circle cx="266" cy="94" r="10" className="rn-accent-fill" />
          <text x="266" y="97" textAnchor="middle" className="rn-pin-code">NRT</text>

          <rect x="20" y="20" width="96" height="20" rx="6" className="rn-pill-accent" />
          <text x="68" y="33" textAnchor="middle" className="rn-pill-txt">5,292 km · 4 legs</text>
        </svg>
      );

    case "editorial_chat":
      return (
        <svg viewBox="0 0 360 156" className="rn-svg" role="img" aria-hidden="true">
          <rect x="14" y="10" width="332" height="136" rx="10" className="rn-panel" />
          <rect x="256" y="18" width="76" height="22" rx="11" className="rn-accent-fill" />
          <text x="294" y="33" textAnchor="middle" className="rn-pin-code">{zh ? "帮我录入吧" : "Import it"}</text>

          <circle cx="34" cy="54" r="8" className="rn-pill-accent" />
          <text x="48" y="57" className="rn-txt-bold">Navi</text>
          <text x="82" y="57" className="rn-mono-sm">{zh ? "总管秘书" : "Chief of Staff"}</text>

          <rect x="26" y="66" width="308" height="72" rx="9" className="rn-card-surface" />
          <rect x="26" y="66" width="308" height="22" rx="9" className="rn-plan-hd-bg" />
          <circle cx="38" cy="77" r="3.5" className="rn-accent-fill" />
          <text x="48" y="81" className="rn-mono-accent">{zh ? "已写入工作台 · 5 项" : "Applied to workspace · 5"}</text>

          <rect x="38" y="94" width="36" height="14" rx="4" className="rn-pill-accent" />
          <text x="56" y="104" textAnchor="middle" className="rn-pill-txt">CA725</text>
          <text x="80" y="104" className="rn-txt-sm">{zh ? "杭州萧山 → 大阪关西 · 08:00–11:15" : "HGH → KIX · 08:00–11:15"}</text>

          <rect x="38" y="114" width="72" height="17" rx="8.5" className="rn-pill-accent" />
          <text x="74" y="126" textAnchor="middle" className="rn-pill-txt">{zh ? "定位查看" : "Locate"}</text>
          <rect x="282" y="114" width="42" height="17" rx="6" className="rn-card-tint" />
          <text x="303" y="126" textAnchor="middle" className="rn-mono-sm">{zh ? "撤回" : "Undo"}</text>
          <rect x="26" y="66" width="60" height="72" rx="9" className="rn-shimmer" />
        </svg>
      );

    case "release_center":
      return (
        <svg viewBox="0 0 360 156" className="rn-svg" role="img" aria-hidden="true">
          <rect x="14" y="14" width="110" height="128" rx="10" className="rn-panel" />
          <rect x="24" y="24" width="66" height="10" rx="5" className="rn-card-tint" />
          <rect x="24" y="42" width="84" height="8" rx="4" className="rn-card-tint" />
          <rect x="24" y="56" width="72" height="8" rx="4" className="rn-card-tint" />
          <rect x="22" y="106" width="94" height="26" rx="8" className="rn-card-surface" />
          <circle cx="34" cy="119" r="3.5" className="rn-accent-fill" />
          <text x="44" y="123" className="rn-mono-accent">{CURRENT_VERSION}</text>

          <rect x="138" y="14" width="208" height="128" rx="10" className="rn-card-surface" />
          <rect x="150" y="26" width="54" height="18" rx="9" className="rn-accent-fill" />
          <text x="177" y="38" textAnchor="middle" className="rn-pin-code">{CURRENT_VERSION}</text>
          <text x="212" y="39" className="rn-txt-bold">{zh ? "版本更新说明" : "What's New"}</text>
          <rect x="150" y="54" width="88" height="44" rx="7" className="rn-card-tint" />
          <rect x="246" y="54" width="88" height="44" rx="7" className="rn-card-tint" />
          <rect x="150" y="108" width="184" height="20" rx="6" className="rn-pill-accent" />
          <text x="242" y="121" textAnchor="middle" className="rn-pill-txt">{zh ? "图文并茂 · 每次发布自动提醒" : "Visual notes on every release"}</text>
        </svg>
      );

    case "virtual_cursor":
      return (
        <svg viewBox="0 0 360 156" className="rn-svg" role="img" aria-hidden="true">
          <rect x="14" y="14" width="332" height="128" rx="10" className="rn-panel" />
          <rect x="14" y="14" width="332" height="3" className="rn-stream-bar" />
          <rect x="28" y="32" width="86" height="92" rx="8" className="rn-card-tint" />
          <rect x="38" y="46" width="66" height="16" rx="5" className="rn-pill-accent" />
          <text x="71" y="57" textAnchor="middle" className="rn-pill-txt">{zh ? "出行舱" : "Trips"}</text>
          <rect x="128" y="32" width="204" height="92" rx="8" className="rn-card-surface" />
          <rect x="142" y="48" width="176" height="28" rx="6" className="rn-card-tint" />
          <rect x="142" y="84" width="128" height="10" rx="5" className="rn-card-tint" />

          <circle cx="226" cy="62" r="14" className="rn-ripple" />
          <g className="rn-cursor-glide">
            <path d="M 222 58 L 238 66 L 230 69 L 227 77 Z" className="rn-accent-fill" />
            <rect x="242" y="64" width="76" height="18" rx="9" className="rn-card-surface" />
            <text x="280" y="76" textAnchor="middle" className="rn-mono-accent">Navi · Click</text>
          </g>
        </svg>
      );

    case "multi_flight_import":
      return (
        <svg viewBox="0 0 360 156" className="rn-svg" role="img" aria-hidden="true">
          <rect x="16" y="20" width="108" height="116" rx="10" className="rn-panel" />
          <text x="70" y="40" textAnchor="middle" className="rn-label">{zh ? "订单截图" : "SCREENSHOT"}</text>
          <rect x="28" y="50" width="84" height="14" rx="4" className="rn-card-tint" />
          <rect x="28" y="70" width="84" height="14" rx="4" className="rn-card-tint" />
          <rect x="28" y="90" width="84" height="14" rx="4" className="rn-card-tint" />
          <rect x="20" y="44" width="100" height="3" rx="1.5" className="rn-scan-line" />

          <path d="M 132 78 L 158 78" className="rn-flow-line" />
          <rect x="166" y="20" width="178" height="116" rx="10" className="rn-card-surface" />
          <text x="178" y="39" className="rn-txt-bold">{zh ? "札幌往返 · 12/11–12/14" : "Sapporo · Dec 11–14"}</text>
          <rect x="178" y="49" width="154" height="18" rx="5" className="rn-trip-block" />
          <text x="186" y="61" className="rn-mono-sm">1. create_trip (Asia/Tokyo)</text>
          <rect x="178" y="73" width="154" height="18" rx="5" className="rn-trip-block" />
          <text x="186" y="85" className="rn-mono-sm">2–3. CA725 · MM111 (Day 1)</text>
          <rect x="178" y="97" width="154" height="18" rx="5" className="rn-trip-block" />
          <text x="186" y="109" className="rn-mono-sm">4–5. MM578 · CA146 (Day 4)</text>
        </svg>
      );

    case "companions_cast":
      return (
        <div className="rn-cast-stage" aria-hidden="true">
          <div className="rn-cast-item">
            <MascotAvatar animal="devon" artStyle="cel" variant="full" pose="sit" shape="floating" name="Navi" size={76} ring={false} />
            <span>Navi</span>
          </div>
          <div className="rn-cast-item">
            <MascotAvatar animal="bengal" artStyle="cel" variant="full" pose="work" shape="floating" name="Roam" size={76} ring={false} />
            <span>Roam</span>
          </div>
          <div className="rn-cast-item">
            <MascotAvatar animal="iggy" artStyle="cel" variant="full" pose="sit" shape="floating" name="Iggy" size={76} ring={false} />
            <span>Iggy</span>
          </div>
        </div>
      );

    case "delegation_portal":
      return (
        <svg viewBox="0 0 360 156" className="rn-svg" role="img" aria-hidden="true">
          <rect x="16" y="16" width="328" height="124" rx="10" className="rn-panel" />
          <rect x="28" y="28" width="112" height="22" rx="7" className="rn-pill-accent" />
          <text x="84" y="42" textAnchor="middle" className="rn-pill-txt">{zh ? "仅闲忙 + 城市时区" : "Free/Busy + City"}</text>
          <rect x="150" y="28" width="90" height="22" rx="7" className="rn-card-tint" />
          <text x="195" y="42" textAnchor="middle" className="rn-mono-sm">{zh ? "口令保护" : "Passcode"}</text>
          <rect x="28" y="62" width="146" height="64" rx="8" className="rn-card-surface" />
          <text x="40" y="80" className="rn-txt-bold">{zh ? "忙碌时段（已脱敏）" : "Busy (Redacted)"}</text>
          <text x="40" y="98" className="rn-mono-sm">09:30–10:30 · 14:00–16:00</text>
          <text x="40" y="114" className="rn-mono-accent">{zh ? "空闲：10:30–14:00" : "Free: 10:30–14:00"}</text>
          <rect x="186" y="62" width="146" height="64" rx="8" className="rn-card-surface" />
          <text x="198" y="80" className="rn-txt-bold">{zh ? "外部排期提议" : "Guest Proposal"}</text>
          <text x="198" y="98" className="rn-mono-sm">{zh ? "进入分诊台待你拍板" : "Queued in Triage"}</text>
          <rect x="198" y="105" width="76" height="14" rx="4" className="rn-pill-accent" />
          <text x="236" y="115" textAnchor="middle" className="rn-pill-txt">{zh ? "批准并排入" : "Approve"}</text>
        </svg>
      );
  }
}

export function ReleaseNotesModal({ open, onClose, locale, t, buildRev, onJumpCabin }: Props) {
  const [selected, setSelected] = useState(CURRENT_VERSION);

  useEffect(() => {
    if (!open) return;
    setSelected(CURRENT_VERSION);
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        e.preventDefault();
        onClose();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open, onClose]);

  if (!open) return null;

  const entry = RELEASES.find((r) => r.version === selected) ?? RELEASES[0];
  const revLabel = buildRev && buildRev !== "dev" ? buildRev : "";

  return (
    <div className="scrim" onMouseDown={onClose}>
      <div
        className="modal rn-modal"
        role="dialog"
        aria-modal="true"
        aria-label={t("whatsNewTitle")}
        onMouseDown={(e) => e.stopPropagation()}
      >
        <header className="rn-hd">
          <div className="rn-hd-main">
            <span className="rn-hd-ic" aria-hidden="true"><Sparkles size={17} strokeWidth={1.75} /></span>
            <div className="rn-hd-copy">
              <div className="rn-hd-row">
                <h2>{t("whatsNewTitle")}</h2>
                <span className="rn-ver-tag tnum">
                  {CURRENT_VERSION}{revLabel ? ` · ${revLabel}` : ""}
                </span>
              </div>
              <p className="muted small">{t("whatsNewSub")}</p>
            </div>
          </div>
          <button type="button" className="icon-btn" onClick={onClose} aria-label={t("close")}>
            <CloseIcon size={18} />
          </button>
        </header>

        <nav className="rn-tabs" aria-label={t("whatsNewTitle")}>
          {RELEASES.map((rel) => (
            <button
              key={rel.version}
              type="button"
              className="rn-tab"
              aria-pressed={rel.version === entry.version}
              onClick={() => setSelected(rel.version)}
            >
              <strong className="tnum">{rel.version}</strong>
              {rel.version === CURRENT_VERSION && <span className="rn-tab-latest">{t("whatsNewLatest")}</span>}
              <small className="tnum">{rel.date.slice(5)}</small>
            </button>
          ))}
        </nav>

        <div className="rn-body">
          <section className="rn-hero">
            <div className="rn-hero-top">
              <span className="rn-hero-ver tnum">{entry.version}</span>
              <time className="muted small tnum">{entry.date}</time>
            </div>
            <h3>{entry.headline[locale]}</h3>
            <p className="muted small">{entry.intro[locale]}</p>
          </section>

          <div className="rn-grid">
            {entry.features.map((feat) => (
              <article key={feat.id} className="rn-card">
                <div className="rn-visual">
                  <span className="rn-visual-tag">
                    {feat.animated ? t("whatsNewMotion") : t("whatsNewStatic")}
                  </span>
                  <ReleaseVisualStage visual={feat.visual} locale={locale} />
                </div>
                <div className="rn-card-body">
                  <div className="rn-card-top">
                    <span className="rn-feat-tag">{feat.tag[locale]}</span>
                    {onJumpCabin && feat.jumpCabin && (
                      <button
                        type="button"
                        className="rn-try-btn"
                        onClick={() => {
                          onClose();
                          onJumpCabin(feat.jumpCabin!);
                        }}
                      >
                        <span>{t("whatsNewTry")}</span>
                        <ArrowUpRight size={13} strokeWidth={1.8} aria-hidden="true" />
                      </button>
                    )}
                  </div>
                  <h4>{feat.title[locale]}</h4>
                  <p className="rn-card-sum">{feat.summary[locale]}</p>
                  <ul className="rn-points">
                    {feat.points[locale].map((pt, idx) => (
                      <li key={idx}>{pt}</li>
                    ))}
                  </ul>
                </div>
              </article>
            ))}
          </div>
        </div>

        <footer className="rn-ft">
          <span className="muted small tnum">
            {t("whatsNewBuild", { v: CURRENT_VERSION, rev: buildRev || "dev" })}
          </span>
          <button type="button" className="btn primary sm" onClick={onClose}>
            <Check size={14} strokeWidth={2} aria-hidden="true" />
            <span>{t("whatsNewGotIt")}</span>
          </button>
        </footer>
      </div>
    </div>
  );
}
