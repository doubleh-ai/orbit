interface Props {
  url: string;
  name: string;
  size?: number;
  status?: "working" | "idle" | "resting" | "focus" | "celebrate";
  ring?: boolean;
}

/** Prism Studio animal portrait inside an optical medallion. Single swap point for future animated companions. */
export function MascotAvatar({ url, name, size = 40, status = "idle", ring = true }: Props) {
  return (
    <span className="mascot" data-status={status} data-ring={ring} style={{ width: size, height: size }}>
      <img src={url} alt={name} width={size} height={size} loading="lazy" draggable={false} />
      {status === "resting" && <i className="mascot-badge" aria-hidden="true">zZ</i>}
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
