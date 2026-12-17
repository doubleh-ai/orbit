import { Activity, Clock, Compass, Layers, Plane, Radar, Terminal } from "lucide-react";
import { useLayoutEffect, useRef, useState, type ImgHTMLAttributes } from "react";
import { CompanionArtwork, storySources } from "./CompanionArtwork";
import "../styles/companion-motion.css";
import { animateInk, hasInkMotion } from "../inkMotion";
import { useSkin } from "../skin";

export type MascotStatus = "working" | "idle" | "resting" | "focus" | "celebrate" | "travel_shield";

interface Props {
  url?: string;
  animal?: string;
  variant?: "full" | "bust";
  shape?: "floating" | "medallion";
  name: string;
  size?: number;
  status?: MascotStatus;
  ring?: boolean;
  motionMode?: "still" | "daily" | "closeup";
}

const URL_PATTERN = /(?:bust|full_(?:sit|work|rest))_(cel|matte|print|planar)_([a-z0-9]+)\.(?:webp|png)/i;
const MOTION_PORTRAIT_PATTERN = /\/companions\/motion\/([a-z0-9]+)\/v1\/portrait\.webp(?:[?#]|$)/;

const STORY_PATTERN = /\/companions\/ink\/([a-z0-9]+)\/(?:portrait|body)\.webp(?:[?#]|$)/;

function animalFromUrl(url?: string) {
  // Older records can still carry cutout or motion URLs. Keep only the animal ID.
  return url?.match(STORY_PATTERN)?.[1] ?? url?.match(MOTION_PORTRAIT_PATTERN)?.[1] ?? url?.match(URL_PATTERN)?.[2].toLowerCase();
}

export function CompanionThumbnail({ animal, ...props }: Omit<ImgHTMLAttributes<HTMLImageElement>, "src" | "onError"> & { animal: string }) {
  return <span className="companion-portrait" data-animal={animal} data-edition="story">
    <CompanionArtwork {...props} key={animal} sources={storySources(animal, "bust")} />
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
  variant = "bust",
  shape = "medallion",
  name,
  size = 40,
  status = "idle",
  ring = true,
  motionMode,
}: Props) {
  const skin = useSkin();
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
  const animate = shape === "floating" && motionMode && motionMode !== "still"
    && status !== "resting" && status !== "focus" && hasInkMotion(resolvedAnimal);
  return <span className="mascot-host story-avatar" data-edition="story" data-animal={resolvedAnimal}
    data-status={status} data-shape={shape} data-ring={ring}
    style={{ width: size, height: motionMode === "closeup" ? undefined : size }} role="img" aria-label={name} title={name}>
    {variant === "bust" ? <CompanionThumbnail animal={resolvedAnimal} alt="" width={size} height={size} />
      : animate ? <InkFigure key={resolvedAnimal} animal={resolvedAnimal} daily={motionMode === "daily"} />
      : <CompanionArtwork key={resolvedAnimal} sources={storySources(resolvedAnimal, "full")} />}
  </span>;
}

export function Monogram({ name, size = 28 }: { name: string; size?: number }) {
  return (
    <span className="monogram" style={{ width: size, height: size, fontSize: Math.round(size * 0.42) }} aria-hidden="true">
      {name.slice(0, 1).toUpperCase()}
    </span>
  );
}
