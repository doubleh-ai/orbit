import { useCallback, useEffect, useRef, useState } from "react";
import { ArrowUpRight, X } from "lucide-react";
import { api } from "../api";
import { useApp, type Ctx } from "../ctx";
import type { Cabin } from "../types";

type ChatJob = {
  request_id: string; status: "running" | "done" | "cancelled" | "failed";
  stage: string; cabin: Cabin; background: boolean;
  created_at: number; updated_at: number; message_id: number | null;
};

// A single observer for Today and the dock. Never store a second copy of the prompt.
export function useChatJobs(uid: number | undefined, onDone: (jobs: ChatJob[]) => void) {
  const [listing, setListing] = useState<{ uid: number; jobs: ChatJob[] }>();
  const [revision, setRevision] = useState(0);
  const refresh = useCallback(() => setRevision(value => value + 1), []);
  const last = useRef(listing);
  const completed = useRef(onDone);
  completed.current = onDone;
  useEffect(() => {
    if (!uid) { last.current = undefined; setListing(undefined); return; }
    let active = true;
    let timer: number;
    async function poll() {
      if (!active || document.hidden) return;
      let again = last.current && last.current.uid === uid && last.current.jobs.some(j => j.status === "running");
      try {
        const { jobs } = await api<{jobs: ChatJob[]}>("/api/chat/jobs");
        if (!active || document.hidden || !Array.isArray(jobs)) return;
        const previous = last.current && last.current.uid === uid ? last.current.jobs : [];
        const done = jobs.filter(j => j.status === "done" &&
          !previous.some(p => p.request_id === j.request_id && p.status === "done"));
        if (done.length) completed.current(done);
        last.current = { uid: uid!, jobs };
        setListing(last.current);
        again = jobs.some(j => j.status === "running");
      } catch {
        // Never strand a retry if the optional progress endpoint is unavailable.
        // Receipt reconciliation still checks the idempotent request endpoint.
        if (active && !last.current) setListing({ uid:uid!, jobs:[] });
      }
      if (active && again && !document.hidden) timer = window.setTimeout(poll, 2400);
    }
    function resume() {
      if (document.hidden) window.clearTimeout(timer);
      else refresh();
    }
    void poll();
    document.addEventListener("visibilitychange", resume);
    return () => {
      active = false;
      window.clearTimeout(timer);
      document.removeEventListener("visibilitychange", resume);
    };
  }, [uid, revision, refresh]);
  const background = useCallback(async (id: string) => {
    const {status} = await api<{status:string}>("/api/chat/jobs/" + id + "/background", "POST");
    if (status === "pending") window.setTimeout(refresh, 1500);
    refresh();
  }, [refresh]);
  const acknowledge = useCallback(async (id: string) => {
    await api("/api/chat/jobs/" + id + "/ack", "POST");
    refresh();
  }, [refresh]);
  return { jobs: uid && listing?.uid === uid ? listing.jobs : [], ready: !!uid && listing?.uid === uid, background, acknowledge, refresh };
}

function jobTitle(job: ChatJob, t: Ctx["t"]) {
  if (job.status === "done") return t("chatJobDone");
  if (job.status === "failed") return t("chatJobFailed");
  if (job.status === "cancelled") return t("chatJobCancelled");
  return t(`chatStage_${job.stage === "responding" ? "seat_thinking" : job.stage}`, { name: "Navi" });
}

export function TodayChatJobs() {
  const { chatJobs, state, t, b, openDock, toast, locale, dockOpen } = useApp();
  const jobs = chatJobs.jobs.filter(job => {
    if (!job.background && dockOpen) return false;
    // Pending proposals already have a direct link in Today.
    return !job.message_id || !state.followups?.some(item => item.status === "waiting" && item.message_id === job.message_id);
  });
  if (!jobs.length) return null;
  return <section className="today-chat-jobs" aria-label={t("agentDock")}>
    {jobs.map(job => {
      const running = job.status === "running";
      const answer = state.messages.find(m => m.id === job.message_id);
      const date = new Date(job.created_at * 1000);
      return <div key={job.request_id} className="today-chat-job">
        <button type="button" onClick={() => openDock("router", undefined, job.message_id ?? undefined)}>
          <span className="job-dot" data-running={running} aria-hidden="true" />
          <span className="job-label"><strong>{jobTitle(job, t)}</strong>
            <small>{date.toLocaleString(locale === "zh" ? "zh-CN" : "en-US", {month:"numeric",day:"numeric",hour:"2-digit",minute:"2-digit"})}
              {answer && " · " + b(answer.content)}</small>
          </span>
          <span className="job-open">{t(job.message_id ? "chatJobOpen" : "chatJobResume")}<ArrowUpRight size={14} /></span>
        </button>
        {!running && <button type="button" className="icon-btn" aria-label={t("chatJobHide")}
          onClick={() => void chatJobs.acknowledge(job.request_id).catch(() => toast(t("actionFailed")))}><X size={16} /></button>}
      </div>;
    })}
  </section>;
}
