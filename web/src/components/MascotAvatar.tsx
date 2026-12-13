import { Activity, Clock, Compass, Layers, Plane, Radar, Terminal } from "lucide-react";
import { useLayoutEffect, useRef, useState, type ImgHTMLAttributes, type ReactNode } from "react";
import { CompanionArtwork, legacyPortrait, storySources } from "./CompanionArtwork";
import { CompanionMotion, companionMotionPortraitUrl, getCompanionMotion, type CompanionMotionMode } from "./CompanionMotion";
import { useCompanionEdition } from "../companionEdition";
import { animateInk, hasInkMotion } from "../inkMotion";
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
  motionMode?: CompanionMotionMode;
}

const URL_PATTERN = /(?:bust|full_(?:sit|work|rest))_(cel|matte|print|planar)_([a-z0-9]+)\.(?:webp|png)/i;
const MOTION_PORTRAIT_PATTERN = /\/companions\/motion\/([a-z0-9]+)\/v1\/portrait\.webp(?:[?#]|$)/;

const STORY_PATTERN = /\/companions\/ink\/([a-z0-9]+)\/(?:portrait|body)\.webp(?:[?#]|$)/;

function animalFromUrl(url?: string) {
  const motion = url?.match(MOTION_PORTRAIT_PATTERN)?.[1];
  if (motion && getCompanionMotion(motion)?.portrait) return motion;
  return url?.match(STORY_PATTERN)?.[1] ?? url?.match(URL_PATTERN)?.[2].toLowerCase();
}

export function CompanionThumbnail({ animal, ...props }: Omit<ImgHTMLAttributes<HTMLImageElement>, "src" | "onError"> & { animal: string }) {
  const edition = useCompanionEdition();
  const sources = edition === "story" ? storySources(animal, "bust")
    : [companionMotionPortraitUrl(animal) ?? legacyPortrait(animal), legacyPortrait(animal)];
  return <span className="companion-portrait" data-animal={animal} data-edition={edition}>
    <CompanionArtwork {...props} key={edition + animal} sources={sources} />
  </span>;
}

function LegacyFigure({ animal, children }: { animal: string; children: ReactNode }) {
  const host = useRef<HTMLSpanElement>(null);
  const [fallback, setFallback] = useState(false);
  useLayoutEffect(() => {
    const el = host.current?.querySelector("dh-companion");
    const img = el?.shadowRoot?.querySelector("img");
    if (!img) { setFallback(true); return; }
    const fail = () => setFallback(true);
    img.addEventListener("error", fail);
    if (img.src && img.complete && !img.naturalWidth) fail();
    return () => img.removeEventListener("error", fail);
  }, []);
  return <span className="companion-legacy" ref={host}>
    {fallback ? <CompanionArtwork sources={["/companions/cutouts/medallion/full_sit_cel_" + animal + ".webp", legacyPortrait(animal)]} /> : children}
  </span>;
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

function InkFigure({ animal, daily }: { animal: string; daily: boolean }) {
  const layer = useRef<HTMLCanvasElement>(null);
  const [image, setImage] = useState<HTMLImageElement | null>(null);
  useLayoutEffect(() => {
    const canvas = layer.current;
    if (canvas && image) return animateInk(animal, canvas, image, daily);
  }, [animal, daily, image]);
  return <>
    <CompanionArtwork alt="" imageRef={setImage} sources={storySources(animal, "full")} />
    <canvas aria-hidden="true" hidden ref={layer} />
  </>;
}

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
  motionMode,
}: Props) {
  const skin = useSkin();
  const edition = useCompanionEdition();
  const resolvedAnimal = animal || animalFromUrl(url);
  if (skin === "minimal" || !resolvedAnimal) {
    const seat = resolveSeatKey(name, animal, url);
    return (
      <span
        className="mascot-minimal"
        data-seat={seat}
        data-status={status}
        style={{ width: size, height: size }}
        role="img"
        aria-label={name}
        title={name}
      >
        <SeatMinimalIcon seat={seat} size={size} />
      </span>
    );
  }
  if (edition === "story") {
    const animate = shape === "floating" && motionMode && motionMode !== "still"
      && status !== "resting" && status !== "focus" && hasInkMotion(resolvedAnimal);
    return <span className="mascot-host story-avatar" data-edition={edition} data-animal={resolvedAnimal}
      data-status={status} data-shape={shape} data-ring={ring}
      style={{ width: size, height: motionMode === "closeup" ? undefined : size }} role="img" aria-label={name} title={name}>
      {variant === "bust" ? <CompanionThumbnail animal={resolvedAnimal} alt="" width={size} height={size} />
        : animate ? <InkFigure key={resolvedAnimal} animal={resolvedAnimal} daily={motionMode === "daily"} />
        : <CompanionArtwork key={edition + resolvedAnimal} sources={storySources(resolvedAnimal, "full")} />}
    </span>;
  }
  const motion = getCompanionMotion(resolvedAnimal);
  const resolvedStyle: ArtStyle = "cel";
  const resolvedVariant: CompanionVariant = variant;
  const dhState = status === "resting" || status === "focus" ? "focus_dnd" : status;
  if (resolvedVariant === "full" && motion && (motionMode || resolvedAnimal === "westie" || resolvedAnimal === "schnauzer" || pose === "sit")) {
    return <span className="mascot-host motion-avatar" data-edition={edition} data-animal={resolvedAnimal} data-motion-frame={shape === "floating" ? motion.frame : undefined}
      data-status={status} data-shape={shape} data-ring={ring}
      style={{ width: size, height: motionMode === "closeup" ? undefined : size }} role="img" aria-label={name} title={name}>
      <CompanionMotion key={resolvedAnimal} animal={resolvedAnimal} motion={motion} medallion={shape === "medallion"}
        mode={dhState === "focus_dnd" ? "still" : motionMode ?? "still"} />
    </span>;
  }
  if (resolvedVariant === "bust" || shape === "medallion") {
    return <span className="mascot-host motion-avatar" data-edition={edition} data-animal={resolvedAnimal} data-status={status} data-shape={shape} data-ring={ring}
      style={{ width: size, height: size }} role="img" aria-label={name} title={name}>
      {resolvedVariant === "bust" ? <CompanionThumbnail animal={resolvedAnimal} alt="" width={size} height={size} />
        : <CompanionArtwork key={edition + resolvedAnimal} sources={["/companions/cutouts/medallion/full_sit_cel_" + resolvedAnimal + ".webp", legacyPortrait(resolvedAnimal)]} />}
    </span>;
  }
  return (
    <span className="mascot-host" data-edition={edition} data-animal={resolvedAnimal} data-status={status} data-shape={shape} style={{ width: size, height: size }}>
      <LegacyFigure animal={resolvedAnimal} key={resolvedAnimal + ":" + pose}>
        <dh-companion
          animal={resolvedAnimal}
          art-style={resolvedStyle}
          variant={resolvedVariant}
          pose={pose}
          shape={shape}
          state={dhState}
          size={size}
          ring={ring ? "true" : "false"}
          engine={engine ?? "rig"}
          asset-base="/companions"
          aria-label={name}
          title={name}
        />
      </LegacyFigure>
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
