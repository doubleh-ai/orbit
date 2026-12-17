import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { CalendarClock, ChevronRight, FileText, Link2, Mail } from "lucide-react";
import { api, ApiError, SESSION_INVALIDATED } from "../api";
import { useApp, type GoogleTarget } from "../ctx";
import { GOOGLE_CONNECTIONS_OPEN } from "../googleAvailability";
import { Select } from "../ui";
import { clockIn, dateIn, wallTimeSeconds, offsetLabel } from "../time";
import { dayPreviewExpiry, rowsFor, type Day, type Row } from "../googleDay";
import { GOOGLE_RECEIPT, isTemporaryDevice } from "../devicePrivacy";
import { savedDriveDraft, saveReviewedFile, watchInbox } from "../privateInbox";
import { driveTarget } from "../googleFileLink";
import { currentOfflineEpoch } from "../offlineVault";
import { GoogleMailMessages, MailReview, MailSaveFailure } from "./GoogleMailReview";
import "./google-connections.css";

const options = {
  busy: ["gBusy", CalendarClock], events: ["gEvents", CalendarClock],
  calendar: ["gCalendar", CalendarClock], files: ["gFiles", FileText], mail: ["gMail", Mail],
  paste: ["gPaste", Mail],
} as const;
type Kind = Exclude<keyof typeof options,"paste">;
type Grant = { kind: Kind; paused: number; until: number; last_used: number; session: boolean; revision: string };
type Status = { demo: boolean; configured: boolean; picker: boolean; email: string; grants: Grant[]; access_revision: string };
// A stale reply can arrive after the local deadline, including on a device
// whose clock is ahead. Do not reinstall the expired grant or its email.
function activeStatus(info: Status): Status {
  const now = Date.now();
  const grants = info.grants.filter(g => !g.until || g.until * 1000 > now);
  if (grants.length === info.grants.length) return info;
  // An account-wide disconnect would now include unseen permissions.
  return {...info, grants, email:grants.length ? info.email : "", access_revision:""};
}
type RequestTask = (fn: () => Promise<void>) => void;
type FileInfo = { name: string; version: string; shared: boolean; kind: string; resolved_area?: string; selection?: string; truncated?: boolean; rows?: string[][]; cell_text?: string; pending?: boolean; text?: string; pdf?: string };
type PrivateCopy = { text: string; saved?: { id: string; duplicate: boolean } };
type FileView = FileInfo & { copy?: PrivateCopy; previousNote?: string; stale?: boolean };

function staleCopy(file: FileView | undefined, error: unknown): FileView | undefined {
  const transient = !(error instanceof ApiError) || error.status >= 500 || [408,429].includes(error.status);
  return transient && file && (file.copy || file.previousNote) ? {...file, stale:true} : undefined;
}
type CellReview = {name:string; target:string; before:string; warning?:string};
type Ticket = {ticket: string; preview?: Record<string, string>; receipt?: Receipt};
type Receipt = {status: string; link?: string};
const root = "/api/google/";
function post<T>(path: string, data: unknown) { return api<T>(root + path, "POST", data); }
const localZone = Intl.DateTimeFormat().resolvedOptions().timeZone;
const stamp = (time: number) => new Date(time * 1000).toLocaleString();
function CalendarRange({start,end,locale}:{start:string;end:string;locale:string}) {
  const from=Date.parse(start), to=Date.parse(end);
  const date=new Intl.DateTimeFormat(locale,{timeZone:localZone,year:"numeric",month:"short",day:"numeric"});
  const sameDay=dateIn(from,localZone)===dateIn(to,localZone);
  const first=offsetLabel(from,localZone), last=offsetLabel(to,localZone);
  const time=(ms:number,offset:string)=><bdi className="og-clock">
    {clockIn(ms,localZone)}{first!==last && " "+offset}
  </bdi>;
  return <div>
    <p>{date.format(from)} {sameDay
      ? <span className="og-range">{time(from,first)} – {time(to,last)}</span>
      : <>{time(from,first)}<br/>{date.format(to)} {time(to,last)}</>}</p>
    <span className="small muted">{localZone}{first===last && " · "+first}</span>
  </div>;
}

function errorKey(error: unknown) {
  return error instanceof ApiError && /^google_([a-z]+|calendar_pending|cell_pending|event_pending)$/.test(error.message) ? error.message : "google_unavailable";
}

function redirectValue(key: string) {
  try { return sessionStorage.getItem("orbit.google." + key); } catch { return null; }
}

