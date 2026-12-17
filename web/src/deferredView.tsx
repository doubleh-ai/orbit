import { useContext, useEffect, useState, type ComponentType, type ReactNode } from "react";
import { AppContext } from "./ctx";
import { makeT } from "./i18n/dictionary";

// Cache only module code. A late download must never mount a page after
// navigation, reopen a closed dialog, or bring back another account's props.
export function deferredView<P extends object>(
  load: () => Promise<ComponentType<P>>,
  wrapPending?: (props: P, notice: ReactNode) => ReactNode,
) {
  let ready: ComponentType<P> | undefined;
  let pending: Promise<ComponentType<P>> | undefined;
  function request() {
    return pending ??= load().then(view => ready = view).catch(error => {
      pending = undefined;
      throw error;
    });
  }
  function Deferred(props: P) {
    const app = useContext(AppContext);
    const [View, setView] = useState(() => ready);
    const [attempt, retry] = useState(0);
    const [failed, setFailed] = useState(false);
    useEffect(() => {
      if (View) return;
      let current = true;
      request().then(view => {
        if (current) setView(() => view);
      }, () => {
        if (current) setFailed(true);
      });
      return () => { current = false; };
    }, [attempt, View]);
    if (View) return <View {...props} />;
    const t = app?.t ?? makeT(document.documentElement.lang.startsWith("zh") ? "zh" : "en");
    const notice = failed ? (
      <section className="page-load-error" role="alert">
        <strong>{t("viewUnavailable")}</strong>
        <p>{t(attempt ? "viewRefreshHelp" : "viewRetryHelp")}</p>
        <div>
          <button type="button" className="btn" onClick={() => { setFailed(false); retry(n => n + 1); }}>{t("viewRetry")}</button>
          {attempt > 0 && <button type="button" className="btn ghost" onClick={() => window.location.reload()}>{t("workspaceRetry")}</button>}
        </div>
      </section>
    ) : <p className="page-load-wait" role="status">{t("loading")}</p>;
    return wrapPending ? wrapPending(props, notice) : notice;
  }
  Deferred.preload = () => { void request().catch(() => undefined); };
  return Deferred;
}
