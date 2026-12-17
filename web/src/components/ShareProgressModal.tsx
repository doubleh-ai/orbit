import { useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import {
  BarChart3,
  Check,
  Copy,
  ExternalLink,
  Eye,
  EyeOff,
  KeyRound,
  Link2,
  Link2Off,
  ListTodo,
  LoaderCircle,
  Lock,
  MessageSquare,
  MessageSquareText,
  Radio,
  RefreshCw,
  X,
} from "lucide-react";
import { api } from "../api";
import { useApp } from "../ctx";
import { useSwipeDismiss } from "../swipeBack";
import type { Project, ProjectShareConfig } from "../types";
import { Switch, useModalFocus } from "../ui";
import "../styles/share-modal.css";

export interface ShareStats {
  completion: number;
  done: number;
  total: number;
  active: number;
  overdue: number;
}

type ShareForm = { enabled: boolean; show_metrics: boolean; show_backlog: boolean; show_comments: boolean };

export function ShareProgressModal({ project, stats, onClose }: { project: Project; stats: ShareStats; onClose: () => void }) {
  const { t, b, run, toast } = useApp();
  const share = project.share;
  const initial: ShareForm = {
    enabled: Boolean(share?.enabled),
    show_metrics: share ? share.show_metrics : true,
    show_backlog: share ? share.show_backlog : true,
    show_comments: share ? share.show_comments : false,
  };
  const [editingVersion, setEditingVersion] = useState(share?.version);
  const [form, setForm] = useState<ShareForm>(initial);
  const [passcode, setPasscode] = useState("");
  const [showPass, setShowPass] = useState(false);
  const [clearPass, setClearPass] = useState(false);
  const [busy, setBusy] = useState(false);
  const [justSaved, setJustSaved] = useState(false);
  const [copied, setCopied] = useState(false);
  const [confirmRotate, setConfirmRotate] = useState(false);
  const modalRef = useModalFocus(onClose);
  const timers = useRef<number[]>([]);
  useSwipeDismiss(modalRef, { enabled: true, interactive: true, onDismiss: onClose });
  useEffect(() => () => timers.current.forEach((id) => window.clearTimeout(id)), []);

  const shareUrl = share?.token ? `${window.location.origin}/?project=${encodeURIComponent(share.token)}` : "";
  const hasPass = Boolean(share?.has_passcode) && !clearPass;
  const dirty =
    form.enabled !== initial.enabled ||
    form.show_metrics !== initial.show_metrics ||
    form.show_backlog !== initial.show_backlog ||
    form.show_comments !== initial.show_comments ||
    passcode.trim() !== "" ||
    clearPass;
  const changed = editingVersion !== share?.version && !busy;
  const linkOpen = initial.enabled && Boolean(shareUrl) && !changed && !dirty && !busy;
  const liveHint = !initial.enabled ? "workShareLiveDesc" :
    share?.has_passcode ? "workShareMetaLocked" : "workShareLiveOn";
  function useLatest() {
    setEditingVersion(share?.version);
    setForm(initial);
    setPasscode("");
    setShowPass(false);
    setClearPass(false);
    setConfirmRotate(false);
    setCopied(false);
  }
  const host = window.location.hostname;

  function later(fn: () => void, ms: number) {
    timers.current.push(window.setTimeout(fn, ms));
  }

  async function save(regenerate = false) {
    if (busy || changed || (regenerate && !linkOpen)) return;
    setBusy(true);
    setCopied(false);
    try {
      const payload: Record<string, unknown> = { ...form, expected_version: editingVersion, regenerate_token: regenerate };
      if (passcode.trim()) payload.passcode = passcode.trim();
      else if (clearPass) payload.clear_passcode = true;
      const res = await run(() => api<ProjectShareConfig>(`/api/projects/${project.id}/share`, "PUT", payload));
      if (res) {
        setEditingVersion(res.version);
        setShowPass(false);
        setPasscode("");
        setClearPass(false);
        setJustSaved(true);
        later(() => setJustSaved(false), 1400);
        if (regenerate) toast(t("delegationLinkRotated"));
      }
    } finally {
      setBusy(false);
    }
  }

  function copyLink() {
    if (!linkOpen) return;
    const done = () => {
      setCopied(true);
      toast(t("tripPassCopied"));
      later(() => setCopied(false), 1600);
    };
    if (navigator.clipboard?.writeText) void navigator.clipboard.writeText(shareUrl).then(done).catch(() => toast(t("actionFailed")));
    else toast(shareUrl);
  }

  const scopeRows: { field: keyof ShareForm; icon: JSX.Element; title: string; desc: string }[] = [
    { field: "show_metrics", icon: <BarChart3 size={16} strokeWidth={1.75} />, title: t("workShareShowMetrics"), desc: t("workShareMetricsDesc") },
    { field: "show_backlog", icon: <ListTodo size={16} strokeWidth={1.75} />, title: t("workShareShowBacklog"), desc: t("workShareBacklogDesc") },
    { field: "show_comments", icon: <MessageSquareText size={16} strokeWidth={1.75} />, title: t("workShareShowComments"), desc: t("workShareCommentsDesc") },
  ];

  return createPortal(
    <div className="scrim share-scrim" onMouseDown={onClose}>
      <div
        ref={modalRef}
        tabIndex={-1}
        className="modal share-modal"
        role="dialog"
        aria-modal="true"
        aria-labelledby="share-modal-title"
        onMouseDown={(event) => event.stopPropagation()}
      >
        <header className="modal-hd share-hd">
          <span className="share-hd-ic" data-live={initial.enabled || undefined} aria-hidden="true">
            <Radio size={18} strokeWidth={1.8} />
          </span>
          <div className="share-hd-txt">
            <h2 id="share-modal-title">{t("workShareTitle")}</h2>
            <p>{t("workShareHint")}</p>
          </div>
          <button type="button" className="icon-btn" aria-label={t("close")} onClick={onClose}>
            <X size={18} strokeWidth={1.7} />
          </button>
        </header>

        <div className="share-body">
          <div className="share-controls">
            <div className="share-live" data-on={initial.enabled || undefined}>
              <span className="share-live-dot" aria-hidden="true" />
              <div className="share-live-txt">
                <strong>{t("workShareEnable")}</strong>
                <span role="status">{t(initial.enabled && !form.enabled ? "workShareWillClose"
                  : !initial.enabled && form.enabled ? "workShareWillOpen" : liveHint)}</span>
              </div>
              <Switch disabled={busy || changed} checked={form.enabled} onChange={(next) => setForm({ ...form, enabled: next })} label={t("workShareEnable")} />
            </div>

            {changed ? (
              <div className="share-link-block" role="alert">
                <span className="small">{t("settingsConflict")}</span>
                <button type="button" className="btn" onClick={useLatest}>{t("entryRefresh")}</button>
              </div>
            ) : linkOpen ? (
              <div className="share-link-block">
                <div className="share-link">
                  <Link2 size={15} strokeWidth={1.8} aria-hidden="true" />
                  <input readOnly value={shareUrl} aria-label={t("workShareProgress")} onFocus={(event) => event.currentTarget.select()} />
                  <button
                    type="button"
                    className="share-link-btn"
                    data-done={copied || undefined}
                    onClick={copyLink}
                    aria-label={t("copy")}
                    title={t("copy")}
                  >
                    {copied ? <Check size={15} strokeWidth={2.2} /> : <Copy size={15} strokeWidth={1.8} />}
                  </button>
                  <a className="share-link-btn" href={shareUrl} target="_blank" rel="noreferrer" aria-label={t("openPreview")} title={t("openPreview")}>
                    <ExternalLink size={15} strokeWidth={1.8} />
                  </a>
                </div>
                <p className="share-link-meta">
                  {hasPass ? <><Lock size={11} strokeWidth={2} aria-hidden="true" /> {t("workShareMetaLocked")}</> : t("workShareMetaOpen")}
                </p>
              </div>
            ) : initial.enabled && form.enabled ? (
              <p className="share-link-meta">{t("workShareAfterSave")}</p>
            ) : null}

            <div className="share-group-lbl">{t("workShareScope")}</div>
            <div className="share-rows" data-dim={!form.enabled || undefined}>
              {scopeRows.map((row) => (
                <label key={row.field} className="share-row">
                  <span className="share-row-ic" aria-hidden="true">{row.icon}</span>
                  <span className="share-row-txt">
                    <strong>{row.title}</strong>
                    <small>{row.desc}</small>
                  </span>
                  <Switch
                    disabled={busy || changed}
                    checked={Boolean(form[row.field])}
                    onChange={(next) => setForm({ ...form, [row.field]: next })}
                    label={row.title}
                  />
                </label>
              ))}
              <div className="share-row share-row-pass">
                <span className="share-row-ic" aria-hidden="true"><KeyRound size={16} strokeWidth={1.75} /></span>
                <span className="share-row-txt">
                  <strong>{t("workSharePasscode")}</strong>
                  <small>{passcode.trim() ? t("workSharePassPending") : clearPass ? t("workSharePassWillClear") : hasPass ? t("workSharePasscodeSet") : t("workSharePasscodeUnset")}</small>
                </span>
                <div className="share-pass-col">
                  <div className="share-pass">
                    <input
                      type={showPass ? "text" : "password"}
                      value={passcode}
                      autoComplete="new-password"
                      disabled={busy || changed}
                      maxLength={64}
                      aria-label={t("workSharePasscode")}
                      placeholder={hasPass ? t("workSharePassChangePh") : t("delegationPasscodePh")}
                      onChange={(event) => { setPasscode(event.target.value); setClearPass(false); }}
                    />
                    <button
                      type="button"
                      className="share-link-btn"
                      onClick={() => setShowPass((v) => !v)}
                      aria-label={showPass ? t("workShareHidePass") : t("workShareShowPass")}
                      title={showPass ? t("workShareHidePass") : t("workShareShowPass")}
                    >
                      {showPass ? <EyeOff size={14} strokeWidth={1.8} /> : <Eye size={14} strokeWidth={1.8} />}
                    </button>
                  </div>
                  {share?.has_passcode && !clearPass && (
                    <button type="button" className="share-clear" disabled={busy || changed} onClick={() => { setClearPass(true); setPasscode(""); }}>
                      {t("delegationClearPasscode")}
                    </button>
                  )}
                </div>
              </div>
            </div>
          </div>

          <aside className="share-preview" aria-label={t("workSharePreview")}>
            <div className="share-group-lbl share-preview-lbl">{t("workSharePreview")}</div>
            <div className="share-browser" data-off={!form.enabled || undefined}>
              <div className="share-browser-bar">
                <i /><i /><i />
                <span className="share-browser-url">{host}/?project=••••••</span>
                {(hasPass || passcode.trim()) && <Lock size={10} strokeWidth={2.2} aria-hidden="true" />}
              </div>
              <div className="share-browser-body">
                <span className="share-pv-eyebrow">
                  <i className="share-pv-dot" data-health={project.health} />
                  {t(`workHealth_${project.health}`)}
                </span>
                <strong className="share-pv-title">{b(project.name)}</strong>
                <div className="share-pv-block" data-show={form.show_metrics || undefined}>
                  <div className="share-pv-kpis tnum">
                    <div><b>{stats.completion}%</b><small>{t("workCompletion")}</small></div>
                    <div><b>{stats.active}</b><small>{t("colDoing")}</small></div>
                    <div><b>{stats.overdue}</b><small>{t("workOverdue")}</small></div>
                  </div>
                  <div className="share-pv-bar"><span style={{ width: `${stats.completion}%` }} /></div>
                </div>
                <div className="share-pv-rows">
                  {[0, 1, 2].map((n) => (
                    <div key={n} className="share-pv-row">
                      <i data-n={n} />
                      <span style={{ width: `${[72, 58, 64][n]}%` }} />
                      {form.show_comments && <MessageSquare size={9} strokeWidth={2} aria-hidden="true" />}
                    </div>
                  ))}
                  {form.show_backlog && (
                    <div className="share-pv-row share-pv-backlog">
                      <i data-n={3} />
                      <span style={{ width: "46%" }} />
                    </div>
                  )}
                  {form.show_backlog && (
                    <div className="share-pv-row share-pv-backlog">
                      <i data-n={3} />
                      <span style={{ width: "38%" }} />
                    </div>
                  )}
                </div>
              </div>
              {!form.enabled && (
                <div className="share-browser-off">
                  <Link2Off size={14} strokeWidth={1.8} aria-hidden="true" /> {t("workShareOff")}
                </div>
              )}
            </div>
            <p className="share-preview-note">{t("workSharePreviewNote")}</p>
          </aside>
        </div>

        <footer className="share-ft">
          {linkOpen ? (
            confirmRotate ? (
              <div className="share-rotate-confirm" role="alert">
                <span>{t("workShareRegenHint")}</span>
                <button type="button" className="btn ghost sm" onClick={() => setConfirmRotate(false)}>{t("cancel")}</button>
                <button type="button" className="btn sm share-danger" disabled={busy} onClick={() => { setConfirmRotate(false); void save(true); }}>
                  {t("workShareRegen")}
                </button>
              </div>
            ) : (
              <button type="button" className="btn ghost sm share-rotate" onClick={() => setConfirmRotate(true)} title={t("workShareRegenHint")}>
                <RefreshCw size={13} strokeWidth={1.8} /> {t("workShareRegen")}
              </button>
            )
          ) : <span />}
          <div className="share-ft-right">
            {dirty && !busy && (
              <span className="share-unsaved"><i aria-hidden="true" />{t("workShareUnsaved")}</span>
            )}
            <button type="button" className="btn ghost" onClick={onClose}>{t("cancel")}</button>
            <button type="button" className="btn primary share-save" disabled={busy || changed || !dirty} onClick={() => void save(false)}>
              {busy ? <LoaderCircle className="work-spin" size={14} strokeWidth={2} aria-hidden="true" /> : justSaved && !dirty ? <Check size={14} strokeWidth={2.4} aria-hidden="true" /> : null}
              <span aria-live="polite">{t(justSaved && !dirty ? "opsSaved" : "workSave")}</span>
            </button>
          </div>
        </footer>
      </div>
    </div>,
    document.body,
  );
}
