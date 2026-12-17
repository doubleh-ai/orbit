import { createContext, useContext, useEffect, useId, useLayoutEffect, useRef, useState } from "react";
import { api, ApiError, newUploadId } from "../api";
import { useApp, type WorkspaceDrafts } from "../ctx";
import { isTemporaryDevice } from "../devicePrivacy";
import { currentOfflineEpoch } from "../offlineVault";
import { facts, mailConnection } from "../mailFacts";
import { saveReviewedMail, type ReviewedMail } from "../privateInbox";
import { candidates, ConnectionPreview, FlightTimes, flightSelection, latestState, ReviewedFlight } from "./ReviewedFlight";
import "./google-mail-review.css";

type Match = { id: string; from: string; subject: string };
type List = { matches: Match[]; expires: number; older?: boolean };
type Mail = Match & { view: string; text: string; excerpt?: boolean; expires: number; revision: string };
type RequestTask = (fn: () => Promise<void>) => void;
const pasted = new WeakMap<WorkspaceDrafts, string>();
// Only the failure flag may leave the hidden review while access is unverified.
export const MailSaveFailure = createContext<((failed: boolean) => void) | null>(null);
const endpoint = "/api/google/mail";
const current = (expires: number) => expires * 1000 > Date.now();

export function GoogleMailMessages({ revision, pending, run, refresh }: {revision: string; pending: boolean; run: RequestTask; refresh: () => void}) {
  const { t } = useApp();
  const [view] = useState(newUploadId);
  const [list, setList] = useState<List>();
  const [mail, setMail] = useState<Mail>();
  const [notice, setNotice] = useState("");
  const [saving, setSaving] = useState(false);
  const active = useRef<AbortController>();
  const expires = mail?.expires ?? list?.expires;
  function cancelRead() {
    const controller = active.current;
    active.current = undefined;
    controller?.abort();
  }
  function reset(reason: string) {
    cancelRead();
    setMail(undefined);
    setList(undefined);
    setSaving(false);
    setNotice(reason);
  }
  useLayoutEffect(() => cancelRead, []);
  useEffect(() => {
    if (!expires) return;
    const expire = () => reset("gMailExpired");
    const timer = window.setTimeout(expire, expires * 1000 - Date.now());
    const check = () => { if (!current(expires)) expire(); };
    document.addEventListener("visibilitychange", check);
    return () => { clearTimeout(timer); document.removeEventListener("visibilitychange", check); };
  }, [expires]);

  function read(row?: Match, older = false) {
    if (pending || saving) return;
    run(async () => {
      if (row && (!list || !current(list.expires))) return reset("gMailExpired");
      setMail(undefined);
      setNotice("");
      if (!row && !older) setList(undefined);
      const controller = new AbortController();
      active.current = controller;
      const timer = window.setTimeout(() => controller.abort(), 20000);
      try {
        if (!row) {
          const result = await api<List>(endpoint, "POST", { view, revision, older_trip: older || undefined }, undefined, controller.signal);
          if (active.current !== controller) return;
          if (!current(result.expires)) return reset("gMailExpired");
          setList({ ...result, older });
        } else {
          const result = await api<Pick<Mail, "text" | "excerpt" | "expires">>(
            endpoint, "POST", { message: row.id, revision, view }, undefined, controller.signal);
          if (active.current !== controller) return;
          if (!current(result.expires)) return reset("gMailExpired");
          setMail({ ...row, ...result, revision, view });
        }
      } catch (error) {
        if (active.current !== controller) return;
        if (error instanceof ApiError && [403, 409].includes(error.status)) {
          reset(error.status === 403 ? "google_inactive" : "gMailExpired");
        } else setNotice(row ? "gMailReadFailed" : older ? "gMailOlderFailed" : "gMailSearchFailed");
      } finally {
        clearTimeout(timer);
        if (active.current === controller) active.current = undefined;
      }
    });
  }

  return <div className="stack og-mail-picker">
    <button className="btn primary" type="button" disabled={pending || saving} onClick={() => read()}>
      {t(notice === "gMailSearchFailed" ? "gMailSearchRetry" : "gFind")}
    </button>
    {notice && <p className="small" role="alert">{t(notice)}</p>}
    {list?.matches.length === 0 && <>
      {!notice && <p className="small" role="status">{t(list.older ? "gMailEmpty" : "gMailRecentEmpty")}</p>}
      {!list.older && <button className="btn" type="button" disabled={pending || saving}
        onClick={() => read(undefined, true)}>{t("gMailOlder")}</button>}
    </>}
    {list?.matches.map(row => <button className="og-mail" type="button" key={row.id}
      aria-pressed={mail?.id === row.id} disabled={pending || saving} onClick={() => {
        if (mail?.id !== row.id) read(row);
      }}>
      <strong>{row.subject || t("gMailNoSubject")}</strong><small>{row.from}</small>
    </button>)}
    {mail && <MailReview key={mail.id} mail={mail} pending={pending}
      onSaving={setSaving} invalidate={(reason) => { reset(reason); refresh(); }} />}
  </div>;
}

