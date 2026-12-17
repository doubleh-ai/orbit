import { useEffect, useState } from "react";
import { FileText, X } from "lucide-react";
import "./AttachmentTile.css";

type TileState = "ready" | "queued" | "paused" | "failed" | "retrying" | "uploading" | "processing" | "done";
type Props = {
  file: File;
  state: TileState;
  progress?: number;
  label: string;
  action?: string;
  onAction?: () => void;
  removeLabel?: string;
  onRemove?: () => void;
  disabled?: boolean;
  importing?: boolean;
};

// Start at noon, travel clockwise and keep the same outline at every stage.
const edge = "M34 2 H51 A15 15 0 0 1 66 17 V51 A15 15 0 0 1 51 66 H17 A15 15 0 0 1 2 51 V17 A15 15 0 0 1 17 2 Z";

export function AttachmentTile({ file, state, progress = 0, label, action, onAction,
  removeLabel, onRemove, disabled, importing }: Props) {
  const [source, setSource] = useState("");
  const pdf = file.type === "application/pdf" || /\.pdf$/i.test(file.name);
  useEffect(() => {
    if (pdf) return;
    const url = URL.createObjectURL(file);
    setSource(url);
    return () => URL.revokeObjectURL(url);
  }, [file, pdf]);

  const value = Math.min(100, Math.max(0, progress));
  const determinate = state === "uploading" && value > 0;
  const moving = state === "retrying" || state === "processing" || (state === "uploading" && !value);
  const title = action ? label + " · " + action : label;
  const content = <>
    {pdf ? <span className="attachment-document"><FileText size={19} strokeWidth={1.65} aria-hidden="true" />
      <span>{file.name}</span></span> : source && <img src={source} className={importing ? "import-shot-thumb" : undefined} alt="" draggable={false}
        onError={event => { event.currentTarget.alt = file.name; }} />}
    {state !== "ready" && <svg viewBox="0 0 68 68" className="upload-ring" aria-hidden="true" data-moving={moving || undefined}>
      <path d={edge} pathLength="100" className="upload-ring-track" />
      <path d={edge} pathLength="100" className="upload-ring-value"
        strokeDasharray={determinate ? value + " 100" : moving ? "26 74" : undefined} />
      {(determinate || moving) && <path d={edge} pathLength="100" className="upload-ring-light"
        strokeDasharray="1.3 98.7" strokeDashoffset={determinate ? 1.3 - value : undefined} />}
    </svg>}
  </>;
  const kind = importing ? "import-shot-bar" : state === "done" ? "" : "dock-upload-job";
  return <li className={"attachment-tile " + kind} data-state={state} aria-label={label} title={title}
    onMouseDown={event => {
      if (document.activeElement instanceof HTMLTextAreaElement && event.button === 0) event.preventDefault();
    }}>
    {importing && <span className="import-shot-meta dock-sr-only">
      <strong>{file.name}</strong>
      <span>{Math.max(1, Math.round(file.size / 1024))} KB</span>
    </span>}
    {action ? <button type="button" className="upload-job-action" onClick={onAction}
      aria-label={title} disabled={!onAction || disabled}>{content}</button>
      : <div className="upload-job-action">{content}</div>}
    <span className="dock-sr-only" aria-live="polite" aria-atomic="true">
      {moving || ["failed", "paused", "done"].includes(state) ? label : ""}
    </span>
    {determinate && <progress className="dock-sr-only" max={100} value={value} aria-label={file.name} />}
    {removeLabel && <button type="button" className="upload-job-x chat-remove" aria-label={removeLabel}
      title={removeLabel} onClick={onRemove} disabled={disabled || !onRemove}>
      <X size={14} strokeWidth={1.9} aria-hidden="true" />
    </button>}
  </li>;
}
