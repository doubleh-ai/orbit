import { Activity, Clock, Compass, Layers, Plane, Radar, Terminal } from "lucide-react";
import { useSkin } from "../skin";
import type { DhCompanionAttributes } from "../vendor/dh-companion/react";
import type { ArtStyle, CompanionPose, CompanionVariant, ContainerShape, EngineMode } from "../vendor/dh-companion/types";

declare global {
  namespace JSX {
    interface IntrinsicElements {
      "dh-companion": DhCompanionAttributes & { key?: string | number };
    }
  }
}

export type MascotStatus = "working" | "idle" | "resting" | "focus" | "celebrate" | "travel_shield";

interface Props {
  url?: string;
  animal?: string;
  artStyle?: ArtStyle;
  variant?: CompanionVariant;
  pose?: CompanionPose;
  shape?: ContainerShape;
  engine?: EngineMode;
  name: string;
  size?: number;
  status?: MascotStatus;
  ring?: boolean;
}

const URL_PATTERN = /(?:bust|full_(?:sit|work|rest))_(cel|matte|print|planar)_([a-z0-9]+)\.(?:webp|png)/i;

function parseCompanionFromUrl(url?: string): { animal: string; artStyle: ArtStyle } {
  if (url) {
    const m = url.match(URL_PATTERN);
    if (m) {
      const style = m[1].toLowerCase() as ArtStyle;
      const animal = m[2].toLowerCase();
      return { animal, artStyle: animal === "iggy" ? "cel" : style };
    }
  }
  return { animal: "aby", artStyle: "cel" };
}

export function companionThumbUrl(animalId: string, _style = "cel"): string {
  const ext = animalId === "schnauzer" || animalId === "westie" ? "png" : "webp";
  return `/companions/cutouts/medallion/bust_cel_${animalId}.${ext}`;
}

function resolveSeatKey(name: string, animal?: string, url?: string): string {
  const n = (name || "").trim().toLowerCase();
  if (n.includes("navi")) return "navi";
  if (n.includes("tempo")) return "tempo";
  if (n.includes("forge")) return "forge";
  if (n.includes("roam")) return "roam";
  if (n.includes("scout")) return "scout";
  if (n.includes("iggy")) return "iggy";
  const a = (animal || url || "").toLowerCase();
  if (a.includes("devon")) return "navi";
  if (a.includes("bluegold")) return "tempo";
  if (a.includes("cheetah")) return "forge";
  if (a.includes("bengal")) return "roam";
  if (a.includes("aby")) return "scout";
  if (a.includes("iggy")) return "iggy";
  return "default";
}

function SeatMinimalIcon({ seat, size }: { seat: string; size: number }) {
  const iconSize = Math.max(11, Math.round(size * 0.48));
  const props = { size: iconSize, strokeWidth: 1.85, "aria-hidden": true as const };
  switch (seat) {
    case "navi": return <Compass {...props} />;
    case "tempo": return <Clock {...props} />;
    case "forge": return <Terminal {...props} />;
    case "roam": return <Plane {...props} />;
    case "scout": return <Radar {...props} />;
    case "iggy": return <Activity {...props} />;
    default: return <Layers {...props} />;
  }
}

/** Live animated companion powered by doubleh-companions (<dh-companion>). */
export function MascotAvatar({
  url,
  animal,
  artStyle: _artStyle,
  variant = "bust",
  pose = "auto",
  shape = "medallion",
  engine,
  name,
  size = 40,
  status = "idle",
  ring = true,
}: Props) {
  const skin = useSkin();
  if (skin === "minimal") {
    const seat = resolveSeatKey(name, animal, url);
    return (
      <span
        className="mascot-minimal"
        data-seat={seat}
        data-status={status}
        style={{ width: size, height: size }}
        aria-label={name}
        title={name}
      >
        <SeatMinimalIcon seat={seat} size={size} />
      </span>
    );
  }
  const parsed = parseCompanionFromUrl(url);
  const resolvedAnimal = animal ?? parsed.animal;
  const resolvedStyle: ArtStyle = "cel";
  const resolvedVariant: CompanionVariant = variant;
  const dhState = status === "resting" || status === "focus" ? "focus_dnd" : status;
  // These new illustrations have no calibrated facial rig yet; the static
  // renderer still supplies a gentle float without moving the wrong features.
  const effectiveEngine: EngineMode = resolvedAnimal === "schnauzer" || resolvedAnimal === "westie"
    ? "static" : engine ?? (resolvedVariant === "full" || size >= 36 ? "rig" : "static");

  return (
    <span className="mascot-host" data-status={status} data-shape={shape} style={{ width: size, height: size }}>
      <dh-companion
        animal={resolvedAnimal}
        art-style={resolvedStyle}
        variant={resolvedVariant}
        pose={pose}
        shape={shape}
        state={dhState}
        size={size}
        ring={ring ? "true" : "false"}
        engine={effectiveEngine}
        asset-base="/companions"
        aria-label={name}
        title={name}
      />
    </span>
  );
}

export function Monogram({ name, size = 28 }: { name: string; size?: number }) {
  return (
    <span className="monogram" style={{ width: size, height: size, fontSize: Math.round(size * 0.42) }} aria-hidden="true">
      {name.slice(0, 1).toUpperCase()}
    </span>
  );
}
