import { useEffect, useLayoutEffect, useRef, useState, type CSSProperties, type KeyboardEvent, type ReactNode } from "react";
import { createPortal } from "react-dom";
import { CalendarDays } from "lucide-react";
import { CheckIcon, ChevronDownIcon, CloseIcon } from "./components/Icons";
import { useSwipeDismiss } from "./swipeBack";

export interface SelectOption {
  value: string;
  label: string;
}

export function Select({
  value,
  defaultValue,
  options,
  onChange,
  name,
  ariaLabel,
  disabled = false,
  variant = "default",
}: {
  value?: string;
  defaultValue?: string;
  options: SelectOption[];
  onChange?: (value: string) => void;
  name?: string;
  ariaLabel?: string;
  disabled?: boolean;
  variant?: "default" | "inline";
}) {
  const [inner, setInner] = useState(defaultValue ?? options[0]?.value ?? "");
  const [open, setOpen] = useState(false);
  const [activeIdx, setActiveIdx] = useState(0);
  const [menuStyle, setMenuStyle] = useState<CSSProperties>({});
  const btnRef = useRef<HTMLButtonElement>(null);
  const menuRef = useRef<HTMLDivElement>(null);

  const cur = value !== undefined ? value : inner;
  const currentIdx = Math.max(0, options.findIndex((o) => o.value === cur));
  const current = options[currentIdx] ?? options[0];

  function positionMenu() {
    const el = btnRef.current;
    if (!el) return;
    const rect = el.getBoundingClientRect();
    const vw = window.innerWidth;
    const vh = window.innerHeight;
    const minW = variant === "inline" ? 210 : rect.width;
    const width = Math.min(Math.max(rect.width, minW), vw - 24);
    const left = Math.min(Math.max(12, rect.left), vw - width - 12);
    const spaceBelow = vh - rect.bottom - 18;
    const spaceAbove = rect.top - 18;
    const preferredHeight = Math.min(264, options.length * 35 + 10);
    const openUp = spaceBelow < preferredHeight && spaceAbove > spaceBelow;
    const maxHeight = Math.max(0, Math.min(264, openUp ? spaceAbove : spaceBelow));
    setMenuStyle(
      openUp
        ? { left, bottom: vh - rect.top + 6, width, maxHeight }
        : { left, top: rect.bottom + 6, width, maxHeight },
    );
  }

  function openMenu() {
    setActiveIdx(currentIdx);
    positionMenu();
    setOpen(true);
  }

  function pick(nextVal: string) {
    if (value === undefined) setInner(nextVal);
    onChange?.(nextVal);
    setOpen(false);
    btnRef.current?.focus();
  }

  useEffect(() => {
    if (!open) return;
    positionMenu();
    const onPointer = (ev: PointerEvent) => {
      const target = ev.target as Node | null;
      if (btnRef.current?.contains(target) || menuRef.current?.contains(target)) return;
      setOpen(false);
    };
    const onKey = (ev: globalThis.KeyboardEvent) => {
      if (ev.key === "Escape") {
        ev.preventDefault();
        setOpen(false);
        btnRef.current?.focus();
      }
    };
    const onResize = () => setOpen(false);
    const onScroll = (ev: Event) => {
      if (menuRef.current?.contains(ev.target as Node)) return;
      setOpen(false);
    };
    window.addEventListener("pointerdown", onPointer, true);
    window.addEventListener("keydown", onKey);
    window.addEventListener("resize", onResize);
    window.addEventListener("scroll", onScroll, true);
    return () => {
      window.removeEventListener("pointerdown", onPointer, true);
      window.removeEventListener("keydown", onKey);
      window.removeEventListener("resize", onResize);
      window.removeEventListener("scroll", onScroll, true);
    };
  }, [open, variant, options.length]);

  useEffect(() => {
    if (!open || !menuRef.current) return;
    const el = menuRef.current.querySelector<HTMLElement>(`[data-idx="${activeIdx}"]`);
    if (!el) return;
    const menu = menuRef.current;
    const option = el.getBoundingClientRect();
    const bounds = menu.getBoundingClientRect();
    if (option.top < bounds.top) menu.scrollTop -= bounds.top - option.top;
    if (option.bottom > bounds.bottom) menu.scrollTop += option.bottom - bounds.bottom;
  }, [open, activeIdx]);

  function onBtnKeyDown(e: KeyboardEvent<HTMLButtonElement>) {
    if (e.key === "ArrowDown") {
      e.preventDefault();
      if (!open) openMenu();
      else setActiveIdx((i) => Math.min(options.length - 1, i + 1));
    } else if (e.key === "ArrowUp") {
      e.preventDefault();
      if (!open) openMenu();
      else setActiveIdx((i) => Math.max(0, i - 1));
    } else if (e.key === "Enter" || e.key === " ") {
      e.preventDefault();
      if (!open) openMenu();
      else if (options[activeIdx]) pick(options[activeIdx].value);
    } else if (e.key === "Tab" && open) {
      setOpen(false);
    }
  }

  return (
    <>
      {name && <input type="hidden" name={name} value={current?.value ?? ""} />}
      <button
        ref={btnRef}
        type="button"
        className={variant === "inline" ? "select-btn inline" : "select-btn"}
        aria-haspopup="listbox"
        aria-expanded={open}
        aria-label={ariaLabel}
        disabled={disabled || options.length === 0}
        onClick={() => (open ? setOpen(false) : openMenu())}
        onKeyDown={onBtnKeyDown}
      >
        <span className="select-label">{current?.label ?? ""}</span>
        <span className="select-chev"><ChevronDownIcon size={14} /></span>
      </button>
      {open && createPortal(
        <div
          ref={menuRef}
          role="listbox"
          className="select-menu"
          style={menuStyle}
          aria-label={ariaLabel}
          onMouseDown={(e) => e.stopPropagation()}
          onClick={(e) => e.stopPropagation()}
        >
          {options.map((o, idx) => (
            <button
              key={o.value}
              type="button"
              role="option"
              data-idx={idx}
              className="select-opt"
              aria-selected={o.value === cur}
              tabIndex={-1}
              data-active={idx === activeIdx}
              onMouseEnter={() => setActiveIdx(idx)}
              onClick={(e) => {
                e.preventDefault();
                e.stopPropagation();
                pick(o.value);
              }}
            >
              <span>{o.label}</span>
              {o.value === cur && <CheckIcon size={14} />}
            </button>
          ))}
        </div>,
        document.body,
      )}
    </>
  );
}

