import { useEffect, useState, type ImgHTMLAttributes, type Ref } from "react";
import { PawPrint } from "lucide-react";

// A missing illustration can fall back to the other view of the same animal.
export function storySources(animal: string, variant: "full" | "bust") {
  if (!/^[a-z0-9]+$/.test(animal)) return [];
  const base = "/companions/ink/" + animal + "/";
  const full = base + "body.webp", face = base + "portrait.webp";
  return variant === "full" ? [full, face] : [face, full];
}

type Props = Omit<ImgHTMLAttributes<HTMLImageElement>, "src" | "onError"> & {
  sources: string[];
  imageRef?: Ref<HTMLImageElement>;
};

export function CompanionArtwork({ sources, imageRef, ...attrs }: Props) {
  const [failed, setFailed] = useState<string[]>([]);
  useEffect(() => {
    if (!failed.length) return;
    const retry = () => setFailed([]);
    window.addEventListener("online", retry);
    return () => window.removeEventListener("online", retry);
  }, [failed.length]);
  const src = sources.find(url => !failed.includes(url));
  if (!src) return <span className="companion-unavailable" role={attrs.alt ? "img" : undefined} aria-label={attrs.alt || undefined}>
    <PawPrint aria-hidden="true" strokeWidth={1.6} />
  </span>;
  return <img {...attrs} ref={imageRef} alt={attrs.alt || ""} src={src} draggable={false} data-fallback={src !== sources[0]}
    onError={() => setFailed(prev => prev.includes(src) ? prev : [...prev, src])} />;
}
