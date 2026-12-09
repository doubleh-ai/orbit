import { useEffect, useRef, useState } from "react";
import { Maximize2, MessageSquare, Minimize2, Sparkles } from "lucide-react";
import { useSkin } from "../skin";
import type { Agent, Cabin } from "../types";
import type { ArtStyle } from "../vendor/dh-companion/types";
import { MascotAvatar } from "./MascotAvatar";
import "../styles/companion-perch.css";

interface Props {
  agent: Agent;
  cabin: Cabin;
  pending: number;
  unreadChat?: number;
  isQuiet: boolean;
  dockOpen: boolean;
  overlayOpen?: boolean;
  onOpenDock: () => void;
  t: (key: string, vars?: Record<string, string | number>) => string;
}

const COMPACT_MQ = "(max-width: 767px)";

export function CompanionPerch({ agent, cabin, pending, unreadChat = 0, isQuiet, dockOpen, overlayOpen = false, onOpenDock, t }: Props) {
  const skin = useSkin();
  const [celebrating, setCelebrating] = useState(false);
  const [patted, setPatted] = useState(false);
  const [compact, setCompact] = useState(() => {
    try {
      const saved = localStorage.getItem("orbit.perch.compact");
      if (saved === "1") return true;
      if (saved === "0") return false;
    } catch {
      /* ignore storage error */
    }
    return typeof window !== "undefined" && window.matchMedia(COMPACT_MQ).matches;
  });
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
    const mq = window.matchMedia(COMPACT_MQ);
    const onMqChange = () => {
      try {
        const saved = localStorage.getItem("orbit.perch.compact");
        if (saved === "1" || saved === "0") return;
      } catch {
        /* ignore */
      }
      setCompact(mq.matches);
    };
    mq.addEventListener("change", onMqChange);
    return () => {
      mq.removeEventListener("change", onMqChange);
      window.clearTimeout(celebrateTimer.current);
      window.clearTimeout(patTimer.current);
    };
  }, []);

  function triggerPat() {
    window.clearTimeout(celebrateTimer.current);
    window.clearTimeout(patTimer.current);
    setCelebrating(true);
    setPatted(true);
    celebrateTimer.current = window.setTimeout(() => setCelebrating(false), 1550);
    patTimer.current = window.setTimeout(() => setPatted(false), 2600);
  }

  function toggleCompact() {
    setCompact((cur) => {
      const next = !cur;
      try {
        localStorage.setItem("orbit.perch.compact", next ? "1" : "0");
      } catch {
        /* ignore storage error */
      }
      return next;
    });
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
      className="companion-perch"
      data-hidden={isHidden}
      data-compact={compact}
      aria-hidden={isHidden}
    >
      {!compact && (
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
                title={t("perchPat")}
                aria-label={t("perchPat")}
              >
                <Sparkles size={13} strokeWidth={1.65} aria-hidden="true" />
              </button>
              <button
                type="button"
                className="perch-mini-btn"
                onClick={toggleCompact}
                title={t("perchMinimize")}
                aria-label={t("perchMinimize")}
              >
                <Minimize2 size={12} strokeWidth={1.65} aria-hidden="true" />
              </button>
            </div>
          </div>
          <button type="button" className="perch-whisper" onClick={onOpenDock}>
            {whisper}
          </button>
        </div>
      )}

      <div className="perch-figure-wrap">
        {compact && (
          <button
            type="button"
            className="perch-expand-btn"
            onClick={toggleCompact}
            title={t("perchExpand")}
            aria-label={t("perchExpand")}
          >
            <Maximize2 size={12} strokeWidth={1.65} aria-hidden="true" />
          </button>
        )}
        <button
          type="button"
          className="perch-stage"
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
            status={status}
            ring={false}
            size={compact ? 68 : 114}
            name={agent.name}
          />
          <span className="perch-shadow" aria-hidden="true" />
          {compact && unreadChat > 0 && <i className="perch-float-dot tnum">{unreadChat}</i>}
        </button>
      </div>
    </div>
  );
}
