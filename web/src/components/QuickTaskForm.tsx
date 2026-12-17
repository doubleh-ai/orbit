import { useEffect, useLayoutEffect, useState } from "react";
import { useApp } from "../ctx";
import { PlusIcon } from "./Icons";

interface Props {
  projectId: number;
  milestoneId?: number;
  life?: boolean;
}

// A form belongs to a project and (optionally) a milestone. Keep pending
// requests with that draft as well, so navigating back cannot submit twice.
export function QuickTaskForm(props: Props) {
  const { state } = useApp();
  const scope = props.projectId + "/" + (props.milestoneId ?? "");
  return <ScopedTaskInput key={state.user.id + "/" + scope} {...props} scope={scope} />;
}

function ScopedTaskInput({ projectId, milestoneId, life, scope }: Props & { scope: string }) {
  const { drafts, t, run } = useApp();
  const [draft, setDraft] = useState(() => drafts.task.get(scope));
  const pending = draft?.pending;
  // An exact retry in the command bar may have confirmed this draft.
  useLayoutEffect(() => {
    if (draft?.unconfirmed && !drafts.task.has(scope)) setDraft(undefined);
  });
  useEffect(() => {
    if (!pending) return;
    let current = true;
    void pending.then(() => {
      if (current) setDraft(drafts.task.get(scope));
    });
    return () => { current = false; };
  }, [pending, drafts, scope]);

  function change(title: string) {
    if (drafts.task.get(scope)?.pending) return;
    if (title) drafts.task.set(scope, { projectId, milestoneId, title });
    else drafts.task.delete(scope);
    setDraft(drafts.task.get(scope));
  }
  function submit() {
    const current = drafts.task.get(scope);
    const title = current?.title.trim();
    if (!current || !title || current.pending) return;
    const payload = { project_id: projectId, title, milestone_id: milestoneId };
    const request = run(() => drafts.creations.submit("/api/tasks", payload)).then(result => {
      if (drafts.task.get(scope)?.pending !== request) return;
      if (result !== undefined) drafts.task.delete(scope);
      else drafts.task.set(scope, { ...current, unconfirmed: drafts.creations.unresolvedId("/api/tasks", payload) });
    });
    const saving = { ...current, pending: request };
    drafts.task.set(scope, saving);
    setDraft(saving);
  }
  return (
    <form className="proj-quick-add" onSubmit={event => { event.preventDefault(); submit(); }}>
      <PlusIcon size={life ? 15 : 14} />
      <input name="title" className="plain" value={draft?.title ?? ""} readOnly={!!pending}
        onChange={event => change(event.target.value)} maxLength={120}
        placeholder={t(life ? "lifePh" : "taskPh")} aria-label={t(life ? "lifePh" : "newTask")} />
      <button className="btn primary sm" type="submit" disabled={!!pending}>{t(life ? "add" : "newTask")}</button>
    </form>
  );
}
