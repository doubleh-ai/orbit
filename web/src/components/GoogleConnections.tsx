import { useEffect, useRef, useState } from "react";
import { CalendarClock, ChevronRight, FileText, Link2, Mail } from "lucide-react";
import { api, ApiError } from "../api";
import { useApp } from "../ctx";
import { Select } from "../ui";
import { isTemporaryDevice } from "../devicePrivacy";
import { savePrivateInbox } from "../privateInbox";
import "./google-connections.css";

const options = {
  busy: ["gBusy", CalendarClock], events: ["gEvents", CalendarClock],
  calendar: ["gCalendar", CalendarClock], files: ["gFiles", FileText], mail: ["gMail", Mail],
  paste: ["gPaste", Mail],
} as const;
type Kind = Exclude<keyof typeof options,"paste">;
type Grant = { kind: Kind; paused: number; until: number; last_used: number };
type Status = { demo: boolean; configured: boolean; picker: boolean; email: string; grants: Grant[] };
type RequestTask = (fn: () => Promise<void>) => void;
type FileInfo = { name: string; version: string; shared: boolean; kind: string; rows?: string[][]; text?: string; pdf?: string };
type Match = { id: string; from: string; subject: string };
type Day = { checked?: number; events?: { title: string; start: string; end: string }[]; intervals?: number[][] };
type Ticket = {ticket: string; preview: Record<string, string>};
type Receipt = {status: string; link?: string};
const root = "/api/google/";
function post<T>(path: string, data: unknown) { return api<T>(root + path, "POST", data); }
const localZone = Intl.DateTimeFormat().resolvedOptions().timeZone;
const stamp = (time: number) => new Date(time * 1000).toLocaleString();
function errorKey(error: unknown) {
  return error instanceof ApiError && /^google_[a-z]+$/.test(error.message) ? error.message : "google_unavailable";
}

