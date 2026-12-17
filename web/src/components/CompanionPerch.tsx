import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { MessageSquare, Sparkles } from "lucide-react";
import { useCompanionEdition } from "../companionEdition";
import { useSkin } from "../skin";
import type { Agent, Cabin } from "../types";
import type { ArtStyle } from "../vendor/dh-companion/types";
import { MascotAvatar } from "./MascotAvatar";
import "../styles/companion-perch.css";

interface Props {
  agent: Agent;
  cabin: Cabin;
  pending: number;
  compact: boolean;
  unreadChat?: number;
  isQuiet: boolean;
  dockOpen: boolean;
  overlayOpen?: boolean;
  onOpenDock: () => void;
  t: (key: string, vars?: Record<string, string | number>) => string;
}

export function CompanionPerch({ agent, cabin, pending, compact, unreadChat = 0, isQuiet, dockOpen, overlayOpen = false, onOpenDock, t }: Props) {
  const skin = useSkin();
  const edition = useCompanionEdition();
  const perchRef = useRef<HTMLDivElement>(null);
  const [celebrating, setCelebrating] = useState(false);
  const [patted, setPatted] = useState(false);
  const prevPending = useRef(pending);
  const celebrateTimer = useRef<number>(0);
  const patTimer = useRef<number>(0);

  useEffect(() => {
    if (prevPending.current > 0 && pending === 0) {
      window.clearTimeout(celebrateTimer.current);
      setCelebrating(true);
      celebrateTimer.current = window.setTimeout(() => setCelebrating(false), 1550);
    }
    prevPending.current = pending;
  }, [pending]);

  useEffect(() => {
    return () => {
      window.clearTimeout(celebrateTimer.current);
      window.clearTimeout(patTimer.current);
    };
  }, []);

  useLayoutEffect(() => {
    const perch = perchRef.current;
    const root = document.getElementById("root");
    if (!perch || !root || (cabin !== "trips" && cabin !== "schedule")) return;
    const slot = cabin === "trips" ? document.getElementById("trip-desktop-dock-slot") : null;
    let fullWidth = 0;
    let frame = 0;
    const update = () => {
      root.style.setProperty("--companion-width", `${perch.offsetWidth}px`);
      if (!slot) return;
      const stage = perch.querySelector<HTMLElement>(".perch-stage");
      const card = perch.querySelector<HTMLElement>(".perch-card");
      const tabs = slot.querySelectorAll<HTMLElement>(".trip-desktop-sections .seg button");
      if (card?.offsetWidth) fullWidth = card.offsetWidth + (stage?.offsetWidth ?? 0) + 8;
      const navWidth = Array.from(tabs).reduce((width, tab) => width + tab.scrollWidth + 2, 0) + 34;
      const figureWidth = stage?.offsetWidth ?? 0;
      if (tabs.length && slot.clientWidth) {
        const mode = slot.clientWidth < navWidth + figureWidth + 48 ? "stacked"
          : fullWidth && slot.clientWidth < navWidth + fullWidth + 48 ? "compact" : "full";
        root.dataset.tripFooterLayout = mode;
      }
      root.style.setProperty("--trip-perch-height", `${perch.offsetHeight}px`);
    };
    const schedule = () => { cancelAnimationFrame(frame); frame = requestAnimationFrame(update); };
    const observer = new ResizeObserver(schedule);
    observer.observe(perch);
    const contentObserver = slot ? new MutationObserver(schedule) : null;
    if (slot) {
      observer.observe(slot);
      contentObserver?.observe(slot, { childList: true, subtree: true, characterData: true });
    }
    update();
    return () => {
      observer.disconnect();
      contentObserver?.disconnect();
      cancelAnimationFrame(frame);
      delete root.dataset.tripFooterLayout;
      root.style.removeProperty("--companion-width");
      root.style.removeProperty("--trip-perch-height");
    };
  }, [cabin, skin, compact]);

  function triggerPat() {
    window.clearTimeout(celebrateTimer.current);
    window.clearTimeout(patTimer.current);
    setCelebrating(true);
    setPatted(true);
    celebrateTimer.current = window.setTimeout(() => setCelebrating(false), 1550);
    patTimer.current = window.setTimeout(() => setPatted(false), 2600);
  }

  const whisper = patted
    ? t("perchPatted", { name: agent.name })
    : cabin === "triage"
      ? pending > 0
        ? t("perchWhisper_triage_pending", { n: pending })
        : t("perchWhisper_triage_clear")
      : t(`perchWhisper_${cabin}`);

  const pose = celebrating ? "sit" : isQuiet ? "rest" : "sit";
  const status = celebrating ? "celebrate" : isQuiet ? "resting" : "idle";
  const artStyle: ArtStyle = "cel";

  const isHidden = dockOpen || overlayOpen;

  if (skin === "minimal") {
    return (
      <div
        ref={perchRef}
        className="companion-perch is-minimal"
        data-hidden={isHidden}
        data-compact={compact}
        aria-hidden={isHidden}
      >
        <button
          type="button"
          className="perch-stage perch-minimal-btn"
          onClick={onOpenDock}
          title={`${agent.name} · ${t("perchOpenDock")}`}
          aria-label={`${agent.name} · ${t("perchOpenDock")}`}
          tabIndex={isHidden ? -1 : 0}
        >
          <MessageSquare size={compact ? 18 : 15} strokeWidth={1.85} aria-hidden="true" />
          {!compact && <span className="perch-minimal-lbl">{t("minimalCopilotBtn")}</span>}
          {!compact && <span className="perch-minimal-agent">{agent.name}</span>}
          {unreadChat > 0 && <i className={compact ? "perch-float-dot tnum" : "perch-badge tnum"}>{unreadChat}</i>}
        </button>
      </div>
    );
  }

  return (
    <div
      ref={perchRef}
      className="companion-perch"
      data-hidden={isHidden}
      data-compact={compact}
      aria-hidden={isHidden}
    >
      {
        <div className="perch-card">
          <div className="perch-head">
            <span className="perch-dot" aria-hidden="true" />
            <strong>{agent.name}</strong>
            <span className="perch-tag">{t("agentDock")}</span>
            {unreadChat > 0 && <i className="perch-badge tnum">{unreadChat}</i>}
            <div className="perch-acts">
              <button
                type="button"
                className="perch-mini-btn is-pat"
                onClick={triggerPat}
                tabIndex={isHidden ? -1 : 0}
                title={t("perchPat")}
                aria-label={t("perchPat")}
              >
                <Sparkles size={13} strokeWidth={1.65} aria-hidden="true" />
              </button>
            </div>
          </div>
          {(patted || unreadChat > 0 || (cabin === "triage" && pending > 0)) && <button type="button" className="perch-whisper" onClick={onOpenDock} tabIndex={isHidden ? -1 : 0}>
            {whisper}
          </button>}
        </div>
      }

      <div className="perch-figure-wrap">
        <button
          type="button"
          className="perch-stage"
          data-edition={edition}
          data-animal={agent.animal_id}
          data-celebrate={celebrating}
          data-awake={!isQuiet}
          onClick={onOpenDock}
          title={`${agent.name} · ${t("perchOpenDock")}`}
          aria-label={`${agent.name} · ${t("perchOpenDock")}`}
          tabIndex={isHidden ? -1 : 0}
        >
          <span className="perch-halo" aria-hidden="true" />
          <MascotAvatar
            key={`${agent.slug}-${agent.animal_id}-${artStyle}`}
            animal={agent.animal_id}
            artStyle={artStyle}
            variant="full"
            pose={pose}
            shape="floating"
            engine="rig"
            motionMode={isHidden || isQuiet ? "still" : "daily"}
            status={status}
            ring={false}
            size={compact ? 68 : 114}
            name={agent.name}
          />
          <span className="perch-shadow" aria-hidden="true" />
          {unreadChat > 0 && <i className={`perch-float-dot tnum${compact ? "" : " trip-collapsed-unread"}`}>{unreadChat}</i>}
        </button>
      </div>
    </div>
  );
}