export function Seg<T extends string>({ value, options, onChange, label }: {
  value: T; options: { id: T; label: string; shortLabel?: string }[]; onChange: (id: T) => void; label?: string;
}) {
  const segRef = useRef<HTMLDivElement>(null);
  const [ind, setInd] = useState<{ x: number; w: number } | null>(null);
  const [ready, setReady] = useState(false);

  // Sliding active indicator: measure the active tab and glide a single pill under it.
  useLayoutEffect(() => {
    const el = segRef.current;
    if (!el) return;
    const measure = () => {
      const on = el.querySelector<HTMLElement>("button.is-on");
      if (!on) { setInd(null); return; }
      const next = { x: on.offsetLeft, w: on.offsetWidth };
      setInd((prev) => (prev && prev.x === next.x && prev.w === next.w ? prev : next));
    };
    measure();
    const ro = typeof ResizeObserver !== "undefined" ? new ResizeObserver(measure) : null;
    if (ro) {
      ro.observe(el);
      el.querySelectorAll("button").forEach((btn) => ro.observe(btn));
    }
    return () => ro?.disconnect();
  }, [value, options.length]);

  useEffect(() => {
    if (!ind || ready) return;
    const id = requestAnimationFrame(() => setReady(true));
    return () => cancelAnimationFrame(id);
  }, [ind, ready]);

  const style = ind ? ({ "--seg-x": `${ind.x}px`, "--seg-w": `${ind.w}px` } as CSSProperties) : undefined;
  return (
    <div ref={segRef} className="seg" role="tablist" aria-label={label} data-ind={ind ? "" : undefined} data-ready={ready || undefined} style={style}>
      {ind && <i className="seg-ind" aria-hidden="true" />}
      {options.map((o) => (
        <button key={o.id} type="button" role="tab" aria-selected={value === o.id} aria-label={o.shortLabel ? o.label : undefined} className={value === o.id ? "is-on" : ""} onClick={() => onChange(o.id)}>
          {o.shortLabel ? <><span className="seg-label">{o.label}</span><span className="seg-label-short">{o.shortLabel}</span></> : o.label}
        </button>
      ))}
    </div>
  );
}

export function useModalFocus(onClose: () => void) {
  const modalRef = useRef<HTMLDivElement>(null);
  const closeRef = useRef(onClose);
  const previousFocus = useRef(document.activeElement);

  useEffect(() => { closeRef.current = onClose; }, [onClose]);
  useEffect(() => {
    const modal = modalRef.current;
    const previous = previousFocus.current;
    if (!modal) return;

    const focusable = () => Array.from(modal.querySelectorAll<HTMLElement>(
      'button, input:not([type="hidden"]), textarea, a[href], [tabindex]',
    )).filter((element) => element.tabIndex >= 0 && !element.matches(":disabled") && element.getClientRects().length);
    if (!modal.contains(document.activeElement)) {
      // Dialogs that opt in with tabIndex={-1} take focus themselves (keyboard shortcuts work, no stray focus ring).
      if (modal.getAttribute("tabindex") === "-1") modal.focus({ preventScroll: true });
      else focusable()[0]?.focus({ preventScroll: true });
    }

    function handleKey(event: globalThis.KeyboardEvent) {
      if (event.defaultPrevented || !modal) return;
      const active = document.activeElement;
      const inside = modal.contains(active);
      const modals = document.querySelectorAll(".modal");
      const isTopModal = modals[modals.length - 1] === modal;
      const bodyFallback = isTopModal && (!active || active === document.body || active === document.documentElement);
      if (event.key === "Escape" && (inside || bodyFallback) && !modal.querySelector('.select-btn[aria-expanded="true"]')) {
        event.preventDefault();
        closeRef.current();
      }
      if (event.key !== "Tab" || !inside) return;
      const elements = focusable();
      const first = elements[0];
      const last = elements[elements.length - 1];
      if (event.shiftKey && (active === first || active === modal)) {
        event.preventDefault();
        last?.focus();
      } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault();
        first?.focus();
      }
    }
    window.addEventListener("keydown", handleKey);
    return () => {
      window.removeEventListener("keydown", handleKey);
      if (previous instanceof HTMLElement && previous.isConnected) previous.focus({ preventScroll: true });
    };
  }, []);

  return modalRef;
}

