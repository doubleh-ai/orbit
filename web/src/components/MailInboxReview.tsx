import { useLayoutEffect, useRef, useState } from "react";
import { useApp } from "../ctx";
import { currentOfflineEpoch } from "../offlineVault";
import { savedMail, watchInbox, type LocalDraft, type ReviewedMail } from "../privateInbox";
import type { IngestTarget } from "../chatDraft";
import { MailReview } from "./GoogleMailReview";
import { ReviewedFlight } from "./ReviewedFlight";

export function MailSummary({mail, brief}: {mail: ReviewedMail; brief?: boolean}) {
  const { t } = useApp();
  const flight = mail.flight;
  return <span className="mail-summary">
    {t(mail.source === "gmail" ? "gMailSource" : "gMailManual")}
    {mail.edited && <> · {t("gMailEdited")}</>}
    {mail.excerpt && <> · {t("gMailExcerpt")}</>}
    {!brief && flight && <> · {flight.badge} · {flight.date} · {flight.travelers.map(name => "@"+name).join(" / ")}</>}
  </span>;
}

type Props = {
  id: string;
  close: () => void;
  show: (id: string) => void;
  onCopy: (entry: LocalDraft, target: IngestTarget, current: () => boolean) => Promise<void>;
  targets: {id: IngestTarget; label: string}[];
};

export function MailInboxReview({id, close, show, onCopy, targets}: Props) {
  const { state, t } = useApp();
  const uid = state.user.id;
  const [row,setRow] = useState<LocalDraft>();
  const [error,setError] = useState("");
  const [retry,setRetry] = useState(0);
  const [editing,setEditing] = useState(false);
  const [busy,setBusy] = useState(false);
  const panel = useRef<HTMLDivElement>(null);
  const copying = useRef(false);
  useLayoutEffect(() => {
    let live = true, seq = 0;
    const epoch = currentOfflineEpoch();
    function refresh() {
      const request = ++seq;
      const applicable = () => live && seq === request && currentOfflineEpoch() === epoch;
      void savedMail(uid,id).then(draft => {
        if (!applicable()) return;
        setRow(draft); setError(draft ? "" : "gMailMissing");
        if (!draft) setEditing(false);
      }).catch(() => {
        // A failed focus refresh is not a deletion. Keep an edited copy mounted
        // but unavailable until the original has been verified on this device.
        if (applicable()) setError("gMailLocalError");
      });
    }
    refresh();
    const stop = watchInbox(refresh);
    panel.current?.focus();
    return () => { live=false; stop(); };
  },[uid,id,retry]);

  async function copy(target?: IngestTarget) {
    if (copying.current) return;
    copying.current=true; setBusy(true); setError("");
    const epoch=currentOfflineEpoch();
    const current = () => !!panel.current && currentOfflineEpoch() === epoch;
    try {
      const draft=await savedMail(uid,id);
      if (!current()) return;
      if (!draft) { setRow(undefined); setError("gMailMissing"); return; }
      if (target) await onCopy(draft,target,current);
      else setEditing(true);
    } catch { setError("gMailLocalError"); }
    finally { copying.current=false;setBusy(false); }
  }
  return <div className="mail-inbox-review stack" ref={panel} tabIndex={-1}>
    <button className="today-text-link" type="button" disabled={busy} onClick={() => editing ? setEditing(false) : show("")}>
      {t(editing ? "gMailBack" : "gMailBackInbox")}
    </button>
    {error && <p className="small" role="alert">{t(error)}</p>}
    {error==="gMailLocalError" && <button type="button" className="btn" onClick={()=>setRetry(n=>n+1)}>{t("viewRetry")}</button>}
    {!row && !error && <p role="status">{t("gLoading")}</p>}
    {row?.mail && (editing
      ? <div hidden={!!error} className={error ? undefined : "stack"}>
        <small>{t("gMailNewCopy")}</small>
        <MailReview copy={row.text} onOpen={next => {
          // Saving an unchanged copy can return this very same inbox record.
          setEditing(false);
          if (next === id) panel.current?.focus();
          else show(next);
        }} onLeave={close}/>
      </div>
      : !error && <>
        <MailSummary mail={row.mail} brief/>
        <div className="mail-inbox-text" tabIndex={0}>{row.text}</div>
        {row.tripId && row.mail.flight && <ReviewedFlight id={id} tripId={row.tripId} flight={row.mail.flight} text={row.text} excerpt={row.mail.excerpt} onOpen={close}/>}
        <button className="btn" type="button" disabled={busy} onClick={()=>void copy()}>{t("gMailRecheck")}</button>
        <details className="mail-other small"><summary>{t("gMailOther")}</summary>
          <p>{t("gMailOtherHint")}</p>
          <div className="row-gap wrap">{targets.filter(target=>target.id!=="auto").map(target =>
            <button key={target.id} className="btn sm" type="button" disabled={busy}
              onClick={()=>void copy(target.id)}>{t(target.label)}</button>)}</div>
        </details>
      </>)}
  </div>;
}
