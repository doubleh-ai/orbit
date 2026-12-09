import { useEffect, type RefObject } from "react";

export function isInsideHorizontalScroller(target: EventTarget | null): boolean {
  let node = target instanceof HTMLElement ? target : null;
  while (node && node !== document.body) {
    if (
      node.hasAttribute("data-no-swipe") ||
      node.classList.contains("route-canvas-stage") ||
      (node.tagName === "INPUT" && (node as HTMLInputElement).type === "range")
    ) {
      return true;
    }
    const ox = window.getComputedStyle(node).overflowX;
    if ((ox === "auto" || ox === "scroll") && node.scrollWidth > node.clientWidth + 4 && node.scrollLeft > 2) {
      return true;
    }
    node = node.parentElement;
  }
  return false;
}

export function useSwipeDismiss(
  ref: RefObject<HTMLElement | null>,
  options: {
    enabled?: boolean;
    interactive?: boolean;
    edgeOnly?: boolean;
    onDismiss: () => void;
  },
) {
  const { enabled = true, interactive = false, edgeOnly = false, onDismiss } = options;

  useEffect(() => {
    if (!enabled) return;
    const el = ref.current;
    if (!el) return;

    let tracking = false;
    let locked: "none" | "horizontal" | "vertical" = "none";
    let startX = 0;
    let startY = 0;
    let startTime = 0;
    let lastDx = 0;

    const resetTransform = (animate: boolean) => {
      if (!interactive) return;
      if (animate) {
        el.style.transition = "transform 180ms cubic-bezier(0.22, 1, 0.36, 1)";
        el.style.transform = "";
        window.setTimeout(() => {
          el.style.transition = "";
        }, 190);
      } else {
        el.style.transition = "";
        el.style.transform = "";
      }
    };

    const onTouchStart = (e: TouchEvent) => {
      if (e.touches.length !== 1) return;
      const touch = e.touches[0];
      if (edgeOnly && touch.clientX > 44) return;
      if (!edgeOnly && touch.clientX > window.innerWidth * 0.88) return;
      if (isInsideHorizontalScroller(e.target)) return;
      tracking = true;
      locked = "none";
      startX = touch.clientX;
      startY = touch.clientY;
      startTime = Date.now();
      lastDx = 0;
    };

    const onTouchMove = (e: TouchEvent) => {
      if (!tracking || e.touches.length !== 1) return;
      const touch = e.touches[0];
      const dx = touch.clientX - startX;
      const dy = touch.clientY - startY;
      if (locked === "none") {
        if (Math.abs(dx) < 10 && Math.abs(dy) < 10) return;
        if (dx > 0 && dx > Math.abs(dy) * 1.45) {
          locked = "horizontal";
        } else {
          locked = "vertical";
          tracking = false;
          return;
        }
      }
      if (locked === "horizontal") {
        if (e.cancelable) e.preventDefault();
        e.stopPropagation();
        lastDx = Math.max(0, dx);
        if (interactive) {
          el.style.transition = "none";
          el.style.transform = `translate3d(${lastDx}px, 0, 0)`;
        }
      }
    };

    const onTouchEnd = () => {
      if (!tracking) return;
      tracking = false;
      if (locked !== "horizontal") return;
      const elapsed = Math.max(1, Date.now() - startTime);
      const velocity = lastDx / elapsed;
      const shouldDismiss = lastDx >= 72 || (lastDx >= 36 && velocity >= 0.45);
      if (shouldDismiss) {
        if (interactive) {
          el.style.transition = "transform 160ms ease-out";
          el.style.transform = "translate3d(104%, 0, 0)";
          window.setTimeout(() => {
            el.style.transition = "";
            el.style.transform = "";
            onDismiss();
          }, 155);
        } else {
          onDismiss();
        }
      } else {
        resetTransform(true);
      }
    };

    const onTouchCancel = () => {
      if (!tracking) return;
      tracking = false;
      resetTransform(true);
    };

    el.addEventListener("touchstart", onTouchStart, { passive: true });
    el.addEventListener("touchmove", onTouchMove, { passive: false });
    el.addEventListener("touchend", onTouchEnd, { passive: true });
    el.addEventListener("touchcancel", onTouchCancel, { passive: true });
    return () => {
      el.removeEventListener("touchstart", onTouchStart);
      el.removeEventListener("touchmove", onTouchMove);
      el.removeEventListener("touchend", onTouchEnd);
      el.removeEventListener("touchcancel", onTouchCancel);
      el.style.transition = "";
      el.style.transform = "";
    };
  }, [ref, enabled, interactive, edgeOnly, onDismiss]);
}