export function GoogleConnections({ request, onHandled }: {
  request?: GoogleTarget;
  onHandled: (value: undefined) => void;
}) {
  const { state,t,b,offline,reload: refreshWorkspace } = useApp();
  const [status,setStatus] = useState<Status>();
  const [loadError,setLoadError] = useState("");
  const [checkingAccess,setCheckingAccess] = useState(false);
  const [mailNotSaved,setMailNotSaved] = useState(false);
  const [returned] = useState(() => {
    const match = /^#agents\?google=(busy|events|calendar|files|mail)$/.exec(window.location.hash);
    return match ? match[1] as Kind : undefined;
  });
  const [opened,setOpened] = useState(()=>GOOGLE_CONNECTIONS_OPEN && (!!returned || !!redirectValue("result") || !!redirectValue("open")));
  const [message,setMessage] = useState(()=>{
    if (!GOOGLE_CONNECTIONS_OPEN) return "";
    const result = redirectValue("result");
    // A redirect is not proof of a grant for this account.
    return result === "google_connected" ? "google_unconfirmed" : result || (returned ? "google_unconfirmed" : "");
  });
  const [returning,setReturning] = useState(!!message);
  const revealReturn = useRef(returning);
  const [kind,setKind] = useState<keyof typeof options>(()=>{
    if (returned) return returned;
    const saved = redirectValue("kind");
    return opened && saved && Object.keys(options).includes(saved) ? saved as Kind : "busy";
  });
  const [lifetime,setLifetime] = useState("session");
  const [tripId,setTripId] = useState("");
  const [logout,setLogout] = useState<string|false>(false);
  const [replace,setReplace] = useState("");
  // A replacement confirmation is scoped to the purpose, lifetime and observed permissions.
  const selection = JSON.stringify([kind, lifetime, tripId, status?.access_revision]);
  useEffect(() => { setReplace(""); }, [opened, selection, offline]);
  const [manual,setManual] = useState(false);
  const [pending,setPending] = useState(false);
  const guard = useRef(false);
  const seq = useRef(0);
  const activeCheck = useRef(0);
  const mounted = useRef<HTMLElement>(null);
  const redirectAttempt = useRef(0);
  const trips = state.projects.filter(p => p.domain==="trip" && p.end_date && p.end_date>=state.today);
  async function reload() {
    const request = ++seq.current;
    if (document.hidden || navigator.onLine === false) {
      setCheckingAccess(true);
      return;
    }
    activeCheck.current = request;
    try {
      const info = activeStatus(await api<Status>(root+"status"));
      if (seq.current === request) {
        setStatus(info); setLoadError(""); setCheckingAccess(false);
        // An opaque receipt reference is useful only with its original permission.
        if (!GOOGLE_CONNECTIONS_OPEN) return;
        try {
          for (const id of ["files","calendar"]) {
            const key = GOOGLE_RECEIPT+state.user.id+"."+id;
            const saved = sessionStorage.getItem(key);
            if (saved && !info.grants.some(g=>g.kind===id && !g.paused && saved.startsWith(g.revision+"."))) {
              sessionStorage.removeItem(key);
            }
          }
        } catch { /* Storage may be disabled. */ }
      }
    } catch (error) {
      if (seq.current === request) {
        // Hide the editor during a transient outage. Its in-memory draft may
        // only reappear if the next status has the same grant revision.
        if (error instanceof ApiError && error.status<500 && ![408,429].includes(error.status)) setStatus(undefined);
        setLoadError(errorKey(error)); setLogout(false); setCheckingAccess(false);
      }
    } finally {
      if (activeCheck.current === request) activeCheck.current = 0;
    }
  }
  // In-app jumps are scoped to the current user and consumed once. Only a
  // real OAuth redirect needs session storage to survive a page replacement.
  useEffect(() => {
    if (!request || pending) return;
    if (!GOOGLE_CONNECTIONS_OPEN) {
      mounted.current?.scrollIntoView({block:"nearest"});
      onHandled(undefined);
      return;
    }
    setReturning(false);
    if (request.section !== kind) {
      setKind(request.section);
      setLifetime("session");
      setTripId("");
      setMessage("");
    }
    setLogout(false);
    setOpened(true);
    if (opened) void reload();
  }, [request, pending]);
  // A frame can run before React commits a newly opened or lazy-loaded panel.
  // Consume the jump only once its destination is in the committed tree.
  useEffect(() => {
    if (!request || pending || !opened || request.section !== kind) return;
    const panel = mounted.current;
    if (!panel) return;
    const target = panel.querySelector<HTMLButtonElement>(".og-grid:not([hidden]) .og-nav [aria-pressed=true]")
      ?? panel.querySelector<HTMLButtonElement>(".og-banner button");
    target?.focus({preventScroll:true});
    panel.scrollIntoView({block:"start", inline:"nearest"});
    onHandled(undefined);
  }, [request, pending, opened, kind, onHandled]);
  useEffect(() => {
    if (returned && window.location.hash === "#agents?google=" + returned) {
      history.replaceState(history.state, "", "#agents");
    }
    try {
      sessionStorage.removeItem("orbit.google.result");
      sessionStorage.removeItem("orbit.google.open");
      sessionStorage.removeItem("orbit.google.kind");
    } catch { /* In-app navigation also works without storage. */ }
    // Hide the last account's results before waiting for a new session check.
    // Keeping the editor mounted preserves a draft only for the same revision.
    // While closed for rollout, only check Orbit's local grant status for
    // revocation. No tools, redirects or provider reads are mounted.
    const watchGrants = opened || !GOOGLE_CONNECTIONS_OPEN;
    const check = () => {
      if (!watchGrants) return;
      setCheckingAccess(true);
      if (!offline) void reload();
    };
    if (opened) mounted.current?.scrollIntoView({block:"nearest"});
    if (watchGrants) check();
    else {setStatus(undefined); setLoadError(""); setLogout(false); setCheckingAccess(false);}
    const clear = () => {redirectAttempt.current++;seq.current++;setStatus(undefined);setLogout(false);setMessage("");};
    const changed = (scope: string) => {
      if (!watchGrants) return;
      setLogout(false);
      setStatus(info => info && ({...info,grants:info.grants.filter(g=>scope!=="all" && scope!==g.kind)}));
      check();
    };
    let updates: BroadcastChannel|undefined;
    if (watchGrants) try {
      updates = new BroadcastChannel("orbit:google-access");
      updates.onmessage = event => changed(event.data);
    } catch { /* Focus and periodic checks also cover other devices. */ }
    window.addEventListener(SESSION_INVALIDATED,clear);
    const timer = opened ? window.setInterval(()=>{
      // Polling and the network deadline are both 15 seconds. A poll must
      // not supersede a stalled check just before its retry action appears.
      if (opened && !offline && !document.hidden && !activeCheck.current) void reload();
    },15000) : undefined;
    window.addEventListener("focus",check);
    document.addEventListener("visibilitychange",check);
    return ()=>{redirectAttempt.current++;seq.current++;updates?.close();window.removeEventListener(SESSION_INVALIDATED,clear);clearInterval(timer);window.removeEventListener("focus",check);document.removeEventListener("visibilitychange",check);};
  },[opened,offline]);
  useEffect(()=>{
    if (!status) return;
    if (logout && status.access_revision!==logout) {setLogout(false);setMessage("google_permissions");}
    const due = status.grants.filter(g=>g.until>0).map(g=>g.until*1000);
    if (!due.length) return;
    const timer=window.setTimeout(()=>{
      setStatus(info=>info && activeStatus(info));
      void reload();
    },Math.max(0,Math.min(2_147_483_647, Math.min(...due)-Date.now()+1)));
    return ()=>clearTimeout(timer);
  },[status,logout]);
  const run: RequestTask = async fn => {
    if(guard.current) return;
    guard.current=true;setReturning(false);setMessage("");setPending(true);
    try { await fn(); } catch(error) {setMessage(errorKey(error));}
    finally {await reload();guard.current=false;setPending(false);}
  };
  const grant = status?.grants.find(g=>g.kind===kind);
  const resultRef = useRef<HTMLDivElement>(null);
  const checking = offline || checkingAccess;
  const visible = !checking && !loadError;
  // Once this purpose is verified, a later pause or removal is a decision,
  // not another incomplete callback. Never resurrect a previous scope error.
  const accessResult = message === "google_connected" || message === "google_unconfirmed" || message === "google_scope";
  const feedback = !accessResult ? message : grant ? (grant.paused ? "" : "google_connected")
    : message === "google_connected" ? "" : message;
  const returnNotice = returning && !!feedback && kind !== "paste";
  useLayoutEffect(() => {
    if (!visible || !status || pending || feedback === message) return;
    setMessage(feedback);
    if (!feedback) setReturning(false);
  }, [visible, status, pending, feedback, message]);
  function recheck() {
    revealReturn.current = returnNotice;
    setCheckingAccess(true);
    void reload();
  }
  useLayoutEffect(() => {
    // The redirect runs before the permissions arrive. Align once, after
    // the result exists. Background status polls must not pull users back.
    if (!returnNotice || !opened || !revealReturn.current || checking) return;
    const target = loadError ? mounted.current?.querySelector<HTMLElement>(".og-retry") : resultRef.current;
    if (!target) return;
    revealReturn.current = false;
    target.focus({preventScroll:true});
    target.scrollIntoView({block:"start", inline:"nearest", behavior:"instant"});
  }, [returnNotice, opened, checking, loadError, status]);
  useLayoutEffect(() => {
    // Only reveal feedback from a completed operation. The mobile settings
    // switcher overlays the scroller, even when the result is in the viewport.
    if (!returnNotice && opened && !pending && message && message !== "google_connected") {
      resultRef.current?.scrollIntoView({block:"nearest", inline:"nearest", behavior:"instant"});
    }
  }, [pending, message, opened, returnNotice]);
  function updateAccess(action: string) {
    if (action === "disconnect" || kind === "busy" || kind === "events") void refreshWorkspace();
    const scope = action === "disconnect" ? "all" : kind;
    if (["disconnect","pause","remove"].includes(action)) {
      window.dispatchEvent(new CustomEvent("orbit:google-access", {detail:scope}));
    }
    try {
      const updates = new BroadcastChannel("orbit:google-access");
      updates.postMessage(scope);
      updates.close();
    } catch { /* The reader also rechecks permissions while open. */ }
  }
  const connect = (replaceSession=false) => run(async()=>{
    if (!status?.access_revision || (replaceSession && replace!==selection)) return;
    const attempt = ++redirectAttempt.current;
    const from = window.location.hash;
    setReplace("");
    let result: {url?:string};
    try {
      result = await post("begin",{kind,lifetime,access_revision:status.access_revision,
        replace_session:replaceSession || undefined,trip_id:lifetime==="trip"?Number(tripId):undefined,demo:status.demo});
    } catch (error) {
      if (!(error instanceof ApiError && error.status===409 && error.message==="google_other_session")) throw error;
      if (redirectAttempt.current===attempt && window.location.hash===from) setReplace(selection);
      return;
    }
    if(result.url) {
      if (!mounted.current?.isConnected || redirectAttempt.current!==attempt || window.location.hash!==from) return;
      window.location.assign(result.url);
    }
    else {setMessage("google_connected");updateAccess("connect");}
  });
  function manage(action:string) {
    if (action==="disconnect" && (!logout || logout!==status?.access_revision)) return;
    run(async()=>{
      setLogout(false);
      const result = await post<{manual?:boolean}>("manage",action==="disconnect" ? {action,revision:logout} : {action,kind,revision:grant?.revision})
        .catch(error => {
          if (action==="disconnect") setManual(true);
          throw error;
        });
      updateAccess(action);
      if (action==="disconnect") setManual(!!result.manual);
      if (action==="remove") setMessage("gRemoved");
      if (action==="disconnect" && !result.manual) setMessage("gDisconnected");
    });
  }
  const dayTool = kind === "busy" || kind === "events";
  const grantControls = grant && status && <>
    <div className="og-row">
      <button className="btn" disabled={pending||offline||(!status.demo&&!status.configured&&!!grant.paused)} onClick={()=>manage(grant.paused?"resume":"pause")}>{t(grant.paused?"gResume":"gPause")}</button>
      <button className="btn" disabled={pending||offline} onClick={()=>manage("remove")}>{t("gRemove")}</button>
    </div>
    <small>{t("gScopeControls")}</small>
  </>;
  return <section className="card pad stack orbit-google" ref={mounted} data-testid="google-connections">
    <button className="og-summary" type="button" disabled={!GOOGLE_CONNECTIONS_OPEN}
      aria-expanded={GOOGLE_CONNECTIONS_OPEN ? opened : undefined}
      onClick={GOOGLE_CONNECTIONS_OPEN ? ()=>{redirectAttempt.current++;setOpened(!opened);} : undefined}>
      <Link2 size={19} strokeWidth={1.65} aria-hidden="true"/>
      <span><strong>{t("gTitle")}</strong><small>{t(GOOGLE_CONNECTIONS_OPEN ? "gDetails" : "gNotOpen")}</small></span>
      {GOOGLE_CONNECTIONS_OPEN && <ChevronRight size={18}/>}
    </button>
    {opened && <>
      {offline && mailNotSaved ? <p role="alert" className="small og-banner">{t("gMailSaveOffline")}</p>
        : checking ? <p role="status" className="small">{t(offline?"offlineShort":"gLoading")}</p>
        : status && !loadError ? <p className="small og-banner">{status.demo?t("gDemo"):status.configured?status.email||t("gHint"):t("gOff")}</p>
        : loadError ? <div className="og-row og-banner og-retry" tabIndex={-1}>
          <span role="alert" className="small">{t(loadError)}</span>
          <button className="btn" disabled={pending || offline} onClick={recheck}>{t("gRetryStatus")}</button>
        </div> : <p role="status" className="small">{t("gLoading")}</p>}
      <div className="og-grid" hidden={!visible && !!status && kind!=="paste"}>
        <div className="og-nav">
          {(Object.keys(options) as (keyof typeof options)[]).map(id=>{
            const [label, Icon] = options[id];
            const g=status?.grants.find(v=>v.kind===id);
            return <button type="button" key={id} data-kind={id} disabled={pending} aria-pressed={kind===id}
              onClick={()=>{
                if (kind!==id) {setLifetime("session");setTripId("");}
                setKind(id);setLogout(false);setReturning(false);setMessage("");
              }}>
              <Icon size={16}/><span>{t(label)}{visible && status && id!=="paste" && <small>{t(!g?"gEmpty":g.paused?"gPaused":"gActive")}</small>}</span>
            </button>;
          })}
        </div>
        <div className="og-pane stack">
          {returnNotice && visible && status && <div ref={resultRef} className="og-result og-return" tabIndex={-1}>
            <strong>{t(options[kind][0])}</strong>
            <span role="status" className="small">{t(feedback==="google_scope" && kind==="busy" ? "gMissingBusy" : feedback)}</span>
            {feedback==="google_unconfirmed" && status.access_revision && <button className="btn" onClick={recheck}>{t("gRetryStatus")}</button>}
          </div>}
          <p className="small">{t(options[kind][0]+"Help")}</p>
          {kind==="paste" ? <MailReview key={state.user.id}/> : status && <>
            {grant ? <>
              <p className="muted small">{status.email} · {t(grant.paused?"gPaused":"gActive")}<br/>
                {grant.session && <>{t("gOnce")}<br/></>}
                {grant.until?t("gUntil")+" · "+stamp(grant.until):t("gKeep")}
                {!!grant.last_used && <><br/>{t("gLast")} · {stamp(grant.last_used)}</>}
              </p>
              {!dayTool && grantControls}
              {!grant.paused && (status.demo||status.configured) && <MailSaveFailure.Provider value={setMailNotSaved}>
                <GoogleTool key={kind+grant.revision} kind={kind} status={status} run={run} refresh={reload}
                  pending={pending || offline || (kind==="mail" && !visible)}/>
              </MailSaveFailure.Provider>}
              {dayTool && grantControls}
            </> : !status.access_revision ? <div className="og-row">
              <span className="small" role="alert">{t("google_changed")}</span>
              <button className="btn" disabled={pending||offline} onClick={()=>void reload()}>{t("gRetryStatus")}</button>
            </div> : (status.demo||status.configured) && <>
              <div className="field"><span>{t("gLifetime")}</span>
                <Select ariaLabel={t("gLifetime")} value={lifetime} onChange={setLifetime} disabled={pending||isTemporaryDevice()}
                  options={["session","trip","ongoing"].map((value,i)=>({value,label:t(["gOnce","gTrip","gKeep"][i])}))}/>
              </div>
              {lifetime==="trip" && <Select ariaLabel={t("gPickTrip")} value={tripId} onChange={setTripId} options={[{value:"",label:t("gPickTrip")},...trips.map(p=>({value:String(p.id),label:b(p.name)+" · "+p.end_date}))]}/>}
              {!status.demo && !(returnNotice && feedback==="google_scope") && <small>{t(kind==="busy"?"gConsentBusy":"gConsent")}</small>}
              {replace===selection ? <div className="og-banner og-replace stack">
                <span className="small" role="alert">{t("gOtherSession", {scope:t(options[kind][0])})}</span>
                <div className="og-row">
                  <button type="button" className="btn ghost" disabled={pending} onClick={()=>setReplace("")}>{t("gCancel")}</button>
                  <button type="button" className="btn primary" disabled={pending||offline}
                    onClick={event=>{if(event.detail<2) connect(true);}}>{t("gReplaceSession")}</button>
                </div>
              </div> : <button className="btn primary" disabled={pending||offline||(lifetime==="trip"&&!tripId)}
                onClick={()=>connect()}>{t(status.demo?"gTry":"gConnect")}</button>}
            </>}
          </>}
          {(pending || (!returnNotice && feedback && status)) && <div ref={resultRef} className="small og-result" role="status">{pending?t("gLoading"):t(feedback)}</div>}
        </div>
      </div>
    </>}
    {!GOOGLE_CONNECTIONS_OPEN && !checking && (loadError || feedback) &&
      <small role="status">{t(loadError || feedback)}</small>}
    {(opened || !GOOGLE_CONNECTIONS_OPEN) && <>
      {visible && !!status?.grants.length && <div className={logout?"og-row og-banner":"og-row"}>
        <span className="small">{logout && <><strong>{status.email} · {status.grants.map(g=>t(options[g.kind][0])).join(" / ")}</strong>
          <small>{t("gAllDevices")}</small></>}{t(GOOGLE_CONNECTIONS_OPEN ? "gHint" : "gExistingGrants")}</span>
        <button className="btn" disabled={pending||offline||!status.access_revision} onClick={event=>{
          if(event.detail<2) logout?manage("disconnect"):setLogout(status.access_revision);
        }}>{t(logout?"gConfirmOff":"gDisconnect")}</button>
        {logout && <button className="btn" onClick={()=>setLogout(false)}>{t("gCancel")}</button>}
      </div>}
      {manual && status && !status.grants.length && visible && <a href="https://myaccount.google.com/connections" target="_blank" rel="noreferrer">{t("gManual")}</a>}
    </>}
  </section>;
}

