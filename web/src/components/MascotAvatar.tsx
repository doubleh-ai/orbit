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
  return `/companions/cutouts/medallion/bust_cel_${animalId}.webp`;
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
    const fontSize = Math.max(10, Math.round(size * 0.4));
    return (
      <span
        className="mascot-minimal"
        data-status={status}
        style={{ width: size, height: size, fontSize }}
        aria-label={name}
        title={name}
      >
        {name.slice(0, 1).toUpperCase()}
      </span>
    );
  }
  const parsed = parseCompanionFromUrl(url);
  const resolvedAnimal = animal ?? parsed.animal;
  const resolvedStyle: ArtStyle = "cel";
  const resolvedVariant: CompanionVariant = variant;
  const dhState = status === "resting" || status === "focus" ? "focus_dnd" : status;
  const effectiveEngine: EngineMode = engine ?? (resolvedVariant === "full" || size >= 36 ? "rig" : "static");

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
