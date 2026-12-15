import { useEffect, useRef, useState } from "react";
import { ApiError, api } from "../api";
import { useApp } from "../ctx";
import { CloseIcon } from "./Icons";
import "./SharedSkills.css";

const LIBRARY = "/api/shared-skills";
const MAX_TITLE = 120;
const MAX_BODY = 4000;

export function offersReusableSkill(text: string) {
  if (text.trim().length < 20) return false;
  const chineseMethod = /我(?:擅长|(?:通常|一般|每次)[^。！？\n]*先[^。！？\n]+再|的(?:方法|流程|技巧|技能)(?:是|[:：]))|(?:我(?:有一套|总结了|整理了)|分享一套|这是一套)[^。！？\n]{0,32}(?:方法|流程|技巧|步骤|技能|经验|清单)/;
  const englishMethod = /\b(?:i (?:have|use|developed|built|created) (?:a |an |this |my )?(?:reusable |repeatable )?|here(?:'s| is) a (?:reusable|repeatable) )(?:workflow|method|technique|checklist|process|skill)\b/i;
  const englishDescription = /\bmy (?:go-to |reusable )?(?:workflow|method|technique|checklist|process|skill)(?: is\b|:)|\bi (?:specialize in|am skilled at|usually\b[^.!?]*\bfirst\b[^.!?]*\bthen|typically\b[^.!?]*\bfirst\b[^.!?]*\bthen)\b/i;
  return chineseMethod.test(text) || englishMethod.test(text) || englishDescription.test(text);
}

type SkillText = { title: string; body: string };
type SkillSummary = { id: string; title: string; mine: boolean };
type Skill = SkillSummary & SkillText;
type Review = SkillText & { id: string; redacted: boolean };
type Page = { kind: "library" | "edit" } | { kind: "review"; review: Review } | { kind: "read"; skill: Skill };

export function SharedSkills({ sourceText, onClose, onPublished }: {
  sourceText?: string; onClose: () => void; onPublished: () => void;
}) {
  const { t } = useApp();
  const dialogRef = useRef<HTMLDialogElement>(null);
  const headingRef = useRef<HTMLHeadingElement>(null);
  const operation = useRef(false);
  const [page, setPage] = useState<Page>({ kind: sourceText ? "edit" : "library" });
  const [draft, setDraft] = useState<SkillText>({ title: "", body: sourceText ?? "" });
  const [search, setSearch] = useState("");
  const [query, setQuery] = useState("");
  const [mine, setMine] = useState(false);
  const [results, setResults] = useState<SkillSummary[] | null>(null);
  const [refresh, setRefresh] = useState(0);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [confirmRevoke, setConfirmRevoke] = useState(false);

  useEffect(() => {
    const dialog = dialogRef.current;
    if (!dialog) return;
    dialog.showModal();
    return () => { if (dialog.open) dialog.close(); };
  }, []);

  useEffect(() => {
    headingRef.current?.focus();
    if (dialogRef.current) dialogRef.current.scrollTop = 0;
  }, [page.kind]);

  useEffect(() => {
    if (page.kind !== "library") return;
    let active = true;
    setResults(null);
    setError("");
    const params = new URLSearchParams({ q: query, mine: String(mine) });
    void api<{ skills: SkillSummary[] }>(`${LIBRARY}?${params}`).then(({ skills }) => {
      if (active) setResults(skills);
    }).catch(() => {
      if (active) { setResults([]); setError("sharedSkillError"); }
    });
    return () => { active = false; };
  }, [mine, page.kind, query, refresh]);

  function move(next: Page) {
    setError("");
    setNotice("");
    setConfirmRevoke(false);
    setPage(next);
  }

  async function perform(action: () => Promise<void>, errorKey = "sharedSkillError") {
    if (operation.current) return;
    operation.current = true;
    setBusy(true);
    setError("");
    setNotice("");
    try {
      await action();
    } catch (issue) {
      if (issue instanceof ApiError && [404, 409].includes(issue.status) && page.kind === "review") {
        setPage({ kind: "edit" });
        errorKey = "sharedSkillReviewExpired";
      }
      setError(errorKey);
    } finally {
      operation.current = false;
      setBusy(false);
    }
  }

  function openSkill(id: string) {
    void perform(async () => move({ kind: "read", skill: await api<Skill>(`${LIBRARY}/${id}`) }), "sharedSkillUnavailable");
  }

  function publish(review: Review) {
    const { id, title, body } = review;
    void perform(async () => {
      const skill = await api<SkillSummary>(LIBRARY, "POST", { id, title, body, confirmed: true });
      move({ kind: "read", skill: { ...skill, body } });
      setNotice("sharedSkillPublished");
      onPublished();
    });
  }

  const heading = page.kind === "edit" ? "sharedSkillWrite"
    : page.kind === "review" ? "sharedSkillPreview" : "sharedSkillLibrary";

  return <dialog ref={dialogRef} className="shared-skill-dialog" aria-labelledby="shared-skill-heading" aria-busy={busy}
    onCancel={(event) => { event.preventDefault(); if (!busy) onClose(); }}>
    <header className="shared-skill-header">
      <h2 id="shared-skill-heading" ref={headingRef} tabIndex={-1}>{t(heading)}</h2>
      <button type="button" className="icon-btn" aria-label={t("close")} disabled={busy} onClick={onClose}>
        <CloseIcon size={18} />
      </button>
    </header>

    {page.kind === "library" && <>
      <form className="shared-skill-search" onSubmit={(event) => {
        event.preventDefault();
        setQuery(search.trim());
        setRefresh((value) => value + 1);
      }}>
        <input type="search" aria-label={t("sharedSkillSearchLabel")} placeholder={t("sharedSkillSearchLabel")}
          value={search} maxLength={MAX_TITLE} disabled={busy} onChange={(event) => setSearch(event.target.value)} />
        <button type="submit" className="btn sm" disabled={busy}>{t("sharedSkillSearch")}</button>
      </form>
      <div className="shared-skill-actions">
        <button type="button" className="btn sm" aria-pressed={mine} disabled={busy} onClick={() => setMine(!mine)}>{t("sharedSkillMine")}</button>
        <button type="button" className="btn sm" disabled={busy} onClick={() => {
          setDraft({ title: "", body: "" });
          move({ kind: "edit" });
        }}>{t("sharedSkillWrite")}</button>
      </div>
      {results === null ? <p className="small muted" role="status">{t("sharedSkillLoading")}</p>
        : results.length > 0 ? <ul className="shared-skill-list">
          {results.map((skill) => <li key={skill.id}>
            <button type="button" className="shared-skill-result" disabled={busy} onClick={() => openSkill(skill.id)}>
              <span>{skill.title}</span>
            </button>
          </li>)}
        </ul> : !error && <p className="small muted">{t("sharedSkillEmpty")}</p>}
    </>}

    {page.kind === "edit" && <form className="shared-skill-editor" onSubmit={(event) => {
      event.preventDefault();
      void perform(async () => {
        const review = await api<Review>(`${LIBRARY}/preview`, "POST", draft);
        setDraft({ title: review.title, body: review.body });
        move({ kind: "review", review });
      });
    }}>
      <p className="small muted">{t("sharedSkillPrivacy")}</p>
      <label>{t("sharedSkillTitle")}<input required maxLength={MAX_TITLE} value={draft.title} disabled={busy}
        onChange={(event) => setDraft({ ...draft, title: event.target.value })} /></label>
      <label>{t("sharedSkillBody")}<textarea required rows={7} maxLength={MAX_BODY} value={draft.body} disabled={busy}
        onChange={(event) => setDraft({ ...draft, body: event.target.value })} /></label>
      <div className="shared-skill-actions">
        <button type="submit" className="btn primary" disabled={busy || !draft.title.trim() || !draft.body.trim()}>{t("sharedSkillRedactPreview")}</button>
        <button type="button" className="btn" disabled={busy} onClick={onClose}>{t("cancel")}</button>
      </div>
    </form>}

    {page.kind === "review" && <>
      <p className="small muted">{t("sharedSkillAudience")}</p>
      {page.review.redacted && <p className="small muted">{t("sharedSkillRedacted")}</p>}
      <SkillContent text={page.review} />
      <div className="shared-skill-actions">
        <button type="button" className="btn primary" disabled={busy} onClick={() => publish(page.review)}>{t("sharedSkillPublish")}</button>
        <button type="button" className="btn" disabled={busy} onClick={() => move({ kind: "edit" })}>{t("sharedSkillEdit")}</button>
      </div>
    </>}

    {page.kind === "read" && <>
      <SkillContent text={page.skill} />
      <p className="small muted">{t("sharedSkillReference")}</p>
      <div className="shared-skill-actions">
        <button type="button" className="btn" disabled={busy} onClick={() => move({ kind: "library" })}>{t("sharedSkillBack")}</button>
        <button type="button" className="btn" disabled={busy} onClick={() => void perform(async () => {
          await navigator.clipboard.writeText(`${page.skill.title}\n\n${page.skill.body}`);
          setNotice("sharedSkillCopied");
        }, "sharedSkillCopyError")}>{t("sharedSkillCopy")}</button>
        {page.skill.mine && !confirmRevoke && <button type="button" className="btn" disabled={busy}
          onClick={() => setConfirmRevoke(true)}>{t("sharedSkillRevoke")}</button>}
      </div>
      {page.skill.mine && confirmRevoke && <div className="shared-skill-actions">
        <button type="button" className="btn" disabled={busy} onClick={() => void perform(async () => {
          await api(`${LIBRARY}/${page.skill.id}`, "DELETE");
          move({ kind: "library" });
          setNotice("sharedSkillRevoked");
        })}>{t("sharedSkillConfirmRevoke")}</button>
        <button type="button" className="btn" disabled={busy} onClick={() => setConfirmRevoke(false)}>{t("cancel")}</button>
      </div>}
    </>}

    {busy && <p className="small muted" role="status">{t("sharedSkillLoading")}</p>}
    {notice && <p className="small" role="status">{t(notice)}</p>}
    {error && <p className="small" role="alert">{t(error)}</p>}
  </dialog>;
}

function SkillContent({ text }: { text: SkillText }) {
  return <article className="shared-skill-content">
    <h3>{text.title}</h3>
    <p>{text.body}</p>
  </article>;
}