// A reservation reference can look exactly like a flight. Test each occurrence
// separately so an actual flight elsewhere in the same message still matches.
type ReviewProps = { onOpen?: (id:string) => void; onLeave?: () => void; copy?: string; mail?: Mail; pending?: boolean; onSaving?: (active: boolean) => void; invalidate?: (reason: string) => void };
export function MailReview({ mail, copy, onOpen, onLeave, pending, onSaving, invalidate }: ReviewProps) {
  const { state, t, b, drafts, openMailDraft, reload, offline } = useApp();
  const uid = state.user.id;
  // A number of carriers repeat the subject verbatim on the first body line.
  const original = mail ? [mail.subject.trim() !== mail.text.split("\n",1)[0].trim() ? mail.subject : "", mail.text]
    .filter(Boolean).join("\n") : copy;
  const [draft, setDraft] = useState(() => original ?? pasted.get(drafts) ?? "");
  const edited = original !== undefined && draft !== original;
  const [selection, setSelection] = useState("");
  const [who, setWho] = useState<string[]>([]);
  const summaryId = useId();
  const saveButton = useRef<HTMLButtonElement>(null);
  const restoreSave = useRef(false);
  const reportFailure = useContext(MailSaveFailure);
  const [notice, setNotice] = useState("");
  const [saved, setSaved] = useState<{id: string; duplicate: boolean; tripId?: number; info: ReviewedMail; connectionChanged: boolean}>();
  const [saving, setSaving] = useState(false);
  const active = useRef<AbortController>();
  const tooLong = draft.length > 16000;
  const { flights, fields, pairs } = facts(tooLong ? "" : draft);
  const matches = candidates(state, flights);
  const linked = matches.find(c => c.stamp === selection);
  const changed = !!selection && selection !== "text" && selection !== "stale" && !linked;
  const ready = !!linked && !!linked.item.version && (linked.people.length === 1 || who.length > 0);
  const connection = !saved && !offline && ready && linked && !mail?.excerpt
    ? mailConnection(state, linked.item, flightSelection(linked, who).travelers, draft) : undefined;
  // A disappearing flight must never turn the same tap into a text-only save.
  const textOnly = (!matches.length && !selection) || selection === "text";
  const allowed = (textOnly || ready) && (!offline || (textOnly && !mail));
  const canSave = allowed && !!draft.trim() && !tooLong && !pending && !saving && !saved;
  const summary = ready && linked
    ? [linked.item.badge, linked.item.date, ...flightSelection(linked, who).travelers.map(name => "@" + name)].join(" · ")
    : "";
  const retrying = notice === "gMailSaveFailed" || notice === "gMailRetryReady";
  useLayoutEffect(() => () => active.current?.abort(), []);
  useLayoutEffect(() => {
    if (!reportFailure || !mail || !offline || !retrying) return;
    restoreSave.current = true;
    reportFailure(true);
    return () => reportFailure(false);
  }, [reportFailure, mail, offline, retrying]);
  useLayoutEffect(() => {
    if (!restoreSave.current || !retrying || !canSave) return;
    const button = saveButton.current;
    if (!button?.getClientRects().length || document.hidden) return;
    restoreSave.current = false;
    setNotice("gMailRetryReady");
    if (document.activeElement === document.body || document.activeElement === button) {
      button.scrollIntoView({block:"center", behavior:"instant"});
    }
  }, [canSave, retrying]);
  useLayoutEffect(() => {
    if (!changed || saved) return;
    active.current?.abort();
    select("stale");setNotice("gMailLegChanged");
    setSaving(false);onSaving?.(false);
  }, [changed, saved, onSaving]);

  function select(value: string, travelers: string[] = []) {
    restoreSave.current = false;
    setSelection(value);
    setWho(travelers);
    setNotice("");
  }

  async function save() {
    if (!canSave || active.current) return;
    const controller = new AbortController();
    active.current = controller;
    setSaving(true);onSaving?.(true);setNotice("");
    const epoch = currentOfflineEpoch();
    let connectionChanged = false;
    let expires = mail?.expires;
    const valid = () => !controller.signal.aborted && epoch === currentOfflineEpoch() && (!expires || current(expires));
    const timer = window.setTimeout(() => controller.abort(), 16000);
    try {
      if (linked) {
        const fresh = await latestState(controller.signal);
        const currentMatch = candidates(fresh, flights).find(c => c.stamp === selection);
        if (fresh.user.id !== uid || !currentMatch) {
          select("stale");setNotice("gMailLegChanged");void reload();
          return;
        }
        const latest = mail?.excerpt ? undefined
          : mailConnection(fresh, currentMatch.item, flightSelection(currentMatch, who).travelers, draft);
        connectionChanged = latest?.next.id !== connection?.next.id || latest?.next.version !== connection?.next.version;
      }
      let sourceKey = "";
      if (mail) {
        const check = await api<{valid: boolean; expires: number; source_key: string}>(endpoint, "POST",
          { message: mail.id, check: true, revision: mail.revision, view: mail.view }, undefined, controller.signal);
        if (!check.valid || !current(check.expires)) return invalidate?.("gMailExpired");
        if (!/^[0-9a-f]{64}$/.test(check.source_key)) throw new Error("Missing mail reference");
        sourceKey = check.source_key;
        expires = Math.min(check.expires, mail.expires);
      }
      if (!valid()) throw new Error("Expired review");
      const info: ReviewedMail = {
        source: mail ? "gmail" : "paste", edited, excerpt: !!mail?.excerpt,
        flight: linked && flightSelection(linked, who),
      };
      const tripId = linked?.trip.id;
      const result = await saveReviewedMail(uid, draft.trim(), tripId, info, sourceKey, valid);
      if (!valid()) return;
      if (original === undefined) pasted.delete(drafts);
      setSaved({...result, tripId, info, connectionChanged});
      if (connectionChanged) void reload();
    } catch (error) {
      if (mail && error instanceof ApiError && [403, 409].includes(error.status)) {
        invalidate?.(error.status === 403 ? "google_inactive" : "gMailExpired");
      } else if (!controller.signal.aborted || active.current === controller) setNotice("gMailSaveFailed");
    } finally {
      clearTimeout(timer);
      active.current = undefined;
      setSaving(false);onSaving?.(false);
    }
  }

  return <div className="stack og-mail-review">
    {mail?.excerpt && <span className="notice warn small">{t("gExcerpt")}</span>}
    <label className="field"><span>{t("gPreview")}</span>
      <textarea className="area" rows={5} value={draft} disabled={pending || saving || !!saved} onChange={event => {
        const value = event.target.value;
        if (original === undefined) pasted.set(drafts, value);
        setDraft(value);
        select("");
      }} />
    </label>
    {edited && !saved && <details className="mail-source small">
      <summary>{t("gMailCompare")}</summary><div>{original}</div>
    </details>}
    {tooLong && <span role="alert" className="small">{t("gMailTooLong")}</span>}
    {draft.trim() && !tooLong && <div className="og-banner small stack">
      {!saved && fields.length > 0 && <div>{t(edited || !mail ? "gDraftFacts" : "gOrigin")} · {fields.slice(0, 12).join(" · ")}
        {fields.length > 12 && <details className="mail-source">
          <summary>{t("todayFurther", {n: fields.length - 12})}</summary>
          <div>{fields.slice(12).join(" · ")}</div>
        </details>}</div>}
      {!saved && !!pairs.length && <div><small>{t(edited || !mail ? "gDraftChange" : "gPossible")}</small>
        {pairs.slice(0, 8).map(pair => <strong className="tnum" key={pair}>{pair}</strong>)}
        {pairs.length > 8 && <details className="mail-source">
          <summary>{t("todayFurther", {n: pairs.length - 8})}</summary>
          <div className="tnum">{pairs.slice(8).join("\n")}</div>
        </details>}</div>}
      {saved ? <><p role="status">{t(saved.duplicate ? "gMailDuplicate" : "gMailSaved")}</p>
        {saved.tripId && saved.info.flight && <ReviewedFlight key={saved.id}
          id={saved.id} tripId={saved.tripId} flight={saved.info.flight} text={draft} excerpt={saved.info.excerpt}
          connectionChanged={saved.connectionChanged} onOpen={onLeave}/>}
      </> : matches.length || selection === "stale" ? <>
        {!!matches.length && <small>{t("gMatchHint")}</small>}
        <fieldset disabled={saving || pending} className="og-mail-options">
          <legend>{t("gItinerary")}</legend>
          {matches.map(({item,trip,people,stamp}) => <div key={item.id}>
            <label className="og-mail-choice">
              <input type="radio" name="mail-flight" value={item.id} checked={selection === stamp}
                disabled={!item.version || !people.length} onChange={() => select(stamp)} />
              <span><strong>{b(trip.name)} · {item.badge}</strong>
                <span>{b(item.title)}</span><FlightTimes item={item}/>
                {(people.length <= 1 || (matches.length > 1 && linked?.item.id !== item.id)) &&
                  <small>{t("gWho")} · {people.map(p => p.display_name + " @" + p.username).join(" / ") || t("gCheckWho")}</small>}
              </span>
            </label>
            {people.length > 1 && (linked?.item.id === item.id || (matches.length === 1 && !selection)) &&
              <div className="og-mail-travelers" role="group" aria-label={t("gCheckWho") + " · " + item.badge + " · " + item.date}>
              <strong>{t("gCheckWho")}</strong>
              {people.map(person => <label className="og-mail-choice" key={person.username}>
                <input type="checkbox" disabled={!item.version} value={person.username} checked={who.includes(person.username)} onChange={e => {
                  select(stamp, e.target.checked ? [...who,person.username] : who.filter(x => x !== person.username));
                }} />
                <span>{person.display_name} @{person.username}</span>
              </label>)}
            </div>}
            {linked?.item.id === item.id && connection && <ConnectionPreview value={connection}/>}
          </div>)}
          <label className="og-mail-choice"><input type="radio" name="mail-flight" value="text"
            checked={selection === "text"} onChange={() => select("text")}/>{t("gMailTextOnly")}</label>
        </fieldset>
      </> : <p>{t(flights.size ? "gNoMatch" : "gMailNoFlight")}</p>}
    </div>}
    {saved ? <button type="button" className="btn" data-open-mail onClick={() => (onOpen ?? openMailDraft)(saved.id)}>{t("gOpenMail")}</button>
      : isTemporaryDevice() ? <p className="small">{t("gShareOff")}</p> : <>
        {offline && (!textOnly || mail) && <small>{t("searchOffline")}</small>}
        {notice && <small role={notice === "gMailRetryReady" ? "status" : "alert"}>{t(notice)}</small>}
        <div className="og-mail-action">
          <div id={summaryId} className="small" aria-live="polite">
            {summary && <strong>{summary}</strong>}
            {t(textOnly ? "gMailConfirmText" : ready ? "gMailConfirmFlight" : "gMailSelect")}
          </div>
          <button type="button" ref={saveButton} className="btn primary" aria-describedby={summaryId}
            disabled={!canSave} onClick={save}>
            {t(saving ? "gLoading" : retrying ? "gMailRetrySave" : "gMailConfirmSave")}
          </button>
        </div>
      </>}
  </div>;
}