export function GoogleConnections() {
  const { state,t,b,offline } = useApp();
  const [status,setStatus] = useState<Status>();
  const [opened,setOpened] = useState(()=>!!sessionStorage.getItem("orbit.google.result") || !!sessionStorage.getItem("orbit.google.open"));
  const [message,setMessage] = useState(()=>sessionStorage.getItem("orbit.google.result") || "");
  const [kind,setKind] = useState<keyof typeof options>("busy");
  const [lifetime,setLifetime] = useState("session");
  const [tripId,setTripId] = useState("");
  const [logout,setLogout] = useState(false);
  const [manual,setManual] = useState(false);
  const [pending,setPending] = useState(false);
  const guard = useRef(false);
  const seq = useRef(0);
  const mounted = useRef<HTMLElement>(null);
  const trips = state.projects.filter(p => p.domain==="trip" && p.end_date && p.end_date>=state.today);
  async function reload() {
    const request = ++seq.current;
    try {
      const info = await api<Status>(root+"status");
      if (seq.current === request) setStatus(info);
    } catch (error) {
      if (seq.current === request) {setStatus(undefined); setMessage(errorKey(error));}
    }
  }
  useEffect(() => {
    sessionStorage.removeItem("orbit.google.result");
    sessionStorage.removeItem("orbit.google.open");
    const open = () => {setOpened(true); mounted.current?.scrollIntoView({block:"start"});};
    window.addEventListener("orbit:google",open);
    if(opened) {mounted.current?.scrollIntoView({block:"nearest"}); void reload();}
    else setStatus(undefined);
    const check = () => {if(opened && !document.hidden) void reload();};
    const timer = window.setInterval(check,30000);
    window.addEventListener("focus",check);
    return ()=>{seq.current++;clearInterval(timer);window.removeEventListener("focus",check);window.removeEventListener("orbit:google",open);};
  },[opened]);
  const run: RequestTask = async fn => {
    if(guard.current) return;
    guard.current=true;setMessage("");setPending(true);
    try { await fn(); } catch(error) {setMessage(errorKey(error));}
    finally {await reload();guard.current=false;setPending(false);}
  };
  const grant = status?.grants.find(g=>g.kind===kind);
  const connect = () => run(async()=>{
    const result = await post<{url?:string}>("begin",{kind,lifetime,trip_id:lifetime==="trip"?Number(tripId):undefined,demo:status?.demo});
    if(result.url) window.location.assign(result.url);
    else setMessage("google_connected");
  });
  function manage(action:string) {
    run(async()=>{
      const result = await post<{manual?:boolean}>("manage",{action,kind:action==="disconnect"?undefined:kind});
      setManual(!!result.manual); setLogout(false);
    });
  }
  return <section className="card pad stack orbit-google" ref={mounted} data-testid="google-connections">
    <button className="og-summary" type="button" aria-expanded={opened} onClick={()=>setOpened(!opened)}>
      <Link2 size={19}/><span><strong>{t("gTitle")}</strong><small>{t("gDetails")}</small></span><ChevronRight size={18}/>
    </button>
    {opened && <>
      {status && <p className="small og-banner">{status.demo?t("gDemo"):status.configured?status.email||t("gHint"):t("gOff")}</p>}
      <div className="og-grid">
        <div className="og-nav">
          {(Object.keys(options) as (keyof typeof options)[]).map(id=>{
            const [label, Icon] = options[id];
            const g=status?.grants.find(v=>v.kind===id);
            return <button type="button" key={id} data-kind={id} disabled={pending} aria-pressed={kind===id}
              onClick={()=>{setKind(id);setLogout(false);setMessage("");}}>
              <Icon size={16}/><span>{t(label)}{g && <small>{t(g.paused?"gPaused":"gActive")}</small>}</span>
            </button>;
          })}
        </div>
        <div className="og-pane stack">
          <p className="small">{t(options[kind][0]+"Help")}</p>
          {kind==="paste" ? <ImportReview mail run={run} pending={pending}/> : status && <>
            {grant ? <>
              <p className="muted small">{status.email} · {t(grant.paused?"gPaused":"gActive")}<br/>
                {grant.until?t("gUntil")+" · "+stamp(grant.until):t("gKeep")}
                {!!grant.last_used && <><br/>{t("gLast")} · {stamp(grant.last_used)}</>}
              </p>
              <div className="og-row">
                <button className="btn" disabled={pending} onClick={()=>manage(grant.paused?"resume":"pause")}>{t(grant.paused?"gResume":"gPause")}</button>
                <button className="btn" disabled={pending} onClick={()=>manage("remove")}>{t("gRemove")}</button>
              </div>
              {!grant.paused && <GoogleTool key={kind+status.email+grant.until} kind={kind} status={status} run={run} pending={pending||offline}/>}
            </> : (status.demo||status.configured) && <>
              <div className="field"><span>{t("gLifetime")}</span>
                <Select ariaLabel={t("gLifetime")} value={lifetime} onChange={setLifetime} disabled={pending||isTemporaryDevice()}
                  options={["session","trip","ongoing"].map((value,i)=>({value,label:t(["gOnce","gTrip","gKeep"][i])}))}/>
              </div>
              {lifetime==="trip" && <Select ariaLabel={t("gPickTrip")} value={tripId} onChange={setTripId} options={[{value:"",label:t("gPickTrip")},...trips.map(p=>({value:String(p.id),label:b(p.name)+" · "+p.end_date}))]}/>}
              <button className="btn primary" disabled={pending||offline||(lifetime==="trip"&&!tripId)} onClick={connect}>{t(status.demo?"gTry":"gConnect")}</button>
            </>}
          </>}
          <div className="small" role="status">{pending?t("gLoading"):message?t(message):""}</div>
        </div>
      </div>
      {!!status?.grants.length && <div className="og-row">
        <span className="muted small">{t("gHint")}</span>
        <button className="btn" disabled={pending} onClick={()=>logout?manage("disconnect"):setLogout(true)}>{t(logout?"gConfirmOff":"gDisconnect")}</button>
        {logout && <button className="btn" onClick={()=>setLogout(false)}>{t("gCancel")}</button>}
      </div>}
      {manual && <a href="https://myaccount.google.com/connections" target="_blank" rel="noreferrer">{t("gManual")}</a>}
    </>}
  </section>;
}

