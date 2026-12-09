import { useCallback, useEffect, useState } from "react";
import {
  AlertTriangle,
  CalendarDays,
  CheckCircle2,
  Clock,
  Copy,
  Diamond,
  Flag,
  Lock,
  Moon,
  Orbit,
  Printer,
  Sun,
  XCircle,
} from "lucide-react";
import { ApiError } from "../api";
import { shortDate } from "../time";
import type { Bi, Locale, ProjectHealth, PublicProjectPortalData, PublicProjectTask, Theme } from "../types";
import { Empty } from "../ui";
import { copyTripPassLink } from "./GuestTripView";
import "../styles/trip-pass.css";
import "../styles/work-inspector.css";

function HealthIcon({ health }: { health: ProjectHealth }) {
  if (health === "on_track") return <CheckCircle2 size={15} strokeWidth={1.85} />;
  if (health === "at_risk") return <AlertTriangle size={15} strokeWidth={1.85} />;
  return <XCircle size={15} strokeWidth={1.85} />;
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

  const load = useCallback(async (code?: string) => {
    if (!token) {
      setUnavailable(true);
      return;
    }
    setCodeError(false);
    try {
      const headers: Record<string, string> = {};
      if (code) headers["X-Orbit-Project-Code"] = code;
      const res = await fetch(`/api/public/project/${encodeURIComponent(token)}`, { headers });
      if (res.status === 401) {
        setCodeError(true);
        return;
      }
      if (!res.ok) throw new ApiError(res.status, res.statusText);
      const json = (await res.json()) as PublicProjectPortalData;
      setData(json);
    } catch {
      setUnavailable(true);
    }
  }, [token]);

  useEffect(() => {
    void load();
  }, [load]);

  const bi = (v?: Bi | null) => (!v ? "" : v[locale] || v[locale === "zh" ? "en" : "zh"]);
  const project = data?.project;
  const metrics = data?.metrics;

  const groupedTasks = (list: PublicProjectTask[]) => ({
    active: list.filter((x) => x.status === "in_progress" || x.status === "review"),
    done: list.filter((x) => x.status === "done"),
    backlog: list.filter((x) => x.status === "backlog"),
  });

  const groups = groupedTasks(data?.tasks ?? []);

  return (
    <div className="guest-trip-screen guest-project-screen">
      <header className="guest-trip-header">
        <a href="/" className="guest-trip-brand" aria-label={t("backToOrbit")}>
          <Orbit size={22} strokeWidth={1.65} /> Orbit
        </a>
        <div className="row-gap wrap guest-trip-controls">
          <button type="button" className="top-pill" onClick={toggleLang} aria-label={t("language")}>
            {t("tripPassLanguage")}
          </button>
          <button type="button" className="icon-btn" onClick={toggleTheme} aria-label={t("theme")}>
            {theme === "dark" ? <Sun size={16} strokeWidth={1.65} /> : <Moon size={16} strokeWidth={1.65} />}
          </button>
        </div>
      </header>

      <main className="card guest-trip-card guest-project-card" aria-busy={!data && !unavailable}>
        {unavailable ? (
          <Empty>{t("workPortalUnavailable")}</Empty>
        ) : !data ? (
          <p className="muted">{t("workPortalLoading")}</p>
        ) : data.locked ? (
          <div className="stack guest-project-lock">
            <div className="guest-trip-kicker"><Lock size={15} strokeWidth={1.75} /> {t("workPortalTitle")}</div>
            <h1>{bi(data.project_name || project?.name) || t("workPortalTitle")}</h1>
            <p className="muted">{t("workPortalLocked")}</p>
            <form
              className="row-gap wrap"
              onSubmit={(e) => {
                e.preventDefault();
                if (passcode.trim()) void load(passcode.trim());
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
          <div className="stack-lg">
            <div className="guest-trip-hero">
              <div className="row-gap wrap">
                <span className="guest-trip-kicker">{t("workPortalTitle")}</span>
                {project && (
                  <span className="health-pill" data-health={project.health}>
                    <HealthIcon health={project.health} />
                    <span>{t(`workHealth_${project.health}`)}</span>
                  </span>
                )}
              </div>
              <h1>{bi(project?.name)}</h1>
              {bi(project?.description) && <p>{bi(project?.description)}</p>}
              <div className="guest-trip-facts">
                {project?.cycle && <span>{t("cycle")} {project.cycle}</span>}
                {project?.target_date && (
                  <span>
                    <CalendarDays size={15} strokeWidth={1.65} /> {t("workProjectTarget")} {shortDate(project.target_date, locale)}
                  </span>
                )}
                {project?.timezone && <span>{project.timezone}</span>}
              </div>
              <div className="row-gap wrap guest-trip-controls">
                <button
                  type="button"
                  className="btn"
                  onClick={async () => {
                    const ok = await copyTripPassLink(`${window.location.origin}/?project=${encodeURIComponent(token)}`);
                    setCopyFeedback(ok ? t("tripPassCopied") : t("actionFailed"));
                  }}
                >
                  <Copy size={15} strokeWidth={1.65} /> {t("tripPassCopy")}
                </button>
                <button type="button" className="btn" onClick={() => window.print()}>
                  <Printer size={15} strokeWidth={1.65} /> {t("tripPassPrint")}
                </button>
                {copyFeedback && <span className="muted small" aria-live="polite">{copyFeedback}</span>}
              </div>
            </div>

            {metrics && (
              <section className="stack">
                <div className="work-bento-grid">
                  <div className="work-bento-cell">
                    <span className="work-bento-lbl">{t("workCompletion")}</span>
                    <strong className="work-bento-val tnum">{metrics.completion_pct}%</strong>
                    <small className="muted tnum">{metrics.done_tasks}/{metrics.total_tasks}</small>
                  </div>
                  <div className="work-bento-cell">
                    <span className="work-bento-lbl">{t("colDoing")}</span>
                    <strong className="work-bento-val tnum">{metrics.in_progress_tasks + metrics.review_tasks}</strong>
                    <small className="muted tnum">{t("colReview")} {metrics.review_tasks}</small>
                  </div>
                  <div className="work-bento-cell">
                    <span className="work-bento-lbl">{t("workOverdue")}</span>
                    <strong className="work-bento-val tnum" data-warn={metrics.overdue_tasks > 0 || undefined}>{metrics.overdue_tasks}</strong>
                    <small className="muted tnum">P0/P1 {metrics.high_priority_open}</small>
                  </div>
                  <div className="work-bento-cell">
                    <span className="work-bento-lbl">{t("workFocusEffort")}</span>
                    <strong className="work-bento-val tnum">{metrics.focus_min}m</strong>
                    <small className="muted tnum">{t("workPortalReadOnly")}</small>
                  </div>
                </div>
                {metrics.total_tasks > 0 && (
                  <div className="work-seg-bar" aria-label={t("workCompletion")}>
                    <span className="seg-done" style={{ width: `${(metrics.done_tasks / metrics.total_tasks) * 100}%` }} />
                    <span className="seg-review" style={{ width: `${(metrics.review_tasks / metrics.total_tasks) * 100}%` }} />
                    <span className="seg-doing" style={{ width: `${(metrics.in_progress_tasks / metrics.total_tasks) * 100}%` }} />
                    <span className="seg-backlog" style={{ width: `${(metrics.backlog_tasks / metrics.total_tasks) * 100}%` }} />
                  </div>
                )}
              </section>
            )}

            {(data.milestones?.length ?? 0) > 0 && (
              <section className="stack">
                <h2 className="work-portal-h2"><Diamond size={15} strokeWidth={1.8} /> {t("workMilestones")}</h2>
                <div className="milestone-grid">
                  {data.milestones!.map((ms) => (
                    <div key={ms.id} className="milestone-card" data-current={ms.is_current || undefined}>
                      <div className="milestone-top">
                        <strong>{bi(ms.title)}</strong>
                        <span className="badge tnum">{ms.pct ?? 0}%</span>
                      </div>
                      <div className="milestone-bar"><span style={{ width: `${ms.pct ?? 0}%` }} /></div>
                      {ms.description && bi(ms.description) && <p className="muted small">{bi(ms.description)}</p>}
                      <div className="milestone-foot tnum">
                        <span>{ms.done_tasks ?? 0}/{ms.total_tasks ?? 0}</span>
                        {ms.target_date && <span>{shortDate(ms.target_date, locale)}</span>}
                      </div>
                    </div>
                  ))}
                </div>
              </section>
            )}

            {(data.updates?.length ?? 0) > 0 && (
              <section className="stack">
                <h2 className="work-portal-h2">{t("workHealthUpdates")}</h2>
                <div className="health-update-list">
                  {data.updates!.map((u) => (
                    <article key={u.id} className="health-update-item">
                      <div className="row-gap wrap">
                        <span className="health-pill sm" data-health={u.health}>
                          <HealthIcon health={u.health} />
                          <span>{t(`workHealth_${u.health}`)}</span>
                        </span>
                        <strong>{u.author_name}</strong>
                        <span className="muted small tnum">{new Date(u.created_at * 1000).toISOString().slice(0, 10)}</span>
                      </div>
                      <p>{u.body}</p>
                    </article>
                  ))}
                </div>
              </section>
            )}

            <section className="stack">
              <h2 className="work-portal-h2">{t("workPortalDeliverables")}</h2>
              {groups.active.length === 0 && groups.done.length === 0 && groups.backlog.length === 0 ? (
                <Empty>{t("workNoTasksMatch")}</Empty>
              ) : (
                <div className="stack">
                  {[
                    { key: "workPortalActive", items: groups.active },
                    { key: "workPortalCompleted", items: groups.done },
                    { key: "colBacklog", items: groups.backlog },
                  ].filter((g) => g.items.length > 0).map((grp) => (
                    <div key={grp.key} className="work-list-group">
                      <header className="work-list-group-hd">
                        <strong>{t(grp.key)}</strong>
                        <span className="badge tnum">{grp.items.length}</span>
                      </header>
                      <ul className="work-list-rows">
                        {grp.items.map((tk) => (
                          <li key={tk.id} className="work-list-row static">
                            <span className="badge tnum" data-prio={tk.priority}>{tk.priority}</span>
                            {tk.is_milestone && <span className="badge pin"><Flag size={11} /></span>}
                            <span className="work-list-title">{bi(tk.title)}</span>
                            <span className="work-list-meta tnum">
                              {tk.subtasks_total > 0 && <span>{tk.subtasks_done}/{tk.subtasks_total}</span>}
                              {tk.actual_focus_min > 0 && <span><Clock size={11} /> {tk.actual_focus_min}m</span>}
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
        )}
      </main>
    </div>
  );
}
