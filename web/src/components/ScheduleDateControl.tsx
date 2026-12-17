import { useEffect, useRef, useState, type PointerEvent } from "react";
import { ChevronLeft, ChevronRight } from "lucide-react";

export function ScheduleDateControl({ label, previousLabel, nextLabel, displayDate, onMove, onToday, previewLabel }: {
  label: string; previousLabel: string; nextLabel: string; displayDate: (offset: number) => string;
  onMove: (offset: number) => void; onToday: () => void; previewLabel: string;
}) {
  const [preview, setPreview] = useState<number | null>(null);
  const drag = useRef<{ id: number; start: number; delta: number; previewing: boolean } | null>(null);
  const timer = useRef<number>(0);
  const suppressClick = useRef(false);
  useEffect(() => () => window.clearTimeout(timer.current), []);

  function start(event: PointerEvent<HTMLButtonElement>) {
    if (event.button !== 0 || !event.isPrimary || drag.current) return;
    suppressClick.current = false;
    drag.current = { id: event.pointerId, start: event.clientX, delta: 0, previewing: false };
    event.currentTarget.setPointerCapture(event.pointerId);
    window.clearTimeout(timer.current);
    timer.current = window.setTimeout(() => {
      if (!drag.current) return;
      drag.current.previewing = true;
      setPreview(drag.current.delta);
    }, 350);
  }
  function move(event: PointerEvent<HTMLButtonElement>) {
    const current = drag.current;
    if (!current || current.id !== event.pointerId) return;
    const distance = event.clientX - current.start;
    current.delta = Math.abs(distance) < 12 ? 0 : Math.sign(distance) * Math.min(31, Math.max(1, Math.round(Math.abs(distance) / 36)));
    if (current.delta) current.previewing = true;
    if (current.previewing) setPreview(current.delta);
  }
  function finish(event: PointerEvent<HTMLButtonElement>, cancelled = false) {
    const current = drag.current;
    if (!current || current.id !== event.pointerId) return;
    window.clearTimeout(timer.current);
    // Only suppress the click synthesized for this gesture, never the next tap.
    suppressClick.current = cancelled || current.previewing;
    if (!cancelled && current.delta) onMove(current.delta);
    drag.current = null;
    setPreview(null);
  }
  return (
    <div className="date-nav schedule-date-control">
      <button type="button" className="btn sm ghost" aria-label={previousLabel} title={previousLabel} onClick={() => onMove(-1)}><ChevronLeft size={15} strokeWidth={1.65} /></button>
      <div className="schedule-date-drag">
        {preview !== null && <div className="schedule-date-preview" role="status" aria-label={previewLabel}>
          <span className="schedule-date-dots" aria-hidden="true"><i /><i /><i /><i /><i /></span>
          <strong className="tnum">{displayDate(preview)}</strong>
        </div>}
        <button type="button" className="btn sm schedule-date-handle" onPointerDown={start} onPointerMove={move}
          onPointerUp={(event) => finish(event)} onPointerCancel={(event) => finish(event, true)}
          onLostPointerCapture={(event) => finish(event, true)}
          onClick={(event) => { if (!suppressClick.current || event.detail === 0) onToday(); }}>
          <span className="tnum">{label}</span>
        </button>
      </div>
      <button type="button" className="btn sm ghost" aria-label={nextLabel} title={nextLabel} onClick={() => onMove(1)}><ChevronRight size={15} strokeWidth={1.65} /></button>
    </div>
  );
}