function ImportReview({initial="",pdf,name,run,pending,mail=false}:{initial?:string;pdf?:string;name?:string;run:RequestTask;pending:boolean;mail?:boolean}) {
  const {state,t,openQuickImport} = useApp();
  const [draft,setDraft] = useState(initial);
  const [saved,setSaved] = useState(false);
  const save = () => run(async()=>{
    const files = pdf?[new File([Uint8Array.from(atob(pdf),c=>c.charCodeAt(0))],name||"Orbit.pdf",{type:"application/pdf"})]:[];
    await savePrivateInbox(draft.trim(),files,state.user.id);
    setSaved(true);
  });
  return <div className="stack">
    <label className="field"><span>{t("gPreview")}</span>
      <textarea className="area" rows={5} value={draft} maxLength={16000} disabled={pending||saved} onChange={e=>setDraft(e.target.value)}/>
    </label>
    {mail && draft.trim() && <MailFields content={draft} saved={saved}/>}
    {saved ? <><p className="small">{t("gInbox")}</p><button className="btn" onClick={openQuickImport}>{t("gOpen")}</button></> :
      isTemporaryDevice()?<p>{t("gShareOff")}</p> :
      <button className="btn" disabled={pending||(!pdf&&!draft.trim())} onClick={save}>{t("gIngest")}</button>}
  </div>;
}

