"""Orbit API: auth, areas (work / trips / life), triage, schedule, timezones, agents, chat, ICS, SSE."""

import asyncio
import base64
import binascii
from collections import Counter
from decimal import Decimal, ROUND_HALF_UP
import csv
import hashlib
import hmac
import io
import ipaddress
import json
import logging
import os
import queue
import re
import secrets
import socket
import sqlite3
import threading
import time
import unicodedata
import urllib.parse
import urllib.request
from contextlib import asynccontextmanager, contextmanager, nullcontext
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Annotated, Literal
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

from fastapi import Depends, FastAPI, Header, HTTPException, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError, field_validator

from . import action_receipts, agent_brain, agent_documents, config, connections, heartbeat, ledger, llm, map_tiles, mascots, notify, ops, schedule, seed, timezones, trash, travel, trip_hub, webpush, work
from . import chat_jobs, chat_vouchers, trip_calendar, trip_document_links as voucher_links, trip_locations, trip_notifications, trip_pass, trip_status
from .assets import BUNDLE_TYPES, FINGERPRINT, BundleFiles
from .db import get_db, init_db
from . import notification_inbox, resumable_upload, rituals
from . import personal_requests, trip_progress, assistant_queries, followups, entry_helper
from . import upload_trace, trip_changes, trip_members, task_chain, delegation, expense_intent, triage_schedule
from . import meeting_receipts
from . import google_link, life_calendar, guest_ledger, ledger_history, ledger_reports, orbit_call, shared_skills, trip_watch
from .security import hash_password, new_token, throttled, token_hash, verify_password

ROLES_WRITE = ("owner", "editor")
_revision = {"n": 0}
LEAD = {"triage": "navi", "schedule": "tempo", "work": "forge", "trips": "roam", "ledger": "iggy", "life": "iggy", "connections": "navi", "agents": "navi"}
AGENT_NAMES = {"navi": "Navi", "tempo": "Tempo", "forge": "Forge", "roam": "Roam", "iggy": "Iggy", "scout": "Scout"}
DATE_RE = r"^\d{4}-\d{2}-\d{2}$"
TIME_RE = r"^([01]\d|2[0-3]):[0-5]\d$"
MEMORY_CATEGORY_RE = r"^(preference|schedule_rule|fact|style)$"
PUBLIC_LINK_HEADERS = {"Cache-Control": "no-store", "Referrer-Policy": "no-referrer", "X-Robots-Tag": "noindex, nofollow"}
logger = logging.getLogger(__name__)


def bump() -> None:
    _revision["n"] += 1


class Body(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


def _tz(value: str | None) -> str | None:
    if value is not None and not timezones.valid_tz(value):
        raise ValueError("unknown timezone")
    return value


def _optional_day(value: str | None) -> str | None:
    if value:
        date.fromisoformat(value)
    return value


class Credentials(Body):
    username: str = Field(min_length=3, max_length=32, pattern=r"^[a-zA-Z0-9_.-]+$")
    password: str = Field(min_length=8, max_length=128)
    display_name: str = Field(default="", max_length=40)
    locale: str = Field(default="zh", pattern="^(zh|en)$")
    timezone: str = Field(default="Asia/Shanghai")
    invite_code: str = Field(default="", max_length=64)

    @field_validator("timezone")
    @classmethod
    def check_tz(cls, value):
        return _tz(value)


class Preferences(Body):
    trip_document_visibility: Literal["shared", "private"] | None = None
    locale: str | None = Field(default=None, pattern="^(zh|en)$")
    theme: str | None = Field(default=None, pattern="^(light|dark)$")
    skin: str | None = Field(default=None, pattern="^(companion|minimal)$")
    minimal_tone: str | None = Field(default=None, pattern="^(graphite|stone)$")
    trash_retention_days: int | None = None
    focus_dnd: bool | None = None
    quiet_hours: str | None = Field(default=None, pattern=r"^(?:(?:[01][0-9]|2[0-3]):[0-5][0-9]-(?:[01][0-9]|2[0-3]):[0-5][0-9])?$")

    @field_validator("quiet_hours")
    @classmethod
    def check_quiet_range(cls, value):
        if value and value[:5] == value[6:]:
            raise ValueError("choose different times or disable quiet hours")
        return value

    home_timezone: str | None = None
    secondary_timezone: str | None = None

    @field_validator("home_timezone", "secondary_timezone")
    @classmethod
    def check_tz(cls, value):
        return _tz(value)

    @field_validator("trash_retention_days")
    @classmethod
    def check_retention(cls, value):
        if value is not None and value not in trash.VALID_RETENTION_DAYS:
            raise ValueError("trash_retention_days must be 7, 14, 30, or 90")
        return value


class ReceiptedCreate(Body):
    # Optional for older clients. One identifier per user gesture, not per title.
    request_id: str | None = Field(default=None, pattern=r"^[A-Za-z0-9_-]{16,64}$")


class ProjectCreate(ReceiptedCreate):
    name: str = Field(min_length=1, max_length=60)
    domain: str = Field(default="work", pattern="^(work|trip|life)$")
    timezone: str = Field(default="Asia/Shanghai")
    start_date: str = Field(default="", pattern=r"^(\d{4}-\d{2}-\d{2})?$")
    end_date: str = Field(default="", pattern=r"^(\d{4}-\d{2}-\d{2})?$")
    destination: str = Field(default="", max_length=60)
    summary: str | None = Field(default=None, max_length=2000)
    description: str | None = Field(default=None, max_length=2000)
    cycle: str = Field(default="", max_length=40)
    health: str = Field(default="on_track", pattern="^(on_track|at_risk|off_track)$")
    status: str = Field(default="active", min_length=1, max_length=32)
    target_date: str = Field(default="", pattern=r"^(\d{4}-\d{2}-\d{2})?$")
    color: str = Field(default="", max_length=32)

    @field_validator("timezone")
    @classmethod
    def check_tz(cls, value):
        return _tz(value)

    @field_validator("start_date", "end_date", "target_date")
    @classmethod
    def check_date(cls, value):
        return _optional_day(value)


class ProjectPatch(Body):
    base_version: str | None = Field(default=None, pattern="^[a-f0-9]{64}$")
    name: str | None = Field(default=None, min_length=1, max_length=60)
    summary: str | None = Field(default=None, max_length=2000)
    description: str | None = Field(default=None, max_length=2000)
    destination: str | None = Field(default=None, max_length=60)
    cycle: str | None = Field(default=None, max_length=40)
    health: str | None = Field(default=None, pattern="^(on_track|at_risk|off_track)$")
    timezone: str | None = None
    start_date: str | None = Field(default=None, pattern=r"^(\d{4}-\d{2}-\d{2})?$")
    end_date: str | None = Field(default=None, pattern=r"^(\d{4}-\d{2}-\d{2})?$")
    status: str | None = Field(default=None, min_length=1, max_length=32)
    target_date: str | None = Field(default=None, pattern=r"^(\d{4}-\d{2}-\d{2})?$")
    color: str | None = Field(default=None, max_length=32)

    @field_validator("target_date", "start_date", "end_date")
    @classmethod
    def check_date(cls, value):
        return _optional_day(value)

    @field_validator("timezone")
    @classmethod
    def check_tz(cls, value):
        if value is not None:
            return _tz(value)
        return value


class MemberInvite(Body):
    members_version: str | None = None
    friendship_id: int | None = Field(default=None, gt=0)
    username: str = Field(min_length=2, max_length=40)
    role: str = Field(default="editor", pattern="^(editor|viewer)$")

    @field_validator("username")
    @classmethod
    def clean_user(cls, value: str) -> str:
        clean = value.strip().lstrip("@").strip().lower()
        if len(clean) < 2:
            raise ValueError("username too short")
        return clean


class TaskCreate(ReceiptedCreate):
    project_id: int
    title: str = Field(min_length=1, max_length=120)
    priority: str = Field(default="P2", pattern="^P[012]$")
    milestone_id: int | None = None


class TaskPatch(Body):
    expected_project_id: int | None = Field(default=None, strict=True, gt=0)
    title: str | None = Field(default=None, min_length=1, max_length=120)
    status: str | None = Field(default=None, pattern="^(backlog|in_progress|review|done)$")
    priority: str | None = Field(default=None, pattern="^P[012]$")
    appetite_blocks: int | None = Field(default=None, ge=1, le=20)
    project_id: int | None = None
    milestone_id: int | None = None
    due_date: str | None = Field(default=None, pattern=r"^(\d{4}-\d{2}-\d{2})?$")
    notes_md: Annotated[str, StringConstraints(strip_whitespace=False, max_length=16000)] | None = None
    estimate_min: int | None = Field(default=None, ge=1, le=1440)

    @field_validator("due_date")
    @classmethod
    def check_date(cls, value):
        return _optional_day(value)


class MilestoneCreate(Body):
    title: str = Field(min_length=1, max_length=100)
    description: str = Field(default="", max_length=1000)
    target_date: str = Field(default="", pattern=r"^(\d{4}-\d{2}-\d{2})?$")

    _check_date = field_validator("target_date")(_optional_day)


class MilestonePatch(Body):
    title: str | None = Field(default=None, min_length=1, max_length=100)
    description: str | None = Field(default=None, max_length=1000)
    target_date: str | None = Field(default=None, pattern=r"^(\d{4}-\d{2}-\d{2})?$")
    sort_order: int | None = Field(default=None, ge=0, le=1000)

    _check_date = field_validator("target_date")(_optional_day)


class ProjectUpdateCreate(Body):
    health: str = Field(default="on_track", pattern="^(on_track|at_risk|off_track)$")
    body: str = Field(min_length=1, max_length=2000)


class ProjectSharePatch(Body):
    expected_version: str | None = Field(default=None, min_length=64, max_length=64)
    enabled: bool | None = None
    passcode: str | None = Field(default=None, max_length=64)
    clear_passcode: bool | None = None
    show_backlog: bool | None = None
    show_comments: bool | None = None
    show_metrics: bool | None = None
    regenerate_token: bool | None = None


class TrashSettingsPatch(Body):
    retention_days: int

    @field_validator("retention_days")
    @classmethod
    def check_days(cls, value):
        if value not in trash.VALID_RETENTION_DAYS:
            raise ValueError("retention_days must be 7, 14, 30, or 90")
        return value


class TaskDetailCreate(ReceiptedCreate):
    expected_project_id: int | None = Field(default=None, strict=True, gt=0)


class SubtaskCreate(TaskDetailCreate):
    title: str = Field(min_length=1, max_length=120)


class SubtaskPatch(Body):
    title: str | None = Field(default=None, min_length=1, max_length=120)
    done: bool | None = None
    sort_order: int | None = Field(default=None, ge=0, le=1_000_000)


class TaskCommentCreate(TaskDetailCreate):
    body: str = Field(min_length=1, max_length=4000)
    author_type: str = Field(default="user", pattern="^(user|agent)$")
    author_name: str = Field(default="", max_length=80)


class FocusTimerChange(Body):
    action: Literal["start", "pause", "resume", "finish", "discard"]
    revision: int = Field(ge=0, le=2**53 - 1)
    id: str | None = Field(default=None, max_length=36)
    title: str = Field(default="", max_length=120)
    planned_min: int | None = Field(default=None, ge=1, le=1440)
    block_id: int | None = Field(default=None, ge=1, le=2**63 - 1)
    task_id: int | None = Field(default=None, ge=1, le=2**63 - 1)


class FocusSessionCreate(Body):
    title: str = Field(min_length=1, max_length=120)
    planned_min: int = Field(default=25, ge=1, le=1440)
    actual_min: int = Field(default=25, ge=0, le=1440)
    status: str = Field(default="completed", pattern="^(completed|cancelled)$")
    block_id: int | None = Field(default=None, ge=1, le=2**63 - 1)
    task_id: int | None = Field(default=None, ge=1, le=2**63 - 1)
    started_at: datetime | None = None
    ended_at: datetime | None = None


def _check_booking_badge(value):
    if travel.is_flight_estimate(value):
        raise ValueError("Estimated flight windows are not bookings")
    return value


class TransitBookingFields(Body):
    origin_tz: str = ""
    dest_tz: str = ""
    day_offset: int = Field(default=0, ge=-1, le=3)

    @field_validator("origin_tz", "dest_tz")
    @classmethod
    def check_opt_tz(cls, value):
        if value and not timezones.valid_tz(value):
            raise ValueError("unknown timezone")
        return value


class TripItemCreate(TransitBookingFields, ReceiptedCreate):
    members_version: str | None = None
    address: str = Field(default="", max_length=400)
    date: str = Field(default="", pattern=r"^(\d{4}-\d{2}-\d{2})?$")
    _check_date = field_validator("date")(_optional_day)

    day_index: int = Field(default=1, ge=0, le=60)
    end_day: int = Field(default=0, ge=0, le=60)
    kind: str = Field(default="activity", pattern="^(transit|stay|activity|checklist)$")
    title: str = Field(min_length=1, max_length=120)
    badge: str = Field(default="", max_length=24)
    meta: str = Field(default="", max_length=160)
    start_time: str = Field(default="", pattern=r"^(([01]\d|2[0-3]):[0-5]\d)?$")
    end_time: str = Field(default="", pattern=r"^(([01]\d|2[0-3]):[0-5]\d)?$")
    travelers: list[str] | None = Field(default=None, max_length=16)
    packing_scope: Literal["shared", "personal"] = "shared"
    assignee: str = Field(default="", max_length=60)

    _reject_estimate = field_validator("badge")(_check_booking_badge)


class TripItemPatch(Body):
    members_version: str | None = None
    base_version: str | None = Field(default=None, pattern="^[a-f0-9]{64}$")
    address: str | None = Field(default=None, max_length=400)
    date: str | None = Field(default=None, pattern=r"^(\d{4}-\d{2}-\d{2})?$")
    _check_date = field_validator("date")(_optional_day)

    checked: bool | None = None
    day_index: int | None = Field(default=None, ge=0, le=60)
    end_day: int | None = Field(default=None, ge=0, le=60)
    badge: str | None = Field(default=None, max_length=24)
    title: str | None = Field(default=None, min_length=1, max_length=120)
    meta: str | None = Field(default=None, max_length=160)
    start_time: str | None = Field(default=None, pattern=r"^(([01]\d|2[0-3]):[0-5]\d)?$")
    end_time: str | None = Field(default=None, pattern=r"^(([01]\d|2[0-3]):[0-5]\d)?$")
    origin_tz: str | None = None
    dest_tz: str | None = None
    day_offset: int | None = Field(default=None, ge=-1, le=3)
    travelers: list[str] | None = Field(default=None, max_length=16)
    packing_scope: Literal["shared", "personal"] | None = None
    assignee: str | None = Field(default=None, max_length=60)

    @field_validator("origin_tz", "dest_tz")
    @classmethod
    def check_opt_tz(cls, value):
        if value and not timezones.valid_tz(value):
            raise ValueError("unknown timezone")
        return value

    _reject_estimate = field_validator("badge")(_check_booking_badge)


class TripCompanionCreateReq(Body):
    members_version: str | None = None
    save_contact_handle: str = Field(default="", max_length=48)
    require_new: bool = False
    display_name: str = Field(min_length=1, max_length=48)
    handle: str = Field(default="", max_length=48)


_BOOKING_FILE_DATA_URL_RE = re.compile(
    r"^data:(?:image/(?:png|jpeg|jpg|webp)|application/pdf);base64,[A-Za-z0-9+/=]+$",
    re.ASCII,
)


BookingStageId = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{32}$")]


class BookingStageFile(Body):
    filename: str = Field(min_length=1, max_length=160)
    mime_type: str = Field(default="", max_length=80)
    visibility: Literal["shared", "private"] = "private"


class BookingParseReq(Body):
    stage_id: BookingStageId | None = None
    vault_doc_id: str = Field(default="", max_length=64)
    visibility: Literal["shared", "private"] | None = None
    text: str = Field(default="", max_length=12000)
    filename: str = Field(default="", max_length=160)
    image_data_url: str = Field(default="", max_length=22_000_000)
    save_to_vault: bool = True

    @field_validator("image_data_url")
    @classmethod
    def check_image_data_url(cls, value: str) -> str:
        if not value:
            return ""
        compact = re.sub(r"\s+", "", value)
        if not _BOOKING_FILE_DATA_URL_RE.match(compact):
            raise ValueError("file must be a PDF, PNG, JPEG, or WebP base64 data URL")
        if compact.startswith("data:image/jpg;base64,"):
            compact = "data:image/jpeg;base64," + compact[len("data:image/jpg;base64,"):]
        return compact


class BookingCommitReq(TransitBookingFields):
    address: str = Field(default="", max_length=400)
    date: str = Field(default="", pattern=r"^(\d{4}-\d{2}-\d{2})?$")
    _check_date = field_validator("date")(_optional_day)

    kind: str = Field(pattern="^(transit|stay|activity)$")
    day_index: int = Field(default=1, ge=1, le=60)
    end_day: int = Field(default=0, ge=0, le=60)
    badge: str = Field(default="", max_length=24)
    title_zh: str = Field(min_length=1, max_length=120)
    title_en: str = Field(default="", max_length=120)
    start_time: str = Field(default="", pattern=r"^(([01]\d|2[0-3]):[0-5]\d)?$")
    end_time: str = Field(default="", pattern=r"^(([01]\d|2[0-3]):[0-5]\d)?$")
    meta_zh: str = Field(default="", max_length=160)
    meta_en: str = Field(default="", max_length=160)
    vault_doc_id: str = Field(default="", max_length=64)
    travelers: list[str] | None = Field(default=None, max_length=16)

    _reject_estimate = field_validator("badge")(_check_booking_badge)


class BookingCommitBatchReq(Body):
    # The parser merges up to 12 model drafts and 12 distinct PDF flights.
    items: list[BookingCommitReq] = Field(max_length=24)
    stage_id: BookingStageId | None = None
    audience_version: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")
    request_id: str | None = Field(default=None, pattern=r"^[A-Za-z0-9_-]{16,64}$")


class TripDocMetadata(Body):
    members_version: str | None = None
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=False)
    filename: str = Field(min_length=1, max_length=160)
    mime_type: str = Field(default="", max_length=80)
    title: str = Field(default="", max_length=120)
    doc_kind: str = Field(default="", max_length=24)
    trip_item_id: int | None = None
    trip_item_ids: list[int] | None = Field(default=None, max_length=128)
    auto_parse: bool = True
    auto_commit: bool = False
    guest_name: str = Field(default="", max_length=60)
    travelers: list[str] | None = Field(default=None, max_length=16)
    visibility: Literal["shared"] = "shared"


class TripFileContents(Body):
    data_url: str = Field(min_length=16, max_length=22_000_000)


CoopRequestId = Annotated[str, StringConstraints(strip_whitespace=False, pattern=r"^[A-Za-z0-9_-]{16,64}$")]


class TripDocUploadReq(TripFileContents, TripDocMetadata):
    request_id: CoopRequestId | None = None


class TripVaultMetadata(TripDocMetadata):
    def receipt_metadata(self):
        # Keep digests of earlier uploads stable when a revision is absent.
        omitted = {k for k in ("members_version", "vault_scope") if getattr(self, k) is None}
        return self.model_dump_json(exclude=omitted)

    visibility: Literal["shared", "private"] | None = None
    transit_traveler: str | None = Field(default=None, max_length=32)
    vault_scope: str | None = None


class TripVaultUploadReq(TripFileContents, TripVaultMetadata):
    pass


class TripDocPatchReq(Body):
    vault_scope: str | None = None
    members_version: str | None = None
    title: str | None = Field(default=None, min_length=1, max_length=120)
    doc_kind: str | None = Field(default=None, pattern="^(flight|train|hotel|ticket|visa|insurance|receipt|other)$")
    trip_item_id: int | None = None
    trip_item_ids: list[int] | None = Field(default=None, max_length=128)
    visibility: Literal["shared", "private"] | None = None


class TripMergeReq(Body):
    source_trip_id: int = Field(ge=1)
    stays_shared: bool = True
    delete_source: bool = True


class TripTodoCreateReq(ReceiptedCreate):
    title: str = Field(min_length=1, max_length=160)
    stage: str = Field(default="pre_trip", pattern="^(pre_trip|booking|on_trip|return)$")
    assignee: str = Field(default="", max_length=60)
    due_date: str = Field(default="", pattern=r"^(\d{4}-\d{2}-\d{2})?$")
    note: str = Field(default="", max_length=400)
    guest_name: str = Field(default="", max_length=60)

    _check_due = field_validator("due_date")(_optional_day)


class GuestCoopTodoCreateReq(TripTodoCreateReq):
    request_id: CoopRequestId | None = None


class TripTodoPatchReq(Body):
    base_version: str | None = Field(default=None, pattern="^[a-f0-9]{64}$")
    title: str | None = Field(default=None, min_length=1, max_length=160)
    stage: str | None = Field(default=None, pattern="^(pre_trip|booking|on_trip|return)$")
    assignee: str | None = Field(default=None, max_length=60)
    due_date: str | None = Field(default=None, pattern=r"^(\d{4}-\d{2}-\d{2})?$")
    done: bool | None = None
    note: str | None = Field(default=None, max_length=400)


class TripMemoPutReq(Body):
    base_version: str | None = Field(default=None, pattern="^[a-f0-9]{64}$")
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=False)
    body_md: str = Field(default="", max_length=16_000)
    guest_name: str = Field(default="", max_length=60)


class TripCoopPatchReq(Body):
    enabled: bool | None = None
    allow_write: bool | None = None
    include_vault: bool | None = None
    include_memo: bool | None = None
    passcode: str | None = Field(default=None, max_length=64)
    clear_passcode: bool = False
    rotate_token: bool = False


class GDriveConfigPutReq(Body):
    auth_mode: str = Field(default="oauth_refresh", pattern="^(oauth_refresh|access_token)$")
    folder_input: str = Field(default="", max_length=300)
    folder_name: str = Field(default="", max_length=80)
    auto_sync: bool = False
    client_id: str = Field(default="", max_length=240)
    client_secret: str = Field(default="", max_length=240)
    refresh_token: str = Field(default="", max_length=600)
    access_token: str = Field(default="", max_length=1200)


class GuestCoopItemCreateReq(TransitBookingFields):
    members_version: str | None = None
    request_id: CoopRequestId | None = None
    date: str = Field(default="", pattern=r"^(\d{4}-\d{2}-\d{2})?$")
    _check_date = field_validator("date")(_optional_day)

    kind: str = Field(default="activity", pattern="^(transit|stay|activity)$")
    day_index: int = Field(default=1, ge=1, le=60)
    end_day: int = Field(default=0, ge=0, le=60)
    badge: str = Field(default="", max_length=24)
    title: str = Field(min_length=1, max_length=120)
    start_time: str = Field(default="", pattern=r"^(([01]\d|2[0-3]):[0-5]\d)?$")
    end_time: str = Field(default="", pattern=r"^(([01]\d|2[0-3]):[0-5]\d)?$")
    meta: str = Field(default="", max_length=160)
    guest_name: str = Field(default="Companion", max_length=60)
    vault_doc_id: str = Field(default="", max_length=64)
    travelers: list[str] | None = Field(default=None, max_length=16)


class ChatArchiveToTripReq(Body):
    vault_scope: str | None = None
    members_version: str | None = None
    message_id: int | None = Field(default=None, gt=0)
    trip_item_id: int | None = None
    trip_item_ids: list[int] | None = Field(default=None, max_length=128)
    project_id: int | None = None
    visibility: Literal["shared", "private"] | None = None


class FlightSearchReq(Body):
    origin: str = Field(min_length=1, max_length=40)
    destination: str = Field(min_length=1, max_length=40)
    date: str = Field(default="", pattern=r"^(\d{4}-\d{2}-\d{2})?$")


class Decision(Body):
    action: str = Field(pattern="^(approve|snooze|dismiss)$")


class TriageSlot(Body):
    date: str = Field(pattern=DATE_RE)
    start: str = Field(pattern=TIME_RE)
    end: str = Field(pattern=TIME_RE)
    timezone: str = Field(min_length=1, max_length=64)

    @field_validator("date")
    @classmethod
    def check_date(cls, value):
        if not triage_schedule.valid_day(value):
            raise ValueError("invalid schedule date")
        return value


class TriageDecision(Decision):
    request_change: bool = False
    meeting_reply: str | None = Field(default=None, pattern=r"^[0-9a-f]{32}$")
    slot: TriageSlot | None = None
    slot_version: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")
    summary_only: bool = False
    wake_at: int | None = Field(default=None, gt=0, le=253402214399)
    wake_on_focus: bool = False
    new_due: str | None = Field(default=None, pattern=r"^\d{4}-\d\d-\d\d$")
    snooze_minutes: int = Field(default=60, ge=1, le=10080)


class BlockCreate(ReceiptedCreate):
    title: str = Field(min_length=1, max_length=120)
    start: str = Field(pattern=TIME_RE)
    end: str = Field(pattern=TIME_RE)
    date: str = Field(default="", pattern=r"^(\d{4}-\d{2}-\d{2})?$")
    task_id: int | None = None

    _check_date = field_validator("date")(_optional_day)


class BlockPatch(Body):
    # Quick shifts carry the time that the user saw. Manual calendar edits can
    # still correct historical entries and deliberately overlap an appointment.
    previous_slot: TriageSlot | None = None
    reflow_version: str | None = Field(default=None, min_length=64, max_length=64)
    start: str | None = Field(default=None, pattern=TIME_RE)
    end: str | None = Field(default=None, pattern=TIME_RE)
    date: str | None = Field(default=None, pattern=DATE_RE)

    _check_date = field_validator("date")(_optional_day)


class TimeboxReq(ReceiptedCreate):
    task_id: int
    date: str = Field(default="", pattern=r"^(\d{4}-\d{2}-\d{2})?$")
    start: str = Field(default="", pattern=r"^(([01]\d|2[0-3]):[0-5]\d)?$")
    end: str = Field(default="", pattern=r"^(([01]\d|2[0-3]):[0-5]\d)?$")
    duration_min: int = Field(default=60, ge=15, le=240)

    _check_date = field_validator("date")(_optional_day)


class IcsSyncReq(Body):
    label: str = Field(default="External Calendar", min_length=1, max_length=60)
    url: str = Field(default="", max_length=500)
    raw_ics: str = Field(default="", max_length=200_000)


class BookingLinkCreate(ReceiptedCreate):
    title_zh: str = Field(default="跨时区对齐会", min_length=1, max_length=80)
    title_en: str = Field(default="Cross-timezone sync", min_length=1, max_length=80)
    duration_min: int = Field(default=45, ge=15, le=120)
    peer_tz: str = Field(default="Europe/London")
    target_date: str = Field(default="", pattern=r"^(\d{4}-\d{2}-\d{2})?$")

    @field_validator("peer_tz")
    @classmethod
    def check_peer_tz(cls, value):
        return _tz(value)

    @field_validator("target_date")
    @classmethod
    def check_date_range(cls, value):
        if value and date.fromisoformat(value) in (date.min, date.max):
            raise ValueError("target date is outside the supported timezone conversion range")
        return value


class GuestBookReq(Body):
    guest_name: str = Field(min_length=1, max_length=40)
    slot_start: str = Field(pattern=TIME_RE)
    guest_tz: str = Field(default="Europe/London")
    note: str = Field(default="", max_length=160)

    @field_validator("guest_tz")
    @classmethod
    def check_guest_tz(cls, value):
        return _tz(value)


class DelegationRevision(Body):
    base_version: str | None = Field(default=None, pattern=r"^(?:new|[0-9a-f]{64})$")


class DelegationSettingsPatch(DelegationRevision):
    link_enabled: bool | None = None
    allow_view_schedule: bool | None = None
    schedule_detail_tier: Literal["free_busy", "full"] | None = None
    include_trips: bool | None = None
    allow_propose: bool | None = None
    passcode: str | None = Field(default=None, max_length=64)
    clear_passcode: bool = False


class DelegationGrantPut(DelegationRevision):
    allow_view_schedule: bool = True
    schedule_detail_tier: Literal["free_busy", "full"] = "free_busy"
    include_trips: bool = False
    allow_propose: bool = True


class DelegationProposalReq(Body):
    require_free: bool = False
    grant_version: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    request_id: CoopRequestId | None = None
    kind: Literal["task", "schedule"] = "schedule"
    title: str = Field(min_length=1, max_length=120)
    proposer_name: str = Field(default="", max_length=40)
    note: str = Field(default="", max_length=240)
    date: str = Field(default="", pattern=r"^(\d{4}-\d{2}-\d{2})?$")
    start: str = Field(default="", pattern=r"^(([01]\d|2[0-3]):[0-5]\d)?$")
    end: str = Field(default="", pattern=r"^(([01]\d|2[0-3]):[0-5]\d)?$")
    proposer_tz: str = Field(default="")
    priority: Literal["P0", "P1", "P2"] = "P1"
    due_date: str = Field(default="", pattern=r"^(\d{4}-\d{2}-\d{2})?$")
    estimate_min: int = Field(default=30, ge=15, le=480)

    @field_validator("date", "due_date")
    @classmethod
    def check_dates(cls, value):
        return _optional_day(value)

    @field_validator("proposer_tz")
    @classmethod
    def check_proposer_tz(cls, value):
        if value:
            return _tz(value)
        return value


class TripExpenseCreate(ReceiptedCreate):
    payer: str = Field(min_length=1, max_length=32)
    amount: float = Field(gt=0, le=10_000_000)
    currency: str = Field(default="JPY", pattern="^(CNY|JPY|USD|EUR|GBP|HKD|SGD)$")
    category: str = Field(default="dining", pattern="^(stay|transit|dining|tickets|shopping|other)$")
    title: str = Field(min_length=1, max_length=100)
    beneficiaries: list[str] = Field(default_factory=list, max_length=16)

    _check_amount = field_validator("amount")(ledger.checked_amount)


class ReceiptParseReq(Body):
    text: str = Field(default="", max_length=6000)
    image_data_url: str = Field(default="", max_length=2_800_000)


class VaultCreate(ReceiptedCreate):
    kind: str = Field(default="document", pattern="^(document|subscription|routine)$")
    title: str = Field(min_length=1, max_length=100)
    expiry_date: str = Field(pattern=DATE_RE)
    cadence_days: int = Field(default=0, ge=0, le=3650)
    note: str = Field(default="", max_length=160)
    amount: float = Field(default=0.0, ge=0.0, le=10_000_000)
    currency: str = Field(default="CNY", pattern="^(CNY|JPY|USD|EUR|GBP|HKD|SGD)$")
    billing_cycle: str = Field(default="once", pattern="^(once|monthly|quarterly|yearly)$")

    _check_date = field_validator("expiry_date")(_optional_day)


class VaultRenewal(Body):
    # Match both values the person saw. Retrying an old click cannot renew twice.
    expiry_date: str = Field(pattern=DATE_RE)
    billing_cycle: Literal["monthly", "quarterly", "yearly"]

    _check_date = field_validator("expiry_date")(_optional_day)

    def next_expiry(self, base: date) -> date:
        from calendar import monthrange

        months = {"monthly": 1, "quarterly": 3, "yearly": 12}[self.billing_cycle]
        years, month = divmod(base.month - 1 + months, 12)
        year, month = base.year + years, month + 1
        last = monthrange(year, month)[1]
        return date(year, month, min(base.day, last))


class VaultPatch(Body):
    title: str | None = Field(default=None, min_length=1, max_length=100)
    kind: str | None = Field(default=None, pattern="^(document|subscription|routine)$")
    expiry_date: str | None = Field(default=None, pattern=DATE_RE)
    note: str | None = Field(default=None, max_length=160)
    renew_days: int | None = Field(default=None, ge=1, le=3650)
    renew: VaultRenewal | None = None
    cadence_days: int | None = Field(default=None, ge=0, le=3650)
    amount: float | None = Field(default=None, ge=0.0, le=10_000_000)
    currency: str | None = Field(default=None, pattern="^(CNY|JPY|USD|EUR|GBP|HKD|SGD)$")
    billing_cycle: str | None = Field(default=None, pattern="^(once|monthly|quarterly|yearly)$")

    _check_date = field_validator("expiry_date")(_optional_day)


class VaultParseReq(Body):
    text: str = Field(default="", max_length=6000)
    image_data_url: str = Field(default="", max_length=2_800_000)


class WeeklyReportReq(Body):
    days: int = Field(default=7, ge=1, le=30)
    project_id: int | None = None
    unassigned_only: bool = False


class RitualReview(Body):
    expected_date: str | None = Field(default=None, pattern=DATE_RE)
    expected_version: str | None = Field(default=None, max_length=64)
    request_id: CoopRequestId | None = None

    _valid_day = field_validator("expected_date")(_optional_day)


class KickoffReq(RitualReview):
    task_ids: list[int] = Field(default_factory=list, max_length=5)
    capacity_hours: float = Field(default=5.0, ge=1.0, le=12.0)


class ShutdownReq(RitualReview):
    roll_unfinished: bool = True
    enable_dnd: bool | None = None
    note: str = Field(default="", max_length=4000)
    expected_note_version: str | None = Field(default=None, max_length=64)


class HabitPatch(Body):
    title: str | None = Field(default=None, min_length=1, max_length=120)
    cadence: Literal["daily", "weekdays"] | None = None
    target_per_week: int | None = Field(default=None, ge=1, le=7)
    active: bool | None = None


class HabitCreate(HabitPatch, ReceiptedCreate):
    title: str = Field(min_length=1, max_length=120)


class HabitToggle(Body):
    done: bool | None = Field(default=None, strict=True)
    log_date: str = Field(pattern=DATE_RE)

    _valid_day = field_validator("log_date")(_optional_day)


class JournalPatch(Body):
    entry_date: str | None = Field(default=None, pattern=DATE_RE)
    mood: Literal["energized", "calm", "focused", "tired", "stressed"] | None = None
    title: str | None = Field(default=None, max_length=120)
    body: str | None = Field(default=None, min_length=1, max_length=4000)

    _valid_day = field_validator("entry_date")(_optional_day)


class JournalCreate(JournalPatch, ReceiptedCreate):
    body: str = Field(min_length=1, max_length=4000)


class PrismBridgeReq(Body):
    kind: str = Field(default="macro_event", max_length=40)
    symbol: str = Field(default="", max_length=24)
    title_zh: str = Field(min_length=1, max_length=120)
    title_en: str = Field(default="", max_length=120)
    summary_zh: str = Field(default="", max_length=240)
    summary_en: str = Field(default="", max_length=240)
    event_time: str = Field(default="", pattern=r"^(([01]\d|2[0-3]):[0-5]\d)?$")


class AgentPatch(Body):
    autonomy_gear: str | None = Field(default=None, pattern="^(shadow|copilot|autopilot)$")
    animal_id: str | None = None
    avatar_style: str | None = Field(default=None, pattern="^cel$")
    primary_model: str | None = Field(default=None, max_length=80)
    fallback_model: str | None = Field(default=None, max_length=80)
    monthly_budget_cny: float | None = Field(default=None, ge=0.0, le=100_000.0)

    @field_validator("animal_id")
    @classmethod
    def _animal(cls, value):
        if value is not None and value not in mascots.ANIMALS:
            raise ValueError("unknown animal")
        return value


class MemoryScope(Body):
    scope: Literal["global", "once", "project", "trip"] = "global"
    project_id: int | None = Field(default=None, gt=0)
    expires_at: int | None = Field(default=None, ge=1, le=253402214399)
    exception: bool = False


class MemoryCreate(MemoryScope):
    agent_key: str = Field(default="orbit", min_length=1, max_length=40)
    category: str = Field(default="preference", pattern=MEMORY_CATEGORY_RE)
    content: str = Field(min_length=1, max_length=2000)
    importance: int = Field(default=3, ge=1, le=5)


class MemoryPatch(MemoryScope):
    agent_key: str | None = Field(default=None, min_length=1, max_length=40)
    category: str | None = Field(default=None, pattern=MEMORY_CATEGORY_RE)
    content: str | None = Field(default=None, min_length=1, max_length=2000)
    importance: int | None = Field(default=None, ge=1, le=5)
    active: bool | None = None


class DutyRequest(Body):
    agent_key: str | None = Field(default=None, min_length=1, max_length=40)


class NotificationPolicy(Body):
    summary_only: bool | None = None
    urgent: Literal["all", "travel", "none"] | None = None


class ChannelPatch(Body):
    enabled: bool | None = None
    respect_focus_dnd: bool | None = None
    webhook_url: str | None = Field(default=None, max_length=400)


class ChatPageContext(Body):
    tab: str | None = Field(default=None, max_length=40, pattern=r"^[a-zA-Z0-9_-]+$")
    scope: str | None = Field(default=None, max_length=48, pattern=r"^[a-zA-Z0-9_-]+$")
    project_id: int | None = Field(default=None, gt=0)
    ledger_id: int | None = Field(default=None, gt=0)
    task_id: int | None = Field(default=None, gt=0)
    milestone_id: int | None = Field(default=None, gt=0)
    traveler: str | None = Field(default=None, min_length=1, max_length=64)
    date: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    document_id: str | None = Field(default=None, pattern=r"^[0-9a-f]{32}$")


class ChatExpenseRef(Body):
    id: int = Field(gt=0, strict=True)
    version: int = Field(gt=0, strict=True)


class ChatSend(Body):
    single_agent: bool = False
    voice_turn: bool = Field(default=False, strict=True)
    reply_to_id: int | None = Field(default=None, ge=1)
    temporary: bool = False
    request_id: str | None = Field(default=None, pattern=r"^[0-9a-f]{32}$")
    expense_ref: ChatExpenseRef | None = None
    page_context: ChatPageContext | None = None
    message: str = Field(default="", max_length=2000)
    mode: str = Field(default="router", pattern="^(router|direct|roundtable)$")
    cabin: str = Field(default="triage", pattern="^(triage|schedule|work|trips|ledger|life|connections|agents)$")
    project_id: int | None = None
    target: str = Field(default="scout", pattern=f"^({'|'.join(sorted(agent_brain.AGENT_KEYS))})$")
    attachment_ids: list[str] = Field(default_factory=list, max_length=agent_brain.MAX_ATTACHMENTS_PER_MESSAGE)
    attachment_visibility: dict[str, Literal["shared", "private"]] = Field(
        default_factory=dict, max_length=agent_brain.MAX_ATTACHMENTS_PER_MESSAGE)
    web_search: bool | None = None

    def check_voice_turn(self):
        if self.voice_turn and (
            not self.single_agent or self.mode != "router" or self.temporary or not self.request_id
            or self.attachment_ids or self.attachment_visibility or self.expense_ref is not None
        ):
            raise HTTPException(422, "Voice turns require a single assistant, a request id and spoken text only.")


class AttachmentMetadata(Body):
    visibility: Literal["shared", "private"] | None = None
    model_config = ConfigDict(str_strip_whitespace=False)

    filename: str = Field(max_length=255)
    mime_type: str = Field(max_length=40)


class AttachmentUpload(AttachmentMetadata):
    data_base64: str


def _deny_temporary_upload(request: Request):
    if request.headers.get("X-Orbit-Temporary") == "1":
        raise HTTPException(403, "File upload is disabled in temporary mode.")


def _file_upload_metadata(request, metadata_model):
    _deny_temporary_upload(request)
    try:
        request_id = UUID(request.headers.get("X-Orbit-Upload-Id", "")).hex
        metadata = metadata_model.model_validate_json(
            urllib.parse.unquote(request.headers.get("X-Orbit-Upload-Meta", ""))
        )
    except (ValueError, ValidationError) as exc:
        raise HTTPException(422, "invalid file metadata or upload ID") from exc
    return metadata, request_id


async def _read_file_upload(request, metadata_model, size_limit):
    metadata, request_id = _file_upload_metadata(request, metadata_model)
    return metadata, await resumable_upload.read_binary(request, size_limit), request_id


# ---------- auth plumbing ----------
def _session(request: Request, db):
    raw = request.cookies.get(config.SESSION_COOKIE)
    if not raw:
        raise HTTPException(401, "not authenticated")
    row = db.execute(
        "SELECT s.*, u.username FROM sessions s JOIN users u ON u.id=s.user_id WHERE s.token_hash=? AND s.expires_at>? AND u.is_active=1",
        (token_hash(raw), int(time.time())),
    ).fetchone()
    if not row:
        raise HTTPException(401, "session expired")
    # A tab with an old session must not read a different account's data after
    # the browser replaced the shared cookie. Plain navigations have no header.
    presented = request.headers.get(config.CSRF_HEADER)
    if request.method in ("GET", "HEAD") and presented and presented != row["csrf_token"]:
        raise HTTPException(409, "session changed")
    if request.method not in ("GET", "HEAD", "OPTIONS") and presented != row["csrf_token"]:
        raise HTTPException(403, "csrf check failed")
    return row


def auth(request: Request) -> dict:
    with get_db() as db:
        row = _session(request, db)
        user = db.execute("SELECT * FROM users WHERE id=?", (row["user_id"],)).fetchone()
        return {"user": dict(user), "csrf": row["csrf_token"]}


def _start_session(db, response: Response, user_id: int) -> str:
    token, csrf = new_token(), new_token()
    now = int(time.time())
    db.execute("INSERT INTO sessions VALUES(?,?,?,?,?)", (token_hash(token), user_id, csrf, now + config.SESSION_TTL, now))
    response.set_cookie(config.SESSION_COOKIE, token, max_age=config.SESSION_TTL, httponly=True, samesite="strict",
                        secure=config.cookie_secure(), path="/")
    return csrf


def _public_user(u) -> dict:
    keys = u.keys()
    skin = u["skin"] if "skin" in keys and u["skin"] in ("companion", "minimal") else "companion"
    minimal_tone = u["minimal_tone"] if "minimal_tone" in keys and u["minimal_tone"] in ("graphite", "stone") else "graphite"
    ret_days = int(u["trash_retention_days"]) if "trash_retention_days" in keys and u["trash_retention_days"] in trash.VALID_RETENTION_DAYS else 30
    return {"id": u["id"], "username": u["username"], "display_name": u["display_name"], "locale": u["locale"],
            "theme": u["theme"], "skin": skin, "minimal_tone": minimal_tone, "trash_retention_days": ret_days,
            "focus_dnd": bool(u["focus_dnd"]), "daily_capacity_hours": u["daily_capacity_hours"],
            "home_timezone": u["home_timezone"], "secondary_timezone": u["secondary_timezone"],
            "trip_document_visibility": u["trip_document_visibility"],
            "quiet_hours": u["quiet_hours"], "ics_path": f"/api/calendar/{u['ics_token']}.ics"}


def _today(user) -> str:
    return timezones.today_in(user["home_timezone"])


def _role(db, project_id: int, user_id: int):
    row = db.execute("SELECT role FROM project_members WHERE project_id=? AND user_id=?", (project_id, user_id)).fetchone()
    return row["role"] if row else None


def _need_role(db, project_id: int, user_id: int, write: bool) -> str:
    role = _role(db, project_id, user_id)
    if role is None:
        raise HTTPException(404, "project not found")  # do not reveal other users' projects
    if write and role not in ROLES_WRITE:
        raise HTTPException(403, "read-only member")
    return role


def _validate_ics_url(url: str) -> str:
    parsed = urllib.parse.urlparse(url.strip())
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise HTTPException(422, "invalid url")
    host = parsed.hostname.strip().lower()
    if host in ("localhost", "localhost.localdomain") or host.endswith(".local"):
        raise HTTPException(422, "private or loopback ICS host is not allowed")
    try:
        infos = socket.getaddrinfo(host, parsed.port or (443 if parsed.scheme == "https" else 80), type=socket.SOCK_STREAM)
    except OSError as exc:
        raise HTTPException(502, f"could not resolve ICS host: {exc}") from exc
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast:
            raise HTTPException(422, "private or loopback ICS host is not allowed")
    return url.strip()


def _sync_ics_subscription(db, uid: int, home_tz: str, label: str, url: str, raw: str, *, sub_id: int | None = None) -> dict:
    try:
        events = schedule.parse_ics_events(raw, home_tz)
    except (ValueError, OverflowError) as exc:
        raise HTTPException(422, "invalid_or_oversized_calendar") from exc
    by_event = {}
    for ev in events:
        by_event.setdefault(ev["event_index"], []).append(ev)

    if not db.in_transaction:
        db.execute("BEGIN IMMEDIATE")
    now_ts = int(time.time())
    if sub_id is not None:
        if not db.execute(
            "SELECT 1 FROM ics_subscriptions WHERE user_id=? AND id=? AND url=?", (uid, sub_id, url),
        ).fetchone():
            raise HTTPException(404, "subscription not found")
    else:
        # A pasted calendar has no URL. Its label identifies subsequent imports from the same source.
        # Prefer a populated subscription to the empty rows older repeated pastes could leave behind.
        prior = db.execute(
            "SELECT s.id FROM ics_subscriptions s WHERE s.user_id=? AND s.url=? AND (s.url!='' OR s.label=?) "
            "ORDER BY EXISTS (SELECT 1 FROM schedule_blocks b WHERE b.subscription_id=s.id AND b.user_id=s.user_id) "
            "DESC, s.id DESC LIMIT 1", (uid, url, label),
        ).fetchone()
        if prior:
            sub_id = prior["id"]
        else:
            sub_id = db.execute(
                "INSERT INTO ics_subscriptions(user_id,label,url,last_synced_at,imported_count,created_at) "
                "VALUES(?,?,?,?,?,?)", (uid, label, url, now_ts, 0, now_ts),
            ).lastrowid

    imported = updated = removed = 0
    touched_days: set[str] = set()
    scope = "user_id=? AND subscription_id=? AND track='human' AND kind='external_cal'"
    for parts in by_event.values():
        first = parts[0]
        ev_uid = first["uid"]
        if not ev_uid:
            # UID-less pastes have no update/cancel identity. Only deduplicate an exact replay.
            signature = [(p["date"], p["start"], p["end"], p["title"]) for p in parts]
            ev_uid = "\nNO-UID:" + hashlib.sha256(json.dumps(signature).encode()).hexdigest()
        old = db.execute(
            f"SELECT * FROM schedule_blocks WHERE {scope} AND external_uid=? ORDER BY date,start_time,id",
            (uid, sub_id, ev_uid),
        ).fetchall()
        if first["cancelled"]:
            if old:
                db.execute(f"DELETE FROM schedule_blocks WHERE {scope} AND external_uid=?", (uid, sub_id, ev_uid))
                touched_days.update(row["date"] for row in old)
                removed += 1
            continue

        if not old and not first["uid"] and len(parts) == 1:
            old = db.execute(
                f"SELECT * FROM schedule_blocks WHERE {scope} AND external_uid='' AND date=? "
                "AND start_time=? AND end_time=? AND title_en=? LIMIT 1",
                (uid, sub_id, first["date"], first["start"], first["end"], first["title"]),
            ).fetchall()
        changed = len(parts) != len(old)
        for i, ev in enumerate(parts):
            row = old[i] if i < len(old) else None
            if row:
                if (row["date"], row["start_time"], row["end_time"], row["title_en"], row["source"]) == (
                    ev["date"], ev["start"], ev["end"], ev["title"], label,
                ):
                    continue
                touched_days.add(row["date"])
                db.execute(
                    "UPDATE schedule_blocks SET date=?,start_time=?,end_time=?,title_zh=?,title_en=?,source=? "
                    f"WHERE id=? AND {scope}",
                    (ev["date"], ev["start"], ev["end"], ev["title"], ev["title"], label, row["id"], uid, sub_id),
                )
                changed = True
            else:
                bid = seed.add_block(db, uid, ev["date"], ev["start"], ev["end"], ev["title"], ev["title"],
                                     "human", "external_cal", source=label)
                db.execute("UPDATE schedule_blocks SET external_uid=?, subscription_id=? WHERE id=?",
                           (ev_uid, sub_id, bid))
            touched_days.add(ev["date"])
        # A shortened or moved event must not leave the old continuation days busy.
        for row in old[len(parts):]:
            db.execute(f"DELETE FROM schedule_blocks WHERE id=? AND {scope}", (row["id"], uid, sub_id))
            touched_days.add(row["date"])
        if not old:
            imported += 1
        elif changed:
            updated += 1
    for day in touched_days:
        schedule.recompute_conflicts(db, uid, day)
    count = db.execute(
        "SELECT COUNT(DISTINCT NULLIF(external_uid,'')) + COUNT(CASE WHEN external_uid='' THEN 1 END) "
        f"FROM schedule_blocks WHERE {scope}", (uid, sub_id),
    ).fetchone()[0]
    db.execute(
        "UPDATE ics_subscriptions SET label=?, last_synced_at=?, imported_count=? WHERE id=? AND user_id=?",
        (label, now_ts, count, sub_id, uid),
    )
    return {"subscription_id": sub_id, "imported": imported, "updated": updated, "removed": removed,
            "parsed": len(by_event), "days": sorted(touched_days)}


# ---------- app ----------
def _trip_notification_pass() -> bool:
    with get_db() as db:
        users = db.execute(
            "SELECT id FROM users WHERE is_active=1 AND "
            "(EXISTS (SELECT 1 FROM notification_channels WHERE user_id=users.id AND enabled=1) "
            "OR EXISTS (SELECT 1 FROM push_subscriptions WHERE user_id=users.id))"
        ).fetchall()
        due = db.execute(
            "SELECT DISTINCT u.id, u.home_timezone FROM triage_items t JOIN users u ON t.user_id=u.id "
            "LEFT JOIN focus_timers f ON f.user_id=t.user_id "
            "WHERE u.is_active=1 AND ((t.status='snoozed' AND (t.wake_at<=unixepoch() OR "
            "t.focus_after <= (f.resumed_ms + f.planned_min*60000 - f.elapsed_ms)/1000 AND "
            "f.resumed_ms + f.planned_min*60000 - f.elapsed_ms <= unixepoch()*1000)) OR "
            "(t.status IN ('pending','snoozed') AND (t.kind IN ('trip_delivery','trip_change') OR "
            "(t.kind='notification_digest' AND json_valid(t.payload_json) AND json_type(t.payload_json,'$.trip_topics')='array'))))"
        ).fetchall()
        changed = followups.due(db)
        google_link.expire(db)
        changed = trip_watch.tick(db) or changed
        for account in db.execute("SELECT * FROM users WHERE is_active=1 AND id IN "
                                  "(SELECT user_id FROM notification_holds WHERE due_at<=unixepoch())").fetchall():
            changed = notify.flush_holds(db, dict(account)) or changed
        for account in due:
            if heartbeat.wake_due_items(db, account["id"]):
                heartbeat.expire_pending_duties(db, account["id"], _today(account))
                changed = True
    for user in users:
        try:
            changed = bool(trip_notifications.deliver_due(user["id"], datetime.now(UTC))) or changed
        except Exception:
            logger.exception("Could not check a user's scheduled trip reminders")
    return changed


def _heartbeat_pass() -> bool:
    changed = _trip_notification_pass()
    with get_db() as db:
        users = db.execute("SELECT * FROM users WHERE is_active=1").fetchall()
    now_ts = int(time.time())
    for user in users:
        uid = user["id"]
        try:
            with get_db() as db:
                heartbeat.run_user_duties(db, uid, user["locale"])
                duty_changed = db.total_changes > 0
            changed = duty_changed or changed
        except Exception:
            logger.exception("Could not complete a user's scheduled duty check")
        # Auto-refresh stale URL-backed ICS subscriptions (>6h)
        try:
            with get_db() as db:
                stale_subs = db.execute(
                    "SELECT * FROM ics_subscriptions WHERE user_id=? AND url!='' AND last_synced_at<? LIMIT 4",
                    (uid, now_ts - 6 * 3600),
                ).fetchall()
            for sub in stale_subs:
                try:
                    safe_url = _validate_ics_url(sub["url"])
                    with urllib.request.urlopen(safe_url, timeout=4.0) as resp:
                        raw = resp.read(250_000).decode("utf-8", errors="replace")
                    with get_db() as db:
                        res = _sync_ics_subscription(db, uid, user["home_timezone"], sub["label"], safe_url, raw, sub_id=sub["id"])
                    if res["imported"] or res["updated"] or res["removed"]:
                        changed = True
                except Exception:
                    logger.debug("Skipped background ICS refresh for sub %s", sub["id"])
        except Exception:
            logger.exception("Could not check ICS subscriptions in heartbeat")
        # Claim the local day durably before contacting a provider.
        try:
            local_now = datetime.now(ZoneInfo(user["home_timezone"]))
            if notify.scheduled_briefing(user, local_now):
                changed = True
        except Exception:
            logger.exception("Could not send scheduled morning briefing")
    try:
        with get_db() as db:
            changed = bool(agent_brain.prune_chat_attachments(db)) or changed
    except Exception:
        logger.exception("Could not prune expired chat attachments")
    return changed


async def _heartbeat_loop(interval: int, stopped: asyncio.Event, run_pass=_heartbeat_pass) -> None:
    while not stopped.is_set():
        try:
            await asyncio.wait_for(stopped.wait(), timeout=interval)
            break
        except TimeoutError:
            pass
        try:
            if await asyncio.to_thread(run_pass):
                bump()
        except Exception:
            logger.exception("Could not start the scheduled duty check")


async def _maintenance_loop(stopped: asyncio.Event, run_pass, interval: int) -> None:
    while not stopped.is_set():
        try:
            await asyncio.to_thread(run_pass)
        except Exception:
            logger.exception("Maintenance pass failed: %s", run_pass.__name__)
        try:
            await asyncio.wait_for(stopped.wait(), timeout=interval)
        except TimeoutError:
            pass


@asynccontextmanager
async def lifespan(_app):
    init_db()
    with get_db() as db:
        google_link.expire(db)
        if config.demo_enabled():
            seed.seed_demo(db)
        for user in db.execute("SELECT id, home_timezone FROM users WHERE is_active=1"):
            heartbeat.reconcile_stalled(db, user["id"])
            heartbeat.expire_pending_duties(db, user["id"], _today(user))
    configured_interval = os.getenv("ORBIT_HEARTBEAT_SEC")
    try:
        interval = int(configured_interval or 0)
    except ValueError:
        interval = 0
    stopped = asyncio.Event()
    task = asyncio.create_task(_heartbeat_loop(interval, stopped)) if interval > 0 else None
    # Keep time-sensitive reminders on a short cadence without changing the other duties' schedule.
    trip_task = (asyncio.create_task(_heartbeat_loop(60, stopped, _trip_notification_pass))
                 if configured_interval is None or interval > 60 else None)
    upload_cleanup = asyncio.create_task(_maintenance_loop(stopped, resumable_upload.expire_staging, 600))
    call_cleanup = asyncio.create_task(_maintenance_loop(stopped, orbit_call.recover_expired_calls, 30))
    try:
        yield
    finally:
        stopped.set()
        await asyncio.gather(upload_cleanup, call_cleanup)
        if trip_task:
            await trip_task
        if task:
            await task


app = FastAPI(title="doubleh Orbit", lifespan=lifespan, docs_url=None, redoc_url=None)
app.include_router(shared_skills.router(auth, bump))


@app.exception_handler(ledger.debt.DebtError)
async def debt_error_handler(request: Request, exc: ledger.debt.DebtError):
    return JSONResponse(status_code=422, content={"detail": str(exc)})


@app.exception_handler(trip_calendar.TripCalendarError)
async def trip_calendar_error(_request, exc):
    return JSONResponse({"detail": str(exc)}, status_code=422)



@app.middleware("http")
async def security_headers(request: Request, call_next):
    trace = request.headers.get("x-orbit-upload-trace", "")
    token = upload_trace.request_id.set(trace) if trace and upload_trace.valid_id(trace) else None
    raw = request.cookies.get(config.SESSION_COOKIE)
    session_token = google_link.request_session.set(token_hash(raw) if raw else "")
    try:
        response = await call_next(request)
    finally:
        google_link.request_session.reset(session_token)
        if token is not None:
            upload_trace.request_id.reset(token)
    response.headers.setdefault(
        "Content-Security-Policy",
        "default-src 'self'; img-src 'self' data: blob:; style-src 'self' 'unsafe-inline'; script-src 'self'; "
        "connect-src 'self' blob:; frame-src 'self' blob:; object-src 'self' blob:; "
        "font-src 'self' data:; manifest-src 'self'; worker-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'",
    )
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("Referrer-Policy", "same-origin")
    response.headers.setdefault("Accept-CH", "Sec-CH-UA-Model, Sec-CH-UA-Platform-Version")
    if request.url.path.startswith("/api/"):
        response.headers.setdefault("Cache-Control", "no-store")
    elif (response.status_code in (200, 304)
          and request.url.path.startswith("/assets/") and FINGERPRINT.fullmatch(request.url.path.removeprefix("/assets/"))
          and (response.status_code == 304 or response.headers.get("content-type", "").partition(";")[0]
               in BUNDLE_TYPES)):
        # Vite changes the URL when the content changes. Never pin the HTML fallback or service worker.
        response.headers.setdefault("Cache-Control", "public, max-age=31536000, immutable")
    return response


@app.get("/api/health")
def health():
    with get_db() as db:
        mode, is_boot = ops.effective_registration_mode(db)
    return {
        "ok": True,
        "demo": config.demo_enabled(),
        "registration_mode": mode,
        "bootstrap": is_boot,
        "version": ops.app_version(),
    }


# ---- auth ----
@app.post("/api/auth/register")
def register(body: Credentials, response: Response):
    if throttled("register"):
        raise HTTPException(429, "too many attempts")
    now = int(time.time())
    with get_db() as db:
        mode, is_boot = ops.effective_registration_mode(db)
        user_count = db.execute("SELECT COUNT(*) FROM users").fetchone()[0]
        if mode == "closed":
            raise HTTPException(403, "registration closed")
        if mode == "invite_only":
            code = body.invite_code.strip().upper()
            inv = db.execute(
                "SELECT id FROM invite_codes WHERE code=? AND expires_at>? AND used_count < max_uses",
                (code, now),
            ).fetchone()
            if not inv:
                raise HTTPException(403, "valid invite code required")
        if db.execute("SELECT 1 FROM users WHERE username=?", (body.username.lower(),)).fetchone():
            raise HTTPException(409, "username taken")
        if mode == "invite_only":
            cur = db.execute(
                "UPDATE invite_codes SET used_count = used_count + 1 WHERE code=? AND expires_at>? AND used_count < max_uses",
                (body.invite_code.strip().upper(), now),
            )
            if cur.rowcount == 0:
                raise HTTPException(403, "valid invite code required")
        uid = seed.new_user(db, body.username.lower(), body.display_name or body.username, body.password, body.locale, body.timezone)
        if user_count == 0:
            db.execute("UPDATE users SET is_owner=1 WHERE id=?", (uid,))
            if is_boot:
                ops.set_setting(db, "registration_mode", "invite_only")
        seed.seed_starter(db, uid, body.timezone)
        csrf = _start_session(db, response, uid)
        user = db.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()
    return {"user": _public_user(user), "csrf": csrf}


@app.post("/api/auth/login")
def login(body: Credentials, response: Response):
    if throttled("login:" + body.username.lower()):
        raise HTTPException(429, "too many attempts")
    with get_db() as db:
        user = db.execute("SELECT * FROM users WHERE username=?", (body.username.lower(),)).fetchone()
        if not user or not verify_password(body.password, user["password_hash"]):
            raise HTTPException(401, "invalid credentials")
        if not user["is_active"]:
            raise HTTPException(403, "account disabled")
        csrf = _start_session(db, response, user["id"])
    return {"user": _public_user(user), "csrf": csrf}


@app.post("/api/auth/demo")
def demo_login(response: Response):
    if not config.demo_enabled():
        raise HTTPException(404, "not found")
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        uid = seed.seed_demo(db)
        user = db.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()
        if not user["is_active"]:
            raise HTTPException(403, "account disabled")
        csrf = _start_session(db, response, uid)
    return {"user": _public_user(user), "csrf": csrf}


@app.post("/api/auth/logout")
def logout(request: Request, response: Response, ctx=Depends(auth)):
    raw = request.cookies.get(config.SESSION_COOKIE, "")
    with get_db() as db:
        db.execute("DELETE FROM sessions WHERE token_hash=?", (token_hash(raw),))
        # Remove only the subscription of the device signing out, atomically
        # with this session. Leave the user's other devices subscribed.
        local_sub = request.headers.get("X-Orbit-Push-Subscription", "")
        if re.fullmatch(r"[1-9][0-9]{0,17}", local_sub):
            webpush.forget_device(db, ctx["user"]["id"], local_sub)
        for table in ("google_state", "google_grants"):
            db.execute(f"DELETE FROM {table} WHERE uid=? AND session_hash=?",
                       (ctx["user"]["id"], google_link.digest(ctx["csrf"])))
    response.delete_cookie(config.SESSION_COOKIE, path="/")
    return {"ok": True}


@app.get("/api/me")
def me(ctx=Depends(auth)):
    return {"user": _public_user(ctx["user"]), "csrf": ctx["csrf"], "demo": config.demo_enabled()}


@app.get("/api/me/export.json")
def export_my_data(ctx=Depends(auth)):
    uid = ctx["user"]["id"]
    owned_trips = "SELECT id FROM projects WHERE owner_id=:uid AND domain='trip'"
    queries = {
        "projects": "SELECT * FROM projects WHERE owner_id=:uid",
        "tasks": "SELECT * FROM tasks WHERE owner_id=:uid",
        "task_subtasks": "SELECT * FROM task_subtasks WHERE user_id=:uid",
        "task_comments": "SELECT * FROM task_comments WHERE user_id=:uid",
        "schedule_blocks": "SELECT * FROM schedule_blocks WHERE user_id=:uid",
        "focus_sessions": "SELECT * FROM focus_sessions WHERE user_id=:uid",
        "trips": f"SELECT * FROM projects WHERE id IN ({owned_trips})",
        "trip_items": f"SELECT * FROM trip_items WHERE kind!='checklist' AND project_id IN ({owned_trips})",
        "trip_expenses": "SELECT * FROM trip_expenses WHERE user_id=:uid",
        "trip_packing": "SELECT t.* FROM trip_items t JOIN projects p ON p.id=t.project_id "
                        "WHERE t.kind='checklist' AND COALESCE(t.packing_user_id, p.owner_id)=:uid",
        "vault_items": "SELECT * FROM life_vault WHERE user_id=:uid",
        "habits": "SELECT * FROM habits WHERE user_id=:uid",
        "habit_logs": "SELECT * FROM habit_logs WHERE user_id=:uid",
        "journal_entries": "SELECT * FROM journal_entries WHERE user_id=:uid",
        "memories": "SELECT * FROM companion_memories WHERE user_id=:uid",
        "autopilot_runs": "SELECT * FROM autopilot_runs WHERE user_id=:uid",
    }
    with get_db() as db:
        db.execute("BEGIN")
        user = db.execute(
            "SELECT id,username,display_name,locale,theme,skin,focus_dnd,daily_capacity_hours,home_timezone,secondary_timezone,"
            "quiet_hours,trip_document_visibility,created_at,is_owner,is_active FROM users WHERE id=?", (uid,),
        ).fetchone()
        if user is None or not user["is_active"]:
            raise HTTPException(401, "session expired")
        snapshot = {"profile": dict(user)}
        for key, query in queries.items():
            snapshot[key] = [dict(row) for row in db.execute(f"SELECT * FROM ({query}) ORDER BY id", {"uid": uid})]
        settings_row = db.execute("SELECT * FROM user_delegation_settings WHERE user_id=?", (uid,)).fetchone()
        snapshot["delegation_settings"] = _delegation_settings_dict(settings_row) if settings_row else None
        snapshot["delegation_grants"] = [
            dict(row) for row in db.execute(
                "SELECT g.allow_view_schedule,g.schedule_detail_tier,g.include_trips,g.allow_propose,g.created_at,g.updated_at,"
                "u.username AS grantee_username,u.display_name AS grantee_display_name "
                "FROM user_delegation_grants g JOIN users u ON u.id=g.grantee_user_id "
                "WHERE g.host_user_id=? ORDER BY u.username",
                (uid,),
            )
        ]
        snapshot["exported_at"] = schedule.utc_stamp(datetime.now(UTC))
    return JSONResponse(snapshot, headers={
        "Content-Disposition": f'attachment; filename="orbit-export-{_today(user)}.json"', "Cache-Control": "no-store",
    })


def _check_expected_settings(header, changes, current):
    """Compare only edited settings. A time range is also relative to the displayed home zone."""
    if header is None:  # legacy clients
        return
    required = set(changes)
    if "quiet_hours" in changes:
        required.add("home_timezone")
    try:
        expected = json.loads(header)
    except (ValueError, RecursionError):
        expected = None
    if not isinstance(expected, dict) or set(expected) != required:
        raise HTTPException(422, "invalid settings precondition")
    for key, before in expected.items():
        if current[key] != before and current[key] != changes.get(key):
            raise HTTPException(412, "setting changed")


@app.patch("/api/me/preferences")
def preferences(body: Preferences, ctx=Depends(auth), x_orbit_expected: str | None = Header(default=None)):
    uid = ctx["user"]["id"]
    changes = body.model_dump(exclude_none=True)
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        previous = db.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()
        _check_expected_settings(x_orbit_expected, changes, _public_user(previous))
        if changes.get("trash_retention_days", previous["trash_retention_days"]) != previous["trash_retention_days"]:
            raise HTTPException(409, "change retention through trash settings")
        for key, value in changes.items():
            db.execute(f"UPDATE users SET {key}=? WHERE id=?", (value, uid))  # keys come from the closed model
        user = db.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()
        if user["home_timezone"] != previous["home_timezone"]:
            notify.reschedule_holds(db, uid)
    if changes:
        bump()
    return {"user": _public_user(user)}


# ---- state ----
_TASK_WITH_COUNTS = """
    SELECT t.*,
        (SELECT COUNT(*) FROM task_subtasks WHERE task_id=CAST(t.id AS TEXT) AND user_id=:user_id) AS subtasks_total,
        (SELECT COUNT(*) FROM task_subtasks WHERE task_id=CAST(t.id AS TEXT) AND user_id=:user_id AND done=1) AS subtasks_done,
        (SELECT COUNT(*) FROM task_comments WHERE task_id=CAST(t.id AS TEXT) AND user_id=:user_id) AS comments_count,
        (SELECT COALESCE(SUM(actual_min),0) FROM focus_sessions WHERE task_id=CAST(t.id AS TEXT) AND user_id=CAST(:user_id AS TEXT) AND status='completed') AS actual_focus_min
    FROM tasks t
"""


def _task_row(r) -> dict:
    return {"id": r["id"], "project_id": r["project_id"], "milestone_id": r["milestone_id"] if "milestone_id" in r.keys() else None,
            "title": {"zh": r["title_zh"], "en": r["title_en"]},
            "status": r["status"], "priority": r["priority"], "assignee_kind": r["assignee_kind"],
            "assignee": r["assignee"], "appetite_blocks": r["appetite_blocks"], "due_date": r["due_date"],
            "artifact": {"zh": r["artifact_label_zh"], "en": r["artifact_label_en"]} if r["artifact_label_zh"] else None,
            "is_milestone": bool(r["is_milestone"]), "notes_md": r["notes_md"], "estimate_min": r["estimate_min"],
            "actual_focus_min": int(r["actual_focus_min"] or 0),
            "subtasks_total": r["subtasks_total"], "subtasks_done": r["subtasks_done"], "comments_count": r["comments_count"]}


def _task_role(db, task, user_id: int) -> str | None:
    if not task:
        return None
    if task["project_id"] is None:
        return "owner" if task["owner_id"] == user_id else None
    return _role(db, task["project_id"], user_id)


def _need_task(db, task_id: int, user_id: int, write: bool = False):
    task = db.execute(_TASK_WITH_COUNTS + "WHERE t.id=:task_id", {"user_id": user_id, "task_id": task_id}).fetchone()
    role = _task_role(db, task, user_id)
    if role is None:
        raise HTTPException(404, "task not found")
    if write and role not in ROLES_WRITE:
        raise HTTPException(403, "read-only member")
    return task


def _trip_item_date(start: str, day_index: int) -> date | None:
    if not start:
        return None
    try:
        return date.fromisoformat(start) + timedelta(days=max(day_index - 1, 0))
    except (ValueError, OverflowError):
        return None


def _trip_row(r, project, home_tz: str) -> dict:
    day = _trip_item_date(project["start_date"], r["day_index"])
    r_keys = r.keys()
    raw_scope = r["packing_scope"] if "packing_scope" in r_keys else ""
    packing_scope = raw_scope if raw_scope in ("shared", "personal") else (
        "shared" if (r["kind"] == "checklist" and not r["packing_category"]) else "personal"
    )
    item = {"id": r["id"], "project_id": r["project_id"], "day": r["day_index"],
            "version": trip_changes.item_version(r, project),
            "end_day": int(r["end_day"] or 0) if "end_day" in r_keys else 0,
            "kind": r["kind"], "start": r["start_time"], "address": r["address"],
            "end": r["end_time"], "origin_tz": r["origin_tz"], "dest_tz": r["dest_tz"], "day_offset": r["day_offset"],
            "badge": r["code_badge"], "title": {"zh": r["title_zh"], "en": r["title_en"]},
            "meta": {"zh": r["meta_zh"], "en": r["meta_en"]}, "checked": bool(r["checked"]), "assignee": r["assignee"],
            "date": day.isoformat() if day else "", "duration_min": None, "home_hint": None,
            "packing_category": r["packing_category"],
            "packing_scope": packing_scope,
            "travelers": travel.parse_travelers_json(r["travelers_json"] if "travelers_json" in r_keys else "[]")}
    if r["kind"] in ("stay", "activity"):
        item["location_note"] = {"zh": trip_locations.location_note(r["meta_zh"]), "en": trip_locations.location_note(r["meta_en"])}
    if r["kind"] == "transit":
        ocode, dcode = travel.infer_transit_codes(r["title_zh"], r["title_en"], r["meta_zh"], r["code_badge"])
        if not (ocode or dcode) and trip_status.is_rail(r):
            item["transport_mode"] = "rail"
        if ocode:
            item["origin_code"] = ocode
        if dcode:
            item["dest_code"] = dcode
        zones = trip_status.transit_zones(r)
        item["origin_tz"], item["dest_tz"] = zones
        item["entry_flight_eligible"] = entry_helper.flight_candidate(r, ocode, dcode, zones)
        item["mail_flight_code"] = entry_helper.mail_flight_code(r, ocode, dcode, zones)
        depart, arrive = trip_status.scheduled_transit(project, r)
        if depart and arrive:
            item["duration_min"] = int((arrive.astimezone(UTC) - depart.astimezone(UTC)).total_seconds() // 60)
    elif r["kind"] == "activity" and day and r["dest_tz"] and r["start_time"] and r["dest_tz"] != home_tz:
        local, delta = timezones.convert_hhmm(r["start_time"], r["dest_tz"], home_tz, day)
        item["home_hint"] = {"time": local, "day_delta": delta, "city": timezones.city_code(home_tz)}
    return item


@app.get("/api/state")
def state(request: Request, project_id: int | None = None, schedule_date: str | None = None, ctx=Depends(auth)):
    # The snapshot already contains JSON primitives. Encode in this worker,
    # outside the SQLite transaction, rather than walking it again on the event loop.
    return JSONResponse(_state_snapshot(project_id, schedule_date, ctx, request))


@contextmanager
def _state_transaction(uid, request):
    """Run repairs atomically. Ordinary refreshes only need a WAL snapshot afterwards."""
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        # Preferences or the session may have changed while this request waited.
        if request is not None and _session(request, db)["user_id"] != uid:
            raise HTTPException(409, "session changed")
        row = db.execute("SELECT * FROM users WHERE id=? AND is_active=1", (uid,)).fetchone()
        if row is None:
            raise HTTPException(401, "session expired")
        user = dict(row)
        today = _today(user)
        revision = _revision["n"]
        ledger.ensure_ledgers_synced(db, user)
        if heartbeat.wake_due_items(db, uid):
            heartbeat.expire_pending_duties(db, uid, today)
        notify.flush_holds(db, user)
        followups.due(db, uid)
        # This read also retires stale reminders and dismisses their inbox cards.
        reviewed_items = followups.list_items(db, uid)
        _ensure_delegation_settings(db, uid)
        connections.ensure_friend_link(db, uid)
        # Legacy work projects may not have a token yet. Create it without
        # changing share_enabled, and only for the owner.
        for row in db.execute(
            "SELECT p.id FROM projects p JOIN project_members m ON m.project_id=p.id "
            "WHERE m.user_id=? AND m.role='owner' AND p.domain='work' AND (p.share_token IS NULL OR p.share_token='')", (uid,)
        ).fetchall():
            work.ensure_share_token(db, row["id"])
        trash_sum = trash.trash_summary(db, uid)  # Also purges expired items.
        if db.total_changes:
            # A first visit, migration or due reminder must read its own writes.
            # Keep them in the original transaction so a failed request rolls back.
            yield db, user, today, revision, trash_sum, reviewed_items
            return
        with get_db() as reader:
            reader.execute("PRAGMA query_only=ON")
            reader.execute("BEGIN")
            # BEGIN alone does not pin a snapshot. Read before releasing the
            # writer so no other commit can slip between maintenance and reads.
            reader.execute("SELECT 1 FROM users WHERE id=?", (uid,)).fetchone()
            db.rollback()
            yield reader, user, today, revision, trash_sum, reviewed_items


_state_bulk_read = threading.Lock()
_STATE_PREVIEW = 200


def _state_rows(cursor):
    # sqlite3 releases the GIL for each row. Only serialize wide native row
    # fetches; never other SQL, application callbacks or the summaries.
    if cursor.connection.total_changes:
        return cursor
    head = cursor.fetchmany(_STATE_PREVIEW + 1)
    if len(head) > _STATE_PREVIEW:
        with _state_bulk_read:
            head.extend(cursor.fetchall())
    return head


def _state_snapshot(project_id, schedule_date, ctx, request=None):
    uid = ctx["user"]["id"]
    with _state_transaction(uid, request) as (db, user, today, revision, trash_sum, reviewed_items):
        view_date = schedule_date if schedule_date is not None else today
        try:
            if not re.fullmatch(DATE_RE, view_date):
                raise ValueError("expected YYYY-MM-DD")
            ref = date.fromisoformat(view_date)
            # Timezone overlap calculations can cross two calendar dates at the extremes.
            if not date.min + timedelta(days=2) <= ref <= date.max - timedelta(days=2):
                raise ValueError("date is outside the supported timezone range")
        except ValueError as exc:
            raise HTTPException(422, "invalid schedule date") from exc
        home = user["home_timezone"]
        now_utc = timezones.datetime.now(timezones.UTC)
        rows = db.execute(
            "SELECT p.*, m.role FROM projects p JOIN project_members m ON m.project_id=p.id WHERE m.user_id=? ORDER BY p.id", (uid,)
        ).fetchall()
        projects, team = [], {}
        by_id = {p["id"]: p for p in rows}
        members_by_project = {pid: [] for pid in by_id}
        for m in db.execute(
            "SELECT m.project_id,u.username,u.display_name,u.home_timezone,m.role "
            "FROM project_members m JOIN users u ON u.id=m.user_id "
            "WHERE m.project_id IN (SELECT project_id FROM project_members WHERE user_id=?) "
            "ORDER BY m.project_id,m.joined_at,u.id", (uid,),
        ):
            snap = timezones.tz_snapshot(m["home_timezone"], now_utc)
            members_by_project[m["project_id"]].append({
                "username": m["username"], "display_name": m["display_name"], "role": m["role"], "timezone": snap,
            })
            if by_id[m["project_id"]]["domain"] == "work" and m["username"] != user["username"]:
                team[m["username"]] = {"username": m["username"], "display_name": m["display_name"], "timezone": snap}
        for p in rows:
            members = members_by_project[p["id"]]
            companions_list = (
                travel.parse_companions_json(p["companions_json"], include_guest_ids=True)
                if p["domain"] == "trip" else []
            )
            trip_travelers = travel.merge_trip_travelers(members, companions_list, include_guest_ids=True) if p["domain"] == "trip" else []
            projects.append({"id": p["id"], "version": trip_changes.project_version(p), "slug": p["slug"], "domain": p["domain"], "name": {"zh": p["name_zh"], "en": p["name_en"]},
                             "members_version": p["members_version"],
                             "description": {"zh": p["description_zh"], "en": p["description_en"]},
                             "visibility": "shared" if len(members) > 1 else "private", "cycle": p["cycle_label"],
                             "timezone": p["timezone"], "start_date": p["start_date"], "end_date": p["end_date"], "created_at": p["created_at"],
                             "status": p["status"], "target_date": p["target_date"], "color": p["color"],
                             "destination": {"zh": p["destination_zh"], "en": p["destination_en"]},
                             "role": p["role"], "members": members,
                             "companions": companions_list, "travelers": trip_travelers})
        ids = [p["id"] for p in projects if project_id is None or p["id"] == project_id]
        if project_id is not None and not ids:
            raise HTTPException(404, "project not found")
        task_rows = db.execute(
            _TASK_WITH_COUNTS + "WHERE (t.project_id IS NULL AND t.owner_id=:user_id AND :project_id IS NULL) "
            "OR t.project_id IN (SELECT project_id FROM project_members WHERE user_id=:user_id "
            "AND (:project_id IS NULL OR project_id=:project_id)) ORDER BY t.id",
            {"user_id": uid, "project_id": project_id},
        )
        tasks = [_task_row(r) for r in _state_rows(task_rows)]
        # Keep the largest cursor reads together. While one request loads the
        # ledger history, small accounts can still finish their own summaries.
        ledger_books = _user_ledgers_state(db, uid, today)
        # A shared task can be timeboxed independently by each member. Expose
        # only this user's next block and only on tasks visible in this state.
        task_by_id = {task["id"]: task for task in tasks}
        if task_by_id:
            local_time = now_utc.astimezone(ZoneInfo(home)).strftime("%H:%M")
            for slot in db.execute(
                "SELECT task_id,id,date,start_time,end_time FROM schedule_blocks "
                "WHERE user_id=? AND track='human' AND task_id IS NOT NULL AND date>=? "
                "AND (date>? OR end_time>?) ORDER BY date,start_time,id", (uid, today, today, local_time),
            ):
                task = task_by_id.get(slot["task_id"])
                if task and "next_block" not in task:
                    task["next_block"] = {"id": slot["id"], "date": slot["date"],
                                          "start": slot["start_time"], "end": slot["end_time"]}
        trip_items = []
        expense_summaries: dict[int, dict] = {}
        proj_by_id = {p["id"]: p for p in projects}
        if ids:
            trip_ids = [i for i in ids if by_id[i]["domain"] == "trip"]
            if trip_ids:
                marks = ",".join("?" * len(trip_ids))
                doc_by_item = voucher_links.visible_by_item(db, uid, trip_ids)
                trip_items = []
                for r in db.execute(
                    f"SELECT t.* FROM trip_items t JOIN projects p ON p.id=t.project_id WHERE t.project_id IN ({marks}) "
                    "AND (t.kind != 'checklist' OR t.packing_scope = 'shared' OR COALESCE(t.packing_user_id, p.owner_id)=?) "
                    "ORDER BY t.day_index,t.start_time,t.id",
                    (*trip_ids, uid),
                ):
                    row_dict = _trip_row(r, by_id[r["project_id"]], home)
                    if row_dict["id"] in doc_by_item:
                        row_dict["linked_docs"] = doc_by_item[row_dict["id"]]
                        row_dict["linked_doc"] = row_dict["linked_docs"][0]
                    trip_items.append(row_dict)
                for tid in trip_ids:
                    exps = ledger.trip_expense_rows(db, tid)
                    payments = ledger.trip_settlement_rows(db, tid)
                    roster = proj_by_id[tid].get("travelers") or proj_by_id[tid]["members"]
                    mnames = ledger.trip_expense_members(db, tid, roster, exps, payments)
                    expense_summaries[tid] = travel.summarize_expenses(exps, mnames, payments=payments)
                    for item, expense in zip(expense_summaries[tid]["items"], exps):
                        item["can_delete"] = (by_id[tid]["role"] in ROLES_WRITE and expense["user_id"] == uid
                                              and bool(expense["creator_can_delete"]) and not expense["linked_refund"])
                        if item["can_delete"]:
                            item["delete_version"] = f"{expense['entry_id'] or 0}-{expense['edit_revision'] or 0}"
        blocks = schedule.blocks_for_day(db, uid, view_date, home, private_calendar=True)
        today_blocks = blocks if view_date == today else schedule.blocks_for_day(
            db, uid, today, home, private_calendar=True,
        )
        focus_summary = schedule.focus_summary(db, uid, home, now_utc)
        focus_timer = schedule.focus_timer(db, uid)
        next_item = assistant_queries.recommendation(db,user)
        user_followups = followups.for_today(db, uid, reviewed_items=reviewed_items)
        triage, snoozed = [], []
        incoming_meetings = meeting_receipts.incoming(db, uid)
        local_now = schedule._local_now(db, uid)
        for t in db.execute(
            "SELECT * FROM triage_items WHERE user_id=? AND status IN ('pending','snoozed') ORDER BY id", (uid,),
        ):
            if t["project_id"] and t["project_id"] not in by_id:
                continue
            details = json.loads(t["payload_json"])
            stale = False
            if t["kind"] == "milestone_approval":
                stale = not assistant_queries.current_approval(db, uid, details, t["project_id"])
            scheduling = {}
            if t["id"] in incoming_meetings:
                scheduling["meeting_reply"] = incoming_meetings[t["id"]]
            if t["kind"] == "duty_reminder":
                key = str(details.get("duty_key", ""))
                for block in today_blocks:
                    if block["conflict"] and key == f"conflict:{block['id']}:{today}":
                        scheduling["conflict_block"] = {"date": today, "id": block["id"],
                                                        "start": block["start"], "end": block["end"]}
                        break
            if t["kind"] in triage_schedule.KINDS:
                plan = triage_schedule.resolve(db, user, t, details, local_now)
                if not plan:
                    reason = "unavailable"
                elif plan.scheduled_block:
                    reason = "scheduled"
                    scheduling["scheduled_block"] = plan.scheduled_block
                else:
                    reason = triage_schedule.problem(db, user, plan, local_now)
                    if reason == "unchecked":
                        scheduling["check_day"] = plan.original["date"]
                    if t["status"] == "pending" and triage_schedule.personal_focus(t, details):
                        scheduling["reschedulable"] = True
                if reason:
                    scheduling["slot_reason"] = reason
                    stale = True
            card = {"stale": stale, **scheduling, "is_sample": bool(t["is_sample"]), "task_id": details.get("task_id"), "new_due": details.get("new_due", ""),
                    "old_due": details.get("old_due", ""), "missed": bool(t["missed"]),
                    "wake_on_focus": t["focus_after"] is not None, "wake_at": t["wake_at"],
                    "snooze_count": t["snooze_count"],
                    "id": t["id"], "tier": t["tier"], "agent": t["source_agent"], "kind": t["kind"],
                    "project_id": t["project_id"], "title": {"zh": t["title_zh"], "en": t["title_en"]},
                    "bullets": json.loads(t["bullets_json"]), "repeat": t["repeat_count"]}
            if t["status"] == "pending":
                triage.append(card)
            else:
                snoozed.append(card)
        local_midnight = now_utc.astimezone(ZoneInfo(home)).replace(hour=0, minute=0, second=0, microsecond=0)
        costs_today = dict(db.execute(
            "SELECT agent_slug,ROUND(SUM(cost_cny),4) FROM llm_ledger WHERE user_id=? "
            "AND created_at>=? AND created_at<? GROUP BY agent_slug",
            (uid, int(local_midnight.timestamp()), int((local_midnight + timedelta(days=1)).timestamp())),
        ).fetchall())
        gw_cfg = ops.get_llm_config(db)
        agents = [{"id": a["id"], "slug": a["slug"], "name": a["name"], "animal_id": a["animal_id"], "avatar_style": a["avatar_style"],
                   "avatar_url": mascots.avatar_url(a["animal_id"], a["avatar_style"]),
                   "role": {"zh": a["role_zh"], "en": a["role_en"]}, "charter": {"zh": a["charter_zh"], "en": a["charter_en"]},
                   "gear": a["autonomy_gear"], "primary_model": ops.model_override(a["primary_model"]),
                   "fallback_model": ops.model_override(a["fallback_model"]),
                   "effective_model": ops.resolve_model_for_provider(gw_cfg["provider"], gw_cfg["base_url"], gw_cfg["model"], a["primary_model"]) if gw_cfg["api_key"] else "orbit-local",
                   "connectors": json.loads(a["connectors_json"]), "today_cost_cny": costs_today.get(a["slug"], 0.0),
                   "monthly_budget_cny": a["monthly_budget_cny"]}
                  for a in db.execute("SELECT * FROM personal_agents WHERE user_id=? ORDER BY id", (uid,))]
        channels = [{"id": c["id"], "provider": c["provider"], "label": c["label"], "enabled": bool(c["enabled"]),
                     "version": _channel_version(c),
                     "min_tier": c["min_tier"], "respect_focus_dnd": bool(c["respect_focus_dnd"]), "webhook_url": c["webhook_url"]}
                    for c in db.execute("SELECT * FROM notification_channels WHERE user_id=? ORDER BY id", (uid,))]
        messages = [_message_row(m, db) for m in reversed(db.execute(
            "SELECT * FROM agent_messages WHERE user_id=? ORDER BY id DESC LIMIT 60", (uid,)).fetchall())
                    if followups.readable_chat(db, uid, m, member_projects=by_id)]
        planned = schedule.planned_hours(db, uid, view_date)
        today_planned = planned if view_date == today else schedule.planned_hours(db, uid, today)
        tz_jump = schedule.day_timezone_jump(db, uid, view_date)
        # The read-only calendar may still show local openings when the snapshot has expired.
        # Placement endpoints always recompute their own candidates with coverage enforced.
        free_slots = schedule.upcoming_slots(db, uid, view_date, 60, private_calendar=True)
        local_only = not free_slots and google_link.unchecked_minutes(db, uid, view_date, home) == [(0, 1440)]
        if local_only:
            free_slots = schedule.upcoming_slots(db, uid, view_date, 60)
        booking_links = [
            {"id": bl["id"], "token": bl["token"], "title": {"zh": bl["title_zh"], "en": bl["title_en"]},
             "duration_min": bl["duration_min"], "peer_tz": bl["peer_tz"], "target_date": bl["target_date"]}
            for bl in db.execute("SELECT * FROM booking_links WHERE user_id=? AND active=1 ORDER BY id DESC LIMIT 5", (uid,)).fetchall()
        ]
        ics_subs = [
            {"id": s["id"], "label": s["label"], "url": s["url"], "last_synced_at": s["last_synced_at"], "imported_count": s["imported_count"]}
            for s in db.execute("SELECT * FROM ics_subscriptions WHERE user_id=? ORDER BY id DESC LIMIT 8", (uid,)).fetchall()
        ]
        ref_today = date.fromisoformat(today)
        vault_items = []
        annual_subs = Decimal(0)
        missing_rates = set()
        has_fx = False
        for v in db.execute("SELECT * FROM life_vault WHERE user_id=? ORDER BY expiry_date, id", (uid,)).fetchall():
            is_passport = "护照" in v["title_zh"] or "passport" in v["title_en"].lower()
            try:
                days_left = (date.fromisoformat(v["expiry_date"]) - ref_today).days
                vstatus = "urgent" if days_left <= 30 else ("warn" if (is_passport and days_left < 180) or days_left <= 60 else "ok")
            except ValueError:
                # Earlier clients could store dates such as Feb 30. Keep the item editable.
                days_left, vstatus = None, "invalid"
            amt = float(v["amount"] or 0.0)
            cur = v["currency"] or "CNY"
            cyc = v["billing_cycle"] or "once"
            rate = travel.FX_TO_CNY.get(cur)
            periods = {"monthly": 12, "quarterly": 4, "yearly": 1}.get(cyc, 0)
            annual = Decimal(str(amt)) * periods * Decimal(str(rate)) if rate else None
            monthly_cny = _cny_cents(annual / 12) if annual is not None else None
            if v["kind"] == "subscription" and periods and amt:
                if annual is None:
                    missing_rates.add(cur)
                else:
                    # Sum before rounding. A yearly fee must not inherit 12 monthly rounding errors.
                    annual_subs += annual
                    has_fx = has_fx or cur != "CNY"
            vault_items.append({
                "version": _life_version(v),
                "id": v["id"], "kind": v["kind"], "title": {"zh": v["title_zh"], "en": v["title_en"]},
                "expiry_date": v["expiry_date"], "cadence_days": v["cadence_days"],
                "note": {"zh": v["note_zh"], "en": v["note_en"]}, "days_left": days_left, "status": vstatus,
                "amount": amt, "currency": cur, "billing_cycle": cyc, "monthly_cny": monthly_cny,
            })
        llm_ledger_rows = [
            {"id": r["id"], "agent_slug": r["agent_slug"], "model": r["model"], "mode": r["mode"],
             "requested_model": r["requested_model"], "model_source": r["model_source"], "model_route": r["model_route"],
             "prompt_tokens": r["prompt_tokens"], "completion_tokens": r["completion_tokens"],
             "cost_cny": r["cost_cny"], "summary": r["summary"], "created_at": r["created_at"]}
            for r in db.execute("SELECT * FROM llm_ledger WHERE user_id=? ORDER BY id DESC LIMIT 15", (uid,)).fetchall()
        ]
        notif_logs = notify.history(db, uid)
        gw_status = llm.gateway_status(db, cfg=gw_cfg)
        gw_status["model_origin"] = gw_cfg["model_origin"]
        memories = _user_memories(db, uid)
        notification_policy = notify.policy(db, uid)
        briefing_version = _briefing_version(db, user, notification_policy)
        autopilot_runs = heartbeat.list_autopilot_runs(db, uid)
        habits = _habits(db, uid, ref_today)
        journal_entries = _journal_entries(db, uid, limit=30)
        # Evening shutdown must still see the editable daily record on a busy day.
        if len(journal_entries) == 30 and not any(
            entry["entry_date"] == today and entry["source"] == "shutdown" for entry in journal_entries
        ):
            reflection = db.execute(
                "SELECT * FROM journal_entries WHERE user_id=? AND entry_date=? AND source='shutdown'",
                (uid, today),
            ).fetchone()
            if reflection:
                journal_entries.append({**dict(reflection), "version": _life_version(reflection)})
        delegation = _delegation_state(db, uid, now_utc)
        fx_map, fx_source, fx_updated_at = ledger.get_fx_to_cny(db)
        work.enrich_work_projects(db, projects, by_id, tasks)
        connections_state = connections.build_connections_state(db, user, now_utc)
        shield = trip_status.current_shield(db, projects, user, now_utc)
    peers = [m["timezone"]["tz"] for m in team.values()]
    return {"user": _public_user(user), "today": today, "schedule_date": view_date, "version": ops.app_version(), "projects": projects, "tasks": tasks,
            "trip_items": trip_items, "trip_expenses": expense_summaries, "schedule": blocks, "tz_jump": tz_jump,
            "free_slots": free_slots, "free_slots_unchecked": local_only,
            "booking_links": booking_links, "ics_subscriptions": ics_subs,
            "subscription_estimate": {
                "monthly_cny": _cny_cents(annual_subs / 12), "annual_cny": _cny_cents(annual_subs),
                "has_fx": has_fx, "missing_rates": sorted(missing_rates),
            },
            "life_vault": vault_items, "llm_gateway": gw_status, "llm_ledger": llm_ledger_rows, "notification_logs": notif_logs,
            "capacity": {"planned": planned, "limit": user["daily_capacity_hours"]},
            "timezones": {"home": timezones.tz_snapshot(home, now_utc),
                          "secondary": timezones.tz_snapshot(user["secondary_timezone"], now_utc),
                          "catalog": [{"tz": z, "city": timezones.city_code(z), "city_name": timezones.city_name(z), "offset": timezones.offset_label(z, now_utc)}
                                      for z in timezones.COMMON_TIMEZONES],
                          "overlap_secondary": timezones.golden_overlap(home, [user["secondary_timezone"]], ref),
                          "overlap_team": timezones.golden_overlap(home, peers, ref) if peers else [],
                          "team": list(team.values())},
            "travel_shield": shield, "mascots": mascots.catalog(),
            "recommendation": next_item,
            "followups": user_followups,
            "today_schedule": today_blocks,
            "today_capacity": {"planned": today_planned,
                               "limit": user["daily_capacity_hours"]},
            "snoozed": snoozed, "triage": triage, "agents": agents, "channels": channels, "messages": messages, "revision": revision,
            "memories": memories, "notification_policy": notification_policy, "briefing_version": briefing_version, "autopilot_runs": autopilot_runs, "focus_summary": focus_summary,
            "focus_timer": focus_timer,
            "habits": habits, "journal_entries": journal_entries, "delegation": delegation,
            "ledgers": ledger_books, "fx_rates": {"rates": fx_map, "source": fx_source, "updated_at": fx_updated_at},
            "trash_summary": trash_sum, "connections": connections_state}


# ---- projects ----
@app.post("/api/projects", status_code=201)
def create_project(body: ProjectCreate, ctx=Depends(auth)):
    return _create_project(body, ctx, check_only=False)


@app.post("/api/projects/receipt")
def project_creation_receipt(body: ProjectCreate, ctx=Depends(auth)):
    return _create_project(body, ctx, check_only=True)


def _create_project(body, ctx, *, check_only):
    uid = ctx["user"]["id"]
    if body.domain == "trip" and body.start_date and body.end_date and body.end_date < body.start_date:
        raise trip_calendar.TripCalendarError("Trip end date must be on or after its start date.")
    description = body.description if body.description is not None else (body.summary or "")
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        receipt = _CreationReceipt(db, uid, "project", uid, body, check_only)
        if receipt.record_id or check_only:
            return {"id": receipt.record_id} if receipt.record_id else None
        slug = f"p-{uuid4().hex}"
        pid = seed.add_project(db, uid, slug, body.name, body.name, description, description, body.cycle, domain=body.domain, tz=body.timezone,
                               start=body.start_date, end=body.end_date, dest_zh=body.destination, dest_en=body.destination)
        share_tok = secrets.token_urlsafe(14) if body.domain == "work" else ""
        db.execute(
            "UPDATE projects SET status=?, target_date=?, color=?, health=?, share_token=? WHERE id=?",
            (body.status, body.target_date, body.color, body.health, share_tok, pid),
        )
        receipt.save(db, pid)
    bump()
    return {"id": pid}


@app.patch("/api/projects/{project_id}")
def patch_project(project_id: int, body: ProjectPatch, ctx=Depends(auth)):
    uid = ctx["user"]["id"]
    changes = {key: value for key, value in body.model_dump(exclude_none=True).items()
               if key in ("status", "target_date", "color", "timezone", "start_date", "end_date", "health")}
    if body.cycle is not None:
        changes["cycle_label"] = body.cycle
    for key, value in (("name", body.name), ("description", body.description if body.description is not None else body.summary),
                       ("destination", body.destination)):
        if value is not None:
            changes[f"{key}_zh"] = changes[f"{key}_en"] = value
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        _need_role(db, project_id, uid, write=True)
        if body.base_version is not None:
            current = db.execute("SELECT * FROM projects WHERE id=?", (project_id,)).fetchone()
            if trip_changes.project_version(current) != body.base_version:
                raise HTTPException(409, "project changed; compare before saving")
        if "start_date" in changes or "end_date" in changes:
            project = db.execute("SELECT * FROM projects WHERE id=?", (project_id,)).fetchone()
            dates = (changes.get("start_date", project["start_date"]), changes.get("end_date", project["end_date"]))
            if project["domain"] == "trip" and dates != (project["start_date"], project["end_date"]):
                trip_calendar.set_trip_window(db, project, *dates)
        if changes:
            changes["updated_at"] = int(time.time())
            assignments = ", ".join(f"{key}=?" for key in changes)
            db.execute(f"UPDATE projects SET {assignments} WHERE id=?", (*changes.values(), project_id))
        row = db.execute("SELECT * FROM projects WHERE id=?", (project_id,)).fetchone()
    if changes:
        bump()
    return {"id": project_id, "name": {"zh": row["name_zh"], "en": row["name_en"]},
            "description": {"zh": row["description_zh"], "en": row["description_en"]},
            "status": row["status"], "target_date": row["target_date"], "color": row["color"],
            "cycle": row["cycle_label"], "health": row["health"]}


@app.delete("/api/projects/{project_id}")
def delete_project(project_id: int, ctx=Depends(auth)):
    uid = ctx["user"]["id"]
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        if _need_role(db, project_id, uid, write=True) != "owner":
            raise HTTPException(403, "only the owner can delete the project")
        proj = db.execute("SELECT * FROM projects WHERE id=?", (project_id,)).fetchone()
        detached = []
        if proj["domain"] == "trip":
            trip_items = [dict(r) for r in db.execute("SELECT * FROM trip_items WHERE project_id=?", (project_id,)).fetchall()]
            book = db.execute("SELECT * FROM ledgers WHERE project_id=?", (project_id,)).fetchone()
            snapshot = trash.snapshot_ledger(db, book) if book else None
            trip_expenses = [dict(r) for r in db.execute("SELECT * FROM trip_expenses WHERE project_id=?", (project_id,)).fetchall()]
            trip_todos = [dict(r) for r in db.execute("SELECT * FROM trip_todos WHERE project_id=?", (project_id,))]
            trash_id = trash.archive_item(
                db, user_id=uid, cabin="trips", entity_kind="trip", original_id=project_id,
                title_zh=proj["name_zh"], title_en=proj["name_en"],
                subtitle_zh=f"{proj['destination_zh']} · {proj['start_date']}–{proj['end_date']}".strip(" ·–"),
                subtitle_en=f"{proj['destination_en']} · {proj['start_date']}–{proj['end_date']}".strip(" ·–"),
                payload={"project": dict(proj), "trip_items": trip_items, "trip_expenses": trip_expenses,
                         "trip_todos": trip_todos, "trip_ledger": snapshot,
                         **trash.snapshot_trip_documents(db, project_id), **trash.snapshot_trip_receipts(db, project_id)},
            )
        else:
            milestones = [dict(r) for r in db.execute("SELECT * FROM project_milestones WHERE project_id=?", (project_id,)).fetchall()]
            updates = [dict(r) for r in db.execute("SELECT * FROM project_updates WHERE project_id=?", (project_id,)).fetchall()]
            detached = [dict(r) for r in db.execute("SELECT id, milestone_id FROM tasks WHERE project_id=?", (project_id,))]
        db.execute("UPDATE tasks SET owner_id=?, project_id=NULL, milestone_id=NULL, updated_at=? WHERE project_id=?",
                   (uid, int(time.time()), project_id))
        if proj["domain"] != "trip":
            for task in detached:
                current = db.execute("SELECT * FROM tasks WHERE id=?", (task["id"],)).fetchone()
                task["detached_version"] = trip_changes.version(dict(current))
            trash_id = trash.archive_item(
                db, user_id=uid, cabin="work", entity_kind="project", original_id=project_id,
                title_zh=proj["name_zh"], title_en=proj["name_en"],
                subtitle_zh=proj["description_zh"][:120], subtitle_en=proj["description_en"][:120],
                payload={"project": dict(proj), "milestones": milestones, "updates": updates, "detached_tasks": detached},
            )
        db.execute("DELETE FROM projects WHERE id=?", (project_id,))
    bump()
    return {"ok": True, "trash_id": trash_id}


def _check_invited_friend(db, uid, peer_id, friendship_id):
    if friendship_id is None:
        return
    pair = connections._find_friendship_pair(db, uid, peer_id)
    if not pair or pair["id"] != friendship_id or pair["status"] != "accepted":
        raise HTTPException(409, "friendship changed")


def _check_project_members(project, expected):
    if expected is not None and expected != project["members_version"]:
        raise HTTPException(409, "project members changed")


@app.post("/api/projects/{project_id}/members", status_code=201)
def invite(project_id: int, body: MemberInvite, ctx=Depends(auth)):
    uid = ctx["user"]["id"]
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        if _need_role(db, project_id, uid, write=True) != "owner":
            raise HTTPException(403, "only the owner can invite")
        project = db.execute("SELECT domain,members_version,companions_json FROM projects WHERE id=?", (project_id,)).fetchone()
        _check_project_members(project, body.members_version)
        target = db.execute("SELECT id FROM users WHERE is_active=1 AND username=?", (body.username.lower(),)).fetchone()
        if not target:
            raise HTTPException(404, "user not found")
        _check_invited_friend(db, uid, target["id"], body.friendship_id)
        if _role(db, project_id, target["id"]):
            raise HTTPException(409, "already a member")
        book = db.execute("SELECT id FROM ledgers WHERE project_id=?", (project_id,)).fetchone()
        if project["domain"] == "trip":
            # A guest and an account still cannot share the very same key.
            key = travel.normalize_traveler_id(body.username)
            if key != body.username.lower() or any(p["username"] == key for p in _trip_traveler_roster(db, project_id, project)):
                raise HTTPException(409, "traveler key conflict")
            if book and any(travel.normalize_traveler_id(row[0]) == key for row in db.execute(
                "SELECT member_key FROM ledger_participants WHERE ledger_id=? AND user_id IS NOT NULL AND user_id!=?",
                (book["id"], target["id"]),
            )):
                raise HTTPException(409, "traveler key conflict")
        if book and not ledger.can_reclaim_key(db, book["id"], body.username.lower(), target["id"]):
            raise HTTPException(409, "traveler key conflict")
        if book:
            ledger.freeze_implicit_shares(db, book["id"])
        db.execute("INSERT INTO project_members VALUES(?,?,?,?)", (project_id, target["id"], body.role, int(time.time())))
        if book:
            ledger.ensure_trip_ledger(db, project_id, uid)
        db.execute("UPDATE projects SET visibility='shared', updated_at=? WHERE id=?", (int(time.time()), project_id))
    bump()
    return {"ok": True}


@app.delete("/api/projects/{project_id}/members/{username}")
def remove_project_member(project_id: int, username: str, ctx=Depends(auth), members_version: str | None = None):
    uid = ctx["user"]["id"]
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        if _need_role(db, project_id, uid, write=True) != "owner":
            raise HTTPException(403, "only the owner can remove members")
        project = db.execute("SELECT members_version FROM projects WHERE id=?", (project_id,)).fetchone()
        _check_project_members(project, members_version)
        target = db.execute("SELECT id FROM users WHERE username=?", (username.lower().strip(),)).fetchone()
        if not target or target["id"] == uid:
            raise HTTPException(400, "cannot remove project owner")
        for book in db.execute("SELECT id FROM ledgers WHERE project_id=?", (project_id,)):
            ledger.freeze_implicit_shares(db, book["id"])
        cur = db.execute("DELETE FROM project_members WHERE project_id=? AND user_id=?", (project_id, target["id"]))
        if cur.rowcount == 0:
            raise HTTPException(404, "member not found")
        rem = db.execute("SELECT COUNT(*) FROM project_members WHERE project_id=?", (project_id,)).fetchone()[0]
        if rem <= 1:
            db.execute("UPDATE projects SET visibility='private', updated_at=? WHERE id=?", (int(time.time()), project_id))
    bump()
    return {"ok": True}


# Each receipt and its new row commit together. Keep just the digest and ID,
# including after a delete, so a delayed retry cannot recreate a removed row.
_TASK_DETAIL_KINDS = ("subtask", "taskComment", "taskBreakdown")


class _CreationReceipt:
    def __init__(self, db, uid, kind, scope, body, check_only):
        self.key = (uid, body.request_id)
        self.kind = kind
        self.scope = scope
        self.record_id = None
        if not body.request_id:
            if check_only:
                raise HTTPException(422, "request_id required")
            return
        payload = body.model_dump(exclude={"request_id"})
        if kind == "timebox" and "duration_min" not in body.model_fields_set:
            payload.pop("duration_min")  # Inherit the task estimate, even when it differs from 60.
        if kind == "tripItem" and payload.get("members_version") is None:
            payload.pop("members_version", None)  # Preserve older retry receipts.
        if kind == "expense":
            # Quick-expense receipts predate these optional review modes.
            for flag in ("review_vault", "review_tasks"):
                if payload.get(flag) is False:
                    payload.pop(flag)
        data = [kind, scope, payload]
        self.digest = hashlib.sha256(json.dumps(data, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        row = db.execute(
            "SELECT digest,record_id FROM creation_receipts WHERE user_id=? AND request_id=?", self.key,
        ).fetchone()
        if row is None:
            return
        if row["digest"] != self.digest:
            raise HTTPException(409, "request changed")
        if kind in _TASK_DETAIL_KINDS or kind == "timebox":
            # These receipts need both the task and the actor, checked by the caller.
            self.record_id = row["record_id"]
            return
        if kind == "quickBooking":
            _need_trip(db, scope, uid, write=True)
            # The caller also checks every leg and document in the batch.
            self.record_id = json.loads(row["record_id"])
            return
        current = {
            "project": "SELECT 1 FROM projects p JOIN project_members m ON p.id=m.project_id "
                       "WHERE p.id=? AND m.user_id=? AND m.role='owner'",
            "book": "SELECT 1 FROM ledgers WHERE id=? AND owner_id=?",
            "contact": "SELECT 1 FROM network_contacts WHERE id=? AND owner_id=? AND linked_user_id IS NULL",
            "habit": "SELECT 1 FROM habits WHERE id=? AND user_id=?",
            "vault": "SELECT 1 FROM life_vault WHERE id=? AND user_id=?",
            "journal": "SELECT 1 FROM journal_entries WHERE id=? AND user_id=?",
            "task": "SELECT 1 FROM tasks WHERE id=? AND project_id=?",
            "quickTask": "SELECT 1 FROM tasks WHERE id=? AND owner_id=? AND project_id IS NULL",
            "delegation": "SELECT 1 FROM triage_items WHERE id=? AND user_id=?",
            "block": "SELECT 1 FROM schedule_blocks WHERE id=? AND user_id=?",
            "meetingLink": "SELECT 1 FROM booking_links WHERE id=? AND user_id=? AND active=1",
            "tripItem": "SELECT 1 FROM trip_items WHERE id=? AND project_id=?",
            "tripTodo": "SELECT 1 FROM trip_todos WHERE id=? AND project_id=?",
            "expense": "SELECT 1 FROM trip_expenses WHERE id=? AND project_id=?",
            "refund": "SELECT 1 FROM ledger_entries r JOIN ledger_entries e "
                      "ON e.id=r.refund_of AND e.ledger_id=r.ledger_id WHERE r.id=? AND e.id=?",
        }[kind]
        rid = self.decode_id(row["record_id"])
        if not db.execute(current, (rid, scope)).fetchone():
            raise HTTPException(409, "record moved or removed")
        self.record_id = rid

    @staticmethod
    def decode_id(value):
        return value.removeprefix("uuid:") if isinstance(value, str) else value

    def save(self, db, record_id):
        if self.key[1]:
            # A digits-only UUID must never be coerced to a float by SQLite's INTEGER affinity.
            if self.kind in ("habit", "journal"):
                record_id = f"uuid:{record_id}"
            db.execute(
                "INSERT INTO creation_receipts(user_id,request_id,digest,record_id,kind,scope_id) VALUES(?,?,?,?,?,?)",
                (*self.key, self.digest, record_id, self.kind, self.scope),
            )


class ReceiptStatus(Body):
    request_id: str = Field(pattern=r"^[A-Za-z0-9_-]{16,64}$")
    ledger_id: int | None = Field(default=None, strict=True, gt=0, le=2**53 - 1)
    trip_id: int | None = Field(default=None, strict=True, gt=0, le=2**53 - 1)


@app.post("/api/creation-receipts/status")
def creation_status(body: ReceiptStatus, response: Response, ctx=Depends(auth), request: Request = None):
    """Resolve an interrupted submission without replaying or storing its contents."""
    response.headers["Cache-Control"] = "private, no-store"
    uid = ctx["user"]["id"]
    key = f"ledger:{body.ledger_id}:{body.request_id}" if body.ledger_id else body.request_id
    with get_db() as db:
        db.execute("BEGIN")
        if body.trip_id:
            if body.ledger_id:
                raise HTTPException(422, "choose one receipt scope")
            if request and request.headers.get("X-Orbit-Temporary") == "1":
                return {"status": "unavailable"}
            project = _need_trip(db, body.trip_id, uid, write=True)
            receipt = db.execute(
                "SELECT committed_ids,saved_at,source_documents FROM trip_import_receipts "
                "WHERE project_id=? AND user_id=? AND request_id=?",
                (body.trip_id, uid, body.request_id),
            ).fetchone()
            return _booking_status(db, project, uid, receipt) if receipt else {"status": "unknown"}
        receipt = db.execute(
            "SELECT kind,scope_id,record_id FROM creation_receipts WHERE user_id=? AND request_id=?",
            (uid, key),
        ).fetchone()
        if not receipt:
            return {"status": "unknown"}
        kind, scope, rid = receipt
        rid = _CreationReceipt.decode_id(rid)
        # Never guess the destination of pre-migration receipts. Old clients can
        # still look up the original digest at the resource-specific endpoint.
        if not kind or not scope:
            return {"status": "unavailable"}
        target = {}
        if kind == "project":
            row = db.execute(
                "SELECT p.name_zh AS title_zh,p.name_en AS title_en,p.domain FROM projects p "
                "JOIN project_members m ON p.id=m.project_id WHERE p.id=? AND m.user_id=? AND m.role='owner'",
                (rid, uid),
            ).fetchone()
            if row:
                target = {"project_id": rid, "domain": row["domain"]}
        elif kind in ("contact", "vault", "habit", "journal"):
            if scope != uid:
                return {"status": "unavailable"}
            query = {
                "contact": "SELECT display_name AS title_zh,display_name AS title_en FROM network_contacts "
                           "WHERE id=? AND owner_id=? AND linked_user_id IS NULL",
                "vault": "SELECT title_zh,title_en FROM life_vault WHERE id=? AND user_id=?",
                "habit": "SELECT title AS title_zh,title AS title_en FROM habits WHERE id=? AND user_id=?",
                # A recovery banner may appear anywhere. Even an untitled entry never needs its body here.
                "journal": "SELECT entry_date AS title_zh,entry_date AS title_en FROM journal_entries WHERE id=? AND user_id=?",
            }[kind]
            row = db.execute(query, (rid, uid)).fetchone()
        elif kind == "task":
            _need_role(db, scope, uid, write=True)
            row = db.execute(
                "SELECT t.title_zh,t.title_en,p.domain FROM tasks t JOIN projects p ON p.id=t.project_id "
                "WHERE t.id=? AND t.project_id=?", (rid, scope),
            ).fetchone()
            if row:
                target = {"project_id": scope, "domain": row["domain"]}
        elif kind == "quickTask":
            if scope != uid:
                return {"status": "unavailable"}
            kind = "task"
            row = db.execute(
                "SELECT title_zh,title_en FROM tasks WHERE id=? AND owner_id=? AND project_id IS NULL", (rid, uid),
            ).fetchone()
        elif kind in _TASK_DETAIL_KINDS:
            task = _need_task(db, scope, uid, write=True)
            if _saved_task_detail(db, task, uid, kind, rid) is None:
                return {"status": "removed"}
            # Locate the parent without putting a private note or checklist in a global banner.
            kind, rid, row = "task", scope, task
            if task["project_id"] is not None:
                project = db.execute("SELECT domain FROM projects WHERE id=?", (task["project_id"],)).fetchone()
                target = {"project_id": task["project_id"], "domain": project["domain"]}
        elif kind == "timebox":
            _need_task(db, scope, uid)
            row = _saved_timebox(db, uid, scope, rid)
            if row:
                kind, target = "block", {"date": row["date"]}
        elif kind == "meetingLink":
            if scope != uid:
                return {"status": "unavailable"}
            row = db.execute(
                "SELECT title_zh,title_en,target_date FROM booking_links WHERE id=? AND user_id=? AND active=1", (rid, uid),
            ).fetchone()
            if row:
                target = {"date": row["target_date"]}
        elif kind == "block":
            row = db.execute(
                "SELECT title_zh,title_en,date FROM schedule_blocks WHERE id=? AND user_id=?", (rid, uid),
            ).fetchone()
            if row:
                target = {"date": row["date"]}
        elif kind in ("tripItem", "tripTodo"):
            _need_trip(db, scope, uid, write=True)
            row = db.execute(
                ("SELECT title_zh,title_en FROM trip_items WHERE id=? AND project_id=?" if kind == "tripItem"
                 else "SELECT title AS title_zh,title AS title_en FROM trip_todos WHERE id=? AND project_id=?"),
                (rid, scope),
            ).fetchone()
            target = {"project_id": scope}
        elif kind == "expense":
            _need_trip(db, scope, uid, write=True)
            row = db.execute(
                "SELECT title_zh,title_en FROM trip_expenses WHERE id=? AND project_id=?", (rid, scope),
            ).fetchone()
            target = {"project_id": scope}
            linked = db.execute(
                "SELECT e.ledger_id,e.id FROM ledger_entries e JOIN ledgers b ON b.id=e.ledger_id "
                "WHERE e.source_trip_expense_id=? AND b.project_id=?", (rid, scope),
            ).fetchone()
            if linked and ledger.member_book(db, linked["ledger_id"], uid):
                target.update(ledger_id=linked["ledger_id"], entry_id=linked["id"])
        elif kind == "book":
            row = db.execute(
                "SELECT name_zh AS title_zh,name_en AS title_en FROM ledgers WHERE id=? AND owner_id=?", (rid, uid),
            ).fetchone()
            target = {"ledger_id": rid}
        elif kind in ("ledger", "refund"):
            if kind == "refund":
                original = db.execute(
                    "SELECT ledger_id,created_by_user_id FROM ledger_entries WHERE id=?", (scope,),
                ).fetchone()
                if not original:
                    return {"status": "unavailable"}
                book = _need_ledger(db, original["ledger_id"], uid, write=True)
                if uid not in (book["owner_id"], original["created_by_user_id"]):
                    return {"status": "unavailable"}
            else:
                book = _need_ledger(db, scope, uid, write=True)
            row = db.execute(
                "SELECT title_zh,title_en,refund_of FROM ledger_entries "
                "WHERE id=? AND ledger_id=? AND created_by_user_id=?", (rid, book["id"], uid),
            ).fetchone()
            if row and kind == "refund" and row["refund_of"] != scope:
                return {"status": "unavailable"}
            target = {"ledger_id": book["id"], "entry_id": rid}
        else:
            return {"status": "unavailable"}
        if not row:
            return {"status": "removed"}
        return {"status": "saved", "kind": kind, "id": rid, **target,
                "title": {"zh": row["title_zh"], "en": row["title_en"]}}


# ---- tasks ----
@app.post("/api/tasks", status_code=201)
def create_task(body: TaskCreate, ctx=Depends(auth)):
    return _create_task(body, ctx, check_only=False)


@app.post("/api/tasks/receipt")
def create_task_receipt(body: TaskCreate, ctx=Depends(auth)):
    return _create_task(body, ctx, check_only=True)


def _create_task(body: TaskCreate, ctx, *, check_only):
    uid = ctx["user"]["id"]
    with get_db() as db:
        db.execute("BEGIN" if check_only else "BEGIN IMMEDIATE")
        _need_role(db, body.project_id, uid, write=True)
        receipt = _CreationReceipt(db, uid, "task", body.project_id, body, check_only)
        if check_only or receipt.record_id is not None:
            return {"id": receipt.record_id}
        if body.milestone_id is not None:
            ms = db.execute("SELECT 1 FROM project_milestones WHERE id=? AND project_id=?", (body.milestone_id, body.project_id)).fetchone()
            if not ms:
                raise HTTPException(404, "milestone not found")
        tid = seed.add_task(db, body.project_id, body.title, body.title, "backlog", body.priority, "human", ctx["user"]["username"])
        if body.milestone_id is not None:
            db.execute("UPDATE tasks SET milestone_id=? WHERE id=?", (body.milestone_id, tid))
        receipt.save(db, tid)
    bump()
    return {"id": tid}


@app.patch("/api/tasks/{task_id}")
def patch_task(task_id: int, body: TaskPatch, ctx=Depends(auth)):
    uid = ctx["user"]["id"]
    changes = body.model_dump(exclude_none=True, exclude={"title", "project_id", "milestone_id", "expected_project_id"})
    if body.title is not None:
        changes["title_zh"] = changes["title_en"] = body.title
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        task = _need_task(db, task_id, uid, write=True)
        if "expected_project_id" in body.model_fields_set and task["project_id"] != body.expected_project_id:
            raise HTTPException(409, "task moved to another project")
        eff_project_id = task["project_id"]
        if "project_id" in body.model_fields_set and body.project_id != task["project_id"]:
            if task["owner_id"] != uid:
                raise HTTPException(403, "only the project owner can move the task")
            if body.project_id is None:
                changes["owner_id"] = uid
            else:
                _need_role(db, body.project_id, uid, write=True)
                project = db.execute("SELECT owner_id FROM projects WHERE id=?", (body.project_id,)).fetchone()
                changes["owner_id"] = project["owner_id"]
            changes["project_id"] = body.project_id
            changes["milestone_id"] = None
            eff_project_id = body.project_id
        if "milestone_id" in body.model_fields_set:
            if body.milestone_id is None:
                changes["milestone_id"] = None
            else:
                if eff_project_id is None:
                    raise HTTPException(422, "unassigned task cannot have a milestone")
                ms = db.execute("SELECT 1 FROM project_milestones WHERE id=? AND project_id=?", (body.milestone_id, eff_project_id)).fetchone()
                if not ms:
                    raise HTTPException(404, "milestone not found")
                changes["milestone_id"] = body.milestone_id
        if changes:
            changes["updated_at"] = int(time.time())
            assignments = ", ".join(f"{key}=?" for key in changes)
            db.execute(f"UPDATE tasks SET {assignments} WHERE id=?", (*changes.values(), task_id))
        row = _need_task(db, task_id, uid, write=True)
    if changes:
        bump()
    return _task_row(row)


@app.delete("/api/tasks/{task_id}")
def delete_task(task_id: int, ctx=Depends(auth)):
    uid = ctx["user"]["id"]
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        _need_task(db, task_id, uid, write=True)
        raw_task = db.execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone()
        subtasks = [dict(r) for r in db.execute("SELECT * FROM task_subtasks WHERE task_id=?", (str(task_id),)).fetchall()]
        comments = [dict(r) for r in db.execute("SELECT * FROM task_comments WHERE task_id=?", (str(task_id),)).fetchall()]
        trash_id = trash.archive_item(
            db, user_id=uid, cabin="work", entity_kind="task", original_id=task_id,
            title_zh=raw_task["title_zh"], title_en=raw_task["title_en"],
            subtitle_zh=f"{raw_task['priority']} · {raw_task['status']}",
            subtitle_en=f"{raw_task['priority']} · {raw_task['status']}",
            payload={"task": dict(raw_task), "subtasks": subtasks, "comments": comments,
                     "time_links": trash.snapshot_task_time_links(db, raw_task)},
        )
        db.execute("DELETE FROM tasks WHERE id=?", (task_id,))
    bump()
    return {"ok": True, "trash_id": trash_id}


def _subtask_row(row) -> dict:
    return {**dict(row), "done": bool(row["done"])}


@app.get("/api/tasks/{task_id}/details")
def task_details(task_id: int, ctx=Depends(auth)):
    uid = ctx["user"]["id"]
    with get_db() as db:
        db.execute("BEGIN")
        task = _need_task(db, task_id, uid)
        subtasks = [_subtask_row(row) for row in db.execute(
            "SELECT * FROM task_subtasks WHERE task_id=? AND user_id=? ORDER BY sort_order,created_at,id", (task_id, uid),
        )]
        comments = [dict(row) for row in db.execute(
            "SELECT * FROM task_comments WHERE task_id=? AND user_id=? ORDER BY created_at,id", (task_id, uid),
        )]
    return {"task": _task_row(task), "subtasks": subtasks, "comments": comments}


def _insert_subtasks(db, task_id: int, uid: int, titles: list[str]) -> list[dict]:
    order = db.execute(
        "SELECT COALESCE(MAX(sort_order)+1,0) FROM task_subtasks WHERE task_id=? AND user_id=?", (task_id, uid),
    ).fetchone()[0]
    stamp = schedule.utc_stamp(datetime.now(UTC))
    rows = [{"id": str(uuid4()), "task_id": str(task_id), "user_id": str(uid), "title": title, "done": False,
             "sort_order": order + offset, "created_at": stamp, "updated_at": stamp}
            for offset, title in enumerate(titles)]
    db.executemany(
        "INSERT INTO task_subtasks(id,task_id,user_id,title,done,sort_order,created_at,updated_at) "
        "VALUES(:id,:task_id,:user_id,:title,:done,:sort_order,:created_at,:updated_at)", rows,
    )
    return rows


def _saved_task_detail(db, task, uid, kind, ref):
    saved = json.loads(ref)
    if saved["project"] != task["project_id"]:
        return None
    table = "task_comments" if kind == "taskComment" else "task_subtasks"
    children = []
    for child_id in saved["ids"]:
        child = db.execute(
            f"SELECT * FROM {table} WHERE id=? AND task_id=? AND user_id=?",
            (child_id, task["id"], uid),
        ).fetchone()
        if not child:
            return None
        children.append(dict(child) if kind == "taskComment" else _subtask_row(child))
    if kind == "taskBreakdown":
        return {"id": task["id"], "source": saved["source"], "subtasks": children}
    return children[0]


def _task_detail_attempt(db, uid, task_id, kind, body, check_only):
    task = _need_task(db, task_id, uid, write=True)
    if "expected_project_id" in body.model_fields_set and task["project_id"] != body.expected_project_id:
        raise HTTPException(409, "record moved or removed")
    receipt = _CreationReceipt(db, uid, kind, task_id, body, check_only)
    saved = None
    if receipt.record_id is not None:
        saved = _saved_task_detail(db, task, uid, kind, receipt.record_id)
        if saved is None:
            raise HTTPException(409, "record moved or removed")
    return task, receipt, saved


def _create_task_detail(task_id, body, ctx, *, check_only):
    uid = ctx["user"]["id"]
    kind = "subtask" if isinstance(body, SubtaskCreate) else "taskComment"
    with get_db() as db:
        db.execute("BEGIN" if check_only else "BEGIN IMMEDIATE")
        task, receipt, saved = _task_detail_attempt(db, uid, task_id, kind, body, check_only)
        if check_only or saved is not None:
            return saved
        if kind == "subtask":
            row = _insert_subtasks(db, task_id, uid, [body.title])[0]
        else:
            row = {"id": str(uuid4()), "task_id": str(task_id), "user_id": str(uid), "body": body.body,
                   "author_type": body.author_type, "author_name": body.author_name,
                   "created_at": schedule.utc_stamp(datetime.now(UTC))}
            if body.author_type == "user" and not body.author_name:
                row["author_name"] = ctx["user"]["display_name"]
            db.execute("INSERT INTO task_comments(id,task_id,user_id,author_type,author_name,body,created_at) "
                       "VALUES(:id,:task_id,:user_id,:author_type,:author_name,:body,:created_at)", row)
        receipt.save(db, json.dumps({"project": task["project_id"], "ids": [row["id"]]}))
    bump()
    return row


@app.post("/api/tasks/{task_id}/subtasks", status_code=201)
def create_subtask(task_id: int, body: SubtaskCreate, ctx=Depends(auth)):
    return _create_task_detail(task_id, body, ctx, check_only=False)


@app.post("/api/tasks/{task_id}/subtasks/receipt")
def subtask_receipt(task_id: int, body: SubtaskCreate, ctx=Depends(auth)):
    return _create_task_detail(task_id, body, ctx, check_only=True)


@app.patch("/api/tasks/{task_id}/subtasks/{subtask_id}")
def patch_subtask(task_id: int, subtask_id: str, body: SubtaskPatch, ctx=Depends(auth)):
    uid = ctx["user"]["id"]
    where = "WHERE id=? AND task_id=? AND user_id=?"
    params = (subtask_id, task_id, uid)
    changes = body.model_dump(exclude_none=True)
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        _need_task(db, task_id, uid, write=True)
        if changes:
            changes["updated_at"] = schedule.utc_stamp(datetime.now(UTC))
            assignments = ", ".join(f"{key}=?" for key in changes)
            db.execute(f"UPDATE task_subtasks SET {assignments} {where}", (*changes.values(), *params))
        row = db.execute(f"SELECT * FROM task_subtasks {where}", params).fetchone()
        if not row:
            raise HTTPException(404, "subtask not found")
    if changes:
        bump()
    return _subtask_row(row)


@app.delete("/api/tasks/{task_id}/subtasks/{subtask_id}")
def delete_subtask(task_id: int, subtask_id: str, ctx=Depends(auth)):
    uid = ctx["user"]["id"]
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        _need_task(db, task_id, uid, write=True)
        if not db.execute("DELETE FROM task_subtasks WHERE id=? AND task_id=? AND user_id=?", (subtask_id, task_id, uid)).rowcount:
            raise HTTPException(404, "subtask not found")
    bump()
    return {"ok": True}


@app.post("/api/tasks/{task_id}/ai-subtasks")
def generate_subtasks(task_id: int, body: TaskDetailCreate | None = None, ctx=Depends(auth)):
    body = body or TaskDetailCreate()
    # Coalesce concurrent retries across workers without a DB writer lock during inference.
    key = ("ai-subtasks", ctx["user"]["id"], body.request_id)
    with resumable_upload.upload_lock(key) if body.request_id else nullcontext():
        return _generate_subtasks(task_id, body, ctx)


@app.post("/api/tasks/{task_id}/ai-subtasks/receipt")
def breakdown_receipt(task_id: int, body: TaskDetailCreate, ctx=Depends(auth)):
    with get_db() as db:
        db.execute("BEGIN")
        return _task_detail_attempt(db, ctx["user"]["id"], task_id, "taskBreakdown", body, True)[2]


def _generate_subtasks(task_id, body, ctx):
    uid, lang = ctx["user"]["id"], ctx["user"]["locale"]
    with get_db() as db:
        task, _, saved = _task_detail_attempt(db, uid, task_id, "taskBreakdown", body, False)
        if saved is not None:
            return saved
        original_project = task["project_id"]
        title, notes = task[f"title_{lang}"], task["notes_md"]
        forge = db.execute("SELECT * FROM personal_agents WHERE user_id=? AND slug='forge'", (uid,)).fetchone()
        live = llm.try_live_subtasks(db, uid, forge, title, notes, lang)
        if live:
            llm.record_usage(db, uid, "forge", live["model"], "task_breakdown", live["prompt_tokens"], live["completion_tokens"], title,
                             receipt=live)
    titles = live["titles"] if live else None
    source = "live" if titles else "local"
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        task, receipt, saved = _task_detail_attempt(db, uid, task_id, "taskBreakdown", body, False)
        if saved is not None:
            return saved
        if (task[f"title_{lang}"], task["notes_md"], task["project_id"]) != (title, notes, original_project):
            raise HTTPException(409, "task changed during breakdown")
        if titles is None:
            titles = llm.local_subtasks(title, notes, lang)
        existing = {row[0].casefold() for row in db.execute(
            "SELECT title FROM task_subtasks WHERE task_id=? AND user_id=?", (task_id, uid),
        )}
        additions = []
        for candidate in titles:
            if candidate.casefold() not in existing:
                additions.append(candidate)
                existing.add(candidate.casefold())
        rows = _insert_subtasks(db, task_id, uid, additions)
        receipt.save(db, json.dumps({"project": original_project, "ids": [r["id"] for r in rows], "source": source}))
    if rows or live:
        bump()
    return {"subtasks": rows, "source": source, **({"id": task_id} if body.request_id else {})}


@app.post("/api/tasks/{task_id}/comments", status_code=201)
def create_task_comment(task_id: int, body: TaskCommentCreate, ctx=Depends(auth)):
    return _create_task_detail(task_id, body, ctx, check_only=False)


@app.post("/api/tasks/{task_id}/comments/receipt")
def task_comment_receipt(task_id: int, body: TaskCommentCreate, ctx=Depends(auth)):
    return _create_task_detail(task_id, body, ctx, check_only=True)


@app.delete("/api/tasks/{task_id}/comments/{comment_id}")
def delete_task_comment(task_id: int, comment_id: str, ctx=Depends(auth)):
    uid = ctx["user"]["id"]
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        _need_task(db, task_id, uid, write=True)
        if not db.execute("DELETE FROM task_comments WHERE id=? AND task_id=? AND user_id=?", (comment_id, task_id, uid)).rowcount:
            raise HTTPException(404, "comment not found")
    bump()
    return {"ok": True}


# ---- trips ----
def _need_trip(db, project_id: int, uid: int, *, write: bool = False, owner: bool = False):
    role = _need_role(db, project_id, uid, write=write)
    project = db.execute("SELECT * FROM projects WHERE id=?", (project_id,)).fetchone()
    if project is None:
        raise HTTPException(404, "project not found")
    if project["domain"] != "trip":
        raise HTTPException(422, "not a trip")
    if owner and (role != "owner" or project["owner_id"] != uid):
        raise HTTPException(403, "only the trip owner can manage share links")
    return project


def _active_trip_share(row, now: datetime) -> bool:
    if row is None or row["revoked"]:
        return False
    if row["expires_at"] is None:
        return True
    try:
        expires = datetime.fromisoformat(row["expires_at"])
    except (TypeError, ValueError):
        return False
    return (expires if expires.tzinfo else expires.replace(tzinfo=UTC)) > now


class TripPassCreateReq(Body):
    include_details: bool = False


def _find_active_trip_share(db, project_id: int, uid: int, include_details: bool, now: datetime):
    links = db.execute(
        "SELECT token, created_at, expires_at, revoked FROM trip_shares "
        "WHERE trip_id=? AND user_id=? AND revoked=0 AND include_details=? ORDER BY created_at DESC",
        (project_id, uid, int(include_details)),
    )
    return next((row for row in links if _active_trip_share(row, now)), None)


@app.get("/api/trips/{project_id}/share")
def get_trip_share(project_id: int, ctx=Depends(auth)):
    uid = ctx["user"]["id"]
    with get_db() as db:
        db.execute("BEGIN")
        _need_trip(db, project_id, uid, owner=True)
        active = _find_active_trip_share(db, project_id, uid, True, datetime.now(UTC))
    return JSONResponse(
        {"share_path": f"/?trip={active['token']}" if active else ""},
        headers={"Cache-Control": "no-store"},
    )


@app.post("/api/trips/{project_id}/share")
def create_trip_share(project_id: int, body: TripPassCreateReq | None = None, ctx=Depends(auth)):
    uid = ctx["user"]["id"]
    include_details = body.include_details if body is not None else False
    now = datetime.now(UTC)
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        _need_trip(db, project_id, uid, owner=True)
        active = _find_active_trip_share(db, project_id, uid, include_details, now)
        if active is not None:
            token, created_at = active["token"], active["created_at"]
        else:
            token, created_at = secrets.token_urlsafe(24), now.isoformat()
            db.execute(
                "INSERT INTO trip_shares(id,trip_id,user_id,token,created_at,include_details) VALUES(?,?,?,?,?,?)",
                (uuid4().hex, project_id, uid, token, created_at, int(include_details)),
            )
    return JSONResponse(
        {"token": token, "share_path": f"/?trip={token}", "created_at": created_at},
        headers={"Cache-Control": "no-store"},
    )


@app.delete("/api/trips/{project_id}/share")
def revoke_trip_share(project_id: int, ctx=Depends(auth)):
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        _need_trip(db, project_id, ctx["user"]["id"], owner=True)
        db.execute("UPDATE trip_shares SET revoked=1 WHERE trip_id=? AND revoked=0", (project_id,))
    return {"ok": True}


_PASS_PRIVATE_TEXT = re.compile(
    r"@|https?://|mailto:|\bwww\.|"
    r"\b(?:password|passcode|access code|api key|pin|account|passport|credit card|card number|"
    r"pnr|price|cost|budget|paid|vault|secret|token|id)\b|"
    r"\b(?:booking|reservation|confirmation|ticket|order|document|seat|room)\s*"
    r"(?:(?:reference|no\.?|number|code)\b|#|:\s*[A-Z\d-]*\d)|"
    r"口令|密码|密钥|账号|账户|护照号|证件号|银行卡|确认号|预订号|订单号|座位号|房间号|价格|预算|已付款|"
    r"[¥$€£]|\b(?:CNY|JPY|USD|EUR|GBP|CAD|AUD|HKD|SGD)\b|\d[\d,.]*\s*(?:元|日元|美元|欧元)|"
    r"\b[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}\b|\b\d{6,}\b",
    re.IGNORECASE,
)


def _pass_text(value: str, private_reference: str = "") -> str:
    if private_reference:
        reference = unicodedata.normalize("NFKC", private_reference).strip().lstrip("#")
        if reference:
            pattern = r"(?<![A-Z0-9])#?" + re.escape(reference) + r"(?![A-Z0-9])"
            value = re.sub(pattern, "", unicodedata.normalize("NFKC", value), flags=re.IGNORECASE)
    return " · ".join(
        part.strip() for part in re.split(r"[\r\n·|;；]+", value)
        if part.strip() and not _PASS_PRIVATE_TEXT.search(unicodedata.normalize("NFKC", part))
    )


def _pass_bilingual(row, prefix: str, private_reference: str = "") -> dict:
    return {lang: _pass_text(row[f"{prefix}_{lang}"], private_reference) for lang in ("zh", "en")}


@app.get("/api/public/trip/{token}")
def public_trip_pass(token: str):
    with get_db() as db:
        db.execute("BEGIN")
        link = db.execute(
            "SELECT s.* FROM trip_shares s JOIN users u ON u.id=s.user_id WHERE s.token=? AND u.is_active=1",
            (token,),
        ).fetchone()
        if not _active_trip_share(link, datetime.now(UTC)):
            raise HTTPException(404, "trip pass not found", headers=PUBLIC_LINK_HEADERS)
        project = db.execute(
            "SELECT name_zh,name_en,destination_zh,destination_en,start_date,end_date,status,companions_json FROM projects "
            "WHERE id=? AND owner_id=? AND domain='trip'", (link["trip_id"], link["user_id"]),
        ).fetchone()
        if project is None:
            raise HTTPException(404, "trip pass not found", headers=PUBLIC_LINK_HEADERS)
        items = db.execute(
            "SELECT kind,day_index,end_day,start_time,end_time,day_offset,origin_tz,dest_tz,"
            "title_zh,title_en,meta_zh,meta_en,code_badge,address,travelers_json FROM trip_items "
            "WHERE project_id=? AND kind IN ('transit','stay','activity') ORDER BY day_index,start_time,id",
            (link["trip_id"],),
        ).fetchall()
        roster = _trip_traveler_roster(db, link["trip_id"], project) if link["include_details"] else []

    destination = _pass_bilingual(project, "destination")
    empty_text = {"zh": "", "en": ""}
    start_date, end_date = (_trip_item_date(project[key], 1) for key in ("start_date", "end_date"))
    public_items = []
    for item in items:
        title = _pass_bilingual(item, "title", item["code_badge"])
        if item["kind"] == "transit" and trip_status.is_rail(item):
            location = empty_text
        elif item["kind"] == "transit":
            routes = re.findall(r"(?<![A-Z0-9])[A-Z]{3}(?![A-Z0-9])", title["en"] or title["zh"])
            airports = " → ".join(dict.fromkeys(code for code in routes if code in travel.AIRPORTS))
            location = {"zh": airports, "en": airports}
        else:
            location = trip_pass.verified_city(item["address"], title) if link["include_details"] else empty_text
        item_date = _trip_item_date(project["start_date"], item["day_index"])
        local_time = item["start_time"] if re.fullmatch(TIME_RE, item["start_time"]) else ""
        public_items.append({"title": title, "kind": item["kind"], "date": item_date.isoformat() if item_date else "",
                             "time": local_time, "location": location, "notes": empty_text})
    status = project["status"] if project["status"] in {"active", "planned", "completed", "archived"} else ""
    payload = {
        "trip": {"title": _pass_bilingual(project, "name"), "destination": destination,
                 "start_date": start_date.isoformat() if start_date else "",
                 "end_date": end_date.isoformat() if end_date else "",
                 "status": status, "summary": empty_text},
        "items": public_items,
    }
    if link["include_details"]:
        trip_pass.add_details(payload, items, roster)
    return JSONResponse(payload, headers=PUBLIC_LINK_HEADERS)


def _trip_traveler_roster(db, project_id: int, project_row) -> list[dict]:
    members = [
        dict(r) for r in db.execute(
            "SELECT u.username, u.display_name, m.role FROM project_members m "
            "JOIN users u ON u.id=m.user_id WHERE m.project_id=? ORDER BY m.joined_at, u.id",
            (project_id,),
        ).fetchall()
    ]
    comp_raw = project_row["companions_json"] if "companions_json" in project_row.keys() else "[]"
    return travel.merge_trip_travelers(members, comp_raw)


def _trip_guest_codes(secret, project_id, token, keys):
    """The public token alone must not let a reader test guesses at account names."""
    scope = hmac.digest(secret, f"{project_id}:{token}".encode(), "sha256")
    codes = {key: base64.b32encode(hmac.digest(scope, key.encode(), "sha256")).decode().rstrip("=")
             for key in keys}
    # Extend both colliding codes so neither inherits another guest's short code.
    prefixes = Counter(code[:6] for code in codes.values())
    return {key: "#" + code[:6 if prefixes[code[:6]] == 1 else 12] for key, code in codes.items()}


def _trip_expense_names(db, project_id, roster, items, token):
    travelers = [
        {"member_key": m["username"], "display_name": m["display_name"],
         "is_virtual": bool(m.get("is_external")), "id": index}
        for index, m in enumerate(roster, 1)
    ]
    # First appearance determines row order only. Deleting a charge or issuing a
    # refund must never move its guest's label onto someone else's balance.
    visible = {p["member_key"] for p in travelers}
    guests = dict.fromkeys(key for item in reversed(items)
                           for key in (item["payer"], *item["beneficiaries"]) if key not in visible)
    participants = []
    if guests:
        secret = ops.get_setting(db, "trip_expense_alias_secret")
        if not secret:
            raise HTTPException(503, "Expense summary unavailable", headers=PUBLIC_LINK_HEADERS)
        codes = _trip_guest_codes(secret.encode(), project_id, token, guests)
        # Reserve anonymous labels before matching any user-controlled profile.
        participants.extend({"member_key": key, "display_name": code, "is_virtual": True, "id": 0}
                            for key, code in codes.items())
    participants.extend(travelers)
    # Protect logins even while their only expense is in the trash. Never add
    # unrelated book guests or departed accounts to the published roster.
    published = [p["member_key"] for p in travelers] + list(guests)
    known = db.execute(
        "SELECT p.member_key FROM ledger_participants p JOIN ledgers l ON l.id=p.ledger_id WHERE l.project_id=? "
        "UNION SELECT r.member_key FROM ledger_retired_keys r JOIN ledgers l ON l.id=r.ledger_id WHERE l.project_id=?",
        (project_id, project_id),
    )
    participants.extend({"member_key": key, "display_name": "", "is_virtual": True, "id": 0}
                        for key, in known if key not in visible and key not in guests)
    names = ledger_reports.public_participant_names(participants, {})
    return {key: names[key] for key in published}


def _public_expense_data(db, project, token=""):
    """Share the original expense split only. Private transfers belong to reviewed ledger reports."""
    roster = _trip_traveler_roster(db, project["id"], project)
    rows = ledger.trip_expense_rows(db, project["id"])
    members = ledger.trip_expense_members(db, project["id"], roster, rows)
    summary = travel.summarize_expenses(rows, members)
    names = _trip_expense_names(db, project["id"], roster, summary["items"], token)
    return {"title": {"zh": project["name_zh"], "en": project["name_en"]},
               "total_cny": summary["total_cny"],
               **({"pending_cny": summary["pending_cny"]} if summary.get("pending_cny") else {}),
               "people": [{"name": name, "paid_cny": summary["paid_cny"][key],
                           "owed_cny": summary["owed_cny"][key], "balance_cny": summary["balance_cny"][key]}
                          for key, name in names.items()],
               "settlements": [{"from_user": names[item["from_user"]],
                                "to_user": names[item["to_user"]],
                                "amount_cny": item["amount_cny"]} for item in summary["settlements"]]}


def _expense_share_version(token):
    return token_hash("trip-expense-link:" + token_hash(token)) if token else ""


def _expense_share_state(db, project, token):
    return {"preview": _public_expense_data(db, project, token),
            "share_path": f"/?trip_expenses={token}" if token else "",
            "version": _expense_share_version(token)}


@app.get("/api/trips/{project_id}/expense-summary-share")
def get_expense_summary_share(project_id: int, ctx=Depends(auth)):
    uid = ctx["user"]["id"]
    with get_db() as db:
        db.execute("BEGIN")
        project = _need_trip(db, project_id, uid, owner=True)
        row = db.execute("SELECT token FROM trip_expense_shares WHERE trip_id=? AND owner_id=?", (project_id, uid)).fetchone()
        result = _expense_share_state(db, project, row["token"] if row else "")
    return JSONResponse(result, headers=PUBLIC_LINK_HEADERS)


@app.post("/api/trips/{project_id}/expense-summary-share")
def create_expense_summary_share(project_id: int, ctx=Depends(auth)):
    uid = ctx["user"]["id"]
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        project = _need_trip(db, project_id, uid, owner=True)
        row = db.execute("SELECT token FROM trip_expense_shares WHERE trip_id=? AND owner_id=?", (project_id, uid)).fetchone()
        token = row["token"] if row else secrets.token_urlsafe(24)
        if not row:
            db.execute("INSERT INTO trip_expense_shares(trip_id,owner_id,token) VALUES(?,?,?)", (project_id, uid, token))
        result = _expense_share_state(db, project, token)
    return JSONResponse(result, headers=PUBLIC_LINK_HEADERS)


@app.delete("/api/trips/{project_id}/expense-summary-share")
def revoke_expense_summary_share(project_id: int, ctx=Depends(auth), version: str | None = None):
    uid = ctx["user"]["id"]
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        project = _need_trip(db, project_id, uid, owner=True)
        if version is not None:
            row = db.execute("SELECT token FROM trip_expense_shares WHERE trip_id=? AND owner_id=?",
                             (project_id, uid)).fetchone()
            if not row or version != _expense_share_version(row["token"]):
                raise HTTPException(409, "Trip expense link changed", headers=PUBLIC_LINK_HEADERS)
        db.execute("DELETE FROM trip_expense_shares WHERE trip_id=? AND owner_id=?", (project_id, uid))
        # Allow revocation even if the installation cannot issue guest aliases.
        preview = _public_expense_data(db, project) if ops.get_setting(db, "trip_expense_alias_secret") else None
    return JSONResponse({"ok": True, "preview": preview}, headers=PUBLIC_LINK_HEADERS)


@app.get("/api/public/trip-expense-summary/{token}")
def public_expense_summary(token: str):
    with get_db() as db:
        db.execute("BEGIN")
        project = db.execute(
            "SELECT p.* FROM trip_expense_shares s JOIN projects p ON p.id=s.trip_id "
            "JOIN users u ON u.id=s.owner_id WHERE s.token=? AND p.owner_id=s.owner_id AND u.is_active=1", (token,),
        ).fetchone()
        if not project:
            raise HTTPException(404, "shared summary not found", headers=PUBLIC_LINK_HEADERS)
        payload = _public_expense_data(db, project, token)
    return JSONResponse(payload, headers=PUBLIC_LINK_HEADERS)


def _trip_has_personal_tracks(db, project_id: int) -> bool:
    row = db.execute(
        "SELECT 1 FROM trip_items WHERE project_id=? AND kind!='checklist' "
        "AND travelers_json NOT IN ('', '[]') LIMIT 1",
        (project_id,),
    ).fetchone()
    return row is not None


def _checked_travelers(explicit, roster, *, existing=()):
    allowed = {person["username"] for person in roster}
    # An unrelated edit may retain a historic assignment, never add one.
    selected = travel.selected_travelers(explicit, allowed | set(existing))
    if selected is None:
        raise HTTPException(422, "selected traveler is not on this trip")
    return selected


def _resolve_item_travelers(
    explicit: list[str] | None,
    kind: str,
    actor_key: str,
    roster: list[dict],
    *,
    has_personal_tracks: bool = False,
) -> list[str]:
    if explicit is not None:
        return _checked_travelers(explicit, roster)
    if kind == "transit" and len(roster) >= 2 and has_personal_tracks and actor_key:
        return _checked_travelers([actor_key], roster)
    return []


def _participant_name(value: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", value).casefold().split())


@app.post("/api/trips/{project_id}/companions", status_code=201)
def add_trip_companion(project_id: int, body: TripCompanionCreateReq, ctx=Depends(auth)):
    uid = ctx["user"]["id"]
    dname = body.display_name.strip()
    handle = body.handle.strip()
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        project = _need_trip(db, project_id, uid, write=True)
        _check_project_members(project, body.members_version)
        members = [
            dict(r) for r in db.execute(
                "SELECT u.username, u.display_name, m.role FROM project_members m "
                "JOIN users u ON u.id=m.user_id WHERE m.project_id=? ORDER BY m.joined_at, u.id",
                (project_id,),
            ).fetchall()
        ]
        existing_comps = travel.parse_companions_json(project["companions_json"], include_guest_ids=True)
        if not dname:
            raise HTTPException(422, "display name required")
        private_handle = connections.clean_handle(body.save_contact_handle)
        if private_handle and project["owner_id"] != uid:
            raise HTTPException(403, "only the owner can save a contact while inviting")
        member_keys = {travel.normalize_traveler_id(m["username"]) for m in members}
        comp_keys = {c["username"] for c in existing_comps}
        base_key = travel.normalize_traveler_id(handle or dname) or "companion"
        if base_key.startswith((trip_members.FORMER_PREFIX, trip_members.PENDING_PREFIX)):
            raise HTTPException(409, "traveler already in trip, choose a distinct name")
        cand = base_key
        book = db.execute("SELECT id FROM ledgers WHERE project_id=?", (project_id,)).fetchone()
        if body.require_new or private_handle:
            # A linked ledger may already have a guest who isn't on the trip.
            # Don't create a second, indistinguishable person or adopt their expenses.
            roster = members + existing_comps
            if book:
                roster += ledger.active_participants(db, book["id"])
            taken = any(_participant_name(dname) in (_participant_name(person["display_name"]),
                                                      _participant_name(person.get("member_key") or person.get("username", "")))
                        for person in roster)
            if taken or cand in member_keys or cand in comp_keys:
                raise HTTPException(409, "traveler already in trip, choose a distinct name")
        if cand not in member_keys and cand not in comp_keys:
            if book:
                ledger.freeze_implicit_shares(db, book["id"])
                taken_keys = ledger.reserved_keys(db, book["id"])
                if cand in taken_keys:
                    cand = ledger.make_member_key(cand, taken_keys | comp_keys | member_keys)
            if private_handle and not db.execute(
                "SELECT 1 FROM network_contacts WHERE owner_id=? AND lower(handle)=lower(?)",
                (uid, private_handle),
            ).fetchone():
                connections.create_external_contact(db, uid, display_name=dname, handle=private_handle,
                                                    circle="travel", timezone=project["timezone"])
            new_comp = {
                "username": cand,
                "display_name": dname,
                "handle": handle or f"@{cand}",
                "role": "companion",
                "is_external": True,
                "guest_id": secrets.token_hex(16),
            }
            existing_comps.append(new_comp)
            db.execute(
                "UPDATE projects SET companions_json=?, updated_at=? WHERE id=?",
                (json.dumps(existing_comps, ensure_ascii=False), int(time.time()), project_id),
            )
            ledger.ensure_trip_ledger(db, project_id, uid)
        else:
            new_comp = next(
                (c for c in existing_comps if c["username"] == cand),
                {"username": cand, "display_name": dname, "handle": handle or f"@{cand}", "role": "editor", "is_external": False},
            )
        travelers = travel.merge_trip_travelers(members, existing_comps, include_guest_ids=True)
    bump()
    return {"companion": new_comp, "companions": existing_comps, "travelers": travelers}


@app.delete("/api/trips/{project_id}/companions/{companion_key}")
def remove_trip_companion(project_id: int, companion_key: str, ctx=Depends(auth), members_version: str | None = None):
    uid = ctx["user"]["id"]
    target = travel.normalize_traveler_id(companion_key)
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        project = _need_trip(db, project_id, uid, write=True)
        _check_project_members(project, members_version)
        existing_comps = travel.parse_companions_json(project["companions_json"], include_guest_ids=True)
        next_comps = [c for c in existing_comps if c["username"] != target]
        if len(next_comps) == len(existing_comps):
            raise HTTPException(404, "companion not found")
        book = db.execute("SELECT id FROM ledgers WHERE project_id=?", (project_id,)).fetchone()
        if book:
            ledger.freeze_implicit_shares(db, book["id"])
            db.execute("DELETE FROM ledger_participants WHERE ledger_id=? AND member_key=? "
                       "AND is_virtual=1 AND user_id IS NULL", (book["id"], target))
        db.execute(
            "UPDATE projects SET companions_json=?, updated_at=? WHERE id=?",
            (json.dumps(next_comps, ensure_ascii=False), int(time.time()), project_id),
        )
        trip_members.retire_companion(db, project_id, target)
        members = [
            dict(r) for r in db.execute(
                "SELECT u.username, u.display_name, m.role FROM project_members m "
                "JOIN users u ON u.id=m.user_id WHERE m.project_id=? ORDER BY m.joined_at, u.id",
                (project_id,),
            ).fetchall()
        ]
        travelers = travel.merge_trip_travelers(members, next_comps, include_guest_ids=True)
    bump()
    return {"ok": True, "companions": next_comps, "travelers": travelers}


def _merge_flight_key(row, day, travelers):
    # Only collapse fully identified, same-passenger bookings on the same local calendar day.
    if (row["kind"] != "transit" or not travelers or not row["code_badge"].strip()
            or not row["start_time"] or not row["end_time"]):
        return None
    return (tuple(sorted(travelers)), day, row["code_badge"].strip().upper(), row["title_zh"], row["title_en"],
            row["start_time"], row["end_time"], row["origin_tz"], row["dest_tz"], row["day_offset"],
            row["meta_zh"], row["meta_en"])


@app.post("/api/trips/{project_id}/merge")
def merge_trip_into(project_id: int, body: TripMergeReq, ctx=Depends(auth)):
    """Fold the caller's own trip into a shared trip as their personal track (flights tagged to them)."""
    uid = ctx["user"]["id"]
    uname = ctx["user"]["username"]
    if body.source_trip_id == project_id:
        raise HTTPException(422, "cannot merge a trip into itself")
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        target = _need_trip(db, project_id, uid, write=True)
        source = _need_trip(db, body.source_trip_id, uid, write=True)
        if int(source["owner_id"]) != int(uid):
            raise HTTPException(403, "only the owner of the source trip can merge it")
        roster = _trip_traveler_roster(db, project_id, target)
        roster_keys = {tv["username"] for tv in roster}
        me_key = travel.normalize_traveler_id(uname)
        personal = [me_key] if me_key in roster_keys and len(roster_keys) >= 2 else []
        offset = trip_calendar.align_for_merge(db, target, source)
        existing_flights = {}
        if source["start_date"] and target["start_date"]:
            for row in db.execute("SELECT * FROM trip_items WHERE project_id=? AND kind='transit'", (project_id,)):
                key = _merge_flight_key(row, row["day_index"], travel.parse_travelers_json(row["travelers_json"]))
                if key:
                    existing_flights[key] = row["id"]

        moved_items = skipped_dupes = 0
        for r in db.execute("SELECT * FROM trip_items WHERE project_id=?", (source["id"],)).fetchall():
            if r["kind"] == "checklist":
                db.execute(
                    "UPDATE trip_items SET project_id=?, packing_user_id=COALESCE(packing_user_id, ?) WHERE id=?",
                    (project_id, uid, r["id"]),
                )
                moved_items += 1
                continue
            new_day = r["day_index"] + offset
            cur_trav = travel.parse_travelers_json(r["travelers_json"])
            if set(cur_trav) - roster_keys:
                raise trip_calendar.TripCalendarError("Add the source booking’s travelers to the destination trip before merging.")
            if not cur_trav:
                cur_trav = personal if (r["kind"] == "transit" or not body.stays_shared) else []
            key = _merge_flight_key(r, new_day, cur_trav)
            if key and key in existing_flights:
                voucher_links.remap_item(db, r["id"], existing_flights[key])
                db.execute("DELETE FROM trip_items WHERE id=?", (r["id"],))
                skipped_dupes += 1
                continue
            end_day = int(r["end_day"] or 0)
            db.execute(
                "UPDATE trip_items SET project_id=?, day_index=?, end_day=?, travelers_json=? WHERE id=?",
                (project_id, new_day, end_day + offset if end_day else 0, json.dumps(cur_trav, ensure_ascii=False), r["id"]),
            )
            moved_items += 1

        # Equal bytes can have different uploaders, visibility or item associations. Move each record intact.
        moved_docs = db.execute("UPDATE trip_documents SET project_id=? WHERE project_id=?", (project_id, source["id"])).rowcount
        voucher_links.move_project(db, source["id"], project_id)
        db.execute("INSERT OR IGNORE INTO chat_trip_archives(attachment_id,project_id,document_id) "
                   "SELECT ar.attachment_id, ?, ar.document_id FROM chat_trip_archives ar "
                   "JOIN trip_documents d ON d.id=ar.document_id AND d.project_id=? WHERE ar.project_id=?",
                   (project_id, project_id, source["id"]))
        moved_todos = db.execute("UPDATE trip_todos SET project_id=? WHERE project_id=?", (project_id, source["id"])).rowcount
        try:
            ledger.merge_trip_expenses(db, source["id"], project_id, uid)
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from None
        src_memo = (source["trip_memo_md"] or "").strip() if "trip_memo_md" in source.keys() else ""
        if src_memo:
            tgt_memo = (target["trip_memo_md"] or "").strip()
            label = ctx["user"]["display_name"] or uname
            merged_memo = f"{tgt_memo}\n\n### {label} · {source['name_zh']}\n{src_memo}".strip()[:16000]
            db.execute("UPDATE projects SET trip_memo_md=?, trip_memo_updated_by=?, trip_memo_updated_at=? WHERE id=?",
                       (merged_memo, label, int(time.time()), project_id))

        trash_id = None
        if body.delete_source:
            members = [dict(r) for r in db.execute("SELECT * FROM project_members WHERE project_id=?", (source["id"],)).fetchall()]
            trash_id = trash.archive_item(
                db, user_id=uid, cabin="trips", entity_kind="trip", original_id=source["id"],
                title_zh=source["name_zh"], title_en=source["name_en"],
                subtitle_zh=f"已合并至「{target['name_zh']}」", subtitle_en=f"Merged into {target['name_en']}",
                payload={"project": dict(source), "members": members, "trip_items": [], "trip_expenses": []},
            )
            db.execute("DELETE FROM projects WHERE id=?", (source["id"],))
        db.execute("UPDATE projects SET updated_at=? WHERE id=?", (int(time.time()), project_id))
    bump()
    return {
        "ok": True, "moved_items": moved_items, "skipped_duplicates": skipped_dupes,
        "moved_documents": moved_docs, "moved_todos": moved_todos, "trash_id": trash_id,
    }


def _trip_packing(db, project, uid: int):
    return db.execute(
        "SELECT * FROM trip_items WHERE project_id=? AND kind='checklist' "
        "AND COALESCE(packing_user_id,?)=? ORDER BY id",
        (project["id"], project["owner_id"], uid),
    ).fetchall()


@app.post("/api/trips/{project_id}/packing/generate")
def generate_trip_packing(project_id: int, ctx=Depends(auth)):
    user = ctx["user"]
    uid = user["id"]
    with get_db() as db:
        project = dict(_need_trip(db, project_id, uid, write=True))
        existing = [{key: row[key] for key in ("title_zh", "title_en")} for row in _trip_packing(db, project, uid)[:60]]
        agent = db.execute("SELECT * FROM personal_agents WHERE user_id=? AND slug='roam'", (uid,)).fetchone()
        itinerary = travel.packing_context(project, _today(user), user["home_timezone"])
        live = llm.try_live_packing(db, uid, agent, itinerary, existing)

    suggestions = live["items"] if live and live["items"] else travel.local_packing(itinerary)
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        project = _need_trip(db, project_id, uid, write=True)
        current = _trip_packing(db, project, uid)
        seen = {travel.packing_title_key(row[key]) for row in current for key in ("title_zh", "title_en") if row[key]}
        added = 0
        for item in suggestions:
            titles = {travel.packing_title_key(item[key]) for key in ("title_zh", "title_en")}
            if seen & titles:
                continue
            quantity = f"×{item['quantity']}" if item["quantity"] > 1 else ""
            db.execute(
                "INSERT INTO trip_items(project_id, kind, day_index, title_zh, title_en, meta_zh, meta_en, "
                "packing_category, packing_user_id, packing_scope, created_at) VALUES(?, 'checklist', 0, ?, ?, ?, ?, ?, ?, 'personal', ?)",
                (project_id, item["title_zh"], item["title_en"], quantity, quantity, item["category"], uid, int(time.time())),
            )
            seen.update(titles)
            added += 1
        if live:
            llm.record_usage(db, uid, "roam", live["model"], "trip_packing",
                             live["prompt_tokens"], live["completion_tokens"], "Smart packing",
                             receipt=live)
        packed = [_trip_row(row, project, user["home_timezone"]) for row in _trip_packing(db, project, uid)]
    if added or live:
        bump()
    return {"items": packed, "added": added}


def _validate_booking_times(project, draft):
    if draft["kind"] != "transit" or not draft.get("start_time") or not draft.get("end_time"):
        return
    # Explicit booking dates can precede the current group window. Validate
    # against the actual local day, before deduplication or extending the trip.
    day = draft.get("date")
    trip_status.scheduled_transit(
        {"start_date": day or project["start_date"]},
        {**draft, "day_index": 1 if day else max(1, draft.get("day_index") or 1),
         "day_offset": draft.get("day_offset") or 0, "origin_tz": draft.get("origin_tz") or "",
         "dest_tz": draft.get("dest_tz") or "", "title_zh": draft.get("title_zh") or draft.get("title", ""),
         "title_en": draft.get("title_en", ""), "meta_zh": draft.get("meta_zh") or draft.get("meta", "")},
        validate=True,
    )


@app.post("/api/trips/{project_id}/items", status_code=201)
def add_trip_item(project_id: int, body: TripItemCreate, ctx=Depends(auth)):
    return _add_trip_item(project_id, body, ctx, check_only=False)


@app.post("/api/trips/{project_id}/items/receipt")
def add_trip_item_receipt(project_id: int, body: TripItemCreate, ctx=Depends(auth)):
    return _add_trip_item(project_id, body, ctx, check_only=True)


def _add_trip_item(project_id, body, ctx, *, check_only):
    uid = ctx["user"]["id"]
    uname = ctx["user"]["username"]
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        project = _need_trip(db, project_id, uid, write=True)
        receipt = _CreationReceipt(db, uid, "tripItem", project_id, body, check_only)
        if receipt.record_id or check_only:
            return {"id": receipt.record_id} if receipt.record_id else None
        _check_project_members(project, body.members_version)
        roster = _trip_traveler_roster(db, project_id, project)
        has_split = _trip_has_personal_tracks(db, project_id)
        day = 0 if body.kind == "checklist" else max(body.day_index, 1)
        end_day = max(0, body.end_day) if body.kind == "stay" else 0
        travelers = [] if body.kind == "checklist" else _resolve_item_travelers(body.travelers, body.kind, uname, roster, has_personal_tracks=has_split)
        scope = body.packing_scope if body.kind == "checklist" else "personal"
        who = (body.assignee.strip() or uname) if body.kind == "checklist" else uname
        _validate_booking_times(project, body.model_dump())
        destination_zone = project["timezone"] if body.kind in ("activity", "stay") else ""
        iid = seed.add_trip_item(
            db, project_id, body.kind, body.title, body.title, day, body.start_time, body.end_time,
            origin_tz=body.origin_tz if body.kind == "transit" else "",
            dest_tz=body.dest_tz if body.kind == "transit" else destination_zone,
            offset=body.day_offset if body.kind == "transit" else 0,
            badge=body.badge.strip(), mz=body.meta.strip(), me=body.meta.strip(),
            who=who, travelers_json=json.dumps(travelers, ensure_ascii=False),
            end_day=end_day, packing_scope=scope, departure_date=body.date,
            address=body.address if "address" in body.model_fields_set else None,
        )
        if body.kind == "checklist":
            db.execute("UPDATE trip_items SET packing_user_id=? WHERE id=?", (uid, iid))
        receipt.save(db, iid)
    bump()
    return {"id": iid}


_TRIP_ITEM_PATCH_COLS = frozenset({
    "checked", "day_index", "end_day", "code_badge", "title_zh", "title_en", "meta_zh", "meta_en",
    "start_time", "end_time", "origin_tz", "dest_tz", "day_offset",
    "travelers_json", "packing_scope", "assignee", "address",
})


@app.patch("/api/trips/items/{item_id}")
def patch_trip_item(item_id: int, body: TripItemPatch, ctx=Depends(auth)):
    uid = ctx["user"]["id"]
    calendar_target = None
    raw = body.model_dump(exclude_none=True)
    changes: dict[str, object] = {}
    for key, value in raw.items():
        if key == "badge":
            changes["code_badge"] = value
        elif key == "title":
            changes["title_zh"] = changes["title_en"] = value
        elif key == "meta":
            changes["meta_zh"] = changes["meta_en"] = value
        elif key in _TRIP_ITEM_PATCH_COLS:
            changes[key] = int(value) if isinstance(value, bool) else value
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        item = db.execute(
            "SELECT t.* FROM trip_items t JOIN projects p ON p.id=t.project_id WHERE t.id=? "
            "AND (t.kind != 'checklist' OR t.packing_scope = 'shared' OR COALESCE(t.packing_user_id,p.owner_id)=?)",
            (item_id, uid),
        ).fetchone()
        if not item:
            raise HTTPException(404, "item not found")
        project = _need_trip(db, item["project_id"], uid, write=True)
        _check_project_members(project, body.members_version)
        if body.travelers is not None:
            selected = _checked_travelers(body.travelers, _trip_traveler_roster(db, item["project_id"], project),
                                          existing=travel.parse_travelers_json(item["travelers_json"]))
            changes["travelers_json"] = json.dumps(selected, ensure_ascii=False)
        if body.base_version is not None and trip_changes.item_version(item, project) != body.base_version:
            raise HTTPException(409, "itinerary changed; compare before saving")
        if body.date and item["kind"] != "checklist":
            old_day = changes.get("day_index", item["day_index"]) if "end_day" in changes else item["day_index"]
            end_day = changes.get("end_day", item["end_day"])
            nights = max(0, end_day - old_day) if end_day else 0
            duration = nights if item["kind"] == "stay" else changes.get("day_offset", item["day_offset"])
            changes["day_index"] = trip_calendar.ensure_trip_date(db, item["project_id"], body.date, duration_days=duration)
            if item["kind"] == "stay" and end_day:
                changes["end_day"] = changes["day_index"] + nights
        for key, value in changes.items():
            if key in _TRIP_ITEM_PATCH_COLS:
                db.execute(f"UPDATE trip_items SET {key}=? WHERE id=?", (value, item_id))
        if item["kind"] != "checklist":
            current = db.execute("SELECT * FROM trip_items WHERE id=?", (item_id,)).fetchone()
            current_project = db.execute("SELECT * FROM projects WHERE id=?", (item["project_id"],)).fetchone()
            if item["kind"] == "transit" and changes.keys() & {
                "day_index", "day_offset", "start_time", "end_time", "origin_tz", "dest_tz", "title_zh", "meta_zh",
            }:
                trip_status.scheduled_transit(current_project, current, validate=True)
            calendar_target = schedule.trip_calendar_target(db, uid, current, current_project)
            if trip_changes.item_version(item, project) != trip_changes.item_version(current, current_project):
                trash.archive_trip_version(db, uid, item, project)
        trip_changes.after_edit(db, item, project)
        saved_version = (trip_changes.item_version(current, current_project) if item["kind"] != "checklist" else None)
    bump()
    return {"ok": True, "calendar_target": calendar_target, "version": saved_version}


@app.delete("/api/trips/items/{item_id}")
def delete_trip_item(item_id: int, ctx=Depends(auth), base_version: str | None = None):
    uid = ctx["user"]["id"]
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        item = db.execute(
            "SELECT t.* FROM trip_items t JOIN projects p ON p.id=t.project_id WHERE t.id=? "
            "AND (t.kind != 'checklist' OR t.packing_scope = 'shared' OR COALESCE(t.packing_user_id,p.owner_id)=?)",
            (item_id, uid),
        ).fetchone()
        if not item:
            raise HTTPException(404, "item not found")
        project = _need_trip(db, item["project_id"], uid, write=True)
        if base_version is not None and base_version != trip_changes.item_version(item, project):
            raise HTTPException(409, "itinerary changed; compare before deleting")
        trash_id = trash.archive_item(
            db, user_id=uid, cabin="trips", entity_kind="trip_item", original_id=item_id,
            title_zh=item["title_zh"], title_en=item["title_en"],
            subtitle_zh=f"Day {item['day_index']} · {item['code_badge'] or item['kind']}",
            subtitle_en=f"Day {item['day_index']} · {item['code_badge'] or item['kind']}",
            payload=trash.snapshot_trip_item(db, item),
        )
        db.execute("DELETE FROM trip_items WHERE id=?", (item_id,))
        trip_changes.after_delete(db, item)
    bump()
    return {"ok": True, "trash_id": trash_id}


def _parse_trip_file_or_text(
    db,
    owner_uid: int,
    project: dict,
    *,
    text: str = "",
    filename: str = "",
    file_data_url: str = "",
    pdf_bytes: bytes | None = None,
    pdf_text: str | None = None,
) -> tuple[list[dict], dict, str]:
    """Parse booking drafts from text, image data URL, or PDF data URL."""
    trip_days = 5
    if project["start_date"] and project["end_date"]:
        try:
            trip_days = max(1, (date.fromisoformat(project["end_date"]) - date.fromisoformat(project["start_date"])).days + 1)
        except ValueError:
            pass
    extracted_pdf_text = ""
    images = [file_data_url] if file_data_url else []
    if pdf_bytes is None and file_data_url.startswith("data:application/pdf"):
        _, pdf_bytes = trip_hub.parse_data_url(file_data_url, "application/pdf")
    if pdf_bytes is not None:
        extracted_pdf_text = pdf_text if pdf_text is not None else trip_hub.extract_pdf_text(pdf_bytes)
        images = trip_hub.extract_pdf_jpegs(pdf_bytes)
    vision_url = images[0] if images else ""
    combined_text = "\n\n".join(part for part in (text.strip(), extracted_pdf_text.strip()) if part).strip()[:10000]
    pdf_flights = agent_documents.text_flights(extracted_pdf_text, project)
    llm.reset_call_diagnostic()
    live = None
    if combined_text or vision_url:
        agent = db.execute("SELECT * FROM personal_agents WHERE user_id=? AND slug='roam'", (owner_uid,)).fetchone()
        live = llm.try_live_booking_parse(
            db,
            owner_uid,
            agent,
            text=combined_text,
            filename=filename,
            image_data_url=vision_url,
            trip=project,
            trip_days=trip_days,
            extra_image_data_urls=tuple(images[1:]),
        )
    engine_meta = llm.last_call_diagnostic()
    if live:
        llm.record_usage(
            db,
            owner_uid,
            "roam",
            live["model"],
            "booking_vision" if vision_url else "booking_parse",
            live["prompt_tokens"],
            live["completion_tokens"],
            "Smart booking import",
            receipt=live,
        )
    drafts = travel.distinct_booking_drafts([*(live["drafts"] if live else []), *pdf_flights])
    if pdf_flights and not live:
        # Printed flight evidence is verified separately. Don't let a flight
        # in a combined PDF suppress dated rail connections on other lines.
        for line in extracted_pdf_text.splitlines():
            if not travel.is_rail_transit(line) or not travel._extract_iso_date_hint(line, project["start_date"]):
                continue
            ride = travel.parse_booking(line, trip_tz=project["timezone"], trip_start=project["start_date"],
                                        trip_days=trip_days, use_gateway=False)
            if ride.get("kind") == "transit" and ride.get("end_time") and trip_status.is_rail(ride):
                drafts.append(ride)
        drafts = travel.distinct_booking_drafts(drafts)
    elif not drafts:
        drafts = travel.distinct_booking_drafts(travel.parse_bookings_local(
            combined_text,
            filename,
            vision_url,
            project["timezone"],
            project["start_date"],
            trip_days,
        ))
    return drafts, engine_meta, extracted_pdf_text


def _booking_drive_version(db, owner_uid):
    row = db.execute("SELECT * FROM user_gdrive_configs WHERE user_id=?", (owner_uid,)).fetchone()
    return trip_hub.gdrive_config_version(row)


def _booking_scope(db, project, visibility):
    # A review made before a trip was shared must not publish an original or
    # its itinerary to new people through a stale confirmation.
    members = db.execute("SELECT user_id FROM project_members WHERE project_id=? ORDER BY user_id",
                         (project["id"],)).fetchall()
    scope = trip_changes.version(trip_changes.project_version(project), project["visibility"], project["owner_id"],
                                 [member[0] for member in members], project["members_version"], project["coop_enabled"],
                                 project["coop_token"] if project["coop_enabled"] else "",
                                 project["coop_passcode_hash"] if project["coop_enabled"] else "")
    # An itinerary may also be visible through a public pass without a
    # change to the membership list. Keep pass credentials out of the reply.
    passes = db.execute(
        "SELECT id,include_details,revoked,expires_at FROM trip_shares "
        "WHERE trip_id=? AND user_id=? AND revoked=0 ORDER BY id", (project["id"], project["owner_id"]),
    )
    now = datetime.now(UTC)
    live = [(row["id"], row["include_details"]) for row in passes if _active_trip_share(row, now)]
    if live:
        scope = trip_changes.version(scope, live)
    if visibility == "shared":
        if project["coop_enabled"] and not project["coop_include_vault"]:
            scope = trip_changes.version(scope, "guest-vault-disabled")
        return trip_changes.version(scope, _booking_drive_version(db, project["owner_id"]))
    return scope


def _direct_receipt(response, key, lookup):
    response.headers["Cache-Control"] = "no-store"
    status = resumable_upload.direct_receipt(key, lookup)
    upload_trace.mark("receipt_processing" if status.get("processing") else
                      "receipt_found" if status["result"] is not None else "receipt_missing")
    return status


@app.put("/api/trips/{project_id}/ingest/stage", status_code=201)
@app.post("/api/trips/{project_id}/ingest/stage/receipt")
@app.post("/api/trips/{project_id}/ingest/stage/resumable")
@app.put("/api/trips/{project_id}/ingest/stage/resumable")
@app.post("/api/trips/{project_id}/ingest/stage/resumable/complete")
async def stage_trip_booking(project_id: int, request: Request, response: Response, ctx=Depends(auth)):
    uid = ctx["user"]["id"]
    await run_in_threadpool(_authorize_trip_upload, project_id, uid)
    body, request_id = _file_upload_metadata(request, BookingStageFile)
    key = (uid, -project_id, request_id)
    mime = body.mime_type.lower().strip()
    if mime == "application/octet-stream":
        mime = ""
    if mime and mime not in trip_hub.ALLOWED_VAULT_MIMES:
        raise HTTPException(422, "unsupported file format")
    limit = trip_hub.MAX_VAULT_IMAGE_BYTES if mime.startswith("image/") else trip_hub.MAX_PDF_BYTES
    direct = request.url.path.endswith("/stage")
    checking = request.url.path.endswith("/receipt")
    if direct:
        raw = await resumable_upload.read_binary(request, limit)
        binding = resumable_upload.UploadBinding.from_bytes(request_id, raw, body.model_dump_json())
    else:
        binding = resumable_upload.UploadBinding.from_request(
            request, request_id, body.model_dump_json(), limit, min_size=1 if checking else resumable_upload.CHUNK_BYTES + 1,
        )

    def authorized():
        with get_db() as db:
            if _session(request, db)["user_id"] != uid:
                raise HTTPException(409, "session changed")
            project = _need_trip(db, project_id, uid, write=True)
            if resumable_upload.check_receipt(db, uid, -project_id, binding):
                raise HTTPException(410, "booking already confirmed")
            return _booking_scope(db, project, body.visibility)

    def lookup():
        authorized()
        return resumable_upload.booking_status(key, binding), body.visibility

    def validate_prefix(chunk):
        resumable_upload.verify_prefix(chunk, mime, binding.size, trip_hub.MAX_PDF_BYTES, trip_hub.MAX_VAULT_IMAGE_BYTES)

    def save(contents, visibility):
        upload_trace.mark("booking_file_received")
        try:
            actual, _ = trip_hub.verify_vault_bytes(contents, mime, body.filename)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        result = resumable_upload.stage_booking(key, binding, body.filename, actual, visibility, authorized(),
                                                contents if direct else None)
        upload_trace.mark("booking_staged")
        return result

    def store():
        with resumable_upload.upload_lock(key):
            validate_prefix(raw)
            previous, visibility = lookup()
            return previous or save(raw, visibility)

    if checking:
        return await run_in_threadpool(_direct_receipt, response, key, lambda: lookup()[0])
    if direct:
        return await run_in_threadpool(store)
    return await resumable_upload.transfer(request, uid, -project_id, binding, lookup, save, validate_prefix, keep=True)


@app.delete("/api/trips/{project_id}/ingest/stage/{stage_id}")
def discard_trip_booking(project_id: int, stage_id: BookingStageId, ctx=Depends(auth)):
    uid = ctx["user"]["id"]
    with resumable_upload.upload_lock((uid, -project_id, stage_id)):
        resumable_upload.discard_booking(uid, project_id, stage_id)
    return {"ok": True}


def _review_file(db, uid, project, stage_id, *, include_bytes=False):
    upload = resumable_upload.booking_review(uid, project["id"], stage_id, include_bytes=include_bytes)
    if upload["trip_version"] != _booking_scope(db, project, upload["visibility"]):
        raise HTTPException(412, "trip changed during booking review")
    return upload


@app.post("/api/trips/{project_id}/ingest/parse")
def parse_trip_booking(project_id: int, body: BookingParseReq, request: Request, ctx=Depends(auth)):
    uid = ctx["user"]["id"]
    if body.image_data_url or body.stage_id:
        _deny_temporary_upload(request)
    if sum(map(bool, (body.vault_doc_id, body.image_data_url, body.stage_id))) > 1:
        raise HTTPException(422, "supply a saved document or a new file, not both")
    if not body.text and not body.image_data_url and not body.vault_doc_id and not body.stage_id:
        raise HTTPException(422, "provide booking text, image, or PDF")
    vault_doc = None
    with _trip_upload_transaction() as (db, track_new_file):
        project = dict(_need_trip(db, project_id, uid, write=True))
        audience_version = _booking_scope(db, project, "private")
        filename, data_url = body.filename, body.image_data_url
        pdf_bytes = pdf_text = None
        if body.stage_id:
            staged = _review_file(db, uid, project, body.stage_id, include_bytes=True)
            filename = staged["filename"]
            if staged["mime"] == "application/pdf":
                pdf_bytes = staged["raw"]
            else:
                data_url = f"data:{staged['mime']};base64,{base64.b64encode(staged['raw']).decode('ascii')}"
        if body.vault_doc_id:
            # A readable shared file does not grant the right to submit someone else's original to recognition.
            row = db.execute("SELECT * FROM trip_documents WHERE id=? AND project_id=? AND uploader_user_id=?",
                             (body.vault_doc_id, project_id, uid)).fetchone()
            if not row:
                raise HTTPException(404, "document not found")
            try:
                raw, _ = trip_hub.read_vault_document_bytes(row)
            except FileNotFoundError as exc:
                raise HTTPException(410, "document file unavailable") from exc
            filename = row["original_name"]
            if row["mime_type"] == "application/pdf":
                pdf_bytes, pdf_text = raw, row["extracted_text"]
            else:
                data_url = f"data:{row['mime_type']};base64,{base64.b64encode(raw).decode('ascii')}"
        if body.stage_id or body.vault_doc_id or body.image_data_url:
            upload_trace.mark("recognition_started")
        drafts, engine_meta, extracted_pdf_text = _parse_trip_file_or_text(
            db,
            uid,
            project,
            text=body.text,
            filename=filename,
            file_data_url=data_url,
            pdf_bytes=pdf_bytes,
            pdf_text=pdf_text,
        )
        if body.stage_id or body.vault_doc_id or body.image_data_url:
            upload_trace.mark("recognition_finished")
        if not db.in_transaction:
            db.execute("BEGIN IMMEDIATE" if body.image_data_url and body.save_to_vault else "BEGIN")
        if _session(request, db)["user_id"] != uid:
            raise HTTPException(409, "session changed")
        current = _need_trip(db, project_id, uid, write=True)
        if _booking_scope(db, current, "private") != audience_version:
            raise HTTPException(412, "trip changed during booking review")
        if body.stage_id:
            _review_file(db, uid, current, body.stage_id)
        if body.vault_doc_id:
            row = db.execute("SELECT * FROM trip_documents WHERE id=? AND project_id=? AND uploader_user_id=?",
                             (body.vault_doc_id, project_id, uid)).fetchone()
            if not row:
                raise HTTPException(404, "document not found")
            vault_doc = _visible_document_links(db, trip_hub.serialize_document(row, db=db), uid)
        if body.image_data_url and body.save_to_vault:
            try:
                declared_mime, raw_bytes = trip_hub.parse_data_url(body.image_data_url)
                mime, ext = trip_hub.verify_vault_bytes(raw_bytes, declared_mime, body.filename)
                first_title = drafts[0]["title_zh"] if drafts else ""
                summary_str = travel.booking_summary(drafts)
                vault_doc = trip_hub.save_vault_document(
                    db,
                    project_id=project_id,
                    raw=raw_bytes,
                    mime_type=mime,
                    ext=ext,
                    original_name=body.filename or f"booking.{ext}",
                    title=first_title or Path(body.filename or f"booking.{ext}").stem,
                    doc_kind=trip_hub.infer_doc_kind(body.filename, extracted_pdf_text or body.text, drafts),
                    uploader_user_id=uid,
                    uploader_name=ctx["user"]["display_name"] or ctx["user"]["username"],
                    extracted_text=extracted_pdf_text,
                    parsed_summary=summary_str, visibility=body.visibility,
                    on_new_file=track_new_file,
                )
                if not _uploaded_file_available(db, project_id, vault_doc["id"]):
                    raise HTTPException(409, "booking file unavailable")
                vault_doc = _visible_document_links(db, vault_doc, uid)
            except ValueError as exc:
                raise HTTPException(422, str(exc)) from exc
    if body.image_data_url and body.save_to_vault:
        bump()
    return {"draft": drafts[0] if drafts else None, "drafts": drafts, "engine": engine_meta,
            "vault_doc": vault_doc, "audience_version": audience_version}


def _uploaded_file_available(db, project_id, doc_id):
    # Content deduplication can return a pre-existing row after a database-only restore.
    row = db.execute("SELECT local_rel_path,byte_size FROM trip_documents WHERE id=? AND project_id=?",
                     (doc_id, project_id)).fetchone()
    return bool(row and trip_hub.vault_document_available(row))


def _visible_document_links(db, doc, uid):
    ids = voucher_links.visible_item_ids(db, doc["project_id"], doc["id"], uid)
    return {**doc, "trip_item_ids": ids, "trip_item_id": ids[0] if ids else None}


def _requested_document_items(db, project_id, body, uid=None):
    if body.trip_item_ids is not None and body.trip_item_id is not None:
        raise HTTPException(422, "supply trip_item_ids or trip_item_id")
    ids = body.trip_item_ids if body.trip_item_ids is not None else ([body.trip_item_id] if body.trip_item_id is not None else [])
    for item_id in set(ids):
        row = db.execute(
            "SELECT 1 FROM trip_items t JOIN projects p ON p.id=t.project_id WHERE t.id=? AND t.project_id=? "
            "AND (t.kind!='checklist' OR (? IS NOT NULL AND (t.packing_scope='shared' OR COALESCE(t.packing_user_id,p.owner_id)=?)))",
            (item_id, project_id, uid, uid),
        ).fetchone()
        if not row:
            raise HTTPException(404, "trip item not found")
    return ids


def _record_booking(db, project, draft, travelers, who, doc_id=None, *, used_ids=(), require_new=False):
    """An original can support multiple legs. Re-import only reuses a leg on the same passenger track."""
    pid = project["id"]
    kind = draft["kind"]
    title = draft["title_zh"]
    day = max(1, min(60, int(draft.get("day_index") or 1)))
    departure_date = draft.get("date") or ""
    offset = max(-1, min(3, int(draft.get("day_offset") or 0))) if kind == "transit" else 0
    badge = draft.get("badge") or ""
    start = draft.get("start_time") or ""
    end = draft.get("end_time") or ""
    end_day = max(0, int(draft.get("end_day") or 0)) if kind == "stay" else 0
    iid = None
    if kind == "transit" and travel.is_flight_estimate(badge):
        raise HTTPException(422, "reference times are not bookings")
    _validate_booking_times(project, draft)
    strong_flight = (kind == "transit" and start and re.fullmatch(r"[A-Z0-9]{2,3} *\d{1,4}[A-Z]?", badge.upper().strip())
                     and not travel.is_rail_transit(title, draft.get("title_en"), draft.get("meta_zh"), badge))
    if doc_id or (strong_flight and len(travel._extract_ordered_airports(title)) == 2):
        same_day = ("date(p.start_date,printf('%+d days',t.day_index-1))=?" if departure_date else "t.day_index=?")
        matches = db.execute(
            "SELECT t.* FROM trip_items t JOIN projects p ON p.id=t.project_id WHERE t.project_id=? AND t.kind=? "
            "AND replace(upper(t.code_badge),' ','')=replace(upper(?),' ','') AND t.start_time=? AND " + same_day,
            (pid, kind, badge, start, departure_date or day),
        )
        linked = set(voucher_links.item_ids(db, pid, doc_id)) if doc_id else set()
        matches = [row["id"] for row in matches
                   if set(travel.parse_travelers_json(row["travelers_json"])) == set(travelers)
                   and (not end or not row["end_time"] or row["end_time"] == end)
                   and (not strong_flight or agent_documents.compatible_flight_route(row, draft))
                   and (strong_flight or (row["id"] not in used_ids and row["id"] in linked and row["title_zh"] == title))]
        existing_links = [item_id for item_id in matches if item_id in linked]
        if len(existing_links) == 1:
            iid = existing_links[0]
        elif len(matches) == 1:
            iid = matches[0]
        elif matches:
            raise HTTPException(409, "multiple matching trip items; select the intended leg")
    if iid is not None and require_new:
        # An undo receipt must never take ownership of a leg that already existed.
        raise HTTPException(409, "booking already exists")
    if iid is None:
        iid = seed.add_trip_item(
            db, pid, kind, title, draft.get("title_en") or title, day, start, end,
            draft.get("origin_tz") or "", draft.get("dest_tz") or ("" if kind == "transit" else project["timezone"]), offset, badge,
            draft.get("meta_zh") or "", draft.get("meta_en") or draft.get("meta_zh") or "", who=who,
            travelers_json=json.dumps(travelers, ensure_ascii=False), end_day=end_day, departure_date=departure_date,
            address=str(draft.get("address") or "")[:400] or None,
        )
    if doc_id:
        voucher_links.append_items(db, pid, doc_id, [iid])
    return iid


def _sync_confirmed_booking(project_id, owner_uid, uid, doc_id, drive_version):
    # The original and receipt are durable. Do not hold a writer while sending
    # or turn a failed optional backup into a failed booking confirmation.
    try:
        with get_db() as db:
            row = db.execute(
                "SELECT d.* FROM trip_documents d JOIN projects p ON p.id=d.project_id "
                "JOIN project_members m ON m.project_id=p.id AND m.user_id=d.uploader_user_id "
                "WHERE p.id=? AND p.owner_id=? AND d.uploader_user_id=? AND d.id=? AND d.visibility='shared' "
                "AND d.gdrive_file_id='' AND m.role IN ('owner','editor')",
                (project_id, owner_uid, uid, doc_id),
            ).fetchone()
            if row:
                try:
                    trip_hub.sync_doc_to_gdrive(db, owner_uid, row, expected_config_version=drive_version)
                except RuntimeError:
                    # Preserve the connector's error state for manual retry.
                    pass
    except (sqlite3.Error, OSError, ValueError):
        logger.warning("Optional booking backup unavailable")


def _commit_trip_bookings(project_id, items, ctx, request, request_id=None, stage_id=None, audience_version=None):
    uid = ctx["user"]["id"]
    uname = ctx["user"]["username"]
    ids = []
    result = {"ids": ids}
    drive_version = None
    receipt_sql = "SELECT digest,committed_ids FROM trip_import_receipts WHERE project_id=? AND user_id=? AND request_id=?"
    key = (project_id, uid, request_id)
    if stage_id:
        # Keep disk reads and PDF extraction outside the main writer lock. A
        # retry after successful commit no longer needs any temporary bytes.
        with get_db() as db:
            project = _need_trip(db, project_id, uid, write=True)
            replay = db.execute(receipt_sql, key).fetchone()
            if not replay:
                staged = _review_file(db, uid, project, stage_id, include_bytes=True)
        if not replay:
            raw, mime = staged["raw"], staged["mime"]
            extracted = trip_hub.extract_pdf_text(raw) if mime == "application/pdf" else ""
    with _trip_upload_transaction() as (db, track_new_file):
        db.execute("BEGIN IMMEDIATE")
        if _session(request, db)["user_id"] != uid:
            raise HTTPException(409, "session changed")
        project = _need_trip(db, project_id, uid, write=True)
        for body in items:
            if body.vault_doc_id:
                doc = db.execute("SELECT * FROM trip_documents WHERE id=? AND project_id=?",
                                 (body.vault_doc_id, project_id)).fetchone()
                if not doc or not _doc_visible_to(doc, uid):
                    raise HTTPException(404, "document not found")
                if not trip_hub.vault_document_available(doc):
                    raise HTTPException(409, "booking file unavailable")
        if request_id:
            drafts = [body.model_dump() for body in items]
            digest = trip_changes.version(drafts, stage_id) if stage_id else trip_changes.version(drafts)
            receipt = db.execute(receipt_sql, key).fetchone()
            if receipt:
                if receipt["digest"] != digest:
                    raise HTTPException(409, "import ID already used for different bookings")
                saved = json.loads(receipt["committed_ids"])
                previous = saved if stage_id else {"ids": saved}
                if stage_id:
                    original = db.execute(
                        "SELECT local_rel_path,byte_size FROM trip_documents WHERE id=? AND project_id=? AND uploader_user_id=?",
                        (previous["document_id"], project_id, uid),
                    ).fetchone()
                    if not original or not trip_hub.vault_document_available(original):
                        raise HTTPException(409, "confirmed booking file unavailable")
                for body, iid in zip(items, previous["ids"], strict=True):
                    doc_id = previous.get("document_id") or body.vault_doc_id
                    if not db.execute("SELECT 1 FROM trip_items WHERE id=? AND project_id=? AND kind=?",
                                      (iid, project_id, body.kind)).fetchone() or (
                        doc_id and iid not in voucher_links.item_ids(db, project_id, doc_id)
                    ):
                        raise HTTPException(409, "earlier import changed; check the current itinerary")
                return previous
        # A retry of a successful import must still return its original receipt
        # after a roster change. Check the audience only for a new write.
        if audience_version and _booking_scope(db, project, "private") != audience_version:
            raise HTTPException(412, "trip changed during booking review")
        if stage_id:
            if replay:
                raise HTTPException(409, "earlier import unavailable")
            _review_file(db, uid, project, stage_id)
            # A durable tombstone prevents reuse even if temporary-file cleanup
            # is interrupted or the confirmed document is later removed.
            bound = db.execute(
                "INSERT OR IGNORE INTO resumable_upload_receipts VALUES(?,?,?,?)",
                (uid, -project_id, staged["request_id"], staged["fingerprint"]),
            )
            if not bound.rowcount:
                raise HTTPException(410, "booking already confirmed")
            doc = trip_hub.save_vault_document(
                db, project_id=project_id, raw=raw, mime_type=mime, ext=trip_hub.ALLOWED_VAULT_MIMES[mime],
                original_name=staged["filename"], uploader_user_id=uid,
                uploader_name=ctx["user"]["display_name"] or uname, visibility=staged["visibility"],
                doc_kind=trip_hub.infer_doc_kind(staged["filename"], extracted, drafts),
                extracted_text=extracted, parsed_summary=travel.booking_summary(drafts), on_new_file=track_new_file,
            )
            result["document_id"] = doc["id"]
            if not _uploaded_file_available(db, project_id, doc["id"]):
                raise HTTPException(409, "booking file unavailable")
            if staged["visibility"] == doc["visibility"] == "shared":
                owner_uid = project["owner_id"]
                cfg = trip_hub.get_gdrive_config_public(db, owner_uid)
                if cfg["configured"] and cfg["auto_sync"]:
                    drive_version = _booking_drive_version(db, owner_uid)
        roster = _trip_traveler_roster(db, project_id, project)
        has_split = _trip_has_personal_tracks(db, project_id)
        for body in items:
            travelers = _resolve_item_travelers(body.travelers, body.kind, uname, roster, has_personal_tracks=has_split)
            doc_id = result.get("document_id") or body.vault_doc_id
            ids.append(_record_booking(db, project, body.model_dump(), travelers, uname, doc_id, used_ids=ids))
            if body.vault_doc_id:
                db.execute("UPDATE trip_documents SET parsed_summary=? WHERE id=? AND parsed_summary=''",
                           (f"{body.badge} {body.title_zh}".strip()[:160], body.vault_doc_id))
        if request_id:
            # Preserve the original list/dict encoding so older servers can
            # replay these receipts. Persist only IDs, never the import text.
            docs = [body.vault_doc_id for body in items]
            db.execute(
                "INSERT INTO trip_import_receipts(project_id,user_id,request_id,digest,committed_ids,saved_at,source_documents) "
                "VALUES(?,?,?,?,?,?,?)",
                (*key, digest, json.dumps(result if stage_id else ids), int(time.time()), json.dumps(docs) if any(docs) else None),
            )
    if drive_version:
        _sync_confirmed_booking(project_id, owner_uid, uid, result["document_id"], drive_version)
    bump()
    return result


@app.post("/api/trips/{project_id}/ingest/commit", status_code=201)
def commit_trip_booking(project_id: int, body: BookingCommitReq, request: Request, ctx=Depends(auth)):
    return {"id": _commit_trip_bookings(project_id, [body], ctx, request)["ids"][0]}


@app.post("/api/trips/{project_id}/ingest/commit-batch", status_code=201)
def commit_trip_bookings(project_id: int, body: BookingCommitBatchReq, request: Request, ctx=Depends(auth)):
    if not body.stage_id:
        if not body.items:
            raise HTTPException(422, "no bookings to confirm")
        return _commit_trip_bookings(project_id, body.items, ctx, request, body.request_id,
                                     audience_version=body.audience_version)
    _deny_temporary_upload(request)
    if not body.request_id or any(item.vault_doc_id for item in body.items):
        raise HTTPException(422, "confirm one staged file with a request ID")
    uid = ctx["user"]["id"]
    with resumable_upload.upload_lock((uid, -project_id, body.stage_id)):
        result = _commit_trip_bookings(project_id, body.items, ctx, request, body.request_id, body.stage_id,
                                       body.audience_version)
        try:
            resumable_upload.discard_booking(uid, project_id, body.stage_id)
        except sqlite3.Error:
            logger.warning("Booking confirmed; temporary bytes will expire")
        return result


def _booking_status(db, project, uid, receipt, *, recent=False):
    """Read the whole confirmation in the caller's authorized snapshot, never replay it."""
    pid = project["id"]
    saved = json.loads(receipt["committed_ids"])
    # Plain imports have always stored an array. An attached file instead
    # stores the document ID alongside a possibly empty array of itinerary IDs.
    doc_id = saved.get("document_id") if isinstance(saved, dict) else None
    ids = saved["ids"] if doc_id else saved
    first = None
    if ids:
        marks = ",".join("?" for _ in ids)
        rows = db.execute(
            f"SELECT id,title_zh,title_en FROM trip_items WHERE project_id=? AND id IN ({marks}) "
            "AND kind IN ('transit','stay','activity')", (pid, *ids),
        )
        items = {row["id"]: row for row in rows}
        if set(items) != set(ids):
            return {"status": "removed"}
        first = items[ids[0]]
    elif not doc_id:
        return {"status": "unavailable"}

    # Re-check each original, including existing vault files whose owner
    # may have withdrawn access since the import. A partial match would
    # incorrectly reassure the user that every leg was still accounted for.
    links = {doc_id: set(ids)} if doc_id else {}
    if receipt["source_documents"]:
        for iid, source in zip(ids, json.loads(receipt["source_documents"]), strict=True):
            if source:
                links.setdefault(source, set()).add(iid)
    for source, expected in links.items():
        doc = db.execute(
            "SELECT uploader_user_id,visibility,original_name,local_rel_path,byte_size "
            "FROM trip_documents WHERE id=? AND project_id=?",
            (source, pid),
        ).fetchone()
        if not doc:
            return {"status": "removed"}
        if not _doc_visible_to(doc, uid) or (doc_id == source and doc["uploader_user_id"] != uid):
            return {"status": "unavailable"}
        if not trip_hub.vault_document_available(doc):
            return {"status": "unavailable"}
        if expected and not expected.issubset(voucher_links.item_ids(db, pid, source)):
            return {"status": "removed"}
        if not first:
            first = {"title_zh": doc["original_name"], "title_en": doc["original_name"]}

    result = {"status": "saved", "kind": "booking", "id": pid, "project_id": pid,
              "title": {"zh": project["name_zh"], "en": project["name_en"]},
              "ids": ids, "saved_at": receipt["saved_at"]}
    if doc_id:
        result["document_id"] = doc_id
    if recent:
        result["label"] = {"zh": first["title_zh"], "en": first["title_en"]}
    return result


@app.get("/api/trips/{project_id}/ingest/recent")
def recent_trip_bookings(project_id: int, request: Request, response: Response, ctx=Depends(auth)):
    response.headers["Cache-Control"] = "private, no-store"
    uid = ctx["user"]["id"]
    imports = []
    with get_db() as db:
        db.execute("BEGIN")
        project = _need_trip(db, project_id, uid, write=True)
        if request.headers.get("X-Orbit-Temporary") == "1":
            return {"imports": []}
        # Stream in reverse index order and stop after five *visible*
        # receipts, even when a more recent document has since been removed.
        now = int(time.time())
        receipts = db.execute(
            "SELECT committed_ids,saved_at,source_documents FROM trip_import_receipts "
            "WHERE project_id=? AND user_id=? AND saved_at BETWEEN ? AND ? ORDER BY saved_at DESC,rowid DESC",
            (project_id, uid, now - 7 * 86400, now),
        )
        for receipt in receipts:
            result = _booking_status(db, project, uid, receipt, recent=True)
            if result["status"] == "saved":
                imports.append(result)
                if len(imports) == 5:
                    break
    return {"imports": imports}


# ---- trip hub: document vault, google drive sync, unfinished todos, shared memo & multi-person co-op ----

def _serve_trip_document_response(doc_row, *, download: bool = False) -> Response:
    try:
        raw, _ = trip_hub.read_vault_document_bytes(doc_row)
    except FileNotFoundError as exc:
        raise HTTPException(404, "document file missing") from exc
    disp_mode = "attachment" if download else "inline"
    safe_ascii = re.sub(r'[^A-Za-z0-9._-]+', '_', doc_row["original_name"] or f"voucher.{doc_row['ext']}")[:100]
    utf8_quoted = urllib.parse.quote(doc_row["original_name"] or safe_ascii)
    csp = (
        "sandbox allow-same-origin; default-src 'none'; style-src 'unsafe-inline'; img-src 'self' data: blob:"
        if doc_row["mime_type"] == "application/pdf"
        else "default-src 'none'; img-src 'self' data:; style-src 'unsafe-inline'"
    )
    return Response(
        content=raw,
        media_type=doc_row["mime_type"],
        headers={
            "X-Content-Type-Options": "nosniff",
            "Content-Security-Policy": csp,
            "Content-Disposition": f"{disp_mode}; filename=\"{safe_ascii}\"; filename*=UTF-8''{utf8_quoted}",
            "Cache-Control": "private, no-store",
        },
    )


def _check_vault_scope(db, project, expected, visibility):
    if expected is not None and expected != _booking_scope(db, project, visibility):
        raise HTTPException(409, "trip sharing changed")


@app.get("/api/trips/{project_id}/hub")
def get_trip_hub(project_id: int, ctx=Depends(auth)):
    uid = ctx["user"]["id"]
    with get_db() as db:
        project = _need_trip(db, project_id, uid)
        # Bind the visible audience, backup policy and revisions to one snapshot.
        if not project["coop_token"]:
            trip_hub.ensure_coop_token(db, project_id)
        if not db.in_transaction:
            db.execute("BEGIN")
        project = _need_trip(db, project_id, uid)
        is_owner = int(project["owner_id"]) == int(uid)
        hub = trip_hub.build_trip_hub_state(db, project, viewer_is_owner=is_owner, viewer_uid=int(uid))
        hub["vault_scope"] = {v: _booking_scope(db, project, v) for v in ("private", "shared")}
        config = trip_hub.get_gdrive_config_public(db, project["owner_id"])
        hub["vault_auto_sync"] = bool(config["configured"] and config.get("auto_sync"))
        return hub


@app.post("/api/trips/{project_id}/documents", status_code=201)
def upload_trip_document(project_id: int, body: TripVaultUploadReq, request: Request, ctx=Depends(auth)):
    _deny_temporary_upload(request)
    try:
        declared_mime, raw_bytes = trip_hub.parse_data_url(body.data_url, body.mime_type)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    return _store_trip_document(project_id, body, ctx, raw_bytes, declared_mime, transfer_request=request)


def _authorize_trip_upload(project_id, uid):
    with get_db() as db:
        _need_trip(db, project_id, uid, write=True)


@app.put("/api/trips/{project_id}/documents", status_code=201)
async def upload_trip_file(project_id: int, request: Request, ctx=Depends(auth)):
    uid = ctx["user"]["id"]
    await run_in_threadpool(_authorize_trip_upload, project_id, uid)
    body, raw, request_id = await _read_file_upload(request, TripVaultMetadata, trip_hub.MAX_PDF_BYTES)

    def store():
        binding = resumable_upload.UploadBinding.from_bytes(request_id, raw, body.receipt_metadata())
        return resumable_upload.direct_upload(
            uid, project_id, binding,
            lambda: _store_trip_document(project_id, body, ctx, raw, body.mime_type, binding, transfer_request=request),
        )

    return await run_in_threadpool(store)


@app.post("/api/trips/{project_id}/documents/receipt")
def trip_document_receipt(project_id: int, request: Request, response: Response, ctx=Depends(auth)):
    uid = ctx["user"]["id"]
    body, request_id = _file_upload_metadata(request, TripVaultMetadata)
    binding = resumable_upload.UploadBinding.from_request(
        request, request_id, body.receipt_metadata(), trip_hub.MAX_PDF_BYTES, min_size=1,
    )
    with get_db() as db:
        if _session(request, db)["user_id"] != uid:
            raise HTTPException(409, "session changed")
        _need_trip(db, project_id, uid, write=True)
        return _direct_receipt(response, (uid, project_id, request_id),
                               lambda: _trip_upload_result(db, project_id, uid, body, binding))


@app.post("/api/trips/{project_id}/documents/resumable")
@app.put("/api/trips/{project_id}/documents/resumable")
@app.post("/api/trips/{project_id}/documents/resumable/complete")
async def transfer_trip_document(project_id: int, request: Request, ctx=Depends(auth)):
    uid = ctx["user"]["id"]
    await run_in_threadpool(_authorize_trip_upload, project_id, uid)
    body, request_id = _file_upload_metadata(request, TripVaultMetadata)
    mime = body.mime_type.strip().lower()
    if mime not in ("", "application/octet-stream") and mime not in trip_hub.ALLOWED_VAULT_MIMES:
        raise HTTPException(422, "unsupported file format")
    if body.filename.strip().lower().endswith(".pdf"):
        mime = "application/pdf"
    elif mime == "application/octet-stream":
        mime = ""
    size_limit = trip_hub.MAX_VAULT_IMAGE_BYTES if mime in agent_brain.ALLOWED_IMAGE_MIMES else trip_hub.MAX_PDF_BYTES
    binding = resumable_upload.UploadBinding.from_request(request, request_id, body.receipt_metadata(), size_limit)

    def lookup():
        with get_db() as db:
            _session(request, db)
            project = _need_trip(db, project_id, uid, write=True)
            result = _trip_upload_result(db, project_id, uid, body, binding)
            if result is not None:
                return result, None
            _check_project_members(project, body.members_version)
            _requested_document_items(db, project_id, body, uid)
            visibility = trip_hub.document_visibility(db, uid, body.visibility)
            _check_vault_scope(db, project, body.vault_scope, visibility)
            return None, visibility

    def save(raw, visibility):
        return _store_trip_document(
            project_id, body, ctx, raw, mime, binding,
            transfer_request=request, staged_visibility=visibility,
        )

    def validate_prefix(raw):
        resumable_upload.verify_prefix(raw, mime, binding.size, trip_hub.MAX_PDF_BYTES, trip_hub.MAX_VAULT_IMAGE_BYTES)

    return await resumable_upload.transfer(request, uid, project_id, binding, lookup, save, validate_prefix)


def _trip_upload_result(db, project_id, uid, body, binding, digest=None):
    bound = resumable_upload.check_receipt(db, uid, project_id, binding)
    if not bound and digest is None:
        return None
    receipt = db.execute(
        "SELECT * FROM trip_upload_receipts WHERE project_id=? AND user_id=? AND request_id=?",
        (project_id, uid, binding.request_id),
    ).fetchone()
    if receipt is None:
        if bound:
            raise HTTPException(410, "uploaded document is no longer available")
        return None
    if digest is not None and receipt["digest"] != digest:
        raise HTTPException(409, "upload ID already used for a different file or options")
    row = db.execute("SELECT * FROM trip_documents WHERE id=? AND project_id=?",
                     (receipt["document_id"], project_id)).fetchone()
    if not row or not _doc_visible_to(row, uid) or not trip_hub.vault_document_available(row):
        raise HTTPException(410, "uploaded document is no longer available")
    doc = _visible_document_links(db, trip_hub.serialize_document(row, db=db), uid)
    committed_ids = json.loads(receipt["committed_ids"])
    explicit = body.trip_item_ids or ([body.trip_item_id] if body.trip_item_id is not None else [])
    if not set(committed_ids + explicit).issubset(doc["trip_item_ids"]):
        raise HTTPException(409, "earlier import changed; check the current itinerary")
    return {"document": doc, "committed_ids": committed_ids, "drafts": [], "engine": None}


@contextmanager
def _trip_upload_transaction():
    new_files = []
    try:
        with get_db() as db:
            yield db, new_files.append
    except Exception:
        for path in new_files:
            try:
                trip_hub.delete_vault_file_on_disk(path)
            except OSError:
                logger.exception("Could not remove an uncommitted vault upload")
        raise


def _store_trip_document(project_id, body, ctx, raw_bytes, declared_mime, binding=None, *,
                         transfer_request, staged_visibility=None):
    upload_trace.mark("vault_file_received")
    uid = ctx["user"]["id"]
    try:
        mime, ext = trip_hub.verify_vault_bytes(raw_bytes, declared_mime, body.filename)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc

    drafts: list[dict] = []
    engine_meta = None
    committed_ids: list[int] = []

    with _trip_upload_transaction() as (db, track_new_file):
        # Upload bodies and recognition can each outlive the initiating login.
        # Authorize before recognition and again inside the publishing transaction.
        if _session(transfer_request, db)["user_id"] != uid:
            raise HTTPException(409, "session changed")
        project = dict(_need_trip(db, project_id, uid, write=True))
        if binding:
            signature = hashlib.sha256(raw_bytes)
            signature.update(body.receipt_metadata().encode())
            digest = signature.hexdigest()
            previous = _trip_upload_result(db, project_id, uid, body, binding, digest)
            if previous:
                resumable_upload.record_receipt(db, uid, project_id, binding)
                return previous
        _check_project_members(project, body.members_version)
        visibility = staged_visibility or trip_hub.document_visibility(db, uid, body.visibility)
        _check_vault_scope(db, project, body.vault_scope, visibility)
        owner_uid = int(project["owner_id"])
        if mime == "application/pdf" or body.auto_parse:
            upload_trace.mark("recognition_started")
        extracted_text = trip_hub.extract_pdf_text(raw_bytes) if mime == "application/pdf" else ""
        if body.auto_parse:
            is_pdf = mime == "application/pdf"
            drafts, engine_meta, _ = _parse_trip_file_or_text(
                db, uid, project, filename=body.filename,
                pdf_bytes=raw_bytes if is_pdf else None, pdf_text=extracted_text,
                file_data_url="" if is_pdf else f"data:{mime};base64,{base64.b64encode(raw_bytes).decode('ascii')}",
            )
            # Filter out placeholder image-fallback empty draft when auto-parsing into vault
            drafts = [d for d in drafts if d.get("engine") != "image-fallback" and (d.get("title_zh") or "").strip()]
        if mime == "application/pdf" or body.auto_parse:
            upload_trace.mark("recognition_finished")
        if not db.in_transaction:
            db.execute("BEGIN IMMEDIATE")
        if _session(transfer_request, db)["user_id"] != uid:
            raise HTTPException(409, "session changed")
        project = dict(_need_trip(db, project_id, uid, write=True))
        if binding:
            previous = _trip_upload_result(db, project_id, uid, body, binding, digest)
            if previous:
                resumable_upload.record_receipt(db, uid, project_id, binding)
                return previous
        _check_project_members(project, body.members_version)
        visibility = staged_visibility or trip_hub.document_visibility(db, uid, body.visibility)
        _check_vault_scope(db, project, body.vault_scope, visibility)
        explicit_items = _requested_document_items(db, project_id, body, uid)
        if body.auto_commit and drafts:
            roster = _trip_traveler_roster(db, project_id, project)
            travelers = _checked_travelers(body.travelers or [], roster)
            transit_travelers = travelers
            if body.travelers is None:
                if body.transit_traveler is not None:
                    transit_travelers = _checked_travelers([body.transit_traveler], roster)
                elif len(roster) > 1:
                    transit_travelers = [travel.normalize_traveler_id(ctx["user"]["username"])]
        summary_str = travel.booking_summary(drafts)
        doc = trip_hub.save_vault_document(
            db,
            project_id=project_id,
            raw=raw_bytes,
            mime_type=mime,
            ext=ext,
            original_name=body.filename,
            title=body.title.strip() or (drafts[0]["title_zh"] if drafts else Path(body.filename).stem),
            doc_kind=body.doc_kind.strip() or trip_hub.infer_doc_kind(body.filename, extracted_text, drafts),
            trip_item_ids=explicit_items,
            uploader_user_id=uid,
            uploader_name=ctx["user"]["display_name"] or ctx["user"]["username"],
            extracted_text=extracted_text,
            parsed_summary=summary_str,
            visibility=visibility,
            on_new_file=track_new_file,
        )
        if not _uploaded_file_available(db, project_id, doc["id"]):
            raise HTTPException(409, "booking file unavailable")
        if body.auto_commit and drafts:
            for d in drafts:
                track = transit_travelers if d["kind"] == "transit" else travelers
                committed_ids.append(_record_booking(db, project, d, track, ctx["user"]["username"], doc["id"],
                                                     used_ids=committed_ids))
            doc = trip_hub.serialize_document(db.execute("SELECT * FROM trip_documents WHERE id=?", (doc["id"],)).fetchone(), db=db)
        # A fresh request can resolve to an existing original by content.
        if doc["visibility"] == "shared" and not doc["gdrive_file_id"]:
            gd_cfg = trip_hub.get_gdrive_config_public(db, owner_uid)
            if gd_cfg["configured"] and gd_cfg["auto_sync"]:
                doc_row = db.execute("SELECT * FROM trip_documents WHERE id=?", (doc["id"],)).fetchone()
                try:
                    doc = trip_hub.sync_doc_to_gdrive(db, owner_uid, doc_row)
                except RuntimeError:
                    pass
        doc = _visible_document_links(db, doc, uid)
        if binding:
            db.execute("INSERT INTO trip_upload_receipts(project_id,user_id,request_id,digest,document_id,committed_ids) "
                       "VALUES(?,?,?,?,?,?)",
                       (project_id, uid, binding.request_id, digest, doc["id"], json.dumps(committed_ids)))
            resumable_upload.record_receipt(db, uid, project_id, binding)
    upload_trace.mark("vault_saved")
    bump()
    return {"document": doc, "drafts": drafts, "committed_ids": committed_ids, "engine": engine_meta}


def _doc_visible_to(row, uid: int) -> bool:
    vis = (row["visibility"] if "visibility" in row.keys() else "shared") or "shared"
    return vis != "private" or (row["uploader_user_id"] is not None and int(row["uploader_user_id"]) == int(uid))


@app.get("/api/trips/{project_id}/documents/{doc_id}/file")
def get_trip_document_file(project_id: int, doc_id: str, download: int = 0, ctx=Depends(auth)):
    uid = ctx["user"]["id"]
    with get_db() as db:
        _need_trip(db, project_id, uid)
        row = db.execute("SELECT * FROM trip_documents WHERE id=? AND project_id=?", (doc_id, project_id)).fetchone()
        if not row or not _doc_visible_to(row, uid):
            raise HTTPException(404, "document not found")
    return _serve_trip_document_response(row, download=bool(download))


@app.patch("/api/trips/{project_id}/documents/{doc_id}")
def patch_trip_document(project_id: int, doc_id: str, body: TripDocPatchReq, ctx=Depends(auth)):
    uid = ctx["user"]["id"]
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        project = _need_trip(db, project_id, uid, write=True)
        row = db.execute("SELECT * FROM trip_documents WHERE id=? AND project_id=?", (doc_id, project_id)).fetchone()
        if not row or not _doc_visible_to(row, uid):
            raise HTTPException(404, "document not found")
        if body.visibility is not None:
            if row["uploader_user_id"] is None or int(row["uploader_user_id"]) != int(uid):
                raise HTTPException(403, "only the uploader can change visibility")
            if body.visibility == "shared" and row["visibility"] != "shared":
                _check_project_members(project, body.members_version)
                _check_vault_scope(db, project, body.vault_scope, "shared")
            db.execute("UPDATE trip_documents SET visibility=? WHERE id=?", (body.visibility, doc_id))
        if body.title is not None:
            db.execute("UPDATE trip_documents SET title=? WHERE id=?", (body.title.strip()[:120], doc_id))
        if body.doc_kind is not None:
            db.execute("UPDATE trip_documents SET doc_kind=? WHERE id=?", (body.doc_kind, doc_id))
        if {"trip_item_id", "trip_item_ids"} & body.model_fields_set:
            selected = _requested_document_items(db, project_id, body, uid)
            visible = set(voucher_links.visible_item_ids(db, project_id, doc_id, uid))
            hidden = [iid for iid in voucher_links.item_ids(db, project_id, doc_id) if iid not in visible]
            voucher_links.replace_items(db, project_id, doc_id, [*selected, *hidden])
        updated = trip_hub.serialize_document(db.execute("SELECT * FROM trip_documents WHERE id=?", (doc_id,)).fetchone(),
                                             linked_ids=voucher_links.visible_item_ids(db, project_id, doc_id, uid))
    bump()
    return {"document": updated}


@app.delete("/api/trips/{project_id}/documents/{doc_id}")
def delete_trip_document(project_id: int, doc_id: str, ctx=Depends(auth)):
    uid = ctx["user"]["id"]
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        _need_trip(db, project_id, uid, write=True)
        row = db.execute("SELECT * FROM trip_documents WHERE id=? AND project_id=?", (doc_id, project_id)).fetchone()
        if not row or not _doc_visible_to(row, uid):
            raise HTTPException(404, "document not found")
        trash_id = trash.archive_item(
            db,
            user_id=uid,
            cabin="trips",
            entity_kind="trip_document",
            original_id=doc_id,
            title_zh=row["title"],
            title_en=row["title"],
            subtitle_zh=f"{row['original_name']} · {max(1, row['byte_size'] // 1024)} KB",
            subtitle_en=f"{row['original_name']} · {max(1, row['byte_size'] // 1024)} KB",
            payload={"trip_document": dict(row), "trip_item_ids": voucher_links.item_ids(db, project_id, doc_id),
                     "chat_trip_archives": trash.snapshot_document_archives(db, project_id, doc_id)},
        )
        db.execute("DELETE FROM trip_documents WHERE id=? AND project_id=?", (doc_id, project_id))
    bump()
    return {"ok": True, "trash_id": trash_id}


@app.put("/api/trips/gdrive/config")
def put_gdrive_config(body: GDriveConfigPutReq, ctx=Depends(auth)):
    uid = ctx["user"]["id"]
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        try:
            cfg = trip_hub.save_gdrive_config(
                db,
                uid,
                auth_mode=body.auth_mode,
                folder_input=body.folder_input,
                folder_name=body.folder_name,
                auto_sync=body.auto_sync,
                client_id=body.client_id,
                client_secret=body.client_secret,
                refresh_token=body.refresh_token,
                access_token=body.access_token,
            )
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
    bump()
    return {"gdrive": cfg}


@app.delete("/api/trips/gdrive/config")
def delete_gdrive_config(ctx=Depends(auth)):
    uid = ctx["user"]["id"]
    with get_db() as db:
        db.execute("DELETE FROM user_gdrive_configs WHERE user_id=?", (uid,))
        cfg = trip_hub.get_gdrive_config_public(db, uid)
    bump()
    return {"gdrive": cfg}


class VaultSyncReq(Body):
    vault_scope: str | None = None
    document_ids: list[str] | None = None


def _sync_reviewed_document(db, project, row, review):
    owner = project["owner_id"]
    if not review or review.vault_scope is None:
        return trip_hub.sync_doc_to_gdrive(db, owner, row)
    target = _booking_drive_version(db, owner)
    _check_vault_scope(db, project, review.vault_scope, "shared")
    return trip_hub.sync_doc_to_gdrive(db, owner, row, expected_config_version=target)


@app.post("/api/trips/{project_id}/documents/{doc_id}/sync-gdrive")
def sync_single_doc_gdrive(project_id: int, doc_id: str, body: VaultSyncReq | None = None, ctx=Depends(auth)):
    uid = ctx["user"]["id"]
    with get_db() as db:
        project = _need_trip(db, project_id, uid, write=True)
        row = db.execute("SELECT * FROM trip_documents WHERE id=? AND project_id=?", (doc_id, project_id)).fetchone()
        if not row or not _doc_visible_to(row, uid):
            raise HTTPException(404, "document not found")
        if row["visibility"] == "private":
            raise HTTPException(409, "private originals cannot be sent to the trip's shared backup")
        try:
            stored = trip_hub.serialize_document(row, db=db) if row["gdrive_file_id"] else _sync_reviewed_document(db, project, row, body)
            doc = _visible_document_links(db, stored, uid)
        except RuntimeError as exc:
            raise HTTPException(502, str(exc)) from exc
    bump()
    return {"document": doc}


@app.post("/api/trips/{project_id}/gdrive/sync-all")
def sync_all_trip_docs_gdrive(project_id: int, body: VaultSyncReq | None = None, ctx=Depends(auth)):
    uid = ctx["user"]["id"]
    with get_db() as db:
        project = _need_trip(db, project_id, uid, write=True)
        if body:
            _check_vault_scope(db, project, body.vault_scope, "shared")
        rows = db.execute(
            "SELECT id FROM trip_documents WHERE project_id=? AND gdrive_file_id='' "
            "AND COALESCE(visibility,'shared')='shared' ORDER BY created_at ASC",
            (project_id,),
        ).fetchall()
        if body and body.document_ids is not None:
            selected = set(body.document_ids)
            rows = [r for r in rows if r["id"] in selected]
        synced = 0
        last_err = ""
        for r in rows:
            # Commit each receipt separately. Sharing can change between files.
            project = _need_trip(db, project_id, uid, write=True)
            current = db.execute(
                "SELECT * FROM trip_documents WHERE id=? AND project_id=? "
                "AND visibility='shared' AND gdrive_file_id=''", (r["id"], project_id),
            ).fetchone()
            if not current:
                continue
            try:
                _sync_reviewed_document(db, project, current, body)
                db.commit()
                synced += 1
            except RuntimeError as exc:
                last_err = str(exc)
                break
    bump()
    if last_err and synced == 0:
        raise HTTPException(502, last_err)
    return {"synced": synced, "total_pending": len(rows), "error": last_err}


@app.post("/api/trips/{project_id}/todos", status_code=201)
def create_trip_todo(project_id: int, body: TripTodoCreateReq, ctx=Depends(auth)):
    return _create_trip_todo(project_id, body, ctx, check_only=False)


@app.post("/api/trips/{project_id}/todos/receipt")
def create_trip_todo_receipt(project_id: int, body: TripTodoCreateReq, ctx=Depends(auth)):
    return _create_trip_todo(project_id, body, ctx, check_only=True)


def _create_trip_todo(project_id, body, ctx, *, check_only):
    uid = ctx["user"]["id"]
    now_ts = int(time.time())
    creator = ctx["user"]["display_name"] or ctx["user"]["username"]
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        _need_trip(db, project_id, uid, write=True)
        receipt = _CreationReceipt(db, uid, "tripTodo", project_id, body, check_only)
        if receipt.record_id:
            existing = db.execute("SELECT * FROM trip_todos WHERE id=?", (receipt.record_id,)).fetchone()
            return {"id": receipt.record_id, "todo": trip_hub.serialize_todo(existing)}
        if check_only:
            return None
        cur = db.execute(
            "INSERT INTO trip_todos(project_id,title,stage,assignee,due_date,done,note,created_by,created_at,updated_at) "
            "VALUES(?,?,?,?,?,0,?,?,?,?)",
            (project_id, body.title.strip(), body.stage, body.assignee.strip(), body.due_date,
             body.note.strip(), creator, now_ts, now_ts),
        )
        row = db.execute("SELECT * FROM trip_todos WHERE id=?", (cur.lastrowid,)).fetchone()
        receipt.save(db, cur.lastrowid)
    bump()
    return {"id": row["id"], "todo": trip_hub.serialize_todo(row)}


@app.patch("/api/trips/{project_id}/todos/{todo_id}")
def patch_trip_todo(project_id: int, todo_id: int, body: TripTodoPatchReq, ctx=Depends(auth)):
    uid = ctx["user"]["id"]
    changes = body.model_dump(exclude_none=True, exclude={"base_version"})
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        _need_trip(db, project_id, uid, write=True)
        row = db.execute("SELECT * FROM trip_todos WHERE id=? AND project_id=?", (todo_id, project_id)).fetchone()
        if not row:
            raise HTTPException(404, "todo not found")
        if body.base_version is not None and body.base_version != trip_changes.version(dict(row)):
            raise HTTPException(409, "to-do changed; compare before saving")
        if changes:
            if "done" in changes:
                changes["done"] = int(bool(changes["done"]))
            changes["updated_at"] = int(time.time())
            cols = ", ".join(f"{k}=?" for k in changes)
            db.execute(f"UPDATE trip_todos SET {cols} WHERE id=? AND project_id=?", (*changes.values(), todo_id, project_id))
            row = db.execute("SELECT * FROM trip_todos WHERE id=?", (todo_id,)).fetchone()
    bump()
    return {"todo": trip_hub.serialize_todo(row)}


@app.delete("/api/trips/{project_id}/todos/{todo_id}")
def delete_trip_todo(project_id: int, todo_id: int, ctx=Depends(auth)):
    uid = ctx["user"]["id"]
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        _need_trip(db, project_id, uid, write=True)
        row = db.execute("SELECT * FROM trip_todos WHERE id=? AND project_id=?", (todo_id, project_id)).fetchone()
        if not row:
            raise HTTPException(404, "todo not found")
        trash_id = trash.archive_item(
            db,
            user_id=uid,
            cabin="trips",
            entity_kind="trip_todo",
            original_id=todo_id,
            title_zh=row["title"],
            title_en=row["title"],
            subtitle_zh=row["stage"],
            subtitle_en=row["stage"],
            payload={"trip_todo": dict(row)},
        )
        db.execute("DELETE FROM trip_todos WHERE id=? AND project_id=?", (todo_id, project_id))
    bump()
    return {"ok": True, "trash_id": trash_id}


@app.put("/api/trips/{project_id}/memo")
def put_trip_memo(project_id: int, body: TripMemoPutReq, ctx=Depends(auth)):
    uid = ctx["user"]["id"]
    now_ts = int(time.time())
    updater = ctx["user"]["display_name"] or ctx["user"]["username"]
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        project = _need_trip(db, project_id, uid, write=True)
        if body.base_version is not None and body.base_version != trip_changes.version(project["trip_memo_md"] or ""):
            raise HTTPException(409, "memo changed; compare before saving")
        clean_md = body.body_md.replace("\r\n", "\n").strip()[:16000]
        db.execute(
            "UPDATE projects SET trip_memo_md=?, trip_memo_updated_by=?, trip_memo_updated_at=?, updated_at=? WHERE id=?",
            (clean_md, updater, now_ts, now_ts, project_id),
        )
    bump()
    return {"memo": {"body_md": clean_md, "updated_by": updater, "updated_at": now_ts}}


@app.patch("/api/trips/{project_id}/coop")
def patch_trip_coop(project_id: int, body: TripCoopPatchReq, ctx=Depends(auth)):
    uid = ctx["user"]["id"]
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        project = _need_trip(db, project_id, uid, write=True)
        if int(project["owner_id"]) != int(uid):
            raise HTTPException(403, "only the trip owner can configure co-op sharing")
        try:
            coop = trip_hub.update_coop_settings(
                db,
                project_id,
                enabled=body.enabled,
                allow_write=body.allow_write,
                include_vault=body.include_vault,
                include_memo=body.include_memo,
                passcode=body.passcode,
                clear_passcode=body.clear_passcode,
                rotate_token=body.rotate_token,
            )
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
    bump()
    return {"coop": coop}


def _require_public_coop(db, token: str, request: Request, *, require_write: bool = False, code_param: str = ""):
    supplied = (request.headers.get("X-Orbit-Trip-Code") or code_param or "").strip()
    status_code, err_payload, proj = trip_hub.check_coop_access(db, token, supplied, require_write=require_write)
    if status_code == 401 and throttled(f"trip-coop-pin:{token}", limit=10, window=60):
        raise HTTPException(429, "too many passcode attempts", headers=PUBLIC_LINK_HEADERS)
    if proj is None:
        if status_code == 200 and err_payload.get("locked"):
            return None, JSONResponse(err_payload, headers=PUBLIC_LINK_HEADERS)
        raise HTTPException(status_code, err_payload.get("detail", "error"), headers=PUBLIC_LINK_HEADERS)
    return proj, None


def _coop_members_version(project):
    return trip_changes.version(project["coop_token"], project["members_version"])


def _check_coop_members(project, expected):
    if expected is not None and expected != _coop_members_version(project):
        raise HTTPException(409, "project members changed", headers=PUBLIC_LINK_HEADERS)


@app.get("/api/public/trip-coop/{token}")
def get_public_trip_coop(token: str, request: Request):
    with get_db() as db:
        proj, locked_resp = _require_public_coop(db, token, request, require_write=False)
        if locked_resp is not None:
            return locked_resp
        payload = trip_hub.build_public_trip_coop_payload(db, proj, token)
        payload["trip"]["roster_token"] = _coop_members_version(proj)
        check = request.headers.get("X-Orbit-Check-Request", "")
        if payload["allow_write"] and re.fullmatch(r"[A-Za-z0-9_-]{16,64}", check):
            # Only acknowledge a write still visible in this exact shared view.
            receipt = db.execute(
                "SELECT operation,object_id,committed_ids FROM trip_coop_receipts "
                "WHERE project_id=? AND link_hash=? AND request_id=?",
                (proj["id"], token_hash(token), check),
            ).fetchone()
            if receipt and (kind := {"document": "documents", "item": "items", "todo": "todos"}.get(receipt["operation"])):
                match = next((row for row in payload[kind] if str(row["id"]) == receipt["object_id"]), None)
                if match and (kind != "documents" or (
                    _uploaded_file_available(db, proj["id"], match["id"])
                    and set(json.loads(receipt["committed_ids"])).issubset(match["trip_item_ids"])
                )):
                    payload["confirmed"] = {"kind": kind, "request_id": check}
    return JSONResponse(payload, headers=PUBLIC_LINK_HEADERS)


class _CoopSubmission:
    """A retry belongs to one link, not a guest display name. Keep IDs, never raw shared content."""

    def __init__(self, project, operation, body, raw=None):
        self.operation = operation
        self.key = (project["id"], token_hash(project["coop_token"]), body.request_id)
        fields = body.model_dump(exclude={"request_id", "data_url"})
        if fields.get("members_version") is None:
            fields.pop("members_version", None)
        self.digest = trip_changes.version(
            operation, fields,
            hashlib.sha256(raw).hexdigest() if raw is not None else None,
        ) if body.request_id else None

    def lookup(self, db):
        if not self.digest:
            return None
        receipt = db.execute(
            "SELECT digest,object_id,committed_ids FROM trip_coop_receipts "
            "WHERE project_id=? AND link_hash=? AND request_id=?", self.key,
        ).fetchone()
        if receipt and receipt["digest"] != self.digest:
            raise HTTPException(409, "submission ID already used for different content", headers=PUBLIC_LINK_HEADERS)
        return receipt

    def record(self, db, object_id, committed_ids=()):
        if self.digest:
            # Keep this tombstone when an object is removed: retries must not resurrect it.
            db.execute(
                "INSERT INTO trip_coop_receipts(project_id,link_hash,request_id,digest,operation,object_id,committed_ids) "
                "VALUES(?,?,?,?,?,?,?)", (*self.key, self.digest, self.operation, str(object_id), json.dumps(committed_ids)),
            )


@app.post("/api/public/trip-coop/{token}/items", status_code=201)
def add_public_trip_coop_item(token: str, body: GuestCoopItemCreateReq, request: Request):
    if throttled(f"trip-coop-wr:{token}", limit=25, window=60):
        raise HTTPException(429, "too many updates", headers=PUBLIC_LINK_HEADERS)
    guest = (body.guest_name or "Companion").strip()[:40] or "Companion"
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        proj, locked_resp = _require_public_coop(db, token, request, require_write=True)
        if locked_resp is not None:
            raise HTTPException(401, "passcode required", headers=PUBLIC_LINK_HEADERS)
        pid = int(proj["id"])
        if body.vault_doc_id and (not proj["coop_include_vault"] or not db.execute(
            "SELECT 1 FROM trip_documents WHERE id=? AND project_id=? AND COALESCE(visibility,'shared')='shared'",
            (body.vault_doc_id, pid),
        ).fetchone()):
            raise HTTPException(404, "document not shared", headers=PUBLIC_LINK_HEADERS)
        submission = _CoopSubmission(proj, "item", body)
        if prior := submission.lookup(db):
            iid = int(prior["object_id"])
            if not db.execute("SELECT 1 FROM trip_items WHERE id=? AND project_id=? AND kind=?",
                              (iid, pid, body.kind)).fetchone() or (
                body.vault_doc_id and iid not in voucher_links.item_ids(db, pid, body.vault_doc_id)
            ):
                raise HTTPException(409, "earlier trip item unavailable", headers=PUBLIC_LINK_HEADERS)
            return JSONResponse({"id": iid, "replayed": True}, status_code=201, headers=PUBLIC_LINK_HEADERS)
        _check_coop_members(proj, body.members_version)
        roster = _trip_traveler_roster(db, pid, proj)
        # A shared-link nickname credits the author. Only a selection identifies passengers.
        travelers = _checked_travelers(body.travelers or [], roster)
        draft = {**body.model_dump(exclude={"request_id"}), "title_zh": body.title, "meta_zh": body.meta}
        iid = _record_booking(db, proj, draft, travelers, guest, body.vault_doc_id)
        submission.record(db, iid)
    bump()
    return JSONResponse({"id": iid}, status_code=201, headers=PUBLIC_LINK_HEADERS)


def _coop_upload_replay(db, proj, body, submission):
    prior = submission.lookup(db)
    if not prior:
        return None
    pid, doc_id = proj["id"], prior["object_id"]
    row = db.execute(
        "SELECT * FROM trip_documents WHERE id=? AND project_id=? AND COALESCE(visibility,'shared')='shared'",
        (doc_id, pid),
    ).fetchone()
    committed = json.loads(prior["committed_ids"])
    explicit = body.trip_item_ids or ([body.trip_item_id] if body.trip_item_id is not None else [])
    visible = voucher_links.visible_item_ids(db, pid, doc_id, None) if row else []
    if not row or not trip_hub.vault_document_available(row) or not set(committed + explicit).issubset(visible):
        raise HTTPException(409, "earlier upload or its links unavailable", headers=PUBLIC_LINK_HEADERS)
    doc = trip_hub.serialize_document(row, public_token=proj["coop_token"], linked_ids=visible)
    upload_trace.mark("receipt_found")
    return JSONResponse({"document": doc, "drafts": [], "committed_ids": committed, "replayed": True},
                        status_code=201, headers=PUBLIC_LINK_HEADERS)


@app.post("/api/public/trip-coop/{token}/documents", status_code=201)
def upload_public_trip_coop_doc(token: str, body: TripDocUploadReq, request: Request):
    if throttled(f"trip-coop-doc:{token}", limit=12, window=60):
        raise HTTPException(429, "too many uploads", headers=PUBLIC_LINK_HEADERS)
    guest = (body.guest_name or "Companion").strip()[:40] or "Companion"

    # Serialize only competing deliveries, without holding a SQLite writer during recognition.
    lock = resumable_upload.upload_lock(("coop", token_hash(token.strip()), body.request_id)) if body.request_id else nullcontext()
    with lock, _trip_upload_transaction() as (db, track_new_file):
        db.execute("BEGIN")
        proj, locked_resp = _require_public_coop(db, token, request, require_write=True)
        if locked_resp is not None:
            raise HTTPException(401, "passcode required", headers=PUBLIC_LINK_HEADERS)
        if not bool(proj["coop_include_vault"]):
            raise HTTPException(403, "document vault is not enabled on this shared link", headers=PUBLIC_LINK_HEADERS)
        pid = int(proj["id"])
        owner_uid = int(proj["owner_id"])
        try:
            declared_mime, raw_bytes = trip_hub.parse_data_url(body.data_url, body.mime_type)
            mime, ext = trip_hub.verify_vault_bytes(raw_bytes, declared_mime, body.filename)
        except ValueError as exc:
            raise HTTPException(422, str(exc), headers=PUBLIC_LINK_HEADERS) from exc
        submission = _CoopSubmission(proj, "document", body, raw_bytes)
        if previous := _coop_upload_replay(db, proj, body, submission):
            return previous
        db.commit()
        upload_trace.mark("vault_file_received")
        if mime == "application/pdf" or body.auto_parse:
            upload_trace.mark("recognition_started")
        extracted_text = trip_hub.extract_pdf_text(raw_bytes) if mime == "application/pdf" else ""
        drafts: list[dict] = []
        if body.auto_parse:
            clean_url = f"data:{mime};base64,{base64.b64encode(raw_bytes).decode('ascii')}"
            drafts, _, _ = _parse_trip_file_or_text(
                db, owner_uid, dict(proj), filename=body.filename, file_data_url=clean_url,
            )
            drafts = [d for d in drafts if d.get("engine") != "image-fallback" and (d.get("title_zh") or "").strip()]
        if mime == "application/pdf" or body.auto_parse:
            upload_trace.mark("recognition_finished")
        if not db.in_transaction:
            db.execute("BEGIN IMMEDIATE")
        committed_ids: list[int] = []
        proj, locked_resp = _require_public_coop(db, token, request, require_write=True)
        if locked_resp is not None or not proj["coop_include_vault"] or proj["id"] != pid:
            raise HTTPException(403, "document vault access changed", headers=PUBLIC_LINK_HEADERS)
        if previous := _coop_upload_replay(db, proj, body, submission):
            return previous
        _check_coop_members(proj, body.members_version)
        explicit_items = _requested_document_items(db, pid, body)
        summary_str = travel.booking_summary(drafts)
        doc = trip_hub.save_vault_document(
            db,
            project_id=pid,
            raw=raw_bytes,
            mime_type=mime,
            ext=ext,
            original_name=body.filename,
            title=body.title.strip() or (drafts[0]["title_zh"] if drafts else Path(body.filename).stem),
            doc_kind=body.doc_kind.strip() or trip_hub.infer_doc_kind(body.filename, extracted_text, drafts),
            trip_item_ids=explicit_items,
            uploader_user_id=None,
            uploader_name=guest,
            extracted_text=extracted_text,
            parsed_summary=summary_str,
            on_new_file=track_new_file,
        )
        if not _uploaded_file_available(db, pid, doc["id"]):
            raise HTTPException(409, "booking file unavailable", headers=PUBLIC_LINK_HEADERS)
        if body.auto_commit and drafts:
            roster = _trip_traveler_roster(db, pid, proj)
            track = _checked_travelers(body.travelers or [], roster)
            for d in drafts:
                committed_ids.append(_record_booking(db, proj, d, track, guest, doc["id"], used_ids=committed_ids))
            doc = trip_hub.serialize_document(db.execute("SELECT * FROM trip_documents WHERE id=?", (doc["id"],)).fetchone(), db=db)
        doc = _visible_document_links(db, doc, None)
        doc["file_url"] = f"/api/public/trip-coop/{token}/documents/{doc['id']}/file"
        submission.record(db, doc["id"], committed_ids)
    upload_trace.mark("vault_saved")
    bump()
    return JSONResponse({"document": doc, "drafts": drafts, "committed_ids": committed_ids}, status_code=201, headers=PUBLIC_LINK_HEADERS)


@app.get("/api/public/trip-coop/{token}/documents/{doc_id}/file")
def get_public_trip_coop_doc_file(token: str, doc_id: str, request: Request, download: int = 0, code: str = ""):
    with get_db() as db:
        proj, locked_resp = _require_public_coop(db, token, request, require_write=False, code_param=code)
        if locked_resp is not None:
            raise HTTPException(401, "passcode required", headers=PUBLIC_LINK_HEADERS)
        if not bool(proj["coop_include_vault"]):
            raise HTTPException(404, "document not shared", headers=PUBLIC_LINK_HEADERS)
        row = db.execute("SELECT * FROM trip_documents WHERE id=? AND project_id=? AND COALESCE(visibility,'shared')='shared'", (doc_id, int(proj["id"]))).fetchone()
        if not row:
            raise HTTPException(404, "document not found", headers=PUBLIC_LINK_HEADERS)
    return _serve_trip_document_response(row, download=bool(download))


@app.post("/api/public/trip-coop/{token}/todos", status_code=201)
def create_public_trip_coop_todo(token: str, body: GuestCoopTodoCreateReq, request: Request):
    if throttled(f"trip-coop-wr:{token}", limit=25, window=60):
        raise HTTPException(429, "too many updates", headers=PUBLIC_LINK_HEADERS)
    guest = (body.guest_name or "Companion").strip()[:40] or "Companion"
    now_ts = int(time.time())
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        proj, locked_resp = _require_public_coop(db, token, request, require_write=True)
        if locked_resp is not None:
            raise HTTPException(401, "passcode required", headers=PUBLIC_LINK_HEADERS)
        if not bool(proj["coop_include_memo"]):
            raise HTTPException(403, "todos not enabled on this link", headers=PUBLIC_LINK_HEADERS)
        pid = int(proj["id"])
        submission = _CoopSubmission(proj, "todo", body)
        if prior := submission.lookup(db):
            row = db.execute("SELECT * FROM trip_todos WHERE id=? AND project_id=?", (prior["object_id"], pid)).fetchone()
            if not row:
                raise HTTPException(409, "earlier todo unavailable", headers=PUBLIC_LINK_HEADERS)
            return JSONResponse({"todo": trip_hub.serialize_todo(row), "replayed": True},
                                status_code=201, headers=PUBLIC_LINK_HEADERS)
        cur = db.execute(
            "INSERT INTO trip_todos(project_id,title,stage,assignee,due_date,done,note,created_by,created_at,updated_at) "
            "VALUES(?,?,?,?,?,0,?,?,?,?)",
            (pid, body.title.strip(), body.stage, body.assignee.strip() or guest, body.due_date,
             body.note.strip(), guest, now_ts, now_ts),
        )
        row = db.execute("SELECT * FROM trip_todos WHERE id=?", (cur.lastrowid,)).fetchone()
        submission.record(db, row["id"])
    bump()
    return JSONResponse({"todo": trip_hub.serialize_todo(row)}, status_code=201, headers=PUBLIC_LINK_HEADERS)


@app.patch("/api/public/trip-coop/{token}/todos/{todo_id}")
def patch_public_trip_coop_todo(token: str, todo_id: int, body: TripTodoPatchReq, request: Request):
    if throttled(f"trip-coop-wr:{token}", limit=35, window=60):
        raise HTTPException(429, "too many updates", headers=PUBLIC_LINK_HEADERS)
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        proj, locked_resp = _require_public_coop(db, token, request, require_write=True)
        if locked_resp is not None:
            raise HTTPException(401, "passcode required", headers=PUBLIC_LINK_HEADERS)
        pid = int(proj["id"])
        row = db.execute("SELECT * FROM trip_todos WHERE id=? AND project_id=?", (todo_id, pid)).fetchone()
        if not row:
            raise HTTPException(404, "todo not found", headers=PUBLIC_LINK_HEADERS)
        changes = body.model_dump(exclude_none=True, exclude={"base_version"})
        if body.base_version is not None and body.base_version != trip_changes.version(dict(row)):
            raise HTTPException(409, "to-do changed; compare before saving")
        if changes:
            if "done" in changes:
                changes["done"] = int(bool(changes["done"]))
            changes["updated_at"] = int(time.time())
            cols = ", ".join(f"{k}=?" for k in changes)
            db.execute(f"UPDATE trip_todos SET {cols} WHERE id=? AND project_id=?", (*changes.values(), todo_id, pid))
            row = db.execute("SELECT * FROM trip_todos WHERE id=?", (todo_id,)).fetchone()
    bump()
    return JSONResponse({"todo": trip_hub.serialize_todo(row)}, headers=PUBLIC_LINK_HEADERS)


@app.put("/api/public/trip-coop/{token}/memo")
def put_public_trip_coop_memo(token: str, body: TripMemoPutReq, request: Request):
    if throttled(f"trip-coop-wr:{token}", limit=25, window=60):
        raise HTTPException(429, "too many updates", headers=PUBLIC_LINK_HEADERS)
    guest = (body.guest_name or "Companion").strip()[:40] or "Companion"
    now_ts = int(time.time())
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        proj, locked_resp = _require_public_coop(db, token, request, require_write=True)
        if locked_resp is not None:
            raise HTTPException(401, "passcode required", headers=PUBLIC_LINK_HEADERS)
        if not bool(proj["coop_include_memo"]):
            raise HTTPException(403, "memo not enabled on this link", headers=PUBLIC_LINK_HEADERS)
        pid = int(proj["id"])
        if body.base_version is not None and body.base_version != trip_changes.version(proj["trip_memo_md"] or ""):
            raise HTTPException(409, "memo changed; compare before saving")
        clean_md = body.body_md.replace("\r\n", "\n").strip()[:16000]
        db.execute(
            "UPDATE projects SET trip_memo_md=?, trip_memo_updated_by=?, trip_memo_updated_at=?, updated_at=? WHERE id=?",
            (clean_md, guest, now_ts, now_ts, pid),
        )
    bump()
    return JSONResponse({"memo": {"body_md": clean_md, "updated_by": guest, "updated_at": now_ts}}, headers=PUBLIC_LINK_HEADERS)


@app.post("/api/work/weekly-report")
def work_weekly_report(body: WeeklyReportReq, ctx=Depends(auth)):
    uid, user = ctx["user"]["id"], ctx["user"]
    lang = "en" if user["locale"] == "en" else "zh"
    since_iso = (datetime.now(UTC) - timedelta(days=body.days)).isoformat()
    today = _today(user)
    with get_db() as db:
        db.execute("BEGIN")
        if body.project_id is not None:
            if body.unassigned_only:
                raise HTTPException(422, "conflicting work scopes")
            if not db.execute("SELECT 1 FROM projects p JOIN project_members m ON m.project_id=p.id "
                              "WHERE p.id=? AND p.domain='work' AND m.user_id=?", (body.project_id, uid)).fetchone():
                raise HTTPException(404, "project not found")
        params = {"user_id": uid, "project_id": body.project_id, "unassigned": body.unassigned_only,
                  "since": since_iso}
        # Keep the chart, Forge input and focus totals inside the selected board.
        scope = """((t.project_id IS NULL AND t.owner_id=:user_id AND :project_id IS NULL)
                 OR (:unassigned=0 AND t.project_id IN (
                     SELECT p.id FROM projects p JOIN project_members m ON m.project_id=p.id
                     WHERE m.user_id=:user_id AND p.domain='work'
                       AND (:project_id IS NULL OR p.id=:project_id))))"""
        tasks = [_task_row(r) for r in db.execute(
            _TASK_WITH_COUNTS + "WHERE " + scope + " ORDER BY t.updated_at DESC, t.id", params,
        )]
        focus_total = int(db.execute(
            "SELECT COALESCE(SUM(f.actual_min),0) FROM focus_sessions f "
            "LEFT JOIN tasks t ON t.id=f.task_id "
            "WHERE f.user_id=CAST(:user_id AS TEXT) AND f.status='completed' AND f.started_at>=:since "
            "AND ((f.task_id IS NULL AND :unassigned=0 AND :project_id IS NULL) OR " + scope + ")", params,
        ).fetchone()[0])
        forge = db.execute("SELECT * FROM personal_agents WHERE user_id=? AND slug='forge'", (uid,)).fetchone()
    done_tasks = [t for t in tasks if t["status"] == "done"]
    active_tasks = [t for t in tasks if t["status"] in ("in_progress", "review")]
    overdue_tasks = [t for t in tasks if t["status"] != "done" and t["due_date"] and t["due_date"] < today]
    stats = {
        "days": body.days,
        "today": today,
        "done_count": len(done_tasks),
        "active_count": len(active_tasks),
        "overdue_count": len(overdue_tasks),
        "focus_min": focus_total,
        "done_titles": [t["title"][lang] for t in done_tasks[:8]],
        "active_titles": [f"{t['title'][lang]} ({t['actual_focus_min']}/{t['estimate_min'] or 60}m)" for t in active_tasks[:8]],
        "overdue_titles": [f"{t['title'][lang]} (due {t['due_date']})" for t in overdue_tasks[:6]],
    }
    llm.reset_call_diagnostic()
    live = None
    with get_db() as db:
        live = llm.try_live_weekly_report(db, uid, forge, stats=stats, lang=lang)
        if live and live.get("report"):
            llm.record_usage(db, uid, "forge", live["model"], "weekly_report",
                             live["prompt_tokens"], live["completion_tokens"], "Forge weekly report",
                             receipt=live)
            return {"report": live["report"], "stats": stats, "engine": llm.last_call_diagnostic()}
    if lang == "zh":
        lines = [
            f"## Forge 周报（近 {body.days} 天 · 截至 {today}）",
            "",
            f"- **已完成**：{len(done_tasks)} 项任务",
            f"- **推进中 / 待评审**：{len(active_tasks)} 项任务",
            f"- **逾期风险**：{len(overdue_tasks)} 项任务",
            f"- **累计深度专注**：{focus_total} 分钟（{focus_total / 60:.1f} 小时）",
            "",
            "### 本周交付",
            *([f"- {t}" for t in stats["done_titles"]] or ["- 暂无标记完成的任务"]),
            "",
            "### 下周优先推进",
            *([f"- {t}" for t in stats["active_titles"][:5]] or ["- 暂无进行中任务"]),
        ]
    else:
        lines = [
            f"## Forge Weekly Report (Last {body.days}d · as of {today})",
            "",
            f"- **Completed**: {len(done_tasks)} tasks",
            f"- **In Progress / Review**: {len(active_tasks)} tasks",
            f"- **Overdue Risks**: {len(overdue_tasks)} tasks",
            f"- **Deep Focus Logged**: {focus_total} min ({focus_total / 60:.1f}h)",
            "",
            "### Shipped",
            *([f"- {t}" for t in stats["done_titles"]] or ["- No completed tasks yet"]),
            "",
            "### Next Week Focus",
            *([f"- {t}" for t in stats["active_titles"][:5]] or ["- No active tasks"]),
        ]
    return {
        "report": {
            "markdown": "\n".join(lines),
            "highlights": stats["done_titles"][:4],
            "next_week_focus": stats["active_titles"][:4],
            "engine": "orbit-local",
        },
        "stats": stats,
        "engine": llm.last_call_diagnostic(),
    }


@app.get("/api/trips/{project_id}/radar")
def get_trip_radar(project_id: int, ctx=Depends(auth)):
    uid = ctx["user"]["id"]
    with get_db() as db:
        db.execute("BEGIN")
        project = _need_trip(db, project_id, uid)
        roster = _trip_traveler_roster(db, project_id, project)
        items = db.execute(
            "SELECT * FROM trip_items WHERE project_id=? AND kind IN ('transit','stay','activity') ORDER BY day_index,start_time,id", (project_id,),
        ).fetchall()
        vault = db.execute("SELECT * FROM life_vault WHERE user_id=?", (uid,)).fetchall()
    return travel.trip_radar(dict(project), [dict(r) for r in items], [dict(v) for v in vault], travelers=roster)


@app.get("/api/trips/{project_id}/route-map")
def get_trip_route_map(project_id: int, traveler: str = "", ctx=Depends(auth)):
    uid = ctx["user"]["id"]
    with get_db() as db:
        db.execute("BEGIN")
        project = _need_trip(db, project_id, uid)
        items = db.execute(
            "SELECT * FROM trip_items WHERE project_id=? AND kind IN ('transit','stay','activity') AND packing_category='' ORDER BY day_index,start_time,id",
            (project_id,),
        ).fetchall()
    item_dicts = [dict(r) for r in items]
    if traveler.strip():
        item_dicts = [it for it in item_dicts if travel.item_applies_to_traveler(it, traveler)]
    return travel.build_route_map(dict(project), item_dicts)


@app.get("/api/maps/tiles/{style}/{z}/{x}/{y}")
def get_map_tile(style: str, z: int, x: int, y: int, ctx=Depends(auth)):
    if not map_tiles.valid_tile_coords(style, z, x, y):
        raise HTTPException(400, "invalid map tile coordinates")
    result = map_tiles.fetch_tile(style, z, x, y)
    if result is None:
        raise HTTPException(502, "map tile unavailable")
    data, media_type = result
    return Response(
        content=data,
        media_type=media_type,
        headers={"Cache-Control": "private, max-age=604800"},
    )


@app.post("/api/trips/{project_id}/expenses", status_code=201)
def add_trip_expense_api(project_id: int, body: TripExpenseCreate, ctx=Depends(auth)):
    return _add_trip_expense_api(project_id, body, ctx, check_only=False)


@app.post("/api/trips/{project_id}/expenses/receipt")
def add_trip_expense_api_receipt(project_id: int, body: TripExpenseCreate, ctx=Depends(auth)):
    return _add_trip_expense_api(project_id, body, ctx, check_only=True)


def _add_trip_expense_api(project_id: int, body: TripExpenseCreate, ctx, *, check_only):
    uid = ctx["user"]["id"]
    with get_db() as db:
        db.execute("BEGIN" if check_only else "BEGIN IMMEDIATE")
        project = _need_trip(db, project_id, uid, write=True)
        receipt = _CreationReceipt(db, uid, "expense", project_id, body, check_only)
        if check_only or receipt.record_id is not None:
            return {"id": receipt.record_id}
        roster = _trip_traveler_roster(db, project_id, project)
        member_set = {tv["username"] for tv in roster}
        member_rows = db.execute(
            "SELECT u.username FROM project_members m JOIN users u ON u.id=m.user_id WHERE m.project_id=?",
            (project_id,),
        ).fetchall()
        member_set.update(r["username"] for r in member_rows)
        if body.payer not in member_set:
            raise HTTPException(422, "payer must be a trip member")
        beneficiaries = [b for b in dict.fromkeys(body.beneficiaries) if b in member_set]
        if body.beneficiaries and len(beneficiaries) != len(dict.fromkeys(body.beneficiaries)):
            raise HTTPException(422, "beneficiaries must be trip members")
        eid = seed.add_trip_expense(
            db, project_id, body.payer, body.amount, body.currency, body.category, body.title, body.title, user_id=uid,
        )
        if beneficiaries:
            db.execute(
                "UPDATE trip_expenses SET beneficiaries_json=? WHERE id=?",
                (json.dumps(beneficiaries, ensure_ascii=False), eid),
            )
        ledger.sync_trip_expense_to_ledger(db, project_id, eid, uid)
        receipt.save(db, eid)
    bump()
    return {"id": eid}


@app.post("/api/trips/{project_id}/expenses/parse")
def parse_trip_expense_receipt(project_id: int, body: ReceiptParseReq, ctx=Depends(auth)):
    uid = ctx["user"]["id"]
    if not body.text.strip() and not body.image_data_url.strip():
        raise HTTPException(422, "provide receipt text or image")
    with get_db() as db:
        db.execute("BEGIN")
        project = _need_trip(db, project_id, uid)
        roam = db.execute("SELECT * FROM personal_agents WHERE user_id=? AND slug='roam'", (uid,)).fetchone()
    llm.reset_call_diagnostic()
    with get_db() as db:
        live = llm.try_live_receipt_parse(
            db, uid, roam, text=body.text, image_data_url=body.image_data_url, trip=dict(project),
        )
        if live and live.get("draft"):
            llm.record_usage(db, uid, "roam", live["model"], "receipt_parse",
                             live["prompt_tokens"], live["completion_tokens"], "Receipt parse",
                             receipt=live)
            return {"draft": live["draft"], "engine": llm.last_call_diagnostic()}
    local = travel.parse_receipt_local(body.text)
    return {"draft": local, "engine": llm.last_call_diagnostic()}


@app.get("/api/trips/{project_id}/itinerary.ics")
def export_trip_itinerary_ics(project_id: int, ctx=Depends(auth)):
    uid = ctx["user"]["id"]
    with get_db() as db:
        db.execute("BEGIN")
        project = _need_trip(db, project_id, uid)
        items = [dict(r) for r in db.execute(
            "SELECT * FROM trip_items WHERE project_id=? AND packing_category='' ORDER BY day_index,start_time,id",
            (project_id,),
        ).fetchall()]
    ics_text = travel.trip_itinerary_ics(dict(project), items, _today(ctx["user"]))
    return PlainTextResponse(
        ics_text,
        media_type="text/calendar; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="orbit-trip-{project_id}.ics"',
            "Cache-Control": "no-store",
        },
    )


@app.delete("/api/trips/{project_id}/expenses/{expense_id}")
def delete_trip_expense_api(project_id: int, expense_id: int, ctx=Depends(auth), version: str | None = None):
    uid = ctx["user"]["id"]
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        _need_trip(db, project_id, uid, write=True)
        exp = db.execute("SELECT * FROM trip_expenses WHERE id=? AND project_id=? AND user_id=?", (expense_id, project_id, uid)).fetchone()
        if not exp:
            raise HTTPException(404, "expense not found")
        if db.execute("SELECT 1 FROM ledger_entries e WHERE e.source_trip_expense_id=? AND "
                      "(e.refund_of IS NOT NULL OR EXISTS (SELECT 1 FROM ledger_entries r WHERE r.refund_of=e.id))",
                      (expense_id,)).fetchone():
            raise HTTPException(409, "Review linked refunds in Ledger first.")
        snapshot = {"trip_expense": dict(exp)}
        linked = db.execute(
            "SELECT e.* FROM ledger_entries e JOIN ledgers b ON b.id=e.ledger_id "
            "WHERE e.source_trip_expense_id=? AND b.project_id=?", (expense_id, project_id),
        ).fetchone()
        # Include the linked entry's identity as well as its revision. The trip
        # list covers older expenses outside the ledger's paginated preview.
        current_version = f"{linked['id']}-{linked['edit_revision']}" if linked else "0-0"
        if version is not None and version != current_version:
            raise HTTPException(409, "Expense changed. Refresh before deleting.")
        if linked:
            book = _need_ledger(db, linked["ledger_id"], uid, write=True)
            if uid not in (book["owner_id"], linked["created_by_user_id"]):
                raise HTTPException(403, "cannot delete another member's entry")
            snapshot["entry"] = trash.snapshot_entry(db, linked)
            snapshot["base_currency"] = book["base_currency"]
        trash_id = trash.archive_item(
            db, user_id=uid, cabin="trips", entity_kind="trip_expense", original_id=expense_id,
            title_zh=exp["title_zh"], title_en=exp["title_en"],
            subtitle_zh=f"{exp['currency']} {exp['amount']}",
            subtitle_en=f"{exp['currency']} {exp['amount']}",
            payload=snapshot,
        )
        db.execute("DELETE FROM trip_expenses WHERE id=? AND project_id=? AND user_id=?", (expense_id, project_id, uid))
        ledger.delete_trip_expense_from_ledger(db, expense_id)
    bump()
    return {"ok": True, "trash_id": trash_id}


@app.get("/api/trips/{project_id}/expenses.csv")
def export_trip_expenses(project_id: int, ctx=Depends(auth)):
    user = ctx["user"]
    with get_db() as db:
        db.execute("BEGIN")
        project = _need_trip(db, project_id, user["id"])
        rows = sorted(ledger.trip_expense_rows(db, project_id), key=lambda r: (r["created_at"], r["id"]))
    tz = ZoneInfo(project["timezone"])
    stream = io.StringIO(newline="")
    writer = csv.writer(stream)
    writer.writerow(("Date", "Category", "Title", "Amount", "Currency"))
    for row in rows:
        title = row["title_zh"] if user["locale"] == "zh" else row["title_en"]
        if unicodedata.normalize("NFKC", title).lstrip().startswith(("=", "+", "-", "@")):
            title = "'" + title
        writer.writerow((
            row["spent_date"] or datetime.fromtimestamp(row["created_at"], tz=tz).date().isoformat(),
            row["category"], title, row["amount"], row["currency"],
        ))
    return Response(stream.getvalue(), media_type="text/csv", headers={
        "Content-Disposition": f'attachment; filename="orbit-trip-{project_id}-expenses.csv"',
        "Cache-Control": "no-store",
    })


@app.post("/api/trips/{project_id}/flights/search")
def search_trip_flights(project_id: int, body: FlightSearchReq, ctx=Depends(auth)):
    uid = ctx["user"]["id"]
    with get_db() as db:
        db.execute("BEGIN")
        project = _need_trip(db, project_id, uid)
    d = body.date or project["end_date"] or project["start_date"] or _today(ctx["user"])
    try:
        return travel.search_flights(body.origin, body.destination, d)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


# ---- triage ----
@app.post("/api/triage/{item_id}/wake")
def wake_triage(item_id: int, ctx=Depends(auth)):
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        current = db.execute("SELECT id FROM triage_items WHERE id=? AND user_id=? AND status='snoozed'",
                             (item_id, ctx["user"]["id"])).fetchone()
        if not current:
            raise HTTPException(404, "item not found")
        heartbeat.reconcile_stalled(db, ctx["user"]["id"])
        heartbeat.retire_stale_snoozes(db, ctx["user"]["id"])
        db.execute(
            "UPDATE triage_items SET status='pending',wake_at=NULL,focus_after=NULL,missed=0 "
            "WHERE id=? AND user_id=? AND status='snoozed'",
            (item_id, ctx["user"]["id"]),
        )
        heartbeat.expire_pending_duties(db, ctx["user"]["id"], _today(ctx["user"]))
        status = db.execute("SELECT status FROM triage_items WHERE id=?", (item_id,)).fetchone()[0]
    bump()
    return {"status": status}


def _current_schedule_plan(db, uid, item, payload):
    # Read these preferences inside the same snapshot as the proposal. They may
    # have changed while the request waited for the writer lock after auth.
    user = db.execute("SELECT id,username,home_timezone,daily_capacity_hours FROM users WHERE id=?", (uid,)).fetchone()
    now = schedule._local_now(db, uid)
    plan = triage_schedule.resolve(db, user, item, payload, now)
    if not plan:
        raise HTTPException(409, "unavailable")
    if plan.scheduled_block:
        raise HTTPException(409, "scheduled")
    return user, now, plan


def _slot_version(db, uid, item_id):
    # Keep grant identity out of the proposal, which can belong to a shared project.
    revision = google_link.busy_revision(db, uid)
    return google_link.digest(f"triage/{uid}/{item_id}/{revision}") if revision else None


@app.get("/api/triage/{item_id}/slots")
def triage_slots(item_id: int, date: str | None = None, ctx=Depends(auth)):
    uid = ctx["user"]["id"]
    if date is not None and not triage_schedule.valid_day(date):
        raise HTTPException(422, "invalid schedule date")
    with get_db() as db:
        db.execute("BEGIN")
        item = db.execute("SELECT * FROM triage_items WHERE id=? AND user_id=?", (item_id, uid)).fetchone()
        if not item:
            raise HTTPException(404, "item not found")
        if item["project_id"] is not None:
            _need_role(db, item["project_id"], uid, write=False)
        payload = json.loads(item["payload_json"])
        if not triage_schedule.personal_focus(item, payload):
            raise HTTPException(422, "only a personal focus proposal can change time")
        if item["status"] != "pending":
            raise HTTPException(409, "proposal is no longer pending")
        user, now, plan = _current_schedule_plan(db, uid, item, payload)
        return {"original": plan.original, "original_timezone": plan.zone, "duration_min": plan.duration,
                "slot_version": _slot_version(db, uid, item_id),
                "timezone": user["home_timezone"],
                "title": {"zh": payload["title_zh"], "en": payload["title_en"]},
                **triage_schedule.alternatives(db, user, plan, now, date)}


def _approve_schedule_plan(db, uid, item, payload, slot, slot_version):
    user, now, plan = _current_schedule_plan(db, uid, item, payload)
    if slot_version and (not slot or slot_version != _slot_version(db, uid, item["id"])):
        raise HTTPException(409, "calendar changed")
    if slot and schedule.minutes(slot.end) - schedule.minutes(slot.start) != plan.duration:
        raise HTTPException(422, "keep the original duration")
    replacement = slot.model_dump() if slot else None
    reason = triage_schedule.problem(db, user, plan, now, replacement)
    if reason:
        raise HTTPException(409, reason)
    chosen = replacement or plan.original
    day, start, end = chosen["date"], chosen["start"], chosen["end"]
    source = (f"delegated:{payload.get('proposer', 'peer')}" if item["kind"] == "delegated_schedule"
              else item["source_agent"])
    bid = seed.add_block(db, uid, day, start, end, payload["title_zh"], payload["title_en"],
                         "human", plan.kind, source=source, task_id=payload.get("task_id"))
    schedule.recompute_conflicts(db, uid, day)
    return {"block_id": bid, "date": day, "start": start, "end": end}


class MeetingResult(Body):
    action: Literal["approve", "dismiss"]
    meeting_reply: str = Field(pattern=r"^[0-9a-f]{32}$")
    request_change: bool = False


@app.post("/api/triage/{item_id}/meeting-result")
def read_meeting_result(item_id: int, body: MeetingResult, ctx=Depends(auth)):
    with get_db() as db:
        db.execute("BEGIN")
        return meeting_receipts.reply_result(db, ctx["user"]["id"], item_id, body.meeting_reply,
                                             body.action, body.request_change)


@app.post("/api/triage/{item_id}/decide")
def decide(item_id: int, body: TriageDecision, ctx=Depends(auth)):
    uid = ctx["user"]["id"]
    today = _today(ctx["user"])
    receipt = {}
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        heartbeat.reconcile_stalled(db, uid)
        heartbeat.reconcile_conflict_notices(db, uid)
        followups.reconcile_notices(db, uid)
        item = db.execute("SELECT * FROM triage_items WHERE id=? AND user_id=?", (item_id, uid)).fetchone()
        if item and item["kind"] in triage_schedule.KINDS and body.action == "approve" and item["status"] != "pending":
            raise HTTPException(409, "proposal is no longer pending")
        if not item or (item["status"] != "pending" and not (
            item["status"] == "snoozed" and body.action == "dismiss"
        )):
            raise HTTPException(404, "item not found")
        if body.request_change and (not body.meeting_reply or body.action != "dismiss"):
            raise HTTPException(422, "invalid change request")
        if body.meeting_reply:
            if body.action not in ("approve", "dismiss") or item["status"] != "pending":
                raise HTTPException(422, "invalid meeting reply")
            meeting_receipts.check_reply(db, uid, item_id, body.meeting_reply)
        status = {"approve": "approved", "snooze": "snoozed", "dismiss": "dismissed"}[body.action]
        if body.slot and body.action != "approve":
            raise HTTPException(422, "a replacement slot requires approval")
        if body.action == "approve":
            payload = json.loads(item["payload_json"])
            if item["project_id"] is not None:
                _need_role(db, item["project_id"], uid, write=item["kind"] == "milestone_approval")
            if body.new_due and item["kind"] != "milestone_approval":
                raise HTTPException(422, "only a milestone can change its due date")
            if body.slot and not triage_schedule.personal_focus(item, payload):
                raise HTTPException(422, "only a personal focus proposal can change time")
            if item["kind"] in triage_schedule.KINDS:
                receipt = _approve_schedule_plan(db, uid, item, payload, body.slot, body.slot_version)
            elif item["kind"] == "delegated_task":
                now_ts = int(time.time())
                title = payload.get("title") or item["title_zh"]
                priority = payload.get("priority", "P1")
                if priority not in ("P0", "P1", "P2"):
                    priority = "P1"
                estimate_min = int(payload.get("estimate_min") or 30)
                appetite = max(1, min(6, round(estimate_min / 45)))
                due_date = payload.get("due_date") or ""
                proposer = payload.get("proposer") or ""
                note = payload.get("note") or ""
                notes_md = f"From {proposer}: {note}".strip(": ") if (proposer or note) else ""
                db.execute(
                    "INSERT INTO tasks(project_id,owner_id,title_zh,title_en,status,priority,assignee_kind,assignee,"
                    "appetite_blocks,estimate_min,due_date,notes_md,created_at,updated_at) "
                    "VALUES(NULL,?,?,?,'backlog',?,'human',?,?,?,?,?,?,?)",
                    (uid, title, title, priority, ctx["user"]["username"], appetite, estimate_min, due_date, notes_md, now_ts, now_ts),
                )
            elif item["kind"] == "milestone_approval":
                task = _need_task(db, payload["task_id"], uid, write=True)
                if (task["project_id"] != item["project_id"] or task["status"] == "done"
                        or task["due_date"] != payload.get("old_due")):
                    raise HTTPException(409, "milestone already changed")
                new_due = body.new_due or payload["new_due"]
                try:
                    if date.fromisoformat(new_due).isoformat() < today:
                        raise ValueError()
                except ValueError:
                    raise HTTPException(422, "invalid due date")
                db.execute("UPDATE tasks SET due_date=?, updated_at=? WHERE id=?",
                           (new_due, int(time.time()), payload["task_id"]))
                db.execute("UPDATE triage_items SET payload_json=json_set(payload_json,'$.new_due',?) WHERE id=?",
                           (new_due, item_id))
        if item["kind"] == "friend_request" and body.action in ("approve", "dismiss"):
            request = db.execute(
                "SELECT id FROM friendships WHERE id=? AND addressee_id=? AND triage_id=? AND status='pending'",
                (json.loads(item["payload_json"]).get("friendship_id"), uid, item_id),
            ).fetchone()
            if body.action == "approve":
                if not request:
                    raise HTTPException(409, "friend request already resolved")
                connections.accept_friend_request(db, uid, request["id"])
            elif request:  # Also allow dismissing orphaned cards from older restores.
                connections.decline_friend_request(db, uid, request["id"])
        trash_id = None
        if body.action == "dismiss" and item["kind"] != "friend_request":
            trash_id = trash.archive_item(
                db, user_id=uid, cabin="triage", entity_kind="triage_item", original_id=item_id,
                title_zh=item["title_zh"], title_en=item["title_en"],
                subtitle_zh=item["tier"], subtitle_en=item["tier"],
                payload={"triage_item": dict(item)},
            )
        wake_at = focus_after = None
        if body.summary_only and (body.action != "snooze" or body.wake_at or body.wake_on_focus
                                  or item["snooze_count"] < 2):
            raise HTTPException(422, "choose one reminder option after two snoozes")
        if body.action == "snooze" and not body.summary_only:
            now_ts = int(time.time())
            db.execute("UPDATE triage_items SET snooze_count=snooze_count+1 WHERE id=?", (item_id,))
            if body.wake_on_focus:
                # Snoozing again while the last timer awaits logging means the NEXT timer.
                focus_after = max(now_ts, (heartbeat.expired_focus_end(db, uid) or 0) + 1)
                wake_at = body.wake_at
            else:
                wake_at = body.wake_at or now_ts + body.snooze_minutes * 60
            if wake_at is not None and wake_at <= now_ts:
                raise HTTPException(422, "choose a future reminder time")
        db.execute("UPDATE triage_items SET status=?,wake_at=?,focus_after=?,missed=0 WHERE id=?",
                   (status, wake_at, focus_after, item_id))
        if item["kind"] == "delegated_schedule":
            # A restored decline may later be dismissed privately or approved.
            reply = ("declined" if status == "dismissed" else "accepted") if body.meeting_reply else ""
            db.execute("UPDATE meeting_receipts SET reply=?, host_block=?, request_change=? WHERE triage_id=?",
                       (reply, receipt.get("block_id") if body.meeting_reply else None, body.request_change, item_id))
        if item["kind"] == "followup":
            followups.notice_decided(db, uid, item_id, status)
    bump()
    return {"status": status, **receipt, **({"trash_id": trash_id} if trash_id is not None else {})}


# ---- schedule ----
@app.get("/api/schedule/week")
def get_schedule_week(start_date: str | None = None, ctx=Depends(auth)):
    user = ctx["user"]
    try:
        if start_date is None:
            start = schedule.monday(date.fromisoformat(_today(user)))
        else:
            if not re.fullmatch(DATE_RE, start_date):
                raise ValueError("expected YYYY-MM-DD")
            start = date.fromisoformat(start_date)
        if start > date.max - timedelta(days=6):
            raise ValueError("week ends beyond supported dates")
    except ValueError as exc:
        raise HTTPException(422, "invalid week start date") from exc
    with get_db() as db:
        db.execute("BEGIN")
        revision = _revision["n"]
        return {**schedule.week_schedule(db, user["id"], start), "revision": revision}


@app.get("/api/schedule/month")
def get_schedule_month(month: str | None = None, ctx=Depends(auth)):
    user = ctx["user"]
    raw = month if month is not None else _today(user)[:7]
    if not re.fullmatch(r"^\d{4}-(0[1-9]|1[0-2])$", raw):
        raise HTTPException(422, "invalid month")
    year, mon = int(raw[:4]), int(raw[5:7])
    if not (1970 <= year <= 9998):
        raise HTTPException(422, "month out of supported range")
    with get_db() as db:
        db.execute("BEGIN")
        revision = _revision["n"]
        return {**schedule.month_schedule(db, user["id"], year, mon), "revision": revision}


def _focus_links(db, uid, block_id, task_id, *, recover=False):
    """A running timer can outlive its block, task or project membership."""
    block_task = None
    if block_id is not None:
        block = db.execute("SELECT task_id FROM schedule_blocks WHERE id=? AND user_id=?", (block_id, uid)).fetchone()
        if not block:
            if not recover:
                raise HTTPException(404, "block not found")
            block_id = None
        elif recover and block["task_id"] not in (None, task_id):
            block_id = None
        else:
            block_task = block["task_id"]
            if block_task is not None and task_id not in (None, block_task):
                raise HTTPException(422, "focus session task must match the linked block")
    if task_id is None:
        task_id = block_task
    if task_id is not None:
        task = db.execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone()
        if _task_role(db, task, uid) is None:
            if task_id != block_task and not recover:
                raise HTTPException(404, "task not found")
            task_id = None
    return block_id, task_id


@app.get("/api/schedule/focus-timer")
def get_timer(receipt: UUID | None = None, ctx=Depends(auth)):
    uid = ctx["user"]["id"]
    with get_db() as db:
        db.execute("BEGIN")
        saved = receipt and db.execute("SELECT * FROM focus_sessions WHERE user_id=? AND id=?", (uid, str(receipt))).fetchone()
        return {"timer": schedule.focus_timer(db, uid), "session": schedule.focus_session_row(saved) if saved else None}


@app.post("/api/schedule/focus-timer")
def change_timer(request: Request, body: FocusTimerChange, ctx=Depends(auth)):
    uid = ctx["user"]["id"]
    session = None
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        if _session(request, db)["user_id"] != uid:
            raise HTTPException(409, "session changed")
        stamp = int(time.time() * 1000)
        current = db.execute("SELECT * FROM focus_timers WHERE user_id=?", (uid,)).fetchone()
        if body.action == "finish" and body.id:
            # A lost acknowledgement can be retried even after another timer starts.
            saved = db.execute("SELECT * FROM focus_sessions WHERE user_id=? AND id=?", (uid, body.id)).fetchone()
            if saved:
                return {"timer": schedule.focus_timer(db, uid, stamp), "session": schedule.focus_session_row(saved)}
        if body.revision != (current["revision"] if current else 0):
            raise HTTPException(409, "focus timer changed")
        if body.action == "start":
            if current and current["id"]:
                raise HTTPException(409, "focus timer changed")
            if not body.title.strip() or body.planned_min is None:
                raise HTTPException(422, "missing timer title or duration")
            block_id, task_id = _focus_links(db, uid, body.block_id, body.task_id)
            db.execute(
                "INSERT INTO focus_timers(user_id,revision,id,title,planned_min,block_id,task_id,started_ms,resumed_ms,elapsed_ms) "
                "VALUES(?,?,?,?,?,?,?,?,?,0) ON CONFLICT(user_id) DO UPDATE SET revision=excluded.revision,id=excluded.id,"
                "title=excluded.title,planned_min=excluded.planned_min,block_id=excluded.block_id,task_id=excluded.task_id,"
                "started_ms=excluded.started_ms,resumed_ms=excluded.resumed_ms,paused_ms=NULL,elapsed_ms=0",
                (uid, body.revision + 1, str(uuid4()), body.title.strip(), body.planned_min, block_id, task_id, stamp, stamp),
            )
        elif not current or not body.id or current["id"] != body.id:
            raise HTTPException(409, "focus timer changed")
        elif body.action in ("pause", "resume"):
            active = schedule.focus_timer(db, uid, stamp)["active"]
            if not active["remaining_ms"] or active["running"] != (body.action == "pause"):
                raise HTTPException(409, "focus timer changed")
            db.execute("UPDATE focus_timers SET revision=revision+1,elapsed_ms=?,resumed_ms=?,paused_ms=? WHERE user_id=?",
                       (current["planned_min"] * 60000 - active["remaining_ms"],
                        stamp if body.action == "resume" else None, stamp if body.action == "pause" else None, uid))
        else:
            if body.action == "finish":
                planned = current["planned_min"]
                left = schedule.focus_timer(db, uid, stamp)["active"]["remaining_ms"]
                end_ms = current["paused_ms"] or stamp
                if current["resumed_ms"] is not None:
                    end_ms = min(stamp, current["resumed_ms"] + planned * 60000 - current["elapsed_ms"])
                block_id, task_id = _focus_links(db, uid, current["block_id"], current["task_id"], recover=True)
                session = schedule.add_focus_session(
                    db, uid, current["title"], planned, (planned * 60000 - left) // 60000, "completed",
                    datetime.fromtimestamp(current["started_ms"] / 1000, UTC),
                    datetime.fromtimestamp(end_ms / 1000, UTC), block_id, task_id, session_id=body.id,
                )
                heartbeat.wake_due_items(db, uid, (stamp if current["paused_ms"] else end_ms) // 1000)
            elif heartbeat.expired_focus_end(db, uid) is not None:
                heartbeat.wake_due_items(db, uid)
            db.execute("UPDATE focus_timers SET revision=revision+1,id=NULL,title=NULL,planned_min=NULL,block_id=NULL,"
                       "task_id=NULL,started_ms=NULL,resumed_ms=NULL,paused_ms=NULL,elapsed_ms=NULL WHERE user_id=?", (uid,))
        timer = schedule.focus_timer(db, uid, stamp)
    bump()
    return {"timer": timer, "session": session}


@app.get("/api/schedule/focus-sessions")
def get_focus_sessions(ctx=Depends(auth)):
    user = ctx["user"]
    with get_db() as db:
        db.execute("BEGIN")
        summary = schedule.focus_summary(db, user["id"], user["home_timezone"])
    return {**summary, "sessions": summary["recent_sessions"]}


@app.post("/api/schedule/focus-sessions", status_code=201)
def create_focus_session(body: FocusSessionCreate, ctx=Depends(auth)):
    user = ctx["user"]
    uid, tz = user["id"], user["home_timezone"]
    now = datetime.now(UTC)

    def in_utc(value: datetime) -> datetime:
        if value.tzinfo is None:
            value = value.replace(tzinfo=ZoneInfo(tz))
        return value.astimezone(UTC)

    try:
        end = in_utc(body.ended_at) if body.ended_at else now
        start = in_utc(body.started_at) if body.started_at else end - timedelta(minutes=body.actual_min)
        if start > end:
            raise ValueError("end precedes start")
    except (OverflowError, ValueError) as exc:
        raise HTTPException(422, "invalid focus session times") from exc
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        _, task_id = _focus_links(db, uid, body.block_id, body.task_id)
        session = schedule.add_focus_session(db, uid, body.title, body.planned_min, body.actual_min, body.status,
                                             start, end, body.block_id, task_id, now)
        if body.status == "completed" and end <= now:
            heartbeat.wake_due_items(db, uid, int(end.timestamp()))
        summary = schedule.focus_summary(db, uid, tz, now)
    bump()
    return {"session": session, "today_focus_min": summary["today_focus_min"], "week_focus_min": summary["week_focus_min"]}


@app.post("/api/schedule/blocks", status_code=201)
def add_block(body: BlockCreate, ctx=Depends(auth)):
    return _add_block(body, ctx, check_only=False)


@app.post("/api/schedule/blocks/receipt")
def add_block_receipt(body: BlockCreate, ctx=Depends(auth)):
    return _add_block(body, ctx, check_only=True)


def _add_block(body: BlockCreate, ctx, *, check_only):
    uid = ctx["user"]["id"]
    if schedule.minutes(body.end) <= schedule.minutes(body.start):
        raise HTTPException(422, "end must be after start")
    day = body.date or _today(ctx["user"])
    with get_db() as db:
        db.execute("BEGIN" if check_only else "BEGIN IMMEDIATE")
        if body.task_id is not None:
            _need_task(db, body.task_id, uid)
        receipt = _CreationReceipt(db, uid, "block", uid, body, check_only)
        if check_only or receipt.record_id is not None:
            return {"id": receipt.record_id}
        bid = seed.add_block(db, uid, day, body.start, body.end, body.title, body.title, "human", "focus", task_id=body.task_id)
        schedule.recompute_conflicts(db, uid, day)
        receipt.save(db, bid)
    bump()
    return {"id": bid}


def _reviewed_block(db, uid: int, block_id: int, expected_version: str | None):
    row = db.execute("SELECT * FROM schedule_blocks WHERE id=? AND user_id=?", (block_id, uid)).fetchone()
    if not row:
        raise HTTPException(404, "block not found")
    zone = schedule._user_home_tz(db, uid)
    if expected_version is not None and expected_version != schedule.edit_version(row, zone):
        raise HTTPException(409, "changed")
    return row, zone


@app.patch("/api/schedule/blocks/{block_id}")
def patch_block(block_id: int, body: BlockPatch, ctx=Depends(auth), expected_version: str | None = None):
    uid = ctx["user"]["id"]
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        row, zone = _reviewed_block(db, uid, block_id, expected_version)
        new_start = body.start or row["start_time"]
        new_end = body.end or row["end_time"]
        new_date = body.date or row["date"]
        if schedule.minutes(new_end) <= schedule.minutes(new_start):
            raise HTTPException(422, "end must be after start")
        if body.reflow_version is not None:
            # A choice is independent of the automatic plan. Review it again
            # under the write lock, including the conflict, access and busy data.
            plan = schedule.reflow(db, uid, row["date"], dry_run=True)
            choice = next((r.get("suggestion") for r in plan["remaining"] if r["id"] == block_id), None)
            if (not choice or plan["version"] != body.reflow_version or new_date != row["date"]
                    or choice != {"start": body.start, "end": body.end}):
                raise HTTPException(409, "reflow changed")
        elif previous := body.previous_slot:
            current = (row["date"], row["start_time"], row["end_time"], zone)
            if (previous.date, previous.start, previous.end, previous.timezone) != current:
                raise HTTPException(409, "changed")
            if row["kind"] == "focus" and block_id in schedule.protected_focus(db, uid, row["date"]):
                raise HTTPException(409, "changed")
            task = db.execute("SELECT project_id FROM tasks WHERE id=?", (row["task_id"],)).fetchone() if row["task_id"] else None
            reason = triage_schedule.window_problem(db, ctx["user"], new_date, new_start, new_end)
            reason = reason or schedule.placement_error(
                db, uid, new_date, new_start, new_end, exclude_block_id=block_id,
                project_id=task["project_id"] if task else None, focus=row["kind"] == "focus",
            )
            if reason:
                raise HTTPException(409, reason)
        db.execute("UPDATE schedule_blocks SET start_time=?, end_time=?, date=? WHERE id=? AND user_id=?",
                   (new_start, new_end, new_date, block_id, uid))
        schedule.recompute_conflicts(db, uid, row["date"])
        if new_date != row["date"]:
            schedule.recompute_conflicts(db, uid, new_date)
        heartbeat.reconcile_conflict_notices(db, uid)
    bump()
    return {"ok": True, "start": new_start, "end": new_end, "date": new_date}


@app.delete("/api/schedule/blocks/{block_id}")
def delete_block(block_id: int, ctx=Depends(auth), expected_version: str | None = None):
    uid = ctx["user"]["id"]
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        row, _ = _reviewed_block(db, uid, block_id, expected_version)
        trash_id = trash.archive_item(
            db, user_id=uid, cabin="schedule", entity_kind="schedule_block", original_id=block_id,
            title_zh=row["title_zh"], title_en=row["title_en"],
            subtitle_zh=f"{row['date']} {row['start_time']}–{row['end_time']}",
            subtitle_en=f"{row['date']} {row['start_time']}–{row['end_time']}",
            payload={"block": dict(row)},
        )
        db.execute("DELETE FROM schedule_blocks WHERE id=? AND user_id=?", (block_id, uid))
        schedule.recompute_conflicts(db, uid, row["date"])
        heartbeat.reconcile_conflict_notices(db, uid)
    bump()
    return {"ok": True, "trash_id": trash_id}


@app.post("/api/schedule/timebox", status_code=201)
def timebox_task(body: TimeboxReq, ctx=Depends(auth)):
    return _timebox_task(body, ctx, check_only=False)


@app.post("/api/schedule/timebox/receipt")
def timebox_receipt(body: TimeboxReq, ctx=Depends(auth)):
    return _timebox_task(body, ctx, check_only=True)


def _saved_timebox(db, uid, task_id, bid):
    return db.execute(
        "SELECT id,title_zh,title_en,date,start_time,end_time FROM schedule_blocks "
        "WHERE id=? AND task_id=? AND user_id=? AND track='human'", (bid, task_id, uid),
    ).fetchone()


def _timebox_task(body, ctx, *, check_only):
    uid = ctx["user"]["id"]
    day = body.date or _today(ctx["user"])
    with get_db() as db:
        db.execute("BEGIN" if check_only else "BEGIN IMMEDIATE")
        task = _need_task(db, body.task_id, uid)
        receipt = _CreationReceipt(db, uid, "timebox", body.task_id, body, check_only)
        if receipt.record_id is not None:
            block = _saved_timebox(db, uid, body.task_id, receipt.record_id)
            if not block:
                raise HTTPException(409, "record moved or removed")
            return {"id": block["id"], "date": block["date"], "start": block["start_time"],
                    "end": block["end_time"], "reused": True}
        if check_only:
            return None
        explicit = bool(body.start or body.end)
        if explicit and (not body.start or not body.end or body.end <= body.start):
            raise HTTPException(422, "explicit timebox requires a valid start and end")
        if task["status"] == "done":
            raise HTTPException(409, "completed tasks cannot be scheduled")
        # Serialize lookup and creation, including blocks created by kickoff or moved in the calendar.
        existing = None if explicit else db.execute(
            "SELECT id,start_time,end_time,kind FROM schedule_blocks "
            "WHERE user_id=? AND date=? AND task_id=? AND track='human' ORDER BY start_time,id LIMIT 1",
            (uid, day, task["id"]),
        ).fetchone()
        if existing or explicit:
            start_s, end_s = (existing["start_time"], existing["end_time"]) if existing else (body.start, body.end)
            problem = schedule.placement_error(
                db, uid, day, start_s, end_s, project_id=task["project_id"],
                exclude_block_id=existing["id"] if existing else None, focus=not existing or existing["kind"] == "focus",
            )
            if explicit and not problem:
                problem = triage_schedule.window_problem(db, ctx["user"], day, start_s, end_s)
            # An earlier block is still the same appointment. Only a new placement must be in the future.
            if problem and not (existing and problem == "past"):
                raise HTTPException(409, f"timebox unavailable ({problem}); shorten, split or choose another day")
            if existing:
                receipt.save(db, existing["id"])
                return {"id": existing["id"], "date": day, "start": start_s, "end": end_s, "reused": True}
        else:
            duration = body.duration_min
            if "duration_min" not in body.model_fields_set and task["estimate_min"]:
                duration = task["estimate_min"]
            zone = ctx["user"]["home_timezone"]
            options = dict(capacity=ctx["user"]["daily_capacity_hours"], project_id=task["project_id"])
            slots = schedule.upcoming_slots(db, uid, day, duration, private_calendar=True, **options)
            if not slots:
                if (schedule.unchecked_window(db, uid, day, "09:00", "20:30", zone)
                        and schedule.upcoming_slots(db, uid, day, duration,
                                                    extra_busy=google_link.busy_minutes(db, uid, day, zone), **options)):
                    raise HTTPException(409, "timebox unavailable (unchecked)")
                raise HTTPException(409, "no free slot is available for this timebox")
            start_s, end_s = slots[0]["start"], slots[0]["end"]
        bid = seed.add_block(db, uid, day, start_s, end_s, task["title_zh"], task["title_en"], "human", "focus",
                             source="timebox", task_id=task["id"])
        if task["status"] == "backlog" and _task_role(db, task, uid) in ROLES_WRITE:
            db.execute("UPDATE tasks SET status='in_progress', updated_at=? WHERE id=?", (int(time.time()), task["id"]))
        schedule.recompute_conflicts(db, uid, day)
        receipt.save(db, bid)
    bump()
    return {"id": bid, "date": day, "start": start_s, "end": end_s, "reused": False}


@app.post("/api/schedule/ics-sync")
def sync_inbound_ics(body: IcsSyncReq, ctx=Depends(auth)):
    uid, user = ctx["user"]["id"], ctx["user"]
    raw = body.raw_ics.strip()
    safe_url = ""
    if not raw and body.url:
        safe_url = _validate_ics_url(body.url)
        try:
            with urllib.request.urlopen(safe_url, timeout=4.0) as resp:
                raw = resp.read(250_000).decode("utf-8", errors="replace")
        except Exception as exc:
            raise HTTPException(502, f"could not fetch ICS: {exc}") from exc
    if not raw:
        raise HTTPException(422, "provide url or raw_ics")
    with get_db() as db:
        res = _sync_ics_subscription(db, uid, user["home_timezone"], body.label, safe_url, raw)
    bump()
    return res


@app.post("/api/schedule/ics-subscriptions/{sub_id}/refresh")
def refresh_ics_subscription(sub_id: int, ctx=Depends(auth)):
    uid, user = ctx["user"]["id"], ctx["user"]
    with get_db() as db:
        sub = db.execute("SELECT * FROM ics_subscriptions WHERE id=? AND user_id=?", (sub_id, uid)).fetchone()
        if not sub:
            raise HTTPException(404, "subscription not found")
        if not sub["url"]:
            raise HTTPException(422, "subscription has no remote URL")
        safe_url = _validate_ics_url(sub["url"])
    try:
        with urllib.request.urlopen(safe_url, timeout=4.0) as resp:
            raw = resp.read(250_000).decode("utf-8", errors="replace")
    except Exception as exc:
        raise HTTPException(502, f"could not fetch ICS: {exc}") from exc
    with get_db() as db:
        res = _sync_ics_subscription(db, uid, user["home_timezone"], sub["label"], safe_url, raw, sub_id=sub_id)
    bump()
    return res


@app.delete("/api/schedule/ics-subscriptions/{sub_id}")
def delete_ics_subscription(sub_id: int, ctx=Depends(auth)):
    uid = ctx["user"]["id"]
    with get_db() as db:
        sub = db.execute("SELECT * FROM ics_subscriptions WHERE id=? AND user_id=?", (sub_id, uid)).fetchone()
        if not sub:
            raise HTTPException(404, "subscription not found")
        blocks = [dict(r) for r in db.execute(
            "SELECT * FROM schedule_blocks WHERE user_id=? AND subscription_id=?", (uid, sub_id),
        ).fetchall()]
        days = sorted({b["date"] for b in blocks})
        trash_id = trash.archive_item(
            db, user_id=uid, cabin="schedule", entity_kind="ics_subscription", original_id=sub_id,
            title_zh=sub["label"], title_en=sub["label"],
            subtitle_zh=f"{len(blocks)} 条日历事件", subtitle_en=f"{len(blocks)} calendar events",
            payload={"subscription": dict(sub), "blocks": blocks},
        )
        db.execute("DELETE FROM schedule_blocks WHERE user_id=? AND subscription_id=?", (uid, sub_id))
        db.execute("DELETE FROM ics_subscriptions WHERE id=? AND user_id=?", (sub_id, uid))
        for d in days:
            schedule.recompute_conflicts(db, uid, d)
    bump()
    return {"ok": True, "trash_id": trash_id}


@app.post("/api/schedule/booking-links", status_code=201)
def create_booking_link(body: BookingLinkCreate, ctx=Depends(auth)):
    return _create_booking_link(body, ctx, check_only=False)


@app.post("/api/schedule/booking-links/receipt")
def booking_link_receipt(body: BookingLinkCreate, ctx=Depends(auth)):
    return _create_booking_link(body, ctx, check_only=True)


def _create_booking_link(body, ctx, *, check_only):
    uid = ctx["user"]["id"]
    with get_db() as db:
        db.execute("BEGIN" if check_only else "BEGIN IMMEDIATE")
        receipt = _CreationReceipt(db, uid, "meetingLink", uid, body, check_only)
        link_id = receipt.record_id
        if link_id is not None:
            token, day = db.execute("SELECT token,target_date FROM booking_links WHERE id=? AND user_id=? AND active=1",
                                    (link_id, uid)).fetchone()
        elif check_only:
            return JSONResponse(None, headers=PUBLIC_LINK_HEADERS)
        else:
            day = body.target_date or _today(ctx["user"])
            token = secrets.token_urlsafe(12)
            link_id = db.execute(
                "INSERT INTO booking_links(user_id,token,title_zh,title_en,duration_min,peer_tz,target_date,active,created_at)"
                " VALUES(?,?,?,?,?,?,?,1,?)",
                (uid, token, body.title_zh, body.title_en, body.duration_min, body.peer_tz, day, int(time.time())),
            ).lastrowid
            receipt.save(db, link_id)
    if receipt.record_id is None:
        bump()
    return JSONResponse({"id": link_id, "token": token, "path": f"/?meet={token}", "target_date": day},
                        status_code=200 if check_only else 201, headers=PUBLIC_LINK_HEADERS)


def _public_booking_link(db, token: str):
    link = db.execute(
        "SELECT b.user_id,b.title_zh,b.title_en,b.target_date,b.duration_min,b.peer_tz,u.home_timezone "
        "FROM booking_links b JOIN users u ON u.id=b.user_id WHERE b.token=? AND b.active=1 AND u.is_active=1",
        (token,),
    ).fetchone()
    if link is not None:
        try:
            day = date.fromisoformat(link["target_date"])
            if date.min < day < date.max:
                return link, day
        except ValueError:
            pass
    raise HTTPException(404, "booking link not found", headers=PUBLIC_LINK_HEADERS)


@app.get("/api/public/meet/{token}")
def public_meet_info(token: str, guest_tz: str | None = None):
    with get_db() as db:
        db.execute("BEGIN")
        link, ref_date = _public_booking_link(db, token)
        gtz = guest_tz if (guest_tz and timezones.valid_tz(guest_tz)) else link["peer_tz"]
        host_tz = link["home_timezone"]
        free = schedule.upcoming_slots(db, link["user_id"], link["target_date"], link["duration_min"])
        golden = timezones.golden_overlap(host_tz, [gtz], ref_date)
    slots = []
    for sl in free[:8]:
        g_start, delta = timezones.convert_hhmm(sl["start"], host_tz, gtz, ref_date)
        g_end, _ = timezones.convert_hhmm(sl["end"], host_tz, gtz, ref_date)
        in_gold = any(schedule.minutes(g["start"]) <= schedule.minutes(sl["start"]) and schedule.minutes(sl["end"]) <= schedule.minutes(g["end"]) for g in golden)
        slots.append({
            "host_start": sl["start"], "host_end": sl["end"],
            "guest_start": g_start, "guest_end": g_end, "day_delta": delta, "golden": in_gold,
        })
    # Preserve the schedule engine's preference order within equal golden-window groups.
    slots.sort(key=lambda s: not s["golden"])
    catalog_time = datetime(ref_date.year, ref_date.month, ref_date.day, 12, tzinfo=UTC)
    return JSONResponse({
        "host_city": timezones.city_code(host_tz),
        "guest_tz": gtz,
        "guest_city": timezones.city_code(gtz),
        "title": _pass_bilingual(link, "title"),
        "target_date": link["target_date"],
        "duration_min": link["duration_min"],
        "slots": slots,
        "catalog": [
            {"tz": z, "city": timezones.city_code(z), "offset": timezones.offset_label(z, catalog_time)}
            for z in dict.fromkeys([*timezones.COMMON_TIMEZONES, gtz])
        ],
    }, headers=PUBLIC_LINK_HEADERS)


@app.post("/api/public/meet/{token}/book", status_code=201)
def public_meet_book(token: str, body: GuestBookReq):
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        link, ref_date = _public_booking_link(db, token)
        if throttled("meet:" + token):
            raise HTTPException(429, "too many attempts", headers=PUBLIC_LINK_HEADERS)
        day, uid, host_tz = link["target_date"], link["user_id"], link["home_timezone"]
        free = schedule.upcoming_slots(db, uid, day, link["duration_min"])
        slot = next((slot for slot in free[:8] if slot["start"] == body.slot_start), None)
        if slot is None:
            raise HTTPException(409, "slot no longer available", headers=PUBLIC_LINK_HEADERS)
        end_s = slot["end"]
        g_start, _ = timezones.convert_hhmm(body.slot_start, host_tz, body.guest_tz, ref_date)
        hc = timezones.city_code(host_tz)
        gc = timezones.city_code(body.guest_tz)
        note_zh = f"备注：{body.note}" if body.note else "来自免登录跨时区选时链接"
        note_en = f"Note: {body.note}" if body.note else "Booked via shareable cross-timezone link"
        seed.add_triage(
            db, uid, "action", "tempo", "meeting_proposal",
            f"{body.guest_name} 预约了「{link['title_zh']}」（{body.slot_start} {hc}）",
            f"{body.guest_name} requested “{link['title_en']}” ({body.slot_start} {hc})",
            [f"时段：{link['target_date']} {body.slot_start}–{end_s} {hc} · {g_start} {gc}", note_zh],
            [f"Slot: {link['target_date']} {body.slot_start}–{end_s} {hc} · {g_start} {gc}", note_en],
            payload={"start": body.slot_start, "end": end_s, "date": link["target_date"], "block_kind": "meeting",
                     "title_zh": f"{link['title_zh']}（{body.guest_name}）", "title_en": f"{link['title_en']} ({body.guest_name})"},
        )
    bump()
    return JSONResponse({"ok": True}, status_code=201, headers=PUBLIC_LINK_HEADERS)


# ---- schedule sharing & confirmed delegation ----
def _check_delegation_version(row, expected):
    if expected is not None and expected != life_calendar.delegation_version(row):
        raise HTTPException(409, "delegation_changed")


def _delegation_settings_dict(row) -> dict:
    return {
        "version": life_calendar.delegation_version(row),
        "link_enabled": bool(row["link_enabled"]),
        "link_token": row["link_token"],
        "link_path": f"/?portal={row['link_token']}",
        "has_passcode": bool(row["passcode_hash"]),
        "allow_view_schedule": bool(row["allow_view_schedule"]),
        "schedule_detail_tier": row["schedule_detail_tier"],
        "include_trips": bool(row["include_trips"]),
        "allow_propose": bool(row["allow_propose"]),
    }


def _ensure_delegation_settings(db, uid: int):
    row = db.execute("SELECT * FROM user_delegation_settings WHERE user_id=?", (uid,)).fetchone()
    if row is not None:
        return row
    token = secrets.token_urlsafe(16)
    now_ts = int(time.time())
    db.execute(
        "INSERT INTO user_delegation_settings("
        "user_id,link_enabled,link_token,passcode_hash,allow_view_schedule,schedule_detail_tier,include_trips,allow_propose,updated_at)"
        " VALUES(?,0,?,'',1,'free_busy',0,1,?)",
        (uid, token, now_ts),
    )
    return db.execute("SELECT * FROM user_delegation_settings WHERE user_id=?", (uid,)).fetchone()


def _delegation_state(db, uid: int, now_utc: datetime) -> dict:
    settings_row = _ensure_delegation_settings(db, uid)
    grants = [
        {
            "version": life_calendar.delegation_version(r),
            "username": r["username"],
            "display_name": r["display_name"],
            "timezone": timezones.tz_snapshot(r["home_timezone"], now_utc),
            "allow_view_schedule": bool(r["allow_view_schedule"]),
            "schedule_detail_tier": r["schedule_detail_tier"],
            "include_trips": bool(r["include_trips"]),
            "allow_propose": bool(r["allow_propose"]),
        }
        for r in db.execute(
            "SELECT g.*, u.username, u.display_name, u.home_timezone FROM user_delegation_grants g "
            "JOIN users u ON u.id=g.grantee_user_id WHERE g.host_user_id=? AND u.is_active=1 ORDER BY u.display_name, u.id",
            (uid,),
        ).fetchall()
    ]
    shared_with_me = [
        {
            "version": life_calendar.delegation_version(r),
            "username": r["username"],
            "display_name": r["display_name"],
            "timezone": timezones.tz_snapshot(r["home_timezone"], now_utc),
            "allow_view_schedule": bool(r["allow_view_schedule"]),
            "schedule_detail_tier": r["schedule_detail_tier"],
            "include_trips": bool(r["include_trips"]),
            "allow_propose": bool(r["allow_propose"]),
        }
        for r in db.execute(
            "SELECT g.*, u.username, u.display_name, u.home_timezone FROM user_delegation_grants g "
            "JOIN users u ON u.id=g.host_user_id WHERE g.grantee_user_id=? AND u.is_active=1 "
            "AND (g.allow_view_schedule=1 OR g.allow_propose=1) ORDER BY u.display_name, u.id",
            (uid,),
        ).fetchall()
    ]
    directory = [
        {
            "username": r["username"],
            "display_name": r["display_name"],
            "timezone": timezones.tz_snapshot(r["home_timezone"], now_utc),
        }
        for r in db.execute(
            "SELECT username, display_name, home_timezone FROM users WHERE is_active=1 AND id!=? ORDER BY display_name, id LIMIT 50",
            (uid,),
        ).fetchall()
    ]
    return {
        "settings": _delegation_settings_dict(settings_row),
        "grants": grants,
        "shared_with_me": shared_with_me,
        "meetings": meeting_receipts.outgoing(db, uid, schedule._local_now(db, uid)),
        "directory": directory,
    }


def _submit_delegation(db, host, grant, proposer, body, sender_key, *, message_id=None):
    # Caller verifies the current grant/passcode inside the same write transaction.
    # Scope replay to this member or link, without storing the link or draft.
    if body.require_free and (body.kind != "schedule" or not grant["allow_view_schedule"]):
        raise HTTPException(403, "view permission required")
    if body.request_id:
        key = hashlib.sha256(f"{sender_key}:{body.request_id}".encode()).hexdigest()
        body = body.model_copy(update={"request_id": f"delegation:{key}"})
    receipt = _CreationReceipt(db, host["id"], "delegation", host["id"], body, False)
    if receipt.record_id is not None:
        return receipt.record_id
    tid = _create_delegated_triage(db, host, proposer, body, include_trips=bool(grant["include_trips"]))
    if "grantee_user_id" in grant.keys():
        meeting_receipts.record(db, grant, tid, body, message_id)
    receipt.save(db, tid)
    return tid


def _create_delegated_triage(db, host_user, proposer_label: str, body: DelegationProposalReq, *, include_trips=False) -> int:
    host_uid = host_user["id"]
    host_tz = host_user["home_timezone"]
    hc = timezones.city_code(host_tz)
    if body.kind == "schedule":
        if not body.date or not body.start or not body.end:
            raise HTTPException(422, "date, start and end are required for schedule proposals")
        src_tz = body.proposer_tz if (body.proposer_tz and timezones.valid_tz(body.proposer_tz)) else host_tz
        src_day = date.fromisoformat(body.date)
        window = schedule.shared_time_window(src_day, body.start, body.end, src_tz, host_tz)
        if window is None:
            raise HTTPException(422, "proposal-time-window")
        host_day, host_start, host_end = window
        host_date = host_day.isoformat()
        if body.require_free and not schedule.shared_slot_available(
                db, host_user, host_day, host_start, host_end, include_trips):
            raise HTTPException(409, "slot_changed")
        free = schedule.is_slot_free(db, host_uid, host_date, host_start, host_end)
        conflict_zh = "提议时本地日程空闲，确认时会重新核对。" if free else "提议时已有冲突，请在确认前核对日程。"
        conflict_en = "Open locally when proposed. Checked again on approval." if free else "Conflict at submission. Check before accepting."
        src_city = timezones.city_code(src_tz)
        src_label = f"{src_day.isoformat()} {body.start}–{body.end} {src_city}"
        tz_hint_zh = f" · 对方时间 {src_label}" if src_tz != host_tz else ""
        tz_hint_en = f" · Peer {src_label}" if src_tz != host_tz else ""
        bullets_zh = [f"时段：{host_date} {host_start}–{host_end} {hc}{tz_hint_zh}", conflict_zh]
        bullets_en = [f"Slot: {host_date} {host_start}–{host_end} {hc}{tz_hint_en}", conflict_en]
        if body.note:
            bullets_zh.append(f"说明：{body.note}")
            bullets_en.append(f"Note: {body.note}")
        return seed.add_triage(
            db, host_uid, "action", "tempo", "delegated_schedule",
            f"{proposer_label} 提议安排「{body.title}」（{host_date} {host_start} {hc}）",
            f"{proposer_label} proposed “{body.title}” ({host_date} {host_start} {hc})",
            bullets_zh, bullets_en,
            payload={
                "date": host_date, "start": host_start, "end": host_end, "block_kind": "meeting",
                "title_zh": f"{body.title}（{proposer_label}）", "title_en": f"{body.title} ({proposer_label})",
                "proposer": proposer_label, "note": body.note,
            },
        )
    # Delegated task proposal
    due_zh = f" · 期望截止 {body.due_date}" if body.due_date else ""
    due_en = f" · Due {body.due_date}" if body.due_date else ""
    bullets_zh = [f"优先级：{body.priority} · 预计 {body.estimate_min} 分钟{due_zh}", "接受后将加入你的待办任务池，排期由你自主安排"]
    bullets_en = [f"Priority: {body.priority} · Est. {body.estimate_min} min{due_en}", "Accepting adds this to your task backlog for you to schedule"]
    if body.note:
        bullets_zh.append(f"说明：{body.note}")
        bullets_en.append(f"Note: {body.note}")
    return seed.add_triage(
        db, host_uid, "action", "navi", "delegated_task",
        f"{proposer_label} 委派了待办：「{body.title}」",
        f"{proposer_label} assigned a task: “{body.title}”",
        bullets_zh, bullets_en,
        payload={
            "title": body.title, "priority": body.priority, "due_date": body.due_date,
            "estimate_min": body.estimate_min, "note": body.note, "proposer": proposer_label,
        },
    )


@app.patch("/api/delegation/settings")
def update_delegation_settings(body: DelegationSettingsPatch, ctx=Depends(auth)):
    uid = ctx["user"]["id"]
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        cur = _ensure_delegation_settings(db, uid)
        _check_delegation_version(cur, body.base_version)
        link_enabled = int(body.link_enabled) if body.link_enabled is not None else cur["link_enabled"]
        token = secrets.token_urlsafe(16) if cur["link_enabled"] and not link_enabled else cur["link_token"]
        allow_view = int(body.allow_view_schedule) if body.allow_view_schedule is not None else cur["allow_view_schedule"]
        tier = body.schedule_detail_tier if body.schedule_detail_tier is not None else cur["schedule_detail_tier"]
        include_trips = int(body.include_trips) if body.include_trips is not None else cur["include_trips"]
        allow_propose = int(body.allow_propose) if body.allow_propose is not None else cur["allow_propose"]
        passcode_hash = cur["passcode_hash"]
        if body.clear_passcode:
            passcode_hash = ""
        elif body.passcode is not None and body.passcode != "":
            if len(body.passcode) < 4:
                raise HTTPException(422, "passcode must be at least 4 characters")
            passcode_hash = hash_password(body.passcode)
        db.execute(
            "UPDATE user_delegation_settings SET link_enabled=?, link_token=?, passcode_hash=?, allow_view_schedule=?, "
            "schedule_detail_tier=?, include_trips=?, allow_propose=?, updated_at=? WHERE user_id=?",
            (link_enabled, token, passcode_hash, allow_view, tier, include_trips, allow_propose, int(time.time()), uid),
        )
        updated = db.execute("SELECT * FROM user_delegation_settings WHERE user_id=?", (uid,)).fetchone()
    bump()
    return _delegation_settings_dict(updated)


@app.post("/api/delegation/settings/rotate-token")
def rotate_delegation_token(body: DelegationRevision | None = None, ctx=Depends(auth)):
    uid = ctx["user"]["id"]
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        _check_delegation_version(_ensure_delegation_settings(db, uid), body.base_version if body else None)
        db.execute(
            "UPDATE user_delegation_settings SET link_token=?, updated_at=? WHERE user_id=?",
            (secrets.token_urlsafe(16), int(time.time()), uid),
        )
        updated = db.execute("SELECT * FROM user_delegation_settings WHERE user_id=?", (uid,)).fetchone()
    bump()
    return _delegation_settings_dict(updated)


@app.put("/api/delegation/grants/{username}")
def upsert_delegation_grant(username: str, body: DelegationGrantPut, ctx=Depends(auth)):
    uid = ctx["user"]["id"]
    if not body.allow_view_schedule and not body.allow_propose:
        raise HTTPException(422, "enable at least one permission")
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        peer = db.execute("SELECT id, username, display_name FROM users WHERE username=? AND is_active=1", (username,)).fetchone()
        if not peer or peer["id"] == uid:
            raise HTTPException(404, "user not found")
        _check_delegation_version(db.execute(
            "SELECT * FROM user_delegation_grants WHERE host_user_id=? AND grantee_user_id=?", (uid, peer["id"])
        ).fetchone(), body.base_version)
        now_ts = int(time.time())
        db.execute(
            "INSERT INTO user_delegation_grants("
            "host_user_id,grantee_user_id,allow_view_schedule,schedule_detail_tier,include_trips,allow_propose,created_at,updated_at,access_revision)"
            " VALUES(?,?,?,?,?,?,?,?,?) "
            "ON CONFLICT(host_user_id, grantee_user_id) DO UPDATE SET "
            "allow_view_schedule=excluded.allow_view_schedule, schedule_detail_tier=excluded.schedule_detail_tier, "
            "include_trips=excluded.include_trips, allow_propose=excluded.allow_propose, updated_at=excluded.updated_at, "
            "access_revision=excluded.access_revision",
            (uid, peer["id"], int(body.allow_view_schedule), body.schedule_detail_tier,
             int(body.include_trips), int(body.allow_propose), now_ts, now_ts, uuid4().hex),
        )
    bump()
    return {"ok": True, "username": peer["username"]}


@app.delete("/api/delegation/grants/{username}")
def revoke_delegation_grant(username: str, ctx=Depends(auth), base_version: str | None = None):
    uid = ctx["user"]["id"]
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        peer = db.execute("SELECT id FROM users WHERE username=?", (username,)).fetchone()
        if peer:
            _check_delegation_version(db.execute(
                "SELECT * FROM user_delegation_grants WHERE host_user_id=? AND grantee_user_id=?", (uid, peer["id"])
            ).fetchone(), base_version)
            db.execute("DELETE FROM user_delegation_grants WHERE host_user_id=? AND grantee_user_id=?", (uid, peer["id"]))
    bump()
    return {"ok": True}


def _shared_week_start(value):
    try:
        day = date.fromisoformat(value)
        # Include the local week and both neighbouring dates used in zone conversions.
        if date.min + timedelta(days=2) <= day <= date.max - timedelta(days=9):
            return day
    except ValueError:
        pass
    raise HTTPException(422, "invalid start_date", headers=PUBLIC_LINK_HEADERS)


@app.get("/api/delegation/peers/{username}/schedule")
def peer_shared_schedule(username: str, start_date: str | None = None, grant_version: str | None = None, ctx=Depends(auth)):
    uid = ctx["user"]["id"]
    viewer_tz = ctx["user"]["home_timezone"]
    with get_db() as db:
        row = db.execute(
            "SELECT g.*, u.id AS host_id, u.username, u.display_name, u.home_timezone "
            "FROM user_delegation_grants g JOIN users u ON u.id=g.host_user_id "
            "WHERE u.username=? AND g.grantee_user_id=? AND u.is_active=1",
            (username, uid),
        ).fetchone()
        if not row or (not row["allow_view_schedule"] and not row["allow_propose"]):
            raise HTTPException(403, "access not granted")
        _check_delegation_version(row, grant_version)
        host_user = {"id": row["host_id"], "username": row["username"], "display_name": row["display_name"], "home_timezone": row["home_timezone"]}
        if start_date:
            day_start = _shared_week_start(start_date)
        else:
            day_start = schedule.monday(date.fromisoformat(timezones.today_in(host_user["home_timezone"])))
        return schedule.shared_schedule_view(
            db, host_user, day_start, viewer_tz,
            allow_view_schedule=bool(row["allow_view_schedule"]),
            detail_tier=row["schedule_detail_tier"],
            include_trips=bool(row["include_trips"]),
            allow_propose=bool(row["allow_propose"]),
        )


@app.post("/api/delegation/peers/{username}/propose", status_code=201)
def peer_propose_item(username: str, body: DelegationProposalReq, ctx=Depends(auth)):
    uid = ctx["user"]["id"]
    proposer_label = ctx["user"]["display_name"]
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute(
            "SELECT g.*, u.id AS host_id, u.username, u.display_name, u.home_timezone "
            "FROM user_delegation_grants g JOIN users u ON u.id=g.host_user_id "
            "WHERE u.username=? AND g.grantee_user_id=? AND u.is_active=1",
            (username, uid),
        ).fetchone()
        if not row or not row["allow_propose"]:
            raise HTTPException(403, "propose permission not granted")
        _check_delegation_version(row, body.grant_version)
        host_user = {"id": row["host_id"], "username": row["username"], "display_name": row["display_name"], "home_timezone": row["home_timezone"]}
        if body.kind == "schedule" and not body.proposer_tz:
            body = body.model_copy(update={"proposer_tz": ctx["user"]["home_timezone"]})
        tid = _submit_delegation(db, host_user, row, proposer_label, body, f"member:{uid}")
    bump()
    return {"ok": True, "triage_id": tid}


class MeetingReplacement(Body):
    day: str = Field(pattern=DATE_RE)
    version: str = Field(pattern=r"^[0-9a-f]{64}$")
    utc_start: int = Field(strict=True, gt=0)


@app.get("/api/delegation/meetings/{ref}/options")
def meeting_options(ref: str, response: Response, day: str | None = None, ctx=Depends(auth)):
    response.headers["Cache-Control"] = "no-store"
    with get_db() as db:
        db.execute("BEGIN")
        return meeting_receipts.options(db, ctx["user"]["id"], ref, day)


@app.post("/api/delegation/meetings/{ref}/replace")
def replace_meeting(ref: str, body: MeetingReplacement, ctx=Depends(auth)):
    uid = ctx["user"]["id"]
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")

        def create(row, payload, slot):
            host = {"id": row["host_user_id"], "home_timezone": row["host_zone"]}
            proposal = DelegationProposalReq(
                kind="schedule", title=row["title"], note=payload["note"], require_free=True,
                proposer_tz=row["current_zone"], date=slot["date"], start=slot["start"], end=slot["end"],
            )
            return _submit_delegation(db, host, row, row["sender_name"], proposal,
                                      f"member:{uid}", message_id=row["message_id"])

        result = meeting_receipts.replace(db, uid, ref, body, create)
    bump()
    return result


@app.post("/api/delegation/meetings/{ref}/withdraw")
def withdraw_meeting(ref: str, body: Body, ctx=Depends(auth)):
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        meeting_receipts.withdraw(db, ctx["user"]["id"], ref)
    bump()
    return {"status": "withdrawn"}


@app.post("/api/delegation/meetings/{ref}/add", status_code=201)
def accept_meeting_copy(ref: str, body: Body, ctx=Depends(auth)):
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        result = meeting_receipts.add_to_calendar(db, ctx["user"]["id"], ref)
    bump()
    return result


def _public_portal_row(db, token: str):
    row = db.execute(
        "SELECT s.*, u.id AS host_id, u.username, u.display_name, u.home_timezone "
        "FROM user_delegation_settings s JOIN users u ON u.id=s.user_id "
        "WHERE s.link_token=? AND s.link_enabled=1 AND u.is_active=1",
        (token,),
    ).fetchone()
    if row is None:
        raise HTTPException(404, "portal not found", headers=PUBLIC_LINK_HEADERS)
    return row


@app.get("/api/public/portal/{token}")
def public_portal_view(token: str, request: Request, start_date: str | None = None, guest_tz: str | None = None):
    with get_db() as db:
        row = _public_portal_row(db, token)
        if row["passcode_hash"]:
            supplied = (request.headers.get("x-orbit-portal-code") or "").strip()
            if not supplied:
                return JSONResponse({"locked": True, "host_name": row["display_name"]}, headers=PUBLIC_LINK_HEADERS)
            if not verify_password(supplied, row["passcode_hash"]):
                if throttled(f"portal-pin:{token}", limit=8, window=60):
                    raise HTTPException(429, "too many attempts", headers=PUBLIC_LINK_HEADERS)
                raise HTTPException(401, "invalid passcode", headers=PUBLIC_LINK_HEADERS)
        host_user = {"id": row["host_id"], "username": row["username"], "display_name": row["display_name"], "home_timezone": row["home_timezone"]}
        gtz = guest_tz if (guest_tz and timezones.valid_tz(guest_tz)) else host_user["home_timezone"]
        if start_date:
            day_start = _shared_week_start(start_date)
        else:
            day_start = schedule.monday(date.fromisoformat(timezones.today_in(host_user["home_timezone"])))
        now_utc = datetime.now(UTC)
        payload = schedule.shared_schedule_view(
            db, host_user, day_start, gtz,
            allow_view_schedule=bool(row["allow_view_schedule"]),
            detail_tier=row["schedule_detail_tier"],
            include_trips=bool(row["include_trips"]),
            allow_propose=bool(row["allow_propose"]),
            now_utc=now_utc,
        )
        payload["locked"] = False
        payload["catalog"] = [
            {"tz": z, "city": timezones.city_code(z), "offset": timezones.offset_label(z, now_utc)}
            for z in dict.fromkeys([*timezones.COMMON_TIMEZONES, gtz])
        ]
    return JSONResponse(payload, headers=PUBLIC_LINK_HEADERS)


@app.post("/api/public/portal/{token}/propose", status_code=201)
def public_portal_propose(token: str, body: DelegationProposalReq, request: Request):
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        row = _public_portal_row(db, token)
        if row["passcode_hash"]:
            supplied = (request.headers.get("x-orbit-portal-code") or "").strip()
            if not supplied or not verify_password(supplied, row["passcode_hash"]):
                if throttled(f"portal-pin:{token}", limit=8, window=60):
                    raise HTTPException(429, "too many attempts", headers=PUBLIC_LINK_HEADERS)
                raise HTTPException(401, "invalid passcode", headers=PUBLIC_LINK_HEADERS)
        if not row["allow_propose"]:
            raise HTTPException(403, "proposals disabled", headers=PUBLIC_LINK_HEADERS)
        if throttled(f"portal-propose:{token}", limit=12, window=60):
            raise HTTPException(429, "too many attempts", headers=PUBLIC_LINK_HEADERS)
        proposer = body.proposer_name.strip()
        if not proposer:
            raise HTTPException(422, "proposer_name is required", headers=PUBLIC_LINK_HEADERS)
        host_user = {"id": row["host_id"], "username": row["username"], "display_name": row["display_name"], "home_timezone": row["home_timezone"]}
        tid = _submit_delegation(db, host_user, row, proposer, body, f"portal:{token}")
    bump()
    return JSONResponse({"ok": True, "triage_id": tid}, status_code=201, headers=PUBLIC_LINK_HEADERS)


# ---- life vault & daily rituals ----
def _cny_cents(amount):
    return float(amount.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def _life_version(row):
    # Second-resolution timestamps cannot distinguish two edits in the same second.
    return hashlib.sha256(json.dumps(dict(row), sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _check_life_version(row, expected):
    if expected is not None and expected != f'"{_life_version(row)}"':
        raise HTTPException(412, "life record changed")


def _habits(db, uid: int, today: date, habit_id: str | None = None) -> list[dict]:
    scope = "user_id=:uid"
    params = {"uid": uid, "today": today.isoformat(), "first": (today - timedelta(days=13)).isoformat()}
    habit_scope = log_scope = scope
    if habit_id is not None:
        params["habit_id"] = habit_id
        habit_scope += " AND id=:habit_id"
        log_scope += " AND habit_id=:habit_id"
    habits = {row["id"]: {**dict(row), "version": _life_version(row), "logs": []} for row in db.execute(
        f"SELECT * FROM habits WHERE {habit_scope} ORDER BY active DESC, created_at, id", params,
    )}
    if db.execute("SELECT 1 FROM assistant_pauses WHERE user_id=? AND day=?", (uid,today.isoformat())).fetchone():
        for habit in habits.values():
            habit["paused_today"]=True
    completed: dict[str, list[date]] = {hid: [] for hid in habits}
    for row in db.execute(
        f"SELECT * FROM habit_logs WHERE {log_scope} AND log_date<=:today "
        "AND (done=1 OR log_date>=:first) ORDER BY habit_id, log_date", params,
    ):
        hid, log_day = row["habit_id"], row["log_date"]
        if hid not in habits:
            continue
        if row["done"]:
            completed[hid].append(date.fromisoformat(log_day))
        if log_day >= params["first"]:
            habits[hid]["logs"].append(dict(row))
    for hid, habit in habits.items():
        habit["current_streak"], habit["longest_streak"] = agent_brain.habit_streak(
            completed[hid], today, habit["cadence"] == "weekdays",
        )
    return list(habits.values())


def _habit_target(cadence: str, target: int | None) -> int:
    maximum = 5 if cadence == "weekdays" else 7
    if target is not None and target > maximum:
        raise HTTPException(422, "weekly target exceeds scheduled days")
    return maximum if target is None else target


@app.get("/api/habits")
def list_habits(ctx=Depends(auth)):
    user = ctx["user"]
    with get_db() as db:
        db.execute("BEGIN")
        return {"habits": _habits(db, user["id"], date.fromisoformat(_today(user)))}


@app.post("/api/habits", status_code=201)
def create_habit(body: HabitCreate, ctx=Depends(auth)):
    return _create_habit(body, ctx, check_only=False)


@app.post("/api/habits/receipt")
def create_habit_receipt(body: HabitCreate, ctx=Depends(auth)):
    return _create_habit(body, ctx, check_only=True)


def _create_habit(body: HabitCreate, ctx, *, check_only):
    user = ctx["user"]
    cadence = body.cadence or "daily"
    target = _habit_target(cadence, body.target_per_week)
    hid, stamp = uuid4().hex, schedule.utc_stamp(datetime.now(UTC))
    with get_db() as db:
        db.execute("BEGIN" if check_only else "BEGIN IMMEDIATE")
        receipt = _CreationReceipt(db, user["id"], "habit", user["id"], body, check_only)
        if check_only or receipt.record_id is not None:
            return {"id": receipt.record_id}
        db.execute(
            "INSERT INTO habits(id,user_id,title,cadence,target_per_week,active,created_at) VALUES(?,?,?,?,?,?,?)",
            (hid, user["id"], body.title, cadence, target, int(body.active is not False), stamp),
        )
        habit = _habits(db, user["id"], date.fromisoformat(_today(user)), hid)[0]
        receipt.save(db, hid)
    bump()
    return habit


@app.patch("/api/habits/{habit_id}")
def patch_habit(habit_id: str, body: HabitPatch, ctx=Depends(auth), if_match: str | None = Header(default=None)):
    user = ctx["user"]
    changes = body.model_dump(exclude_none=True)
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        habit = db.execute("SELECT * FROM habits WHERE id=? AND user_id=?", (habit_id, user["id"])).fetchone()
        if habit is None:
            raise HTTPException(404, "habit not found")
        _check_life_version(habit, if_match)
        if "target_per_week" in changes or "cadence" in changes:
            cadence = changes.get("cadence", habit["cadence"])
            default_target = min(habit["target_per_week"], _habit_target(cadence, None))
            changes["target_per_week"] = _habit_target(cadence, changes.get("target_per_week", default_target))
        if changes:
            fields = ", ".join(f"{key}=?" for key in changes)
            db.execute(f"UPDATE habits SET {fields} WHERE id=? AND user_id=?", (*changes.values(), habit_id, user["id"]))
        habit = _habits(db, user["id"], date.fromisoformat(_today(user)), habit_id)[0]
    if changes:
        bump()
    return habit


@app.delete("/api/habits/{habit_id}")
def delete_habit(habit_id: str, ctx=Depends(auth), if_match: str | None = Header(default=None)):
    uid = ctx["user"]["id"]
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        h = db.execute("SELECT * FROM habits WHERE id=? AND user_id=?", (habit_id, uid)).fetchone()
        if not h:
            raise HTTPException(404, "habit not found")
        _check_life_version(h, if_match)
        logs = [dict(r) for r in db.execute("SELECT * FROM habit_logs WHERE habit_id=? AND user_id=?", (habit_id, uid)).fetchall()]
        trash_id = trash.archive_item(
            db, user_id=uid, cabin="life", entity_kind="habit", original_id=habit_id,
            title_zh=h["title"], title_en=h["title"],
            subtitle_zh=f"{len(logs)} 次打卡记录", subtitle_en=f"{len(logs)} check-ins",
            payload={"habit": dict(h), "logs": logs},
        )
        db.execute("DELETE FROM habits WHERE id=? AND user_id=?", (habit_id, uid))
    bump()
    return {"ok": True, "trash_id": trash_id}


@app.post("/api/habits/{habit_id}/toggle")
def toggle_habit(habit_id: str, body: HabitToggle, ctx=Depends(auth)):
    user = ctx["user"]
    today = _today(user)
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        habit = db.execute("SELECT active,cadence FROM habits WHERE id=? AND user_id=?", (habit_id, user["id"])).fetchone()
        if habit is None:
            raise HTTPException(404, "habit not found")
        if not habit["active"] or body.log_date > today:
            raise HTTPException(422, "check-ins require an active habit and a date no later than today")
        if habit["cadence"] == "weekdays" and date.fromisoformat(body.log_date).weekday() >= 5:
            raise HTTPException(422, "weekday habits require a weekday check-in")
        # Older clients toggle. Current clients specify the intended value, so a
        # retry or another tab completing the same day cannot undo a check-in.
        cursor = db.execute(
            "INSERT INTO habit_logs(id,habit_id,user_id,log_date,created_at,done) VALUES(?,?,?,?,?,COALESCE(?,1)) "
            "ON CONFLICT(habit_id,log_date) DO UPDATE SET done=COALESCE(?,1-habit_logs.done) "
            "WHERE ? IS NULL OR habit_logs.done<>excluded.done",
            (uuid4().hex, habit_id, user["id"], body.log_date, schedule.utc_stamp(datetime.now(UTC)),
             body.done, body.done, body.done),
        )
        result = _habits(db, user["id"], date.fromisoformat(today), habit_id)[0]
    if cursor.rowcount:
        bump()
    return result


def _journal_entries(db, uid: int, limit: int = -1) -> list[dict]:
    return [{**dict(row), "version": _life_version(row)} for row in db.execute(
        "SELECT * FROM journal_entries WHERE user_id=? ORDER BY entry_date DESC, created_at DESC, rowid DESC LIMIT ?",
        (uid, limit),
    )]


@app.get("/api/journal")
def list_journal(ctx=Depends(auth)):
    with get_db() as db:
        return {"journal_entries": _journal_entries(db, ctx["user"]["id"])}


@app.post("/api/journal", status_code=201)
def create_journal_entry(body: JournalCreate, ctx=Depends(auth)):
    return _create_journal_entry(body, ctx, check_only=False)


@app.post("/api/journal/receipt")
def create_journal_entry_receipt(body: JournalCreate, ctx=Depends(auth)):
    return _create_journal_entry(body, ctx, check_only=True)


def _create_journal_entry(body: JournalCreate, ctx, *, check_only):
    user = ctx["user"]
    stamp = schedule.utc_stamp(datetime.now(UTC))
    entry_id = uuid4().hex
    with get_db() as db:
        db.execute("BEGIN" if check_only else "BEGIN IMMEDIATE")
        receipt = _CreationReceipt(db, user["id"], "journal", user["id"], body, check_only)
        if check_only or receipt.record_id is not None:
            return {"id": receipt.record_id}
        db.execute(
            "INSERT INTO journal_entries(id,user_id,entry_date,mood,title,body,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?)",
            (entry_id, user["id"], body.entry_date or _today(user), body.mood or "calm", body.title or "", body.body, stamp, stamp),
        )
        return_value = dict(db.execute(
            "SELECT * FROM journal_entries WHERE id=? AND user_id=?", (entry_id, user["id"]),
        ).fetchone())
        receipt.save(db, entry_id)
    bump()
    return {**return_value, "version": _life_version(return_value)}


@app.patch("/api/journal/{entry_id}")
def patch_journal_entry(entry_id: str, body: JournalPatch, ctx=Depends(auth), if_match: str | None = Header(default=None)):
    uid = ctx["user"]["id"]
    changes = body.model_dump(exclude_none=True)
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        entry = db.execute("SELECT * FROM journal_entries WHERE id=? AND user_id=?", (entry_id, uid)).fetchone()
        if entry is None:
            raise HTTPException(404, "journal entry not found")
        _check_life_version(entry, if_match)
        if "entry_date" in changes and entry["source"] == "shutdown" and db.execute(
            "SELECT 1 FROM journal_entries WHERE user_id=? AND entry_date=? AND source='shutdown' AND id<>?",
            (uid, changes["entry_date"], entry_id),
        ).fetchone():
            raise HTTPException(409, "shutdown reflection already exists on that date")
        if changes:
            changes["updated_at"] = schedule.utc_stamp(datetime.now(UTC))
            fields = ", ".join(f"{key}=?" for key in changes)
            db.execute(f"UPDATE journal_entries SET {fields} WHERE id=? AND user_id=?", (*changes.values(), entry_id, uid))
            entry = db.execute("SELECT * FROM journal_entries WHERE id=? AND user_id=?", (entry_id, uid)).fetchone()
    if changes:
        bump()
    return {**dict(entry), "version": _life_version(entry)}


@app.delete("/api/journal/{entry_id}")
def delete_journal_entry(entry_id: str, ctx=Depends(auth), if_match: str | None = Header(default=None)):
    uid = ctx["user"]["id"]
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT * FROM journal_entries WHERE id=? AND user_id=?", (entry_id, uid)).fetchone()
        if not row:
            raise HTTPException(404, "journal entry not found")
        _check_life_version(row, if_match)
        trash_id = trash.archive_item(
            db, user_id=uid, cabin="life", entity_kind="journal_entry", original_id=entry_id,
            title_zh=row["title"] or row["body"][:40], title_en=row["title"] or row["body"][:40],
            subtitle_zh=row["entry_date"], subtitle_en=row["entry_date"],
            payload={"journal_entry": dict(row)},
        )
        db.execute("DELETE FROM journal_entries WHERE id=? AND user_id=?", (entry_id, uid))
    bump()
    return {"ok": True, "trash_id": trash_id}


@app.post("/api/life/vault", status_code=201)
def create_vault_item(body: VaultCreate, ctx=Depends(auth)):
    return _create_vault_item(body, ctx, check_only=False)


@app.post("/api/life/vault/receipt")
def create_vault_item_receipt(body: VaultCreate, ctx=Depends(auth)):
    return _create_vault_item(body, ctx, check_only=True)


def _create_vault_item(body: VaultCreate, ctx, *, check_only):
    uid = ctx["user"]["id"]
    with get_db() as db:
        db.execute("BEGIN" if check_only else "BEGIN IMMEDIATE")
        receipt = _CreationReceipt(db, uid, "vault", uid, body, check_only)
        if check_only or receipt.record_id is not None:
            return {"id": receipt.record_id}
        vid = seed.add_vault_item(db, uid, body.kind, body.title, body.title, body.expiry_date, body.cadence_days, body.note, body.note)
        db.execute(
            "UPDATE life_vault SET amount=?, currency=?, billing_cycle=? WHERE id=?",
            (body.amount, body.currency, body.billing_cycle, vid),
        )
        receipt.save(db, vid)
    bump()
    return {"id": vid}


@app.post("/api/life/vault/parse")
def parse_vault_item(body: VaultParseReq, ctx=Depends(auth)):
    uid = ctx["user"]["id"]
    if not body.text.strip() and not body.image_data_url.strip():
        raise HTTPException(422, "provide text or image")
    with get_db() as db:
        iggy = db.execute("SELECT * FROM personal_agents WHERE user_id=? AND slug='iggy'", (uid,)).fetchone()
    llm.reset_call_diagnostic()
    with get_db() as db:
        live = llm.try_live_vault_parse(db, uid, iggy, text=body.text, image_data_url=body.image_data_url)
        if live and live.get("draft"):
            llm.record_usage(db, uid, "iggy", live["model"], "vault_parse",
                             live["prompt_tokens"], live["completion_tokens"], "Life Vault parse",
                             receipt=live)
            return {"draft": live["draft"], "engine": llm.last_call_diagnostic()}
    local = llm.vault_text_draft(body.text, _today(ctx["user"]))
    return {"draft": local, "engine": llm.last_call_diagnostic()}


@app.patch("/api/life/vault/{item_id}")
def patch_vault_item(item_id: int, body: VaultPatch, ctx=Depends(auth), if_match: str | None = Header(default=None)):
    uid = ctx["user"]["id"]
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT * FROM life_vault WHERE id=? AND user_id=?", (item_id, uid)).fetchone()
        if not row:
            raise HTTPException(404, "vault item not found")
        _check_life_version(row, if_match)
        new_expiry = body.expiry_date or row["expiry_date"]
        if body.renew:
            if body.model_fields_set != {"renew"}:
                raise HTTPException(422, "renewal and edits must be separate")
            if (row["expiry_date"], row["billing_cycle"]) != (body.renew.expiry_date, body.renew.billing_cycle):
                raise HTTPException(409, "the expiry date or cycle changed")
        if body.renew or body.renew_days:
            try:
                base = max(date.fromisoformat(row["expiry_date"]), date.fromisoformat(_today(ctx["user"])))
                renewed = body.renew.next_expiry(base) if body.renew else base + timedelta(days=body.renew_days)
                new_expiry = renewed.isoformat()
            except (ValueError, OverflowError):
                raise HTTPException(422, "correct the expiry date before renewing") from None
        new_title_zh = body.title if body.title is not None else row["title_zh"]
        new_title_en = body.title if body.title is not None else row["title_en"]
        new_kind = body.kind if body.kind is not None else row["kind"]
        new_note_zh = body.note if body.note is not None else row["note_zh"]
        new_note_en = body.note if body.note is not None else row["note_en"]
        new_cadence = body.cadence_days if body.cadence_days is not None else row["cadence_days"]
        new_amount = body.amount if body.amount is not None else row["amount"]
        new_currency = body.currency if body.currency is not None else row["currency"]
        new_cycle = body.billing_cycle if body.billing_cycle is not None else row["billing_cycle"]
        db.execute(
            "UPDATE life_vault SET title_zh=?, title_en=?, kind=?, expiry_date=?, cadence_days=?, "
            "note_zh=?, note_en=?, amount=?, currency=?, billing_cycle=?, updated_at=? WHERE id=?",
            (new_title_zh, new_title_en, new_kind, new_expiry, new_cadence,
             new_note_zh, new_note_en, new_amount, new_currency, new_cycle, int(time.time()), item_id),
        )
    bump()
    return {"ok": True, "expiry_date": new_expiry}


@app.delete("/api/life/vault/{item_id}")
def delete_vault_item(item_id: int, ctx=Depends(auth), if_match: str | None = Header(default=None)):
    uid = ctx["user"]["id"]
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT * FROM life_vault WHERE id=? AND user_id=?", (item_id, uid)).fetchone()
        if not row:
            raise HTTPException(404, "vault item not found")
        _check_life_version(row, if_match)
        trash_id = trash.archive_item(
            db, user_id=uid, cabin="life", entity_kind="vault_item", original_id=item_id,
            title_zh=row["title_zh"], title_en=row["title_en"],
            subtitle_zh=f"{row['kind']} · {row['expiry_date']}", subtitle_en=f"{row['kind']} · {row['expiry_date']}",
            payload={"vault_item": dict(row)},
        )
        db.execute("DELETE FROM life_vault WHERE id=? AND user_id=?", (item_id, uid))
    bump()
    return {"ok": True, "trash_id": trash_id}


@app.post("/api/rituals/kickoff/preview")
def preview_kickoff(body: KickoffReq, ctx=Depends(auth)):
    return _daily_ritual(body, ctx, preview=True)


@app.post("/api/rituals/kickoff/receipt")
def kickoff_receipt(body: KickoffReq, ctx=Depends(auth)):
    return _daily_ritual(body, ctx, receipt=True)


@app.post("/api/rituals/kickoff")
def ritual_kickoff(body: KickoffReq, ctx=Depends(auth)):
    return _daily_ritual(body, ctx)


@app.post("/api/rituals/shutdown/preview")
def preview_shutdown(body: ShutdownReq, ctx=Depends(auth)):
    return _daily_ritual(body, ctx, preview=True)


@app.post("/api/rituals/shutdown/receipt")
def shutdown_receipt(body: ShutdownReq, ctx=Depends(auth)):
    return _daily_ritual(body, ctx, receipt=True)


@app.post("/api/rituals/shutdown")
def ritual_shutdown(body: ShutdownReq, ctx=Depends(auth)):
    return _daily_ritual(body, ctx)


def _daily_ritual(body, ctx, *, preview=False, receipt=False):
    uid = ctx["user"]["id"]
    morning = isinstance(body, KickoffReq)
    mode = "kickoff" if morning else "shutdown"
    if receipt and not body.request_id:
        raise HTTPException(422, "request_id required")
    with get_db() as db:
        db.execute("BEGIN" if preview or receipt else "BEGIN IMMEDIATE")
        user = db.execute("SELECT * FROM users WHERE id=? AND is_active=1", (uid,)).fetchone()
        if not user:
            raise HTTPException(401, "session expired")
        if not preview and body.request_id:
            # A lost reply can be checked after midnight or a subsequent edit.
            # Never keep a second copy of the reflection or task titles here.
            fingerprint = rituals.digest([mode, body.model_dump(exclude_unset=True)])
            saved = db.execute("SELECT digest,result_json FROM ritual_receipts WHERE user_id=? AND request_id=?",
                               (uid, body.request_id)).fetchone()
            if saved:
                if saved["digest"] != fingerprint:
                    raise HTTPException(409, "ritual request changed")
                return json.loads(saved["result_json"])
            if receipt:
                return None
        today = _today(user)
        if body.expected_date is not None and body.expected_date != today:
            raise HTTPException(412, "ritual date changed")
        if not morning and not preview:
            entry = db.execute(
                "SELECT * FROM journal_entries WHERE user_id=? AND entry_date=? AND source='shutdown'", (uid, today),
            ).fetchone()
            if body.expected_date is not None or "expected_note_version" in body.model_fields_set:
                if (body.expected_note_version or None) != (_life_version(entry) if entry else None):
                    raise HTTPException(412, "shutdown reflection changed")
        plan = (rituals.kickoff(db, user, today, body, _task_role, ROLES_WRITE) if morning
                else rituals.shutdown(db, user, today, body, _task_role))
        if preview:
            return plan
        if body.expected_version is not None and body.expected_version != plan["version"]:
            raise HTTPException(412, "ritual plan changed")
        result = (_apply_kickoff(db, uid, today, plan) if morning
                  else _apply_shutdown(db, uid, today, plan, body, entry))
        if body.request_id:
            db.execute("INSERT INTO ritual_receipts(user_id,request_id,digest,result_json) VALUES(?,?,?,?)",
                       (uid, body.request_id, fingerprint, json.dumps(result)))
    bump()
    return result


def _apply_kickoff(db, uid, today, plan):
    capacity = plan["capacity_hours"]
    db.execute("UPDATE users SET daily_capacity_hours=? WHERE id=?", (capacity, uid))
    slotted, already, skipped = 0, 0, []
    for item in plan["items"]:
        tid = item["id"]
        if item["reason"] == "already":
            already += 1
        elif item["reason"] != "scheduled":
            skipped.append({k: item[k] for k in ("id", "reason", "alternatives") if k in item})
        else:
            seed.add_block(db, uid, today, item["start"], item["end"], item["title"]["zh"], item["title"]["en"],
                           "human", "focus", source="kickoff", task_id=tid)
            slotted += 1
            if item["advance"]:
                db.execute("UPDATE tasks SET status='in_progress', updated_at=? WHERE id=?", (int(time.time()), tid))
    schedule.recompute_conflicts(db, uid, today)
    extra_zh = f" {already} 项已有安排。" if already else ""
    extra_en = f" {already} already scheduled." if already else ""
    if skipped:
        extra_zh += f" {len(skipped)} 项未排入。"
        extra_en += f" {len(skipped)} not scheduled."
    seed.add_triage(
        db, uid, "briefing", "navi", "kickoff",
        f"晨间开舱完成。每日容量 {capacity:g} 小时，新安排 {slotted} 个专注块。{extra_zh}",
        f"Morning kickoff complete. Daily capacity {capacity:g}h, {slotted} new focus block(s).{extra_en}",
    )
    return {"ok": True, "slotted": slotted, "already": already, "skipped": skipped, "capacity_hours": capacity}


def _apply_shutdown(db, uid, today, plan, body, entry):
    dnd = plan["focus_dnd"]
    if body.enable_dnd is not None and body.enable_dnd != dnd:
        dnd = body.enable_dnd
        db.execute("UPDATE users SET focus_dnd=? WHERE id=?", (int(dnd), uid))
    moves = [item for item in plan["items"] if item["reason"] == "scheduled"]
    rolled = len(moves)
    remaining = len(plan["items"]) - rolled
    if body.roll_unfinished:
        tomorrow = plan["target_date"]
        db.executemany("UPDATE schedule_blocks SET date=?,start_time=?,end_time=?,conflict=0 WHERE id=? AND user_id=?",
                       [(tomorrow, m["start"], m["end"], m["id"], uid) for m in moves])
        schedule.recompute_conflicts(db, uid, today)
        if moves:
            schedule.recompute_conflicts(db, uid, tomorrow)
        heartbeat.reconcile_conflict_notices(db, uid)
    if body.note and (not entry or body.note != entry["body"]):
        stamp = schedule.utc_stamp(datetime.now(UTC))
        db.execute(
            "INSERT INTO journal_entries(id,user_id,entry_date,body,source,created_at,updated_at) "
            "VALUES(?,?,?,?,'shutdown',?,?) "
            "ON CONFLICT(user_id,entry_date) WHERE source='shutdown' "
            "DO UPDATE SET body=excluded.body, updated_at=excluded.updated_at",
            (uuid4().hex, uid, today, body.note, stamp, stamp),
        )
    note_zh = " 复盘已保存到生活舱。" if body.note else ""
    note_en = " Reflection saved to Life." if body.note else ""
    dnd_zh, dnd_en = ("已开启", "enabled") if dnd else ("已关闭", "disabled")
    extra_zh = f" {remaining} 项保留原时间。" if remaining else ""
    extra_en = f" {remaining} unchanged." if remaining else ""
    seed.add_triage(
        db, uid, "briefing", "navi", "shutdown",
        f"晚间收工完成。已顺延 {rolled} 个冲突专注块至明日，日历专注静音{dnd_zh}。{extra_zh}{note_zh}",
        f"Evening shutdown complete. Moved {rolled} conflicting focus block(s) to tomorrow. Calendar focus mute {dnd_en}.{extra_en}{note_en}",
    )
    return {"ok": True, "rolled": rolled, "remaining": remaining, "focus_dnd": dnd}


# ---- Prism ecosystem bridge ----
@app.post("/api/bridge/prism", status_code=201)
def bridge_prism_event(body: PrismBridgeReq, request: Request):
    header_key = request.headers.get("X-Orbit-Bridge-Key", "")
    with get_db() as db:
        bridge_key = ops.get_bridge_key(db)
        if bridge_key and header_key and hmac.compare_digest(header_key, bridge_key):
            row = db.execute("SELECT * FROM users WHERE is_active=1 ORDER BY is_owner DESC, id ASC LIMIT 1").fetchone()
            if not row:
                raise HTTPException(404, "no user")
            user = dict(row)
        else:
            srow = _session(request, db)
            user = dict(db.execute("SELECT * FROM users WHERE id=?", (srow["user_id"],)).fetchone())
        uid = user["id"]
        today = _today(user)
        title_en = body.title_en or body.title_zh
        sum_zh = body.summary_zh or f"来自 Prism 投研平台事件桥接（{body.kind}）"
        sum_en = body.summary_en or f"Bridged from Prism research platform ({body.kind})"
        if body.event_time:
            end_s = schedule.clock(min(schedule.minutes(body.event_time) + 45, 23 * 60 + 55))
            tid = seed.add_triage(
                db, uid, "action", "forge", "schedule_proposal",
                f"Prism 事件：{body.title_zh}（{body.event_time}）",
                f"Prism event: {title_en} ({body.event_time})",
                [f"摘要：{sum_zh}", f"建议锁入今日 {body.event_time}–{end_s} 复盘时间块"],
                [f"Summary: {sum_en}", f"Suggested review block: {body.event_time}–{end_s} today"],
                payload={"date": today, "start": body.event_time, "end": end_s, "title_zh": body.title_zh, "title_en": title_en, "block_kind": "focus"},
            )
        else:
            tid = seed.add_triage(
                db, uid, "briefing", "forge", "prism_bridge",
                f"Prism 脉搏：{body.title_zh}", f"Prism pulse: {title_en}",
                [sum_zh], [sum_en],
            )
    bump()
    return {"ok": True, "triage_id": tid}


@app.post("/api/bridge/prism/demo-sync", status_code=201)
def bridge_prism_demo_sync(ctx=Depends(auth)):
    uid = ctx["user"]["id"]
    with get_db() as db:
        tid1 = seed.add_triage(
            db, uid, "action", "forge", "schedule_proposal",
            "Prism 投研事件：美股 CPI 公布与持仓复盘（20:30 上海）",
            "Prism research event: US CPI release & portfolio review (20:30 SHA)",
            ["结论：建议 20:30–21:15 锁定复盘块，避开晚间休息时段", "来源：Prism 风向雷达 + 期货主力换月监控"],
            ["Proposal: lock 20:30–21:15 review block before quiet hours", "Source: Prism Event Radar + Futures roll monitor"],
            payload={"start": "20:30", "end": "21:15", "title_zh": "CPI 与持仓复盘（Prism）", "title_en": "CPI & Portfolio Review (Prism)"},
        )
        tid2 = seed.add_triage(
            db, uid, "briefing", "scout", "prism_bridge",
            "Prism 期货巡检：棉花 CF / 黄金 AU 期限结构异动，已附报告链接至工作舱。",
            "Prism Futures radar: CF & AU term-structure shift; brief linked in Work.",
        )
    bump()
    return {"ok": True, "created": [tid1, tid2]}


@app.post("/api/bridge/prism/sync")
def bridge_prism_sync(ctx=Depends(auth)):
    if config.demo_enabled():
        return bridge_prism_demo_sync(ctx=ctx)
    uid = ctx["user"]["id"]
    with get_db() as db:
        configured = bool(ops.get_bridge_key(db))
        recent = db.execute(
            "SELECT COUNT(*) FROM triage_items WHERE user_id=? AND kind='prism_bridge' AND status='pending'",
            (uid,),
        ).fetchone()[0]
    return {
        "ok": True,
        "mode": "live_webhook",
        "configured": configured,
        "pending_events": int(recent or 0),
        "created": [],
        "message": {
            "zh": f"Prism 实时桥接已就绪（当前 {recent} 条待处理事件；外部事件通过 /api/bridge/prism 推送）。" if configured else "尚未在 Ops 控制台配置 Prism Bridge Key，不会注入模拟行情事件。",
            "en": f"Prism live bridge ready ({recent} pending events; external feeds push to /api/bridge/prism)." if configured else "Prism Bridge Key is not configured in Ops; no synthetic events injected.",
        },
    }


@app.post("/api/schedule/reflow")
def reflow(dry_run: bool = False, date: str | None = None, ctx=Depends(auth), expected_version: str | None = None):
    uid = ctx["user"]["id"]
    with get_db() as db:
        day = _today(ctx["user"]) if date is None else date
        try:
            if not re.fullmatch(DATE_RE, day):
                raise ValueError
            datetime.strptime(day, "%Y-%m-%d")
        except ValueError as exc:
            raise HTTPException(422, "invalid schedule date") from exc
        db.execute("BEGIN" if dry_run else "BEGIN IMMEDIATE")
        try:
            result = schedule.reflow(db, uid, day, dry_run=dry_run, expected_version=expected_version)
        except schedule.ReflowChanged as exc:
            raise HTTPException(409, "reflow changed") from exc
        if not dry_run:
            heartbeat.reconcile_conflict_notices(db, uid)
    if not dry_run:
        bump()
    return result


@app.get("/api/calendar/{token}.ics")
def calendar_feed(token: str):
    with get_db() as db:
        db.execute("BEGIN")
        user = db.execute("SELECT id,home_timezone FROM users WHERE ics_token=? AND is_active=1", (token,)).fetchone()
        if not user:
            raise HTTPException(404, "not found", headers=PUBLIC_LINK_HEADERS)
        rows = db.execute(
            "SELECT id,date,start_time,end_time,title_en FROM schedule_blocks WHERE user_id=? AND track='human' "
            "ORDER BY date,start_time", (user["id"],),
        ).fetchall()
    return PlainTextResponse(schedule.ics_feed(rows, token, user["home_timezone"]), media_type="text/calendar; charset=utf-8",
                             headers=PUBLIC_LINK_HEADERS)


# ---- agents & channels ----
def _user_memories(db, uid: int) -> list[dict]:
    today = timezones.today_in(db.execute("SELECT home_timezone FROM users WHERE id=?", (uid,)).fetchone()[0])
    result = []
    for row in db.execute(
        "SELECT c.*,p.end_date AS trip_end FROM companion_memories c LEFT JOIN projects p ON p.id=c.project_id "
        "WHERE c.user_id=? ORDER BY c.created_at DESC,c.id DESC", (uid,)
    ):
        memory = agent_brain.memory_row(row)
        end = memory.pop("trip_end")
        if memory["scope"] == "trip" and (not end or end < today):
            memory["expired"] = True
        if memory["rule_json"].get("valid_until", "9999-12-31") < today:
            memory["expired"] = True
        result.append(memory)
    return result


def _validate_agent_key(db, uid: int, key: str) -> None:
    slug = agent_brain.AGENT_ALIASES.get(key, key)
    if not db.execute("SELECT 1 FROM personal_agents WHERE user_id=? AND slug IN (?,?)", (uid, key, slug)).fetchone():
        raise HTTPException(422, "unknown companion")


@app.get("/api/memories")
def memories_list(ctx=Depends(auth)):
    with get_db() as db:
        return _user_memories(db, ctx["user"]["id"])


def _check_memory_scope(db, user, fields):
    uid = user["id"]
    scoped = fields["scope"] in ("project", "trip")
    project = fields["project_id"]
    if scoped != (project is not None):
        raise HTTPException(422, "select a project for a scoped memory only")
    if scoped:
        _need_role(db, project, uid, write=False)
        if fields["scope"] == "trip" and not db.execute(
            "SELECT 1 FROM projects WHERE id=? AND domain='trip' AND start_date!='' AND end_date>=start_date", (project,)
        ).fetchone():
            raise HTTPException(422, "select a trip with known start and end dates")
    if fields["scope"] == "once" and not fields["expires_at"]:
        tomorrow = date.fromisoformat(_today(user)) + timedelta(days=1)
        fields["expires_at"] = int(datetime.combine(tomorrow, datetime.min.time(), ZoneInfo(user["home_timezone"])).timestamp())
    if fields["exception"]:
        rule = json.loads(agent_brain.memory_rule_json(fields["category"], fields["content"], db, uid, True))
        if not rule or not (rule.get("valid_until") or fields["expires_at"] or fields["scope"] == "trip"):
            raise HTTPException(422, "an exception needs a specific date and time window")


@app.post("/api/memories", status_code=201)
def memory_create(body: MemoryCreate, ctx=Depends(auth)):
    uid = ctx["user"]["id"]
    with get_db() as db:
        _validate_agent_key(db, uid, body.agent_key)
        fields = body.model_dump()
        _check_memory_scope(db, ctx["user"], fields)
        memory = agent_brain.create_memory(db, uid, **fields)
    bump()
    return memory


@app.patch("/api/memories/{memory_id}")
def memory_patch(memory_id: str, body: MemoryPatch, ctx=Depends(auth)):
    uid = ctx["user"]["id"]
    changes = {k: v for k, v in body.model_dump(exclude_unset=True).items()
               if v is not None or k in ("project_id", "expires_at")}
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT * FROM companion_memories WHERE id=? AND user_id=?", (memory_id, uid)).fetchone()
        if not row:
            raise HTTPException(404, "memory not found")
        if not changes:
            return agent_brain.memory_row(row)
        if "agent_key" in changes:
            _validate_agent_key(db, uid, changes["agent_key"])
        fields = {**dict(row), **changes}
        _check_memory_scope(db, ctx["user"], fields)
        changes["expires_at"] = fields["expires_at"]
        if {"category", "content", "exception"} & changes.keys():
            changes["rule_json"] = agent_brain.memory_rule_json(
                fields["category"], fields["content"], db, uid, fields["exception"],
            )
        changes["updated_at"] = timezones.datetime.now(timezones.UTC).isoformat()
        fields = ",".join(f"{column}=?" for column in changes)
        db.execute(f"UPDATE companion_memories SET {fields} WHERE id=? AND user_id=?", (*changes.values(), memory_id, uid))
        memory = agent_brain.memory_row(
            db.execute("SELECT * FROM companion_memories WHERE id=? AND user_id=?", (memory_id, uid)).fetchone()
        )
    bump()
    return memory


@app.delete("/api/memories/{memory_id}")
def memory_delete(memory_id: str, ctx=Depends(auth)):
    uid = ctx["user"]["id"]
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT * FROM companion_memories WHERE id=? AND user_id=?", (memory_id, uid)).fetchone()
        if not row:
            raise HTTPException(404, "memory not found")
        trash_id = trash.archive_item(
            db, user_id=uid, cabin="agents", entity_kind="memory", original_id=memory_id,
            title_zh=row["content"][:60], title_en=row["content"][:60],
            subtitle_zh=row["category"], subtitle_en=row["category"],
            payload={"memory": dict(row)},
        )
        db.execute("DELETE FROM companion_memories WHERE id=? AND user_id=?", (memory_id, uid))
    bump()
    return {"ok": True, "trash_id": trash_id}


@app.post("/api/agents/run-duty")
def run_duty(body: DutyRequest | None = None, ctx=Depends(auth)):
    user = ctx["user"]
    key = body.agent_key if body else None
    with get_db() as db:
        if key:
            _validate_agent_key(db, user["id"], key)
        runs = heartbeat.run_user_duties(db, user["id"], user["locale"], key)
        changed = db.total_changes > 0
    if changed:
        bump()
    return {"runs": runs}


def _undo_conflict(db, uid, exc):
    if isinstance(exc, action_receipts.UndoConflict):
        locale = db.execute("SELECT locale FROM users WHERE id=?", (uid,)).fetchone()[0]
        if locale != "en":
            return HTTPException(409, exc.zh)
    return HTTPException(409, str(exc))


@app.post("/api/agents/runs/{run_id}/undo")
def undo_duty(run_id: str, ctx=Depends(auth)):
    with get_db() as db:
        try:
            # Revalidate the live task and slot while they still exist. If reversal
            # fails, roll back any receipt changes in this same transaction.
            db.execute("BEGIN IMMEDIATE")
            _sync_undone_chat_run(db, ctx["user"]["id"], run_id)
            run = heartbeat.undo_autopilot_run(db, ctx["user"]["id"], run_id)
        except LookupError as exc:
            raise HTTPException(404, "duty run not found") from exc
        except ValueError as exc:
            raise _undo_conflict(db, ctx["user"]["id"], exc) from exc
    bump()
    return run


@app.patch("/api/agents/{agent_id}")
def patch_agent(agent_id: int, body: AgentPatch, ctx=Depends(auth)):
    changes = {k: v for k, v in {
        "autonomy_gear": body.autonomy_gear,
        "animal_id": body.animal_id,
        "avatar_style": body.avatar_style,
        "primary_model": ops.normalize_model_id(body.primary_model) if body.primary_model is not None else None,
        "fallback_model": ops.normalize_model_id(body.fallback_model) if body.fallback_model is not None else None,
        "monthly_budget_cny": body.monthly_budget_cny,
    }.items() if v is not None}
    if not changes:
        raise HTTPException(422, "nothing to update")
    with get_db() as db:
        row = db.execute("SELECT id FROM personal_agents WHERE id=? AND user_id=?", (agent_id, ctx["user"]["id"])).fetchone()
        if not row:
            raise HTTPException(404, "agent not found")
        for key, value in changes.items():
            db.execute(f"UPDATE personal_agents SET {key}=? WHERE id=?", (value, agent_id))
        agent = db.execute("SELECT * FROM personal_agents WHERE id=?", (agent_id,)).fetchone()
    bump()
    return {"ok": True, "avatar_url": mascots.avatar_url(agent["animal_id"], agent["avatar_style"])}


@app.patch("/api/notifications/policy")
def notification_policy_update(body: NotificationPolicy, ctx=Depends(auth), x_orbit_expected: str | None = Header(default=None)):
    uid = ctx["user"]["id"]
    changes = body.model_dump(exclude_unset=True)
    if not changes or None in changes.values():
        raise HTTPException(422, "specify a notification preference")
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        _check_expected_settings(x_orbit_expected, changes, notify.policy(db, uid))
        result = notify.set_policy(db, uid, **changes)
    bump()
    return result


def _channel_version(row):
    fields = ["user_id", "id", "provider", "enabled", "webhook_url", "respect_focus_dnd", "min_tier"]
    return hashlib.sha256(json.dumps([row[k] for k in fields]).encode()).hexdigest()


def _briefing_version(db, user, policy):
    targets = [key.hex() for key, _, _ in notify.recipients(db, user["id"])]
    snapshot = [user["id"], user["home_timezone"], user["quiet_hours"], user["focus_dnd"], policy, targets]
    return hashlib.sha256(json.dumps(snapshot, sort_keys=True).encode()).hexdigest()


@app.patch("/api/channels/{channel_id}")
def patch_channel(channel_id: int, body: ChannelPatch, ctx=Depends(auth), if_match: str | None = Header(default=None)):
    changes = {k: (int(v) if isinstance(v, bool) else v) for k, v in body.model_dump().items() if v is not None}
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT * FROM notification_channels WHERE id=? AND user_id=?", (channel_id, ctx["user"]["id"])).fetchone()
        if not row:
            raise HTTPException(404, "channel not found")
        if if_match is not None and if_match != f'"{_channel_version(row)}"':
            raise HTTPException(412, "channel changed")
        toggle_push = row["provider"] == "webpush" and changes.get("enabled", row["enabled"]) != row["enabled"]
        if toggle_push and row["enabled"]:
            notify.clear_device_deliveries(db, row["user_id"])
        for key, value in changes.items():
            db.execute(f"UPDATE notification_channels SET {key}=? WHERE id=?", (value, channel_id))
        if toggle_push and not row["enabled"]:
            notify.clear_device_deliveries(db, row["user_id"])
    bump()
    return {"ok": True}


class PushSubscribeReq(Body):
    endpoint: str = Field(min_length=12, max_length=2048)
    p256dh: str = Field(min_length=40, max_length=256)
    auth: str = Field(min_length=16, max_length=128)
    device_label: str = Field(default="", max_length=80)
    direct_client_id: str = Field(default="", max_length=80)
    retire_direct_client_id: str = Field(default="", max_length=80, pattern="^([A-Za-z0-9_-]{8,80})?$")


class DirectPushSubscribeReq(Body):
    client_id: str = Field(min_length=8, max_length=80, pattern="^[A-Za-z0-9_-]+$")
    device_label: str = Field(default="", max_length=80)
    only_if_missing: bool = False


class QuickIngestReq(ReceiptedCreate):
    review_bookings: bool = False
    review_expenses: bool = False
    review_vault: bool = False
    review_tasks: bool = False
    visibility: Literal["shared", "private"] | None = None
    text: str = Field(default="", max_length=6000)
    image_data_url: str = Field(default="", max_length=4_500_000)
    filename: str = Field(default="", max_length=120)
    target: Literal["auto", "booking", "expense", "vault", "task"] = "auto"
    trip_id: int | None = Field(default=None, strict=True, gt=0, le=2**63 - 1)


def _get_or_create_ingest_token(db, uid: int, *, rotate: bool = False) -> str:
    if not rotate:
        row = db.execute("SELECT raw_token FROM user_ingest_tokens WHERE user_id=?", (uid,)).fetchone()
        if row and row["raw_token"]:
            return row["raw_token"]
    raw = "orb_ing_" + secrets.token_urlsafe(24)
    digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()
    now_ts = int(time.time())
    db.execute(
        "INSERT OR REPLACE INTO user_ingest_tokens(user_id,token_hash,raw_token,created_at,last_used_at) VALUES(?,?,?,?,0)",
        (uid, digest, raw, now_ts),
    )
    return raw


def _detect_quick_ingest_target(text: str, has_image: bool, has_trip: bool) -> str:
    if has_image:
        return "booking"
    raw = (text or "").strip()
    low = raw.lower()
    # Booking text can include passport instructions. An identifier alone
    # (e.g. a plan reference that looks like a flight number) is weaker evidence.
    if re.search(r"航班|机票|登机|航站楼|入住|退房|酒店|旅馆|民宿|确认号|flight|hotel|ryokan|check-in|boarding", low):
        return "booking"
    if re.search(
        r"证照|证件|护照|签证|身份证|驾照|驾驶证|保修|订阅|会员|续费|扣费|续订|到期|年付|月付|"
        r"icloud|netflix|spotify|chatgpt|passport|subscription|renewal|next billing|next charge|warranty",
        low,
    ):
        return "vault"
    if travel._BOOKING_NUMBER.search(raw) or (travel.is_rail_transit(raw) and re.search(r"\d{1,2}:\d{2}", raw)):
        return "booking"
    if has_trip and re.search(r"合计|总计|实付|小票|消费|买单|人民币|cny|rmb|jpy|日元|円|usd|eur|gbp|hkd|sgd|[¥￥$€£]\s*\d+|\d+\s*元", low):
        return "expense"
    return "vault" if re.search(r"\bvisa\b", low) else "task"


def _push_targets_version(uid, rows):
    # Bind the review to actual destinations, not last-use timestamps or
    # device labels alone. The keys and endpoints never leave the server.
    fields = ("id", "endpoint", "p256dh", "auth", "direct_client_id", "device_label")
    targets = sorted(tuple(r[key] for key in fields) for r in rows)
    return hashlib.sha256(json.dumps([uid, targets]).encode()).hexdigest()


def _ingest_token_version(uid: int, token: str) -> str:
    # Bind to the account and token, never its last-use time or stored login digest.
    return hashlib.sha256(f"orbit-ingest-version:{uid}:{token}".encode()).hexdigest()


def _test_receipt(row):
    status = row["test_status"]
    if status is None:
        return None
    if status in ("delivered_direct", "delivered_webpush") and row["test_time"] < int(time.time()) - 86400:
        status = "expired"
    return {"status": status, "created_at": row["test_time"]}


@app.get("/api/pwa/status")
def pwa_status(request: Request, ctx=Depends(auth)):
    uid = ctx["user"]["id"]
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        if _session(request, db)["user_id"] != uid:
            raise HTTPException(409, "session changed")
        _, vapid_pub = webpush.get_or_create_vapid_keys(db)
        ingest_token = _get_or_create_ingest_token(db, uid)
        rows = db.execute(
            "SELECT s.*,l.status AS test_status,l.created_at AS test_time FROM push_subscriptions s "
            "LEFT JOIN notification_logs l ON l.user_id=s.user_id AND l.id=s.last_test_id "
            "WHERE s.user_id=? ORDER BY s.id DESC", (uid,),
        ).fetchall()
        subs = [
            {
                "id": r["id"],
                "device_label": r["device_label"] or "PWA",
                "mode": "direct" if r["endpoint"].startswith(webpush.DIRECT_ENDPOINT_PREFIX) else "webpush",
                "client_id": (
                    r["endpoint"][len(webpush.DIRECT_ENDPOINT_PREFIX):]
                    if r["endpoint"].startswith(webpush.DIRECT_ENDPOINT_PREFIX)
                    else (r["direct_client_id"] or "")
                ),
                "created_at": r["created_at"],
                "last_used_at": r["last_used_at"],
                "last_test_id": r["last_test_id"],
                "test_receipt": _test_receipt(r),
            }
            for r in rows
        ]
    return {
        "vapid_public_key": vapid_pub,
        "subscriptions_version": _push_targets_version(uid, rows),
        "subscriptions": subs,
        "ingest_token": ingest_token,
        "ingest_token_version": _ingest_token_version(uid, ingest_token),
        "ingest_endpoint": "/api/pwa/quick-ingest",
    }


def _infer_push_device_label(ua: str, requested: str = "", model_hint: str = "") -> str:
    clean = (requested or "").strip()
    combined = f"{ua or ''} {model_hint or ''}".lower()
    is_oppo = any(k in combined for k in ("oppo", "coloros", "heytap", "cph", "pjd", "pgu", "pkh", "phn", "pjz", "pjh", "oneplus", "find n"))
    if clean:
        if clean == "Android" and is_oppo:
            return "Android · OPPO"
        return clean[:80]
    if "iphone" in combined or "ipad" in combined:
        return "iPhone / iPad"
    if "android" in combined:
        return "Android · OPPO" if is_oppo else "Android"
    if "mac" in combined:
        return "Mac"
    return "Desktop"


def _push_user(request: Request, ctx=Depends(auth)):
    if request.headers.get("X-Orbit-Temporary") == "1":
        raise HTTPException(403, "Notifications are disabled on a shared device.")
    return ctx


def _require_device_notifications(db, uid):
    if not webpush.device_notifications_enabled(db, uid):
        raise HTTPException(409, "device notifications paused")


@app.post("/api/pwa/push/subscribe", status_code=201)
def pwa_push_subscribe(body: PushSubscribeReq, request: Request, ctx=Depends(_push_user)):
    uid = ctx["user"]["id"]
    if body.direct_client_id and body.retire_direct_client_id:
        raise HTTPException(400, "conflicting device routes")
    if not webpush.validate_push_endpoint(body.endpoint):
        raise HTTPException(400, "invalid or disallowed push endpoint")
    if not webpush.validate_subscription_keys(body.p256dh, body.auth):
        raise HTTPException(400, "invalid push subscription keys")
    ua = (request.headers.get("user-agent") or "")[:200]
    model_hint = (request.headers.get("sec-ch-ua-model") or "").strip('" ')[:60]
    label = _infer_push_device_label(ua, body.device_label, model_hint)
    direct_cid = "".join(ch for ch in (body.direct_client_id or "").strip() if ch.isalnum() or ch in ("_", "-"))[:80]
    now_ts = int(time.time())
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        _session(request, db)  # The browser could have signed out during endpoint validation.
        _require_device_notifications(db, uid)
        # The same browser can re-use a PushSubscription after an account
        # switch. An endpoint alone (or a direct fallback id) is not proof.
        db.execute("DELETE FROM push_subscriptions WHERE user_id!=? AND endpoint=? AND p256dh=? AND auth=?",
                   (uid, body.endpoint.strip(), body.p256dh.strip(), body.auth.strip()))
        # A key rotation invalidates pending notifications of the old device.
        db.execute("DELETE FROM push_subscriptions WHERE user_id=? AND endpoint=? AND (p256dh!=? OR auth!=?)",
                   (uid, body.endpoint.strip(), body.p256dh.strip(), body.auth.strip()))
        webpush.retire_device_routes(db, uid, direct_cid, body.endpoint.strip())
        if body.retire_direct_client_id:
            # Legacy iOS/desktop Direct is not an Android fallback. A successful
            # upgrade may retire only this account's exact Direct endpoint.
            db.execute("DELETE FROM push_subscriptions WHERE user_id=? AND endpoint=?",
                       (uid, webpush.DIRECT_ENDPOINT_PREFIX + body.retire_direct_client_id))
        db.execute(
            "INSERT INTO push_subscriptions(user_id,endpoint,p256dh,auth,device_label,user_agent,direct_client_id,created_at,last_used_at) "
            "VALUES(?,?,?,?,?,?,?,?,?) "
            "ON CONFLICT(user_id,endpoint) DO UPDATE SET p256dh=excluded.p256dh, auth=excluded.auth, "
            "device_label=excluded.device_label, user_agent=excluded.user_agent, "
            "direct_client_id=excluded.direct_client_id, last_used_at=excluded.last_used_at",
            (uid, body.endpoint.strip(), body.p256dh.strip(), body.auth.strip(), label, ua, direct_cid, now_ts, now_ts),
        )
        row = db.execute(
            "SELECT id, device_label, created_at, last_used_at FROM push_subscriptions WHERE user_id=? AND endpoint=?",
            (uid, body.endpoint.strip()),
        ).fetchone()
    bump()
    return {**dict(row), "mode": "webpush", "client_id": direct_cid}


@app.post("/api/pwa/push/verify")
def pwa_push_verify(body: PushSubscribeReq, request: Request, ctx=Depends(_push_user)):
    """Read back one registration after a lost acknowledgement, without replaying enrollment."""
    uid = ctx["user"]["id"]
    with get_db() as db:
        db.execute("BEGIN")
        if _session(request, db)["user_id"] != uid:
            raise HTTPException(409, "session changed")
        _require_device_notifications(db, uid)
        row = db.execute(
            "SELECT id FROM push_subscriptions WHERE user_id=? AND endpoint=? AND p256dh=? AND auth=? "
            "AND direct_client_id=?",
            (uid, body.endpoint, body.p256dh, body.auth, body.direct_client_id),
        ).fetchone()
        cid = body.retire_direct_client_id or body.direct_client_id
        if row and cid and db.execute("SELECT 1 FROM push_subscriptions WHERE user_id=? AND endpoint=?",
                                      (uid, webpush.DIRECT_ENDPOINT_PREFIX + cid)).fetchone():
            return {"id": None}
        return {"id": row["id"] if row else None}


@app.post("/api/pwa/push/subscribe/direct", status_code=201)
def pwa_push_subscribe_direct(body: DirectPushSubscribeReq, request: Request, ctx=Depends(_push_user)):
    uid = ctx["user"]["id"]
    ua = (request.headers.get("user-agent") or "")[:200]
    model_hint = (request.headers.get("sec-ch-ua-model") or "").strip('" ')[:60]
    label = _infer_push_device_label(ua, body.device_label, model_hint)
    cid = body.client_id.strip()
    endpoint = f"{webpush.DIRECT_ENDPOINT_PREFIX}{cid}"
    now_ts = int(time.time())
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        _session(request, db)
        _require_device_notifications(db, uid)
        if body.only_if_missing and db.execute(
            "SELECT 1 FROM push_subscriptions WHERE user_id=? AND direct_client_id=? AND endpoint<>?",
            (uid, cid, endpoint),
        ).fetchone():
            # A slow browser check in a second tab must not undo a Web Push upgrade.
            raise HTTPException(409, "device subscription changed")
        webpush.retire_device_routes(db, uid, cid, endpoint)
        db.execute(
            "INSERT INTO push_subscriptions(user_id,endpoint,p256dh,auth,device_label,user_agent,direct_client_id,created_at,last_used_at) "
            "VALUES(?,?,?,?,?,?,?,?,?) "
            "ON CONFLICT(user_id,endpoint) DO UPDATE SET device_label=excluded.device_label, "
            "user_agent=excluded.user_agent, direct_client_id=excluded.direct_client_id, last_used_at=excluded.last_used_at",
            (uid, endpoint, "direct", "direct", label, ua, cid, now_ts, now_ts),
        )
        row = db.execute(
            "SELECT id, device_label, created_at, last_used_at FROM push_subscriptions WHERE user_id=? AND endpoint=?",
            (uid, endpoint),
        ).fetchone()
    bump()
    return {**dict(row), "mode": "direct", "client_id": cid}


@app.get("/api/pwa/push/pull")
def pwa_push_pull(client_id: str, ctx=Depends(_push_user), request: Request = None):
    uid = ctx["user"]["id"]
    cid = "".join(ch for ch in (client_id or "").strip() if ch.isalnum() or ch in ("_", "-"))[:80]
    if len(cid) < 8:
        raise HTTPException(400, "invalid client_id")
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        if request is not None and _session(request, db)["user_id"] != uid:
            raise HTTPException(409, "session changed")
        deferred = request is not None and request.headers.get("X-Orbit-Pickup") == "deferred"
        now_ts = int(time.time())
        trips = trip_notifications.prune_direct_queue(db, uid, cid, now_ts)
        rows = db.execute(
            "SELECT * FROM direct_notification_queue "
            "WHERE user_id=? AND client_id=? AND delivered_at IS NULL AND created_at>=? "
            "AND (?=0 OR subscription_id IS NOT NULL) ORDER BY id ASC LIMIT 20",
            (uid, cid, now_ts - 86400, deferred),
        ).fetchall()
        rows = notification_inbox.take_current(db, uid, rows, now_ts, trips=trips)
        if deferred:
            # Listing must survive a lost response or an interrupted batch. The device claims
            # each envelope separately at display time. Old clients still consume on pull.
            return {"items": [{"notice": f"dp.{r['id']}"} for r in rows], "badge": notify._pending_count(db, uid)}
        if rows:
            ids = [r["id"] for r in rows]
            marks = ",".join("?" for _ in ids)
            db.execute(f"UPDATE direct_notification_queue SET delivered_at=? WHERE id IN ({marks})", (now_ts, *ids))
            changed = webpush.record_pickup(db, uid, rows)
            db.execute(
                "UPDATE push_subscriptions SET last_used_at=? WHERE user_id=? AND (endpoint=? OR direct_client_id=?)",
                (now_ts, uid, f"{webpush.DIRECT_ENDPOINT_PREFIX}{cid}", cid),
            )
        pending_count = notify._pending_count(db, uid)
    if rows and changed:
        bump()
    fields = ("id", "title", "body", "url", "tag", "created_at")
    return {"items": [dict({k: r[k] for k in fields}, badge=pending_count, notice=f"dp.{r['id']}") for r in rows],
            "badge": pending_count}


@app.get("/api/pwa/push/active")
def pwa_push_active(request: Request, ctx=Depends(_push_user)):
    keys = request.headers.get("X-Orbit-Notices", "").split(",")
    if len(keys) > 48 or any(not notification_inbox.HANDLE.fullmatch(key) for key in keys):
        raise HTTPException(400, "invalid notification handles")
    uid = ctx["user"]["id"]
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        if _session(request, db)["user_id"] != uid:
            raise HTTPException(409, "session changed")
        active = notification_inbox.active_handles(db, uid, list(dict.fromkeys(keys)), int(time.time()))
    return JSONResponse({"active": active, "owner": uid}, headers={"Cache-Control": "no-store"})


@app.get("/api/pwa/push/resolve")
def pwa_push_resolve(request: Request, ctx=Depends(_push_user)):
    """Show or open a notification only while its original account and destination are active."""
    notice = request.headers.get("X-Orbit-Notice", "")
    direct = re.fullmatch(r"dp\.([1-9][0-9]{0,17})", notice)
    if not direct and not re.fullmatch(r"wp\.[A-Za-z0-9_-]{32}", notice):
        raise HTTPException(404, "notification unavailable")
    uid = ctx["user"]["id"]
    with get_db() as db:
        # Wait for dispatch to commit if the browser woke up while the
        # provider was still accepting the encrypted notification.
        db.execute("BEGIN IMMEDIATE")
        if _session(request, db)["user_id"] != uid:
            raise HTTPException(409, "session changed")
        now = int(time.time())
        # A legacy Direct reader without a device ID can only recheck a previously taken row.
        display = request.headers.get("X-Orbit-Display") == "1" and (
            not direct or bool(request.headers.get("X-Orbit-Client"))
        )
        pickup = None
        if display:
            trip_notifications.refresh_pairs(db, uid, now)
        if direct:
            match = "q.id=? AND (s.direct_client_id=q.client_id OR s.endpoint='orbit-direct://'||q.client_id)"
            args = [direct[1]]
            if display:
                # A tab that lost the response before OS handoff gets one short
                # recovery read. Never grant it based on the shared device ID alone.
                nonce = request.headers.get("X-Orbit-Pickup-Id", "")
                if re.fullmatch(r"[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}", nonce):
                    pickup = token_hash(nonce)
                match += " AND q.client_id=? AND (q.delivered_at IS NULL OR (q.pickup_hash=? AND q.delivered_at>=?))"
                args.extend([request.headers["X-Orbit-Client"], pickup, now - 300])
            else:
                match += " AND q.delivered_at IS NOT NULL"
        else:
            match, args = "q.client_id=?", [notice]
        row = db.execute(
            "SELECT q.* FROM direct_notification_queue q JOIN push_subscriptions s "
            "ON s.id=q.subscription_id AND s.user_id=q.user_id "
            f"WHERE q.user_id=? AND q.created_at>=? AND {match}",
            (uid, now - 86400, *args),
        ).fetchone()
        if not row:
            raise HTTPException(404, "notification unavailable")
        # A trip deep link is only available after the device has actually
        # requested the copy. A premature click must not consume a pending pair.
        if not display and row["delivered_at"] is None and row["url"].startswith("/?trip_reminder="):
            raise HTTPException(404, "notification unavailable")
        recovering = bool(direct and display and row["delivered_at"] is not None)
        if recovering:
            db.execute("UPDATE direct_notification_queue SET pickup_hash=NULL WHERE id=?", (row["id"],))
        # Reuse the exact same live, recipient-scoped event set for validation
        # and navigation. A combined landing/meetup always refers to my leg.
        trips = None
        if row["url"].startswith("/?trip_reminder="):
            user = dict(db.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone())
            trips = trip_notifications.current_push_events(db, user, now)
        visible = notification_inbox.take_current(db, uid, [row], now, trips=trips)
        if not visible:
            # Commit any withdrawal or transfer to quiet-hours digest before returning.
            return JSONResponse({"detail": "notification unavailable"}, status_code=404,
                                headers={"Cache-Control": "no-store"})
        row = visible[0]
        changed = False
        if display and not recovering:
            if row["delivered_at"] is not None:
                raise HTTPException(404, "notification unavailable")
            db.execute("UPDATE direct_notification_queue SET delivered_at=?,pickup_hash=? WHERE id=?",
                       (now, pickup, row["id"]))
            changed = webpush.record_pickup(db, uid, [row])
            if trips and not direct:
                events = trips[(row["subscription_id"], row["tag"], row["url"])]
                changed = trip_notifications.confirm_push(db, uid, row, events) or changed
            if direct:
                db.execute("UPDATE push_subscriptions SET last_used_at=? WHERE user_id=? AND id=?",
                           (now, uid, row["subscription_id"]))
        result = {"title": row["title"], "body": row["body"], "tag": row["tag"], "url": row["url"],
                  "owner": uid, "subscription_id": row["subscription_id"], "badge": notify._pending_count(db, uid)}
        if display:
            # Only the claiming session can report this handoff. A recovery read
            # replaces the previous proof without extending its original lifetime.
            digest = None
            if request.headers.get("X-Orbit-Handoff") == "1":
                token = new_token()
                digest = token_hash(ctx["csrf"] + ":" + token)
                result["handoff"] = {"token": token}
                if not direct:  # A background worker has no workspace API client.
                    result["handoff"]["csrf"] = ctx["csrf"]
            if digest or recovering:
                db.execute("UPDATE direct_notification_queue SET handoff_hash=? WHERE id=?", (digest, row["id"]))
        if trips and not display:
            events = trips[(row["subscription_id"], row["tag"], row["url"])]
            event = events[0]
            item = db.execute("SELECT * FROM trip_items WHERE id=? AND project_id=?",
                              (event.item_id, event.project_id)).fetchone()
            project = db.execute("SELECT * FROM projects WHERE id=?", (event.project_id,)).fetchone()
            result["flight"] = {"project_id": event.project_id, "item_id": event.item_id,
                                "version": trip_changes.item_version(item, project),
                                "kind": "landing_meetup" if len(events) > 1 else event.kind,
                                "at": int(event.due.timestamp())}
    if changed:
        bump()
    return result


@app.post("/api/pwa/push/handoff")
def pwa_push_handoff(request: Request, ctx: Annotated[dict, Depends(_push_user)]):
    token = request.headers.get("X-Orbit-Handoff", "")
    value = request.headers.get("X-Orbit-Result", "")
    if not re.fullmatch(r"[A-Za-z0-9_-]{43}", token) or value not in ("accepted", "rejected"):
        raise HTTPException(400, "invalid notification receipt")
    uid = ctx["user"]["id"]
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        if _session(request, db)["user_id"] != uid:
            raise HTTPException(409, "session changed")
        digest = token_hash(ctx["csrf"] + ":" + token)
        if not webpush.record_handoff(db, uid, digest, "browser_" + value, int(time.time())):
            raise HTTPException(404, "notification unavailable")
    bump()
    return {"ok": True}


@app.delete("/api/pwa/push/subscriptions/{sub_id}")
def pwa_push_unsubscribe(sub_id: int, ctx=Depends(auth)):
    uid = ctx["user"]["id"]
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        if not webpush.forget_device(db, uid, sub_id):
            raise HTTPException(404, "subscription not found")
    bump()
    return {"ok": True}


@app.post("/api/pwa/push/test")
def pwa_push_test(ctx=Depends(_push_user), request: Request = None):
    uid = ctx["user"]["id"]
    lang = "en" if ctx["user"]["locale"] == "en" else "zh"
    title = "Orbit 测试通知" if lang == "zh" else "Orbit test notification"
    msg = (
        "如果你看到了这条消息，这台设备已收到本次测试通知。"
        if lang == "zh"
        else "Seeing this message confirms that this device received this test."
    )
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        if request is not None:
            _session(request, db)
        _require_device_notifications(db, uid)
        subs = db.execute("SELECT * FROM push_subscriptions WHERE user_id=? ORDER BY id", (uid,)).fetchall()
        expected = request.headers.get("If-Match") if request is not None else None
        if expected is not None and expected != f'"{_push_targets_version(uid, subs)}"':
            raise HTTPException(412, "push targets changed")
        if not subs:
            raise HTTPException(400, "no push subscriptions registered")
        token = notify.claim_test(db, uid, "push")
        if token is None:
            raise HTTPException(409, "notification test in progress")
        pending_count = notify._pending_count(db, uid)
        sent = 0
        results = []
        def active_test():
            try:
                return notify.test_active(db, uid, token) and (request is None or _session(request, db)["user_id"] == uid)
            except HTTPException:
                return False  # Logout during I/O cancels the remaining destinations.

        for sub in subs:
            if not active_test() or not webpush.current_subscription(db, sub):
                results.append({"id": sub["id"], "device_label": sub["device_label"], "ok": False,
                                "status": 0, "detail": "subscription changed", "outcome": "cancelled"})
                continue
            receipt = notify.unknown_receipt(db, uid, "PWA Push", title, int(time.time()))
            db.execute("UPDATE push_subscriptions SET last_test_id=? WHERE id=? AND user_id=?", (receipt, sub["id"], uid))
            ok, code, info = webpush.deliver_subscription_push(
                db,
                uid,
                dict(sub),
                {"title": title, "body": msg, "url": "/#triage", "badge": int(pending_count),
                 "tag": "orbit-test", "_test_log_id": receipt},
                detached=True, fallback_allowed=active_test,
            )
            if ok:
                sent += 1
            results.append({"id": sub["id"], "device_label": sub["device_label"], "ok": ok, "status": code, "detail": info})
            if ok:
                log_status = "delivered_direct" if info.startswith(("queued", "direct")) else "delivered_webpush"
            elif info in ("subscription changed", "notice withdrawn"):
                log_status = "cancelled"
            else:
                log_status = "delivery_unknown" if code == 0 else "webpush_error"
            db.execute(
                "UPDATE notification_logs SET status=CASE WHEN status IN "
                "('device_fetched','browser_accepted','browser_rejected') THEN status ELSE ? END, "
                "detail=? WHERE id=? AND user_id=?",
                (log_status, f"{sub['device_label']} · {info}", receipt, uid),
            )
            final = db.execute("SELECT status FROM notification_logs WHERE id=? AND user_id=?", (receipt, uid)).fetchone()
            results[-1]["log_id"] = receipt
            results[-1]["outcome"] = final[0] if final else log_status
        notify.finish_test(db, uid, token)
    bump()
    return {"sent": sent, "total": len(subs), "results": results}


@app.post("/api/pwa/ingest-token/rotate")
def pwa_rotate_ingest_token(request: Request, ctx=Depends(auth), if_match: list[str] | None = Header(default=None)):
    uid = ctx["user"]["id"]
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        if _session(request, db)["user_id"] != uid:
            raise HTTPException(409, "session changed")
        if if_match is not None:
            row = db.execute("SELECT raw_token FROM user_ingest_tokens WHERE user_id=?", (uid,)).fetchone()
            if not row or if_match != [f'"{_ingest_token_version(uid, row["raw_token"])}"']:
                raise HTTPException(412, "ingest token changed")
        token = _get_or_create_ingest_token(db, uid, rotate=True)
    return {"ingest_token": token, "ingest_token_version": _ingest_token_version(uid, token)}


def _quick_booking_result(db, uid, pid, ids, document_id):
    """Rebuild the response from visible rows. Receipts store references only."""
    summary = ""
    if document_id:
        doc = db.execute("SELECT * FROM trip_documents WHERE project_id=? AND id=?", (pid, document_id)).fetchone()
        if not doc or not _doc_visible_to(doc, uid) or not trip_hub.vault_document_available(doc):
            raise HTTPException(410, "imported document is no longer available")
        if not set(ids).issubset(voucher_links.item_ids(db, pid, document_id)):
            raise HTTPException(409, "imported document links changed")
        summary = doc["original_name"]
    for index, item_id in enumerate(ids):
        item = db.execute(
            "SELECT t.code_badge,t.title_zh FROM trip_items t JOIN projects p ON p.id=t.project_id "
            "WHERE t.project_id=? AND t.id=? AND (t.kind!='checklist' OR t.packing_scope='shared' "
            "OR COALESCE(t.packing_user_id,p.owner_id)=?)", (pid, item_id, uid),
        ).fetchone()
        if not item:
            raise HTTPException(409, "earlier import changed; check the current itinerary")
        if index == 0:
            summary = f"{item['code_badge'] or ''} {item['title_zh']}".strip()
    if len(ids) > 1:
        summary += f" 等 {len(ids)} 项"
    return {"ok": True, "kind": "booking", "cabin": "trips", "trip_id": pid, "ids": ids,
            "summary": summary, "document_id": document_id}


@app.post("/api/pwa/quick-ingest", status_code=201)
def pwa_quick_ingest(body: QuickIngestReq, request: Request):
    if body.image_data_url:
        _deny_temporary_upload(request)
    if not body.text.strip() and not body.image_data_url.strip():
        raise HTTPException(422, "text or image_data_url is required")

    # Authenticate either via Bearer/Header ingest token (iOS Shortcuts / external share) OR browser session
    bearer = ""
    auth_hdr = (request.headers.get("authorization") or "").strip()
    if auth_hdr.lower().startswith("bearer "):
        bearer = auth_hdr[7:].strip()
    elif request.headers.get("x-orbit-ingest-token"):
        bearer = (request.headers.get("x-orbit-ingest-token") or "").strip()

    via_token = False
    if bearer:
        digest = hashlib.sha256(bearer.encode("utf-8")).hexdigest()
        with get_db() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(
                "SELECT u.* FROM user_ingest_tokens t JOIN users u ON u.id=t.user_id WHERE t.token_hash=? AND u.is_active=1",
                (digest,),
            ).fetchone()
            if not row:
                raise HTTPException(401, "invalid ingest token")
            user = dict(row)
            db.execute("UPDATE user_ingest_tokens SET last_used_at=? WHERE user_id=?", (int(time.time()), user["id"]))
        via_token = True
    else:
        ctx = auth(request)
        user = ctx["user"]

    uid = user["id"]
    today_str = _today(user)

    def verify_principal(db):
        if via_token:
            if not db.execute("SELECT 1 FROM user_ingest_tokens WHERE user_id=? AND token_hash=?",
                              (uid, digest)).fetchone():
                raise HTTPException(401, "invalid ingest token")
        elif _session(request, db)["user_id"] != uid:
            raise HTTPException(409, "session changed")
        current = db.execute("SELECT * FROM users WHERE id=? AND is_active=1", (uid,)).fetchone()
        if not current:
            raise HTTPException(401, "account unavailable")
        if current["home_timezone"] != user["home_timezone"] or _today(current) != today_str:
            raise HTTPException(412, "import date changed")

    lines = [ln.strip() for ln in body.text.splitlines() if ln.strip()]
    title = (lines[0] if lines else (body.filename or "快捷导入待办"))[:100]

    def task_result(tid):
        return {"ok": True, "kind": "task", "cabin": "work", "id": tid, "summary": title}

    def previous_import(db):
        prior = db.execute(
            "SELECT kind,scope_id FROM creation_receipts WHERE user_id=? AND request_id=?",
            (uid, body.request_id),
        ).fetchone()
        if not prior or prior["kind"] not in ("quickTask", "quickBooking"):
            return None
        verify_principal(db)
        kind, scope = prior
        entry = _CreationReceipt(db, uid, kind, scope, body, True)
        if kind == "quickTask":
            return task_result(entry.record_id)
        return _quick_booking_result(db, uid, scope, *entry.record_id)

    with get_db() as db:
        # Automatic classification and the default trip may have changed since
        # the first attempt. Resolve a committed gesture before routing it again.
        if body.request_id:
            db.execute("BEGIN")
            if previous := previous_import(db):
                return previous
        trips = [
            dict(r)
            for r in db.execute(
                "SELECT p.*, m.role FROM projects p JOIN project_members m ON m.project_id=p.id "
                "WHERE m.user_id=? AND p.domain='trip' AND m.role IN ('owner','editor') "
                "ORDER BY CASE WHEN p.end_date >= ? THEN 0 ELSE 1 END, p.start_date ASC, p.id DESC",
                (uid, today_str),
            ).fetchall()
        ]
    chosen_trip = next((p for p in trips if body.trip_id is None or p["id"] == body.trip_id), None)
    if body.trip_id is not None and chosen_trip is None:
        raise HTTPException(404, "writable trip not found")
    private_shortcut = via_token and body.image_data_url and body.trip_id is None and not body.review_bookings

    def check_shortcut_trip(db):
        if private_shortcut and chosen_trip is not None:
            if len(trips) != 1 or not db.execute(
                "SELECT 1 FROM projects p WHERE p.id=? AND p.owner_id=? AND p.visibility='private' AND NOT p.coop_enabled "
                "AND NOT EXISTS(SELECT 1 FROM project_members m WHERE m.project_id=p.id AND m.user_id<>?)",
                (chosen_trip["id"], uid, uid),
            ).fetchone():
                raise HTTPException(422, "specify trip_id to import an original into this trip")
    resolved = _detect_quick_ingest_target(
        body.text, bool(body.image_data_url), chosen_trip is not None or body.review_expenses,
    ) if body.target == "auto" else body.target
    if resolved == "task" and body.review_tasks:
        return {"ok": True, "kind": "task", "review_task": True}
    if resolved == "expense" and body.review_expenses and body.trip_id is None:
        # Automatic routing can recognize a private notice without choosing
        # a trip. Never silently assign an expense to the first shared trip.
        return {"ok": True, "kind": "expense", "choose_trip": True}
    if resolved == "expense" and chosen_trip is None:
        raise HTTPException(422, "choose a writable trip for this expense")
    now_ts = int(time.time())

    def verify_writer(db):
        # Parsing runs outside the transaction. Recheck the original identity
        # and date context under the write lock, without choosing a new trip.
        verify_principal(db)
        if resolved in ("booking", "expense") and chosen_trip is not None:
            live = _need_trip(db, chosen_trip["id"], uid, write=True)
            if any(live[key] != chosen_trip[key] for key in ("timezone", "start_date", "end_date")):
                raise HTTPException(412, "trip dates changed")

    def audience(db):
        return {key for key, _, _ in notify.recipients(db, uid)} if via_token else None

    def receipt(targets, heading, message, url, project_id=None):
        if targets is None:
            return
        # Never expose an uncommitted upload, or encourage re-import after a
        # delivery failure. Only the original destinations may receive it.
        try:
            with get_db() as delivery_db:
                delivery_db.execute("BEGIN IMMEDIATE")

                def current():
                    if not notify.ingest_access(delivery_db, uid, url, project_id):
                        return False
                    return delivery_db.execute(
                        "SELECT 1 FROM user_ingest_tokens WHERE user_id=? AND token_hash=?", (uid, digest),
                    ).fetchone()

                notify.dispatch_notification(delivery_db, user, heading, message, url=url,
                                             audience=targets, revalidate=current,
                                             tag=notify.INGEST_TAG, ingest_project_id=project_id)
        except Exception:
            logger.error("Could not deliver quick-import receipt")

    if resolved == "booking" and body.review_bookings:
        # The web client reviews all legs in Trips. Legacy Shortcuts still use direct ingest.
        return {"ok": True, "kind": "booking", "review_booking": True}

    def direct_booking():
        original = None
        if body.image_data_url:
            try:
                declared, raw = trip_hub.parse_data_url(body.image_data_url)
                mime, ext = trip_hub.verify_vault_bytes(raw, declared, body.filename)
                original = (raw, mime, ext)
            except ValueError as exc:
                raise HTTPException(422, str(exc)) from exc
        parse_trip = dict(chosen_trip) if chosen_trip else {
            "name_zh": "快捷导入行程", "name_en": "Quick Imported Trip",
            "timezone": user["home_timezone"], "start_date": today_str, "end_date": today_str,
        }
        with get_db() as db:
            check_shortcut_trip(db)
            drafts, _, extracted_text = _parse_trip_file_or_text(
                db, uid, parse_trip, text=body.text, filename=body.filename, file_data_url=body.image_data_url or "",
            )
        if original:
            drafts = [d for d in drafts if d.get("engine") != "image-fallback"]
        created_ids = []
        saved_document = None
        with _trip_upload_transaction() as (db, track_new_file):
            db.execute("BEGIN IMMEDIATE")
            verify_writer(db)
            check_shortcut_trip(db)
            if not original and not drafts:
                raise HTTPException(422, "no recognizable booking details")
            if chosen_trip:
                tid = chosen_trip["id"]
            else:
                slug = f"quick-trip-{now_ts}"
                cur = db.execute(
                    "INSERT INTO projects(owner_id,slug,name_zh,name_en,description_zh,description_en,visibility,cycle_label,"
                    "domain,timezone,start_date,end_date,destination_zh,destination_en,created_at,updated_at) "
                    "VALUES(?,?,?,?,?,?,'private','','trip',?,?,?,?,'',?,?)",
                    (uid, slug, "快捷导入行程", "Quick Imported Trip", "", "", user["home_timezone"], today_str, today_str, "待确认目的地", now_ts, now_ts),
                )
                tid = int(cur.lastrowid)
                db.execute("INSERT INTO project_members(project_id,user_id,role,joined_at) VALUES(?,?,'owner',?)", (tid, uid, now_ts))
            current_trip = _need_trip(db, tid, uid, write=True)
            entry = _CreationReceipt(db, uid, "quickBooking", tid, body, False)
            if entry.record_id is not None:
                return _quick_booking_result(db, uid, tid, *entry.record_id), None, False
            roster = _trip_traveler_roster(db, tid, current_trip)
            if original:
                raw, mime, ext = original
                saved_document = trip_hub.save_vault_document(
                    db, project_id=tid, raw=raw, mime_type=mime, ext=ext,
                    original_name=body.filename or f"booking.{ext}", uploader_user_id=uid,
                    uploader_name=user["display_name"] or user["username"],
                    visibility=body.visibility or ("private" if private_shortcut else None),
                    doc_kind=trip_hub.infer_doc_kind(body.filename, extracted_text or body.text, drafts),
                    extracted_text=extracted_text,
                    parsed_summary=travel.booking_summary(drafts),
                    on_new_file=track_new_file,
                )
            for d in drafts:
                track = [user["username"]] if d["kind"] == "transit" and len(roster) > 1 else []
                created_ids.append(_record_booking(db, current_trip, d, track, user["username"],
                                                   saved_document["id"] if saved_document else None, used_ids=created_ids))
            doc_id = saved_document["id"] if saved_document else None
            result = _quick_booking_result(db, uid, tid, created_ids, doc_id)
            entry.save(db, json.dumps([created_ids, doc_id]))
            targets = audience(db)
        return result, targets, True

    if resolved == "booking":
        # Do not hold a SQLite write transaction across parsing or delivery.
        # A concurrent retry waits for the same gesture, then skips parsing.
        lock = resumable_upload.upload_lock(("ingest", uid, body.request_id)) if body.request_id else nullcontext()
        with lock:
            if body.request_id:
                with get_db() as db:
                    db.execute("BEGIN")
                    if previous := previous_import(db):
                        return previous
            result, targets, created = direct_booking()
        if not created:
            return result
        receipt(targets, "Roam 快捷导入成功", f"已录入行程：{result['summary']}", "/#trips", result["trip_id"])
        bump()
        return result

    if resolved == "expense" and chosen_trip:
        parsed = travel.parse_receipt_local(body.text)
        project_id = chosen_trip["id"]
        with get_db() as db:
            db.execute("BEGIN" if body.review_expenses else "BEGIN IMMEDIATE")
            verify_writer(db)
            if body.review_expenses:
                return {"ok": True, "kind": "expense", "review_expense": True, "trip_id": project_id, "draft": parsed}
            if not parsed["amount"] or not parsed["currency"]:
                raise HTTPException(422, "confirm receipt amount and currency")
            # Shortcuts can retry an explicit request ID. Browser review uses the
            # regular ledger editor and its own write receipt instead.
            entry = _CreationReceipt(db, uid, "expense", project_id, body, False)
            summary = f"{parsed['title']} · {parsed['currency']} {parsed['amount']:g}"
            if entry.record_id is not None:
                return {"ok": True, "kind": "expense", "cabin": "trips", "trip_id": project_id,
                        "id": entry.record_id, "summary": summary}
            eid = seed.add_trip_expense(db, project_id, user["username"], parsed["amount"], parsed["currency"],
                                        parsed["category"], parsed["title"], parsed["title"], user_id=uid)
            ledger.sync_trip_expense_to_ledger(db, project_id, eid, uid)
            # Only this row is new. The legacy trip table stores creation time
            # in UTC, while settlement and reports use the local purchase day.
            db.execute("UPDATE ledger_entries SET spent_date=? WHERE source_trip_expense_id=?",
                       (parsed.get("spent_date") or today_str, eid))
            entry.save(db, eid)
            targets = audience(db)
        receipt(targets, "已记入同行账本", summary, "/#trips", project_id)
        bump()
        return {"ok": True, "kind": "expense", "cabin": "trips", "trip_id": project_id, "id": eid, "summary": summary}

    if resolved == "vault":
        parsed = llm.vault_text_draft(body.text, today_str)
        with get_db() as db:
            db.execute("BEGIN" if body.review_vault else "BEGIN IMMEDIATE")
            verify_writer(db)
            if body.review_vault:
                return {"ok": True, "kind": "vault", "review_vault": True, "draft": parsed}
            # Direct imports have no editor. Only commit explicit, usable terms.
            entry = _CreationReceipt(db, uid, "vault", uid, body, False)
            if entry.record_id is not None:
                saved = db.execute("SELECT title_zh,expiry_date FROM life_vault WHERE id=? AND user_id=?",
                                   (entry.record_id, uid)).fetchone()
                return {"ok": True, "kind": "vault", "cabin": "life", "id": entry.record_id,
                        "summary": f"{saved['title_zh']}（到期 {saved['expiry_date']}）"}
            if not parsed["expiry_date"]:
                raise HTTPException(422, "confirm the expiry or next billing date")
            if not parsed["billing_cycle"] or parsed.get("price_uncertain"):
                raise HTTPException(422, "confirm the billing cycle and price")
            cur = db.execute(
                "INSERT INTO life_vault(user_id,kind,title_zh,title_en,expiry_date,cadence_days,note_zh,note_en,"
                "created_at,updated_at,amount,currency,billing_cycle) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (uid, parsed["kind"], parsed["title_zh"], parsed["title_en"], parsed["expiry_date"],
                 int(parsed["cadence_days"]), parsed["note"], parsed["note"], now_ts, now_ts,
                 float(parsed["amount"]), parsed["currency"] or "CNY", parsed["billing_cycle"]),
            )
            vid = int(cur.lastrowid)
            entry.save(db, vid)
            summary = f"{parsed['title_zh']}（到期 {parsed['expiry_date']}）"
            targets = audience(db)
        receipt(targets, "已加入证照与订阅", summary, "/#life")
        bump()
        return {"ok": True, "kind": "vault", "cabin": "life", "id": vid, "summary": summary}

    # Default: create a Work task
    notes = "\n".join(lines[1:])[:2000] if len(lines) > 1 else ""
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        verify_writer(db)
        entry = _CreationReceipt(db, uid, "quickTask", uid, body, False)
        if entry.record_id is not None:
            return task_result(entry.record_id)
        cur = db.execute(
            "INSERT INTO tasks(project_id,owner_id,title_zh,title_en,status,priority,assignee_kind,assignee,"
            "appetite_blocks,due_date,artifact_label_zh,artifact_label_en,is_milestone,notes_md,estimate_min,created_at,updated_at) "
            "VALUES(NULL,?,?,?,'backlog','P1','human',?,1,'','','',0,?,30,?,?)",
            (uid, title, title, user["username"], notes, now_ts, now_ts),
        )
        tid = int(cur.lastrowid)
        entry.save(db, tid)
        targets = audience(db)
    receipt(targets, "Forge 已收入新待办", title, "/#work")
    bump()
    return task_result(tid)


@app.post("/api/notifications/test-briefing")
def test_morning_briefing(ctx=Depends(auth), if_match: str | None = Header(default=None), request: Request = None):
    uid = ctx["user"]["id"]
    with get_db() as db:
        # Resolve and dispatch to the same snapshot. Never silently redirect a test to a new device.
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT * FROM users WHERE id=? AND is_active=1", (uid,)).fetchone()
        if not row:
            raise HTTPException(401, "session expired")
        if if_match is not None and if_match != f'"{_briefing_version(db, row, notify.policy(db, uid))}"':
            raise HTTPException(412, "notification settings changed")
        token = notify.claim_test(db, uid, "briefing")
        if token is None:
            raise HTTPException(409, "notification test in progress")
        def active_test():
            try:
                return notify.test_active(db, uid, token) and (request is None or _session(request, db)["user_id"] == uid)
            except HTTPException:
                return False

        res = notify.build_morning_briefing(db, dict(row), force=False, revalidate=active_test)
        notify.finish_test(db, uid, token)
    bump()
    return res


# ---- companion chat ----
def _attachment_row(row) -> dict:
    return {
        "id": row["id"], "url": f"/api/chat/attachments/{row['id']}",
        "mime_type": row["mime_type"], "filename": row["original_name"],
        "byte_size": row["byte_size"], "width": row["width"], "height": row["height"], "visibility": row["visibility"],
    }


def _check_chat_upload_rate(uid):
    if throttled(f"chat_upload:{uid}", limit=20, window=60):
        raise HTTPException(429, "too many image uploads", headers={"Retry-After": "60"})


def _attachment_mime(body):
    mime = body.mime_type.strip().lower()
    if not mime and body.filename.lower().strip().endswith(".pdf"):
        mime = "application/pdf"
    return mime


@app.post("/api/chat/attachments", status_code=201)
def upload_chat_attachment(body: AttachmentUpload, request: Request, ctx: Annotated[dict, Depends(auth)]):
    uid = ctx["user"]["id"]
    _deny_temporary_upload(request)
    _check_chat_upload_rate(uid)
    mime = _attachment_mime(body)
    max_bytes = (
        agent_brain.MAX_PDF_ATTACHMENT_BYTES
        if mime == "application/pdf"
        else agent_brain.MAX_ATTACHMENT_BYTES
    )
    if len(body.data_base64) > 4 * ((max_bytes + 2) // 3):
        raise HTTPException(422, "attachment exceeds size limit")
    try:
        raw = base64.b64decode(body.data_base64, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise HTTPException(422, "invalid attachment data, format, or dimensions") from exc
    return _store_chat_attachment(body, uid, mime, raw, transfer_request=request)


@app.put("/api/chat/attachments", status_code=201)
async def upload_chat_file(request: Request, ctx=Depends(auth)):
    body, raw, request_id = await _read_file_upload(request, AttachmentMetadata, agent_brain.MAX_PDF_ATTACHMENT_BYTES)
    uid = ctx["user"]["id"]

    def store():
        binding = resumable_upload.UploadBinding.from_bytes(request_id, raw, body.model_dump_json())
        return resumable_upload.direct_upload(
            uid, 0, binding,
            lambda: _store_chat_attachment(body, uid, _attachment_mime(body), raw, binding, transfer_request=request),
        )

    return await run_in_threadpool(store)


@app.post("/api/chat/attachments/receipt")
def chat_attachment_receipt(request: Request, response: Response, ctx=Depends(auth)):
    """A direct transfer may have completed even if the client never got its response."""
    body, request_id = _file_upload_metadata(request, AttachmentMetadata)
    uid = ctx["user"]["id"]
    limit = agent_brain.MAX_PDF_ATTACHMENT_BYTES if _attachment_mime(body) == "application/pdf" else agent_brain.MAX_ATTACHMENT_BYTES
    binding = resumable_upload.UploadBinding.from_request(
        request, request_id, body.model_dump_json(), limit, min_size=1,
    )

    def lookup():
        saved = _existing_chat_upload(db, uid, binding)
        return _attachment_row(saved) if saved else None

    with get_db() as db:
        if _session(request, db)["user_id"] != uid:
            raise HTTPException(409, "session changed")
        return _direct_receipt(response, (uid, 0, request_id), lookup)


@app.post("/api/chat/attachments/resumable")
@app.put("/api/chat/attachments/resumable")
@app.post("/api/chat/attachments/resumable/complete")
async def transfer_chat_attachment(request: Request, ctx=Depends(auth)):
    body, request_id = _file_upload_metadata(request, AttachmentMetadata)
    uid = ctx["user"]["id"]
    mime = _attachment_mime(body)
    if mime not in agent_brain.ALLOWED_ATTACHMENT_MIMES:
        raise HTTPException(422, "unsupported attachment format")
    pdf_limit, image_limit = agent_brain.MAX_PDF_ATTACHMENT_BYTES, agent_brain.MAX_ATTACHMENT_BYTES
    binding = resumable_upload.UploadBinding.from_request(
        request, request_id, body.model_dump_json(), pdf_limit if mime == "application/pdf" else image_limit,
    )

    def lookup():
        with get_db() as db:
            _session(request, db)
            existing = _existing_chat_upload(db, uid, binding)
            return (_attachment_row(existing) if existing else None), None

    def save(raw, _visibility):
        return _store_chat_attachment(body, uid, mime, raw, binding, transfer_request=request)

    def validate_prefix(raw):
        resumable_upload.verify_prefix(raw, mime, binding.size, pdf_limit, image_limit)

    return await resumable_upload.transfer(request, uid, 0, binding, lookup, save, validate_prefix)


def _existing_chat_upload(db, uid, binding, legacy_options=None):
    bound = resumable_upload.check_receipt(db, uid, 0, binding)
    if not bound and legacy_options is None:
        return None
    row = db.execute(
        "SELECT * FROM chat_attachments WHERE user_id=? AND upload_id=?",
        (uid, binding.request_id),
    ).fetchone()
    if not row:
        if bound:
            raise HTTPException(410, "attachment expired")
        return None
    if not bound and (row["sha256"], row["original_name"], row["mime_type"], row["visibility"]) != legacy_options:
        raise HTTPException(409, "upload ID already used for a different attachment")
    if row["purged_at"] is not None or not trip_hub._attachment_still_present(row):
        raise HTTPException(410, "attachment expired")
    return row


def _store_chat_attachment(body, uid, mime, raw, binding=None, *, transfer_request):
    upload_trace.mark("chat_file_received")
    try:
        ext, width, height = agent_brain.verify_attachment_bytes(raw, mime)
    except ValueError as exc:
        raise HTTPException(422, "invalid attachment data, format, or dimensions") from exc
    att_id = uuid4().hex
    basename = re.split(r"[/\\]", body.filename)[-1]
    original_name = "".join(ch for ch in basename if ch.isprintable()).strip() or f"attachment.{ext}"
    digest = binding.sha256 if binding else hashlib.sha256(raw).hexdigest()
    try:
        with get_db() as db:
            db.execute("BEGIN IMMEDIATE")
            if _session(transfer_request, db)["user_id"] != uid:
                raise HTTPException(409, "session changed")
            if binding:
                existing = _existing_chat_upload(db, uid, binding, (digest, original_name, mime, body.visibility))
                if existing:
                    resumable_upload.record_receipt(db, uid, 0, binding)
                    return _attachment_row(existing)
                _check_chat_upload_rate(uid)
            agent_brain.write_chat_attachment(uid, att_id, ext, raw)
            row = db.execute(
                "INSERT INTO chat_attachments(id,user_id,mime_type,ext,original_name,byte_size,width,height,sha256,created_at,visibility,upload_id) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?) RETURNING *",
                (att_id, uid, mime, ext, original_name, len(raw), width, height, digest, int(time.time()),
                 body.visibility, binding.request_id if binding else None),
            ).fetchone()
            if binding:
                resumable_upload.record_receipt(db, uid, 0, binding)
    except Exception:
        agent_brain.remove_chat_attachment(uid, att_id, ext)
        raise
    try:
        with get_db() as db:
            agent_brain.prune_chat_attachments(db, uid)
    except Exception:
        logger.exception("Could not prune chat attachments after upload")
    upload_trace.mark("chat_saved")
    return _attachment_row(row)


@app.get("/api/chat/attachments/{att_id}")
def get_chat_attachment(att_id: str, ctx: Annotated[dict, Depends(auth)]):
    if not re.fullmatch(agent_brain.ATTACHMENT_ID_RE, att_id):
        raise HTTPException(404, "attachment not found")
    with get_db() as db:
        row = db.execute(
            "SELECT * FROM chat_attachments WHERE id=? AND user_id=? AND purged_at IS NULL",
            (att_id, ctx["user"]["id"]),
        ).fetchone()
    if row is None:
        raise HTTPException(404, "attachment not found")
    try:
        raw = agent_brain.read_chat_attachment(row)
    except OSError as exc:
        raise HTTPException(404, "attachment not found") from exc
    csp = (
        "sandbox allow-same-origin; default-src 'none'; style-src 'unsafe-inline'; img-src 'self' data: blob:"
        if row["mime_type"] == "application/pdf"
        else "default-src 'none'"
    )
    return Response(raw, media_type=row["mime_type"], headers={
        "X-Content-Type-Options": "nosniff", "Content-Security-Policy": csp,
        "Content-Disposition": f'inline; filename="orbit-{att_id[:8]}.{row["ext"]}"',
        "Cache-Control": "private, no-store",
    })


@app.post("/api/chat/attachments/{att_id}/archive-to-trip", status_code=201)
def archive_chat_attachment_to_trip(att_id: str, body: ChatArchiveToTripReq, ctx: Annotated[dict, Depends(auth)]):
    uid = ctx["user"]["id"]
    if not re.fullmatch(agent_brain.ATTACHMENT_ID_RE, att_id):
        raise HTTPException(404, "attachment not found")
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute(
            "SELECT a.* FROM chat_attachments a LEFT JOIN agent_messages m ON m.id=a.message_id AND m.user_id=a.user_id "
            "WHERE a.id=? AND a.user_id=? AND a.purged_at IS NULL AND (a.message_id IS NULL OR "
            "(m.sender_kind='user' AND (m.project_id IS NULL OR EXISTS (SELECT 1 FROM project_members pm "
            "WHERE pm.project_id=m.project_id AND pm.user_id=a.user_id))))",
            (att_id, uid),
        ).fetchone()
        if row is None:
            raise HTTPException(404, "attachment not found")
        try:
            raw = agent_brain.read_chat_attachment(row)
        except OSError as exc:
            raise HTTPException(404, "attachment not found") from exc
        archive_meta = None
        archive_candidate = None
        if body.message_id is not None:
            if body.project_id is None or body.visibility is None:
                raise HTTPException(422, "select a trip and visibility")
            message = db.execute(
                "SELECT m.meta_json FROM agent_messages m WHERE m.id=? AND m.user_id=? AND m.sender_kind='agent' "
                "AND (m.project_id IS NULL OR EXISTS (SELECT 1 FROM project_members pm "
                "WHERE pm.project_id=m.project_id AND pm.user_id=m.user_id))",
                (body.message_id, uid),
            ).fetchone()
            if message:
                archive_meta = json.loads(message["meta_json"] or "{}")
                archive_candidate = next((
                    entry for entry in archive_meta.get("trip_archive_candidates", [])
                    if entry.get("attachment_id") == att_id and entry.get("project_id") == body.project_id
                ), None)
            if archive_candidate is None:
                raise HTTPException(404, "archive proposal not found")
        target_pid = body.project_id
        if target_pid is None:
            raise HTTPException(422, "select a trip")
        project = _need_trip(db, target_pid, uid, write=True)
        if archive_candidate:
            item_ids = archive_candidate.get("item_ids", [])
            if archive_candidate.get("archive_version") != _archive_version(db, project, item_ids):
                raise HTTPException(409, "itinerary changed; compare before saving")
        else:
            if body.visibility == "shared":
                _check_project_members(project, body.members_version)
                _check_vault_scope(db, project, body.vault_scope, "shared")
            item_ids = _requested_document_items(db, target_pid, body, uid)
        extracted = trip_hub.extract_pdf_text(raw) if row["mime_type"] == "application/pdf" else ""
        doc_kind = archive_candidate.get("doc_kind") if archive_candidate else None
        doc = trip_hub.archive_chat_original(
            db, target_pid, row, raw, extracted, ctx["user"]["display_name"] or ctx["user"]["username"],
            visibility=body.visibility or "private", manual=archive_candidate is None, trip_item_ids=item_ids,
            doc_kind=doc_kind if doc_kind != "other" else None,
        )
        if not doc:
            raise HTTPException(409, "the archived file has been removed")
        if archive_candidate:
            archive_candidate["archived_doc"] = _chat_archive_receipt(doc)
            db.execute("UPDATE agent_messages SET meta_json=? WHERE id=? AND user_id=?",
                       (json.dumps(archive_meta, ensure_ascii=False), body.message_id, uid))
        doc = _visible_document_links(db, doc, uid)
    bump()
    return {"document": doc}


def _message_row(m, db) -> dict:
    action = json.loads(m["action_json"]) if m["action_json"] else None
    meta = json.loads(m["meta_json"])
    discarded = not action and not m["action_state"] and meta.get("discarded")
    discardable = followups.can_discard(m, action)
    origin = followups.plan_origin(db, m, action) if action and action.get("kind") == "structured_plan" else None
    results = []
    retry = None
    if action and action["kind"] == "structured_plan":
        retry = task_chain.retry_info(m, action)
        results = action.get("results", [])
        steps = []
        for item in action.get("queued", []):
            index = item.get("index")
            outcome = results[index] if type(index) is int and 0 <= index < len(results) else {}
            if outcome.get("status") == "skipped":
                continue
            planned = item["action"]
            step = {"kind": planned["type"], "title": planned["title"], "title_en": planned.get("title_en", planned["title"])}
            step.update(agent_brain.preview_fields(planned))
            if (db is not None and planned.get("_leg_preview") and len(results) == 1
                    and m["action_state"] != "undone" and outcome.get("status") in ("queued", "applied")):
                pending = outcome["status"] == "queued"
                revision = planned.get("_expected_transit_version") if pending else next((
                    ref["undo"].get("applied_transit_version") for ref in json.loads(m["applied_refs_json"] or "[]")
                    if ref.get("index") == item["index"]
                ), None)
                if revision and (risk := trip_watch.rebooking_warning(db, m["user_id"], planned, revision, pending=pending)):
                    step["connection_warning"] = risk
            if "address" in planned:
                date_label = planned.get("_target_date") or planned.get("date") or ""
                address = planned["address"]
                step.update(address=address, date=date_label, item_id=planned.get("item_id"))
                step["title"] = f"{date_label} {step['title']}".strip()
                step["title_en"] = f"{date_label} {step['title_en']}".strip()
            if planned.get("_debt_entry"):
                direction = f"{planned['payer_key']} → {planned['beneficiaries'][0]}"
                amount = f"{planned['currency']} {planned['amount']:.2f}"
                zh, en = ("还款", "Repayment") if planned["entry_type"] == "settlement" else ("垫付", "Advance")
                step["title"] = f"{zh} · {direction} · {amount} · {planned['title']}"
                step["title_en"] = f"{en} · {direction} · {amount} · {planned['title']}"
            if planned.get("badge"):
                step["badge"] = planned["badge"]
            if planned.get("travelers"):
                step["travelers"] = planned["travelers"]
            if planned.get("date"):
                step["date"] = planned["date"]
            if planned.get("start_time") and not planned.get("_leg_preview"):
                step.update(start=outcome.get("start", planned["start_time"]),
                            end=outcome.get("end", planned.get("end_time", "")))
            if planned["type"] == "create_trip":
                step.update(
                    destination=planned.get("destination", ""),
                    start_date=planned.get("start_date", ""),
                    end_date=planned.get("end_date", ""),
                )
            steps.append(step)
        # The visual receipt already carries the verified slot. Preserve any
        # additional findings without asking clients to parse translated prose.
        findings = action.get("findings") if results and results[-1].get("task_focus") else None
        action = {"kind": "manifest", "steps": steps} if steps else None
        if action and findings:
            action["findings"] = findings
    content = {"zh": m["content_zh"], "en": m["content_en"]}
    if retry and retry["scheduled"]:
        title = results[0]["title"]
        content = {"zh": f"已创建任务「{title}」，时间已另行安排。", "en": f"Created “{title}”. Scheduled separately."}
    return {"id": m["id"], "mode": m["mode"], "sender": m["sender_kind"], "speaker": m["speaker_slug"],
            "speaker_name": {"zh": m["speaker_zh"], "en": m["speaker_en"]},
            "content": content,
            "action": action, "action_state": "dismissed" if discarded else m["action_state"], "action_results": results,
            **({"can_discard": True} if action and discardable else {}),
            **({"user_message_id": origin} if origin else {}),
            **({"schedule_retry": retry} if retry else {}),
            "attachments": json.loads(m["attachments_json"]), "meta": meta}


def _say(db, uid, pid, mode, slug, zh, en, action=None, *, observe_as=None, lang="zh", meta=None) -> int:
    if action and observe_as:
        steps = action["steps"] if action["kind"] == "manifest" else [action]
        agent_brain.record_chat_observations(db, uid, observe_as, lang, steps)
        action = {"kind": "structured_plan", "queued": [], "results": [
            {"type": step["kind"], "status": "observed", "title": step["title"]} for step in steps
        ]}
        zh, en = "已在观察模式下记录建议。", "Logged the proposals in Shadow mode."
    name = AGENT_NAMES[slug]
    mid = db.execute(
        "INSERT INTO agent_messages(user_id,project_id,mode,sender_kind,speaker_slug,speaker_zh,speaker_en,content_zh,content_en,"
        "action_json,meta_json,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
        (uid, pid, mode, "agent", slug, name, name, zh, en, json.dumps(action, ensure_ascii=False) if action else "",
         json.dumps(meta or {}, ensure_ascii=False), int(time.time())),
    ).lastrowid
    if action and action.get("retry_source"):
        task_chain.sync_retry(db, uid, mid, action)
    return mid


def _pick_project(db, uid: int, domain: str):
    if domain == "work":
        return agent_brain.private_task_project(db, uid)
    row = db.execute("SELECT p.id FROM projects p JOIN project_members m ON m.project_id=p.id "
                     "WHERE m.user_id=? AND p.domain=? AND m.role IN ('owner','editor') ORDER BY p.id LIMIT 1", (uid, domain)).fetchone()
    return row["id"] if row else None


def _address_receipt(results):
    if not results or not all("address" in r for r in results):
        return None
    labels = {"queued": ("请确认地址变更", "Please confirm the address change"),
              "applied": ("已保存地址变更", "Saved the address change"),
              "undone": ("已撤销地址变更", "Reverted the address change"),
              "skipped": ("地址变更未执行，请刷新后核对", "Address change skipped; refresh and check the item"),
              "observed": ("已记录地址建议", "Logged the address proposal")}
    zh, en = [], []
    for r in results:
        status_zh, status_en = labels[r["status"]]
        target = f"{r.get('target_date') or ''} {r.get('title') or ''}".strip()
        zh.append(f"{status_zh}：{target} · {r['address'] or '清空地址'}")
        en.append(f"{status_en}: {target} · {r['address'] or 'clear address'}")
    return "\n".join(zh), "\n".join(en)


def _structured_chat_reply(results: list[dict], explicit: dict | None = None, findings: str = "") -> tuple[str, str]:
    """Use the verified outcomes, including mixed plans, rather than guesses made before execution."""
    if receipt := _address_receipt(results):
        return receipt
    if explicit:
        status = results[0]["status"]
        if status == "observed":
            return "已在观察模式下记录建议。", "Logged the proposal in Shadow mode."
        if status == "applied":
            title = results[0]["title"]
            if explicit["type"] == "save_memory":
                return f"已记住「{title}」。", f"I saved “{title}” as a memory."
            return f"已创建任务「{title}」。", f"I created the task “{title}”."
        return "未能执行这条指令，请检查工作区后重试。", "I couldn’t apply that instruction. Check your workspace and try again."
    counts = Counter("existing" if r.get("effect") == "already_linked" and r["status"] != "undone"
                     else r["status"] for r in results)
    zh, en = [], []
    for status, label, english in (
        ("applied", "已完成", "completed"),
        ("undone", "已撤销", "undone"),
        ("existing", "已存在，未重复添加", "already on file"),
        ("observed", "观察模式下记录了", "logged in Shadow mode"),
        ("queued", "待确认", "awaiting confirmation"),
        ("skipped", "已跳过", "skipped"),
    ):
        if n := counts[status]:
            zh.append(f"{label} {n} 项")
            en.append(f"{n} {english}")
    if results and results[-1].get("task_focus"):
        item = results[-1]
        if item["status"] == "skipped":
            if len(results) == 2 and results[0]["status"] in ("queued", "applied"):
                action = "已创建" if results[0]["status"] == "applied" else "待确认创建"
                zh = [f"{action}任务「{item['title']}」。未排入日程，请核对指定时段是否可用"]
                verb = "Created" if results[0]["status"] == "applied" else "Proposed"
                en = [f"{verb} the task “{item['title']}”. It wasn’t scheduled. Check availability for the requested hours"]
            else:
                zh.append(f"「{item['title']}」没有排入日程。请核对同名任务、已有安排和可用时段")
                en.append(f"“{item['title']}” was not scheduled. Check matching tasks, bookings and availability")
        else:
            when = f"{item['focus_date']} {item['start']}–{item['end']}"
            zh.append(f"「{item['title']}」{when}")
            en.append(f"“{item['title']}” {when}")
            if item["status"] == "queued" and (until := item.get("shift_until")):
                zh[-1] += f"。确认时如有冲突可顺延，最晚 {until} 结束"
                en[-1] += f". If the slot fills up, I’ll move it later and finish by {until}"
    elif len(results) == 1 and results[0].get("focus_date"):
        item = results[0]
        when = f"{item['focus_date']} {item['start']}–{item['end']}"
        if item["status"] == "skipped":
            return ("任务或可用时间已变化，这次没有排入日程。",
                    "The task or availability changed. No focus time was added.")
        zh.append(when)
        en.append(when)
    skipped = {item.get("type") for item in results if item["status"] == "skipped" and not item.get("task_focus")}
    if skipped.intersection({"create_trip_todo", "update_trip_memo", "create_trip_item",
                             "update_trip_item", "delete_trip_item", "add_trip_expense"}):
        zh.append("请在可编辑的行程中核对要操作的内容后重试")
        en.append("Check the details in a trip you can edit and try again")
    if "add_ledger_expense" in skipped:
        zh.append("请打开要记入的账本，核对金额和分摊人后重试")
        en.append("Open the intended ledger and check the amount and participants before retrying")
    if skipped.intersection({"create_task", "update_task", "move_task"}):
        zh.append("请核对任务所属项目和编辑权限后重试")
        en.append("Check the task’s project and your edit access before retrying")
    prefix = findings.strip() + "\n" if findings.strip() else ""
    return prefix + "，".join(zh) + "。", prefix + ", ".join(en) + "."


@dataclass
class _ChatTurn:
    project_id: int | None
    domain: str
    lead: str
    text: str
    seats: tuple[str, ...]
    history: dict
    attachments: list[dict]
    page: dict
    flight: dict | None = None
    share_anchor: int | None = None
    edit_snapshot: followups.EditSnapshot | None = None
    declined_flight: bool = False
    history_context: str | None = None


@dataclass
class _ChatReply:
    speaker: str
    zh: str
    en: str
    kind: str = "chat"
    action: dict | None = None
    project_id: int | None = None
    citations: list[str] | None = None
    bullets: list[str] | None = None
    ui_intents: list[dict] | None = None
    findings: str = ""
    meeting_offer: dict | None = None


def _check_chat_image_sources(db, uid, turn):
    # The source can belong to a different project than the currently open
    # page. Check after intent resolution and again before saving the answer.
    for prior in turn.history["recent_turns"]:
        if prior.get("images") and not agent_brain.chat_image_message(db, uid, prior["images"]):
            raise HTTPException(409, "Conversation access changed. Refresh the conversation.")


def _chat_attachments(db, uid: int, ids: list[str]) -> list[dict]:
    rows = []
    for att_id in ids:
        if not re.fullmatch(agent_brain.ATTACHMENT_ID_RE, att_id):
            raise HTTPException(404, "attachment not found")
        row = db.execute(
            "SELECT * FROM chat_attachments WHERE id=? AND user_id=? AND purged_at IS NULL", (att_id, uid),
        ).fetchone()
        if row is None:
            raise HTTPException(404, "attachment not found")
        rows.append(dict(row))
    if len(set(ids)) != len(ids):
        raise HTTPException(422, "duplicate attachment")
    if any(row["message_id"] is not None for row in rows):
        raise HTTPException(409, "attachment already sent")
    if sum(row["byte_size"] for row in rows) > agent_brain.MAX_TOTAL_ATTACHMENT_BYTES:
        raise HTTPException(422, "attachments exceed 16 MiB in total")
    return rows


def _chat_page(db, uid: int, body: ChatSend, pid: int | None, domain: str) -> dict:
    if body.page_context is None:
        return {}
    page = body.page_context.model_dump(exclude_none=True)
    scope = {"tab", "scope"}
    if body.cabin == "trips" and domain == "trip":
        scope.update(("traveler", "document_id", "project_id"))
    elif body.cabin == "work":
        scope.update(("task_id", "project_id"))
        if domain == "work" and page.get("scope") == "project" and page.get("project_id"):
            scope.add("milestone_id")
    elif body.cabin == "schedule":
        scope.add("date")
    elif body.cabin == "life":
        scope.add("project_id")
    elif body.cabin == "ledger":
        scope.add("ledger_id")
    page = {key: value for key, value in page.items() if key in scope}
    if "project_id" in page and page["project_id"] != pid:
        raise HTTPException(422, "page and chat refer to different projects")
    if task_id := page.get("task_id"):
        task = _need_task(db, task_id, uid)
        if page.get("project_id") and task["project_id"] != pid:
            raise HTTPException(422, "task is outside the selected project")
    if ledger_id := page.get("ledger_id"):
        _need_ledger(db, ledger_id, uid)
    if traveler := page.get("traveler"):
        if traveler not in agent_brain.trip_roster_keys(db, pid):
            raise HTTPException(422, "selected traveler is not on this trip")
    if doc_id := page.get("document_id"):
        row = db.execute("SELECT * FROM trip_documents WHERE id=? AND project_id=?", (doc_id, pid)).fetchone()
        if row is None or not _doc_visible_to(row, uid):
            raise HTTPException(404, "document not found")
    return page


def _work_page_context(db, uid: int, page: dict, lang: str) -> dict:
    """Resolve the visible project again after intent routing. Never infer it from a default project."""
    page = dict(page)
    selected = page.pop("milestone_id", None)
    pid = page.get("project_id")
    if page.get("scope") != "project" or not pid:
        return page
    project = db.execute(
        "SELECT p.name_zh, p.name_en, m.role FROM projects p JOIN project_members m ON m.project_id=p.id "
        "WHERE p.id=? AND p.domain='work' AND m.user_id=?", (pid, uid),
    ).fetchone()
    if not project:
        raise HTTPException(404, "project not found")
    locale = "en" if lang == "en" else "zh"
    page.update(project_name=project["name_" + locale], role=project["role"],
                can_edit_milestones=project["role"] in ROLES_WRITE)
    if selected:
        item = db.execute(
            "SELECT title_zh, title_en, target_date FROM project_milestones WHERE project_id=? AND id=?",
            (pid, selected),
        ).fetchone()
        if item:
            page["milestone_filter"] = {"title": item["title_" + locale], "target_date": item["target_date"]}
    return page


def _prepare_chat(body: ChatSend, user: dict) -> _ChatTurn:
    uid = user["id"]
    if not body.message.strip() and not body.attachment_ids:
        raise HTTPException(422, "a message or an image is required")
    if body.single_agent and body.mode != "router":
        raise HTTPException(422, "The unified conversation uses router mode")
    lead = "navi" if body.single_agent else agent_brain.resolve_chat_routing(
        body.message, body.mode, body.target, body.cabin, LEAD,
    )
    text = agent_brain.chat_instruction(body.message)
    seats = (lead,)
    if body.mode == "roundtable":
        third = {"trips": "roam", "life": "iggy", "work": "forge"}.get(body.cabin)
        if third is None:
            if re.search(r"出行|差旅|行程|\b(?:trip|travel|itinerary)\b", text, re.IGNORECASE):
                third = "roam"
            elif re.search(r"习惯|打卡|\b(?:habits?|streak)\b", text, re.IGNORECASE):
                third = "iggy"
            else:
                third = "forge"
        seats = ("navi", "tempo", third)
    with get_db() as db:
        if set(body.attachment_visibility) - set(body.attachment_ids):
            raise HTTPException(422, "visibility choices must refer to attachments in this message")
        attachments = _chat_attachments(db, uid, body.attachment_ids)
        pid = body.project_id or (body.page_context.project_id if body.page_context else None)
        flight = None if attachments else agent_brain.flight_chat_context(
            db, uid, body.mode, lead, text, pid,
            reply_to_id=body.reply_to_id if "reply_to_id" in body.model_fields_set else ...,
        )
        if flight:
            if body.mode == "router" and not body.single_agent:
                lead = agent_brain.resolve_chat_routing(body.message, body.mode, body.target, body.cabin, LEAD, flight_status=True)
                seats = (lead,)
            elif body.mode == "roundtable":
                seats = ("navi", "tempo", "roam")
                lead = "roam"
            if pid is None and flight["project_id"] is not None:
                prior_trip = db.execute("SELECT domain FROM projects WHERE id=?", (flight["project_id"],)).fetchone()
                if prior_trip and prior_trip["domain"] == "trip":
                    pid = flight["project_id"]
        if pid is None:
            pid = _pick_project(db, uid, {"trips": "trip", "life": "life"}.get(body.cabin, "work"))
        domain = "work"
        if pid is not None:
            _need_role(db, pid, uid, write=False)
            project = db.execute("SELECT domain FROM projects WHERE id=?", (pid,)).fetchone()
            if project is None:
                raise HTTPException(404, "project not found")
            domain = project["domain"]
        history = agent_brain.build_chat_history_window(
            db, uid, body.mode, lead, user["locale"],
            through=body.reply_to_id if "reply_to_id" in body.model_fields_set else ...,
        )
        page = _chat_page(db, uid, body, pid, domain)
        # Pin both references in one short read transaction, before any model call.
        if not db.in_transaction:
            db.execute("BEGIN")
        # Explicit null means composing began with no answer on screen.
        # Only legacy clients that omit the field may use the latest answer.
        anchor = body.reply_to_id
        if "reply_to_id" not in body.model_fields_set:
            anchor = db.execute("SELECT max(id) FROM agent_messages WHERE user_id=?", (uid,)).fetchone()[0]
        turn = _ChatTurn(pid, domain, lead, text, seats, history, attachments, page, flight, anchor)
        if not attachments and body.mode != "roundtable":
            turn.edit_snapshot = followups.edit_snapshot(db, uid, body, turn)
    return turn


def _local_booking_reply(db, uid, project, text, days):
    """Only propose whole, verifiable bookings when the model is unavailable."""
    pid, start = project["id"], project["start_date"]
    drafts = travel.parse_bookings_local(text, trip_tz=project["timezone"], trip_start=start,
                                         trip_days=days, require_all=True)
    if not drafts or any(not d.get("start_time") or not d.get("end_time") for d in drafts):
        return _ChatReply("roam", "订单信息不完整。请补充每段的起止地点和时间，或在出行舱核对原件。尚未写入。",
                          "I need the route and both times for each leg. You can also review the original in Trips. Nothing saved.")
    for draft in drafts:
        if not draft.get("date") and days > 1 and (len(drafts) > 1 or not travel._relative_booking_day(text, days)):
            return _ChatReply("roam", "请补充订单日期，方便放到行程的正确一天。尚未写入。",
                              "Which date is this booking for? Nothing saved yet.")
        try:
            day = (date.fromisoformat(draft["date"]) if draft.get("date")
                   else date.fromisoformat(start) + timedelta(days=draft["day_index"] - 1))
            draft["date"] = day.isoformat()
            _validate_booking_times(project, draft)
        except (ValueError, TypeError, OverflowError):
            return _ChatReply("roam", "请核对订单日期、当地时间和是否跨天。尚未写入。",
                              "Check the dates, local times and any change of day. Nothing saved.")
    steps, zh, en = [], [], []
    for d in travel.distinct_booking_drafts(drafts):
        offset = d.get("day_offset") or 0
        if d["kind"] == "stay":
            offset = (d.get("end_day") or d["day_index"]) - d["day_index"]
        timing = f"{d['start_time']}–{d['end_time']}" + (f" ({offset:+d}d)" if offset else "")
        badge = d["badge"] if d["badge"] not in ("FLIGHT", "#STAY") else ""
        label = " ".join(filter(None, (d["date"], badge, timing)))
        zh.append(f"{label} · {d['title_zh']}")
        en.append(f"{label} · {d['title_en']}")
        steps.append({**d, "kind": "create_booking", "kind_item": d["kind"], "project_id": pid, "title": d["title_zh"]})
    summary_zh, summary_en = "\n".join(zh), "\n".join(en)
    if (agent_brain.is_read_only_question(text) or agent_documents.read_only_request(text)
            or _role(db, pid, uid) not in ROLES_WRITE):
        return _ChatReply("roam", summary_zh + "\n未写入行程。", summary_en + "\nNo changes made.", "grounded_qa")
    action = steps[0] if len(steps) == 1 else {
        "kind": "manifest", "project_id": pid, "title": travel.booking_summary(drafts), "steps": steps,
    }
    action["booking_trip"] = {"zh": project["name_zh"], "en": project["name_en"] or project["name_zh"]}
    return _ChatReply("roam", f"{summary_zh}\n确认后写入「{project['name_zh']}」。",
                      f"{summary_en}\nConfirm to add to {project['name_en'] or project['name_zh']}.",
                      "proposal", action, pid)


def _local_chat_tool(db, user: dict, turn: _ChatTurn) -> _ChatReply | None:
    text, uid = turn.text, user["id"]
    today = date.fromisoformat(_today(user))
    tool = agent_brain.chat_tool(text)
    if tool == "timezone":
        today = agent_brain.requested_day(text, today)
        peer, peer_time = agent_brain.chat_peer_time(text)
        home_time, delta = timezones.convert_hhmm(peer_time, peer, user["home_timezone"], today)
        block_date = (today + timedelta(days=delta)).isoformat()
        zh = f"{peer} 的 {peer_time} 对应你这边 {block_date} {home_time}。"
        en = f"{peer_time} in {peer} is {home_time} for you on {block_date}."
        minutes = schedule.minutes(home_time)
        if agent_brain.is_read_only_question(text) or minutes >= 23 * 60 + 59:
            return _ChatReply("tempo", zh, en, "grounded_qa", citations=[f"{peer} → {user['home_timezone']}"])
        end = schedule.clock(min(minutes + 45, 23 * 60 + 59))
        if schedule.unchecked_window(db, uid, block_date, home_time, end, user["home_timezone"]):
            return _ChatReply("tempo", zh + " 还没核对这个时段的 Google 日历，暂未安排会议。",
                              en + " Google Calendar hasn’t been checked for this time. No meeting was added.",
                              "grounded_qa", citations=[f"{peer} → {user['home_timezone']}"])
        action = {"kind": "create_block", "title": text[:120], "start": home_time, "end": end, "date": block_date,
                  "peer_time": peer_time, "peer_tz": peer}
        return _ChatReply("tempo", zh + " 已起草会议块，确认后写入日程。",
                          en + " Confirm the draft to add it to your schedule.", "proposal", action)
    if tool == "manifest" and turn.project_id is not None and not agent_brain.is_read_only_question(text):
        manifest = llm.build_multistep_manifest(db, uid, turn.project_id, turn.domain, text, today.isoformat())
        count = len(manifest["steps"])
        zh = f"已拆解为 {count} 步变更清单，确认后可一次执行或撤销。"
        en = f"I drafted a {count}-step Change Manifest you can apply or undo in one step."
        if (not any(step["kind"] == "create_block" for step in manifest["steps"])
                and schedule.unchecked_window(db, uid, today.isoformat(), "09:00", "20:30", user["home_timezone"])):
            zh += "今天的 Google 日历忙闲还未完全核对，清单里没有排专注时段。"
            en += "Today’s Google Calendar check is incomplete. The draft includes no focus block."
        return _ChatReply(turn.lead, zh, en, "proposal", manifest)
    if tool not in ("booking", "flights", "radar"):
        return None

    trip_id = turn.project_id if turn.domain == "trip" else None
    if tool == "booking" and trip_id is None:
        writable = db.execute(
            "SELECT p.id FROM projects p JOIN project_members m ON m.project_id=p.id "
            "WHERE m.user_id=? AND p.domain='trip' AND m.role IN ('owner','editor') LIMIT 2", (uid,),
        ).fetchall()
        if len(writable) != 1:
            return _ChatReply("roam", "请先在出行舱选择要加入的行程，订单尚未写入。",
                              "Choose the destination trip first. No booking has been saved.")
        trip_id = writable[0]["id"]
    if trip_id is None and turn.domain != "trip":
        trip_id = _pick_project(db, uid, "trip")
    if trip_id is None:
        return None
    row = db.execute("SELECT * FROM projects WHERE id=?", (trip_id,)).fetchone()
    if row is None:
        raise HTTPException(404, "project not found")
    project = dict(row)
    start, end = project["start_date"], project["end_date"]
    days = max(1, (date.fromisoformat(end) - date.fromisoformat(start)).days + 1) if start and end else 5
    if tool == "booking":
        return _local_booking_reply(db, uid, project, text, days)
    if tool == "flights":
        airports = [] if travel.is_rail_transit(text) else travel._extract_ordered_airports(text)
        if len(airports)!=2 or airports[0][0]==airports[1][0]:
            return _ChatReply("roam","请告诉我出发和抵达机场，确认后可查参考班次。",
                              "Which departure and arrival airports should I use?", "grounded_qa")
        origin,destination=airports[0][0],airports[1][0]
        day=agent_brain.requested_day(text,today)
        if day==today and "今天" not in text and "today" not in text.lower():
            day=(end or start or day.isoformat()) if "返程" in text else (start or day.isoformat())
        try:
            result=travel.search_flights(origin,destination,str(day))
        except ValueError:
            return _ChatReply("roam","请核对两个机场及日期。","Check both airports and date.","grounded_qa")
        info=", ".join(f"{f['badge']} {f['start_time']} → {f['end_time']}" for f in result["flights"][:3])
        return _ChatReply("roam",f"{origin} → {destination} · {day} 参考班次 {info}。仅供估算，未核实余票，未生成订单。",
                          f"{origin} → {destination} · {day} Reference flights {info}. Availability unverified. No booking made.",
                          "grounded_qa",project_id=trip_id,citations=["Reference timetable"])
    items = [dict(row) for row in db.execute("SELECT * FROM trip_items WHERE project_id=?", (trip_id,))]
    radar = travel.trip_radar(project, items)
    weather = radar["weather"][0]
    tips_zh = " ".join(alert["title"]["zh"] for alert in radar["alerts"][:2])
    tips_en = " ".join(alert["title"]["en"] for alert in radar["alerts"][:2])
    estimate = radar["weather_source"] != "open-meteo"
    zh = "天气参考" if estimate else "天气预报"
    en = "weather estimate" if estimate else "weather forecast"
    return _ChatReply(
        "scout", f"{radar['city']['zh']}{zh}（{weather['min_c']}–{weather['max_c']}°C，{weather['label']['zh']}）。{tips_zh}",
        f"{radar['city']['en']} {en} ({weather['min_c']}–{weather['max_c']}°C, {weather['label']['en']}). {tips_en}",
        "grounded_qa", project_id=trip_id, citations=[f"Travel Radar #{trip_id}"],
    )


def _grounded_reply(db, user, body, turn, seat, *, scope="") -> _ChatReply:
    selected = None
    if body.voice_turn and body.cabin == "work" and turn.domain == "work":
        selected = turn.page.get("project_id") or body.project_id
    brief = agent_brain.build_grounded_briefing(db, user, turn.text, body.cabin, seat, scope=scope,
                                               work_project_id=selected)
    return _ChatReply(seat, brief["zh"], brief["en"], brief["reply_kind"], citations=brief["citations"][user["locale"]])


def _compound_chat_reply(db, user, body, turn, *, speaker=None, skip_trips=False):
    roles = agent_brain.briefing_roles(turn.text)
    if len(roles) < 2 or (agent_brain.has_write_verb(turn.text) and not personal_requests.read_only(turn.text)):
        return None
    tz = user["home_timezone"]
    checked = timezones.datetime.now(ZoneInfo(tz)).strftime("%Y-%m-%d %H:%M")
    zh, en = [f"工作区快照 {checked}（{tz}）。"], [f"Workspace snapshot at {checked} ({tz})."]
    citations = []
    for seat, scope in roles:
        if scope == "trips" and skip_trips:
            continue
        name = AGENT_NAMES[seat]
        zh_label, en_label = ({
            "triage": ("今天", "Today"), "schedule": ("日程", "Calendar"), "work": ("工作", "Work"),
            "trips": ("出行", "Travel"), "life": ("生活", "Life"), "external": ("公开资料", "Public sources"),
        }[scope] if body.single_agent else (name, name))
        if scope == "external":
            zh.append(f"{zh_label} · 本轮没有可引用的公开查证结果。")
            en.append(f"{en_label} · No citable public findings this turn.")
            continue
        brief = _grounded_reply(db, user, body, turn, seat, scope=scope)
        zh.append(f"{zh_label} · {brief.zh}")
        en.append(f"{en_label} · {brief.en}")
        citations.extend(brief.citations or [])
    return _ChatReply(speaker or turn.lead, "\n".join(zh), "\n".join(en), "grounded_qa",
                      citations=list(dict.fromkeys(citations)))


def _flight_day(text, today, anchor=None):
    tokens = agent_brain.flight_dates(text)
    if len(tokens) != 1:
        return None
    text = tokens[0]
    digits = [int(x) for x in re.findall(r"\d+", text)]
    if len(digits) == 3:
        try:
            return date(*digits)
        except ValueError:
            return None
    if digits:
        if name := re.search(r"[A-Za-z]{3}", text):
            months = ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec")
            month, day = months.index(name[0].lower()) + 1, digits[0]
            if len(digits) == 2:
                try:
                    return date(digits[1], month, day)
                except ValueError:
                    return None
        else:
            month, day = digits
            # 4-12 and 4.12 have two common readings. Keep the known month/day slash convention.
            if ("-" in text or "." in text) and month != day and day <= 12:
                return None
        anchor = anchor or today
        candidates = []
        for year in (anchor.year - 1, anchor.year, anchor.year + 1):
            try:
                candidates.append(date(year, month, day))
            except ValueError:
                continue
        return min(candidates, key=lambda value: abs(value - anchor), default=None)
    if text == "前天":
        return today - timedelta(days=2)
    if text.startswith("昨") or text.lower() == "yesterday":
        return today - timedelta(days=1)
    if text.startswith("今") or text.lower() == "tonight":
        return today
    if text.startswith("明"):
        return today + timedelta(days=1)
    if agent_brain.is_flight_weekday(text):
        day = agent_brain.requested_day(text, today)
        if text.startswith("上"):
            return today + timedelta(days=day.weekday() - today.weekday() - 7)
        if text.lower().startswith("last "):
            return day - timedelta(days=7)
        return day
    if re.search(r"后天|\b(?:today|tomorrow)\b", text, re.I):
        return agent_brain.requested_day(text, today)
    return None


def _itinerary_flight_number(leg):
    numbers = agent_brain.flight_numbers(leg["code_badge"])
    # Transit rows also include airport transfers and rail services such as G1234.
    if len(numbers) != 1 or leg["day_index"] < 1 or not leg["service_day"] or not trip_notifications._flight_leg(leg):
        return None
    return next(iter(numbers))


def _flight_itinerary(db, user, trip_id, number, day, today):
    """Select the requester's own or shared leg without guessing between service dates."""
    day = day.isoformat() if day is not None else None
    today = today.isoformat()
    rows = db.execute(
        "SELECT ti.*, p.start_date, p.timezone, date(p.start_date,printf('%+d days',ti.day_index-1)) AS service_day "
        "FROM trip_items ti JOIN projects p ON p.id=ti.project_id "
        "JOIN project_members m ON m.project_id=p.id AND m.user_id=? WHERE p.domain='trip' AND ti.kind='transit' AND ti.day_index>0 "
        "AND (? IS NULL OR p.id=?) AND (?='' OR upper(replace(replace(ti.code_badge,' ',''),'-',''))=?) "
        "AND (? IS NULL OR date(p.start_date,printf('%+d days',ti.day_index-1))=?) "
        "AND (? IS NOT NULL OR ?!='' OR ? IS NOT NULL OR "
        "date(p.start_date,printf('%+d days',ti.day_index-1)) BETWEEN date(?,'-1 day') AND date(?,'+1 day'))",
        (user["id"], trip_id, trip_id, number, number, day, day, trip_id, number, day, today, today),
    )
    match = None
    for row in rows:
        if not travel.item_applies_to_traveler(dict(row), user["username"]) or not _itinerary_flight_number(row):
            continue
        if match is not None:
            return None
        match = row
    return match


def _flight_unavailable(turn):
    reply = _ChatReply(turn.lead, "无法沿用上一班次，请重新提供航班号和出发地当地日期。",
                       "Please provide the flight number and local departure date again.", "grounded_qa")
    return reply, None, {"unavailable": True}


def _flight_schedule_version(leg):
    return trip_changes.version(leg["code_badge"], leg["service_day"], leg["start_time"], leg["end_time"],
                                leg["day_offset"], trip_status.transit_zones(leg), leg["title_zh"], leg["title_en"])


def _verify_flight_context(db, uid, context, reference):
    # The public lookup runs outside the write transaction. Recheck permission
    # and the schedule before saving or showing either the answer or its sources.
    versions = context.get("checked_schedules", {})
    keys = {(ref.get("trip_id"), ref.get("item_id")) for ref in (context.get("prior"), reference)
            if ref and ("trip_id" in ref or "item_id" in ref)}
    for trip_id, item_id in keys:
        current = followups.flight_item(db, uid, {"trip_id": trip_id, "item_id": item_id})
        if current is None:
            raise HTTPException(403, "This conversation is no longer available.")
        expected = versions.get((trip_id, item_id))
        if expected and _flight_schedule_version(current) != expected:
            raise HTTPException(409, "Flight itinerary changed during lookup. Please check again.")


def _flight_board_times(board, day, updated, checked):
    """Keep the schedule, estimate and lookup clocks in the board's local offset."""
    planned = datetime.fromisoformat(board["scheduled"])
    airport = board["airport"]
    zone = planned.tzinfo

    def clock(value):
        local = value.astimezone(zone)
        return local.strftime("%H:%M" if local.date() == day else "%Y-%m-%d %H:%M")

    zh, en = [], []
    departure = board["direction"] == "departure"
    if board.get("revised"):
        revised = datetime.fromisoformat(board["revised"])
        delta = int((revised - planned).total_seconds() // 60)
        zh.append(f"预计{'起飞' if departure else '抵达'} {clock(revised)}，比原定 {clock(planned)} 晚 {delta} 分钟。")
        en.append(f"Estimated {'departure' if departure else 'arrival'} at {clock(revised)}, "
                  f"{delta} min later than the scheduled {clock(planned)}.")
    else:
        zh.append(f"计划{'起飞' if departure else '抵达'} {clock(planned)}。")
        en.append(f"Scheduled {'departure' if departure else 'arrival'} at {clock(planned)}.")
    source_zh = f"更新 {clock(updated)} · " if updated else ""
    source_en = f"Updated {clock(updated)} · " if updated else ""
    label = f"{airport} · {zone}"
    zh.append(f"{source_zh}查询 {clock(checked)}（{label}）")
    en.append(f"{source_en}Checked {clock(checked)} ({label})")
    return "\n".join(zh), "\n".join(en)


def _chat_flight_status(db, user, body, turn, agent, on_stage):
    context = turn.flight
    if context.get("unavailable"):
        return _flight_unavailable(turn)
    prior = context["prior"]
    source = None
    if "trip_id" in prior or "item_id" in prior:
        source = followups.flight_item(db, user["id"], prior)
        if source is None:
            raise HTTPException(403, "This conversation is no longer available.")
    # A follow-up belongs to a specific booking. Another passenger or a second
    # flight with the old number/date must never take over after a rebooking.
    bound = source if prior.get("follow_item", True) else None
    today = date.fromisoformat(_today(user))
    number = context["number"]
    old_number = False
    if bound is not None:
        current = _itinerary_flight_number(bound)
        if not current:
            return _flight_unavailable(turn)
        last_day = date.fromisoformat(bound["service_day"])
        if agent_brain.flight_numbers(turn.text) and number != current:
            # An explicit old number is not a request to look up the replacement.
            old_number = True
            bound = None
        else:
            number = current
    else:
        anchor = prior.get("date") or prior.get("date_anchor")
        last_day = date.fromisoformat(anchor) if anchor else _flight_day(prior.get("text", ""), today)
    day = _flight_day(turn.text, today, last_day)
    invalid_day = day is None and bool(old_number or prior.get("invalid_day") or agent_brain.flight_dates(turn.text))
    if not invalid_day and day is None:
        day = last_day
    trip_id = prior.get("trip_id") or (turn.project_id if turn.domain == "trip" else None)
    leg = None
    if not context["ambiguous"] and not invalid_day:
        leg = bound if bound is not None and day == last_day else _flight_itinerary(db, user, trip_id, number, day, today)
    if leg is not None:
        number = next(iter(agent_brain.flight_numbers(leg["code_badge"])))
        day = date.fromisoformat(leg["service_day"])
    disabled = context["offline"] or body.web_search is False or (
        prior.get("offline") and body.web_search is not True and not context["reopen"]
    )
    reference = {"number": number, "date": day.isoformat() if day else None, "offline": bool(disabled),
                 "offline_requested": context["offline"]}
    if context["ambiguous"]:
        reference["ambiguous"] = True
    if invalid_day:
        reference["invalid_day"] = True
        if last_day:
            reference["date_anchor"] = last_day.isoformat()
    if leg is not None:
        reference.update(trip_id=leg["project_id"], item_id=leg["id"])
    elif prior.get("trip_id"):
        # An explicit different date keeps the source's visibility restrictions
        # without pulling a later follow-up back to the original departure date.
        reference.update(trip_id=prior["trip_id"], item_id=prior["item_id"], follow_item=False)
    context["checked_schedules"] = {
        (item["project_id"], item["id"]): _flight_schedule_version(item)
        for item in (bound, leg) if item is not None
    }
    live = llm.try_live_flight_status(db, user["id"], agent, number, day, on_stage=on_stage) if number and day and not disabled else None
    citations = list(live["flight_citations"]) if live else []
    label = " ".join(filter(None, (number, reference["date"])))
    if result := (live or {}).get("flight_status"):
        statuses = {
            "landed": ("已落地", "landed"), "departed": ("已起飞", "departed"),
            "delayed": ("延误", "delayed"), "cancelled": ("取消", "cancelled"), "diverted": ("备降", "diverted"),
            "estimated_arrival": ("预计抵达", "estimated arrival"), "scheduled": ("仅有公开计划时刻", "published schedule only"),
        }
        zh_status, en_status = statuses[result["status"]]
        stamp = result["event_time"] if result["status"] in ("landed", "departed", "estimated_arrival") else None
        when = f" {stamp.isoformat(timespec='minutes').replace('T', ' ')}" if stamp else ""
        zh, en = f"{label} · {zh_status}{when}。", f"{label} · {en_status}{when}."
        if result["status"] == "departed":
            zh += "尚未核实落地。"
            en += " Landing has not been verified."
        if board := result.get("board"):
            timing_zh, timing_en = _flight_board_times(board, day, result["source_updated_at"], live["checked_at"])
            zh += "\n" + timing_zh
            en += "\n" + timing_en
        else:
            if updated := result["source_updated_at"]:
                source_time = updated.isoformat(timespec="minutes").replace("T", " ")
                zh += f" 来源更新时间 {source_time}。"
                en += f" Source updated at {source_time}."
            checked = live["checked_at"].isoformat(timespec="minutes").replace("T", " ")
            zh += f" 查询于 {checked}。公开状态可能滞后，预计时间仍可能变化。"
            en += f" Checked at {checked}. Public reports may lag, and estimated times can change."
        citations = [result["citation"], *(entry for entry in citations if entry != result["citation"])][:6]
    else:
        zh, en = (f"{label} 的实际状态尚未核实。", f"Actual status for {label} is unverified.") if label else ("航班实际状态尚未核实。", "Actual flight status is unverified.")
        if number and not day:
            zh += " 请提供出发地当地日期。"
            en += " Please provide the local departure date."
        elif not number and day:
            zh, en = f"出发日期是 {label}。请补充航班号。", f"Departure date: {label}. What is the flight number?"
        elif not number:
            zh += " 请提供一个航班号和出发地当地日期。"
            en += " Provide the flight number and local departure date for the specific flight."
        if disabled:
            zh += " 本轮按你的设置离线处理。"
            en += " This turn was handled offline as requested."
        elif live and live["web_searched"]:
            checked = live["checked_at"].isoformat(timespec="minutes").replace("T", " ")
            zh += f" {checked} 查询了公开来源，未取得该班次有日期的可靠动态。"
            en += f" Public sources were searched at {checked}, with no reliable dated status for this flight."
        elif number and day:
            zh += " 本轮未能完成公开检索。"
            en += " A public search could not be completed this turn."
    if leg is not None:
        depart, arrive = trip_status.scheduled_transit(leg, leg)
        planned = " → ".join(stamp.isoformat(timespec="minutes").replace("T", " ") for stamp in (depart, arrive) if stamp)
        if planned:
            zh += f" Orbit 行程计划 {planned}。"
            en += f" Orbit itinerary plan {planned}."
        citations.append(f"{'行程' if user['locale'] == 'zh' else 'Trip'} #{leg['project_id']}")
    if re.search(r"听说|报备|已经确认|我(?:刚|已).{0,5}(?:落地|抵达)|\b(?:heard|I (?:just|already) landed)\b", turn.text, re.I):
        zh += " 聊天中提到的情况属于用户提供的信息。"
        en += " The status mentioned in chat is a user report."
    return _ChatReply(turn.lead, zh, en, "grounded_qa", citations=citations), live, reference


def _capability_reply(lead: str, engine: llm.EngineMeta, gear: str = "") -> _ChatReply:
    if engine["mode"] == "live_gateway":
        model = engine["model"] or engine["provider"]
        if engine["vision_capable"]:
            status_zh, status_en = f"当前网关 {model} 支持看图与实时联网检索。", f"The current gateway ({model}) supports vision and live web search."
        else:
            status_zh, status_en = f"当前模型 {model} 仅处理文字，支持实时联网检索。", f"The current model ({model}) handles text and live web search."
    elif engine["mode"] == "circuit_open":
        status_zh, status_en = "当前预算已达上限，由本地引擎处理文字。", "The budget cap is active. The local planner handles text."
    elif engine["mode"] == "gateway_error":
        status_zh, status_en = "当前网关无法处理这条请求，由本地引擎处理文字。", "The gateway could not handle this request. The local planner handles text."
    else:
        status_zh, status_en = "当前使用本地引擎，配置视觉模型网关后可看图。", "The local planner is active. Image reading requires a vision-enabled gateway."
    persona = agent_brain.SEAT_PERSONAS[lead]
    authority = {
        "shadow": ("当前为观察模式。我会记录建议，不会替你执行。", "Shadow mode logs suggestions without acting."),
        "copilot": ("当前为协作模式。明确交代的单项建任务、记偏好可以直接完成，多项操作一起确认。",
                    "In Copilot mode I can create a named task or save a preference directly. Review grouped changes together."),
        "autopilot": ("当前为自动模式。我能直接执行有权限的操作，移动任务到其他项目、发布共享技能仍需确认。",
                      "Autopilot can apply permitted changes directly. Moving tasks between projects and publishing shared skills still require confirmation."),
    }.get(gear, ("", ""))
    examples = {
        "roam": ("你可以说“读一下 B 上传的机票”。我会在当前行程查找可见原件，把读到的航班、当地日期和乘客放进确认卡。在选定行程后，可以找回本人历史凭证。确认存入行程时，再选择仅自己可见或同行共享。",
                 "Ask me to read a companion’s ticket. I can find the trip original and draft flights with local dates and passengers for confirmation. With a trip selected, say “Recover my previous chat vouchers for this trip” to review your originals and choose who can see each one before saving."),
        "forge": ("选中任务后，可以让我查项目进度，或把无所属任务移入你指定的项目。移动前会列出任务和目标项目。",
                  "Select a task to check progress or move an unassigned task. I’ll show the task and destination for approval."),
    }
    zh, en = examples.get(lead, ("我可以查询你有权查看的工作区记录，并列出实际查阅的来源。",
                                 "I can look up workspace records you can access and show the sources I consulted."))
    zh, en = f"{authority[0]} {zh}", f"{authority[1]} {en}"
    return _ChatReply(
        lead,
        f"我是 {AGENT_NAMES[lead]}。{persona['zh']} {zh} 每条消息可附 3 份文件，支持 PNG、JPEG、WebP（每张最多 4 MB）和 PDF（每份最多 12 MB）。{status_zh}",
        f"I’m {AGENT_NAMES[lead]}. {persona['en']} {en} Attach up to three files per message: PNG, JPEG or WebP up to 4 MB each, or PDFs up to 12 MB each. {status_en}",
    )


def _local_chat_replies(db, user, body, turn, intent, engine) -> list[_ChatReply]:
    if (body.mode != "roundtable" and not turn.attachments and intent not in {"tool", "navigate", "explicit"}
            and shared_skills.describes_method(turn.text)):
        return [_ChatReply(
            turn.lead,
            "收到，这个方法可以整理成一份步骤清单。还没有发布到共享技能库。",
            "This method could become a step-by-step checklist. Nothing has been published to Shared skills.",
        )]
    tool_reply = _local_chat_tool(db, user, turn) if intent == "tool" else None
    if tool_reply and body.mode != "roundtable":
        return [tool_reply]
    if turn.attachments:
        return [_ChatReply(
            turn.lead, "图片已收到。当前引擎无法读取图片内容。你可以贴上关键文字，或配置可看图的模型后重试。",
            "I received the image. The current engine cannot read it. Paste the relevant text or try with a vision-enabled model.",
        )]
    if intent == "navigate":
        nav = agent_brain.detect_navigation_intent(turn.text)
        if nav:
            return [_ChatReply(
                turn.lead,
                f"好的，正在为你{nav['label']['zh']}。",
                f"Sure — {nav['label']['en']}.",
                "chat",
                ui_intents=[nav],
            )]
    if intent == "greeting":
        pulse = _grounded_reply(db, user, body, turn, turn.lead)
        persona = agent_brain.SEAT_PERSONAS[turn.lead]
        name = AGENT_NAMES[turn.lead]
        return [_ChatReply(turn.lead, f"你好，我是 {name}。{persona['zh']} {pulse.zh.split('。', 1)[0]}。",
                           f"Hi, I’m {name}. {persona['en']} {pulse.en.split('. ', 1)[0].rstrip('.')}.")]
    if intent == "capability":
        return [_capability_reply(turn.lead, engine)]
    compound = _compound_chat_reply(db, user, body, turn, speaker=turn.seats[-1] if body.mode == "roundtable" else None)
    if compound and body.mode != "roundtable":
        return [compound]
    if intent == "clarify" and body.mode != "roundtable":
        return [_ChatReply(turn.lead, "我在。你想了解工作区的情况，还是有具体事项需要我起草？",
                           "I’m here. Would you like an update on your workspace, or is there something specific to draft?")]

    action = None
    if tool_reply:
        action = tool_reply.action
    elif body.voice_turn and intent == "proposal":
        # Without a verified command or a parsed plan, a stray word must not
        # become the title of a task merely because Work is open.
        return [_ChatReply(turn.lead, "这句话我没听明白，可以换个说法吗？", "Could you say that another way?", "clarify")]
    elif intent == "proposal" and turn.project_id is not None and turn.lead != "scout":
        action = {"kind": "create_trip_item" if turn.domain == "trip" else "create_task",
                  "title": turn.text[:120], "project_id": turn.project_id}
    if body.mode == "roundtable":
        navi_scope = "work" if turn.seats[-1] == "roam" and re.search(r"发布|研发|\b(?:launch|release)\b", turn.text, re.IGNORECASE) else "triage"
        scopes = (navi_scope, "schedule", {"forge": "work", "roam": "trips", "iggy": "life"}[turn.seats[-1]])
        replies = [_grounded_reply(db, user, body, turn, seat, scope=scope)
                   for seat, scope in zip(turn.seats, scopes, strict=True)]
        if compound:
            replies[-1] = compound
            return replies
        final = replies[-1]
        if tool_reply:
            final.zh += " " + tool_reply.zh
            final.en += " " + tool_reply.en
        if action and not agent_brain.is_read_only_question(turn.text):
            final.kind, final.action = "proposal", action
            final.project_id = tool_reply.project_id if tool_reply else None
            final.zh += " 行动草稿可在下方确认。"
            final.en += " You can confirm the draft below."
        return replies
    if action:
        return [_ChatReply(turn.lead, "已整理成一张待确认的草稿。", "I drafted that for your confirmation.", "proposal", action)]
    if intent == "proposal" and turn.project_id is None:
        return [_ChatReply(turn.lead, "请先选一个可编辑项目，再起草这项操作。",
                           "Choose an editable project to draft that change.")]
    return [_grounded_reply(db, user, body, turn, turn.lead)]


def _gateway_replies(live, body, turn, intent) -> tuple[list[_ChatReply], list]:
    if not live:
        return [], []
    drafts = live.get("turns", []) if body.mode == "roundtable" else [live["plan"]] if live.get("plan") else []
    if not drafts:
        return [], []
    actions = live.get("actions", []) if body.mode == "roundtable" else drafts[0]["actions"]
    if intent in ("greeting", "capability", "navigate") or agent_brain.is_read_only_question(turn.text):
        actions = []
    if len(drafts) == 1 and drafts[0].get("reply_kind") == "chat":
        actions = []
    # Web-search turns are templated as grounded_qa; keep concrete write actions the model returned
    # unless the user only asked a read-only question (otherwise the reply promises a card that never shows).
    if intent == "grounded_qa" and not (actions and agent_brain.has_write_verb(turn.text)):
        actions = []
    if turn.lead == "scout" and intent not in ("explicit", "proposal", "tool"):
        actions = []
    candidates = agent_brain.plan_actions(actions)
    if turn.attachments:
        candidates = llm.vision_safe_actions(candidates)
    replies = [
        _ChatReply(
            plan.get("seat", turn.lead), plan["reply"], plan["reply"],
            plan.get("reply_kind", "grounded_qa" if intent == "grounded_qa" else "chat"),
            citations=plan.get("citations"), bullets=plan.get("bullets"), findings=plan.get("findings", ""),
        )
        for plan in drafts
    ]
    return replies, candidates


def _existing_voucher_leg(db, uid, pid, action, attachments):
    """Reuse a confirmed link for the same original bytes, trip, local flight and exact passenger list."""
    if not attachments or not pid or action.get("trip_id") != pid or action.get("kind") != "flight":
        return None
    if not all(action.get(key) for key in ("badge", "date", "start_time")):
        return None
    matches = set()
    for att in attachments:
        mapped = db.execute("SELECT document_id FROM chat_trip_archives WHERE attachment_id=? AND project_id=?",
                            (att["id"], pid)).fetchone()
        if mapped:
            doc_id = mapped["document_id"]
        else:
            doc = db.execute("SELECT id FROM trip_documents WHERE project_id=? AND uploader_user_id=? AND sha256=? "
                             "AND original_name=? AND visibility=? ORDER BY created_at,id LIMIT 1",
                             (pid, uid, att["sha256"], att["original_name"],
                              trip_hub.document_visibility(db, uid, att["visibility"]))).fetchone()
            doc_id = doc["id"] if doc else None
        if not doc_id:
            continue
        for row in db.execute(
            "SELECT i.* FROM trip_document_items l JOIN trip_documents d ON d.id=l.document_id "
            "JOIN trip_items i ON i.id=l.trip_item_id AND i.project_id=l.project_id JOIN projects p ON p.id=l.project_id "
            "WHERE l.project_id=? AND d.project_id=l.project_id AND d.uploader_user_id=? AND d.id=? AND i.kind='transit' "
            "AND replace(upper(i.code_badge),' ','')=? AND i.start_time=? AND date(p.start_date,printf('%+d days',i.day_index-1))=?",
            (pid, uid, doc_id, action["badge"].upper().replace(" ", ""), action["start_time"], action["date"]),
        ):
            if (set(travel.parse_travelers_json(row["travelers_json"])) == set(action.get("travelers") or [])
                    and (not action.get("end_time") or not row["end_time"] or row["end_time"] == action["end_time"])
                    and agent_documents.compatible_flight_route(row, action)):
                matches.add(row["id"])
    if len(matches) > 1:
        raise HTTPException(409, "multiple linked flights match; select the intended leg")
    return next(iter(matches), None)


def _chat_archive_receipt(doc):
    return {key: doc[key] for key in ("id", "project_id", "title", "ext", "file_url")}


def _archive_version(db, project, item_ids):
    """Verify who will see the file and what it will be linked to at confirmation."""
    versions = []
    if item_ids:
        marks = ",".join("?" for _ in item_ids)
        for item in db.execute(
            f"SELECT * FROM trip_items WHERE project_id=? AND id IN ({marks}) AND kind!='checklist' ORDER BY id",
            (project["id"], *item_ids),
        ):
            versions.append(trip_changes.item_version(item, project))
    return trip_changes.version(_booking_scope(db, project, "shared"), versions)


def _chat_archive_candidate(db, project, att, doc_kind, item_ids=()):
    pid = project["id"]
    doc = db.execute(
        "SELECT d.id, d.project_id, d.title, d.ext FROM chat_trip_archives a "
        "LEFT JOIN trip_documents d ON d.id=a.document_id AND d.project_id=a.project_id AND d.uploader_user_id=? "
        "WHERE a.attachment_id=? AND a.project_id=?",
        (att["user_id"], att["id"], pid),
    ).fetchone()
    if doc and doc["id"] is None:
        return None
    if doc is None and db.execute(
        "SELECT 1 FROM chat_attachments original JOIN chat_trip_archives a ON a.attachment_id=original.id "
        "WHERE original.user_id=? AND original.sha256=? AND original.original_name=? AND a.project_id=? "
        "AND NOT EXISTS(SELECT 1 FROM trip_documents d WHERE d.id=a.document_id) LIMIT 1",
        (att["user_id"], att["sha256"], att["original_name"], pid),
    ).fetchone():
        return None
    candidate = {
        "attachment_id": att["id"], "project_id": pid,
        "project_name": {"zh": project["name_zh"], "en": project["name_en"]},
        "original_name": att["original_name"], "doc_kind": doc_kind, "item_ids": list(item_ids),
        "archive_version": _archive_version(db, project, item_ids),
    }
    if doc:
        candidate["archived_doc"] = {**dict(doc), "file_url": f"/api/trips/{pid}/documents/{doc['id']}/file"}
    return candidate


def _offer_chat_attachment_archive(db, uid, body, turn, attached, user_message_id, gear):
    selected = (body.project_id or turn.page.get("project_id")) if turn.domain == "trip" else None
    source = trip_hub.visible_chat_archive_source(db, uid, body.mode, user_message_id, turn.text, attached, turn.lead)
    destination_text = turn.text
    if source and source["original_name"]:
        destination_text = re.sub(re.escape(source["original_name"]), " ", destination_text, flags=re.I)
    target = chat_vouchers.destination(db, uid, destination_text, selected, (), ())
    if target is None:
        return "请选择或指定一个要归档到的行程。", "Select or name one trip for this attachment.", []
    if _role(db, target, uid) not in ROLES_WRITE:
        return "需要行程编辑权限才能归档附件。", "Trip editing access is required to archive an attachment.", []
    if gear == "shadow":
        return "当前处于观察模式。切换协作模式后可确认归档。", "Switch out of Shadow mode to confirm archiving.", []
    if source is None:
        return ("请附上要归档的单个文件，或指定聊天中的可见文件名。",
                "Attach one file to archive or specify its visible filename in this chat.", [])
    project = _need_trip(db, target, uid, write=True)
    candidate = _chat_archive_candidate(db, project, source, trip_hub.infer_doc_kind(source["original_name"]))
    if candidate is None:
        return "这份附件的归档已被移除。", "The archived copy of this attachment was removed.", []
    candidate["requested"] = True
    if candidate.get("archived_doc"):
        return "这份附件已归档到该行程。", "This attachment is already in the trip vault.", [candidate]
    return "请确认是否存入行程存根及可见性。", "Confirm whether to save this attachment to the trip and who can see it.", [candidate]


def _trip_archive_candidates(db, pid, blobs, item_ids, *, total_attachments, recognized, image_flights=None):
    """Suggest files and their attributed links without writing to the vault."""
    blobs = [blob for blob in blobs if blob[0]["id"] in recognized]
    if not blobs:
        return []
    sources = {att["id"]: [] for att, _, _ in blobs}
    project = db.execute("SELECT * FROM projects WHERE id=?", (pid,)).fetchone()
    claims = {}
    passenger_labels = {}
    roster = _trip_traveler_roster(db, pid, project)
    for att, _, pdf_text in blobs:
        source_id = att["id"]
        labels = re.findall(r"(?:乘客姓名|旅客姓名|乘客|旅客|passenger(?: +name)?|travell?er(?: +name)?)"
                            r"[ \t]*[:：][ \t]*([^\n]{1,80})", pdf_text, re.I)
        if labels:
            passenger_labels[source_id] = agent_documents.passenger_keys(labels, roster)
        flights = [*(image_flights or {}).get(source_id, []), *agent_documents.text_flights(pdf_text, project)]
        for flight in flights:
            key = (flight["badge"], flight["date"], flight["start_time"])
            claims.setdefault(key, {}).setdefault(source_id, []).append(flight)
    if item_ids:
        marks = ",".join("?" for _ in item_ids)
        items = db.execute(
            "SELECT t.*, date(p.start_date,printf('%+d days',t.day_index-1)) AS departure "
            "FROM trip_items t JOIN projects p ON p.id=t.project_id WHERE t.project_id=? AND t.id IN (" + marks + ")",
            (pid, *item_ids),
        ).fetchall()
        tracks = {tuple(sorted(travel.parse_travelers_json(row["travelers_json"]))) for row in items}
        keys = {}
        for row in items:
            key = (row["code_badge"].upper().replace(" ", ""), row["departure"], row["start_time"])
            keys.setdefault(key, []).append(row)
        def matches_passenger(source_id, row):
            track = set(travel.parse_travelers_json(row["travelers_json"]))
            if source_id in passenger_labels:
                roster_keys = {person["username"] for person in roster}
                return (track or roster_keys) == passenger_labels[source_id]
            return len(tracks) == 1

        if total_attachments == 1 and len(tracks) == 1 and not claims:
            attachment, _, pdf_text = blobs[0]
            source_id = attachment["id"]
            source_kind = recognized[source_id]
            compatible = {"flight": "transit", "train": "transit", "hotel": "stay", "ticket": "activity"}
            for row in items:
                if compatible.get(source_kind) != row["kind"] or not matches_passenger(source_id, row):
                    continue
                badge = row["code_badge"].replace(" ", "").upper()
                badge_pattern = r"(?<![A-Z0-9])" + r"[ \t]*".join(re.escape(ch) for ch in badge) + r"(?![A-Z0-9])"
                if (badge and re.search(badge_pattern, pdf_text, re.I)) or (
                    row["kind"] == "stay" and source_kind == "hotel"
                ):
                    sources[source_id].append(row["id"])
        else:
            for key, rows in keys.items():
                origins = claims.get(key, {})
                for source_id, flights in origins.items():
                    matching = [row for row in rows if row["kind"] == "transit" and matches_passenger(source_id, row)
                                and any(agent_documents.compatible_flight_route(row, flight) for flight in flights)]
                    if len(matching) == 1 and (len(origins) == 1 or source_id in passenger_labels):
                        sources[source_id].append(matching[0]["id"])
    # Offer links to legs already on the itinerary even when the chat was only a question.
    # Without a named passenger in the original, the uploader is the only evidenced track.
    for att, _, _ in blobs:
        source_id = att["id"]
        uploader = db.execute("SELECT username FROM users WHERE id=?", (att["user_id"],)).fetchone()
        travelers = passenger_labels.get(source_id, {uploader["username"]} if uploader else set())
        evidence = [
            flight for origins in claims.values()
            if len(origins) == 1 or source_id in passenger_labels
            for flight in origins.get(source_id, ())
        ]
        if len(travelers) != 1:  # A group document doesn't identify each person's legs.
            continue
        for traveler in travelers:
            sources[source_id].extend(agent_documents.match_existing_flights(db, project, evidence, traveler))
    proposals = []
    for att, _, _ in blobs:
        linked_ids = list(dict.fromkeys(sources[att["id"]]))
        candidate = _chat_archive_candidate(db, project, att, recognized[att["id"]], linked_ids)
        if candidate is None:
            continue
        if linked_ids and (doc := candidate.get("archived_doc")):
            voucher_links.append_items(db, pid, doc["id"], linked_ids)
        proposals.append(candidate)
    return proposals

def _chat_digest(body: ChatSend) -> str:
    # Store only a digest, never a second copy of the prompt or attachment names.
    fields = body.model_dump(mode="json", exclude={"request_id", "temporary"})
    if not body.voice_turn:
        fields.pop("voice_turn", None)
    if not body.single_agent:
        fields.pop("single_agent", None)
    if "reply_to_id" not in body.model_fields_set:
        fields.pop("reply_to_id", None)
    if body.expense_ref is None:  # Keep receipts created by earlier clients replayable.
        fields.pop("expense_ref", None)
    if body.page_context is not None and body.page_context.milestone_id is None:
        fields["page_context"].pop("milestone_id", None)
    encoded = json.dumps(fields, sort_keys=True)
    return hashlib.sha256(encoded.encode()).hexdigest()


def _chat_receipt(db, uid: int, body: ChatSend) -> tuple[dict, int] | None:
    if not body.request_id:
        return None
    receipt = db.execute("SELECT * FROM chat_requests WHERE user_id=? AND request_id=?",
                         (uid, body.request_id)).fetchone()
    if not receipt:
        return None
    if receipt["message_id"] is None:
        raise HTTPException(409, "chat request cancelled")
    if receipt["digest"] != _chat_digest(body):
        raise HTTPException(409, "chat request id already used")
    rows = db.execute("SELECT * FROM agent_messages WHERE user_id=? AND id<=? ORDER BY id DESC LIMIT 60",
                      (uid, receipt["last_id"])).fetchall()
    if not rows or rows[0]["id"] != receipt["last_id"]:
        raise HTTPException(409, "chat already committed, reply no longer available")
    for row in rows:
        if row["id"] >= receipt["message_id"]:
            _check_chat_access(db, uid, row)
    rows = [row for row in rows if followups.readable_chat(db, uid, row)]
    messages = [_message_row(row, db) for row in reversed(rows)]
    last = messages[-1]
    return ({"messages": messages, "action_results": last["action_results"], "engine": last["meta"]["engine"],
             "replayed": True}, receipt["message_id"])



class FollowupDecision(Body):
    choice: str = Field(min_length=1, max_length=64)
    version: int = Field(gt=0)
    note: str | None = Field(None, max_length=240)
    check_at: int | None = None
    timezone: str | None = Field(None, max_length=80)


class ExpenseDraftEdit(Body):
    version: int = Field(gt=0, strict=True)
    amount: float | None = Field(None, strict=True, gt=0, lt=100_000_000)
    currency: str | None = Field(None, min_length=3, max_length=3)
    headcount: int | None = Field(None, strict=True, ge=2, le=30)
    participant_names: list[str] | None = Field(None, max_length=29)
    remind_at: str | None = Field(None, max_length=16)


@app.get("/api/followups/{fid}/expense")
def read_expense_draft(fid: int, ctx=Depends(auth)):
    """Verify an interrupted write without retrying it or using a cached workspace snapshot."""
    with get_db() as db:
        row = next((item for item in followups.list_items(db, ctx["user"]["id"])
                    if item["id"] == fid and item.get("expense")), None)
        if row is None:
            raise HTTPException(404, "Expense draft unavailable.")
        return row


@app.post("/api/followups/{fid}/expense")
def edit_expense_draft(fid: int, body: ExpenseDraftEdit, ctx=Depends(auth)):
    user = ctx["user"]
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        expense_intent.edit_receipt(db, user, fid, body.version, body.model_dump(exclude_none=True, exclude={"version"}))
        updated = next((item for item in followups.list_items(db, user["id"]) if item["id"] == fid), None)
        if not updated or updated["version"] != body.version + 1:
            raise HTTPException(409, "Review the current expense.")
    bump()
    return updated


def _expense_writer(user):
    def insert(db, book, fields):
        return _insert_ledger_entry(
            db,
            book,
            LedgerEntryCreate(**fields),
            creator_uid=user["id"],
            creator_label=user["display_name"],
            default_payer_key=user["username"],
            today_str=_today(user),
        )

    return insert


@app.post("/api/followups/{fid}")
def followup_decision(fid: int, body: FollowupDecision, ctx=Depends(auth)):
    user = ctx["user"]
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        if body.timezone is not None and body.timezone != db.execute(
                "SELECT home_timezone FROM users WHERE id=?", (user["id"],)).fetchone()[0]:
            raise HTTPException(409, "Your time zone changed. Review the new time.")
        followups.decide(db, user, fid, body, _expense_writer(user))
        updated = next((i for i in followups.list_items(db, user["id"]) if i["id"] == fid), None)
    bump()
    return updated


def _check_chat_access(db, uid: int, row):
    if not followups.readable_chat(db, uid, row):
        raise HTTPException(403, "This conversation is no longer available.")


@app.get("/api/chat/messages/{message_id}")
def get_chat_message(message_id: int, ctx=Depends(auth)):
    uid = ctx["user"]["id"]
    with get_db() as db:
        row = db.execute("SELECT * FROM agent_messages WHERE id=? AND user_id=?", (message_id, uid)).fetchone()
        if not row:
            raise HTTPException(404, "Message not found.")
        _check_chat_access(db, uid, row)
        return _message_row(row, db)


class ChatMeetingReq(Body):
    slot_index: int = Field(ge=0, le=2, strict=True)
    title: str = Field(min_length=1, max_length=120)


@app.post("/api/chat/messages/{message_id}/meeting-proposal", status_code=201)
def send_chat_meeting(message_id: int, body: ChatMeetingReq, ctx=Depends(auth)):
    """The original answer owns the recipient, exact times and a single send receipt."""
    uid = ctx["user"]["id"]
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute(
            "SELECT * FROM agent_messages WHERE id=? AND user_id=? AND sender_kind='agent'", (message_id, uid)
        ).fetchone()
        if not row:
            raise HTTPException(404, "Message not found.")
        _check_chat_access(db, uid, row)
        meta = json.loads(row["meta_json"] or "{}")
        offer = meta.get("meeting_offer")
        if not offer or body.slot_index >= len(offer["slots"]):
            raise HTTPException(404, "Meeting option not found.")
        receipt = body.model_dump()
        if offer.get("sent"):
            if offer["sent"] != receipt:
                raise HTTPException(409, "already_sent")
            return receipt

        user = db.execute("SELECT * FROM users WHERE id=? AND is_active=1", (uid,)).fetchone()
        host = db.execute("SELECT * FROM users WHERE username=? AND is_active=1", (offer["username"],)).fetchone()
        grant = host and db.execute(
            "SELECT * FROM user_delegation_grants WHERE host_user_id=? AND grantee_user_id=? "
            "AND allow_view_schedule=1 AND allow_propose=1", (host["id"], uid)
        ).fetchone()
        if not user or not grant or host["display_name"] != offer["display_name"]:
            raise HTTPException(409, "delegation_changed")
        _check_delegation_version(grant, offer["grant_version"])
        home, peer = user["home_timezone"], host["home_timezone"]
        if (home != offer["home_zone"] or peer != offer["peer_zone"]
                or google_link.busy_revision(db, uid) != offer["calendar_revision"]):
            raise HTTPException(409, "calendar_changed")

        # Search only within the chosen interval. Never substitute the next available slot.
        slot = offer["slots"][body.slot_index]
        day, start, end = slot["date"], slot["start"], slot["end"]
        fresh = life_calendar.candidates(
            db, user, host, grant, date.fromisoformat(day), home, start, end,
            schedule.minutes(end) - schedule.minutes(start), datetime.now(UTC),
        )
        if not fresh or life_calendar.proposal_slot(fresh[0], home, peer) != slot:
            raise HTTPException(409, "slot_changed")
        proposal = DelegationProposalReq(kind="schedule", title=body.title, require_free=True,
                                         proposer_tz=home, date=day, start=start, end=end)
        _submit_delegation(db, host, grant, user["display_name"], proposal, f"member:{uid}", message_id=message_id)
        offer["sent"] = receipt
        db.execute("UPDATE agent_messages SET meta_json=? WHERE id=? AND user_id=?",
                   (json.dumps(meta, ensure_ascii=False), message_id, uid))
    bump()
    return receipt


def _check_request_id(request_id: str):
    if not re.fullmatch(r"[0-9a-f]{32}", request_id):
        raise HTTPException(422, "invalid request id")


@app.get("/api/chat/jobs")
def get_chat_jobs(response: Response, ctx=Depends(auth)):
    response.headers["Cache-Control"] = "no-store"
    with get_db() as db:
        return chat_jobs.listing(db, ctx["user"]["id"])


@app.post("/api/chat/jobs/{request_id}/background")
def mark_chat_background(request_id: str, ctx=Depends(auth)):
    _check_request_id(request_id)
    return chat_jobs.background(ctx["user"]["id"], request_id)


@app.post("/api/chat/jobs/{request_id}/ack")
def acknowledge_chat_job(request_id: str, ctx=Depends(auth)):
    _check_request_id(request_id)
    with get_db() as db:
        return chat_jobs.acknowledge(db, ctx["user"]["id"], request_id)


@app.get("/api/chat/requests/{request_id}")
def get_chat_request(request_id: str, ctx=Depends(auth)):
    _check_request_id(request_id)
    uid = ctx["user"]["id"]
    with get_db() as db:
        receipt = db.execute(
            "SELECT * FROM chat_requests WHERE user_id=? AND request_id=?", (uid, request_id)
        ).fetchone()
        if not receipt:
            return {"status": "missing"}
        if receipt["message_id"] is None:
            return {"status": "cancelled"}
        rows = db.execute(
            "SELECT * FROM agent_messages WHERE user_id=? AND id BETWEEN ? AND ? ORDER BY id",
            (uid, receipt["message_id"], receipt["last_id"]),
        ).fetchall()
        for row in rows:
            _check_chat_access(db, uid, row)
        if not rows or rows[0]["id"] != receipt["message_id"] or rows[-1]["id"] != receipt["last_id"]:
            raise HTTPException(410, "The original conversation is no longer available.")
        messages = [_message_row(r, db) for r in rows]
        return {
            "status": "done",
            "messages": messages,
            "action_results": messages[-1]["action_results"],
            "engine": messages[-1]["meta"].get("engine"),
        }


def _temporary_chat(body, user):
    """Local read-only turn. No project, message history, memory, file or model access."""
    if body.attachment_ids or not body.message.strip():
        raise HTTPException(422, "Temporary conversations accept text only")
    text = body.message
    seat = agent_brain.AGENT_ALIASES.get(body.target, body.target) if body.mode == "direct" else "navi"
    engine = {"mode": "local", "reason": "temporary", "label": {"zh": "临时对话", "en": "Temporary chat"}}
    zh = "临时对话只处理本次文字，可换算时区或整理清单。没有读取你的资料，也没有保存或执行此请求。"
    en = "This private turn can convert times or outline a list. No personal data was accessed and nothing was saved or executed."
    if peer := agent_brain.chat_peer_time(text):
        zone, clock = peer
        day = agent_brain.requested_day(text, date.fromisoformat(_today(user)))
        local, delta = timezones.convert_hhmm(clock, zone, user["home_timezone"], day)
        zh = en = f"{day} {clock} {zone} → {day + timedelta(days=delta)} {local} {user['home_timezone']}"
    elif re.search(r"清单|整理|分条|list|organize", text, re.I):
        parts = [
            x.strip()
            for x in re.split(
                "[，、。；,;\n]", re.sub("^.*?(?:清单|整理|分条|list|organize)[：: ]*", "", text, flags=re.I)
            )
            if x.strip()
        ]
        if parts:
            zh = en = "\n".join(f"{i}. {x}" for i, x in enumerate(parts, 1))
    base = -time.time_ns() // 1000
    messages = []
    for i in (0, 1):
        messages.append(
            {
                "id": base + i,
                "sender": "agent" if i else "user",
                "speaker": seat,
                "mode": body.mode,
                "speaker_name": {
                    "zh": AGENT_NAMES[seat] if i else "你",
                    "en": AGENT_NAMES[seat] if i else "You",
                },
                "content": {"zh": zh, "en": en} if i else {"zh": text, "en": text},
                "action": None,
                "action_state": "",
                "action_results": [],
                "attachments": [],
                "meta": {
                    "engine": engine,
                    "reply_kind": "chat",
                    "citations": [],
                    "bullets": [],
                    **({"direct_target": seat} if body.mode == "direct" else {}),
                },
            }
        )
    return {"messages": messages, "engine": engine, "action_results": []}


@app.post("/api/chat/requests/{request_id}/cancel")
def cancel_chat_request(request_id: str, ctx=Depends(auth)):
    _check_request_id(request_id)
    uid = ctx["user"]["id"]
    with get_db() as db:
        # Serializes with the final write transaction, including a stop arriving before the POST.
        db.execute("INSERT INTO chat_requests(user_id,request_id) VALUES(?,?) ON CONFLICT DO NOTHING",
                   (uid, request_id))
        row = db.execute("SELECT message_id FROM chat_requests WHERE user_id=? AND request_id=?",
                         (uid, request_id)).fetchone()
        if row["message_id"] is None:
            chat_jobs.finish(db, uid, request_id, "cancelled")
        return {"status": "committed" if row["message_id"] is not None else "cancelled"}


def _last_created_task(db, uid, body, turn):
    """Resolve 'this task' from exactly one applied creation, never a fuzzy title or an older thread."""
    if "reply_to_id" in body.model_fields_set and body.reply_to_id is None:
        return None
    row = db.execute(
        "SELECT * FROM agent_messages WHERE user_id=? AND (? IS NULL OR id=?) ORDER BY id DESC LIMIT 1",
        (uid, body.reply_to_id, body.reply_to_id),
    ).fetchone()
    if (not row or row["sender_kind"] != "agent" or row["mode"] != body.mode
            or row["project_id"] != turn.project_id or row["action_state"] == "undone"
            or not followups.readable_chat(db, uid, row)):
        return None
    meta = json.loads(row["meta_json"])
    if (meta.get("private_query") or meta.get("ledger_id") != turn.page.get("ledger_id")
            or meta.get("direct_target") != (turn.lead if body.mode == "direct" else None)):
        return None
    plan = json.loads(row["action_json"] or "{}")
    results = plan.get("results", [])
    if plan.get("kind") != "structured_plan" or len(results) != 1:
        return None
    result = results[0]
    if result.get("type") == "create_task" and result.get("status") == "applied":
        return result.get("id")
    return None


def _voice_chat_authorizer(operation, table, column, database, trigger):
    """A voice turn may save its transcript, review card, usage and request receipt only.

    Keep this restriction on the turn's own short-lived connection. A later explicit
    confirmation uses the ordinary action endpoint and checks the current permissions.
    """
    if operation == sqlite3.SQLITE_INSERT:
        if table not in {"agent_messages", "llm_ledger", "chat_requests", "autopilot_runs"}:
            return sqlite3.SQLITE_DENY
    elif operation in (sqlite3.SQLITE_UPDATE, sqlite3.SQLITE_DELETE) and table != "chat_jobs":
        return sqlite3.SQLITE_DENY
    return sqlite3.SQLITE_OK


def _finish_chat(body: ChatSend, user: dict, turn: _ChatTurn, *, on_delta=None, on_stage=None, worker_id=None) -> tuple[dict, int]:
    uid, lang = user["id"], user["locale"]
    pid, lead, text = turn.project_id, turn.lead, turn.text
    history_mode = trip_hub.own_history_request(text) if not turn.attachments else None
    archive_requested = history_mode != "save" and chat_vouchers.explicit_archive_requested(
        text, has_attachments=bool(turn.attachments),
    )
    explicit = agent_brain.explicit_chat_action(text, lead)
    held = not turn.attachments and agent_brain.held_change(text)
    if explicit and (held or (explicit["type"] != "save_memory" and personal_requests.read_only(text))):
        explicit = None
    batch = (agent_brain.explicit_task_batch(text, lead)
             if explicit and not turn.attachments and body.mode != "roundtable" else [])
    chain = (task_chain.parse(text, _today(user))
             if not (batch or turn.attachments or held or body.mode == "roundtable") else None)
    if chain is not None:
        explicit = None
    if len(batch) > agent_brain.MAX_PLAN_ACTIONS:
        raise HTTPException(422, f"一次最多处理 {agent_brain.MAX_PLAN_ACTIONS} 项操作，请分批发送。"
                            if lang == "zh" else f"Send at most {agent_brain.MAX_PLAN_ACTIONS} actions at once.")
    stop_sharing = (not turn.attachments and not explicit and not chain and not batch
                    and shared_skills.cancelled_request(text))
    previous_skill = (not turn.attachments and body.mode != "roundtable" and not explicit and not stop_sharing
                      and shared_skills.previous_skill_request(text))
    entry_request = (not (turn.attachments or history_mode or archive_requested or explicit or previous_skill or chain)
                     and body.mode != "roundtable" and entry_helper.requested(text))
    plain = not (turn.attachments or history_mode or archive_requested or explicit or previous_skill or stop_sharing
                 or entry_request or chain is not None)
    read_only = plain and (held or personal_requests.read_only(text))
    focus = (agent_brain.selected_task_focus(text, turn.page, _today(user))
             if plain and not read_only and body.mode != "roundtable" else None)
    reminder = (personal_requests.reminder(text, user["home_timezone"])
                if plain and not read_only and body.mode != "roundtable" else None)
    reported = trip_progress.arrival_report(text) if plain else None
    expense_request = bool(re.search(r"记一笔|记账|车费|费用|日元|泰铢|待记|[0-9]\s*元|¥|\b(?:expense|paid|jpy|cny|thb)\b", text, re.I))
    mixed_arrival = reported is not None and (expense_request or reminder is not None)
    progress_requested = (not mixed_arrival and not history_mode and not archive_requested and not turn.attachments and not explicit
                          and trip_progress.requested(text, body.cabin)
                          and (agent_brain.is_read_only_question(text) or not agent_brain.has_write_verb(text)))
    if explicit and turn.attachments:
        explicit = llm.vision_safe_actions([explicit])[0]
    intent = agent_brain.classify_local_intent(text, body.cabin, body.mode)
    nav_intent = agent_brain.detect_navigation_intent(text) if intent == "navigate" and not progress_requested else None
    image_urls = []
    image_ids = []
    attachment_blobs: list[tuple[dict, bytes, str]] = []
    pdf_context_blocks: list[str] = []
    for row in turn.attachments:
        try:
            raw = agent_brain.read_chat_attachment(row)
        except OSError as exc:
            raise HTTPException(404, "attachment not found") from exc
        if archive_requested:
            continue
        if row["mime_type"] == "application/pdf":
            pdf_txt = trip_hub.extract_pdf_text(raw)
            attachment_blobs.append((dict(row), raw, pdf_txt))
            if pdf_txt:
                pdf_context_blocks.append(f"[PDF Document: {row['original_name'] or 'document.pdf'}]\n{pdf_txt}")
            for scan_page in trip_hub.extract_pdf_jpegs(raw):
                image_urls.append(scan_page)
                image_ids.append(row["id"])
        else:
            attachment_blobs.append((dict(row), raw, ""))
            image_urls.append(f"data:{row['mime_type']};base64,{base64.b64encode(raw).decode('ascii')}")
            image_ids.append(row["id"])

    llm_prompt_text = (
        f"{text}\n\n" + "\n\n".join(pdf_context_blocks)
        if pdf_context_blocks
        else text
    ).strip()

    with get_db() as db:
        if body.voice_turn:
            db.set_authorizer(_voice_chat_authorizer)
        agent = db.execute("SELECT * FROM personal_agents WHERE user_id=? AND slug=?", (uid, lead)).fetchone()
        llm.reset_call_diagnostic()
        spec = routing_usage = schedule_reference = None
        # Literal memory saves stay private. No history, attachments or booking data go to
        # the intent classifier. Authorization and actual mutations happen after revalidation.
        if (body.single_agent and not turn.attachments and not archive_requested and not history_mode
                and not (explicit and explicit["type"] == "save_memory")):
            schedule_reference, missed = task_chain.reference_key(db, uid, body, turn)
            spec, routing_usage = delegation.resolve(db, user, body, turn, agent, on_stage, missed)
            llm.reserve_turn_usage(uid, routing_usage)
        if spec and spec["kind"] == "google_day":
            spec = assistant_queries.google_day_request(text, user, spec) or {"kind": "clarify"}
        elif spec is None and routing_usage is None and plain and not (focus or reminder or reported) and body.mode != "roundtable":
            spec = assistant_queries.google_day_request(text, user)
        domain_kind = spec["kind"] if spec else None
        review_schedule = domain_kind == "schedule" and spec.pop("_review_required", False)
        # The intent pass chooses the private itinerary planner over a public
        # status lookup. It cannot supply item IDs, times or authorization.
        itinerary_edit = domain_kind == "itinerary_edit"
        review_flight = spec.get("_review_flight") if itinerary_edit else None
        if review_flight:
            # A scoped veto only permits planning a single, separately confirmed change.
            read_only = False
        if itinerary_edit:
            intent = "proposal"
        if domain_kind:
            if on_stage and domain_kind not in ("clarify", "refund_check"):
                on_stage("checking_records")
            explicit = focus = nav_intent = reminder = reported = None
            batch = []
            plain = mixed_arrival = stop_sharing = progress_requested = False
            previous_skill = domain_kind == "share"
            entry_request = domain_kind == "entry"
            if domain_kind == "task_only":
                # Only the independently verified task can pass a no-scheduling constraint.
                read_only = held
                explicit = {"type": "create_task", "title": spec["title"], "priority": "p3", "due_date": ""}
            chain = (task_chain.from_intent(spec, _today(user))
                     if domain_kind in ("schedule", "schedule_edit", "schedule_retry") else None)
            if chain and "correction" in chain:
                chain["reference"] = schedule_reference
        # Gateway and domain tools can both wait on external services. SQLite writes begin after they return.
        history_trip = pid if turn.domain == "trip" and (body.project_id or turn.page.get("project_id")) == pid else None
        address_turn = None
        document_turn = None
        flight_reply = flight_ref = None
        flight_lookup = turn.flight is not None and plain and not mixed_arrival and not reminder
        local_plan = None
        if domain_kind == "followup_edit" or (plain and not flight_lookup and not focus and body.mode != "roundtable"):
            local_plan = followups.chat_context(
                db, user, body, turn, read_only, reported, expense_request, reminder,
                check_intent=spec if domain_kind == "followup_edit" else None,
            )
            if domain_kind == "followup_edit" and not local_plan:
                domain_kind = "clarify"
                spec = {"kind": "clarify"}
        reference_flights = plain and not flight_lookup and not body.web_search and agent_brain.chat_tool(text)=="flights"
        if local_plan and local_plan.get("suppress_reminder"):
            reminder = None
        local_request = ((domain_kind and not itinerary_edit) or (body.single_agent and explicit and not turn.attachments)
                         or entry_request or batch or focus or chain is not None or previous_skill or stop_sharing
                         or local_plan or reference_flights or history_mode
                         or archive_requested or progress_requested or read_only or reminder)
        if not (flight_lookup or itinerary_edit or local_request or turn.attachments or turn.history_context) and turn.domain == "trip" and pid is not None:
            address_text = agent_brain.address_followup(db, uid, pid, body.mode, text)
            address_turn = agent_brain.explicit_trip_address(db, uid, pid, address_text, turn.page, lang)
            if address_turn is None:
                document_turn = agent_documents.prepare_document_turn(db, user, pid, turn.page, text, lang, on_stage=on_stage)
        if entry_request:
            pid, table_zh, table_en, sources, live = entry_helper.prepare(db, user, body, turn, agent, on_stage, intent=spec)
        elif domain_kind == "work_help":
            page = _work_page_context(db, uid, turn.page, lang) if turn.domain == "work" else {}
            live = llm.work_help(db, uid, agent, text, lang, page, on_stage)
        elif flight_lookup:
            flight_reply, live, flight_ref = _chat_flight_status(db, user, body, turn, agent, on_stage)
        elif local_request or address_turn is not None or document_turn is not None:
            live = None
        elif body.mode == "roundtable":
            rt_kwargs: dict = {"page_context": turn.page} if turn.page else {}
            if body.web_search is not None:
                rt_kwargs["web_search"] = body.web_search
            if on_stage is not None:
                rt_kwargs["on_stage"] = on_stage
            live = llm.try_live_roundtable(
                db, uid, turn.seats, llm_prompt_text, lang, pid, turn.history, image_urls, body.cabin,
                **rt_kwargs,
            )
        else:
            plan_kwargs: dict = {"page_context": turn.page} if turn.page else {}
            if (body.cabin == "work" and turn.domain == "work" and turn.page
                    and not turn.history_context and not turn.attachments):
                plan_kwargs["page_context"] = _work_page_context(db, uid, turn.page, lang)
            if body.single_agent:
                _check_chat_image_sources(db, uid, turn)
            if body.voice_turn:
                plan_kwargs["voice_turn"] = True
            if turn.history_context:
                plan_kwargs["history_context"] = turn.history_context
            if itinerary_edit or turn.declined_flight:
                plan_kwargs["web_search"] = False
            elif body.web_search is not None:
                plan_kwargs["web_search"] = body.web_search
            if on_delta is not None and not agent_brain.address_change_requested(text):
                plan_kwargs["on_delta"] = on_delta
            if on_stage is not None:
                plan_kwargs["on_stage"] = on_stage
            live = llm.try_live_plan(
                db, uid, agent, llm_prompt_text, lang, pid, turn.history, image_urls, body.mode, body.cabin,
                **plan_kwargs,
            )
        engine = llm.last_call_diagnostic()
        replies, candidates = _gateway_replies(live, body, turn, intent) if not flight_reply else ([], [])
        if domain_kind == "work_help" and not replies:
            replies = [_ChatReply(lead, "这次没能核对工作舱的操作说明，请稍后重试。",
                                  "I couldn't check the Work controls. Please try again.", "grounded_qa")]
        if turn.history_context and not replies and not local_request:
            # A failed private follow-up is not a request for a workspace digest.
            if turn.history_context == "image" and any(t.get("images") for t in turn.history["recent_turns"]):
                replies = [_ChatReply(lead, "之前的图片收到了。这次没能核对完，请稍后重试。",
                                      "I received the earlier image but couldn't finish checking it. Please try again.",
                                      "grounded_qa")]
            else:
                replies = [_ChatReply(lead, "这次没能接着上文回答，请稍后重试。",
                                      "I couldn't complete that follow-up. Please try again.", "grounded_qa")]
        evidence = live.get("evidence", []) if live else []
        if domain_kind in ("expense", "expense_edit", "expense_cancel", "refund_check", "refund_reminder", "clarify"):
            zh, en = (delegation.NO_SOURCE if domain_kind == "refund_check" else delegation.clarification(spec))
            replies = [_ChatReply(lead, zh, en, "grounded_qa")]
        # A classifier may miss the user's exclusion. Cross-check the proposed target
        # with the original flight in the selected trip independently of its output.
        requested_flights = ({review_flight} if review_flight else agent_brain.flight_numbers(text)) if itinerary_edit else set()
        if requested_flights and candidates:
            matches = [r["id"] for r in db.execute(
                "SELECT t.id,t.code_badge FROM trip_items t JOIN project_members m ON m.project_id=t.project_id "
                "WHERE t.project_id=? AND m.user_id=? AND t.kind='transit'", (pid, uid)
            ) if requested_flights & agent_brain.flight_numbers(r["code_badge"] or "")]
            if (review_flight or matches) and (
                len(matches) != 1 or len(candidates) != 1 or not isinstance(candidates[0], dict)
                or str(candidates[0].get("item_id")) != str(matches[0])
            ):
                candidates = []
        if itinerary_edit and (not candidates or any(
                not isinstance(a, dict) or a.get("type") != "update_trip_item" for a in candidates)):
            candidates = []
            if not replies or (live.get("plan") or {}).get("reply_kind") != "clarify":
                replies = [_ChatReply(lead, "没有修改行程。请核对原行程和新的起降时间。",
                                      "Nothing was changed. Check the original leg and new local times.", "clarify")]
        if focus and not focus["task_id"]:
            focus["task_id"] = _last_created_task(db, uid, body, turn)
        if domain_kind == "navigate":
            nav_intent = agent_brain.make_cabin_intent(spec["cabin"])
            replies = [_ChatReply(lead, nav_intent["label"]["zh"] + "。", nav_intent["label"]["en"] + ".")]
        elif domain_kind == "work_open_tasks":
            if body.cabin == "work" and turn.domain == "work" and (turn.page.get("project_id") or body.project_id):
                replies = [_grounded_reply(db, user, body, turn, lead, scope="work")]
            else:
                replies = [_ChatReply(lead, "请先在工作舱选中一个项目。", "First select a project in Work.", "clarify")]
        elif domain_kind == "schedule_check":
            explicit, candidates = None, []
            replies = [_ChatReply(lead, "", "", "grounded_qa")]
        elif domain_kind == "google_day":
            replies = [_ChatReply(lead, *assistant_queries.google_day_prompt(spec), "grounded_qa")]
        elif focus and not focus["task_id"]:
            explicit, candidates = None, []
            replies = [_ChatReply(lead, "你想排哪项任务？我还没有改动日程。",
                                  "Which task should I schedule? Nothing has changed yet.")]
        elif chain is not None:
            explicit, candidates = None, []
            replies = [_ChatReply(lead, "", "")]
        elif batch or focus:
            # One proposal for the whole request. Keep the single-command fast path separate.
            explicit, candidates = None, batch or [focus]
            replies = [_ChatReply(lead, "", "", "proposal")]
        elif entry_request:
            explicit, candidates, nav_intent = None, [], None
            replies = [_ChatReply(lead, table_zh, table_en, "grounded_qa", project_id=pid, citations=sources)]
        elif stop_sharing:
            explicit, candidates, nav_intent = None, [], None
            replies = [_ChatReply(lead, "这次不会准备或发布共享内容。已发布的内容没有改动。",
                                  "No draft or publication this turn. Existing publications are unchanged.")]
        elif previous_skill:
            replies = [_ChatReply(
                lead, "已从匹配的记忆准备共享草稿。请核对隐私和内容，确认发布后所有 Orbit 登录用户都能看到。",
                "A draft is ready from the matching memory. Review it for personal details before publishing to all signed-in Orbit users.",
            )]
        elif flight_reply:
            explicit, candidates = None, []
            if compound := _compound_chat_reply(db, user, body, turn, skip_trips=True):
                flight_reply.zh += "\n" + compound.zh
                flight_reply.en += "\n" + compound.en
                flight_reply.citations = list(dict.fromkeys((flight_reply.citations or []) + (compound.citations or [])))
            replies = [flight_reply]
            if body.mode == "roundtable":
                replies[:0] = [_grounded_reply(db, user, body, turn, "navi", scope="triage"),
                               _grounded_reply(db, user, body, turn, "tempo", scope="schedule")]
        elif local_plan:
            specialist,answer,sources=local_plan["reply"]
            explicit,candidates=None,[]
            replies=[_ChatReply(lead if body.mode=="direct" else specialist,answer["zh"],answer["en"],"grounded_qa",citations=sources)]
            if isinstance(answer, assistant_queries.MeetingAnswer) and not read_only:
                replies[-1].meeting_offer = answer.offer
            if read_only:
                replies[-1].zh+=" 未执行任何更改。"
                replies[-1].en+=" No changes made."
        elif reference_flights and not read_only:
            explicit,candidates=None,[]
            replies=[_local_chat_tool(db,user,turn) or _ChatReply("roam","请先明确出发地、目的地及日期。","Please specify both airports and the date.")]
        elif reminder or (mixed_arrival and not live and not read_only):
            # A check-in never supplies consent to charge a shared book or contact someone else.
            explicit, candidates = None, []
            zh = f"你在聊天中报备已抵达{reported}。" if reported is not None else ""
            en = f"You reported arriving at {reported} in this chat. " if reported is not None else ""
            if expense_request:
                zh += "费用尚未录入。请确认记在个人账本还是同行账本，以及由谁分摊。"
                en += "No expense recorded. Which book and who should split it? "
            replies = [_ChatReply(lead, zh, en, "grounded_qa")]
        elif read_only:
            explicit, candidates = None, []
            replies = [_compound_chat_reply(db, user, body, turn) or _grounded_reply(db, user, body, turn, lead)]
            replies[-1].zh += " 未执行任何更改。"
            replies[-1].en += " No changes made."
        elif plain and not live and personal_requests.unsupported_change(text):
            explicit, candidates = None, []
            replies = [_ChatReply(lead, "没有改动日程或任务。可以在日程中选中具体事项，再确认调整。",
                                  "No changes to your calendar or tasks. Select a specific event to adjust it.", "clarify")]
        elif archive_requested:
            explicit, candidates = None, []
            replies = [_ChatReply("roam", "", "", "grounded_qa")]
        elif history_mode:
            explicit, candidates = None, []
            replies = [_ChatReply("roam", "请先在出行舱选中要找回凭证的行程。", "Select the trip in Trips to recover your originals.", "grounded_qa")]
        elif progress_requested:
            selected_trip = (body.project_id or turn.page.get("project_id")) if turn.domain == "trip" else None
            progress = trip_progress.snapshot(db, user, selected_trip, text=text, mode=body.mode, seat=lead, include_report=True)
            pid = progress["trip_id"]
            zh, en, citations = trip_progress.reply(progress)
            replies = [_ChatReply(lead, zh, en, "grounded_qa", project_id=pid, citations=citations[lang])]
        elif address_turn is not None:
            explicit = None
            candidates = address_turn["actions"]
            replies = [_ChatReply("roam", address_turn["reply"], address_turn["reply"], "proposal" if candidates else "grounded_qa")]
        elif turn.domain == "trip" and agent_brain.address_change_requested(text) and document_turn is None and not any(
            c.get("type") in ("update_trip_item", "create_trip_item") and "address" in c for c in candidates
        ):
            explicit, candidates = None, []
            replies = [_ChatReply("roam", "请提供要修改的行程名称、日期和完整地址，以便核对。",
                                  "Please provide the itinerary name, date and full address so I can check the change.", "grounded_qa")]
        elif document_turn is not None:
            explicit = None
            candidates = document_turn["actions"]
            evidence = document_turn["evidence"]
            reply = document_turn["reply"]
            replies = [_ChatReply("roam", reply, reply, "proposal" if candidates else "grounded_qa")]
        elif intent == "capability" and not turn.attachments and not (turn.history_context and replies) and domain_kind != "work_help":
            replies = [_capability_reply(lead, engine, agent["autonomy_gear"] if agent else "copilot")]
        if not replies and pdf_context_blocks and agent_brain.is_read_only_question(text):
            replies = [_ChatReply(lead, "已读到 PDF 中的文字。当前本地引擎无法可靠回答这个问题。",
                                  "I could read the PDF text, but the local engine cannot reliably answer this question.", "grounded_qa")]
        if not replies and pdf_context_blocks:
            target_trip_for_pdf = (body.project_id or turn.page.get("project_id")) if turn.domain == "trip" else None
            if target_trip_for_pdf is not None:
                t_proj = db.execute("SELECT * FROM projects WHERE id=?", (target_trip_for_pdf,)).fetchone()
                t_days = 5
                if t_proj and t_proj["start_date"] and t_proj["end_date"]:
                    try:
                        t_days = max(1, (date.fromisoformat(t_proj["end_date"]) - date.fromisoformat(t_proj["start_date"])).days + 1)
                    except ValueError:
                        pass
                pdf_drafts = []
                for att, _, pdf_text in attachment_blobs:
                    if pdf_text:
                        pdf_drafts.extend(travel.parse_bookings_local(
                            pdf_text, att["original_name"], "", t_proj["timezone"] if t_proj else "Asia/Tokyo",
                            t_proj["start_date"] if t_proj else "", t_days,
                        ))
                valid_pdf_drafts = [
                    d for d in pdf_drafts
                    if d.get("engine") != "image-fallback" and (d.get("title_zh") or "").strip() and (d.get("badge") or d.get("start_time"))
                ]
                if valid_pdf_drafts:
                    candidates = [
                        {
                            "type": "create_trip_item",
                            "trip_id": int(target_trip_for_pdf),
                            "date": d.get("date", ""),
                            "travelers": [turn.page.get("traveler") or user["username"]] if d["kind"] == "transit" else [],
                            "kind": "flight" if d["kind"] == "transit" else ("hotel" if d["kind"] == "stay" else "activity"),
                            "title": d["title_zh"],
                            "badge": d.get("badge", ""),
                            "day_index": int(d.get("day_index") or 1),
                            "start_time": d.get("start_time", ""),
                            "end_time": d.get("end_time", ""),
                            "origin_tz": d.get("origin_tz", ""),
                            "dest_tz": d.get("dest_tz", ""),
                            "day_offset": int(d.get("day_offset") or 0),
                            "meta": d.get("meta_zh", ""),
                        }
                        for d in valid_pdf_drafts[:6]
                    ]
                    replies = [_ChatReply(
                        lead,
                        f"已从上传的 PDF 凭证中识别出 {len(candidates)} 项行程，请在下方确认。",
                        f"Extracted {len(candidates)} itinerary items from your PDF. Review the proposed items below.",
                        "proposal",
                    )]
        if not replies and plain and (turn.declined_flight or agent_brain.unbound_lookup(text)):
            replies = [_ChatReply(lead, "你想再查什么？请补充要核对的内容。",
                                  "What would you like me to check again?", "clarify")]
        if not replies:
            replies = [_ChatReply(lead, "", "")] if explicit else _local_chat_replies(
                db, user, body, turn, agent_brain.classify_local_intent(text, body.cabin, body.mode,
                                                                      has_attachments=bool(turn.attachments)), engine,
            )

        if not db.in_transaction:
            db.execute("BEGIN IMMEDIATE")
        if not db.execute("SELECT 1 FROM users WHERE id=? AND is_active=1", (uid,)).fetchone():
            raise HTTPException(401, "session expired")
        if previous := _chat_receipt(db, uid, body):
            return previous
        if body.request_id:
            chat_jobs.check(db, uid, body.request_id, _chat_digest(body), worker_id)
        if body.single_agent and live:
            _check_chat_image_sources(db, uid, turn)
        if domain_kind == "work_help" and turn.domain == "work" and _work_page_context(db, uid, turn.page, lang) != page:
            raise HTTPException(409, "work selection changed")
        projects = {pid, *(reply.project_id for reply in replies)}
        for project_id in projects - {None}:
            writes = bool(candidates or explicit or chain is not None or any(reply.action for reply in replies))
            _need_role(db, project_id, uid, write=writes)
        if flight_ref:
            _verify_flight_context(db, uid, turn.flight, flight_ref)
        if document_turn is not None:
            for entry in evidence:
                if not entry.get("document_id"):
                    continue
                row = db.execute("SELECT * FROM trip_documents WHERE id=? AND project_id=?",
                                 (entry["document_id"], pid)).fetchone()
                if row is None or not _doc_visible_to(row, uid):
                    raise HTTPException(409, "document access changed; refresh the trip")
            if candidates:
                available = agent_documents.available_proposals(db, uid, pid, candidates)
                if len(available) < len(candidates):
                    candidates = available
                    if available:
                        badges = ", ".join(a["badge"] for a in available)
                        zh, en = f"请确认新增航段 {badges}。", f"Confirm the new flights {badges}."
                    else:
                        zh, en = "这些航段已在行程或待确认提案中。", "These flights are on the itinerary or already await confirmation."
                    replies = [_ChatReply("roam", zh, en, "proposal" if available else "grounded_qa")]
        attached = _chat_attachments(db, uid, body.attachment_ids)
        # A specialist may answer on behalf of the direct conversation's recipient.
        # Keep the original destination even if the user turn falls out of the last 60 messages.
        if mixed_arrival:
            # Keep personal check-ins off unrelated projects. A unique destination can
            # supply local display time for a relative reminder, never an inferred deadline.
            selected = body.project_id or turn.page.get("project_id")
            matches = [r for r in db.execute(
                "SELECT p.id,p.destination_zh,p.destination_en,p.timezone FROM projects p "
                "JOIN project_members m ON p.id=m.project_id WHERE m.user_id=? AND p.domain='trip'", (uid,)
            ) if (selected == r["id"] if selected else
                  reported and any(reported.casefold() in (n or "").casefold() for n in (r["destination_zh"],r["destination_en"])))]
            pid = matches[0]["id"] if len(matches) == 1 else None
            if pid and reminder and reminder.when and re.search(r"(?:分钟|小时)后|in \d+ (?:minutes?|hours?)", text):
                zone = matches[0]["timezone"]
                if timezones.valid_tz(zone) and str(reminder.when.tzinfo) == user["home_timezone"]:
                    reminder = personal_requests.Reminder(reminder.title, reminder.when.astimezone(ZoneInfo(zone)))
        thread_meta = {"cabin": body.cabin, "scope_project": pid}
        if body.single_agent:
            thread_meta["single_agent"] = True
        if body.voice_turn:
            thread_meta["voice_turn"] = True
        if body.reply_to_id:
            thread_meta["reply_to_id"] = body.reply_to_id
        if flight_ref:
            thread_meta["flight_lookup"] = flight_ref
        if domain_kind:
            thread_meta["delegation"] = domain_kind
        elif local_plan and local_plan.get("expense") and not reported:
            thread_meta["delegation"] = "expense"
        elif local_plan and ("correct" in local_plan or "split" in local_plan
                             or ("move_reminder" in local_plan and body.expense_ref)):
            thread_meta["delegation"] = "expense_edit"
        if (entry_request or local_plan or reminder or reported is not None or flight_ref
                or domain_kind in ("expense", "expense_edit", "expense_cancel", "refund_check", "refund_reminder", "clarify", "google_day", "schedule_check")):
            thread_meta["private_query"] = True
        if body.mode == "direct":
            thread_meta["direct_target"] = lead
        if turn.page.get("ledger_id"):
            thread_meta["ledger_id"] = turn.page["ledger_id"]
        if previous_skill:
            pinned = {**thread_meta, "reply_to_id": turn.share_anchor}
            skill_source = turn.share_anchor and shared_skills.draft_source(db, uid, body.mode, pinned, text, intent=spec)
            if not skill_source:
                replies[-1] = _ChatReply(
                    lead, "没有找到唯一可用的已保存内容。请指明是哪份指南，或把想分享的文字发给我。还没有发布。",
                    "I could not identify one available saved guide. Name it or send the text to share. Nothing was published.",
                )
        user_message_id = db.execute(
            "INSERT INTO agent_messages(user_id,project_id,mode,sender_kind,speaker_slug,speaker_zh,speaker_en,"
            "content_zh,content_en,attachments_json,meta_json,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
            (uid, pid, body.mode, "user", lead, "你", "You", body.message, body.message,
             json.dumps([_attachment_row(row) for row in attached], ensure_ascii=False), json.dumps(thread_meta), int(time.time())),
        ).lastrowid
        if attached:
            db.executemany("UPDATE chat_attachments SET message_id=? WHERE id=? AND user_id=?",
                           [(user_message_id, row["id"], uid) for row in attached])

        current_agent = db.execute("SELECT autonomy_gear FROM personal_agents WHERE user_id=? AND slug=?", (uid, lead)).fetchone()
        gear = current_agent["autonomy_gear"] if current_agent else "copilot"
        if (body.voice_turn or review_schedule or itinerary_edit) and gear == "autopilot":
            gear = "copilot"
        final = replies[-1]
        if body.voice_turn:
            # Copilot normally applies an explicit one-step command immediately.
            # Route even a literal task or preference through its proposal path.
            if explicit:
                candidates, explicit = [explicit], None
            # These workflows commit directly or invalidate an existing proposal.
            # Never interpret speech as confirmation of one of them.
            if (domain_kind in {"expense", "expense_edit", "expense_cancel", "refund_reminder", "followup_edit"}
                    or reminder or (chain and "correction" in chain)
                    or (local_plan and local_plan.keys() - {"channel", "reply", "suppress_reminder"})):
                candidates, chain = [], None
                final.zh = "这项更改需要你在聊天中核对后发送。尚未执行。"
                final.en = "Review and send this change in chat. Nothing has been applied."
            local_plan = reminder = None
        if domain_kind == "schedule_check":
            final.zh, final.en, source = task_chain.check_window(db, uid, body, turn, user_message_id, schedule_reference)
            if source:
                thread_meta["schedule_check_source"] = source
        elif not body.voice_turn and domain_kind in ("expense", "expense_edit", "expense_cancel"):
            final.zh, final.en = expense_intent.execute(db, user, body, turn, spec, user_message_id, gear)
        elif not body.voice_turn and domain_kind == "refund_reminder":
            try:
                final.zh, final.en = delegation.manual_check(db, user, body, turn, spec, user_message_id, gear)
            except ValueError as exc:
                raise HTTPException(409, delegation.NO_CHANGE[lang == "en"]) from exc
        if local_plan:
            followups.commit(db,user,body,turn,local_plan,user_message_id,gear,final,_expense_writer(user))
        if reminder:
            reminder_zh, reminder_en = personal_requests.set_reminder(
                db, user, reminder, gear, channel=followups.scope(body, turn), origin=user_message_id,
            )
            if local_plan and local_plan.get("expense"):
                expense_intent.link_reminder(db, user, followups.scope(body, turn), user_message_id)
            final.zh += reminder_zh
            final.en = (final.en.rstrip() + " " + reminder_en.lstrip()).strip()
        visual = (live or {}).get("voucher_images", {})
        visual_kinds = {att_id: visual[i] for i, att_id in enumerate(image_ids, 1) if i in visual}
        flights_by_position = (live or {}).get("voucher_flights", {})
        image_flights = {}
        for index, att_id in enumerate(image_ids, 1):
            if index in flights_by_position:
                image_flights.setdefault(att_id, []).extend(flights_by_position[index])
        recognized = chat_vouchers.recognized(attachment_blobs, text, visual_kinds, total=len(attached))
        final_intents = list(final.ui_intents or [])
        if nav_intent and not final_intents:
            final_intents.append(nav_intent)
        if live and isinstance(live.get("plan"), dict):
            plan_obj = live["plan"]
            if plan_obj.get("open_ritual") and not final_intents:
                final_intents.append(agent_brain.make_cabin_intent("triage", ritual=plan_obj["open_ritual"]))
            elif plan_obj.get("navigate_to") and not final_intents:
                final_intents.append(agent_brain.make_cabin_intent(plan_obj["navigate_to"]))
        if chain is not None:
            candidates, clarification = task_chain.prepare(db, uid, body, turn, chain, user_message_id, gear, user["home_timezone"])
            if clarification:
                final.zh, final.en = clarification
        if explicit or candidates:
            try:
                result = agent_brain.run_chat_plan(
                    db, uid, lead, gear, lang, pid, candidates, explicit, focus_chain=chain is not None,
                    from_documents=document_turn is not None,
                    implicit_work_id=(turn.project_id if turn.domain == "work"
                                      and not (body.project_id or turn.page.get("project_id")) else None),
                    selected_trip_id=(body.project_id or turn.page.get("project_id")) if turn.domain == "trip" else None,
                    selected_ledger_id=turn.page.get("ledger_id"),
                    existing_trip_leg=lambda a: _existing_voucher_leg(db, uid, a.get("trip_id"), a, attached),
                )
                if body.single_agent and focus and gear == "copilot":
                    task_chain.bind_selection(result, pid)
                task_chain.verify(db, uid, pid, result)
            except ValueError as exc:
                raise HTTPException(409, delegation.NO_CHANGE[lang == "en"]) from exc
            result["user_message_id"] = user_message_id
            if attached:
                result["voucher_attachments"] = recognized
                if image_flights:
                    result["voucher_flights"] = image_flights
            final.action = result
            final.kind = "proposal"
            if final.findings and not explicit and gear != "shadow":
                result["findings"] = final.findings
            final.zh, final.en = _structured_chat_reply(result["results"], explicit, result.get("findings", ""))
            if focus and result["results"][0]["status"] == "skipped":
                final.zh = "没有新增专注时段。请核对任务是否已完成、当天是否已安排，或换一天再试。"
                final.en = "No focus time added. Check if the task is done or already scheduled, or try a different day."
                if schedule.unchecked_window(db, uid, focus["date"], "09:00", "20:30", user["home_timezone"]):
                    final.zh = f"没有新增专注时段。请先核对 {focus['date']} 的 Google 日历忙闲。"
                    final.en = f"No focus time added. Check Google Calendar availability for {focus['date']} first."
            final_intents.extend(agent_brain.intents_for_results(result["results"]))

        archive_candidates: list[dict] = []
        if archive_requested:
            final.zh, final.en, archive_candidates = _offer_chat_attachment_archive(
                db, uid, body, turn, attached, user_message_id, gear,
            )
        elif history_mode and history_trip is not None:
            if _role(db, history_trip, uid) in ROLES_WRITE:
                final.zh, final.en, archive_candidates = trip_hub.recover_own_chat_vouchers(db, user, history_trip, history_mode)
                if archive_candidates:
                    project = _need_trip(db, history_trip, uid, write=True)
                    for offer in archive_candidates:
                        offer["archive_version"] = _archive_version(db, project, offer["item_ids"])
            else:
                final.zh = "需要行程编辑权限才能找回聊天凭证。"
                final.en = "Trip editing access is required to recover chat originals."
        if recognized and gear != "shadow":
            results = (final.action or {}).get("results", [])
            selected = (body.project_id or turn.page.get("project_id")) if turn.domain == "trip" else None
            archive_pid = chat_vouchers.destination(db, uid, text, selected, candidates, results)
            if archive_pid is not None and _role(db, archive_pid, uid) in ROLES_WRITE:
                applied_items = [r["id"] for r in results if r["type"] == "create_trip_item" and r["status"] == "applied"]
                archive_candidates = _trip_archive_candidates(
                    db, archive_pid, attachment_blobs, applied_items, total_attachments=len(attached), recognized=recognized,
                    image_flights=image_flights,
                )

        if final_intents:
            final.ui_intents = final_intents
        for idx_r, reply in enumerate(replies):
            if body.single_agent:
                reply.speaker = lead
            meta = {
                **thread_meta,
                "engine": engine, "reply_kind": reply.kind,
                "citations": reply.citations or [], "bullets": reply.bullets or [],
            }
            if reply.meeting_offer:
                meta["meeting_offer"] = reply.meeting_offer
            if reply is flight_reply and (board := ((live or {}).get("flight_status") or {}).get("board")):
                meta["flight_board"] = board
            if domain_kind == "google_day":
                meta["google_day"] = {key: spec[key] for key in ("day", "zone", "details")}
            if address_turn and address_turn.get("needs_date"):
                meta["address_clarification_source"] = user_message_id
            if previous_skill and skill_source:
                meta["shared_skill_request"] = "previous_memory"
                meta["shared_skill_source"] = skill_source
            if idx_r == len(replies) - 1 and evidence:
                meta["evidence"] = evidence
            if reply.ui_intents:
                meta["ui_intents"] = reply.ui_intents
            if archive_candidates and idx_r == len(replies) - 1:
                meta["trip_archive_candidates"] = archive_candidates
            _say(
                db, uid, reply.project_id if reply.project_id is not None else pid, body.mode, reply.speaker,
                reply.zh, reply.en, reply.action, lang=lang,
                observe_as=lead if gear == "shadow" and (reply.action or {}).get("kind") != "structured_plan" else None,
                meta=meta,
            )
        meter_seat = turn.seats[0] if body.mode == "roundtable" and not flight_reply else final.speaker
        if routing_usage:
            llm.record_chat_usage(db, uid, meter_seat, body.mode, routing_usage, "Intent · " + body.mode)
        if live:
            llm.record_chat_usage(db, uid, meter_seat, body.mode, live, "Chat · " + body.mode)
        elif not routing_usage:
            llm.record_local_reply(db, uid, meter_seat, body.mode, "Chat · " + body.mode)
        rows = [row for row in db.execute("SELECT * FROM agent_messages WHERE user_id=? ORDER BY id DESC LIMIT 60", (uid,))
                if followups.readable_chat(db, uid, row)]
        if body.request_id:
            db.execute(
                "INSERT INTO chat_requests(user_id,request_id,digest,message_id,last_id) VALUES(?,?,?,?,?)",
                (uid, body.request_id, _chat_digest(body), user_message_id, rows[0]["id"]),
            )
            chat_jobs.finish(db, uid, body.request_id, "done")
        messages = [_message_row(row, db) for row in reversed(rows)]
    bump()
    return {"messages": messages, "action_results": messages[-1]["action_results"], "engine": engine}, user_message_id


@app.post("/api/chat/send")
def chat_send(body: ChatSend, ctx: Annotated[dict, Depends(auth)]):
    body.check_voice_turn()
    user = ctx["user"]
    if body.temporary:
        return _temporary_chat(body,user)
    if body.request_id:
        with get_db() as db:
            if previous := _chat_receipt(db, user["id"], body):
                return previous[0]
            chat_jobs.check(db, user["id"], body.request_id, _chat_digest(body))
    response, _ = _finish_chat(body, user, _prepare_chat(body, user))
    return response


def _chat_event(event: str, **data) -> str:
    return f"data: {json.dumps({'type': event, **data}, ensure_ascii=False)}\n\n"


@app.post("/api/chat/stream")
def chat_stream(body: ChatSend, ctx: Annotated[dict, Depends(auth)]):
    body.check_voice_turn()
    user = ctx["user"]
    if body.temporary:
        return StreamingResponse(iter([_chat_event("done", **_temporary_chat(body,user))]),
                                 media_type="text/event-stream",headers={"Cache-Control":"no-store"})
    if body.request_id:
        with get_db() as db:
            if previous := _chat_receipt(db, user["id"], body):
                return StreamingResponse(iter([_chat_event("done", **previous[0])]), media_type="text/event-stream",
                                         headers={"Cache-Control": "no-store"})
    turn = _prepare_chat(body, user)
    request_session = google_link.request_session.get()
    uid, rid = user["id"], body.request_id
    worker_id = None
    if rid:
        with get_db() as db:
            db.execute("BEGIN IMMEDIATE")
            # Recheck after preparation: an identical request or a stop may have won.
            if previous := _chat_receipt(db, uid, body):
                return StreamingResponse(iter([_chat_event("done", **previous[0])]), media_type="text/event-stream",
                                         headers={"Cache-Control": "no-store"})
            if body.single_agent:
                worker_id = chat_jobs.start(db, uid, rid, _chat_digest(body), body.cabin)
            else:
                chat_jobs.check(db, uid, rid, _chat_digest(body))
    events_q: queue.Queue[tuple[str, object]] = queue.Queue()
    emitted_parts: list[str] = []

    def push_delta(chunk: str) -> None:
        if chunk:
            if not emitted_parts:
                chat_jobs.progress(uid, rid, worker_id, "responding")
            emitted_parts.append(chunk)
            events_q.put(("delta", chunk))

    def push_stage(stage_name: str) -> None:
        if stage_name in chat_jobs.STAGES:
            chat_jobs.progress(uid, rid, worker_id, stage_name)
            events_q.put(("stage", stage_name))

    def worker() -> None:
        # A new thread does not inherit the request context.
        google_link.request_session.set(request_session)
        try:
            # In a call, only the verified final answer should reach speech playback.
            cb = None if body.mode == "roundtable" or body.voice_turn else push_delta
            res = _finish_chat(body, user, turn, on_delta=cb, on_stage=push_stage, worker_id=worker_id)
            events_q.put(("ok", res))
        except HTTPException as exc:
            chat_jobs.failed(uid, rid, worker_id)
            events_q.put(("http_err", exc))
        except Exception as exc:
            # Provider errors can echo user input, credentials or attachment metadata.
            logger.error("Could not complete chat stream (%s)", type(exc).__name__)
            chat_jobs.failed(uid, rid, worker_id)
            events_q.put(("err", None))

    # The worker belongs to the accepted request, not the lifetime of the SSE reader.
    t = threading.Thread(target=worker, daemon=True)
    try:
        t.start()
    except RuntimeError:
        chat_jobs.failed(uid, rid, worker_id)
        raise

    def stream():
        yield _chat_event("routed", seat=turn.lead, seats=turn.seats)
        yield _chat_event("grounded", history_turns=len(turn.history["recent_turns"]))
        yield _chat_event("seat_thinking", seats=turn.seats)
        response = None
        user_message_id = 0
        while True:
            try:
                kind, payload = events_q.get(timeout=12.0)
            except queue.Empty:
                yield ": keepalive\n\n"
                continue
            if kind == "stage":
                if payload in ("web_searching", "workspace_read", "understanding", "checking_records"):
                    yield _chat_event(str(payload), seat=turn.lead)
            elif kind == "delta":
                yield _chat_event("delta", seat=turn.lead, text=str(payload))
            elif kind == "ok":
                response, user_message_id = payload  # type: ignore[misc]
                break
            elif kind == "http_err":
                exc = payload  # type: ignore[assignment]
                yield _chat_event("error", status=exc.status_code, detail=exc.detail)
                return
            else:
                yield _chat_event("error", status=500, detail="chat could not be completed")
                return
        t.join(timeout=1.0)
        emitted_text = "".join(emitted_parts)
        for message in response["messages"]:
            if message["id"] <= user_message_id or message["sender"] != "agent":
                continue
            if body.mode == "roundtable":
                yield _chat_event("seat_message", seat=message["speaker"], message=message)
            else:
                reply = message["content"][user["locale"]]
                if not emitted_text:
                    for offset in range(0, len(reply), 24):
                        yield _chat_event("delta", seat=message["speaker"], text=reply[offset:offset + 24])
                elif reply.startswith(emitted_text) and len(reply) > len(emitted_text):
                    tail = reply[len(emitted_text):]
                    for offset in range(0, len(tail), 24):
                        yield _chat_event("delta", seat=message["speaker"], text=tail[offset:offset + 24])
        yield _chat_event("done", **response)

    headers = {"Cache-Control": "no-store", "X-Accel-Buffering": "no"}
    if worker_id:
        return chat_jobs.JobStream(uid, rid, stream(), media_type="text/event-stream", headers=headers)
    return StreamingResponse(stream(), media_type="text/event-stream", headers=headers)


def _apply_single_step(db, uid: int, speaker: str, step: dict) -> dict:
    kind = step["kind"]
    if kind == "create_block":
        day, start, end = step["date"], step["start"], step["end"]
        if step.get("project_id"):
            _need_role(db, step["project_id"], uid, write=False)
        reason = schedule.placement_error(db, uid, day, start, end, project_id=step.get("project_id"),
                                          focus=step.get("block_kind", "focus") == "focus", private_calendar=True)
        if reason:
            raise HTTPException(409, "schedule unchecked" if reason == "unchecked" else "slot no longer available")
        ref = seed.add_block(db, uid, day, start, end,
                             step.get("title", "Focus"), step.get("title_en", step.get("title", "Focus")),
                             "human", step.get("block_kind", "focus"), source=speaker)
        schedule.recompute_conflicts(db, uid, day)
        return action_receipts.seal(db, uid, {"table": "schedule_blocks", "kind": "delete_block", "block_id": ref,
                                             "id": ref, "new_date": day, "new_start": start, "new_end": end})
    _need_role(db, step["project_id"], uid, write=True)
    if kind == "create_trip_item":
        ref = seed.add_trip_item(db, step["project_id"], "activity", step["title"], step.get("title_en", step["title"]), 1, who=speaker)
        return action_receipts.seal(db, uid, {"table": "trip_items", "kind": "delete_trip_item", "id": ref, "item_id": ref})
    if kind == "create_booking":
        item_kind = step.get("kind_item") or ("stay" if step.get("origin_tz", "") == "" and str(step.get("badge", "")).startswith("#") else "transit")
        project = _need_trip(db, step["project_id"], uid, write=True)
        booking = {**step, "kind": item_kind, "title_zh": step.get("title_zh") or step["title"]}
        ref = _record_booking(db, project, booking, [], speaker, require_new=True)
        return action_receipts.seal(db, uid, {"table": "trip_items", "kind": "delete_trip_item", "id": ref, "item_id": ref})
    ref = seed.add_task(db, step["project_id"], step["title"], step.get("title_en", step["title"]),
                        "backlog", step.get("priority", "P2"), "agent", speaker)
    return {"table": "tasks", "id": ref, "version": heartbeat.task_fingerprint(db, ref)}


def _check_schedule_undo(db, uid, message, plan):
    if plan.get("scheduled_by"):
        raise HTTPException(409, "schedule linked")
    if plan.get("focus_chain") and (plan.get("retry_source") or plan["results"][-1].get("schedule_version")):
        _need_role(db, message["project_id"], uid, write=True)
        try:
            task_chain.verify(db, uid, message["project_id"], plan, before_undo=True)
        except ValueError as exc:
            raise HTTPException(409, "schedule stale") from exc


def _sync_undone_chat_run(db, uid: int, run_id: str) -> None:
    """Undo and its chat replay must commit together. A plan can have several independent runs."""
    for row in db.execute(
        "SELECT id,project_id,action_json,meta_json FROM agent_messages WHERE user_id=? AND sender_kind='agent' "
        "AND instr(action_json,?)>0", (uid, run_id),
    ).fetchall():
        plan = json.loads(row["action_json"])
        if plan.get("kind") != "structured_plan" or run_id not in plan.get("_runs", {}):
            continue
        results = plan["results"]
        result = results[plan["_runs"][run_id]]
        if result["status"] != "applied":
            continue
        _check_schedule_undo(db, uid, row, plan)
        result["status"] = "undone"
        task_chain.sync_retry(db, uid, row["id"], plan)
        meta = json.loads(row["meta_json"] or "{}")
        meta["ui_intents"] = agent_brain.intents_for_results(results)
        db.execute(
            "UPDATE agent_messages SET action_json=?,meta_json=?,content_zh=?,content_en=? WHERE id=? AND user_id=?",
            (json.dumps(plan, ensure_ascii=False), json.dumps(meta, ensure_ascii=False),
             *_structured_chat_reply(results, findings=plan.get("findings", "")), row["id"], uid),
        )


def _decide_structured_plan(db, uid: int, message, plan: dict, decision: str) -> tuple[str, list[dict]]:
    if not plan["queued"]:
        raise HTTPException(404, "no pending chat actions")
    results = plan["results"]
    if decision == "approve":
        if message["action_state"] in ("applied", "undone"):
            raise HTTPException(409, "already applied")
        # Before per-action destinations, an explicitly selected project and
        # the router's default looked identical. Keep the whole old card intact.
        pid = message["project_id"]
        legacy_task = any(item["action"].get("type") == "create_task" and "project_id" not in item["action"]
                          for item in plan["queued"])
        if (pid and legacy_task
                and db.execute("SELECT 1 FROM projects WHERE id=? AND domain='work'", (pid,)).fetchone()
                and agent_brain.private_task_project(db, uid, pid) is None):
            raise HTTPException(409, "reselect-project")
        followups.retire_plan_replays(db, uid, message, plan)
        reversals = []
        created_trip_id: int | None = None
        created_items = []
        touched_trips = set()
        if plan.get("user_message_id"):
            user_msg = db.execute("SELECT id,project_id,content_zh FROM agent_messages WHERE id=? AND user_id=? AND sender_kind='user'",
                                  (plan["user_message_id"], uid)).fetchone()
        else:
            user_msg = db.execute("SELECT id,project_id,content_zh FROM agent_messages WHERE user_id=? AND project_id IS ? AND sender_kind='user' "
                                  "AND id<? ORDER BY id DESC LIMIT 1", (uid, message["project_id"], message["id"])).fetchone()
        if user_msg and user_msg["project_id"] and not _role(db, user_msg["project_id"], uid):
            user_msg = None
        atts = db.execute("SELECT * FROM chat_attachments WHERE user_id=? AND message_id=?",
                          (uid, user_msg["id"])).fetchall() if user_msg else []
        # Check all previews at one point under the write lock. Several steps can
        # legitimately change different fields on the same record.
        stale = {item["index"] for item in plan["queued"]
                 if "before" in item and item["before"] != action_receipts.before(db, uid, item["action"])}
        for item in plan["queued"]:
            index = item["index"]
            candidate = dict(item["action"])
            private_pid = item.get("private_project_id")
            if private_pid is not None and (candidate.get("project_id") != private_pid
                                            or agent_brain.private_task_project(db, uid, private_pid) is None):
                stale.add(index)
            if index in stale:
                if plan.get("focus_chain") and results[-1].get("schedule_version"):
                    raise HTTPException(409, "schedule stale")
                results[index]["status"] = "skipped"
                continue
            if candidate.get("type") in ("create_trip_item", "create_trip_todo") and not candidate.get("trip_id") and created_trip_id is not None:
                candidate["trip_id"] = created_trip_id
                if candidate["type"] == "create_trip_item":
                    # This trip was created in the same transaction as its first
                    # legs. There was no roster to bind at proposal time.
                    candidate["_expected_members_version"] = db.execute(
                        "SELECT members_version FROM projects WHERE id=?", (created_trip_id,),
                    ).fetchone()[0]
            if candidate.get("_source_document_id"):
                source_state = agent_documents.source_action_status(db, uid, message["project_id"], candidate)
                if source_state == "denied":
                    raise HTTPException(409, "document or traveler access has changed")
                existing_id = agent_documents.source_duplicate_item_id(db, message["project_id"], uid, candidate)
                if candidate.get("_source_existing_item_id") and candidate["_source_existing_item_id"] != existing_id:
                    raise HTTPException(409, "the original itinerary leg changed; review the voucher again")
                if source_state == "duplicate":
                    results[index].update(status="skipped", effect="already_linked")
                    continue
                if source_state == "ambiguous":
                    raise HTTPException(409, "multiple possible itinerary legs; select the intended leg")
                if source_state == "link":
                    if not existing_id:
                        raise HTTPException(409, "itinerary leg no longer matches the voucher")
                    trip_id, doc_id = candidate["trip_id"], candidate["_source_document_id"]
                    voucher_links.append_items(db, trip_id, doc_id, [existing_id])
                    locale = db.execute("SELECT locale FROM users WHERE id=?", (uid,)).fetchone()[0]
                    label = "Voucher linked to existing flight" if locale == "en" else "凭证已关联至已有航段"
                    results[index].update(status="applied", id=existing_id, effect="linked_existing", title=f"{candidate['badge']} · {label}")
                    reversals.append({"index": index, "undo": {"kind": "unlink_trip_voucher", "trip_id": trip_id,
                                                               "document_id": doc_id, "item_id": existing_id}})
                    continue
            if plan.get("focus_chain"):
                action = task_chain.validate(db, uid, message["project_id"], candidate, results[:index], approving=True)
                if not action and results[-1].get("schedule_version"):
                    # A hand-edited time is exact. Keep the card editable and roll back any task insertion.
                    raise HTTPException(409, "schedule stale")
            else:
                action = agent_brain.guard_action(db, uid, candidate, message["project_id"], approving=True)
            if not action:
                results[index]["status"] = "skipped"
                continue
            if action["type"] == "create_trip_item" and not candidate.get("_source_document_id"):
                existing_id = _existing_voucher_leg(db, uid, action.get("trip_id"), action, atts)
                if existing_id is not None:
                    results[index].update(status="skipped", id=existing_id, effect="already_linked")
                    continue
            ref, reversal = agent_brain.apply_action(
                db, uid, message["speaker_slug"], action, message["project_id"], created_trip_id=created_trip_id,
            )
            if action["type"] == "create_trip":
                created_trip_id = int(ref)
                touched_trips.add(created_trip_id)
            elif action["type"] == "create_trip_item":
                if doc_id := candidate.get("_source_document_id"):
                    voucher_links.append_items(db, action["trip_id"], doc_id, [ref])
                else:
                    created_items.append(int(ref))
                touched_trips.add(action.get("trip_id") or created_trip_id)
            elif action.get("trip_id") and action["type"] != "update_trip_item":
                touched_trips.add(int(action["trip_id"]))
            results[index].update(status="applied", id=ref)
            if plan.get("focus_chain") and action["type"] in ("create_block", "move_block"):
                results[index].update(start=action["start_time"], end=action["end_time"])
            reversals.append({"index": index, "undo": reversal})
        # Snapshot the final date window after this plan's last itinerary write.
        for ref in reversals:
            if ref["undo"]["kind"] == "delete_trip_project":
                action_receipts.seal(db, uid, ref["undo"])
        try:
            task_chain.verify(db, uid, message["project_id"], plan)
        except ValueError as exc:
            locale = db.execute("SELECT locale FROM users WHERE id=?", (uid,)).fetchone()[0]
            raise HTTPException(409, delegation.NO_CHANGE[locale == "en"]) from exc
        task_chain.remember_version(db, uid, plan)
        # A task's automatically picked trip cannot decide where a personal original belongs.
        # Consider unapplied actions too, e.g. if one of two trip memberships was just revoked.
        proposed_trips = {q["action"]["trip_id"] for q in plan["queued"] if q["action"].get("trip_id")}
        if (created_trip_id or created_items) and len(touched_trips | proposed_trips) == 1:
            trip_id = next(iter(touched_trips))
            _need_trip(db, trip_id, uid, write=True)
            if user_msg:
                blobs = []
                for att in atts:
                    if not att["purged_at"]:
                        try:
                            raw = agent_brain.read_chat_attachment(att)
                        except OSError:
                            continue
                        pdf_text = trip_hub.extract_pdf_text(raw) if att["mime_type"] == "application/pdf" else ""
                        blobs.append((att, raw, pdf_text))
                if blobs:
                    recognized = plan.get("voucher_attachments")
                    if recognized is None:  # A proposal generated before per-file recognition.
                        recognized = chat_vouchers.recognized(blobs, user_msg["content_zh"], total=len(atts))
                    proposals = _trip_archive_candidates(
                        db, trip_id, blobs, created_items, total_attachments=len(atts), recognized=recognized,
                        image_flights=plan.get("voucher_flights"),
                    )
                    meta = json.loads(message["meta_json"] or "{}")
                    if proposals:
                        meta["trip_archive_candidates"] = proposals
                    db.execute("UPDATE agent_messages SET meta_json=? WHERE id=? AND user_id=?",
                               (json.dumps(meta, ensure_ascii=False), message["id"], uid))
        if not reversals:
            plan["queued"] = []
        state_name = "applied" if reversals else ""
    else:
        if message["action_state"] != "applied":
            raise HTTPException(409, "nothing to undo")
        _check_schedule_undo(db, uid, message, plan)
        refs = json.loads(message["applied_refs_json"] or "[]")
        if not refs:
            raise HTTPException(409, "nothing to undo")
        for ref in reversed(refs):
            try:
                undo = ref["undo"]
                if undo["kind"] == "unlink_trip_voucher":
                    trip_id, doc_id, item_id = undo["trip_id"], undo["document_id"], undo["item_id"]
                    _need_trip(db, trip_id, uid, write=True)
                    doc = db.execute("SELECT * FROM trip_documents WHERE id=? AND project_id=?", (doc_id, trip_id)).fetchone()
                    if not doc or not _doc_visible_to(doc, uid):
                        raise HTTPException(409, "voucher access changed")
                    current = voucher_links.item_ids(db, trip_id, doc_id)
                    if item_id not in current:
                        raise HTTPException(409, "voucher links changed")
                    voucher_links.replace_items(db, trip_id, doc_id, [iid for iid in current if iid != item_id])
                else:
                    heartbeat.reverse_run_action(db, uid, undo)
            except ValueError as exc:
                raise _undo_conflict(db, uid, exc) from exc
            results[ref["index"]]["status"] = "undone"
        reversals, state_name = [], "undone"
    task_chain.sync_retry(db, uid, message["id"], plan)
    db.execute("UPDATE agent_messages SET action_state=?,action_json=?,applied_refs_json=? WHERE id=? AND user_id=?",
               (state_name, json.dumps(plan, ensure_ascii=False), json.dumps(reversals), message["id"], uid))
    db.execute("UPDATE agent_messages SET content_zh=?,content_en=? WHERE id=? AND user_id=?",
               (*_structured_chat_reply(results, findings=plan.get("findings", "")), message["id"], uid))
    return state_name, results


class ScheduleRevision(Body):
    state: Literal["pending", "applied"]
    version: int = Field(strict=True, ge=0)
    start: str = Field(pattern=TIME_RE)
    duration: int = Field(strict=True, ge=5, le=480)


@app.patch("/api/chat/messages/{message_id}/schedule")
def edit_chat_schedule(message_id: int, body: ScheduleRevision, ctx=Depends(auth)):
    uid = ctx["user"]["id"]
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT * FROM agent_messages WHERE id=? AND user_id=? AND sender_kind='agent'",
                         (message_id, uid)).fetchone()
        if not row or not row["action_json"] or not followups.readable_chat(db, uid, row):
            raise HTTPException(404, "action not found")
        _need_role(db, row["project_id"], uid, write=True)
        plan = json.loads(row["action_json"])
        try:
            refs = task_chain.revise_receipt(db, uid, row, plan, **body.model_dump())
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc
        db.execute("UPDATE agent_messages SET action_json=?,applied_refs_json=?,content_zh=?,content_en=? "
                   "WHERE id=? AND user_id=?",
                   (json.dumps(plan, ensure_ascii=False), json.dumps(refs),
                    *_structured_chat_reply(plan["results"], findings=plan.get("findings", "")), message_id, uid))
        updated = db.execute("SELECT * FROM agent_messages WHERE id=? AND user_id=?", (message_id, uid)).fetchone()
        receipt = _message_row(updated, db)
    bump()
    return receipt


class RetrySchedule(Body):
    version: int = Field(strict=True, ge=0)
    date: str = Field(pattern=DATE_RE)
    start: str = Field(pattern=TIME_RE)
    duration: int = Field(strict=True, ge=5, le=480)

    _check_date = field_validator("date")(_optional_day)


@app.post("/api/chat/messages/{message_id}/schedule/retry")
def retry_chat_schedule(message_id: int, body: RetrySchedule, ctx=Depends(auth)):
    """Confirm only the requested time. The original task keeps its independent undo record."""
    uid = ctx["user"]["id"]
    end = schedule.minutes(body.start) + body.duration
    if end >= 1440:
        raise HTTPException(409, "schedule midnight")
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT * FROM agent_messages WHERE id=? AND user_id=? AND sender_kind='agent'",
                         (message_id, uid)).fetchone()
        if not row or not row["action_json"] or not followups.readable_chat(db, uid, row):
            raise HTTPException(404, "action not found")
        original = json.loads(row["action_json"])
        info = task_chain.retry_info(row, original)
        if not info or info["version"] != body.version or info["scheduled"]:
            raise HTTPException(409, "schedule stale")
        pid = row["project_id"]
        _need_role(db, pid, uid, write=True)
        window = {"date": body.date, "earliest": body.start, "latest": schedule.clock(end),
                  "flexible": False, "shift": False}
        action = task_chain.retry_action(db, uid, row, original, duration=body.duration, window=window)
        if not action:
            raise HTTPException(409, "schedule stale")
        reason = schedule.placement_error(db, uid, body.date, body.start, window["latest"],
                                          project_id=pid, private_calendar=True)
        if reason:
            raise HTTPException(409, f"schedule {reason}")
        # An exact manual time does not need the next rounded suggestion.
        action.update(start_time=body.start, end_time=window["latest"])
        # Use the same validated proposal and approval path as a typed follow-up.
        plan = agent_brain.run_chat_plan(db, uid, row["speaker_slug"], "copilot", ctx["user"]["locale"],
                                         pid, [action], None, focus_chain=True)
        if not plan["queued"]:
            raise HTTPException(409, "schedule stale")
        source = json.loads(row["meta_json"])
        meta = {k: source[k] for k in ("cabin", "scope_project", "single_agent", "direct_target", "ledger_id")
                if k in source}
        meta.update(reply_kind="proposal", reply_to_id=message_id, schedule_continuation=True)
        child_id = _say(db, uid, pid, row["mode"], row["speaker_slug"], "", "", plan, meta=meta)
        child = db.execute("SELECT * FROM agent_messages WHERE id=? AND user_id=?", (child_id, uid)).fetchone()
        state, results = _decide_structured_plan(db, uid, child, plan, "approve")
        if state != "applied":
            raise HTTPException(409, "schedule stale")
        meta["ui_intents"] = agent_brain.intents_for_results(results)
        db.execute("UPDATE agent_messages SET meta_json=? WHERE user_id=? AND id=?",
                   (json.dumps(meta, ensure_ascii=False), uid, child_id))
        saved = db.execute("SELECT * FROM agent_messages WHERE user_id=? AND id=?", (uid, child_id)).fetchone()
        receipt = _message_row(saved, db)
    bump()
    return receipt


class ChatDecision(Body):
    action: Literal["approve", "dismiss", "discard"]
    schedule_version: int = Field(default=0, strict=True, ge=0)


@app.post("/api/chat/messages/{message_id}/action")
def chat_action(message_id: int, body: ChatDecision, ctx=Depends(auth)):
    uid = ctx["user"]["id"]
    results = []
    ui_intents: list[dict] = []
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        m = db.execute("SELECT * FROM agent_messages WHERE id=? AND user_id=? AND sender_kind='agent'",
                       (message_id, uid)).fetchone()
        if not m:
            raise HTTPException(404, "action not found")
        if not m["action_json"]:
            if not m["action_state"] and json.loads(m["meta_json"]).get("discarded"):
                _check_chat_access(db, uid, m)
                if body.action == "discard":
                    return {"action_state": "dismissed", "action_results": [], "ui_intents": []}
                raise HTTPException(409, "proposal discarded")
            raise HTTPException(404, "action not found")
        if not followups.readable_chat(db, uid, m):
            if body.action == "approve" and not m["action_state"]:
                # Keep the existing stale-plan contract, without revealing revoked content.
                return {"action_state": "", "action_results": [{"status": "skipped", "effect": "access_changed"}],
                        "ui_intents": []}
            raise HTTPException(403, "This conversation is no longer available.")
        action = json.loads(m["action_json"])
        kind = action["kind"]
        if body.action == "discard":
            followups.discard_plan(db, uid, m, action)
            state_name = "dismissed"
        elif kind == "structured_plan":
            # Some early drafts have a preview but no result slots. Never
            # guess an execution target. They can still be viewed and discarded.
            if body.action == "approve" and any(
                type(q.get("index")) is not int or not 0 <= q["index"] < len(action.get("results", []))
                for q in action.get("queued", [])
            ):
                raise HTTPException(409, "incomplete proposal")
            if action.get("focus_chain") and action["results"][-1].get("schedule_version", 0) != body.schedule_version:
                raise HTTPException(409, "schedule stale")
            try:
                state_name, results = _decide_structured_plan(db, uid, m, action, body.action)
            except ValueError as exc:
                raise HTTPException(409, delegation.NO_CHANGE[ctx["user"]["locale"] == "en"]) from exc
            ui_intents = agent_brain.intents_for_results(results)
        elif body.action == "approve":
            if m["action_state"] in ("applied", "undone"):
                raise HTTPException(409, "already applied")
            if kind == "manifest":
                steps = action.get("steps", [])
                refs = [_apply_single_step(db, uid, m["speaker_slug"], step) for step in steps]
                ui_intents = agent_brain.intents_for_action_refs(refs, steps)
            else:
                if kind == "create_block":
                    action.setdefault("block_kind", "meeting")
                refs = [_apply_single_step(db, uid, m["speaker_slug"], action)]
                ui_intents = agent_brain.intents_for_action_refs(refs, [action])
            first_id = refs[0]["id"] if refs else None
            db.execute("UPDATE agent_messages SET action_state='applied', applied_task_id=?, applied_refs_json=? WHERE id=? AND user_id=?",
                       (first_id, json.dumps(refs), message_id, uid))
            state_name = "applied"
        else:
            if m["action_state"] != "applied":
                raise HTTPException(409, "nothing to undo")
            undo_kinds = {"schedule_blocks": ("delete_block", "block_id"), "trip_items": ("delete_trip_item", "item_id"),
                          "tasks": ("delete_task", "task_id")}
            refs = json.loads(m["applied_refs_json"] or "[]")
            if not refs:
                table = {"create_block": "schedule_blocks", "create_trip_item": "trip_items", "create_booking": "trip_items"}.get(kind, "tasks")
                refs = [{"table": table, "id": m["applied_task_id"]}]
            for item in reversed(refs):
                if undo := undo_kinds.get(item.get("table")):
                    try:
                        heartbeat.reverse_run_action(db, uid, {**item, "kind": undo[0], undo[1]: item["id"]})
                    except ValueError as exc:
                        raise _undo_conflict(db, uid, exc) from exc
            db.execute("UPDATE agent_messages SET action_state='undone', applied_task_id=NULL, applied_refs_json='[]' "
                       "WHERE id=? AND user_id=?", (message_id, uid))
            state_name = "undone"
        if ui_intents or body.action == "dismiss":
            current_meta = db.execute("SELECT meta_json FROM agent_messages WHERE id=? AND user_id=?", (message_id, uid)).fetchone()
            cur_meta = json.loads(current_meta["meta_json"] or "{}")
            cur_meta["ui_intents"] = ui_intents
            db.execute("UPDATE agent_messages SET meta_json=? WHERE id=? AND user_id=?",
                       (json.dumps(cur_meta, ensure_ascii=False), message_id, uid))
    bump()
    return {"action_state": state_name, "action_results": results, "ui_intents": ui_intents}


# ---- multi-book collaborative ledger & voice transcription ----
class DebtClassification(Body):
    entry_id: int = Field(gt=0)
    entry_type: Literal["expense", "settlement"]
    counterparty_key: str = Field(min_length=1, max_length=48)


class DebtConversion(Body):
    entries: list[DebtClassification]
    confirm: bool = False
    preview_token: str = Field(default="", max_length=64)


class LedgerCreate(ReceiptedCreate):
    name: str = Field(min_length=1, max_length=80)
    kind: Literal["personal", "shared", "trip", "household", "work", "debt"] = "shared"
    base_currency: str = Field(default="CNY", min_length=3, max_length=4)
    monthly_budget: float = Field(default=0.0, ge=0.0, le=100_000_000.0)

    _check_budget = field_validator("monthly_budget")(ledger.checked_amount)


class LedgerPatch(Body):
    expected_share_token: str | None = Field(default=None, max_length=128)
    name: str | None = Field(default=None, min_length=1, max_length=80)
    base_currency: str | None = Field(default=None, min_length=3, max_length=4)
    monthly_budget: float | None = Field(default=None, ge=0.0, le=100_000_000.0)
    share_enabled: bool | None = None
    share_allow_write: bool | None = None
    passcode: str | None = Field(default=None, max_length=40)
    clear_passcode: bool = False

    @field_validator("monthly_budget")
    @classmethod
    def check_budget(cls, value):
        return ledger.checked_amount(value) if value is not None else None


class LedgerParticipantCreate(Body):
    members_version: str | None = None
    require_new: bool = False
    friendship_id: int | None = Field(default=None, gt=0)
    username: str = Field(default="", max_length=60)
    display_name: str = Field(default="", max_length=60)
    role: Literal["editor", "viewer"] = "editor"


LedgerCategory = Literal["dining", "transit", "stay", "tickets", "shopping", "groceries", "utilities", "other"]
LedgerStage = Literal["posted", "itemizing", "estimate"]


class ExpenseItem(Body):
    title: str = Field(min_length=1, max_length=100)
    category: LedgerCategory
    amount: float = Field(strict=True, gt=0, le=100_000_000)


class DebtContext(Body):
    payer_id: int = Field(gt=0, strict=True)
    recipient_id: int = Field(gt=0, strict=True)
    advanced_base: float = Field(ge=0, strict=True, allow_inf_nan=False)
    repaid_base: float = Field(ge=0, strict=True, allow_inf_nan=False)


class LedgerEntryCreate(Body):
    stage: LedgerStage = "posted"
    allocation_pending: bool = Field(default=False, strict=True)
    items: list[ExpenseItem] = Field(default_factory=list, max_length=100)
    request_id: str | None = Field(None, min_length=16, max_length=64, pattern=r"^[a-zA-Z0-9-]+$")
    settle_suggestion: bool = False
    settlement_version: str | None = Field(None, pattern=r"^[0-9a-f]{64}$")
    debt_context: DebtContext | None = None
    participant_ids: dict[str, Annotated[int, Field(strict=True, gt=0, le=2**53 - 1)]] | None = None
    entry_type: Literal["expense", "settlement"] = "expense"
    payer_key: str = Field(default="", max_length=48)
    amount: float = Field(gt=0, le=100_000_000)
    currency: str = Field(default="CNY", min_length=3, max_length=4)
    fx_rate_to_base: float | None = Field(default=None, gt=0, le=1_000_000)
    category: LedgerCategory = "other"
    split_mode: Literal["equal", "shares", "exact", "reimburse"] = "equal"
    splits: dict[str, float] = Field(default_factory=dict)
    beneficiaries: list[str] = Field(default_factory=list, max_length=30)
    title: str = Field(min_length=1, max_length=100)
    note: str = Field(default="", max_length=300)
    spent_date: str = Field(default="", max_length=10)
    guest_name: str = Field(default="", max_length=60)

    _check_amount = field_validator("amount")(ledger.checked_amount)


class LedgerEntryPatch(Body):
    stage: LedgerStage | None = None
    allocation_pending: bool | None = Field(default=None, strict=True)
    items: list[ExpenseItem] | None = Field(default=None, max_length=100)
    base_version: str = Field(pattern=r"^[a-f0-9]{64}$")
    title: str | None = Field(None, min_length=1, max_length=100)
    note: str | None = Field(None, max_length=300)
    spent_date: str | None = Field(None, min_length=10, max_length=10)
    payer_key: str | None = Field(None, min_length=1, max_length=48)
    currency: str | None = Field(None, min_length=3, max_length=4)
    amount: float | None = Field(None, strict=True, gt=0, le=100_000_000)
    fx_rate_to_base: float | None = Field(None, strict=True, gt=0, le=1_000_000)
    category: LedgerCategory | None = None
    split_mode: Literal["equal", "shares", "exact", "reimburse"] | None = None
    beneficiaries: list[str] | None = Field(None, max_length=30)
    splits: dict[str, Annotated[float, Field(strict=True, gt=0, le=100_000_000)]] | None = Field(None, max_length=30)


class LedgerParseReq(Body):
    text: str = Field(default="", max_length=4000)
    image_data_url: str = Field(default="", max_length=4_500_000)

    @field_validator("image_data_url")
    @classmethod
    def validate_receipt(cls, value: str) -> str:
        if value and not re.fullmatch(r"data:image/(?:png|jpeg|webp);base64,[a-zA-Z0-9+/]+=*", value):
            raise ValueError("Expected a PNG, JPEG or WebP receipt.")
        return value


class AudioTranscribeReq(Body):
    model_config = ConfigDict(str_strip_whitespace=False)
    audio_base64: str = Field(min_length=16, max_length=14_000_000)
    mime_type: str = Field(default="audio/webm", max_length=80)
    filename: str = Field(default="voice.webm", max_length=120)
    locale: str = Field(default="zh", max_length=12)
    context_hint: Literal["chat", "ledger", "ingest"] = "chat"


def _need_ledger(db, ledger_id: int, uid: int, *, write: bool = False, owner_only: bool = False):
    row = ledger.member_book(db, ledger_id, uid)
    if row is None:
        raise HTTPException(404, "ledger not found")
    if owner_only and (row["owner_id"] != uid or row["access_role"] != "owner"):
        raise HTTPException(403, "ledger owner required")
    if write and not ledger.can_write(row):
        raise HTTPException(403, "read-only ledger member")
    return row


def _ledger_summary(db, row, uid: int, today_str: str = "", *, preview_limit: int | None = None) -> dict:
    parts = ledger_history.roster(db, row["id"])
    return _summarize_book(db, row, uid, today_str, parts, preview_limit, ledger_history.version(row, parts, uid))


def _summarize_book(db, row, uid, today_str, parts, preview_limit, history_version):
    query = "FROM ledger_entries WHERE ledger_id=? ORDER BY spent_date DESC, id DESC"
    rows = db.execute("SELECT * " + query, (row["id"],))
    # Fetch the preview in the same order as the full ledger. Older posted
    # rows affect the totals but do not need titles, notes or edit metadata.
    rows.row_factory = None
    columns = [col[0] for col in rows.description]
    entries = [dict(zip(columns, e)) for e in (rows.fetchmany(preview_limit) if preview_limit else rows)]
    if preview_limit and len(entries) == preview_limit and rows.fetchone():
        rows.close()
        tail = db.execute(
            "SELECT id, entry_type, payer_key, amount, currency, fx_rate_to_base, amount_base, "
            "category, split_mode, splits_json, beneficiaries_json, spent_date, refund_of, "
            "stage, allocation_pending, items_json " + query + " LIMIT -1 OFFSET ?", (row["id"], preview_limit),
        )
        tail.row_factory = None
        columns = [col[0] for col in tail.description]
        history = [dict(zip(columns, e)) for e in _state_rows(tail)]
        # Estimates, pending allocations and unfinished itemizations remain
        # editable outside the window. Fetch these in one pass, never per row.
        if any(e["stage"] != "posted" or e["allocation_pending"] for e in history):
            exceptional = {r["id"]: dict(r) for r in db.execute(
                "SELECT * FROM ledger_entries WHERE ledger_id=? AND (stage!='posted' OR allocation_pending)",
                (row["id"],),
            )}
            history = [exceptional.get(e["id"], e) for e in history]
        entries.extend(history)
    summary = ledger.summarize_ledger(row, parts, entries, viewer_uid=uid, today_str=today_str, preview_limit=preview_limit)
    summary["entry_count"] = len(entries)
    summary["history_window"] = min(len(entries), _STATE_PREVIEW)
    summary["history_version"] = history_version
    summary["members_version"] = row["members_version"]
    if summary["is_owner"]:
        # Only posted expenses contribute historical members. Use the same
        # ordered roster and redaction as the collaboration link.
        summary["guest_preview"] = guest_ledger.preview(summary, ledger_reports.account_keys(db, row["id"]))
    if summary["settlements"] and not ledger.debt.is_debt(row):
        # The same two people can owe the same amount again after paying.
        # Use the full history already fetched, even on a paged state response.
        parties = [(p["id"], p["member_key"], p["user_id"], p["display_name"], p["is_virtual"],
                    p["paid_base"], p["owed_base"], p["pending_base"])
                   for p in summary["participants"]]
        posted = [e["id"] for e in entries if e["stage"] != "estimate" and not e["allocation_pending"]]
        # Undo can bring back exactly the same amounts and entry IDs. The
        # earlier confirmation must not re-record a withdrawn transfer.
        version = [row["id"], row["history_stamp"], row["base_currency"], parties, posted]
        summary["settlement_version"] = hashlib.sha256(json.dumps(version).encode()).hexdigest()
    return summary


def _user_ledgers_state(db, uid: int, today_str: str) -> list[dict]:
    rows = db.execute(
        f"SELECT * FROM (SELECT l.*, {ledger.MEMBER_ROLE_SQL} AS access_role FROM ledgers l) WHERE access_role IS NOT NULL "
        "ORDER BY (project_id IS NOT NULL), updated_at DESC, id ASC",
        {"uid": uid},
    ).fetchall()
    books = []
    for row in rows:
        parts = ledger_history.roster(db, row["id"])
        version = ledger_history.version(row, parts, uid)
        # Access, roster and stamp must originate in this same snapshot.
        # The full-ledger and settlement write paths never consume a rollup.
        key = (version, today_str[:7], _STATE_PREVIEW)
        reusable = db.in_transaction and bool(row["history_stamp"]) and bool(today_str)
        summary = ledger_history.read_rollup(key, db, row, parts, uid) if reusable else None
        if summary is None:
            summary = _summarize_book(db, row, uid, today_str, parts, _STATE_PREVIEW, version)
            if reusable:
                ledger_history.remember_rollup(key, summary)
        else:
            summary["history_version"] = version
            summary["members_version"] = row["members_version"]
        books.append(summary)
    return books


def _guest_ledger_request_key(token: str, request_id: str) -> str:
    scope = f"guest:{token}:{request_id}"
    return "guest:" + hashlib.sha256(scope.encode()).hexdigest()


def _ledger_write_receipt(db, ledger_id, creator_uid, body):
    if not body.request_id:
        return None, None
    # Keep the digest of requests from earlier clients stable.
    exclude = {"request_id"} if body.settle_suggestion else {"request_id", "settle_suggestion"}
    if body.settlement_version is None:
        exclude.add("settlement_version")
    if body.debt_context is None:
        exclude.add("debt_context")
    if body.participant_ids is None:
        exclude.add("participant_ids")
    if body.stage == "posted":
        exclude.add("stage")
    if not body.allocation_pending:
        exclude.add("allocation_pending")
    if not body.items:
        exclude.add("items")
    digest = hashlib.sha256(json.dumps(body.model_dump(exclude=exclude), sort_keys=True).encode()).hexdigest()
    previous = db.execute(
        "SELECT id,amount_base,fx_rate_to_base,request_digest FROM ledger_entries "
        "WHERE ledger_id=? AND created_by_user_id IS ? AND request_id=?",
        (ledger_id, creator_uid, body.request_id),
    ).fetchone()
    if previous:
        if previous["request_digest"] != digest:
            raise HTTPException(409, "this submission identifier belongs to another entry")
        return digest, {k: previous[k] for k in ("id", "amount_base", "fx_rate_to_base")}
    # Preserve the book-scoped key even when the entry itself is deleted.
    if creator_uid is not None and db.execute(
        "SELECT 1 FROM creation_receipts WHERE user_id=? AND request_id=?",
        (creator_uid, f"ledger:{ledger_id}:{body.request_id}"),
    ).fetchone():
        raise HTTPException(409, "record moved or removed")
    return digest, None


def _insert_ledger_entry(db, lrow, body: LedgerEntryCreate, *, creator_uid: int | None, creator_label: str, default_payer_key: str, today_str: str,
                         new_guest: bool = False) -> dict:
    cur_code = body.currency.upper()
    if cur_code not in ledger.SUPPORTED_CURRENCIES:
        raise HTTPException(422, f"unsupported currency: {cur_code}")
    payer_key = body.payer_key.strip() or default_payer_key
    debt_book = ledger.debt.is_debt(lrow)
    if body.request_id and creator_uid is None:
        # Public receipts stay scoped to the exact link that authorized them.
        body = body.model_copy(update={"request_id": _guest_ledger_request_key(lrow["share_token"], body.request_id)})
    digest, previous = _ledger_write_receipt(db, lrow["id"], creator_uid, body)
    if previous:
        return previous
    # Replays belong to the original people. New writes require the same live
    # roster the user reviewed, even when a participant key has been reused.
    ids = {p["member_key"]: p["id"] for p in ledger.active_participants(db, lrow["id"])}
    if body.participant_ids is not None and body.participant_ids != ids:
        raise HTTPException(409, "ledger participants changed")
    valid_keys = set(ids)
    if check := body.debt_context:
        # Compare only this directed pair inside the write transaction, after
        # receipt lookup. A converted book or a reused member key is stale too.
        if (not debt_book or creator_uid is None or lrow["base_currency"] != cur_code
                or len(body.beneficiaries) != 1 or ids.get(payer_key) != check.payer_id
                or ids.get(body.beneficiaries[0]) != check.recipient_id):
            raise HTTPException(409, "debt changed")
        debtor, creditor = (payer_key, body.beneficiaries[0]) if body.entry_type == "settlement" else (body.beneficiaries[0], payer_key)
        pair = next((p for p in ledger.debt.check_change(db, lrow["id"])["pairs"]
                     if p["debtor_key"] == debtor and p["creditor_key"] == creditor), None)
        if ((pair["advanced_base"] if pair else 0) != check.advanced_base
                or (pair["repaid_base"] if pair else 0) != check.repaid_base):
            raise HTTPException(409, "debt changed")
        if (body.entry_type == "settlement"
                and ledger.debt.cents(body.amount) > ledger.debt.cents(check.advanced_base) - ledger.debt.cents(check.repaid_base)):
            raise HTTPException(422, "Repayments exceed advances between these participants.")
    if cur_code == lrow["base_currency"] and body.fx_rate_to_base not in (None, 1):
        raise HTTPException(422, "Use rate 1 for the book currency.")
    if body.stage != "posted" or body.allocation_pending or body.items:
        if creator_uid is None or debt_book or body.entry_type != "expense" or body.guest_name:
            raise HTTPException(422, "Only members can record unfinished purchases in an expense ledger.")
        if (payer_key not in valid_keys or set(body.beneficiaries) - valid_keys
                or len(body.beneficiaries) != len(set(body.beneficiaries))):
            raise HTTPException(422, "Choose ledger participants for this expense.")
        if body.spent_date:
            try:
                if date.fromisoformat(body.spent_date).isoformat() != body.spent_date:
                    raise ValueError
            except ValueError:
                raise HTTPException(422, "Invalid expense date.") from None
    try:
        stage, items_json = ledger.purchase_stage(body.stage, body.amount, [item.model_dump() for item in body.items],
                                                  body.allocation_pending)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
    unassigned = stage == "estimate" or body.allocation_pending
    if body.settlement_version and not body.settle_suggestion:
        raise HTTPException(422, "invalid settlement suggestion")
    if body.settle_suggestion:
        # A second device may submit another request id for an already cleared
        # balance. Recompute inside the write transaction, after receipt lookup.
        if (creator_uid is None or debt_book or body.entry_type != "settlement"
                or body.split_mode != "reimburse" or body.splits or body.guest_name
                or cur_code != lrow["base_currency"] or body.fx_rate_to_base != 1):
            raise HTTPException(422, "invalid settlement suggestion")
        current = _ledger_summary(db, lrow, creator_uid, today_str)
        stale = body.settlement_version and body.settlement_version != current.get("settlement_version")
        if stale or not any(s["from_key"] == payer_key and [s["to_key"]] == body.beneficiaries
                            and s["amount_base"] == body.amount for s in current["settlements"]):
            raise HTTPException(409, "settlement changed, check the latest balances")
        # Never substitute a current payer for a former member on this exact,
        # server-verified transfer. No membership or other access is restored.
        valid_keys.update([payer_key, *body.beneficiaries])
    if body.entry_type == "expense" and (set(body.beneficiaries) - valid_keys
                                         or (not new_guest and body.payer_key.strip() and payer_key not in valid_keys)):
        raise HTTPException(422, "Choose current ledger participants.")
    if debt_book or body.entry_type == "settlement":
        if payer_key not in valid_keys or len(body.beneficiaries) != 1 or body.beneficiaries[0] not in valid_keys or body.beneficiaries[0] == payer_key:
            raise HTTPException(422, "choose two different ledger participants")
    if debt_book:
        if (body.split_mode != "reimburse" or cur_code != lrow["base_currency"] or body.fx_rate_to_base not in (None, 1)
                or body.splits or round(body.amount, 2) != body.amount):
            raise HTTPException(422, "record a positive amount in the ledger currency, with up to two decimal places")
        if body.spent_date:
            try:
                if date.fromisoformat(body.spent_date).isoformat() != body.spent_date:
                    raise ValueError
            except ValueError:
                raise HTTPException(422, "invalid date") from None
    if new_guest or payer_key not in valid_keys:
        if new_guest and creator_uid is None and body.guest_name.strip():
            # Reserve an independent name even if it matches an existing key.
            ledger.freeze_implicit_shares(db, lrow["id"])
            new_key = ledger.make_member_key(body.guest_name.strip(), ledger.reserved_keys(db, lrow["id"]))
            db.execute(
                "INSERT INTO ledger_participants(ledger_id,user_id,member_key,display_name,role,is_virtual,created_at) "
                "VALUES(?,NULL,?,?,'editor',1,?)",
                (lrow["id"], new_key, body.guest_name.strip(), int(time.time())),
            )
            payer_key = new_key
            valid_keys.add(new_key)
        else:
            raise HTTPException(422, "payer must be a ledger participant")
    if debt_book:
        rate = 1.0
    else:
        fx, _, _ = ledger.get_fx_to_cny(db)
        rate = float(body.fx_rate_to_base) if body.fx_rate_to_base else ledger.compute_cross_rate(cur_code, lrow["base_currency"], fx)
    amt_base = ledger.converted_amount(body.amount, rate)
    bens = [b for b in dict.fromkeys(body.beneficiaries) if b in valid_keys]
    if (not unassigned and not debt_book and body.entry_type == "expense"
            and not body.beneficiaries and body.split_mode in ("equal", "reimburse")):
        bens = sorted(valid_keys - {payer_key} if body.split_mode == "reimburse" else valid_keys)
    if not unassigned and body.entry_type == "expense" and body.split_mode in ("exact", "shares"):
        try:
            bens = ledger.checked_split(body.split_mode, body.amount, valid_keys, body.beneficiaries, body.splits)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from None
    if debt_book and body.entry_type == "settlement" and body.debt_context is None:
        ledger.debt.check_change(db, lrow["id"], adding={"entry_type": "settlement", "payer_key": payer_key,
                                 "beneficiaries_json": json.dumps(bens), "amount_base": amt_base})
    splits = {k: round(float(v), 4) for k, v in body.splits.items() if k in valid_keys and float(v) > 0}
    spent_date = body.spent_date.strip() if re.fullmatch(DATE_RE, body.spent_date.strip()) else today_str
    now_ts = int(time.time())
    cur = db.execute(
        "INSERT INTO ledger_entries(ledger_id,entry_type,payer_key,amount,currency,fx_rate_to_base,amount_base,"
        "category,split_mode,splits_json,beneficiaries_json,title_zh,title_en,note,spent_date,"
        "created_by_user_id,created_by_label,created_at,stage,allocation_pending,items_json) "
        "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            lrow["id"], body.entry_type, payer_key, float(body.amount), cur_code, rate, amt_base,
            "other" if debt_book and body.entry_type == "settlement" else body.category,
            "equal" if unassigned else body.split_mode,
            json.dumps({} if unassigned else splits, ensure_ascii=False),
            json.dumps([] if unassigned else bens, ensure_ascii=False),
            # Preserve the exact original request digest for retries, but
            # never persist a generated pair of names as the transfer title.
            "结清转账" if body.settle_suggestion else body.title,
            "Settlement" if body.settle_suggestion else body.title, body.note, spent_date,
            creator_uid, creator_label, now_ts, stage, int(body.allocation_pending), items_json,
        ),
    )
    entry_id = int(cur.lastrowid)
    if digest is not None:
        db.execute("UPDATE ledger_entries SET request_id=?,request_digest=? WHERE id=?", (body.request_id, digest, entry_id))
        if creator_uid is not None:
            db.execute(
                "INSERT INTO creation_receipts(user_id,request_id,digest,record_id,kind,scope_id) "
                "VALUES(?,?,?,?,'ledger',?)",
                (creator_uid, f"ledger:{lrow['id']}:{body.request_id}", digest, entry_id, lrow["id"]),
            )
    db.execute("UPDATE ledgers SET updated_at=? WHERE id=?", (now_ts, lrow["id"]))
    entry_row = db.execute("SELECT * FROM ledger_entries WHERE id=?", (entry_id,)).fetchone()
    ledger.sync_ledger_entry_to_trip_expense(db, lrow, entry_row, creator_uid)
    return {"id": entry_id, "amount_base": amt_base, "fx_rate_to_base": rate}


@app.post("/api/ledgers", status_code=201)
def create_ledger_api(body: LedgerCreate, ctx=Depends(auth)):
    return _create_ledger(body, ctx, check_only=False)


@app.post("/api/ledgers/receipt")
def ledger_creation_receipt(body: LedgerCreate, ctx=Depends(auth)):
    return _create_ledger(body, ctx, check_only=True)


def _create_ledger(body, ctx, *, check_only):
    user = ctx["user"]
    uid = user["id"]
    base_cur = body.base_currency.upper()
    if base_cur not in ledger.SUPPORTED_CURRENCIES:
        raise HTTPException(422, "unsupported base_currency")
    now_ts = int(time.time())
    with get_db() as db:
        db.execute("BEGIN" if check_only else "BEGIN IMMEDIATE")
        receipt = _CreationReceipt(db, uid, "book", uid, body, check_only)
        if check_only or receipt.record_id is not None:
            return {"id": receipt.record_id}
        cur = db.execute(
            "INSERT INTO ledgers(owner_id,project_id,name_zh,name_en,kind,base_currency,monthly_budget,"
            "share_token,share_enabled,share_allow_write,share_passcode_hash,created_at,updated_at) "
            "VALUES(?,NULL,?,?,?,?,?,?,0,1,'',?,?)",
            (uid, body.name, body.name, "shared" if body.kind == "debt" else body.kind, base_cur, body.monthly_budget, secrets.token_urlsafe(16), now_ts, now_ts),
        )
        lid = int(cur.lastrowid)
        if body.kind == "debt":
            db.execute("UPDATE ledgers SET purpose='debt',share_allow_write=0 WHERE id=?", (lid,))
        db.execute(
            "INSERT INTO ledger_participants(ledger_id,user_id,member_key,display_name,role,is_virtual,created_at) "
            "VALUES(?,?,?,?, 'owner', 0, ?)",
            (lid, uid, user["username"], user["display_name"] or user["username"], now_ts),
        )
        receipt.save(db, lid)
    bump()
    return {"id": lid}


class LedgerSearchCursor(Body):
    rank: int = Field(ge=0, le=3)
    spent_date: str = Field(max_length=10)
    id: int = Field(gt=0)


class LedgerSearch(Body):
    query: str = Field(min_length=1, max_length=600)
    before: LedgerSearchCursor | None = None


@app.post("/api/ledgers/search")
def search_ledger_history(body: LedgerSearch, response: Response, ctx=Depends(auth)):
    from . import ledger_search

    response.headers["Cache-Control"] = "private, no-store"
    with get_db() as db:
        db.execute("BEGIN")
        return ledger_search.search(db, ctx["user"]["id"], _STATE_PREVIEW, body.query, body.before)


@app.get("/api/ledgers/{ledger_id}/conversion-entries")
def ledger_conversion_entries(ledger_id: int, ctx=Depends(auth)):
    uid = ctx["user"]["id"]
    with get_db() as db:
        book = _need_ledger(db, ledger_id, uid, owner_only=True)
        parts = ledger.active_participants(db, ledger_id)
        rows = ledger.debt.read_rows(db, ledger_id)
        return {"entries": ledger.summarize_ledger(book, parts, rows, viewer_uid=uid)["entries"]}


@app.post("/api/ledgers/{ledger_id}/debt-conversion")
def convert_ledger_to_debt(ledger_id: int, body: DebtConversion, ctx=Depends(auth)):
    uid = ctx["user"]["id"]
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE" if body.confirm else "BEGIN")
        book = _need_ledger(db, ledger_id, uid, owner_only=True)
        if body.confirm and ledger.debt.is_debt(book):
            raise HTTPException(409, "ledger has already been converted")
        try:
            changes, amounts, token = ledger.debt.conversion(db, book, body.entries)
        except ledger.debt.DebtError as exc:
            if body.confirm:
                raise HTTPException(409, "ledger changed; review the latest entries") from exc
            raise
        if body.confirm:
            if not hmac.compare_digest(token, body.preview_token):
                raise HTTPException(409, "ledger changed; review the latest entries")
            db.executemany("UPDATE ledger_entries SET entry_type=?,beneficiaries_json=?,split_mode='reimburse',splits_json='{}',"
                           "category=CASE WHEN ?='settlement' THEN 'other' ELSE category END WHERE id=? AND ledger_id=?",
                           [(r["entry_type"], r["beneficiaries_json"], r["entry_type"], r["id"], ledger_id) for r in changes])
            db.execute("UPDATE ledgers SET purpose='debt',share_allow_write=0,updated_at=? WHERE id=?", (int(time.time()), ledger_id))
    if body.confirm:
        bump()
    return {"debt_summary": amounts, "preview_token": token, "converted": body.confirm}


@app.post("/api/ledgers/{ledger_id}/shared-conversion")
def convert_debt_to_shared(ledger_id: int, ctx=Depends(auth)):
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        book = _need_ledger(db, ledger_id, ctx["user"]["id"], owner_only=True)
        if not ledger.debt.is_debt(book) or book["kind"] != "shared" or book["project_id"] is not None:
            raise HTTPException(409, "only standalone debt ledgers can be converted")
        db.execute("UPDATE ledgers SET purpose='',updated_at=? WHERE id=?", (int(time.time()), ledger_id))
    bump()
    return {"converted": True}


@app.patch("/api/ledgers/{ledger_id}")
def patch_ledger_api(ledger_id: int, body: LedgerPatch, ctx=Depends(auth)):
    uid = ctx["user"]["id"]
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        row = _need_ledger(db, ledger_id, uid, owner_only=True)
        changes: dict = {}
        if body.name is not None:
            changes["name_zh"] = body.name
            changes["name_en"] = body.name
        if body.base_currency is not None:
            bc = body.base_currency.upper()
            if bc not in ledger.SUPPORTED_CURRENCIES:
                raise HTTPException(422, "unsupported base_currency")
            if bc != row["base_currency"] and row["kind"] == "shared" and db.execute(
                "SELECT 1 FROM ledger_entries WHERE ledger_id=? LIMIT 1", (ledger_id,)
            ).fetchone():
                raise HTTPException(409, "this ledger has entries in its current base currency")
            changes["base_currency"] = bc
        if body.monthly_budget is not None:
            changes["monthly_budget"] = body.monthly_budget
        if body.expected_share_token is not None and body.expected_share_token != row["share_token"]:
            raise HTTPException(409, "link changed")
        if body.share_enabled is not None:
            changes["share_enabled"] = int(body.share_enabled)
            if body.share_enabled != bool(row["share_enabled"]):
                # Retire the URL on disable. Older clients use the initial token from
                # /state. The current UI also replaces any pre-upgrade dormant URL.
                if not body.share_enabled or body.expected_share_token is not None:
                    changes["share_token"] = secrets.token_urlsafe(24)
                changes["share_allow_write"] = 0
        if body.share_allow_write is not None:
            if body.share_allow_write and ledger.debt.is_debt(row):
                raise HTTPException(422, "shared debt links are read-only")
            changes["share_allow_write"] = int(body.share_allow_write and changes.get("share_enabled", row["share_enabled"]))
        if body.clear_passcode:
            changes["share_passcode_hash"] = ""
        elif body.passcode is not None and body.passcode != "":
            if len(body.passcode) < 4:
                raise HTTPException(422, "passcode must be at least 4 characters")
            changes["share_passcode_hash"] = hash_password(body.passcode)
        if changes:
            changes["updated_at"] = int(time.time())
            cols = ", ".join(f"{k}=?" for k in changes)
            db.execute(f"UPDATE ledgers SET {cols} WHERE id=?", (*changes.values(), ledger_id))
        updated = db.execute("SELECT * FROM ledgers WHERE id=?", (ledger_id,)).fetchone()
    bump()
    return {
        "id": updated["id"],
        "share_enabled": bool(updated["share_enabled"]),
        "share_allow_write": bool(updated["share_enabled"]) and ledger.debt.guest_can_write(updated),
        "share_has_passcode": bool(updated["share_passcode_hash"]),
        "share_token": updated["share_token"],
    }


@app.delete("/api/ledgers/{ledger_id}")
def delete_ledger_api(ledger_id: int, ctx=Depends(auth)):
    uid = ctx["user"]["id"]
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        row = _need_ledger(db, ledger_id, uid, owner_only=True)
        if row["project_id"] is not None:
            raise HTTPException(409, "trip-linked ledger cannot be deleted directly")
        snapshot = trash.snapshot_ledger(db, row)
        count = len(snapshot["entries"])
        trash_id = trash.archive_item(
            db, user_id=uid, cabin="ledger", entity_kind="ledger", original_id=ledger_id,
            title_zh=row["name_zh"], title_en=row["name_en"],
            subtitle_zh=f"{row['base_currency']} · {count} 笔流水",
            subtitle_en=f"{row['base_currency']} · {count} entries",
            payload=snapshot,
        )
        db.execute("DELETE FROM ledgers WHERE id=?", (ledger_id,))
    bump()
    return {"ok": True, "trash_id": trash_id}


@app.post("/api/ledgers/{ledger_id}/participants", status_code=201)
def add_ledger_participant_api(ledger_id: int, body: LedgerParticipantCreate, ctx=Depends(auth)):
    uid = ctx["user"]["id"]
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        book = _need_ledger(db, ledger_id, uid, write=True, owner_only=bool(body.username))
        if body.members_version is not None and body.members_version != book["members_version"]:
            raise HTTPException(409, "ledger participants changed")
        now_ts = int(time.time())
        if body.username:
            u = db.execute("SELECT id, username, display_name FROM users WHERE username=? AND is_active=1", (body.username,)).fetchone()
            if not u:
                raise HTTPException(404, "user not found")
            _check_invited_friend(db, uid, u["id"], body.friendship_id)
            member_role = body.role
            if book["project_id"] is not None:
                member_role = _role(db, book["project_id"], u["id"])
                if not member_role:
                    raise HTTPException(409, "invite this member to the trip first")
                if member_role != body.role:
                    raise HTTPException(409, "ledger participants changed")
            existing_part = db.execute(
                "SELECT user_id,is_virtual,role FROM ledger_participants WHERE ledger_id=? AND member_key=?",
                (ledger_id, u["username"]),
            ).fetchone()
            name = u["display_name"] or u["username"]
            if not ledger.can_reclaim_key(db, ledger_id, u["username"], u["id"]):
                raise HTTPException(409, "This participant key is already in use.")
            if not existing_part:
                ledger.freeze_implicit_shares(db, ledger_id)
                db.execute(
                    "INSERT INTO ledger_participants(ledger_id,user_id,member_key,display_name,role,is_virtual,created_at) "
                    "VALUES(?,?,?,?,?,0,?)", (ledger_id, u["id"], u["username"], name, member_role, now_ts),
                )
            elif existing_part["user_id"] != u["id"]:
                if existing_part["user_id"] is not None or existing_part["is_virtual"] or book["owner_id"] != uid:
                    raise HTTPException(409, "This participant key is already in use.")
                db.execute(
                    "UPDATE ledger_participants SET user_id=?,display_name=?,role=? WHERE ledger_id=? AND member_key=?",
                    (u["id"], name, member_role, ledger_id, u["username"]),
                )
            elif existing_part["role"] != member_role:
                raise HTTPException(409, "ledger participants changed")
            res = {"member_key": u["username"], "display_name": u["display_name"] or u["username"], "is_virtual": False}
        else:
            dn = body.display_name.strip()
            if not dn:
                raise HTTPException(422, "provide username or display_name")
            if body.require_new:
                taken = db.execute("SELECT display_name,member_key FROM ledger_participants WHERE ledger_id=?",
                                   (ledger_id,)).fetchall()
                if any(_participant_name(dn) in (_participant_name(p["display_name"]), _participant_name(p["member_key"]))
                       for p in taken):
                    raise HTTPException(409, "choose a distinct participant name")
            ledger.freeze_implicit_shares(db, ledger_id)
            mk = ledger.make_member_key(dn, ledger.reserved_keys(db, ledger_id))
            db.execute(
                "INSERT INTO ledger_participants(ledger_id,user_id,member_key,display_name,role,is_virtual,created_at) "
                "VALUES(?,NULL,?,?,?,1,?)",
                (ledger_id, mk, dn, body.role, now_ts),
            )
            res = {"member_key": mk, "display_name": dn, "is_virtual": True}
        db.execute("UPDATE ledgers SET updated_at=? WHERE id=?", (now_ts, ledger_id))
    bump()
    return res


@app.delete("/api/ledgers/{ledger_id}/participants/{member_key}")
def remove_ledger_participant_api(ledger_id: int, member_key: str, ctx=Depends(auth),
                                  participant_id: int | None = None, members_version: str | None = None):
    uid = ctx["user"]["id"]
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        book = _need_ledger(db, ledger_id, uid, owner_only=True)
        if members_version is not None and members_version != book["members_version"]:
            raise HTTPException(409, "ledger participants changed")
        part = db.execute(
            "SELECT id,role,user_id FROM ledger_participants WHERE ledger_id=? AND member_key=?",
            (ledger_id, member_key),
        ).fetchone()
        # A name-based key may be reused after an uncharged guest is removed.
        if participant_id is not None and (not part or part["id"] != participant_id):
            raise HTTPException(409, "ledger participants changed")
        if not part:
            raise HTTPException(404, "participant not found")
        if part["role"] == "owner":
            raise HTTPException(409, "cannot remove ledger owner")
        if book["project_id"] is not None:
            project = _need_trip(db, book["project_id"], uid, write=True)
            if any(p["username"] == member_key for p in _trip_traveler_roster(db, book["project_id"], project)):
                raise HTTPException(409, "remove this person from the trip first")
        if ledger.debt.is_debt(book) and db.execute(
            "SELECT 1 FROM ledger_entries e WHERE e.ledger_id=? AND (payer_key=? OR EXISTS("
            "SELECT 1 FROM json_each(e.beneficiaries_json) WHERE value=?)) LIMIT 1", (ledger_id, member_key, member_key)
        ).fetchone():
            raise HTTPException(409, "this participant is referenced by debt records")
        ledger.freeze_implicit_shares(db, ledger_id)
        if part["user_id"] is not None:
            ledger.remember_identities(db, ledger_id, {member_key: part["user_id"]})
        db.execute("DELETE FROM ledger_participants WHERE ledger_id=? AND member_key=?", (ledger_id, member_key))
    bump()
    return {"ok": True}


@app.post("/api/ledgers/{ledger_id}/entries/receipt")
def ledger_entry_receipt(ledger_id: int, body: LedgerEntryCreate, ctx=Depends(auth)):
    uid = ctx["user"]["id"]
    if not body.request_id:
        raise HTTPException(422, "request_id required")
    with get_db() as db:
        db.execute("BEGIN")
        _need_ledger(db, ledger_id, uid, write=True)
        _, previous = _ledger_write_receipt(db, ledger_id, uid, body)
        return {"id": previous["id"] if previous else None}


@app.post("/api/ledgers/{ledger_id}/entries", status_code=201)
def add_ledger_entry_api(ledger_id: int, body: LedgerEntryCreate, ctx=Depends(auth)):
    user = ctx["user"]
    uid = user["id"]
    today_str = _today(user)
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        lrow = _need_ledger(db, ledger_id, uid, write=True)
        res = _insert_ledger_entry(
            db, lrow, body,
            creator_uid=uid,
            creator_label=user["display_name"] or user["username"],
            default_payer_key=user["username"],
            today_str=today_str,
        )
    bump()
    return res


class HistoryCursor(Body):
    spent_date: str = Field(max_length=10)
    id: int = Field(strict=True, gt=0, le=2**63 - 1)


class LedgerHistory(Body):
    query: str = Field(default="", max_length=300)
    category: LedgerCategory | Literal["all"] | None = None
    stage: Literal["all", "pending", "estimate", "itemizing"] = "all"
    before: HistoryCursor | None = None
    limit: int = Field(default=50, strict=True, ge=1, le=100)
    version: str | None = Field(default=None, pattern="^[0-9a-f]{64}$")


@app.post("/api/ledgers/{ledger_id}/history")
def ledger_history_api(ledger_id: int, body: LedgerHistory, response: Response, ctx=Depends(auth)):
    response.headers["Cache-Control"] = "private, no-store"
    uid = ctx["user"]["id"]
    with get_db() as db:
        db.execute("BEGIN")
        book = _need_ledger(db, ledger_id, uid)
        people = ledger_history.roster(db, ledger_id)
        version = ledger_history.version(book, people, uid)
        if body.version and body.version != version:
            raise HTTPException(409, "Ledger history changed. Refresh before loading more.")
        return {"version": version, **ledger_history.page(db, book, people, uid, body)}


def _ledger_entry_detail(db, book, entry_id: int, uid: int) -> dict:
    people = ledger_history.roster(db, book["id"])
    entry = ledger_history.details(db, book, people, uid, [entry_id]).get(entry_id)
    if entry is None:
        raise HTTPException(404, "entry not found")
    return entry


@app.get("/api/ledgers/{ledger_id}/entries/{entry_id}")
def get_ledger_entry_api(ledger_id: int, entry_id: int, response: Response, ctx: Annotated[dict, Depends(auth)]):
    response.headers["Cache-Control"] = "private, no-store"
    uid = ctx["user"]["id"]
    with get_db() as db:
        db.execute("BEGIN")
        return _ledger_entry_detail(db, _need_ledger(db, ledger_id, uid), entry_id, uid)


@app.patch("/api/ledgers/{ledger_id}/entries/{entry_id}")
def edit_ledger_entry_api(ledger_id: int, entry_id: int, body: LedgerEntryPatch, ctx: Annotated[dict, Depends(auth)]):
    uid = ctx["user"]["id"]
    changes = body.model_dump(exclude_unset=True, exclude={"base_version"})
    if not changes or any(v is None for v in changes.values()):
        raise HTTPException(422, "Supply non-null expense changes.")
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        book = _need_ledger(db, ledger_id, uid, write=True)
        row = db.execute("SELECT * FROM ledger_entries WHERE ledger_id=? AND id=?", (ledger_id, entry_id)).fetchone()
        if not row:
            raise HTTPException(404, "entry not found")
        if uid not in (book["owner_id"], row["created_by_user_id"]):
            raise HTTPException(403, "Only the creator or book owner may edit this expense.")
        current = _ledger_entry_detail(db, book, entry_id, uid)
        if not current["can_edit"]:
            raise HTTPException(409, "Refunds, refunded expenses, settlements and debt records cannot be edited.")
        if current["version"] != body.base_version:
            raise HTTPException(409, "Expense changed. Refresh and review the latest details.")
        try:
            ledger.edit_expense(db, book, dict(row), changes)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from None
        updated = db.execute("SELECT * FROM ledger_entries WHERE id=?", (entry_id,)).fetchone()
        try:
            ledger.sync_ledger_entry_to_trip_expense(db, book, updated, row["created_by_user_id"])
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from None
        detail = _ledger_entry_detail(db, book, entry_id, uid)
    bump()
    return detail


class LedgerRefund(ReceiptedCreate):
    amount: float = Field(gt=0, allow_inf_nan=False)
    refunded: float = Field(ge=0, default=0, allow_inf_nan=False)
    base_version: str | None = Field(default=None, pattern="^[a-f0-9]{64}$")


@app.post("/api/ledgers/{ledger_id}/entries/{entry_id}/refund", status_code=201)
def record_refund(ledger_id: int, entry_id: int, body: LedgerRefund, ctx=Depends(auth)):
    return _record_refund(ledger_id, entry_id, body, ctx, check_only=False)


@app.post("/api/ledgers/{ledger_id}/entries/{entry_id}/refund/receipt")
def refund_receipt(ledger_id: int, entry_id: int, body: LedgerRefund, ctx=Depends(auth)):
    return _record_refund(ledger_id, entry_id, body, ctx, check_only=True)


def _record_refund(ledger_id, entry_id, body, ctx, *, check_only):
    """Local reversal only. Keep the original FX rate, payer and split weights."""
    user = ctx["user"]
    uid = user["id"]
    if round(body.amount, 2) != body.amount:
        raise HTTPException(422, "Use up to two decimals.")
    with get_db() as db:
        db.execute("BEGIN" if check_only else "BEGIN IMMEDIATE")
        book = _need_ledger(db, ledger_id, uid, write=True)
        original = db.execute("SELECT * FROM ledger_entries WHERE ledger_id=? AND id=?", (ledger_id, entry_id)).fetchone()
        if not original:
            raise HTTPException(404, "Expense not found")
        if uid not in (book["owner_id"], original["created_by_user_id"]):
            raise HTTPException(403, "Only the creator or book owner may record a refund.")
        # A successful refund changes its own source version and balance. Check
        # the exact receipt first, but only after rechecking current access.
        receipt = _CreationReceipt(db, uid, "refund", entry_id, body, check_only)
        if receipt.record_id is not None:
            return {"id": receipt.record_id, "refund_of": entry_id, "refunded": round(body.refunded + body.amount, 2)}
        if check_only:
            return {"id": None}
        if original["stage"] != "posted" or original["allocation_pending"]:
            raise HTTPException(409, "Confirm the expense, items and member shares before recording refunds.")
        if ledger.debt.is_debt(book) or original["entry_type"] != "expense" or original["amount"] <= 0 or original["refund_of"]:
            raise HTTPException(422, "Choose an original expense.")
        if body.base_version and body.base_version != _ledger_entry_detail(db, book, entry_id, uid)["version"]:
            raise HTTPException(409, "Expense changed. Check the latest amount and shares before refunding.")
        returned, returned_base = db.execute(
            "SELECT ROUND(-COALESCE(SUM(amount),0),2), ROUND(-COALESCE(SUM(amount_base),0),2) "
            "FROM ledger_entries WHERE ledger_id=? AND refund_of=?", (ledger_id, entry_id)
        ).fetchone()
        if returned != body.refunded:
            raise HTTPException(409, "Refunds changed. Refresh to see the remaining amount.")
        total = round(returned + body.amount, 2)
        if total > original["amount"]:
            raise HTTPException(422, "Refund exceeds remaining amount.")
        # Round the cumulative credit so the last partial refund clears residual cents.
        credit = ledger.cumulative_refund(original, total)
        refund_id = db.execute(
            """INSERT INTO ledger_entries(ledger_id,entry_type,payer_key,amount,currency,fx_rate_to_base,
               amount_base,category,split_mode,splits_json,beneficiaries_json,title_zh,title_en,note,
               spent_date,created_by_user_id,created_by_label,created_at,refund_of)
               SELECT ledger_id,'expense',payer_key,?,currency,fx_rate_to_base,?,
               category,split_mode,splits_json,beneficiaries_json,'退款 · '||title_zh,'Refund · '||title_en,'',
               ?,?,?,unixepoch(),id FROM ledger_entries WHERE id=?""",
            (-body.amount, round(returned_base-credit, 2), _today(user), uid, user["display_name"], entry_id),
        ).lastrowid
        row = db.execute("SELECT * FROM ledger_entries WHERE id=?", (refund_id,)).fetchone()
        ledger.sync_ledger_entry_to_trip_expense(db, book, row, uid)
        receipt.save(db, refund_id)
        db.execute("UPDATE ledgers SET updated_at=unixepoch() WHERE id=?", (ledger_id,))
    bump()
    return {"id": refund_id, "refund_of": entry_id, "refunded": total}


@app.delete("/api/ledgers/{ledger_id}/entries/{entry_id}")
def delete_ledger_entry_api(ledger_id: int, entry_id: int, ctx: Annotated[dict, Depends(auth)],
                            version: str | None = None):
    uid = ctx["user"]["id"]
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        lrow = _need_ledger(db, ledger_id, uid, write=True)
        entry = db.execute("SELECT * FROM ledger_entries WHERE id=? AND ledger_id=?", (entry_id, ledger_id)).fetchone()
        if not entry:
            raise HTTPException(404, "entry not found")
        if int(lrow["owner_id"]) != int(uid) and entry["created_by_user_id"] != uid:
            raise HTTPException(403, "cannot delete another member's entry")
        if version is not None or entry["stage"] == "estimate" or entry["estimated_amount"] is not None:
            if not version or version != _ledger_entry_detail(db, lrow, entry_id, uid)["version"]:
                raise HTTPException(409, "Expense changed. Refresh before deleting.")
        if ledger.debt.is_debt(lrow):
            ledger.debt.check_change(db, ledger_id, excluding=entry_id)
        if db.execute("SELECT 1 FROM ledger_entries WHERE refund_of=?", (entry_id,)).fetchone():
            raise HTTPException(409, "Remove the linked refunds first.")
        snapshot = {"entry": trash.snapshot_entry(db, entry), "base_currency": lrow["base_currency"],
                    "debt_entry": ledger.debt.is_debt(lrow)}
        if snapshot["debt_entry"]:
            snapshot["parties"] = ledger.debt.party_identities(db, ledger_id, entry)
        elif entry["entry_type"] == "settlement":
            snapshot["settlement_capacity"] = trash.settlement_capacity(db, lrow, entry)
        if entry["source_trip_expense_id"]:
            mirror = db.execute("SELECT * FROM trip_expenses WHERE project_id=? AND id=?",
                                (lrow["project_id"], entry["source_trip_expense_id"])).fetchone()
            if not mirror:
                raise HTTPException(409, "The linked trip changed.")
            snapshot["trip_expense"] = dict(mirror)
        if entry["refund_of"]:
            parent = db.execute("SELECT edit_revision FROM ledger_entries WHERE id=? AND ledger_id=?",
                                (entry["refund_of"], ledger_id)).fetchone()
            snapshot["refund_parent_revision"] = parent["edit_revision"] if parent else None
        trash_id = trash.archive_item(
            db, user_id=uid, cabin="ledger", entity_kind="ledger_entry", original_id=entry_id,
            title_zh=entry["title_zh"], title_en=entry["title_en"],
            subtitle_zh=f"{entry['currency']} {entry['amount']}",
            subtitle_en=f"{entry['currency']} {entry['amount']}",
            payload=snapshot,
        )
        ledger.delete_ledger_entry_from_trip_expense(db, entry)
        db.execute("DELETE FROM ledger_entries WHERE id=?", (entry_id,))
        if entry["refund_of"]:
            trash.reconcile_refund_credits(db, ledger_id, entry["refund_of"])
    bump()
    return {"ok": True, "trash_id": trash_id}


@app.post("/api/ledgers/{ledger_id}/parse")
def parse_ledger_entry_api(ledger_id: int, body: LedgerParseReq, ctx=Depends(auth)):
    user = ctx["user"]
    uid = user["id"]
    today_str = _today(user)
    if not body.text.strip() and not body.image_data_url.strip():
        raise HTTPException(422, "provide text or image")
    with get_db() as db:
        db.execute("BEGIN")
        lrow = _need_ledger(db, ledger_id, uid, write=True)
        parts = ledger.active_participants(db, ledger_id)
        agent = db.execute("SELECT * FROM personal_agents WHERE user_id=? AND slug='iggy'", (uid,)).fetchone()
    llm.reset_call_diagnostic()
    with get_db() as db:
        live = llm.try_live_ledger_parse(
            db, uid, agent,
            text=body.text, image_data_url=body.image_data_url,
            ledger_info=dict(lrow), participants=parts, today_str=today_str,
        )
        if live and live.get("draft"):
            llm.record_usage(db, uid, "iggy", live["model"], "ledger_parse",
                             live["prompt_tokens"], live["completion_tokens"], "Ledger smart parse",
                             receipt=live)
            return {"draft": live["draft"], "engine": llm.last_call_diagnostic()}
    if not body.text.strip():
        return {"draft": None, "engine": llm.last_call_diagnostic()}
    local = ledger.parse_ledger_text_local(body.text, lrow["base_currency"], parts, today_str, viewer_id=uid)
    return {"draft": local, "engine": llm.last_call_diagnostic()}


@app.get("/api/ledgers/{ledger_id}/export.csv")
def export_ledger_csv_api(ledger_id: int, ctx=Depends(auth)):
    user = ctx["user"]
    with get_db() as db:
        db.execute("BEGIN")
        lrow = _need_ledger(db, ledger_id, user["id"])
        rows = db.execute("SELECT * FROM ledger_entries WHERE ledger_id=? AND stage!='estimate' ORDER BY spent_date, id", (ledger_id,)).fetchall()
    stream = io.StringIO(newline="")
    writer = csv.writer(stream)
    debt_book = ledger.debt.is_debt(lrow)
    columns = ["Date", "Type", "Category", "Title", "Payer", "Amount", "Currency", "FX Rate", f"Base ({lrow['base_currency']})", "Split Mode"]
    writer.writerow(columns + (["Counterparty"] if debt_book else []))
    for row in rows:
        title = row["title_zh"] if user["locale"] == "zh" else row["title_en"]
        if unicodedata.normalize("NFKC", title).lstrip().startswith(("=", "+", "-", "@")):
            title = "'" + title
        writer.writerow((
            row["spent_date"], ({"expense": "advance", "settlement": "repayment"}[row["entry_type"]] if debt_book else row["entry_type"]),
            row["category"], title, row["payer_key"],
            row["amount"], row["currency"], row["fx_rate_to_base"], row["amount_base"],
            "pending" if row["allocation_pending"] else row["split_mode"],
            *((json.loads(row["beneficiaries_json"])[0],) if debt_book else ()),
        ))
    return Response(stream.getvalue(), media_type="text/csv", headers={
        "Content-Disposition": f'attachment; filename="orbit-ledger-{ledger_id}.csv"',
        "Cache-Control": "no-store",
    })


@app.post("/api/ledgers/fx/refresh")
def refresh_fx_rates_api(ctx=Depends(auth)):
    # A slow external lookup must not hold the SQLite writer lock.
    # The cache upsert starts its own transaction only if the fetch succeeds.
    with get_db() as db:
        rates, source, updated_at = ledger.get_fx_to_cny(db, force_refresh=True)
    if source == "live":
        bump()
    return {"rates": rates, "source": source, "updated_at": updated_at}


@app.post("/api/audio/transcribe")
def transcribe_audio_api(body: AudioTranscribeReq, ctx=Depends(auth)):
    uid = ctx["user"]["id"]
    raw_b64 = body.audio_base64.strip()
    if "," in raw_b64 and raw_b64.startswith("data:"):
        raw_b64 = raw_b64.split(",", 1)[1]
    try:
        audio_bytes = base64.b64decode(raw_b64, validate=True)
    except (ValueError, binascii.Error) as exc:
        raise HTTPException(422, "invalid base64 audio payload") from exc
    if not audio_bytes or len(audio_bytes) > 10 * 1024 * 1024:
        raise HTTPException(422, "audio payload must be between 1 byte and 10 MB")
    llm.reset_call_diagnostic()
    with get_db() as db:
        result = llm.transcribe_audio(
            db, uid,
            audio_bytes=audio_bytes,
            filename=body.filename or "voice.webm",
            mime_type=body.mime_type or "audio/webm",
            locale=body.locale or ctx["user"]["locale"],
            context_hint=body.context_hint,
        )
    if result.get("error"):
        status_code = 503 if result["error"] in ("no_api_key", "global_budget_cap") else 502
        raise HTTPException(status_code, f"transcription unavailable: {result['error']}")
    return {
        "text": result["text"],
        "model": result["model"],
        "engine": llm.last_call_diagnostic(),
    }


def _public_ledger_row(db, token: str):
    row = db.execute("SELECT * FROM ledgers WHERE share_token=? AND share_enabled=1", (token,)).fetchone()
    if not row:
        raise HTTPException(404, "shared ledger not found", headers=PUBLIC_LINK_HEADERS)
    return row


def _check_public_ledger_passcode(row, token: str, request: Request) -> bool:
    if not row["share_passcode_hash"]:
        return True
    supplied = (request.headers.get("x-ledger-passcode") or "").strip()
    if not supplied:
        return False
    if not verify_password(supplied, row["share_passcode_hash"]):
        if throttled(f"ledger-pin:{token}", limit=8, window=60):
            raise HTTPException(429, "too many attempts", headers=PUBLIC_LINK_HEADERS)
        raise HTTPException(401, "invalid passcode", headers=PUBLIC_LINK_HEADERS)
    return True


@app.get("/api/public/ledger/{token}")
def public_ledger_view(token: str, request: Request):
    with get_db() as db:
        # Read link access, the public list and any receipt from one snapshot.
        db.execute("BEGIN")
        row = _public_ledger_row(db, token)
        if not _check_public_ledger_passcode(row, token, request):
            return JSONResponse({"locked": True}, headers=PUBLIC_LINK_HEADERS)
        parts = ledger.active_participants(db, row["id"])
        entries = [dict(e) for e in db.execute(
            "SELECT * FROM ledger_entries WHERE ledger_id=? AND stage!='estimate' ORDER BY spent_date DESC, id DESC",
            (row["id"],),
        ).fetchall()]
        fx_map, fx_source, fx_updated_at = ledger.get_fx_to_cny(db)
        summary = ledger.summarize_ledger(row, parts, entries, viewer_uid=None)
        confirmed = None
        check = request.headers.get("X-Orbit-Check-Request", "")
        if re.fullmatch(r"[a-zA-Z0-9-]{16,64}", check):
            key = _guest_ledger_request_key(token, check)
            confirmed = next((e["id"] for e in entries[:guest_ledger.VISIBLE_LIMIT]
                              if e["created_by_user_id"] is None and e["request_id"] == key), None)
        summary = guest_ledger.payload(summary, token, confirmed, ledger_reports.account_keys(db, row["id"]))
        if confirmed is not None:
            guest_ledger.bind_original_payer(db, row, summary, confirmed, key)
        summary["fx_rates"] = {"rates": fx_map, "source": fx_source, "updated_at": fx_updated_at}
    return JSONResponse(summary, headers=PUBLIC_LINK_HEADERS)


@app.post("/api/public/ledger/{token}/entries", status_code=201)
def public_ledger_add_entry(token: str, body: LedgerEntryCreate, request: Request):
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        row = _public_ledger_row(db, token)
        if not _check_public_ledger_passcode(row, token, request):
            raise HTTPException(401, "passcode required", headers=PUBLIC_LINK_HEADERS)
        if not ledger.debt.guest_can_write(row):
            raise HTTPException(403, "guest editing disabled", headers=PUBLIC_LINK_HEADERS)
        if throttled(f"ledger-write:{token}", limit=20, window=60):
            raise HTTPException(429, "too many attempts", headers=PUBLIC_LINK_HEADERS)
        if (body.entry_type != "expense" or body.note or body.stage != "posted"
                or body.items or body.allocation_pending or body.debt_context or body.participant_ids is not None
                or body.settle_suggestion or body.settlement_version):
            raise HTTPException(422, "Guests can only add actual expenses.", headers=PUBLIC_LINK_HEADERS)
        guest_label = body.guest_name.strip() or body.payer_key.strip() or "Guest"
        # Guest forms initially send a display name. Only a subsequent write
        # supplies the confirmed payer reference. Decide before resolving it.
        new_guest = bool(body.guest_name.strip()) and body.payer_key.strip() in ("", body.guest_name.strip())
        try:
            body = guest_ledger.resolve_entry(db, row, body)
        except ValueError as exc:
            raise HTTPException(422, str(exc), headers=PUBLIC_LINK_HEADERS) from None
        res = _insert_ledger_entry(
            db, row, body,
            creator_uid=None,
            new_guest=new_guest,
            creator_label=guest_label,
            default_payer_key=body.payer_key.strip(),
            today_str=guest_ledger.default_day(db, row),
        )
        if body.request_id:
            guest_ledger.bind_original_payer(db, row, res, res["id"], _guest_ledger_request_key(token, body.request_id))
    bump()
    return JSONResponse(res, status_code=201, headers=PUBLIC_LINK_HEADERS)


@app.post("/api/public/ledger/{token}/parse")
def public_ledger_parse(token: str, body: LedgerParseReq, request: Request):
    with get_db() as db:
        row = _public_ledger_row(db, token)
        if not _check_public_ledger_passcode(row, token, request):
            raise HTTPException(401, "passcode required", headers=PUBLIC_LINK_HEADERS)
        if not ledger.debt.guest_can_write(row):
            raise HTTPException(403, "guest editing disabled", headers=PUBLIC_LINK_HEADERS)
        if throttled(f"ledger-parse:{token}", limit=12, window=60):
            raise HTTPException(429, "too many attempts", headers=PUBLIC_LINK_HEADERS)
        participants = ledger.active_participants(db, row["id"])
        names = ledger_reports.public_participant_names(participants, {}, ledger_reports.account_keys(db, row["id"]))
        parts = [{"display_name": names[p["member_key"]], "member_key": guest_ledger.member_ref(token, p)}
                 for p in participants]
        today_str = guest_ledger.default_day(db, row)
    local = guest_ledger.parse_text(body.text, row["base_currency"], parts, today_str)
    return JSONResponse({"draft": local}, headers=PUBLIC_LINK_HEADERS)


# ---- work milestones, health updates & public project portal ----
@app.post("/api/projects/{project_id}/milestones", status_code=201)
def create_milestone_api(project_id: int, body: MilestoneCreate, ctx=Depends(auth)):
    uid = ctx["user"]["id"]
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        _need_role(db, project_id, uid, write=True)
        nxt = db.execute("SELECT COALESCE(MAX(sort_order), 0) + 1 FROM project_milestones WHERE project_id=?", (project_id,)).fetchone()[0]
        mid = db.execute(
            "INSERT INTO project_milestones(project_id,title_zh,title_en,description_zh,description_en,target_date,sort_order,created_at) VALUES(?,?,?,?,?,?,?,?)",
            (project_id, body.title, body.title, body.description, body.description, body.target_date, int(nxt), int(time.time())),
        ).lastrowid
    bump()
    return {"id": int(mid)}


@app.patch("/api/projects/{project_id}/milestones/{milestone_id}")
def patch_milestone_api(project_id: int, milestone_id: int, body: MilestonePatch, ctx=Depends(auth)):
    uid = ctx["user"]["id"]
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        _need_role(db, project_id, uid, write=True)
        row = db.execute("SELECT * FROM project_milestones WHERE id=? AND project_id=?", (milestone_id, project_id)).fetchone()
        if not row:
            raise HTTPException(404, "milestone not found")
        changes = {}
        if body.title is not None:
            changes["title_zh"] = changes["title_en"] = body.title
        if body.description is not None:
            changes["description_zh"] = changes["description_en"] = body.description
        if body.target_date is not None:
            changes["target_date"] = body.target_date
        if body.sort_order is not None:
            changes["sort_order"] = body.sort_order
        if changes:
            sql = ", ".join(f"{k}=?" for k in changes)
            db.execute(f"UPDATE project_milestones SET {sql} WHERE id=?", (*changes.values(), milestone_id))
    if changes:
        bump()
    return {"ok": True}


@app.delete("/api/projects/{project_id}/milestones/{milestone_id}")
def delete_milestone_api(project_id: int, milestone_id: int, ctx=Depends(auth)):
    uid = ctx["user"]["id"]
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        _need_role(db, project_id, uid, write=True)
        row = db.execute("SELECT * FROM project_milestones WHERE id=? AND project_id=?", (milestone_id, project_id)).fetchone()
        if not row:
            raise HTTPException(404, "milestone not found")
        tids = [r["id"] for r in db.execute("SELECT id FROM tasks WHERE project_id=? AND milestone_id=?", (project_id, milestone_id)).fetchall()]
        trash_id = trash.archive_item(
            db, user_id=uid, cabin="work", entity_kind="milestone", original_id=milestone_id,
            title_zh=row["title_zh"], title_en=row["title_en"],
            subtitle_zh=row["target_date"] or f"{len(tids)} 个关联任务",
            subtitle_en=row["target_date"] or f"{len(tids)} linked tasks",
            payload={"milestone": dict(row), "task_ids": tids},
        )
        db.execute("UPDATE tasks SET milestone_id=NULL WHERE project_id=? AND milestone_id=?", (project_id, milestone_id))
        db.execute("DELETE FROM project_milestones WHERE id=?", (milestone_id,))
    bump()
    return {"ok": True, "trash_id": trash_id}


@app.post("/api/projects/{project_id}/updates", status_code=201)
def create_project_update_api(project_id: int, body: ProjectUpdateCreate, ctx=Depends(auth)):
    user = ctx["user"]
    uid = user["id"]
    now_ts = int(time.time())
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        _need_role(db, project_id, uid, write=True)
        uid_row = db.execute(
            "INSERT INTO project_updates(project_id,author_id,author_name,health,body,created_at) VALUES(?,?,?,?,?,?)",
            (project_id, uid, user["display_name"] or user["username"], body.health, body.body, now_ts),
        ).lastrowid
        db.execute("UPDATE projects SET health=?, updated_at=? WHERE id=?", (body.health, now_ts, project_id))
    bump()
    return {"id": int(uid_row), "health": body.health, "body": body.body, "created_at": now_ts}


@app.put("/api/projects/{project_id}/share")
def update_project_share_api(project_id: int, body: ProjectSharePatch, ctx=Depends(auth)):
    uid = ctx["user"]["id"]
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        if _need_role(db, project_id, uid, write=True) != "owner":
            raise HTTPException(403, "only the project owner can configure sharing")
        current = db.execute("SELECT * FROM projects WHERE id=? AND domain='work'", (project_id,)).fetchone()
        if not current:
            raise HTTPException(404, "project not found")
        if body.expected_version is not None and body.expected_version != work.share_config(current)["version"]:
            raise HTTPException(412, "setting changed")
        changes: dict[str, object] = {}
        if body.enabled is not None:
            changes["share_enabled"] = int(body.enabled)
        if body.show_backlog is not None:
            changes["share_show_backlog"] = int(body.show_backlog)
        if body.show_comments is not None:
            changes["share_show_comments"] = int(body.show_comments)
        if body.show_metrics is not None:
            changes["share_show_metrics"] = int(body.show_metrics)
        if body.clear_passcode:
            changes["share_passcode_hash"] = ""
        elif body.passcode is not None and body.passcode.strip():
            changes["share_passcode_hash"] = hash_password(body.passcode.strip())
        # Retire old URLs on disable and on reopening legacy disabled links.
        if (body.regenerate_token or not current["share_token"] or
                (body.enabled is not None and body.enabled != bool(current["share_enabled"]))):
            changes["share_token"] = secrets.token_urlsafe(14)
        if changes:
            changes["updated_at"] = int(time.time())
            sql = ", ".join(f"{k}=?" for k in changes)
            db.execute(f"UPDATE projects SET {sql} WHERE id=?", (*changes.values(), project_id))
        row = db.execute("SELECT * FROM projects WHERE id=?", (project_id,)).fetchone()
    bump()
    return work.share_config(row)


@app.get("/api/public/project/{token}")
def public_project_portal_api(token: str, request: Request):
    passcode = (request.headers.get("X-Orbit-Project-Code") or "").strip()
    today_iso = date.today().isoformat()
    with get_db() as db:
        status_code, payload = work.build_public_project_portal(db, token, passcode, today_iso)
    if status_code != 200:
        raise HTTPException(status_code, payload.get("detail", "error"))
    return JSONResponse(payload, headers=PUBLIC_LINK_HEADERS)


# ---- universal 30-day trash / recycle bin ----
@app.get("/api/trash")
def list_trash_api(cabin: str | None = None, ctx=Depends(auth)):
    if cabin is not None and cabin not in trash.VALID_CABINS:
        raise HTTPException(422, "invalid cabin")
    uid = ctx["user"]["id"]
    with get_db() as db:
        return trash.list_trash(db, uid, cabin=cabin)


class TrashRestoreRequest(Body):
    base_version: str | None = Field(default=None, pattern="^[a-f0-9]{64}$")
    allow_partial: bool = Field(default=False, strict=True)


@app.get("/api/trash/{trash_id}/preview")
def preview_trash_api(trash_id: int, ctx=Depends(auth)):
    with get_db() as db:
        db.execute("BEGIN")
        try:
            preview = trash.preview_trash_item(db, ctx["user"]["id"], trash_id)
        except KeyError as exc:
            raise HTTPException(404, "trash item not found") from exc
    return JSONResponse(preview, headers={"Cache-Control": "private, no-store"})


@app.post("/api/trash/{trash_id}/restore")
def restore_trash_api(trash_id: int, body: TrashRestoreRequest | None = None, ctx=Depends(auth)):
    uid = ctx["user"]["id"]
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        try:
            res = trash.restore_trash_item(db, uid, trash_id, body.base_version if body else None,
                                           allow_partial=body.allow_partial if body else False)
        except KeyError as exc:
            raise HTTPException(404, "trash item not found") from exc
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc
    bump()
    return res


@contextmanager
def _trash_change(expected):
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        try:
            yield db
        except trash.ReviewChanged as exc:
            raise HTTPException(412 if expected else 428, "review current trash") from exc


@app.delete("/api/trash/{trash_id}")
def delete_trash_item_api(trash_id: int, ctx=Depends(auth), x_orbit_expected: str | None = Header(default=None)):
    uid = ctx["user"]["id"]
    with _trash_change(x_orbit_expected) as db:
        if not trash.delete_trash_item(db, uid, trash_id, expected=x_orbit_expected):
            raise HTTPException(404, "trash item not found")
    bump()
    return {"ok": True}


@app.delete("/api/trash")
def empty_trash_api(cabin: str | None = None, ctx=Depends(auth), x_orbit_expected: str | None = Header(default=None)):
    uid = ctx["user"]["id"]
    if cabin is not None and cabin not in trash.VALID_CABINS:
        raise HTTPException(422, "invalid cabin")
    with _trash_change(x_orbit_expected) as db:
        removed = trash.empty_trash(db, uid, cabin=cabin, expected=x_orbit_expected)
    bump()
    return {"ok": True, "removed": removed}


@app.patch("/api/trash/settings")
def update_trash_settings_api(body: TrashSettingsPatch, ctx=Depends(auth),
                              x_orbit_expected: str | None = Header(default=None)):
    uid = ctx["user"]["id"]
    with _trash_change(x_orbit_expected) as db:
        summary = trash.update_retention(db, uid, body.retention_days, expected=x_orbit_expected)
    bump()
    return summary


# ---- live sync ----
@app.get("/api/events/stream")
async def events(request: Request, ctx=Depends(auth)):
    def session_active():
        try:
            with get_db() as db:
                return _session(request, db)["user_id"] == ctx["user"]["id"]
        except HTTPException:
            return False

    async def gen():
        last = -1
        last_bundle = -1
        next_check = time.monotonic() + 20
        while not await request.is_disconnected():
            index = config.WEB_DIST / "index.html"
            bundle = index.stat().st_mtime_ns if index.is_file() else 0
            # Comment-only pings are invisible to EventSource. Repeat the
            # lightweight revision occasionally so a stalled stream is detectable.
            check = time.monotonic() >= next_check
            if check:
                if not await asyncio.to_thread(session_active):
                    return
                next_check = time.monotonic() + 20
            if check or _revision["n"] != last or bundle != last_bundle:
                last = _revision["n"]
                last_bundle = bundle
                yield f"data: {json.dumps({'revision': last, 'bundle': bundle, 'heartbeat': True})}\n\n"
            await asyncio.sleep(2)
    return StreamingResponse(gen(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})


app.include_router(ops.router)
google_link.install(app, auth)
orbit_call.install(app, auth)
trip_watch.install(app, auth)
ledger_reports.install(app, auth, _need_ledger, _ledger_summary, PUBLIC_LINK_HEADERS)


# ---- connections cabin (联络舱: bidirectional friends, invite links & external network contacts) ----

class FriendRequestCreate(Body):
    username: str = Field(min_length=2, max_length=40)
    note: str = Field(default="", max_length=200)
    circle: str = Field(default="friend", pattern="^(inner|friend|travel|work|external)$")


class FriendRequestDecision(Body):
    action: Literal["accept", "decline"]


class ContactRevision(Body):
    expected_version: str | None = Field(default=None, min_length=1, max_length=64)


class FriendMetaPatch(ContactRevision):
    alias: str | None = Field(default=None, max_length=80)
    circle: str | None = Field(default=None, pattern="^(inner|friend|travel|work|external)$")
    role_title: str | None = Field(default=None, max_length=80)
    contact_hint: str | None = Field(default=None, max_length=120)
    important_date: str | None = Field(default=None, max_length=20)
    preferences: str | None = Field(default=None, max_length=240)
    notes: str | None = Field(default=None, max_length=1000)


class ExternalContactCreate(ReceiptedCreate):
    display_name: str = Field(min_length=1, max_length=80)
    handle: str = Field(default="", max_length=48)
    circle: str = Field(default="friend", pattern="^(inner|friend|travel|work|external)$")
    role_title: str = Field(default="", max_length=80)
    timezone: str = Field(default="Asia/Shanghai")
    contact_hint: str = Field(default="", max_length=120)
    important_date: str = Field(default="", max_length=20)
    preferences: str = Field(default="", max_length=240)
    notes: str = Field(default="", max_length=1000)

    _check_tz = field_validator("timezone")(_tz)


class ExternalContactPatch(ContactRevision):
    display_name: str | None = Field(default=None, min_length=1, max_length=80)
    handle: str | None = Field(default=None, max_length=48)
    circle: str | None = Field(default=None, pattern="^(inner|friend|travel|work|external)$")
    role_title: str | None = Field(default=None, max_length=80)
    timezone: str | None = None
    contact_hint: str | None = Field(default=None, max_length=120)
    important_date: str | None = Field(default=None, max_length=20)
    preferences: str | None = Field(default=None, max_length=240)
    notes: str | None = Field(default=None, max_length=1000)

    @field_validator("timezone")
    @classmethod
    def check_opt_tz(cls, value):
        return _tz(value) if value is not None else value


class ExternalContactBindReq(ContactRevision):
    username: str = Field(min_length=2, max_length=40)


class FriendLinkPatchReq(Body):
    enabled: bool | None = None
    rotate_token: bool = False


class FriendInviteBundleReq(ContactRevision):
    contact_id: int | None = None
    include_signup_code: bool = False


class PublicFriendConnectReq(Body):
    bind_token: str = Field(default="", max_length=64)


@app.post("/api/connections/requests", status_code=201)
def create_friend_request(body: FriendRequestCreate, ctx=Depends(auth)):
    user = ctx["user"]
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        try:
            res = connections.send_friend_request(db, user, body.username, note=body.note, circle=body.circle)
        except LookupError as exc:
            raise HTTPException(404, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
    bump()
    return res


@app.post("/api/connections/requests/{request_id}/decide")
def decide_friend_request(request_id: int, body: FriendRequestDecision, ctx=Depends(auth)):
    uid = ctx["user"]["id"]
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        try:
            if body.action == "accept":
                res = connections.accept_friend_request(db, uid, request_id)
            else:
                res = connections.decline_friend_request(db, uid, request_id)
        except LookupError as exc:
            raise HTTPException(404, str(exc)) from exc
        except PermissionError as exc:
            raise HTTPException(403, str(exc)) from exc
    bump()
    return res


@app.delete("/api/connections/friends/{friendship_id}")
def delete_friendship(friendship_id: int, revoke_calendar: bool = False,
                      expected_calendar: bool | None = None, expected_calendar_version: str | None = None,
                      ctx=Depends(auth)):
    uid = ctx["user"]["id"]
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        if expected_calendar_version is not None:
            grant = db.execute(
                "SELECT g.* FROM friendships f JOIN user_delegation_grants g "
                "ON g.host_user_id IN (f.requester_id,f.addressee_id) AND g.grantee_user_id IN (f.requester_id,f.addressee_id) "
                "WHERE f.id=? AND f.status='accepted' AND g.host_user_id=?",
                (friendship_id, uid),
            ).fetchone()
            _check_delegation_version(grant, expected_calendar_version)
        try:
            connections.remove_friendship(db, uid, friendship_id, revoke_calendar=revoke_calendar,
                                          expected_calendar=expected_calendar)
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc
        except LookupError as exc:
            raise HTTPException(404, str(exc)) from exc
        except PermissionError as exc:
            raise HTTPException(403, str(exc)) from exc
    bump()
    return {"ok": True}


@app.patch("/api/connections/friends/{friend_user_id}/meta")
def patch_friend_meta(friend_user_id: int, body: FriendMetaPatch, ctx=Depends(auth)):
    uid = ctx["user"]["id"]
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        pair = connections._find_friendship_pair(db, uid, friend_user_id)
        if not pair or pair["status"] != "accepted":
            raise HTTPException(404, "friendship not found")
        if body.expected_version is not None:
            profile = db.execute(
                "SELECT * FROM network_contacts WHERE owner_id=? AND linked_user_id=?", (uid, friend_user_id)
            ).fetchone()
            if body.expected_version != connections.profile_version(profile, int(pair["id"])):
                raise HTTPException(409, "contact changed")
        connections.upsert_friend_meta(
            db,
            uid,
            friend_user_id,
            alias=body.alias,
            circle=body.circle,
            role_title=body.role_title,
            contact_hint=body.contact_hint,
            important_date=body.important_date,
            preferences=body.preferences,
            notes=body.notes,
        )
    bump()
    return {"ok": True}


@app.post("/api/connections/contacts", status_code=201)
def create_network_contact(body: ExternalContactCreate, ctx=Depends(auth)):
    return _save_network_contact(body, ctx, False)


@app.post("/api/connections/contacts/receipt")
def contact_receipt(body: ExternalContactCreate, response: Response, ctx=Depends(auth)):
    response.headers["Cache-Control"] = "private, no-store"
    return _save_network_contact(body, ctx, True)


def _save_network_contact(body, ctx, check_only):
    uid = ctx["user"]["id"]
    with get_db() as db:
        db.execute("BEGIN" if check_only else "BEGIN IMMEDIATE")
        receipt = _CreationReceipt(db, uid, "contact", uid, body, check_only)
        if receipt.record_id:
            row = _current_contact(db, uid, receipt.record_id, None)
            return {"id": receipt.record_id, "contact": connections.serialize_external_contact(row, datetime.now(UTC))}
        if check_only:
            return None
        try:
            contact = connections.create_external_contact(
                db,
                uid,
                display_name=body.display_name,
                handle=body.handle,
                circle=body.circle,
                role_title=body.role_title,
                timezone=body.timezone,
                contact_hint=body.contact_hint,
                important_date=body.important_date,
                preferences=body.preferences,
                notes=body.notes,
            )
            receipt.save(db, contact["id"])
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
    bump()
    return {"id": contact["id"], "contact": contact}


def _current_contact(db, uid, contact_id, expected_version):
    row = db.execute(
        "SELECT * FROM network_contacts WHERE id=? AND owner_id=? AND linked_user_id IS NULL",
        (contact_id, uid),
    ).fetchone()
    if not row:
        raise HTTPException(404, "contact not found")
    if expected_version is not None and expected_version != connections.profile_version(row):
        raise HTTPException(409, "contact changed")
    return row


@app.patch("/api/connections/contacts/{contact_id}")
def patch_network_contact(contact_id: int, body: ExternalContactPatch, ctx=Depends(auth)):
    uid = ctx["user"]["id"]
    changes = body.model_dump(exclude_none=True, exclude={"expected_version"})
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        _current_contact(db, uid, contact_id, body.expected_version)
        try:
            contact = connections.update_external_contact(db, uid, contact_id, changes)
        except LookupError as exc:
            raise HTTPException(404, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
    bump()
    return {"contact": contact}


@app.delete("/api/connections/contacts/{contact_id}")
def delete_network_contact(contact_id: int, expected_version: str | None = None, ctx=Depends(auth)):
    uid = ctx["user"]["id"]
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        row = _current_contact(db, uid, contact_id, expected_version)
        trash_id = trash.archive_item(
            db,
            user_id=uid,
            cabin="connections",
            entity_kind="contact",
            original_id=contact_id,
            title_zh=row["display_name"],
            title_en=row["display_name"],
            subtitle_zh=f"{row['circle']} · {row['timezone']}",
            subtitle_en=f"{row['circle']} · {row['timezone']}",
            payload={"contact": dict(row)},
        )
        connections.retire_contact_invitations(db, row)
        db.execute("DELETE FROM network_contacts WHERE id=? AND owner_id=?", (contact_id, uid))
    bump()
    return {"ok": True, "trash_id": trash_id}


@app.post("/api/connections/contacts/{contact_id}/bind")
def bind_network_contact(contact_id: int, body: ExternalContactBindReq, ctx=Depends(auth)):
    user = ctx["user"]
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        _current_contact(db, user["id"], contact_id, body.expected_version)
        try:
            res = connections.bind_external_contact_to_user(db, user, contact_id, body.username)
        except LookupError as exc:
            raise HTTPException(404, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
    bump()
    return res


@app.patch("/api/connections/friend-link")
def patch_friend_link(body: FriendLinkPatchReq, ctx=Depends(auth)):
    uid = ctx["user"]["id"]
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        link = connections.update_friend_link(db, uid, enabled=body.enabled, rotate_token=body.rotate_token)
    bump()
    return {"friend_link": link}


@app.post("/api/connections/friend-link/invite-bundle")
def build_friend_invite_bundle(body: FriendInviteBundleReq, ctx=Depends(auth)):
    user = ctx["user"]
    uid = int(user["id"])
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        link = connections.ensure_friend_link(db, uid)
        if not link["enabled"]:
            raise HTTPException(409, "friend link disabled")
        params: list[tuple[str, str]] = [("friend", link["token"])]
        contact_name = ""
        if body.contact_id is not None:
            c_row = _current_contact(db, uid, body.contact_id, body.expected_version)
            if not c_row["bind_token"]:
                raise HTTPException(404, "contact unavailable")
            params.append(("bind", connections.contact_invite_token(db, c_row)))
            contact_name = c_row["display_name"]
        signup_code = ""
        if body.include_signup_code:
            try:
                signup_code = connections.create_signup_invite_for_friend(db, user, label=contact_name or "Friend link", contact_id=body.contact_id)
                params.append(("invite", signup_code))
            except PermissionError as exc:
                raise HTTPException(403, str(exc)) from exc
        qs = urllib.parse.urlencode(params)
    bump()
    return {"path": f"/?{qs}", "signup_code": signup_code}


@app.get("/api/public/friend/{token}")
def get_public_friend_info(token: str, bind: str = ""):
    if throttled(f"pub-friend:{token}", limit=30, window=60):
        raise HTTPException(429, "too many requests", headers=PUBLIC_LINK_HEADERS)
    with get_db() as db:
        db.execute("BEGIN")
        try:
            payload = connections.get_public_friend_link_info(db, token, bind_token=bind)
        except LookupError as exc:
            raise HTTPException(404, str(exc), headers=PUBLIC_LINK_HEADERS) from exc
    return JSONResponse(payload, headers=PUBLIC_LINK_HEADERS)


@app.post("/api/public/friend/{token}/connect")
def accept_public_friend_link(token: str, body: PublicFriendConnectReq, ctx=Depends(auth)):
    user = ctx["user"]
    if throttled(f"pub-friend-conn:{user['id']}", limit=20, window=60):
        raise HTTPException(429, "too many requests", headers=PUBLIC_LINK_HEADERS)
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        try:
            res = connections.connect_via_friend_token(db, user, token, bind_token=body.bind_token)
        except LookupError as exc:
            raise HTTPException(404, str(exc), headers=PUBLIC_LINK_HEADERS) from exc
        except ValueError as exc:
            raise HTTPException(422, str(exc), headers=PUBLIC_LINK_HEADERS) from exc
    bump()
    return JSONResponse(res, headers=PUBLIC_LINK_HEADERS)


_VALID_UI_BGS = {"#131917", "#101114", "#131312", "#faf8f3", "#fafafa", "#faf8f5"}


def _theme_bg_for(theme: str | None, skin: str | None, minimal_tone: str | None) -> str:
    is_dark = (theme or "dark") == "dark"
    if skin == "minimal":
        if minimal_tone == "stone":
            return "#131312" if is_dark else "#faf8f5"
        return "#101114" if is_dark else "#fafafa"
    return "#131917" if is_dark else "#faf8f3"


def _resolve_manifest_bg(request: Request) -> str:
    # A browser may fetch the manifest long after the tab that requested it
    # changed skin. Keep each tab's validated, non-identifying palette stable.
    requested = "#" + request.query_params.get("bg", "").lower()
    if requested in _VALID_UI_BGS:
        return requested
    raw_bg = urllib.parse.unquote(request.cookies.get("orbit_ui_bg") or "").strip().lower()
    if raw_bg in _VALID_UI_BGS:
        return raw_bg
    raw_sess = request.cookies.get(config.SESSION_COOKIE)
    if raw_sess:
        try:
            with get_db() as db:
                row = db.execute(
                    "SELECT u.theme, u.skin, u.minimal_tone FROM sessions s JOIN users u ON u.id=s.user_id "
                    "WHERE s.token_hash=? AND s.expires_at>? AND u.is_active=1",
                    (token_hash(raw_sess), int(time.time())),
                ).fetchone()
                if row:
                    keys = row.keys()
                    return _theme_bg_for(
                        row["theme"],
                        row["skin"] if "skin" in keys else "companion",
                        row["minimal_tone"] if "minimal_tone" in keys else "graphite",
                    )
        except Exception:
            pass
    return "#131917"


@app.get("/manifest.webmanifest", include_in_schema=False)
def dynamic_web_manifest(request: Request):
    manifest_file = config.WEB_DIST / "manifest.webmanifest"
    if not manifest_file.is_file():
        manifest_file = config.ROOT / "web" / "public" / "manifest.webmanifest"
    data = json.loads(manifest_file.read_text(encoding="utf-8"))
    bg = _resolve_manifest_bg(request)
    data["theme_color"] = bg
    data["background_color"] = bg
    if bg not in {"#131917", "#faf8f3"}:
        for entry in [data, *data.get("shortcuts", [])]:
            for icon in entry.get("icons", []):
                icon["src"] = icon["src"].replace("/icons/icon-", "/icons/dusk-icon-", 1)
    return JSONResponse(
        data,
        media_type="application/manifest+json",
        headers={"Cache-Control": "no-store, must-revalidate", "Vary": "Cookie"},
    )


# ---- SPA ----
if (config.WEB_DIST / "assets").is_dir():
    app.mount("/assets", BundleFiles(directory=config.WEB_DIST / "assets"), name="assets")


@app.get("/{path:path}", include_in_schema=False)
def spa(path: str, request: Request):
    if path.startswith("api/"):
        raise HTTPException(404, "not found")
    target = (config.WEB_DIST / path).resolve()
    if path and target.is_file() and config.WEB_DIST.resolve() in target.parents:
        return FileResponse(target)
    index = config.WEB_DIST / "index.html"
    if index.is_file():
        headers = PUBLIC_LINK_HEADERS if any(k in request.query_params for k in ("trip", "trip_coop", "trip_expenses", "meet", "portal", "ledger", "project", "friend")) else None
        return FileResponse(index, headers=headers)
    return JSONResponse({"detail": "frontend not built: run `npm run build` in web/"}, status_code=503)
