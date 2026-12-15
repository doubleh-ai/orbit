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
"""

REVIEW_TTL = 30 * 60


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
REDACTED = "[…]"
SENSITIVE = tuple(re.compile(pattern, re.IGNORECASE) for pattern in (
    r"(?:https?://|www\.)[^\s<>，。；、]+",
    r"[\w.+-]+@[\w.-]+\.[a-z]{2,}",
    r"(?<!\w)(?:bearer[ \t]+|(?:sk|ghp|github_pat)[-_])[a-z0-9_-]{8,}",
    r"(?:\b(?:api[ _-]?key|(?:access[ _-]?)?token|password|secret|passport(?:[ _-]?number)?)\b"
    r"|密码|密钥|令牌|护照号|身份证号)[\"']?[ \t]*[:：=][ \t]*(?:\"[^\"\r\n]*\"|'[^'\r\n]*'|[^\s,;，；。]+)",
    r"(?<![\w.])(?:\+\d{1,3}[ .-]?)?(?:\(\d{3}\)[ .-]?|\d{3}[ .-]?)\d{3}[ .-]?\d{4}(?![\w.])",
    r"(?<!\d)(?:\+?86[ -]?)?1[3-9]\d[ -]?\d{4}[ -]?\d{4}(?!\d)",
))


class SkillText(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    title: str = Field(min_length=1, max_length=120)
    body: str = Field(min_length=1, max_length=4000)


class PublishSkill(SkillText):
    id: str = Field(pattern=SKILL_ID)
    confirmed: StrictBool


def _redact(value: str) -> str:
    for pattern in SENSITIVE:
        value = pattern.sub(REDACTED, value)
    return value


def _digest(title: str, body: str) -> str:
    return hashlib.sha256(json.dumps([title, body], ensure_ascii=False).encode()).hexdigest()


def _summary(row, uid: int) -> dict:
    return {"id": row["id"], "title": row["title"], "mine": row["owner_id"] == uid}


def router(auth) -> APIRouter:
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

    @routes.post("/preview")
    def preview(text: SkillText, ctx=Depends(auth)):
        uid = ctx["user"]["id"]
        title, body = _redact(text.title), _redact(text.body)
        now = int(time.time())
        skill_id = uuid4().hex
        with get_db() as db:
            db.execute("DELETE FROM shared_skills WHERE published_at IS NULL AND review_expires_at<=?", (now,))
            db.execute(
                "INSERT INTO shared_skills(id,owner_id,review_digest,review_expires_at) VALUES(?,?,?,?)",
                (skill_id, uid, _digest(title, body), now + REVIEW_TTL),
            )
        return {"id": skill_id, "title": title, "body": body, "redacted": (title, body) != (text.title, text.body)}

    @routes.post("", status_code=201)
    def publish(text: PublishSkill, ctx=Depends(auth)):
        if not text.confirmed:
            raise HTTPException(422, "skill publication requires confirmation")
        uid = ctx["user"]["id"]
        now = int(time.time())
        with get_db() as db:
            db.execute(
                "UPDATE shared_skills SET title=?, body=?, published_at=?, review_digest='' "
                "WHERE id=? AND owner_id=? AND published_at IS NULL AND review_expires_at>? AND review_digest=?",
                (text.title, text.body, now, text.id, uid, now, _digest(text.title, text.body)),
            )
            row = db.execute("SELECT title,body FROM shared_skills WHERE id=? AND owner_id=?", (text.id, uid)).fetchone()
            if row is None:
                raise HTTPException(404, "skill preview unavailable")
            if (row["title"], row["body"]) != (text.title, text.body):
                raise HTTPException(409, "review the current skill text before publishing")
        return {"id": text.id, "title": text.title, "mine": True}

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
        with get_db() as db:
            changed = db.execute(
                "UPDATE shared_skills SET title=NULL, body=NULL WHERE id=? AND owner_id=? AND published_at IS NOT NULL",
                (skill_id, ctx["user"]["id"]),
            ).rowcount
            if not changed:
                raise HTTPException(404, "shared skill unavailable")
        return {"revoked": True}

    return routes
