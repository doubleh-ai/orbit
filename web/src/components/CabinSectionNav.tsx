import { useEffect, useState, type ReactNode } from "react";
import { createPortal } from "react-dom";

export function CabinSectionNav({ children }: { children: ReactNode }) {
  const [narrow, setNarrow] = useState(() => window.matchMedia("(max-width: 639px)").matches);
  useEffect(() => {
    const media = window.matchMedia("(max-width: 639px)");
    const update = () => setNarrow(media.matches);
    media.addEventListener("change", update);
    return () => media.removeEventListener("change", update);
  }, []);
  const nav = <div className="cabin-section-nav">{children}</div>;
  return narrow ? createPortal(nav, document.body) : nav;
}
