import { useEffect, useLayoutEffect, useState } from "react";
import { ApiError } from "./api";

// A tab may be restored long after a shared link has been revoked or replaced.
export function useGuestRefresh() {
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    const check = () => {
      if (document.visibilityState === "visible") setAttempt(n => n + 1);
    };
    const restore = (event: PageTransitionEvent) => { if (event.persisted) check(); };
    document.addEventListener("visibilitychange", check);
    window.addEventListener("pageshow", restore);
    return () => {
      document.removeEventListener("visibilitychange", check);
      window.removeEventListener("pageshow", restore);
    };
  }, []);
  return { attempt, retry: () => setAttempt(n => n + 1) };
}

// Finance views conceal amounts while hidden or offline. A live summary reads
// the latest totals, whereas an immutable report only checks that access remains.
export function useGuestStatement<T>(
  token: string,
  fetchView: (token: string, signal: AbortSignal, revalidate: boolean) => Promise<T | undefined>,
) {
  const { attempt, retry } = useGuestRefresh();
  const [data, setData] = useState<T>();
  const [failure, setFailure] = useState<"gone" | "retry" | "offline">();
  useLayoutEffect(() => {
    let request: AbortController | undefined;
    let timer: number | undefined;
    let checkedAt = 0;
    function stop() {
      window.clearTimeout(timer);
      request?.abort();
      request = undefined;
      checkedAt = 0;
    }
    function conceal(reason?: typeof failure) {
      stop();
      setData(undefined);
      setFailure(reason);
    }
    async function read() {
      if (document.hidden || request) return;
      if (!navigator.onLine) return conceal("offline");
      window.clearTimeout(timer);
      const controller = new AbortController();
      request = controller;
      timer = window.setTimeout(() => controller.abort(), 15_000);
      try {
        const value = await fetchView(token, controller.signal, !!checkedAt);
        if (request !== controller) return;
        if (value !== undefined) setData(value);
        else if (!checkedAt) return conceal("retry");
        request = undefined;
        checkedAt = Date.now();
        window.clearTimeout(timer);
        timer = window.setTimeout(read, 30_000);
      } catch (err) {
        if (request !== controller) return;
        conceal(err instanceof ApiError && [401, 403, 404, 410, 422].includes(err.status) ? "gone" : "retry");
      }
    }
    const hide = () => conceal();
    const visibility = () => { if (document.hidden) hide(); };
    const offline = () => conceal("offline");
    const online = () => { if (!document.hidden && !checkedAt && !request) retry(); };
    const focus = () => { if (checkedAt && Date.now() - checkedAt > 1000) void read(); };
    document.addEventListener("visibilitychange", visibility);
    window.addEventListener("pagehide", hide);
    window.addEventListener("offline", offline);
    window.addEventListener("online", online);
    window.addEventListener("focus", focus);
    conceal();
    // Coalesce visibility, page-cache and network events on the same wake.
    timer = window.setTimeout(read, attempt ? 60 : 0);
    return () => {
      stop();
      document.removeEventListener("visibilitychange", visibility);
      window.removeEventListener("pagehide", hide);
      window.removeEventListener("offline", offline);
      window.removeEventListener("online", online);
      window.removeEventListener("focus", focus);
    };
  }, [token, attempt, fetchView]);
  return { data, failure, retry };
}
