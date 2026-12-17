import { ArrowUpRight, Diamond } from "lucide-react";
import { useApp } from "../ctx";
import { shortDate } from "../time";
import type { Project, Task } from "../types";
import { Empty } from "../ui";
import { fmtTaskEstimate } from "../uiCache";

const statusLabel = { backlog: "colBacklog", in_progress: "colDoing", review: "colReview", done: "colDone" };

export function WorkOverview({ projects, tasks, timeline, choose, open, advance }: {
  projects: Project[];
  tasks: Task[];
  timeline: boolean;
  choose: (scope: string) => void;
  open: (id: number) => void;
  advance: (task: Task) => void;
}) {
  const { b, locale, t } = useApp();
  const grouped = new Map<number | null, Task[]>();
  for (const task of tasks) {
    const list = grouped.get(task.project_id) ?? [];
    list.push(task);
    grouped.set(task.project_id, list);
  }
  if (!tasks.length) return <Empty>{t("workNoTasksMatch")}</Empty>;
  return <section className="work-overview" data-timeline={timeline}
    aria-label={t(timeline ? "workViewTimeline" : "workViewList")}>
    {[...projects, null].map(project => {
      const projectTasks = grouped.get(project?.id ?? null);
      if (!projectTasks) return null;
      const milestones = new Map(project?.milestones?.map(ms => [ms.id, ms]));
      const scope = String(project?.id ?? "unassigned");
      const name = project ? b(project.name) : t("workNoProject");
      const writable = project?.role !== "viewer";
      const sections = new Map<number | null, Task[]>();
      for (const task of projectTasks) {
        const key = timeline && task.milestone_id && milestones.has(task.milestone_id) ? task.milestone_id : null;
        const list = sections.get(key) ?? [];
        list.push(task);
        sections.set(key, list);
      }
      const keys = timeline ? [...milestones.keys(), null] : [null];
      return <article key={scope} className="work-overview-group">
        <header>
          <button type="button" className="link" onClick={() => choose(scope)}>
            <span>{name}</span><ArrowUpRight size={14} aria-hidden="true" />
          </button>
          {project?.target_date && <span>{shortDate(project.target_date, locale)}</span>}
        </header>
        {keys.map(key => {
          const rows = sections.get(key);
          if (!rows) return null;
          const ms = key && milestones.get(key);
          if (timeline) rows.sort((a, z) => (a.due_date || "9999").localeCompare(z.due_date || "9999"));
          return <div key={key ?? "none"} className="work-overview-section">
            {timeline && <div className="work-overview-ms">
              <Diamond size={13} aria-hidden="true" />
              <strong>{ms ? b(ms.title) : t("workNoMilestone")}</strong>
              {ms && ms.target_date && <span>{shortDate(ms.target_date, locale)}</span>}
            </div>}
            {rows.map(task => {
              const title = b(task.title);
              const milestone = task.milestone_id && milestones.get(task.milestone_id);
              const action = t(task.status === "done" ? "workReopen" : "advance");
              return <div key={task.id} className="work-overview-row" data-task-id={task.id}>
                <button type="button" className="work-overview-title" onClick={() => open(task.id)}
                  aria-label={t("workOpenTask", { title })}>
                  {title}
                  <small>{[!timeline && milestone ? b(milestone.title) : "", task.priority,
                    task.due_date ? shortDate(task.due_date, locale) : fmtTaskEstimate(task.estimate_min, task.appetite_blocks)
                  ].filter(Boolean).join(" · ")}</small>
                </button>
                <span className="work-overview-status" data-status={task.status}>{t(statusLabel[task.status])}</span>
                {writable && <button type="button" className="link" onClick={() => advance(task)}
                  aria-label={action + " · " + title}>{action}</button>}
              </div>;
            })}
          </div>;
        })}
      </article>;
    })}
  </section>;
}
