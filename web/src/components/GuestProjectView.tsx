import { useLayoutEffect, useRef, useState } from "react";
import { useGuestRefresh } from "../useGuestRefresh";
import { OrbitMark } from "./Icons";
import {
  AlertTriangle,
  CalendarDays,
  CheckCircle2,
  Copy,
  Diamond,
  Flag,
  Layers,
  Lock,
  MessageSquare,
  Moon,
  Printer,
  Sun,
  XCircle,
} from "lucide-react";
import { api, ApiError } from "../api";
import { formatIanaTz, shortDate } from "../time";
import type { Bi, Locale, ProjectHealth, PublicProjectPortalData, PublicProjectTask, Theme } from "../types";
import { Empty } from "../ui";
import { copyTripPassLink } from "./copyTripPassLink";
import { Monogram } from "./MascotAvatar";
import "../styles/work-inspector.css";
import "../styles/project-portal.css";

function HealthIcon({ health }: { health: ProjectHealth }) {
  if (health === "on_track") return <CheckCircle2 size={14} strokeWidth={1.9} />;
  if (health === "at_risk") return <AlertTriangle size={14} strokeWidth={1.9} />;
  return <XCircle size={14} strokeWidth={1.9} />;
}

export function GuestProjectView({
  token,
  t,
  locale,
  theme,
  toggleLang,
  toggleTheme,
}: {
  token: string;
  t: (key: string, vars?: Record<string, string | number>) => string;
  locale: Locale;
  theme: Theme;
  toggleLang: () => void;
  toggleTheme: () => void;
}) {
  const [data, setData] = useState<PublicProjectPortalData | null>(null);
  const [unavailable, setUnavailable] = useState(false);
  const [passcode, setPasscode] = useState("");
  const [codeError, setCodeError] = useState(false);
  const [copyFeedback, setCopyFeedback] = useState("");

  const { attempt, retry } = useGuestRefresh();
  const activeCode = useRef("");
  useLayoutEffect(() => {
    activeCode.current = "";
    setPasscode("");
  }, [token]);

  useLayoutEffect(() => {
    let active = true;
    setData(null);
    setUnavailable(!token);
    setCodeError(false);
    if (!token) return;
    const headers = activeCode.current ? { "X-Orbit-Project-Code": activeCode.current } : undefined;
    api<PublicProjectPortalData>(`/api/public/project/${encodeURIComponent(token)}`, "GET", undefined, headers)
      .then(res => {
        if (!active) return;
        if (res.locked) activeCode.current = "";
        setData(res);
      })
      .catch(err => {
        if (!active) return;
        if (err instanceof ApiError && err.status === 401) {
          activeCode.current = "";
          setData({ locked: true });
          setCodeError(true);
        } else {
          setUnavailable(true);
        }
      });
    return () => { active = false; };
  }, [token, attempt]);

  const bi = (v?: Bi | null) => (!v ? "" : v[locale] || v[locale === "zh" ? "en" : "zh"]);
  const cleanPublicDesc = (s: string) => s.replace(/[（(]\s*(?:仅自己可见|Private(?:\s+only)?)\s*[）)]/gi, "").trim();
  const project = data?.project;
  const projectDesc = cleanPublicDesc(bi(project?.description));
  const metrics = data?.metrics;
  const milestones = data?.milestones ?? [];
  const updates = data?.updates ?? [];
  const latestUpdate = updates[0];
  const olderUpdates = updates.slice(1);
  const doneMilestones = milestones.filter((m) => (m.pct ?? 0) >= 100 && (m.total_tasks ?? 0) > 0).length;

  const groupedTasks = (list: PublicProjectTask[]) => ({
    active: list.filter((x) => x.status === "in_progress" || x.status === "review"),
    done: list.filter((x) => x.status === "done"),
    backlog: list.filter((x) => x.status === "backlog"),
  });

  const groups = groupedTasks(data?.tasks ?? []);
  const hasAnyTasks = groups.active.length > 0 || groups.done.length > 0 || groups.backlog.length > 0;

  return (
    <div className="pp-screen">
      <header className="pp-topbar">
        <div className="pp-topbar-in">
          <div className="pp-brand-group">
            <a href="/" className="pp-brand" aria-label={t("backToOrbit")}>
              <OrbitMark size={19} />
              <span>Orbit</span>
            </a>
            <span className="pp-brand-sep" aria-hidden="true">/</span>
            <span className="pp-brand-title">{t("workPortalTitle")}</span>
            <span className="pp-readonly-tag">
              <i className="pp-live-dot" aria-hidden="true" />
              {t("workPortalSharedBadge")}
            </span>
          </div>
          <div className="pp-topbar-actions">
            {data && !data.locked && !unavailable && (
              <>
                <button
                  type="button"
                  className="pp-ghost-btn"
                  onClick={async () => {
                    const ok = await copyTripPassLink(`${window.location.origin}/?project=${encodeURIComponent(token)}`);
                    setCopyFeedback(ok ? t("tripPassCopied") : t("actionFailed"));
                    window.setTimeout(() => setCopyFeedback(""), 2600);
                  }}
                >
                  <Copy size={14} strokeWidth={1.7} /> {t("tripPassCopy")}
                </button>
                <button type="button" className="pp-ghost-btn pp-print-btn" onClick={() => window.print()}>
                  <Printer size={14} strokeWidth={1.7} /> {t("tripPassPrint")}
                </button>
                {copyFeedback && <span className="pp-copy-ok" aria-live="polite">{copyFeedback}</span>}
              </>
            )}
            <button type="button" className="pp-ghost-btn" onClick={toggleLang} aria-label={t("language")}>
              {t("tripPassLanguage")}
            </button>
            <button type="button" className="pp-ghost-btn icon-only" onClick={toggleTheme} aria-label={t("theme")}>
              {theme === "dark" ? <Sun size={15} strokeWidth={1.7} /> : <Moon size={15} strokeWidth={1.7} />}
            </button>
          </div>
        </div>
      </header>

      <main className="pp-main" aria-busy={!data && !unavailable}>
        {unavailable ? (
          <div className="pp-state-card">
            <Empty>{t("workPortalUnavailable")}</Empty>
            <button className="btn" type="button" onClick={retry}>{t("entryRefresh")}</button>
          </div>
        ) : !data ? (
          <div className="pp-state-card">
            <p className="muted">{t("workPortalLoading")}</p>
          </div>
        ) : data.locked ? (
          <div className="pp-state-card">
            <div className="pp-state-kicker"><Lock size={15} strokeWidth={1.75} /> {t("workPortalTitle")}</div>
            <h1 className="pp-title">{bi(data.project_name || project?.name) || t("workPortalTitle")}</h1>
            <p className="muted small">{t("workPortalLocked")}</p>
            <form
              className="row-gap wrap"
              onSubmit={(e) => {
                e.preventDefault();
                if (!passcode.trim()) return;
                activeCode.current = passcode.trim();
                setPasscode("");
                retry();
              }}
            >
              <input
                type="password"
                value={passcode}
                onChange={(e) => setPasscode(e.target.value)}
                placeholder={t("delegationPasscodePh")}
                autoFocus
                required
              />
              <button className="btn primary">{t("portalUnlockBtn")}</button>
            </form>
            {codeError && <p className="muted small" role="alert">{t("portalInvalidCode")}</p>}
          </div>
        ) : (
          <>
            <section className="pp-hero">
              <div className="pp-hero-eyebrow">
                {project && (
                  <span className="health-pill" data-health={project.health}>
                    <HealthIcon health={project.health} />
                    <span>{t(`workHealth_${project.health}`)}</span>
                  </span>
                )}
                {project?.cycle && <span className="pp-meta-chip">{t("cycle")} {project.cycle}</span>}
                {project?.target_date && (
                  <span className="pp-meta-chip">
                    <CalendarDays size={13} strokeWidth={1.7} /> {t("workProjectTarget")} {shortDate(project.target_date, locale)}
                  </span>
                )}
              </div>
              <h1 className="pp-title">{bi(project?.name)}</h1>
              {projectDesc && <p className="pp-desc">{projectDesc}</p>}
            </section>

            {latestUpdate && (
              <section className="pp-latest-update" data-health={latestUpdate.health} aria-label={t("workPortalLatestUpdate")}>
                <div className="pp-update-hd">
                  <span className="pp-update-kicker">{t("workPortalLatestUpdate")}</span>
                  <span className="health-pill sm" data-health={latestUpdate.health}>
                    <HealthIcon health={latestUpdate.health} />
                    <span>{t(`workHealth_${latestUpdate.health}`)}</span>
                  </span>
                  <span className="pp-update-author">
                    <Monogram name={latestUpdate.author_name || "O"} size={20} />
                    <span>{latestUpdate.author_name}</span>
                  </span>
                  <span className="pp-update-date tnum">{new Date(latestUpdate.created_at * 1000).toISOString().slice(0, 10)}</span>
                </div>
                <p className="pp-update-body">{latestUpdate.body}</p>
              </section>
            )}

            <div className="pp-grid">
              <div className="pp-primary">
                {milestones.length > 0 && (
                  <section className="pp-card">
                    <header className="pp-card-hd">
                      <h2><Diamond size={14} strokeWidth={1.9} /> {t("workMilestones")}</h2>
                      <span className="badge tnum">{milestones.length}</span>
                    </header>
                    <ol className="pp-roadmap">
                      {milestones.map((ms) => {
                        const pct = ms.pct ?? 0;
                        const isDone = pct >= 100 && (ms.total_tasks ?? 0) > 0;
                        return (
                          <li
                            key={ms.id}
                            className="pp-ms-node"
                            data-complete={isDone || undefined}
                            data-current={ms.is_current || undefined}
                          >
                            <span className="pp-ms-marker" aria-hidden="true" />
                            <div className="pp-ms-top">
                              <span className="pp-ms-title">{bi(ms.title)}</span>
                              <span className="pp-ms-stats tnum">
                                <span>{ms.done_tasks ?? 0}/{ms.total_tasks ?? 0}</span>
                                {ms.target_date && <span>{shortDate(ms.target_date, locale)}</span>}
                                <strong>{pct}%</strong>
                              </span>
                            </div>
                            {ms.description && bi(ms.description) && (
                              <p className="pp-ms-desc">{bi(ms.description)}</p>
                            )}
                            <div className="pp-ms-bar"><span style={{ width: `${pct}%` }} /></div>
                          </li>
                        );
                      })}
                    </ol>
                  </section>
                )}

                <section className="pp-card">
                  <header className="pp-card-hd">
                    <h2><Layers size={14} strokeWidth={1.85} /> {t("workPortalDeliverables")}</h2>
                    <span className="badge tnum">{data.tasks?.length ?? 0}</span>
                  </header>
                  {!hasAnyTasks ? (
                    <div className="pp-card-body">
                      <Empty>{t("workNoTasksMatch")}</Empty>
                    </div>
                  ) : (
                    <div>
                      {[
                        { key: "workPortalActive", items: groups.active },
                        { key: "workPortalCompleted", items: groups.done },
                        { key: "colBacklog", items: groups.backlog },
                      ].filter((g) => g.items.length > 0).map((grp) => (
                        <div key={grp.key} className="pp-ledger-group">
                          <div className="pp-ledger-hd">
                            <span>{t(grp.key)}</span>
                            <span className="tnum">{grp.items.length}</span>
                          </div>
                          <ul className="pp-ledger-list">
                            {grp.items.map((tk) => (
                              <li key={tk.id} className="pp-ledger-row">
                                <span className="badge tnum" data-prio={tk.priority}>{tk.priority}</span>
                                {tk.is_milestone && <span className="badge pin"><Flag size={11} /></span>}
                                <span className="pp-ledger-title">{bi(tk.title)}</span>
                                <span className="pp-ledger-meta tnum">
                                  {data.options?.show_comments && tk.comments_count != null && (
                                    <span className="pp-comments" aria-label={t("workPublicComments", { n: tk.comments_count })}
                                      title={t("workPublicComments", { n: tk.comments_count })}>
                                      <MessageSquare size={13} strokeWidth={1.65} aria-hidden="true" /> {tk.comments_count}
                                    </span>
                                  )}
                                  {tk.subtasks_total > 0 && <span>{tk.subtasks_done}/{tk.subtasks_total}</span>}
                                  {tk.due_date && <span>{shortDate(tk.due_date, locale)}</span>}
                                </span>
                              </li>
                            ))}
                          </ul>
                        </div>
                      ))}
                    </div>
                  )}
                </section>
              </div>

              <aside className="pp-rail">
                {metrics && (
                  <section className="pp-card">
                    <header className="pp-card-hd">
                      <h2>{t("workPortalOverview")}</h2>
                    </header>
                    <div className="pp-card-body">
                      <div className="pp-overview-hero">
                        <strong className="pp-overview-pct tnum">{metrics.completion_pct}%</strong>
                        <span className="pp-overview-frac tnum">{metrics.done_tasks}/{metrics.total_tasks} {t("workTasksDone")}</span>
                      </div>
                      {metrics.total_tasks > 0 && (
                        <>
                          <div className="pp-seg-bar" aria-label={t("workCompletion")}>
                            <span className="seg-done" style={{ width: `${(metrics.done_tasks / metrics.total_tasks) * 100}%` }} />
                            <span className="seg-review" style={{ width: `${(metrics.review_tasks / metrics.total_tasks) * 100}%` }} />
                            <span className="seg-doing" style={{ width: `${(metrics.in_progress_tasks / metrics.total_tasks) * 100}%` }} />
                            <span className="seg-backlog" style={{ width: `${(metrics.backlog_tasks / metrics.total_tasks) * 100}%` }} />
                          </div>
                          <div className="pp-seg-legend tnum">
                            <span><i style={{ background: "var(--pp-ok)" }} /> {t("colDone")} {metrics.done_tasks}</span>
                            <span><i style={{ background: "var(--pp-warn)" }} /> {t("colReview")} {metrics.review_tasks}</span>
                            <span><i style={{ background: "var(--pp-accent)" }} /> {t("colDoing")} {metrics.in_progress_tasks}</span>
                            <span><i style={{ background: "var(--pp-border-strong)" }} /> {t("colBacklog")} {metrics.backlog_tasks}</span>
                          </div>
                        </>
                      )}
                      <div className="pp-stat-grid">
                        <div className="pp-stat-box">
                          <span className="pp-stat-lbl">{t("workPortalActive")}</span>
                          <strong className="pp-stat-val tnum">{metrics.in_progress_tasks + metrics.review_tasks}</strong>
                        </div>
                        <div className="pp-stat-box">
                          <span className="pp-stat-lbl">{t("workPortalHighPrio")}</span>
                          <strong className="pp-stat-val tnum">{metrics.high_priority_open}</strong>
                        </div>
                        <div className="pp-stat-box">
                          <span className="pp-stat-lbl">{t("workOverdue")}</span>
                          <strong className="pp-stat-val tnum" data-warn={metrics.overdue_tasks > 0 || undefined}>{metrics.overdue_tasks}</strong>
                        </div>
                        <div className="pp-stat-box">
                          <span className="pp-stat-lbl">{metrics.focus_min > 0 ? t("workFocusEffort") : t("workPortalBacklogReserve")}</span>
                          <strong className="pp-stat-val tnum">{metrics.focus_min > 0 ? `${metrics.focus_min}m` : metrics.backlog_tasks}</strong>
                        </div>
                      </div>
                    </div>
                  </section>
                )}

                {project && (
                  <section className="pp-card">
                    <header className="pp-card-hd">
                      <h2>{t("workPortalProperties")}</h2>
                    </header>
                    <dl className="pp-props">
                      <div className="pp-prop-row">
                        <dt>{t("workProjectHealth")}</dt>
                        <dd>{t(`workHealth_${project.health}`)}</dd>
                      </div>
                      {project.cycle && (
                        <div className="pp-prop-row">
                          <dt>{t("cycle")}</dt>
                          <dd className="tnum">{project.cycle}</dd>
                        </div>
                      )}
                      {project.target_date && (
                        <div className="pp-prop-row">
                          <dt>{t("workProjectTarget")}</dt>
                          <dd className="tnum">{shortDate(project.target_date, locale)}</dd>
                        </div>
                      )}
                      {milestones.length > 0 && (
                        <div className="pp-prop-row">
                          <dt>{t("workMilestones")}</dt>
                          <dd className="tnum">{doneMilestones}/{milestones.length}</dd>
                        </div>
                      )}
                      {project.timezone && (
                        <div className="pp-prop-row">
                          <dt>{t("workPortalTimezone")}</dt>
                          <dd>{formatIanaTz(project.timezone, locale)}</dd>
                        </div>
                      )}
                    </dl>
                  </section>
                )}

                {olderUpdates.length > 0 && (
                  <section className="pp-card">
                    <header className="pp-card-hd">
                      <h2>{t("workPortalHistory")}</h2>
                      <span className="badge tnum">{olderUpdates.length}</span>
                    </header>
                    <div className="pp-card-body">
                      <div className="pp-history-list">
                        {olderUpdates.map((u) => (
                          <article key={u.id} className="pp-history-item">
                            <div className="row-gap wrap">
                              <span className="health-pill sm" data-health={u.health}>
                                <HealthIcon health={u.health} />
                                <span>{t(`workHealth_${u.health}`)}</span>
                              </span>
                              <strong className="small">{u.author_name}</strong>
                              <span className="muted small tnum">{new Date(u.created_at * 1000).toISOString().slice(0, 10)}</span>
                            </div>
                            <p>{u.body}</p>
                          </article>
                        ))}
                      </div>
                    </div>
                  </section>
                )}
              </aside>
            </div>
          </>
        )}
      </main>
    </div>
  );
}