function ImportReview({initial, fileId, area="", pdf, name, run, pending, revision, copy, onCopy, stale, previousNote}:{
  initial: string; fileId: string; area?: string; pdf?: string; name?: string;
  copy?: PrivateCopy; onCopy: (value: PrivateCopy) => void; stale?: boolean; previousNote?: string;
  run: RequestTask; pending: boolean; revision: string;
}) {
  const {state, t, openFileDraft} = useApp();
  const uid = state.user.id;
  const review = useRef<HTMLDivElement>(null);
  const draft = copy?.text ?? initial;
  const saved = copy?.saved;
  const [problem, setProblem] = useState("");
  useEffect(() => {
    if (!saved) return;
    let seq = 0;
    const check = () => {
      const request = ++seq;
      void savedDriveDraft(uid, saved.id).then(row => {
        if (request !== seq) return;
        if (!row) { onCopy({text:draft}); setProblem("gCopyMissing"); }
        else setProblem("");
      }).catch(() => { if (request === seq) setProblem("gCopyReadFailed"); });
    };
    const stop = watchInbox(check);
    check();
    return () => { ++seq; stop(); };
  }, [uid, saved]);
  const save = () => run(async () => {
    setProblem("");
    const epoch = currentOfflineEpoch();
    const access = await api<Status>(root+"status");
    const grant = access.grants.find(g=>g.kind==="files" && !g.paused && g.revision===revision);
    const current = () => !!review.current && epoch === currentOfflineEpoch() && !!grant &&
      (!grant.until || grant.until*1000>Date.now());
    if (!current()) throw new ApiError(403,"google_inactive");
    try {
      const file = pdf ? new File([Uint8Array.from(atob(pdf), c=>c.charCodeAt(0))],
        name || "Orbit.pdf", {type:"application/pdf"}) : undefined;
      // Leading tabs represent blank spreadsheet cells.
      const result = await saveReviewedFile(uid, fileId, area, draft, file, current);
      if (current()) onCopy({text:draft,saved:result});
    } catch {
      if (!current()) throw new ApiError(403,"google_inactive");
      setProblem("gCopyFailed");
    }
  });
  return <div ref={review} className="stack og-import">
    {previousNote && <div className="row-gap wrap">
      <small role="status">{t("gCopySourceUpdated")}</small>
      <button className="btn ghost sm" disabled={pending || stale}
        onClick={()=>onCopy({text:previousNote})}>{t("gCopyRecover")}</button>
    </div>}
    <label className="field"><span>{t("gPreview")}</span>
      <textarea className="area" rows={Math.min(6, Math.max(2, draft.split("\n").length))} value={draft} maxLength={Math.max(initial.length,16000)}
        disabled={pending || !!saved} onChange={e=>{setProblem(""); onCopy({text:e.target.value});}}/>
    </label>
    {problem && <p className="small" role="alert">{t(problem)}</p>}
    {isTemporaryDevice() ? <p>{t("gShareOff")}</p> : saved ? <>
      {!problem && <p className="small" role="status">{t(saved.duplicate ? "gCopyExists" : "gInbox")}</p>}
      <button className="btn" onClick={()=>openFileDraft(saved.id)}>{t("gOpen")}</button>
    </> : <button className="btn" disabled={pending||stale||(!pdf&&!draft.trim())} onClick={save}>{t("gIngest")}</button>}
  </div>;
}