function GoogleTool({kind,status,run,pending}:{kind:Kind;status:Status;run:RequestTask;pending:boolean}) {
  const {state,t,locale} = useApp();
  const [day,setDay] = useState(state.today);
  const [zone,setZone] = useState(state.timezones.home.tz);
  const [result,setResult] = useState<Day>();
  const [title,setTitle] = useState("");
  const [start,setStart] = useState(day+"T09:00");
  const [end,setEnd] = useState(day+"T09:30");
  const [ticket,setTicket] = useState<Ticket>();
  const [receipt,setReceipt] = useState<Receipt>();
  const [fileId,setFileId] = useState(status.demo ? "sample-sheet":"");
  const [file,setFile] = useState<FileInfo>();
  const [area,setArea] = useState("B2");
  const [value,setValue] = useState("");
  const [mails,setMails] = useState<Match[]>();
  const [mail,setMail] = useState<{text:string;excerpt?:boolean;from:string;subject:string}>();
  const popup = useRef<Window|null>(null);
  const old = String(file?.rows?.[0]?.[0] ?? "");
  const id = fileId.match(/^https:\/\/(?:docs|drive)\.google\.com\/(?:document|spreadsheets|file)\/d\/([\w-]+)/)?.[1] || fileId.trim();
  const time = (epoch:number)=>new Date(epoch*1000).toLocaleTimeString(locale,{timeZone:zone,hour:"2-digit",minute:"2-digit",hourCycle:"h23"});
  const show = (s:string)=>s.length===10?s:new Date(s).toLocaleString(locale,{timeZone:zone});
  const reset = () => { setTicket(undefined); setReceipt(undefined); };
  const changeFile = (v:string) => {reset(); setFileId(v); setFile(undefined); setValue("");};
  useEffect(()=>{
    const receive = (e:MessageEvent) => {
      if (!popup.current || e.source!==popup.current || e.origin!==window.location.origin) return;
      popup.current=null;
      if (typeof e.data?.orbitDrive==="string") changeFile(e.data.orbitDrive);
    };
    window.addEventListener("message",receive);
    return ()=>{window.removeEventListener("message",receive);popup.current?.close();};
  },[]);
  const plan = () => run(async()=>{
    if (kind==="calendar") {
      const from=new Date(start), to=new Date(end);
      if (!(to>from)) throw new ApiError(422,"google_date");
      setTicket(await post<Ticket>("event",{title:title.trim(),start:from.toISOString(),end:to.toISOString()}));
    } else if (file) {
      setTicket(await post<Ticket>("cell",{file_id:id,area,version:file.version,old,value}));
    }
  });
  const confirm = (query:boolean) => run(async()=>{
    if (!ticket) return;
    setReceipt({status:"unknown"});
    const ref = ticket.ticket;
    try {
      const saved = query ? await api<Receipt>(root+"receipt/"+kind+"/"+ref) : await post<Receipt>("confirm",{kind,ticket:ref,confirm:true});
      setReceipt(saved);
      if (saved.status==="done") {setFile(undefined);setTitle("");setValue("");}
    } catch (error) {
      if (!query && error instanceof ApiError && ["google_changed","google_shared"].includes(error.message)) {
        reset(); setFile(undefined);
      }
      throw error;
    }
  });
  if(kind==="busy" || kind==="events") return <div className="stack">
    <label className="field"><span>{t("gDate")}</span><input type="date" value={day} onChange={e=>{setDay(e.target.value);setResult(undefined);}} disabled={pending}/></label>
    <div className="field"><span>{t("gZone")}</span><Select ariaLabel={t("gZone")} disabled={pending} value={zone}
      options={state.timezones.catalog.map(c=>({value:c.tz,label:c.tz}))} onChange={v=>{setZone(v);setResult(undefined);}}/></div>
    <button className="btn primary" disabled={pending || !day} onClick={()=>run(async()=>{setResult(undefined);setResult(await post<Day>("day",{day,zone,details:kind==="events"}));})}>{t("gQuery")}</button>
    {result && <div className="og-banner stack" role="status">
      {result.checked && <small>{t("gCheck")} · {stamp(result.checked)}</small>}
      {result.intervals?.length===0 && t("gClear")}
      {result.intervals?.map(([lo,hi],i)=><p key={i}>{t("gOccupied")} · {time(lo)} – {time(hi)}</p>)}
      {result.events?.length===0 && t("gDetailsNone")}
      {result.events?.map((item,i)=><p key={i}><strong>{item.title}</strong><br/>{show(item.start)} – {show(item.end)}</p>)}
    </div>}
  </div>;
  if(kind==="mail") return <div className="stack">
    <button className="btn primary" disabled={pending} onClick={()=>run(async()=>{
      setMail(undefined);setMails(undefined);setMails((await post<{matches:Match[]}>("mail",{})).matches);
    })}>{t("gFind")}</button>
    {mails?.length===0 && t("gMailEmpty")}
    {mails?.map(row=><button key={row.id} className="og-mail" disabled={pending} onClick={()=>run(async()=>{
      setMail(undefined);
      setMail({...row,...await post<{text:string;excerpt?:boolean}>("mail",{message:row.id})});
    })}><strong>{row.subject}</strong><small>{row.from}</small></button>)}
    {mail && <>
      <p className="small">{mail.excerpt && t("gExcerpt")+" · "}{t("gPerson")}</p>
      <ImportReview mail key={mail.text} initial={[mail.from,mail.subject,mail.text].join("\n")} run={run} pending={pending}/>
    </>}
  </div>;
  const p = ticket?.preview;
  if (ticket && p) return <div className="og-banner stack">
    <strong>{kind==="calendar" ? "Orbit · "+p.title : p.name+" · "+p.area}</strong>
    {kind==="calendar" ? <p>{new Date(p.start).toLocaleString()} – {new Date(p.end).toLocaleString()} · {localZone}</p> :
      <p>{p.old || "∅"} → {p.value}</p>}
    {receipt ? <div role="status" className="stack">
      <strong>{t(receipt.status==="done"?"gDone":"gUnknown")}</strong>
      {receipt.link && /^https:\/\/(calendar|www)\.google\.com\//.test(receipt.link) && <a href={receipt.link} target="_blank" rel="noreferrer">{t("gSee")}</a>}
      {receipt.status!=="done" && <button className="btn" disabled={pending} onClick={()=>confirm(true)}>{t("gVerify")}</button>}
    </div> : <>
      <p className="small">{t("gWriteHelp")}</p>
      <button className="btn primary" disabled={pending} onClick={()=>confirm(false)}>{t("gSave")}</button>
    </>}
    <button className="btn" disabled={pending} onClick={e=>{if(e.detail<2) reset();}}>{t(receipt?"close":"gCancel")}</button>
  </div>;
  if(kind==="calendar") return <div className="stack">
    <label className="field"><span>{t("gWhat")}</span><input value={title} disabled={pending} maxLength={150} onChange={e=>setTitle(e.target.value)}/></label>
    <p className="muted small">{t("gZone")} · {localZone}</p>
    <label className="field"><span>{t("gFrom")}</span><input disabled={pending} type="datetime-local" value={start} onChange={e=>setStart(e.target.value)}/></label>
    <label className="field"><span>{t("gTo")}</span><input disabled={pending} type="datetime-local" value={end} onChange={e=>setEnd(e.target.value)}/></label>
    <button className="btn primary" disabled={pending || !title.trim() || !start || !end} onClick={plan}>{t("gPlan")}</button>
  </div>;
  return <div className="stack">
    {status.demo ? <Select ariaLabel={t("gSelect")} disabled={pending} value={fileId} onChange={changeFile}
      options={["sheet","doc","pdf"].map((k,i)=>({value:"sample-"+k,label:t(["gSheet","gDoc","gPdf"][i])}))}/> : <>
      {status.picker && <button className="btn" disabled={pending} onClick={()=>{popup.current=window.open(root+"picker","orbit-picker","popup,width=800,height=640");}}>{t("gDrive")}</button>}
      <label className="field"><span>{t("gId")}</span><input disabled={pending} value={fileId} onChange={e=>changeFile(e.target.value)}/></label>
    </>}
    {(!status.demo || fileId==="sample-sheet") && <label className="field"><span>{t("gArea")}</span><input disabled={pending} value={area} placeholder="Sheet1!A1:D12" onChange={e=>{setArea(e.target.value);changeFile(fileId);}}/></label>}
    <button className="btn primary" disabled={pending || !id} onClick={()=>run(async()=>{
      setFile(undefined);
      setFile(await post<FileInfo>("file",{file_id:id,area:area.trim() || "A1:D12"}));
    })}>{t("gRead")}</button>
    {file && <>
      <strong>{file.name}</strong>
      <p className="muted small">{t("gSafe")}</p>
      {file.kind==="sheet" && <>
        <div className="og-sheet"><table><tbody>{file.rows?.map((row,i)=><tr key={i}>{row.map((v,j)=><td key={j}>{String(v)}</td>)}</tr>)}</tbody></table></div>
        <p className="small">{t(file.shared?"gShared":"gSheetEdit")}</p>
        {!file.shared && area && !area.includes(":") && !old.startsWith("=") && <>
          <label className="field"><span>{t("gEdit")}</span><input disabled={pending} value={value} onChange={e=>setValue(e.target.value)}/></label>
          <button className="btn" disabled={pending || !value || value===old || value.startsWith("=")} onClick={plan}>{t("gPlan")}</button>
        </>}
      </>}
      <ImportReview initial={file.text || file.rows?.map(row=>row.join("\t")).join("\n") || file.name} pdf={file.pdf} name={file.name} run={run} pending={pending}/>
    </>}
  </div>;
}

function MailFields({content,saved}:{content:string;saved:boolean}) {
  const {t,state,b,go} = useApp();
  const fields = [...new Set(content.match(/\b[A-Z0-9]{2}\s?\d{3,4}\b|\b[A-Z]{3}\s*(?:→|->|–|-)\s*[A-Z]{3}\b|\b\d{1,2}:\d{2}\b|(?:Passenger|旅客|乗客)\s*[:：]\s*[^\n,|]{1,60}|SAMPLE PASSENGER/g) ?? [])].slice(0,10);
  const refs = new Set((content.toUpperCase().match(/\b[A-Z][A-Z0-9]\s?\d{2,4}\b/g) || []).map(s=>s.replace(/\s/g,"")));
  const legs = state.trip_items.filter(row=>row.kind==="transit" && refs.has(row.badge.toUpperCase().replace(/\s/g,"")));
  const changes = [...content.matchAll(/(\d{1,2}:\d{2})\s*(?:→|->|改为|改至|改成|to)\s*(\d{1,2}:\d{2})/gi)];
  return <div className="og-banner small stack">
    {fields.length>0 && <p>{t("gOrigin")} · {fields.join(" · ")}</p>}
    {changes.slice(0,4).map(([_,from,to],i)=><p key={i}>{t("gPossible")} · {from} → {to}</p>)}
    {refs.size>0 && !legs.length && <p>{t("gNoMatch")}</p>}
    {legs.slice(0,6).map(leg=>{
      const trip = state.projects.find(p=>p.id===leg.project_id);
      if (!trip) return null;
      const who = leg.travelers?.map(handle=>trip.travelers?.find(x=>x.username===handle)?.display_name || handle);
      return <div key={leg.id}>
        <strong>{t("gItinerary")} · {b(trip.name)} · {leg.badge}</strong>
        <p>{leg.date} · {b(leg.title)} · {leg.start} – {leg.end} {leg.dest_tz}</p>
        <p>{t("gWho")} · {who?.length ? who.join(" / ") : t("gCheckWho")}</p>
        {saved && <button className="btn sm" type="button" onClick={()=>{
          sessionStorage.setItem("orbit.focus_trip_id",String(leg.project_id));
          sessionStorage.setItem("orbit.focus_trip_item_id",String(leg.id));
          go("trips");
        }}>{t("gGoTrip")}</button>}
      </div>;
    })}
    {!!legs.length && <p>{t("gMatchHint")}</p>}
  </div>;
}
