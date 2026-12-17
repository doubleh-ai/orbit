"""Explicitly published, inert text references for authenticated Orbit users."""

import hashlib
import json
import re
import time
from typing import Annotated
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Path, Query
from pydantic import BaseModel, ConfigDict, Field, StrictBool

from .db import get_db
from .skill_privacy import redact as _redact

SCHEMA = """
CREATE TABLE IF NOT EXISTS shared_skills (
  id TEXT PRIMARY KEY,
  owner_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  review_digest TEXT NOT NULL DEFAULT '',
  review_expires_at INTEGER NOT NULL,
  title TEXT,
  body TEXT,
  published_at INTEGER,
  CHECK ((title IS NULL) = (body IS NULL)),
  CHECK (title IS NULL OR published_at IS NOT NULL)
);
CREATE INDEX IF NOT EXISTS shared_skills_published ON shared_skills(published_at DESC, id)
  WHERE title IS NOT NULL;
CREATE INDEX IF NOT EXISTS shared_skills_owner ON shared_skills(owner_id, published_at DESC, id)
  WHERE title IS NOT NULL;
CREATE INDEX IF NOT EXISTS shared_skills_expiry ON shared_skills(review_expires_at)
  WHERE published_at IS NULL;
CREATE TABLE IF NOT EXISTS shared_skill_sources (
  skill_id TEXT PRIMARY KEY REFERENCES shared_skills(id) ON DELETE CASCADE,
  answer_id INTEGER NOT NULL,
  receipt_id INTEGER NOT NULL,
  fingerprint TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS shared_skill_receipt ON shared_skill_sources(receipt_id);
"""

REVIEW_TTL = 30 * 60


def _adjacent_request(text: str) -> bool:
    """Only explicit requests referring to the previous turn, never quoted examples or questions."""
    return bool(re.fullmatch(
        r"(?:(?:请|麻烦|帮我|请帮我)?\s*(?:把|将)?\s*"
        r"(?:上面|上边|刚才|上一条|上一个|这条|这个)(?:的|这条|这个|那条|那个|那份|这份|一条)?"
        r"(?:方法|攻略|指南|内容|记忆|步骤|技巧|回答|消息|建议|经验)?\s*"
        r"(?:(?:加入|添加|加|存|保存|发布|分享|放|整理|做)(?:到|进|入|为|成)?\s*"
        r"共享\s*(?:技能|指南|skills?)\s*(?:库|里|中|去|吧)*"
        r"(?:[，,、\s]*(?:分享|共享)给(?:大家|所有人))?|分享给(?:大家|所有人)吧?)"
        r"|(?:please\s+)?share\s+(?:it|this|that|the last one)\s+with everyone"
        r"|(?:please\s+)?(?:add|save|publish|share)\s+(?:it|this|that|the above|the previous)"
        r"(?:\s+(?:memory|guide|method|answer|message))?\s+(?:as (?:a )?|to |in )(?:the )?"
        r"shared skills?(?: library)?)\s*[。.！!]*", text.strip(), re.I,
    ))


_TOPIC_REQUEST = re.compile(
    r"(?:(?:刚刚|刚才)?聊的[^，。！？\n]{1,20}先放放[，,]\s*)?"
    r"(?:请帮我|请|麻烦|帮我)?(?:把|将)?(?:上面|上边|刚才|上一条|上一个|这条|这个)?(?:的)?"
    r"(?P<topic>[\w ·-]{1,40}?)(?:的部分)?"
    r"(?:(?:加入|添加|加|存|保存|发布|分享|放|整理|转|做)(?:到|进|入|为|成)?\s*"
    r"共享\s*(?:技能|skills?)\s*(?:库|里|中|去|吧)*(?:[，,、\s]*(?:分享|共享)给(?:大家|所有人))?"
    r"|(?:分享|共享)给(?:大家|所有人)|给全站共享)"
    r"(?:[，,][^。？！\n]{1,30}(?:不要|别)带过去)?[吧。！!.]*", re.I,
)


def _topic_key(value):
    return re.sub(
        r"那份|这份|那条|这条|的|指南|攻略|说明|方法|内容|记忆|步骤|技巧|回答|消息|建议|经验|部分|\s",
        "", value.casefold(),
    )