function SheetGrid({area,rows}:{area:string;rows:string[][]}) {
  const {t} = useApp();
  const start = /([A-Z]+)(\d+)/i.exec(area.split("!").pop() || "");
  const row = Number(start?.[2] || 1);
  const column = [...(start?.[1] || "A").toUpperCase()].reduce((n,l)=>n*26+l.charCodeAt(0)-64,0);
  function letters(n:number) {
    let out = "";
    while(n>0){n--;out=String.fromCharCode(65+n%26)+out;n=Math.floor(n/26);}
    return out;
  }
  const width = rows.reduce((n,r)=>Math.max(n,r.length),0);
  const single = !area.includes(":");
  if (!single && !width) return <p className="muted small">{t("gEmptyArea")}</p>;
  const columns = Array.from({length:width||1},(_,i)=>letters(column+i));
  const values = rows.length ? rows : [[]];
  return <div className="og-sheet" role="region" aria-label={area} tabIndex={0}>
    <table aria-label={area}><thead><tr><th/>{columns.map(c=><th scope="col" key={c}>{c}</th>)}</tr></thead>
      <tbody>{values.map((r,i)=><tr key={i}>
        <th scope="row">{row+i}</th>
        {columns.map((c,j)=><td key={c}>{String(r[j]??"") || (single?<em>{t("gBlank")}</em>:"")}</td>)}
      </tr>)}</tbody>
    </table>
  </div>;
}