export function Modal({ title, onClose, children, closeLabel }: { title: string; onClose: () => void; children: ReactNode; closeLabel: string }) {
  const modal = useModalFocus(onClose);
  useSwipeDismiss(modal, { enabled: true, interactive: true, onDismiss: onClose });
  return createPortal(
    <div className="scrim" onMouseDown={onClose}>
      <div ref={modal} className="modal" role="dialog" aria-modal="true" tabIndex={-1} aria-label={title} onMouseDown={(e) => e.stopPropagation()}>
        <div className="modal-hd">
          <h2>{title}</h2>
          <button type="button" className="icon-btn" onClick={onClose} aria-label={closeLabel}><CloseIcon size={18} /></button>
        </div>
        {children}
      </div>
    </div>, document.body,
  );
}

export function Empty({ children }: { children: ReactNode }) {
  return <div className="empty">{children}</div>;
}

/** Premium toggle switch backed by a native checkbox (keeps forms, labels and automation working). */
export function Switch({ checked, onChange, label, disabled = false }: {
  checked: boolean; onChange: (next: boolean) => void; label: string; disabled?: boolean;
}) {
  return (
    <span className="switch-ctl" data-on={checked || undefined} data-disabled={disabled || undefined}>
      <input
        type="checkbox"
        role="switch"
        checked={checked}
        disabled={disabled}
        aria-label={label}
        aria-checked={checked}
        onChange={(event) => onChange(event.target.checked)}
      />
      <span className="switch-track" aria-hidden="true"><span className="switch-knob" /></span>
    </span>
  );
}

export function TzDot({ state }: { state: "work" | "evening" | "quiet" }) {
  return <span className="tz-dot" data-state={state} aria-hidden="true" />;
}

/**
 * Styled date pill: formatted date + calendar glyph over a transparent native date input,
 * so the platform picker (iOS wheel, Android, desktop popover) and form automation keep working.
 */
export function DatePill({
  value,
  onChange,
  ariaLabel,
  placeholder,
  locale,
  readOnly = false,
  name,
  className,
}: {
  value: string;
  onChange?: (next: string) => void;
  ariaLabel: string;
  placeholder: string;
  locale: "zh" | "en";
  readOnly?: boolean;
  name?: string;
  className?: string;
}) {
  let label = placeholder;
  if (value) {
    try {
      const d = new Date(`${value}T00:00:00Z`);
      const sameYear = d.getUTCFullYear() === new Date().getFullYear();
      label = new Intl.DateTimeFormat(locale === "zh" ? "zh-CN" : "en-US", {
        timeZone: "UTC",
        month: "short",
        day: "numeric",
        weekday: "short",
        ...(sameYear ? {} : { year: "numeric" }),
      }).format(d);
    } catch {
      label = value;
    }
  }
  return (
    <span className={`date-pill${className ? ` ${className}` : ""}`} data-empty={!value || undefined} data-readonly={readOnly || undefined}>
      <CalendarDays size={14} strokeWidth={1.75} aria-hidden="true" />
      <span className="date-pill-label tnum">{label}</span>
      <input
        type="date"
        name={name}
        value={value}
        aria-label={ariaLabel}
        disabled={readOnly}
        onClick={(event) => {
          const el = event.currentTarget as HTMLInputElement & { showPicker?: () => void };
          try { el.showPicker?.(); } catch { /* picker may already be open or unsupported */ }
        }}
        onChange={(event) => onChange?.(event.target.value)}
      />
    </span>
  );
}

/** Ease-out number tween for KPI values (respects Reduce Motion). */
export function useCountUp(target: number, { duration = 560, fromZero = true }: { duration?: number; fromZero?: boolean } = {}): number {
  const reduce = typeof window !== "undefined" && typeof window.matchMedia === "function" && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  const [value, setValue] = useState(() => (fromZero && !reduce ? 0 : target));
  const prev = useRef(fromZero && !reduce ? 0 : target);
  useEffect(() => {
    const from = prev.current;
    prev.current = target;
    if (reduce || from === target) {
      setValue(target);
      return;
    }
    let raf = 0;
    const start = performance.now();
    const step = (now: number) => {
      const p = Math.min(1, (now - start) / duration);
      const eased = 1 - Math.pow(1 - p, 3);
      setValue(from + (target - from) * eased);
      if (p < 1) raf = requestAnimationFrame(step);
    };
    raf = requestAnimationFrame(step);
    return () => cancelAnimationFrame(raf);
  }, [target, duration, reduce]);
  return value;
}