def _topic(text):
    command = re.sub(r"[，,][^。？！\n]{1,30}(?:不要|别)带过去[。！!.]*$", "", text)
    if re.search(r"别|不|取消|暂停|无法|能否|可以|怎么|示例|如果|吗|暂时|请勿|不要|禁止|拒绝|能不能|如何", command):
        return None
    match = _TOPIC_REQUEST.fullmatch(text.strip())
    if not match:
        return None
    topic = _topic_key(match["topic"])
    return topic if len(topic) >= 2 else None


def cancelled_request(text: str) -> bool:
    return bool(re.search(
        r"(?:别|不要|不再|不用|暂停|取消|先不|不想|停止|请勿|禁止).{0,16}(?:共享|分享|发布)|"
        r"(?:共享|分享|发布).{0,8}(?:先别|别再|暂停|取消|算了)|"
        r"\b(?:stop|cancel|never|don['’]t|do not)\s+(?:the )?(?:shar\w*|publish\w*|(?:make|add|turn)\b.{0,45}\b(?:skill|share)\w*)\b", text, re.I,
    ))


def previous_skill_request(text: str) -> bool:
    return _adjacent_request(text) or _topic(text) is not None


def describes_method(text: str) -> bool:
    """Recognize a contributed method, without intercepting follow-up questions or commands."""
    if len(text.strip()) < 20 or re.search(r"[?？]|请帮|帮我|可不可以|能否|可以吗|\b(?:please|can you)\b", text, re.I):
        return False
    return bool(re.match(
        r"\s*(?:我(?:有一套|总结了|整理了|的)|分享一套|这是一套)[^。！？\n]{0,32}(?:方法|流程|技巧|步骤|技能|经验|清单)"
        r"|\s*(?:my|i (?:have|use|developed|built|created) (?:a|an|this|my)) (?:reusable |repeatable )?"
        r"(?:workflow|method|technique|checklist|process|skill)\b", text, re.I,
    ))


SKILL_ID = r"^[0-9a-f]{32}$"


