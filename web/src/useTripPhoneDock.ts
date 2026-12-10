import { useEffect, useState } from "react";

type DeviceHints = {
  getHighEntropyValues: (fields: string[]) => Promise<{ model?: string; formFactors?: string[] }>;
};

const foldModel = /\bfold(?:able|\d+)?\b|\bSM-F\d{3}|\b(?:PEUM00|PGU110|PHN110|PKH110|PLP110|PLP120|CPH2671|CPH2765)\b|Find\s*N(?:\d|\b)|OnePlus\s+Open|Magic\s*V\d|Mate\s*X(?:\d|s|t|\b)|Surface\s+Duo/i;

/** Select the trip footer slot for desktop or a single-screen phone. */
export function useTripPhoneDock() {
  const [slots, setSlots] = useState<{ phone: HTMLElement | null; desktop: HTMLElement | null }>({ phone: null, desktop: null });
  useEffect(() => {
    const ua = navigator.userAgent;
    const handset = /iPhone|iPod|Android.+Mobile/i.test(ua);
    if (foldModel.test(ua)) return;
    const viewport = window.matchMedia("(max-width: 639px), (orientation: landscape) and (max-height: 500px) and (max-width: 1024px)");
    const segmented = window.matchMedia("(horizontal-viewport-segments: 2), (vertical-viewport-segments: 2), (device-posture: folded)");
    let fold = segmented.matches;
    let mounted = true;
    let ready = true;
    const update = () => {
      // Remember a reported hinge even after the browser moves onto the cover screen.
      fold ||= segmented.matches;
      if (mounted) setSlots({
        phone: ready && !fold && handset && viewport.matches && Math.min(screen.width, screen.height) < 640
          ? document.getElementById("trip-phone-dock-slot") : null,
        desktop: ready && !fold && !handset && viewport.matches ? document.getElementById("trip-desktop-dock-slot") : null,
      });
    };
    const hints = (navigator as Navigator & { userAgentData?: DeviceHints }).userAgentData;
    if (/Android/i.test(ua) && hints?.getHighEntropyValues) {
      ready = false;
      hints.getHighEntropyValues(["model", "formFactors"]).then(({ model, formFactors }) => {
        fold ||= foldModel.test(model ?? "") || (formFactors ?? []).some((f) => /foldable|tablet/i.test(f));
      }).catch(() => {}).finally(() => { ready = true; update(); });
    }
    update();
    window.addEventListener("resize", update);
    segmented.addEventListener("change", update);
    return () => {
      mounted = false;
      window.removeEventListener("resize", update);
      segmented.removeEventListener("change", update);
    };
  }, []);
  return slots;
}