function GoogleTool({kind,status,run,pending,refresh}:{kind:Kind;status:Status;run:RequestTask;pending:boolean;refresh:()=>void}) {
  const {state,t,locale,reload} = useApp();
  const [day,setDay] = useState(state.today);
  const [zone,setZone] = useState(state.timezones.home.tz);
  const [result,setResult] = useState<{checked?: number;rows: Row[];expires: number}>();
  useEffect(()=>{
    if (!result) return;
    const clear = () => setResult(current => current===result ? undefined : current);
    const check = () => {if (result.expires<=Date.now()) clear();};
    const timer = window.setTimeout(clear,Math.max(0,result.expires-Date.now()));
    document.addEventListener("visibilitychange",check);
    window.addEventListener("focus",check);
    return ()=>{
      clearTimeout(timer);
      document.removeEventListener("visibilitychange",check);
      window.removeEventListener("focus",check);
    };
  },[result]);
  const [title,setTitle] = useState("");
  const [silent,setSilent] = useState(false);
  const [start,setStart] = useState(()=>dateIn(Date.now(),localZone)+"T09:00");
  const [end,setEnd] = useState(()=>dateIn(Date.now(),localZone)+"T09:30");
  const grant = status.grants.find(g=>g.kind===kind);
  const revision = grant?.revision ?? "";
  const receiptKey = GOOGLE_RECEIPT+state.user.id+"."+kind;
  const [ticket,setTicket] = useState<Ticket|undefined>(()=>{
    if (isTemporaryDevice() || !revision || !["calendar","files"].includes(kind)) return;
    try {
      const saved = sessionStorage.getItem(receiptKey);
      if (saved?.startsWith(revision+".")) {
        const ref = saved.slice(revision.length+1);
        if (/^[a-f0-9]{32}$/.test(ref)) return {ticket:ref};
      }
    } catch { /* Best effort, no payload is stored. */ }
  });
  const [receipt,setReceipt] = useState<Receipt|undefined>(()=>ticket?{status:"unknown"}:undefined);
  const [leave,setLeave] = useState(false);
  const [checking,setChecking] = useState(false);
  const rememberRef = (ref:string)=>{
    if (isTemporaryDevice()) return;
    try { sessionStorage.setItem(receiptKey,revision+"."+ref); } catch { /* Keep in memory only. */ }
  };
  const clearRef = (ref:string)=>{
    try {
      if (sessionStorage.getItem(receiptKey)===revision+"."+ref) sessionStorage.removeItem(receiptKey);
    } catch { /* Storage disabled. */ }
  };
  const [fileId,setFileId] = useState(status.demo ? "sample-sheet":"");
  // Keep private edits with this selection while the write preview replaces the editor.
  // Changing target, account or grant drops the in-memory view.
  const [file,setFile] = useState<FileView>();
  const copyPanel = useRef<HTMLDetailsElement>(null);
  useEffect(() => {
    if (file?.previousNote && copyPanel.current) copyPanel.current.open = true;
  }, [file?.previousNote]);
  const [review,setReview] = useState<CellReview>();
  const reviewPanel = useRef<HTMLDivElement>(null);
  useEffect(()=>{
    if (review && !pending && !ticket) reviewPanel.current?.focus();
  },[review,pending,ticket]);
  const [area,setArea] = useState("B2");
  const [value,setValue] = useState("");
  const popup = useRef<Window|null>(null);
  const fileField = useRef<HTMLInputElement>(null);
  const [pickerError, setPickerError] = useState("");
  const pickerFailed = (message: string) => {
    setPickerError(message);
    fileField.current?.focus();
  };
  const openPicker = () => {
    setPickerError("");
    popup.current?.close();
    try { popup.current = window.open(root+"picker", "_blank", "popup,width=800,height=640"); }
    catch { popup.current = null; }
    if (!popup.current) pickerFailed("gPickerBlocked");
  };
  const old = file?.cell_text ?? String(file?.rows?.[0]?.[0] ?? "");
  const range = file?.resolved_area || area.trim() || "A1:D12";
  const readOnly = file?.stale?"gReadFailed":file?.shared?"gShared":file?.pending?"google_cell_pending":file?.cell_text===undefined && range.includes(":")?"gSheetEdit":
    old.startsWith("=")?"gFormula":old.length>1000?"gLongCell":"";
  const target = driveTarget(fileId);
  const id = target?.id ?? "";
  const gid = target?.gid;
  const reset = () => {
    if (ticket) clearRef(ticket.ticket);
    setTicket(undefined); setReceipt(undefined); setLeave(false);
  };
  const clearPreview = () => {
    setPickerError(""); popup.current?.close(); popup.current=null;
    reset(); setReview(undefined); setFile(undefined); setValue("");
  };
  const changeFile = (v:string) => {
    clearPreview();
    const next = driveTarget(v);
    setArea(next?.area ?? (next?.gid !== undefined ? "" : "B2"));
    setFileId(v);
  };
  useEffect(()=>{
    const receive = (e:MessageEvent) => {
      if (!popup.current || e.source!==popup.current || e.origin!==window.location.origin) return;
      popup.current=null;
      if (e.data?.orbitDriveError) pickerFailed("gPickerFailed");
      else if (typeof e.data?.orbitDrive==="string" && /^[\w-]+$/.test(e.data.orbitDrive)) changeFile(e.data.orbitDrive);
    };
    window.addEventListener("message",receive);
    return ()=>{window.removeEventListener("message",receive);popup.current?.close();};
  },[]);
  const readFile = async (target:string):Promise<FileView> => {
    const next = await post<FileInfo>("file",{revision,file_id:id,area:target,gid});
    // Explicit reads of an already saved copy start a fresh review. An
    // unsaved note is scoped to this grant, file and resolved selection.
    if (!file || file.copy?.saved || (!file.copy && !file.previousNote) ||
        file.kind!==next.kind || file.name!==next.name || file.resolved_area!==next.resolved_area ||
        file.shared!==next.shared) return next;
    const same = file.version===next.version && file.pending===next.pending &&
      file.cell_text===next.cell_text && file.truncated===next.truncated && file.text===next.text &&
      file.pdf===next.pdf && JSON.stringify(file.rows)===JSON.stringify(next.rows);
    if (same) return {...next,copy:file.copy,previousNote:file.previousNote};
    // Never attach an old note to different PDF bytes. For text sources,
    // show the current content first and let the user restore their edits.
    return next.kind==="pdf" ? next : {...next,previousNote:file.copy?.text ?? file.previousNote};
  };
  const reviewCell = async (source:CellReview) => {
    // Re-read the resolved sheet, not whichever sheet has since become first.
    reset();
    setFile(undefined);
    setReview(source);
    const target=source.target.replace(/:([a-z]+\d+)$/i,"");
    setArea(target);
    try {
      const latest=await readFile(target);
      if (latest.shared || latest.kind!=="sheet") {
        setReview(undefined); setValue(""); throw new ApiError(403,"google_shared");
      }
      if (latest.name!==source.name || latest.resolved_area!==source.target) {
        setReview({...source,warning:"gTargetChanged"}); return;
      }
      setFile(latest);
      setReview({...source,warning:undefined});
    } catch(error) {
      if (error instanceof ApiError && ([401,403].includes(error.status) || (error.status===409 && error.message!=="google_changed"))) {
        setFile(undefined); setReview(undefined); setValue(""); throw error;
      }
      setFile(staleCopy(file, error));
      setReview({...source,warning:"gReadFailed"});
    }
  };
  const plan = () => run(async()=>{
    if (kind==="calendar") {
      const from=wallTimeSeconds(start,localZone), to=wallTimeSeconds(end,localZone);
      if (from===null || to===null || to<=from) throw new ApiError(422,"google_date");
      const planned=await post<Ticket>("event",{revision,title:title.trim(),
        ...(silent ? {reminders:"none"} : {}),
        start:new Date(from*1000).toISOString(),end:new Date(to*1000).toISOString()});
      if (silent && planned.preview?.reminders!=="none" && !planned.receipt) throw new ApiError(409,"google_changed");
      if (planned.receipt?.status==="unknown") rememberRef(planned.ticket);
      setTicket(planned);
      setReceipt(planned.receipt);
    } else if (file) {
      popup.current?.close(); popup.current=null;
      try {
        setTicket(await post<Ticket>("cell",{revision,file_id:id,area:area.trim(),version:file.version,selection:file.selection,old,value}));
      } catch(error) {
        if (error instanceof ApiError && ["google_changed","google_cell_pending"].includes(error.message)) {
          await reviewCell({name:file.name,target:range,before:old});
        } else {
          if (error instanceof ApiError && error.status===403) {setReview(undefined);setFile(undefined);setValue("");}
          throw error;
        }
      }
    }
  });
  const confirm = (query:boolean) => run(async()=>{
    if (!ticket) return;
    const ref = ticket.ticket;
    const conflict = (error:unknown) => kind==="files" && error instanceof ApiError &&
      ["google_conflict","google_cell_pending"].includes(error.message);
    let checkingSource=false;
    const reviewNeeded = (error:unknown) => {
      if (kind!=="files" || !(error instanceof ApiError)) return false;
      const declined=error.status===429 && error.message==="google_limited";
      const expired=error.status===409 && error.message==="google_changed";
      if (checkingSource || (!declined && (!expired || query))) return false;
      const draft=ticket.preview;
      if (!draft && !declined) return false;
      reset();setFile(undefined);
      setReview(draft ? {name:draft.name,target:draft.resolved_area,before:draft.old,warning:error.message} : undefined);
      if (!draft) throw error;
      return true;
    };
    const check = async () => {
      try { return await api<Receipt>(root+"receipt/"+kind+"/"+ref); }
      catch (error) {
        if (conflict(error) || errorKey(error)==="google_limited") throw error;
        setReceipt({status:"unknown"});
        if (errorKey(error)==="google_unavailable") return {status:"unknown"};
        throw error;
      }
    };
    setLeave(false);setChecking(true);
    if (!query) rememberRef(ref);
    try {
      let saved: Receipt;
      if (query) {
        saved=await check();
        // Only an explicit check may look up the original target at Google.
        if (saved.status==="unknown" && !status.demo) {
          checkingSource=true;
          saved=await post<Receipt>(kind==="calendar"?"event/check":"cell/check",{ticket:ref,revision});
        }
      } else {
        try {
          saved = await post<Receipt>("confirm",{kind,ticket:ref,confirm:true});
        } catch (error) {
          if (conflict(error) || (kind==="files" && ["google_limited","google_changed"].includes(errorKey(error)))) throw error;
          if (error instanceof ApiError && error.status>=400 && error.status<500 && ![408,429].includes(error.status)) {
            reset();setReview(undefined);setFile(undefined);setValue("");
            throw error;
          }
          // A lost response can hide a completed write. Only read the original receipt.
          saved = await check();
        }
      }
      setReceipt(saved);
      if (saved.status==="done") {setReview(undefined);setFile(undefined);setTitle("");setValue("");}
    } catch(error) {
      // Only a rejected local receipt releases this preview. A rate limit
      // while checking Google may follow a successful save.
      if (kind==="calendar" && !checkingSource &&
          ["google_limited","google_calendar_pending","google_event_pending"].includes(errorKey(error))) reset();
      if (reviewNeeded(error)) return;
      if (!conflict(error)) throw error;
      const draft=ticket.preview;
      if (!draft) {
        reset(); setReview(undefined); setFile(undefined); setValue("");
        throw error;
      }
      await reviewCell({name:draft.name,target:draft.resolved_area,before:draft.old});
    } finally {setChecking(false);}
  });
  useEffect(()=>{
    // Clear only once a definitive result actually reached a mounted view.
    if (ticket && receipt && ["done","ready","duplicate"].includes(receipt.status)) clearRef(ticket.ticket);
  },[ticket,receipt]);
  if(kind==="busy" || kind==="events") return <div className="stack">
    <label className="field"><span>{t("gDate")}</span><input type="date" value={day} onChange={e=>{setDay(e.target.value);setResult(undefined);}} disabled={pending}/></label>
    <div className="field"><span>{t("gZone")}</span><Select ariaLabel={t("gZone")} disabled={pending} value={zone}
      options={state.timezones.catalog.map(c=>({value:c.tz,label:c.tz}))} onChange={v=>{setZone(v);setResult(undefined);}}/></div>
    <button className="btn primary" disabled={pending || !day} onClick={()=>run(async()=>{
      setResult(undefined);
      const query = {day,zone,details:kind==="events"};
      const started = Date.now();
      const data = await post<Day>("day",{revision,...query});
      const expires = dayPreviewExpiry(data.checked, started, grant?.until ?? 0);
      if (!(expires>Date.now())) throw new ApiError(409,"google_changed");
      setResult({checked:data.checked,rows:rowsFor(data,query),expires});
      if(kind==="busy") void reload();
    })}>{t("gQuery")}</button>
    {result && !pending && result.expires>Date.now() && <div className="og-banner stack" role="status">
      {result.checked && <small>{t("gCheck")} · {stamp(result.checked)}</small>}
      {!result.rows.length && t(kind==="busy"?"gClear":"gDetailsNone")}
      {result.rows.map(({title,when},i)=><p key={i}>
        <strong className="tnum">{when || t("gDayAllDay")}</strong><br/>
        <bdi>{kind==="busy"?t("gOccupied"):title || t("gDayUntitled")}</bdi>
      </p>)}
    </div>}
  </div>;
  if(kind==="mail") {
    return revision ? <GoogleMailMessages revision={revision} pending={pending} run={run} refresh={refresh}/> : null;
  }
  const p = ticket?.preview;
  if (ticket) {
    const uncertain = !!receipt && !["done","ready","duplicate"].includes(receipt.status);
    return <div className="og-banner og-change stack" data-status={receipt?.status ?? "ready"}>
      <small>{t(kind==="calendar"?"gCalendar":"gOneCell")}</small>
      {p && (kind==="calendar" ? <>
        <strong>Orbit · {p.title}</strong>
        <CalendarRange start={p.start} end={p.end} locale={locale}/>
        {p.reminders==="none" && !uncertain && receipt?.status!=="duplicate" && <small>{t("gSilent")}</small>}
      </> : <>
        <strong>{p.name} · <bdi>{p.resolved_area || p.area}</bdi></strong>
        <div className="og-diff"><span>{p.old || t("gBlank")}</span>{" → "}<strong>{p.value}</strong></div>
      </>)}
      {checking ? <div role="status">{t("gLoading")}</div> :
        receipt && receipt.status!=="ready" ? <div role="status" className="stack">
          <strong>{t(receipt.status==="duplicate"?"gDuplicate":uncertain?(kind==="calendar"?"gUnknownEvent":"gUnknown"):"gDone")}</strong>
          {uncertain && <span className="small">{t(kind==="calendar"?"gCheckOnly":"gCheckCell")}</span>}
          {!uncertain && receipt.link && /^https:\/\/(calendar|www)\.google\.com\//.test(receipt.link) &&
            <a href={receipt.link} target="_blank" rel="noreferrer">{t("gSee")}</a>}
          {uncertain && <button className="btn primary" disabled={pending} onClick={()=>confirm(true)}>{t("gVerify")}</button>}
        </div> : !p ? <p role="status">{t("gNewPreview")}</p> : <>
          <p className="small" role="status">{t(receipt?"gRetryReady":"gWriteHelp")}</p>
          <button className="btn primary" disabled={pending} onClick={()=>confirm(false)}>{t(receipt?"gRetryWrite":"gSave")}</button>
        </>}
      {!checking && <button className="btn" disabled={pending} onClick={e=>{
        if(e.detail>1) return;
        if (uncertain && !leave) {setLeave(true);return;}
        if(uncertain || receipt?.status==="duplicate"){setReview(undefined);setFile(undefined);setTitle("");setValue("");}
        if(kind==="calendar" && receipt && receipt.status!=="ready") setSilent(false);
        reset();
      }}>{t(uncertain?(leave?"gForgetReceipt":"gReviewedSource"):receipt?"close":"gCancel")}</button>}
    </div>;
  }
  if(kind==="calendar") return <div className="stack">
    <label className="field"><span>{t("gWhat")}</span><input value={title} disabled={pending} maxLength={150} onChange={e=>setTitle(e.target.value)}/></label>
    <p className="muted small">{t("gZone")} · {localZone}</p>
    <label className="field"><span>{t("gFrom")}</span><input disabled={pending} type="datetime-local" value={start} onChange={e=>setStart(e.target.value)}/></label>
    <label className="field"><span>{t("gTo")}</span><input disabled={pending} type="datetime-local" value={end} onChange={e=>setEnd(e.target.value)}/></label>
    <label className="og-silent small">
      <input type="checkbox" checked={silent} disabled={pending} onChange={e=>setSilent(e.target.checked)}/>
      {t("gSilent")}
    </label>
    <button className="btn primary" disabled={pending || !title.trim() || !start || !end} onClick={plan}>{t("gPlan")}</button>
  </div>;
  const field=<label className="field"><span>{t("gEdit")}</span>
    <input maxLength={1000} disabled={pending} value={value} onChange={e=>setValue(e.target.value)}/>
  </label>;
  const canPreview=!!value.trim() && value!==old && !value.startsWith("=");
  const checked = file && !file.stale;
  if (review) return <div className="og-conflict stack" ref={reviewPanel} tabIndex={-1}>
    <div>
      <small>{review.name} · <bdi>{review.target}</bdi></small>
      <strong role="status">{t(!checked?"gReviewCell":old===value?"gCellMatches":old===review.before?"gCellUnchanged":"gCellChanged")}</strong>
    </div>
    <dl>
      {(!checked || old!==review.before) && <div><dt>{t("gBefore")}</dt><dd>{review.before||t("gBlank")}</dd></div>}
      {checked && <div><dt>{t("gCurrent")}</dt><dd>{old||t("gBlank")}</dd></div>}
    </dl>
    {field}
    {(review.warning || readOnly || value.startsWith("=")) &&
      <small role="status">{t(review.warning || readOnly || "gValueHelp")}</small>}
    <div className="og-cell-actions">
      <button className="btn" disabled={pending} onClick={()=>{setReview(undefined);setValue("");}}>{t("gKeepCell")}</button>
      {checked && !readOnly
        ? <button className="btn primary" disabled={pending||!canPreview} onClick={plan}>{t("gPlan")}</button>
        : <button className="btn" disabled={pending} onClick={()=>run(()=>reviewCell(review))}>{t("gRecheckCell")}</button>}
    </div>
  </div>;
  const copyProps = {
    revision,fileId:id,run,pending,stale:file?.stale,copy:file?.copy,previousNote:file?.previousNote,
    onCopy:(copy:PrivateCopy)=>setFile(current=>current && current===file ? {...current,copy,previousNote:undefined} : current),
  };
  return <div className="stack">
    {status.demo ? <Select ariaLabel={t("gSelect")} disabled={pending} value={fileId} onChange={changeFile}
      options={["sheet","doc","pdf"].map((k,i)=>({value:"sample-"+k,label:t(["gSheet","gDoc","gPdf"][i])}))}/> : <>
      {status.picker && <button className="btn" disabled={pending} onClick={openPicker}>{t("gDrive")}</button>}
      {pickerError && <p role="alert" className="small">{t(pickerError)}</p>}
      <label className="field"><span>{t("gId")}</span><input ref={fileField} disabled={pending} value={fileId} onChange={e=>changeFile(e.target.value)}/></label>
    </>}
    {fileId.trim() && !id && <small role="alert">{t("gBadLink")}</small>}
    {gid !== undefined && <small>{t("gLinkedTab", {gid})}</small>}
    {(!status.demo || fileId==="sample-sheet") && <label className="field"><span>{t("gArea")}</span><input disabled={pending} value={area} placeholder="Sheet1!A1:D12" onChange={e=>{clearPreview();setArea(e.target.value);}}/></label>}
    <button className="btn primary" disabled={pending || !id || (gid !== undefined && !area.trim())} onClick={()=>run(async()=>{
      popup.current?.close(); popup.current=null;
      if (file?.kind==="sheet" && value && !readOnly) {
        await reviewCell({name:file.name,target:range,before:old}); return;
      }
      setValue("");
      let next:FileView;
      try {
        next=await readFile(area.trim() || "A1:D12");
      } catch(error) {
        setFile(staleCopy(file, error));
        throw error;
      }
      setFile(next);
      if (file?.copy && !file.copy.saved && !next.copy && !next.previousNote) throw new ApiError(409,"google_changed");
    })}>{t("gRead")}</button>
    {file && <>
      <strong>{file.name}{file.kind==="sheet" && <> · <bdi>{range}</bdi></>}</strong>
      {file.kind==="sheet" && <>
        <SheetGrid area={range} rows={file.cell_text!==undefined?[[file.cell_text]]:file.rows||[]}/>
        {readOnly ? <p className="small">{t(readOnly)}</p> : <>
          {field}
          <small className={value.startsWith("=")?"danger":undefined}>{t("gValueHelp")}</small>
          <button className="btn" disabled={pending || !canPreview} onClick={plan}>{t("gPlan")}</button>
        </>}
      </>}
      {file.kind==="sheet" ? <details ref={copyPanel} className="og-copy">
        <summary>{t("gCopyCell")}</summary>
        <ImportReview key={file.version} {...copyProps} area={range} initial={file.rows?.map(row=>row.join("\t")).join("\n") || ""}/>
      </details> : <>
        <p className="muted small">{t(file.truncated ? "gDocExcerpt" : "gSafe")}</p>
        <ImportReview key={file.version} {...copyProps} initial={file.text ?? file.name} pdf={file.pdf} name={file.name}/>
      </>}
    </>}
  </div>;
}