class SkillText(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    title: str = Field(min_length=1, max_length=120)
    body: str = Field(min_length=1, max_length=4000)


class PreviewSkill(SkillText):
    answer_id: int | None = Field(default=None, strict=True, gt=0)


class PublishSkill(SkillText):
    id: str = Field(pattern=SKILL_ID)
    confirmed: StrictBool


def _digest(title: str, body: str) -> str:
    return hashlib.sha256(json.dumps(["review-v2", title, body], ensure_ascii=False).encode()).hexdigest()


def _summary(row, uid: int) -> dict:
    return {"id": row["id"], "title": row["title"], "mine": row["owner_id"] == uid}


def _matches_topic(topic: str, content: str) -> bool:
    # Keep a place and its landmark in one phrase. A departure city and an
    # unrelated arrival airport can occur in the same guide.
    def normalize(value):
        return re.sub(r"网约车|上车|打车", "叫车", re.sub(r"\s|的", "", value.casefold()))

    key, text = normalize(topic), normalize(content)
    if key in text:
        return True
    if re.search("[a-z]", key):
        key = re.sub(r"guide$|instructions$", "", key)
        return bool(key and key in text)
    parts = [p for p in re.split(r"(机场|叫车)", key) if p]
    if not 2 <= len(parts) <= 4:
        return False
    # Allow a specific airport name between city and airport, and a short
    # qualifier before the service. Do not bridge clauses or travel legs.
    gap = r"(?:(?!出发|离开|前往|飞往|抵达|到达|转机|叫车)[\u4e00-\u9fff]){0,8}"
    return bool(re.search(gap.join(map(re.escape, parts)), text))


def _in_scope(db, uid, row, mode, meta):
    from .followups import readable_chat

    prior = json.loads(row["meta_json"])
    if prior.get("cabin") != meta.get("cabin") and not (
        meta.get("cabin") == "agents" and
        any(intent.get("action_id") == "agents.focus_memory" for intent in prior.get("ui_intents", []))
    ):
        return False
    return (row["mode"] == mode and not prior.get("private_query")
            and bool(prior.get("single_agent")) == bool(meta.get("single_agent"))
            and row["project_id"] == meta["scope_project"]
            and all(prior.get(k) == meta.get(k) for k in ("scope_project", "ledger_id", "direct_target"))
            and readable_chat(db, uid, row))


def _saved_text(db, uid, saved, source, mode, meta):
    if (saved["sender_kind"] != "agent" or source["sender_kind"] != "user"
            or not _in_scope(db, uid, saved, mode, meta)):
        return ""
    # Settings can follow a saved memory's receipt without changing its scope.
    if not _in_scope(db, uid, source, mode, {**meta, "cabin": json.loads(saved["meta_json"]).get("cabin")}):
        return ""
    plan = json.loads(saved["action_json"] or "{}")
    results = plan.get("results") or []
    if (saved["action_state"] not in ("", "applied") or plan.get("kind") != "structured_plan"
            or plan.get("user_message_id") != source["id"] or len(results) != 1):
        return ""
    result = results[0]
    if result.get("type") != "save_memory" or result.get("status") != "applied":
        return ""
    memory = db.execute(
        "SELECT content FROM companion_memories WHERE id=? AND user_id=? AND source='chat' "
        "AND active=1 AND updated_at=created_at AND (expires_at IS NULL OR expires_at>unixepoch()) "
        "AND (project_id IS NULL OR project_id=?)", (result.get("id"), uid, meta["scope_project"]),
    ).fetchone()
    if not memory or memory["content"][:120] != result.get("title"):
        return ""
    body = _redact(memory["content"]).strip()
    # A redacted placeholder alone is not an editable method.
    return body if re.search(r"\w", body) and len(body) <= 4000 else ""


def _recent(db, uid, limit, anchor=None):
    return db.execute(
        "SELECT id,mode,sender_kind,project_id,meta_json,action_state,action_json "
        "FROM agent_messages WHERE user_id=? AND (? IS NULL OR id<=?) ORDER BY id DESC LIMIT ?",
        (uid, anchor, anchor, limit),
    ).fetchall()


def draft_source(db, uid, mode, meta, text, intent=None):
    """Pin a single receipt inside the chat write transaction. Never copy the private text."""
    if mode not in ("direct", "router") or meta.get("private_query") or cancelled_request(text):
        return None
    # Describing an example is not consent to retrieve private notes.
    if re.search(r"(?:示例|举例|假设|如果我说|例如)[：:\s，,]*|\b(?:example|hypothetically|what if|suppose)\b", text, re.I):
        return None
    if intent is None:
        previous = _adjacent_request(text)
        topic = None if previous else _topic(text)
    else:
        # The model may identify a subject, never a row ID, scope or draft body.
        if not isinstance(intent, dict) or intent.get("kind") != "share":
            return None
        previous = intent.get("previous", False)
        value = intent.get("topic", "")
        if not isinstance(previous, bool) or not isinstance(value, str) or len(value) > 80:
            return None
        if value.casefold() not in text.casefold():
            return None
        topic = _topic_key(value)
        if topic and len(topic) < 2:
            return None
        # The model cannot drop a qualifier present in an explicit title.
        stated = None if _adjacent_request(text) else _topic(text)
        if stated and (not topic or topic in stated):
            topic = stated
        # Only allow an unqualified previous-item lookup if the user actually
        # refers back. A missing model field is not permission to pick the last row.
        if previous and not topic and not re.search(
            r"上面|上边|刚才|刚刚|上(?:一)?[条个份]|[这那][个条份段套]|"
            r"\b(?:this|that|it|above|last|previous|preceding)\b", text, re.I,
        ):
            return None
    if not previous and not topic:
        return None
    anchor = meta.get("reply_to_id")
    recent = _recent(db, uid, 2 if previous else 40, anchor)
    if anchor and (not recent or recent[0]["id"] != anchor or recent[0]["sender_kind"] != "agent"
                   or not _in_scope(db, uid, recent[0], mode, meta)):
        return None
    matches = []
    for saved, source in zip(recent, recent[1:]):
        content = _saved_text(db, uid, saved, source, mode, meta)
        if content and (not topic or _matches_topic(topic, content)):
            matches.append(saved["id"])
    return matches[0] if len(matches) == 1 else None


def _previous_memory(db, uid: int, answer_id: int) -> str:
    pair = _recent(db, uid, 2)
    if len(pair) != 2 or pair[0]["id"] != answer_id:
        return ""
    answer, request = pair
    meta = json.loads(answer["meta_json"])
    anchor = meta.get("shared_skill_source")
    mode = answer["mode"]
    if (meta.get("shared_skill_request") != "previous_memory" or not anchor or mode not in ("direct", "router")
            or answer["sender_kind"] != "agent" or request["sender_kind"] != "user"
            or not all(_in_scope(db, uid, r, mode, meta) for r in pair)):
        return ""
    rows = _recent(db, uid, 2, anchor)
    if len(rows) != 2 or rows[0]["id"] != anchor or anchor >= request["id"]:
        return ""
    return _saved_text(db, uid, *rows, mode, meta)


def _review_source(db, uid, answer_id):
    body = _previous_memory(db, uid, answer_id)
    if not body:
        raise HTTPException(409, "skill source unavailable")
    answer = db.execute("SELECT meta_json FROM agent_messages WHERE user_id=? AND id=?", (uid, answer_id)).fetchone()
    return json.loads(answer["meta_json"])["shared_skill_source"], _digest("source", body)


def _retire_previews(db, uid, digest, receipt_id):
    # A second tab may have edited the same saved guide, or pasted the same text.
    # Cancel only unconfirmed copies. A draft from someone else stays independent.
    db.execute(
        "DELETE FROM shared_skills WHERE owner_id=? AND published_at IS NULL "
        "AND (review_digest=? OR id IN (SELECT skill_id FROM shared_skill_sources WHERE receipt_id=?))",
        (uid, digest, receipt_id),
    )


def router(auth, bump) -> APIRouter:
    routes = APIRouter(prefix="/api/shared-skills")

    @routes.get("")
    def search(ctx=Depends(auth), q: str = Query("", max_length=120), mine: bool = False):
        uid = ctx["user"]["id"]
        terms = q.casefold().split()
        owner_filter = " AND owner_id=?" if mine else ""
        term_filter = " AND instr(fold(title || char(10) || body), ?) > 0" * len(terms)
        params = ([uid] if mine else []) + terms
        with get_db() as db:
            db.create_function("fold", 1, str.casefold, deterministic=True)
            rows = db.execute(
                "SELECT id,title,owner_id FROM shared_skills WHERE title IS NOT NULL"
                + owner_filter + term_filter + " ORDER BY published_at DESC, id LIMIT 30", params,
            ).fetchall()
        return {"skills": [_summary(row, uid) for row in rows]}

    @routes.get("/from-chat/{answer_id}")
    def from_chat(answer_id: int, ctx=Depends(auth)):
        with get_db() as db:
            db.execute("BEGIN")
            body = _previous_memory(db, ctx["user"]["id"], answer_id)
        # A short editable heading. Keep the complete redacted text in the editor only.
        title = re.split(r"[。！？!?\n：:，,]|\.\s", body, maxsplit=1)[0].strip()
        return {"title": (title or body)[:48], "body": body}

    @routes.post("/preview")
    def preview(text: PreviewSkill, ctx=Depends(auth)):
        uid = ctx["user"]["id"]
        title, body = _redact(text.title), _redact(text.body)
        skill_id = uuid4().hex
        with get_db() as db:
            db.execute("BEGIN IMMEDIATE")
            now = int(time.time())
            db.execute("DELETE FROM shared_skills WHERE published_at IS NULL AND review_expires_at<=?", (now,))
            source = _review_source(db, uid, text.answer_id) if text.answer_id else None
            db.execute(
                "INSERT INTO shared_skills(id,owner_id,review_digest,review_expires_at) VALUES(?,?,?,?)",
                (skill_id, uid, _digest(title, body), now + REVIEW_TTL),
            )
            if source:
                db.execute("INSERT INTO shared_skill_sources(skill_id,answer_id,receipt_id,fingerprint) VALUES(?,?,?,?)",
                           (skill_id, text.answer_id, *source))
        return {"id": skill_id, "title": title, "body": body, "redacted": (title, body) != (text.title, text.body)}

    @routes.delete("/preview/{skill_id}")
    def cancel(skill_id: Annotated[str, Path(pattern=SKILL_ID)], ctx=Depends(auth)):
        uid = ctx["user"]["id"]
        with get_db() as db:
            result = db.execute("DELETE FROM shared_skills WHERE id=? AND owner_id=? AND published_at IS NULL",
                                (skill_id, uid))
            if not result.rowcount:
                if db.execute("SELECT 1 FROM shared_skills WHERE id=? AND owner_id=?", (skill_id, uid)).fetchone():
                    raise HTTPException(409, "skill already confirmed")
                raise HTTPException(404, "skill preview unavailable")
        return {"cancelled": True}

    @routes.post("", status_code=201)
    def publish(text: PublishSkill, ctx=Depends(auth)):
        if not text.confirmed:
            raise HTTPException(422, "skill publication requires confirmation")
        uid = ctx["user"]["id"]
        with get_db() as db:
            db.execute("BEGIN IMMEDIATE")
            now = int(time.time())
            row = db.execute(
                "SELECT s.*,r.answer_id,r.receipt_id,r.fingerprint FROM shared_skills s "
                "LEFT JOIN shared_skill_sources r ON r.skill_id=s.id WHERE s.id=? AND s.owner_id=?", (text.id, uid),
            ).fetchone()
            if not row:
                raise HTTPException(404, "skill preview unavailable")
            if row["published_at"] is not None:
                if (row["title"], row["body"]) == (text.title, text.body):
                    return _summary(row, uid)
                raise HTTPException(409, "skill no longer available")
            digest = _digest(text.title, text.body)
            if row["review_expires_at"] <= now or row["review_digest"] != digest:
                raise HTTPException(409, "review the current skill text before publishing")
            if row["answer_id"] and _review_source(db, uid, row["answer_id"]) != (row["receipt_id"], row["fingerprint"]):
                raise HTTPException(409, "skill source unavailable")
            if db.execute(
                "SELECT 1 FROM shared_skills s LEFT JOIN shared_skill_sources r ON r.skill_id=s.id "
                "WHERE s.owner_id=? AND s.title IS NOT NULL AND ((s.title=? AND s.body=?) OR r.receipt_id=?)",
                (uid, text.title, text.body, row["receipt_id"]),
            ).fetchone():
                raise HTTPException(409, "skill already published")
            db.execute("UPDATE shared_skills SET title=?,body=?,published_at=?,review_digest='' WHERE id=?",
                       (text.title, text.body, now, text.id))
            _retire_previews(db, uid, digest, row["receipt_id"])
        bump()
        return {"id": text.id, "title": text.title, "mine": True}

    @routes.get("/{skill_id}/availability")
    def availability(skill_id: Annotated[str, Path(pattern=SKILL_ID)], ctx=Depends(auth)):
        with get_db() as db:
            visible = db.execute("SELECT 1 FROM shared_skills WHERE id=? AND title IS NOT NULL", (skill_id,)).fetchone()
        return {"available": bool(visible)}

    @routes.get("/{skill_id}")
    def read(skill_id: Annotated[str, Path(pattern=SKILL_ID)], ctx=Depends(auth)):
        with get_db() as db:
            row = db.execute(
                "SELECT id,title,body,owner_id FROM shared_skills WHERE id=? AND title IS NOT NULL", (skill_id,),
            ).fetchone()
        if row is None:
            raise HTTPException(404, "shared skill unavailable")
        return {**_summary(row, ctx["user"]["id"]), "body": row["body"]}

    @routes.delete("/{skill_id}")
    def revoke(skill_id: Annotated[str, Path(pattern=SKILL_ID)], ctx=Depends(auth)):
        uid = ctx["user"]["id"]
        with get_db() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(
                "SELECT s.title,s.body,r.receipt_id FROM shared_skills s LEFT JOIN shared_skill_sources r ON r.skill_id=s.id "
                "WHERE s.id=? AND s.owner_id=? AND s.published_at IS NOT NULL", (skill_id, uid),
            ).fetchone()
            if not row:
                raise HTTPException(404, "shared skill unavailable")
            if row["title"] is None:
                return {"revoked": True}
            _retire_previews(db, uid, _digest(row["title"], row["body"]), row["receipt_id"])
            db.execute("UPDATE shared_skills SET title=NULL,body=NULL WHERE id=?", (skill_id,))
            db.execute("DELETE FROM shared_skill_sources WHERE skill_id=?", (skill_id,))
        bump()
        return {"revoked": True}

    return routes
