"""Orbit API: auth, areas (work / trips / life), triage, schedule, timezones, agents, chat, ICS, SSE."""

import asyncio
import base64
import binascii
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
import threading
import time
import unicodedata
import urllib.parse
import urllib.request
from contextlib import asynccontextmanager, contextmanager
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Annotated, Literal
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError, field_validator

from . import agent_brain, agent_documents, config, connections, heartbeat, ledger, llm, map_tiles, mascots, notify, ops, schedule, seed, timezones, trash, travel, trip_hub, webpush, work
from . import chat_vouchers, trip_calendar, trip_document_links as voucher_links, trip_locations, trip_notifications, trip_pass, trip_status
from .db import get_db, init_db
from . import resumable_upload
from . import personal_requests, trip_progress, assistant_queries, followups
from . import upload_trace, trip_changes
from . import google_link, ledger_reports, orbit_call, shared_skills, trip_watch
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


class ProjectCreate(Body):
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
    username: str = Field(min_length=2, max_length=40)
    role: str = Field(default="editor", pattern="^(editor|viewer)$")

    @field_validator("username")
    @classmethod
    def clean_user(cls, value: str) -> str:
        clean = value.strip().lstrip("@").strip().lower()
        if len(clean) < 2:
            raise ValueError("username too short")
        return clean


class TaskCreate(Body):
    project_id: int
    title: str = Field(min_length=1, max_length=120)
    priority: str = Field(default="P2", pattern="^P[012]$")
    milestone_id: int | None = None


class TaskPatch(Body):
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


class SubtaskCreate(Body):
    title: str = Field(min_length=1, max_length=120)


class SubtaskPatch(Body):
    title: str | None = Field(default=None, min_length=1, max_length=120)
    done: bool | None = None
    sort_order: int | None = Field(default=None, ge=0, le=1_000_000)


class TaskCommentCreate(Body):
    body: str = Field(min_length=1, max_length=4000)
    author_type: str = Field(default="user", pattern="^(user|agent)$")
    author_name: str = Field(default="", max_length=80)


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


class TripItemCreate(Body):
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
    day_offset: int | None = Field(default=None, ge=0, le=3)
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
    display_name: str = Field(min_length=1, max_length=48)
    handle: str = Field(default="", max_length=48)


_BOOKING_FILE_DATA_URL_RE = re.compile(
    r"^data:(?:image/(?:png|jpeg|jpg|webp)|application/pdf);base64,[A-Za-z0-9+/=]+$",
    re.ASCII,
)


class BookingParseReq(Body):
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


class BookingCommitReq(Body):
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
    origin_tz: str = Field(default="")
    dest_tz: str = Field(default="")
    day_offset: int = Field(default=0, ge=0, le=3)
    meta_zh: str = Field(default="", max_length=160)
    meta_en: str = Field(default="", max_length=160)
    vault_doc_id: str = Field(default="", max_length=64)
    travelers: list[str] | None = Field(default=None, max_length=16)

    @field_validator("origin_tz", "dest_tz")
    @classmethod
    def check_opt_tz(cls, value):
        if value and not timezones.valid_tz(value):
            raise ValueError("unknown timezone")
        return value

    _reject_estimate = field_validator("badge")(_check_booking_badge)


class TripDocMetadata(Body):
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


class TripDocUploadReq(TripFileContents, TripDocMetadata):
    pass


class TripVaultMetadata(TripDocMetadata):
    visibility: Literal["shared", "private"] | None = None
    transit_traveler: str | None = Field(default=None, max_length=32)


class TripVaultUploadReq(TripFileContents, TripVaultMetadata):
    pass


class TripDocPatchReq(Body):
    title: str | None = Field(default=None, min_length=1, max_length=120)
    doc_kind: str | None = Field(default=None, pattern="^(flight|train|hotel|ticket|visa|insurance|receipt|other)$")
    trip_item_id: int | None = None
    trip_item_ids: list[int] | None = Field(default=None, max_length=128)
    visibility: Literal["shared", "private"] | None = None


class TripMergeReq(Body):
    source_trip_id: int = Field(ge=1)
    stays_shared: bool = True
    delete_source: bool = True


class TripTodoCreateReq(Body):
    title: str = Field(min_length=1, max_length=160)
    stage: str = Field(default="pre_trip", pattern="^(pre_trip|booking|on_trip|return)$")
    assignee: str = Field(default="", max_length=60)
    due_date: str = Field(default="", pattern=r"^(\d{4}-\d{2}-\d{2})?$")
    note: str = Field(default="", max_length=400)
    guest_name: str = Field(default="", max_length=60)

    _check_due = field_validator("due_date")(_optional_day)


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


class GuestCoopItemCreateReq(Body):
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


class TriageDecision(Decision):
    summary_only: bool = False
    wake_at: int | None = Field(default=None, gt=0, le=253402214399)
    wake_on_focus: bool = False
    new_due: str | None = Field(default=None, pattern=r"^\d{4}-\d\d-\d\d$")
    snooze_minutes: int = Field(default=60, ge=1, le=10080)


class BlockCreate(Body):
    title: str = Field(min_length=1, max_length=120)
    start: str = Field(pattern=TIME_RE)
    end: str = Field(pattern=TIME_RE)
    date: str = Field(default="", pattern=r"^(\d{4}-\d{2}-\d{2})?$")
    task_id: int | None = None

    _check_date = field_validator("date")(_optional_day)


class BlockPatch(Body):
    start: str | None = Field(default=None, pattern=TIME_RE)
    end: str | None = Field(default=None, pattern=TIME_RE)
    date: str | None = Field(default=None, pattern=DATE_RE)

    _check_date = field_validator("date")(_optional_day)


class TimeboxReq(Body):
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


class BookingLinkCreate(Body):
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


class DelegationSettingsPatch(Body):
    link_enabled: bool | None = None
    allow_view_schedule: bool | None = None
    schedule_detail_tier: Literal["free_busy", "full"] | None = None
    include_trips: bool | None = None
    allow_propose: bool | None = None
    passcode: str | None = Field(default=None, max_length=64)
    clear_passcode: bool = False


class DelegationGrantPut(Body):
    allow_view_schedule: bool = True
    schedule_detail_tier: Literal["free_busy", "full"] = "free_busy"
    include_trips: bool = False
    allow_propose: bool = True


class DelegationProposalReq(Body):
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


class TripExpenseCreate(Body):
    payer: str = Field(min_length=1, max_length=32)
    amount: float = Field(gt=0, le=10_000_000)
    currency: str = Field(default="JPY", pattern="^(CNY|JPY|USD|EUR|GBP|HKD|SGD)$")
    category: str = Field(default="dining", pattern="^(stay|transit|dining|tickets|shopping|other)$")
    title: str = Field(min_length=1, max_length=100)
    beneficiaries: list[str] = Field(default_factory=list, max_length=16)


class ReceiptParseReq(Body):
    text: str = Field(default="", max_length=6000)
    image_data_url: str = Field(default="", max_length=2_800_000)


class VaultCreate(Body):
    kind: str = Field(default="document", pattern="^(document|subscription|routine)$")
    title: str = Field(min_length=1, max_length=100)
    expiry_date: str = Field(pattern=DATE_RE)
    cadence_days: int = Field(default=0, ge=0, le=3650)
    note: str = Field(default="", max_length=160)
    amount: float = Field(default=0.0, ge=0.0, le=10_000_000)
    currency: str = Field(default="CNY", pattern="^(CNY|JPY|USD|EUR|GBP|HKD|SGD)$")
    billing_cycle: str = Field(default="once", pattern="^(once|monthly|quarterly|yearly)$")


class VaultPatch(Body):
    title: str | None = Field(default=None, min_length=1, max_length=100)
    kind: str | None = Field(default=None, pattern="^(document|subscription|routine)$")
    expiry_date: str | None = Field(default=None, pattern=DATE_RE)
    note: str | None = Field(default=None, max_length=160)
    renew_days: int | None = Field(default=None, ge=1, le=3650)
    cadence_days: int | None = Field(default=None, ge=0, le=3650)
    amount: float | None = Field(default=None, ge=0.0, le=10_000_000)
    currency: str | None = Field(default=None, pattern="^(CNY|JPY|USD|EUR|GBP|HKD|SGD)$")
    billing_cycle: str | None = Field(default=None, pattern="^(once|monthly|quarterly|yearly)$")


class VaultParseReq(Body):
    text: str = Field(default="", max_length=6000)
    image_data_url: str = Field(default="", max_length=2_800_000)


class WeeklyReportReq(Body):
    days: int = Field(default=7, ge=1, le=30)
    project_id: int | None = None
    unassigned_only: bool = False


class KickoffReq(Body):
    task_ids: list[int] = Field(default_factory=list, max_length=5)
    capacity_hours: float = Field(default=5.0, ge=1.0, le=12.0)


class ShutdownReq(Body):
    roll_unfinished: bool = True
    enable_dnd: bool = True
    note: str = Field(default="", max_length=240)


class HabitPatch(Body):
    title: str | None = Field(default=None, min_length=1, max_length=120)
    cadence: Literal["daily", "weekdays"] | None = None
    target_per_week: int | None = Field(default=None, ge=1, le=7)
    active: bool | None = None


class HabitCreate(HabitPatch):
    title: str = Field(min_length=1, max_length=120)


class HabitToggle(Body):
    log_date: str = Field(pattern=DATE_RE)

    _valid_day = field_validator("log_date")(_optional_day)


class JournalPatch(Body):
    entry_date: str | None = Field(default=None, pattern=DATE_RE)
    mood: Literal["energized", "calm", "focused", "tired", "stressed"] | None = None
    title: str | None = Field(default=None, max_length=120)
    body: str | None = Field(default=None, min_length=1, max_length=4000)

    _valid_day = field_validator("entry_date")(_optional_day)


class JournalCreate(JournalPatch):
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
    summary_only: bool
    urgent: Literal["all", "travel", "none"]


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
    traveler: str | None = Field(default=None, min_length=1, max_length=64)
    date: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    document_id: str | None = Field(default=None, pattern=r"^[0-9a-f]{32}$")


class ChatExpenseRef(Body):
    id: int = Field(gt=0, strict=True)
    version: int = Field(gt=0, strict=True)


class ChatSend(Body):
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
    if request.method not in ("GET", "HEAD", "OPTIONS") and request.headers.get(config.CSRF_HEADER) != row["csrf_token"]:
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
    events = schedule.parse_ics_events(raw, home_tz)
    now_ts = int(time.time())
    if sub_id is None and url:
        existing_sub = db.execute(
            "SELECT id FROM ics_subscriptions WHERE user_id=? AND url=? ORDER BY id DESC LIMIT 1",
            (uid, url),
        ).fetchone()
        if existing_sub:
            sub_id = existing_sub["id"]
    if sub_id is None:
        cur = db.execute(
            "INSERT INTO ics_subscriptions(user_id,label,url,last_synced_at,imported_count,created_at) VALUES(?,?,?,?,?,?)",
            (uid, label, url, now_ts, 0, now_ts),
        )
        sub_id = int(cur.lastrowid)
    imported = 0
    updated = 0
    removed = 0
    touched_days: set[str] = set()
    for ev in events[:200]:
        ev_uid = (ev.get("uid") or "").strip()[:160]
        if ev.get("cancelled"):
            if ev_uid:
                old = db.execute(
                    "SELECT id,date FROM schedule_blocks WHERE user_id=? AND external_uid=?",
                    (uid, ev_uid),
                ).fetchone()
                if old:
                    db.execute("DELETE FROM schedule_blocks WHERE id=? AND user_id=?", (old["id"], uid))
                    touched_days.add(old["date"])
                    removed += 1
            continue
        existing = None
        if ev_uid:
            existing = db.execute(
                "SELECT id,date,start_time,end_time,title_en FROM schedule_blocks WHERE user_id=? AND external_uid=?",
                (uid, ev_uid),
            ).fetchone()
        if existing:
            if (existing["date"], existing["start_time"], existing["end_time"], existing["title_en"]) != (
                ev["date"], ev["start"], ev["end"], ev["title"],
            ):
                touched_days.add(existing["date"])
                db.execute(
                    "UPDATE schedule_blocks SET date=?,start_time=?,end_time=?,title_zh=?,title_en=?,subscription_id=? WHERE id=?",
                    (ev["date"], ev["start"], ev["end"], ev["title"], ev["title"], sub_id, existing["id"]),
                )
                touched_days.add(ev["date"])
                updated += 1
            continue
        dup = db.execute(
            "SELECT id FROM schedule_blocks WHERE user_id=? AND date=? AND start_time=? AND end_time=? AND title_en=?",
            (uid, ev["date"], ev["start"], ev["end"], ev["title"]),
        ).fetchone()
        if not dup:
            bid = seed.add_block(db, uid, ev["date"], ev["start"], ev["end"], ev["title"], ev["title"],
                                 "human", "external_cal", source=label)
            db.execute("UPDATE schedule_blocks SET external_uid=?, subscription_id=? WHERE id=?",
                       (ev_uid, sub_id, bid))
            imported += 1
            touched_days.add(ev["date"])
    for d in touched_days:
        schedule.recompute_conflicts(db, uid, d)
    db.execute(
        "UPDATE ics_subscriptions SET label=?, last_synced_at=?, imported_count=? WHERE id=? AND user_id=?",
        (label, now_ts, imported + updated, sub_id, uid),
    )
    return {"subscription_id": sub_id, "imported": imported, "updated": updated, "removed": removed,
            "parsed": len(events), "days": sorted(touched_days)}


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
            "WHERE u.is_active=1 AND t.status='snoozed' AND t.wake_at<=unixepoch()"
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
    now = datetime.now(UTC)
    for user in users:
        try:
            changed = bool(trip_notifications.deliver_due(user["id"], now)) or changed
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
app.include_router(shared_skills.router(auth))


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
          and re.fullmatch(r"/assets/[\w-]+-[a-zA-Z0-9_-]{8,}\.(?:js|css)", request.url.path)
          and (response.status_code == 304 or response.headers.get("content-type", "").partition(";")[0]
               in {"application/javascript", "text/javascript", "text/css"})):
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


@app.patch("/api/me/preferences")
def preferences(body: Preferences, ctx=Depends(auth)):
    uid = ctx["user"]["id"]
    changes = {k: (int(v) if isinstance(v, bool) else v) for k, v in body.model_dump().items() if v is not None}
    with get_db() as db:
        for key, value in changes.items():
            db.execute(f"UPDATE users SET {key}=? WHERE id=?", (value, uid))  # keys come from the closed model
        user = db.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()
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
        ocode, dcode = travel.infer_transit_codes(r["title_zh"], r["title_en"], r["meta_zh"])
        if ocode:
            item["origin_code"] = ocode
        if dcode:
            item["dest_code"] = dcode
    if r["kind"] == "transit" and day and r["origin_tz"] and r["dest_tz"] and r["start_time"] and r["end_time"]:
        h1, m1 = (int(x) for x in r["start_time"].split(":"))
        h2, m2 = (int(x) for x in r["end_time"].split(":"))
        depart = timezones.datetime.combine(day, timezones.time(h1, m1), tzinfo=ZoneInfo(r["origin_tz"]))
        arrive = timezones.datetime.combine(day + timedelta(days=r["day_offset"]), timezones.time(h2, m2), tzinfo=ZoneInfo(r["dest_tz"]))
        item["duration_min"] = int((arrive - depart).total_seconds() // 60)
    elif r["kind"] == "activity" and day and r["dest_tz"] and r["start_time"] and r["dest_tz"] != home_tz:
        local, delta = timezones.convert_hhmm(r["start_time"], r["dest_tz"], home_tz, day)
        item["home_hint"] = {"time": local, "day_delta": delta, "city": timezones.city_code(home_tz)}
    return item


@app.get("/api/state")
def state(project_id: int | None = None, schedule_date: str | None = None, ctx=Depends(auth)):
    uid, user = ctx["user"]["id"], ctx["user"]
    today = _today(user)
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
    with get_db() as db:
        # State also initializes ledgers, delegation settings and share links.
        # Acquire the writer slot before reading a snapshot that a concurrent edit can invalidate.
        db.execute("BEGIN IMMEDIATE")
        rows = db.execute(
            "SELECT p.*, m.role FROM projects p JOIN project_members m ON m.project_id=p.id WHERE m.user_id=? ORDER BY p.id", (uid,)
        ).fetchall()
        projects, team = [], {}
        for p in rows:
            members = []
            for m in db.execute(
                "SELECT u.username,u.display_name,u.home_timezone,m.role FROM project_members m JOIN users u ON u.id=m.user_id "
                "WHERE m.project_id=? ORDER BY m.joined_at,u.id", (p["id"],)).fetchall():
                snap = timezones.tz_snapshot(m["home_timezone"], now_utc)
                members.append({"username": m["username"], "display_name": m["display_name"], "role": m["role"], "timezone": snap})
                if p["domain"] == "work" and m["username"] != user["username"]:
                    team[m["username"]] = {"username": m["username"], "display_name": m["display_name"], "timezone": snap}
            companions_list = (
                travel.parse_companions_json(p["companions_json"] if "companions_json" in p.keys() else "[]")
                if p["domain"] == "trip" else []
            )
            trip_travelers = travel.merge_trip_travelers(members, companions_list) if p["domain"] == "trip" else []
            projects.append({"id": p["id"], "version": trip_changes.project_version(p), "slug": p["slug"], "domain": p["domain"], "name": {"zh": p["name_zh"], "en": p["name_en"]},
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
        tasks = [_task_row(r) for r in db.execute(
            _TASK_WITH_COUNTS + "WHERE (t.project_id IS NULL AND t.owner_id=:user_id AND :project_id IS NULL) "
            "OR t.project_id IN (SELECT project_id FROM project_members WHERE user_id=:user_id "
            "AND (:project_id IS NULL OR project_id=:project_id)) ORDER BY t.id",
            {"user_id": uid, "project_id": project_id},
        )]
        trip_items = []
        ledger.ensure_ledgers_synced(db, user)
        expense_summaries: dict[int, dict] = {}
        by_id = {p["id"]: p for p in rows}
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
                    mnames = ledger.trip_expense_members(db, tid, roster) if exps or payments else [tv["username"] for tv in roster]
                    expense_summaries[tid] = travel.summarize_expenses(exps, mnames, payments=payments)
                    for item, expense in zip(expense_summaries[tid]["items"], exps):
                        item["can_delete"] = (by_id[tid]["role"] in ROLES_WRITE and expense["user_id"] == uid
                                              and not expense["linked_refund"])
        blocks = schedule.blocks_for_day(db, uid, view_date, home)
        today_blocks = blocks if view_date == today else schedule.blocks_for_day(db, uid, today, home)
        focus_summary = schedule.focus_summary(db, uid, home, now_utc)
        if heartbeat.wake_due_items(db, uid):
            heartbeat.expire_pending_duties(db, uid, today)
        notify.flush_holds(db, user)
        followups.due(db,uid)
        next_item = assistant_queries.recommendation(db,user)
        user_followups = followups.for_today(db, uid)
        triage, snoozed = [], []
        for t in db.execute(
            "SELECT * FROM triage_items WHERE user_id=? AND status IN ('pending','snoozed') ORDER BY id", (uid,),
        ):
            if t["project_id"] and not _role(db, t["project_id"], uid):
                continue
            details = json.loads(t["payload_json"])
            stale = False
            if t["kind"] == "milestone_approval":
                stale = not assistant_queries.current_approval(db, uid, details)
            if t["kind"] in ("schedule_proposal", "meeting_proposal", "delegated_schedule") and details.get("start") and details.get("end"):
                stale = bool(schedule.placement_error(
                    db, uid, details.get("date", today), details["start"], details["end"],
                    project_id=t["project_id"], focus=t["kind"] != "delegated_schedule" and details.get("block_kind","focus") == "focus",
                ))
            card = {"stale": stale, "is_sample": bool(t["is_sample"]), "task_id": details.get("task_id"), "new_due": details.get("new_due", ""),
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
                   "gear": a["autonomy_gear"], "primary_model": a["primary_model"], "fallback_model": a["fallback_model"],
                   "effective_model": ops.resolve_model_for_provider(gw_cfg["provider"], gw_cfg["base_url"], gw_cfg["model"], a["primary_model"]) if gw_cfg["api_key"] else "orbit-local",
                   "connectors": json.loads(a["connectors_json"]), "today_cost_cny": costs_today.get(a["slug"], 0.0),
                   "monthly_budget_cny": a["monthly_budget_cny"]}
                  for a in db.execute("SELECT * FROM personal_agents WHERE user_id=? ORDER BY id", (uid,))]
        channels = [{"id": c["id"], "provider": c["provider"], "label": c["label"], "enabled": bool(c["enabled"]),
                     "min_tier": c["min_tier"], "respect_focus_dnd": bool(c["respect_focus_dnd"]), "webhook_url": c["webhook_url"]}
                    for c in db.execute("SELECT * FROM notification_channels WHERE user_id=? ORDER BY id", (uid,))]
        messages = [_message_row(m) for m in reversed(db.execute(
            "SELECT * FROM agent_messages WHERE user_id=? ORDER BY id DESC LIMIT 60", (uid,)).fetchall())
                    if followups.readable_chat(db, uid, m)]
        planned = schedule.planned_hours(db, uid, view_date)
        today_planned = planned if view_date == today else schedule.planned_hours(db, uid, today)
        tz_jump = schedule.day_timezone_jump(db, uid, view_date)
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
        for v in db.execute("SELECT * FROM life_vault WHERE user_id=? ORDER BY expiry_date, id", (uid,)).fetchall():
            days_left = (date.fromisoformat(v["expiry_date"]) - ref_today).days
            is_passport = "护照" in v["title_zh"] or "passport" in v["title_en"].lower()
            vstatus = "urgent" if days_left <= 30 else ("warn" if (is_passport and days_left < 180) or days_left <= 60 else "ok")
            amt = float(v["amount"] or 0.0)
            cur = v["currency"] or "CNY"
            cyc = v["billing_cycle"] or "once"
            cny = amt * travel.FX_TO_CNY.get(cur, 1.0)
            monthly_cny = round(cny if cyc == "monthly" else (cny / 3.0 if cyc == "quarterly" else (cny / 12.0 if cyc == "yearly" else 0.0)), 2)
            vault_items.append({
                "id": v["id"], "kind": v["kind"], "title": {"zh": v["title_zh"], "en": v["title_en"]},
                "expiry_date": v["expiry_date"], "cadence_days": v["cadence_days"],
                "note": {"zh": v["note_zh"], "en": v["note_en"]}, "days_left": days_left, "status": vstatus,
                "amount": amt, "currency": cur, "billing_cycle": cyc, "monthly_cny": monthly_cny,
            })
        llm_ledger_rows = [
            {"id": r["id"], "agent_slug": r["agent_slug"], "model": r["model"], "mode": r["mode"],
             "prompt_tokens": r["prompt_tokens"], "completion_tokens": r["completion_tokens"],
             "cost_cny": r["cost_cny"], "summary": r["summary"], "created_at": r["created_at"]}
            for r in db.execute("SELECT * FROM llm_ledger WHERE user_id=? ORDER BY id DESC LIMIT 15", (uid,)).fetchall()
        ]
        notif_logs = [
            {"id": r["id"], "provider": r["provider"], "title": r["title"], "status": r["status"],
             "detail": r["detail"], "created_at": r["created_at"]}
            for r in db.execute("SELECT * FROM notification_logs WHERE user_id=? ORDER BY id DESC LIMIT 10", (uid,)).fetchall()
        ]
        gw_status = llm.gateway_status(db)
        memories = _user_memories(db, uid)
        notification_policy = notify.policy(db, uid)
        autopilot_runs = heartbeat.list_autopilot_runs(db, uid)
        habits = _habits(db, uid, ref_today)
        journal_entries = _journal_entries(db, uid, limit=30)
        delegation = _delegation_state(db, uid, now_utc)
        fx_map, fx_source, fx_updated_at = ledger.get_fx_to_cny(db)
        ledger_books = _user_ledgers_state(db, uid, today)
        work.enrich_work_projects(db, projects, by_id, tasks)
        trash_sum = trash.trash_summary(db, uid)
        connections_state = connections.build_connections_state(db, user, now_utc)
        shield = trip_status.current_shield(db, projects, user, now_utc)
    peers = [m["timezone"]["tz"] for m in team.values()]
    return {"user": _public_user(user), "today": today, "schedule_date": view_date, "version": ops.app_version(), "projects": projects, "tasks": tasks,
            "trip_items": trip_items, "trip_expenses": expense_summaries, "schedule": blocks, "tz_jump": tz_jump,
            "free_slots": free_slots, "booking_links": booking_links, "ics_subscriptions": ics_subs,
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
            "snoozed": snoozed, "triage": triage, "agents": agents, "channels": channels, "messages": messages, "revision": _revision["n"],
            "memories": memories, "notification_policy": notification_policy, "autopilot_runs": autopilot_runs, "focus_summary": focus_summary,
            "habits": habits, "journal_entries": journal_entries, "delegation": delegation,
            "ledgers": ledger_books, "fx_rates": {"rates": fx_map, "source": fx_source, "updated_at": fx_updated_at},
            "trash_summary": trash_sum, "connections": connections_state}


# ---- projects ----
@app.post("/api/projects", status_code=201)
def create_project(body: ProjectCreate, ctx=Depends(auth)):
    uid = ctx["user"]["id"]
    if body.domain == "trip" and body.start_date and body.end_date and body.end_date < body.start_date:
        raise trip_calendar.TripCalendarError("Trip end date must be on or after its start date.")
    description = body.description if body.description is not None else (body.summary or "")
    with get_db() as db:
        slug = f"p-{uuid4().hex}"
        pid = seed.add_project(db, uid, slug, body.name, body.name, description, description, body.cycle, domain=body.domain, tz=body.timezone,
                               start=body.start_date, end=body.end_date, dest_zh=body.destination, dest_en=body.destination)
        share_tok = secrets.token_urlsafe(14) if body.domain == "work" else ""
        db.execute(
            "UPDATE projects SET status=?, target_date=?, color=?, health=?, share_token=? WHERE id=?",
            (body.status, body.target_date, body.color, body.health, share_tok, pid),
        )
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
            trip_expenses = [dict(r) for r in db.execute("SELECT * FROM trip_expenses WHERE project_id=?", (project_id,)).fetchall()]
            trip_todos = [dict(r) for r in db.execute("SELECT * FROM trip_todos WHERE project_id=?", (project_id,))]
            book = db.execute("SELECT * FROM ledgers WHERE project_id=?", (project_id,)).fetchone()
            trash_id = trash.archive_item(
                db, user_id=uid, cabin="trips", entity_kind="trip", original_id=project_id,
                title_zh=proj["name_zh"], title_en=proj["name_en"],
                subtitle_zh=f"{proj['destination_zh']} · {proj['start_date']}–{proj['end_date']}".strip(" ·–"),
                subtitle_en=f"{proj['destination_en']} · {proj['start_date']}–{proj['end_date']}".strip(" ·–"),
                payload={"project": dict(proj), "trip_items": trip_items, "trip_expenses": trip_expenses,
                         "trip_todos": trip_todos, "trip_ledger": trash.snapshot_ledger(db, book) if book else None,
                         **trash.snapshot_trip_documents(db, project_id)},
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


@app.post("/api/projects/{project_id}/members", status_code=201)
def invite(project_id: int, body: MemberInvite, ctx=Depends(auth)):
    uid = ctx["user"]["id"]
    with get_db() as db:
        if _need_role(db, project_id, uid, write=True) != "owner":
            raise HTTPException(403, "only the owner can invite")
        target = db.execute("SELECT id FROM users WHERE username=?", (body.username.lower(),)).fetchone()
        if not target:
            raise HTTPException(404, "user not found")
        if _role(db, project_id, target["id"]):
            raise HTTPException(409, "already a member")
        db.execute("INSERT INTO project_members VALUES(?,?,?,?)", (project_id, target["id"], body.role, int(time.time())))
        db.execute("UPDATE projects SET visibility='shared', updated_at=? WHERE id=?", (int(time.time()), project_id))
    bump()
    return {"ok": True}


@app.delete("/api/projects/{project_id}/members/{username}")
def remove_project_member(project_id: int, username: str, ctx=Depends(auth)):
    uid = ctx["user"]["id"]
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        if _need_role(db, project_id, uid, write=True) != "owner":
            raise HTTPException(403, "only the owner can remove members")
        target = db.execute("SELECT id FROM users WHERE username=?", (username.lower().strip(),)).fetchone()
        if not target or target["id"] == uid:
            raise HTTPException(400, "cannot remove project owner")
        cur = db.execute("DELETE FROM project_members WHERE project_id=? AND user_id=?", (project_id, target["id"]))
        if cur.rowcount == 0:
            raise HTTPException(404, "member not found")
        rem = db.execute("SELECT COUNT(*) FROM project_members WHERE project_id=?", (project_id,)).fetchone()[0]
        if rem <= 1:
            db.execute("UPDATE projects SET visibility='private', updated_at=? WHERE id=?", (int(time.time()), project_id))
    bump()
    return {"ok": True}


# ---- tasks ----
@app.post("/api/tasks", status_code=201)
def create_task(body: TaskCreate, ctx=Depends(auth)):
    uid = ctx["user"]["id"]
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        _need_role(db, body.project_id, uid, write=True)
        if body.milestone_id is not None:
            ms = db.execute("SELECT 1 FROM project_milestones WHERE id=? AND project_id=?", (body.milestone_id, body.project_id)).fetchone()
            if not ms:
                raise HTTPException(404, "milestone not found")
        tid = seed.add_task(db, body.project_id, body.title, body.title, "backlog", body.priority, "human", ctx["user"]["username"])
        if body.milestone_id is not None:
            db.execute("UPDATE tasks SET milestone_id=? WHERE id=?", (body.milestone_id, tid))
    bump()
    return {"id": tid}


@app.patch("/api/tasks/{task_id}")
def patch_task(task_id: int, body: TaskPatch, ctx=Depends(auth)):
    uid = ctx["user"]["id"]
    changes = body.model_dump(exclude_none=True, exclude={"title", "project_id", "milestone_id"})
    if body.title is not None:
        changes["title_zh"] = changes["title_en"] = body.title
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        task = _need_task(db, task_id, uid, write=True)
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
            payload={"task": dict(raw_task), "subtasks": subtasks, "comments": comments},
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


@app.post("/api/tasks/{task_id}/subtasks", status_code=201)
def create_subtask(task_id: int, body: SubtaskCreate, ctx=Depends(auth)):
    uid = ctx["user"]["id"]
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        _need_task(db, task_id, uid, write=True)
        row = _insert_subtasks(db, task_id, uid, [body.title])[0]
    bump()
    return row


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
def generate_subtasks(task_id: int, ctx=Depends(auth)):
    uid, lang = ctx["user"]["id"], ctx["user"]["locale"]
    with get_db() as db:
        task = _need_task(db, task_id, uid, write=True)
        title, notes = task[f"title_{lang}"], task["notes_md"]
        forge = db.execute("SELECT * FROM personal_agents WHERE user_id=? AND slug='forge'", (uid,)).fetchone()
        live = llm.try_live_subtasks(db, uid, forge, title, notes, lang)
        if live:
            llm.record_usage(db, uid, "forge", live["model"], "task_breakdown", live["prompt_tokens"], live["completion_tokens"], title)
    titles = live["titles"] if live else None
    source = "live" if titles else "local"
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        task = _need_task(db, task_id, uid, write=True)
        if (task[f"title_{lang}"], task["notes_md"]) != (title, notes):
            raise HTTPException(409, "task changed during breakdown")
        if titles is None:
            titles = llm.local_subtasks(title, notes, lang)
        existing = {row[0].casefold() for row in db.execute(
            "SELECT title FROM task_subtasks WHERE task_id=? AND user_id=?", (task_id, uid),
        )}
        rows = _insert_subtasks(db, task_id, uid, [title for title in titles if title.casefold() not in existing])
    if rows or live:
        bump()
    return {"subtasks": rows, "source": source}


@app.post("/api/tasks/{task_id}/comments", status_code=201)
def create_task_comment(task_id: int, body: TaskCommentCreate, ctx=Depends(auth)):
    uid = ctx["user"]["id"]
    row = {"id": str(uuid4()), "task_id": str(task_id), "user_id": str(uid), **body.model_dump(),
           "created_at": schedule.utc_stamp(datetime.now(UTC))}
    if body.author_type == "user" and not body.author_name:
        row["author_name"] = ctx["user"]["display_name"]
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        _need_task(db, task_id, uid, write=True)
        db.execute("INSERT INTO task_comments(id,task_id,user_id,author_type,author_name,body,created_at) "
                   "VALUES(:id,:task_id,:user_id,:author_type,:author_name,:body,:created_at)", row)
    bump()
    return row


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
        if item["kind"] == "transit":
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


def _public_expense_data(db, project):
    """Share the original expense split only. Private transfers belong to reviewed ledger reports."""
    roster = _trip_traveler_roster(db, project["id"], project)
    rows = ledger.trip_expense_rows(db, project["id"])
    members = ledger.trip_expense_members(db, project["id"], roster) if rows else [m["username"] for m in roster]
    summary = travel.summarize_expenses(rows, members)
    names = {member["username"]: member["display_name"] for member in roster}
    # A shared trip summary must not reveal private book keys or former members' usernames.
    for index, key in enumerate((k for k in summary["paid_cny"] if k not in names), 1):
        names[key] = f"Guest {index}"
    return {"title": {"zh": project["name_zh"], "en": project["name_en"]},
               "total_cny": summary["total_cny"],
               **({"pending_cny": summary["pending_cny"]} if summary.get("pending_cny") else {}),
               "people": [{"name": names.get(key, key), "paid_cny": value,
                           "owed_cny": summary["owed_cny"][key], "balance_cny": summary["balance_cny"][key]}
                          for key, value in summary["paid_cny"].items()],
               "settlements": [{"from_user": names.get(item["from_user"], item["from_user"]),
                                "to_user": names.get(item["to_user"], item["to_user"]),
                                "amount_cny": item["amount_cny"]} for item in summary["settlements"]]}


@app.get("/api/trips/{project_id}/expense-summary-share")
def get_expense_summary_share(project_id: int, ctx=Depends(auth)):
    uid = ctx["user"]["id"]
    with get_db() as db:
        db.execute("BEGIN")
        project = _need_trip(db, project_id, uid, owner=True)
        preview = _public_expense_data(db, project)
        row = db.execute("SELECT token FROM trip_expense_shares WHERE trip_id=? AND owner_id=?", (project_id, uid)).fetchone()
    return JSONResponse({"preview": preview, "share_path": f"/?trip_expenses={row['token']}" if row else ""}, headers=PUBLIC_LINK_HEADERS)


@app.post("/api/trips/{project_id}/expense-summary-share")
def create_expense_summary_share(project_id: int, ctx=Depends(auth)):
    uid = ctx["user"]["id"]
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        _need_trip(db, project_id, uid, owner=True)
        row = db.execute("SELECT token FROM trip_expense_shares WHERE trip_id=? AND owner_id=?", (project_id, uid)).fetchone()
        token = row["token"] if row else secrets.token_urlsafe(24)
        if not row:
            db.execute("INSERT INTO trip_expense_shares(trip_id,owner_id,token) VALUES(?,?,?)", (project_id, uid, token))
    return JSONResponse({"share_path": f"/?trip_expenses={token}"}, headers=PUBLIC_LINK_HEADERS)


@app.delete("/api/trips/{project_id}/expense-summary-share")
def revoke_expense_summary_share(project_id: int, ctx=Depends(auth)):
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        _need_trip(db, project_id, ctx["user"]["id"], owner=True)
        db.execute("DELETE FROM trip_expense_shares WHERE trip_id=?", (project_id,))
    return JSONResponse({"ok": True}, headers=PUBLIC_LINK_HEADERS)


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
        payload = _public_expense_data(db, project)
    return JSONResponse(payload, headers=PUBLIC_LINK_HEADERS)


def _trip_has_personal_tracks(db, project_id: int) -> bool:
    row = db.execute(
        "SELECT 1 FROM trip_items WHERE project_id=? AND kind!='checklist' "
        "AND travelers_json NOT IN ('', '[]') LIMIT 1",
        (project_id,),
    ).fetchone()
    return row is not None


def _resolve_item_travelers(
    explicit: list[str] | None,
    kind: str,
    actor_key: str,
    roster_count: int,
    *,
    has_personal_tracks: bool = False,
) -> list[str]:
    if explicit is not None:
        return travel.normalize_travelers_list(explicit)
    if kind == "transit" and roster_count >= 2 and has_personal_tracks and actor_key:
        tid = travel.normalize_traveler_id(actor_key)
        return [tid] if tid else []
    return []


@app.post("/api/trips/{project_id}/companions", status_code=201)
def add_trip_companion(project_id: int, body: TripCompanionCreateReq, ctx=Depends(auth)):
    uid = ctx["user"]["id"]
    dname = body.display_name.strip()
    handle = body.handle.strip()
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        project = _need_trip(db, project_id, uid, write=True)
        members = [
            dict(r) for r in db.execute(
                "SELECT u.username, u.display_name, m.role FROM project_members m "
                "JOIN users u ON u.id=m.user_id WHERE m.project_id=? ORDER BY m.joined_at, u.id",
                (project_id,),
            ).fetchall()
        ]
        existing_comps = travel.parse_companions_json(
            project["companions_json"] if "companions_json" in project.keys() else "[]"
        )
        member_keys = {travel.normalize_traveler_id(m["username"]) for m in members}
        comp_keys = {c["username"] for c in existing_comps}
        base_key = travel.normalize_traveler_id(handle or dname) or "companion"
        cand = base_key
        if cand not in member_keys and cand not in comp_keys:
            new_comp = {
                "username": cand,
                "display_name": dname,
                "handle": handle or f"@{cand}",
                "role": "companion",
                "is_external": True,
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
        travelers = travel.merge_trip_travelers(members, existing_comps)
    bump()
    return {"companion": new_comp, "companions": existing_comps, "travelers": travelers}


@app.delete("/api/trips/{project_id}/companions/{companion_key}")
def remove_trip_companion(project_id: int, companion_key: str, ctx=Depends(auth)):
    uid = ctx["user"]["id"]
    target = travel.normalize_traveler_id(companion_key)
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        project = _need_trip(db, project_id, uid, write=True)
        existing_comps = travel.parse_companions_json(
            project["companions_json"] if "companions_json" in project.keys() else "[]"
        )
        next_comps = [c for c in existing_comps if c["username"] != target]
        if len(next_comps) == len(existing_comps):
            raise HTTPException(404, "companion not found")
        db.execute(
            "UPDATE projects SET companions_json=?, updated_at=? WHERE id=?",
            (json.dumps(next_comps, ensure_ascii=False), int(time.time()), project_id),
        )
        members = [
            dict(r) for r in db.execute(
                "SELECT u.username, u.display_name, m.role FROM project_members m "
                "JOIN users u ON u.id=m.user_id WHERE m.project_id=? ORDER BY m.joined_at, u.id",
                (project_id,),
            ).fetchall()
        ]
        travelers = travel.merge_trip_travelers(members, next_comps)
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
                             live["prompt_tokens"], live["completion_tokens"], "Smart packing")
        packed = [_trip_row(row, project, user["home_timezone"]) for row in _trip_packing(db, project, uid)]
    if added or live:
        bump()
    return {"items": packed, "added": added}


@app.post("/api/trips/{project_id}/items", status_code=201)
def add_trip_item(project_id: int, body: TripItemCreate, ctx=Depends(auth)):
    uid = ctx["user"]["id"]
    uname = ctx["user"]["username"]
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        project = _need_trip(db, project_id, uid, write=True)
        roster = _trip_traveler_roster(db, project_id, project)
        has_split = _trip_has_personal_tracks(db, project_id)
        day = 0 if body.kind == "checklist" else max(body.day_index, 1)
        end_day = max(0, body.end_day) if body.kind == "stay" else 0
        travelers = [] if body.kind == "checklist" else _resolve_item_travelers(body.travelers, body.kind, uname, len(roster), has_personal_tracks=has_split)
        scope = body.packing_scope if body.kind == "checklist" else "personal"
        who = (body.assignee.strip() or uname) if body.kind == "checklist" else uname
        iid = seed.add_trip_item(
            db, project_id, body.kind, body.title, body.title, day, body.start_time, body.end_time,
            dest_tz=project["timezone"] if body.kind in ("activity", "stay") else "",
            badge=body.badge.strip(), mz=body.meta.strip(), me=body.meta.strip(),
            who=who, travelers_json=json.dumps(travelers, ensure_ascii=False),
            end_day=end_day, packing_scope=scope, departure_date=body.date,
            address=body.address if "address" in body.model_fields_set else None,
        )
        if body.kind == "checklist":
            db.execute("UPDATE trip_items SET packing_user_id=? WHERE id=?", (uid, iid))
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
    raw = body.model_dump(exclude_none=True)
    changes: dict[str, object] = {}
    for key, value in raw.items():
        if key == "badge":
            changes["code_badge"] = value
        elif key == "title":
            changes["title_zh"] = changes["title_en"] = value
        elif key == "meta":
            changes["meta_zh"] = changes["meta_en"] = value
        elif key == "travelers":
            changes["travelers_json"] = json.dumps(travel.normalize_travelers_list(value), ensure_ascii=False)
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
            if trip_changes.item_version(item, project) != trip_changes.item_version(current, current_project):
                trash.archive_trip_version(db, uid, item, project)
        trip_changes.after_edit(db, item, project)
    bump()
    return {"ok": True}


@app.delete("/api/trips/items/{item_id}")
def delete_trip_item(item_id: int, ctx=Depends(auth)):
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
        _need_trip(db, item["project_id"], uid, write=True)
        trash_id = trash.archive_item(
            db, user_id=uid, cabin="trips", entity_kind="trip_item", original_id=item_id,
            title_zh=item["title_zh"], title_en=item["title_en"],
            subtitle_zh=f"Day {item['day_index']} · {item['code_badge'] or item['kind']}",
            subtitle_en=f"Day {item['day_index']} · {item['code_badge'] or item['kind']}",
            payload=trash.snapshot_trip_item(db, item),
        )
        trip_changes.supersede_alerts(db, item["project_id"], item_id)
        db.execute("DELETE FROM trip_items WHERE id=?", (item_id,))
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
            (filename or combined_text or "Smart booking import")[:80],
        )
    drafts = travel.distinct_booking_drafts([*(live["drafts"] if live else []), *pdf_flights])
    if not drafts:
        drafts = travel.distinct_booking_drafts(travel.parse_bookings_local(
            combined_text,
            filename,
            vision_url,
            project["timezone"],
            project["start_date"],
            trip_days,
        ))
    return drafts, engine_meta, extracted_pdf_text


@app.post("/api/trips/{project_id}/ingest/parse")
def parse_trip_booking(project_id: int, body: BookingParseReq, request: Request, ctx=Depends(auth)):
    uid = ctx["user"]["id"]
    if body.image_data_url:
        _deny_temporary_upload(request)
    if body.vault_doc_id and body.image_data_url:
        raise HTTPException(422, "supply a saved document or a new file, not both")
    if not body.text and not body.image_data_url and not body.vault_doc_id:
        raise HTTPException(422, "provide booking text, image, or PDF")
    vault_doc = None
    with get_db() as db:
        project = dict(_need_trip(db, project_id, uid, write=True))
        owner_uid = int(project["owner_id"])
        filename, data_url = body.filename, body.image_data_url
        pdf_bytes = pdf_text = None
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
            upload_trace.mark("recognition_started")
        drafts, engine_meta, extracted_pdf_text = _parse_trip_file_or_text(
            db,
            owner_uid,
            project,
            text=body.text,
            filename=filename,
            file_data_url=data_url,
            pdf_bytes=pdf_bytes,
            pdf_text=pdf_text,
        )
        if body.vault_doc_id:
            upload_trace.mark("recognition_finished")
            _need_trip(db, project_id, uid, write=True)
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
                if not db.in_transaction:
                    db.execute("BEGIN IMMEDIATE")
                _need_trip(db, project_id, uid, write=True)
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
                )
                vault_doc = _visible_document_links(db, vault_doc, uid)
            except ValueError as exc:
                raise HTTPException(422, str(exc)) from exc
    bump()
    return {"draft": drafts[0] if drafts else None, "drafts": drafts, "engine": engine_meta, "vault_doc": vault_doc}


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


def _record_booking(db, project, draft, travelers, who, doc_id=None):
    """An original can support multiple legs. Re-import only reuses a leg on the same passenger track."""
    pid = project["id"]
    kind = draft["kind"]
    title = draft["title_zh"]
    day = max(1, min(60, int(draft.get("day_index") or 1)))
    departure_date = draft.get("date") or ""
    offset = max(0, min(3, int(draft.get("day_offset") or 0))) if kind == "transit" else 0
    badge = draft.get("badge") or ""
    start = draft.get("start_time") or ""
    end = draft.get("end_time") or ""
    end_day = max(0, int(draft.get("end_day") or 0)) if kind == "stay" else 0
    iid = None
    if kind == "transit" and travel.is_flight_estimate(badge):
        raise HTTPException(422, "reference times are not bookings")
    strong_flight = kind == "transit" and start and re.fullmatch(r"[A-Z0-9]{2,3} *\d{1,4}[A-Z]?", badge.upper().strip())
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
                   and (strong_flight or (row["id"] in linked and row["title_zh"] == title))]
        existing_links = [item_id for item_id in matches if item_id in linked]
        if len(existing_links) == 1:
            iid = existing_links[0]
        elif len(matches) == 1:
            iid = matches[0]
        elif matches:
            raise HTTPException(409, "multiple matching trip items; select the intended leg")
    if iid is None:
        iid = seed.add_trip_item(
            db, pid, kind, title, draft.get("title_en") or title, day, start, end,
            draft.get("origin_tz") or "", draft.get("dest_tz") or project["timezone"], offset, badge,
            draft.get("meta_zh") or "", draft.get("meta_en") or draft.get("meta_zh") or "", who=who,
            travelers_json=json.dumps(travelers, ensure_ascii=False), end_day=end_day, departure_date=departure_date,
            address=str(draft.get("address") or "")[:400] or None,
        )
    if doc_id:
        voucher_links.append_items(db, pid, doc_id, [iid])
    return iid


@app.post("/api/trips/{project_id}/ingest/commit", status_code=201)
def commit_trip_booking(project_id: int, body: BookingCommitReq, ctx=Depends(auth)):
    uid = ctx["user"]["id"]
    uname = ctx["user"]["username"]
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        project = _need_trip(db, project_id, uid, write=True)
        roster = _trip_traveler_roster(db, project_id, project)
        has_split = _trip_has_personal_tracks(db, project_id)
        travelers = _resolve_item_travelers(body.travelers, body.kind, uname, len(roster), has_personal_tracks=has_split)
        if body.vault_doc_id:
            doc = db.execute("SELECT * FROM trip_documents WHERE id=? AND project_id=?", (body.vault_doc_id, project_id)).fetchone()
            if not doc or not _doc_visible_to(doc, uid):
                raise HTTPException(404, "document not found")
        iid = _record_booking(db, project, body.model_dump(), travelers, uname, body.vault_doc_id)
        if body.vault_doc_id:
            db.execute("UPDATE trip_documents SET parsed_summary=? WHERE id=? AND parsed_summary=''",
                       (f"{body.badge} {body.title_zh}".strip()[:160], body.vault_doc_id))
    bump()
    return {"id": iid}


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


@app.get("/api/trips/{project_id}/hub")
def get_trip_hub(project_id: int, ctx=Depends(auth)):
    uid = ctx["user"]["id"]
    with get_db() as db:
        project = _need_trip(db, project_id, uid)
        is_owner = int(project["owner_id"]) == int(uid)
        return trip_hub.build_trip_hub_state(db, project, viewer_is_owner=is_owner, viewer_uid=int(uid))


@app.post("/api/trips/{project_id}/documents", status_code=201)
def upload_trip_document(project_id: int, body: TripVaultUploadReq, request: Request, ctx=Depends(auth)):
    _deny_temporary_upload(request)
    try:
        declared_mime, raw_bytes = trip_hub.parse_data_url(body.data_url, body.mime_type)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    return _store_trip_document(project_id, body, ctx, raw_bytes, declared_mime)


def _authorize_trip_upload(project_id, uid):
    with get_db() as db:
        _need_trip(db, project_id, uid, write=True)


@app.put("/api/trips/{project_id}/documents", status_code=201)
async def upload_trip_file(project_id: int, request: Request, ctx=Depends(auth)):
    uid = ctx["user"]["id"]
    await run_in_threadpool(_authorize_trip_upload, project_id, uid)
    body, raw, request_id = await _read_file_upload(request, TripVaultMetadata, trip_hub.MAX_PDF_BYTES)

    def store():
        binding = resumable_upload.UploadBinding.from_bytes(request_id, raw, body.model_dump_json())
        return resumable_upload.direct_upload(
            uid, project_id, binding,
            lambda: _store_trip_document(project_id, body, ctx, raw, body.mime_type, binding),
        )

    return await run_in_threadpool(store)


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
    binding = resumable_upload.UploadBinding.from_request(request, request_id, body.model_dump_json(), size_limit)

    def lookup():
        with get_db() as db:
            _session(request, db)
            _need_trip(db, project_id, uid, write=True)
            result = _trip_upload_result(db, project_id, uid, binding)
            if result is not None:
                return result, None
            _requested_document_items(db, project_id, body, uid)
            return None, trip_hub.document_visibility(db, uid, body.visibility)

    def save(raw, visibility):
        return _store_trip_document(
            project_id, body, ctx, raw, mime, binding,
            transfer_request=request, staged_visibility=visibility,
        )

    def validate_prefix(raw):
        resumable_upload.verify_prefix(raw, mime, binding.size, trip_hub.MAX_PDF_BYTES, trip_hub.MAX_VAULT_IMAGE_BYTES)

    return await resumable_upload.transfer(request, uid, project_id, binding, lookup, save, validate_prefix)


def _trip_upload_result(db, project_id, uid, binding, digest=None):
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
    row = db.execute("SELECT * FROM trip_documents WHERE id=?", (receipt["document_id"],)).fetchone()
    if not row or not _doc_visible_to(row, uid):
        raise HTTPException(410, "uploaded document is no longer available")
    doc = _visible_document_links(db, trip_hub.serialize_document(row, db=db), uid)
    return {"document": doc, "committed_ids": json.loads(receipt["committed_ids"]), "drafts": [], "engine": None}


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
                         transfer_request=None, staged_visibility=None):
    upload_trace.mark("vault_file_received")
    uid = ctx["user"]["id"]
    try:
        mime, ext = trip_hub.verify_vault_bytes(raw_bytes, declared_mime, body.filename)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc

    drafts: list[dict] = []
    engine_meta = None
    committed_ids: list[int] = []
    resumed = transfer_request is not None

    with _trip_upload_transaction() as (db, track_new_file):
        project = dict(_need_trip(db, project_id, uid, write=True))
        if binding:
            signature = hashlib.sha256(raw_bytes)
            signature.update(body.model_dump_json().encode())
            digest = signature.hexdigest()
            previous = _trip_upload_result(db, project_id, uid, binding, digest)
            if previous:
                resumable_upload.record_receipt(db, uid, project_id, binding)
                return previous
        owner_uid = int(project["owner_id"])
        if mime == "application/pdf" or body.auto_parse:
            upload_trace.mark("recognition_started")
        extracted_text = trip_hub.extract_pdf_text(raw_bytes) if mime == "application/pdf" else ""
        if body.auto_parse:
            is_pdf = mime == "application/pdf"
            drafts, engine_meta, _ = _parse_trip_file_or_text(
                db, owner_uid, project, filename=body.filename,
                pdf_bytes=raw_bytes if is_pdf else None, pdf_text=extracted_text,
                file_data_url="" if is_pdf else f"data:{mime};base64,{base64.b64encode(raw_bytes).decode('ascii')}",
            )
            # Filter out placeholder image-fallback empty draft when auto-parsing into vault
            drafts = [d for d in drafts if d.get("engine") != "image-fallback" and (d.get("title_zh") or "").strip()]
        if mime == "application/pdf" or body.auto_parse:
            upload_trace.mark("recognition_finished")
        if not db.in_transaction:
            db.execute("BEGIN IMMEDIATE")
        if resumed:
            _session(transfer_request, db)
        project = dict(_need_trip(db, project_id, uid, write=True))
        if binding:
            previous = _trip_upload_result(db, project_id, uid, binding, digest)
            if previous:
                resumable_upload.record_receipt(db, uid, project_id, binding)
                return previous
        explicit_items = _requested_document_items(db, project_id, body, uid)
        if body.auto_commit and drafts:
            roster = _trip_traveler_roster(db, project_id, project)
            travelers = travel.normalize_travelers_list(body.travelers)
            transit_travelers = travelers
            if body.travelers is None:
                if body.transit_traveler is not None:
                    selected = travel.normalize_traveler_id(body.transit_traveler)
                    if not any(member["username"] == selected for member in roster):
                        raise HTTPException(422, "selected traveler is not on this trip")
                    transit_travelers = [selected]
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
            visibility=staged_visibility if resumed else body.visibility,
            on_new_file=track_new_file,
        )
        if body.auto_commit and drafts:
            for d in drafts:
                track = transit_travelers if d["kind"] == "transit" else travelers
                committed_ids.append(_record_booking(db, project, d, track, ctx["user"]["username"], doc["id"]))
            doc = trip_hub.serialize_document(db.execute("SELECT * FROM trip_documents WHERE id=?", (doc["id"],)).fetchone(), db=db)
        if doc["visibility"] == "shared":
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
        _need_trip(db, project_id, uid, write=True)
        row = db.execute("SELECT * FROM trip_documents WHERE id=? AND project_id=?", (doc_id, project_id)).fetchone()
        if not row or not _doc_visible_to(row, uid):
            raise HTTPException(404, "document not found")
        if body.visibility is not None:
            if row["uploader_user_id"] is None or int(row["uploader_user_id"]) != int(uid):
                raise HTTPException(403, "only the uploader can change visibility")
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


@app.post("/api/trips/{project_id}/documents/{doc_id}/sync-gdrive")
def sync_single_doc_gdrive(project_id: int, doc_id: str, ctx=Depends(auth)):
    uid = ctx["user"]["id"]
    with get_db() as db:
        project = _need_trip(db, project_id, uid, write=True)
        owner_uid = int(project["owner_id"])
        row = db.execute("SELECT * FROM trip_documents WHERE id=? AND project_id=?", (doc_id, project_id)).fetchone()
        if not row or not _doc_visible_to(row, uid):
            raise HTTPException(404, "document not found")
        if row["visibility"] == "private":
            raise HTTPException(409, "private originals cannot be sent to the trip's shared backup")
        try:
            doc = _visible_document_links(db, trip_hub.sync_doc_to_gdrive(db, owner_uid, row), uid)
        except RuntimeError as exc:
            raise HTTPException(502, str(exc)) from exc
    bump()
    return {"document": doc}


@app.post("/api/trips/{project_id}/gdrive/sync-all")
def sync_all_trip_docs_gdrive(project_id: int, ctx=Depends(auth)):
    uid = ctx["user"]["id"]
    with get_db() as db:
        project = _need_trip(db, project_id, uid, write=True)
        owner_uid = int(project["owner_id"])
        rows = db.execute(
            "SELECT * FROM trip_documents WHERE project_id=? AND gdrive_file_id='' "
            "AND COALESCE(visibility,'shared')='shared' ORDER BY created_at ASC",
            (project_id,),
        ).fetchall()
        synced = 0
        last_err = ""
        for r in rows:
            try:
                trip_hub.sync_doc_to_gdrive(db, owner_uid, r)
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
    uid = ctx["user"]["id"]
    now_ts = int(time.time())
    creator = ctx["user"]["display_name"] or ctx["user"]["username"]
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        _need_trip(db, project_id, uid, write=True)
        cur = db.execute(
            "INSERT INTO trip_todos(project_id,title,stage,assignee,due_date,done,note,created_by,created_at,updated_at) "
            "VALUES(?,?,?,?,?,0,?,?,?,?)",
            (project_id, body.title.strip(), body.stage, body.assignee.strip(), body.due_date,
             body.note.strip(), creator, now_ts, now_ts),
        )
        row = db.execute("SELECT * FROM trip_todos WHERE id=?", (cur.lastrowid,)).fetchone()
    bump()
    return {"todo": trip_hub.serialize_todo(row)}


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


@app.get("/api/public/trip-coop/{token}")
def get_public_trip_coop(token: str, request: Request):
    with get_db() as db:
        proj, locked_resp = _require_public_coop(db, token, request, require_write=False)
        if locked_resp is not None:
            return locked_resp
        payload = trip_hub.build_public_trip_coop_payload(db, proj, token)
    return JSONResponse(payload, headers=PUBLIC_LINK_HEADERS)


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
        roster = _trip_traveler_roster(db, pid, proj)
        has_split = _trip_has_personal_tracks(db, pid)
        travelers = _resolve_item_travelers(body.travelers, body.kind, guest, len(roster), has_personal_tracks=has_split)
        if body.vault_doc_id and (not proj["coop_include_vault"] or not db.execute(
            "SELECT 1 FROM trip_documents WHERE id=? AND project_id=? AND COALESCE(visibility,'shared')='shared'",
            (body.vault_doc_id, pid),
        ).fetchone()):
            raise HTTPException(404, "document not shared", headers=PUBLIC_LINK_HEADERS)
        draft = {**body.model_dump(), "title_zh": body.title, "meta_zh": body.meta}
        iid = _record_booking(db, proj, draft, travelers, guest, body.vault_doc_id)
    bump()
    return JSONResponse({"id": iid}, status_code=201, headers=PUBLIC_LINK_HEADERS)


@app.post("/api/public/trip-coop/{token}/documents", status_code=201)
def upload_public_trip_coop_doc(token: str, body: TripDocUploadReq, request: Request):
    if throttled(f"trip-coop-doc:{token}", limit=12, window=60):
        raise HTTPException(429, "too many uploads", headers=PUBLIC_LINK_HEADERS)
    try:
        declared_mime, raw_bytes = trip_hub.parse_data_url(body.data_url, body.mime_type)
        mime, ext = trip_hub.verify_vault_bytes(raw_bytes, declared_mime, body.filename)
    except ValueError as exc:
        raise HTTPException(422, str(exc), headers=PUBLIC_LINK_HEADERS) from exc
    extracted_text = trip_hub.extract_pdf_text(raw_bytes) if mime == "application/pdf" else ""
    guest = (body.guest_name or "Companion").strip()[:40] or "Companion"

    with get_db() as db:
        proj, locked_resp = _require_public_coop(db, token, request, require_write=True)
        if locked_resp is not None:
            raise HTTPException(401, "passcode required", headers=PUBLIC_LINK_HEADERS)
        if not bool(proj["coop_include_vault"]):
            raise HTTPException(403, "document vault is not enabled on this shared link", headers=PUBLIC_LINK_HEADERS)
        pid = int(proj["id"])
        owner_uid = int(proj["owner_id"])
        drafts: list[dict] = []
        if body.auto_parse:
            clean_url = f"data:{mime};base64,{base64.b64encode(raw_bytes).decode('ascii')}"
            drafts, _, _ = _parse_trip_file_or_text(
                db, owner_uid, dict(proj), filename=body.filename, file_data_url=clean_url,
            )
            drafts = [d for d in drafts if d.get("engine") != "image-fallback" and (d.get("title_zh") or "").strip()]
        if not db.in_transaction:
            db.execute("BEGIN IMMEDIATE")
        committed_ids: list[int] = []
        proj, locked_resp = _require_public_coop(db, token, request, require_write=True)
        if locked_resp is not None or not proj["coop_include_vault"]:
            raise HTTPException(403, "document vault access changed", headers=PUBLIC_LINK_HEADERS)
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
        )
        if body.auto_commit and drafts:
            roster = _trip_traveler_roster(db, pid, proj)
            has_split = _trip_has_personal_tracks(db, pid)
            for d in drafts:
                track = _resolve_item_travelers(body.travelers, d["kind"], guest, len(roster), has_personal_tracks=has_split)
                committed_ids.append(_record_booking(db, proj, d, track, guest, doc["id"]))
            doc = trip_hub.serialize_document(db.execute("SELECT * FROM trip_documents WHERE id=?", (doc["id"],)).fetchone(), db=db)
        doc = _visible_document_links(db, doc, None)
        doc["file_url"] = f"/api/public/trip-coop/{token}/documents/{doc['id']}/file"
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
def create_public_trip_coop_todo(token: str, body: TripTodoCreateReq, request: Request):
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
        cur = db.execute(
            "INSERT INTO trip_todos(project_id,title,stage,assignee,due_date,done,note,created_by,created_at,updated_at) "
            "VALUES(?,?,?,?,?,0,?,?,?,?)",
            (pid, body.title.strip(), body.stage, body.assignee.strip() or guest, body.due_date,
             body.note.strip(), guest, now_ts, now_ts),
        )
        row = db.execute("SELECT * FROM trip_todos WHERE id=?", (cur.lastrowid,)).fetchone()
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
                             live["prompt_tokens"], live["completion_tokens"], "Forge weekly report")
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
    uid = ctx["user"]["id"]
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        project = _need_trip(db, project_id, uid, write=True)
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
                             live["prompt_tokens"], live["completion_tokens"], "Receipt parse")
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
def delete_trip_expense_api(project_id: int, expense_id: int, ctx=Depends(auth)):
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
        if linked:
            snapshot["entry"] = dict(linked)
            snapshot["base_currency"] = _need_ledger(db, linked["ledger_id"], uid, write=True)["base_currency"]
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


@app.post("/api/triage/{item_id}/decide")
def decide(item_id: int, body: TriageDecision, ctx=Depends(auth)):
    uid = ctx["user"]["id"]
    today = _today(ctx["user"])
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        heartbeat.reconcile_stalled(db, uid)
        item = db.execute("SELECT * FROM triage_items WHERE id=? AND user_id=?", (item_id, uid)).fetchone()
        if not item or (item["status"] != "pending" and not (
            item["status"] == "snoozed" and body.action == "dismiss"
        )):
            raise HTTPException(404, "item not found")
        status = {"approve": "approved", "snooze": "snoozed", "dismiss": "dismissed"}[body.action]
        if body.action == "approve":
            payload = json.loads(item["payload_json"])
            if item["project_id"] is not None:
                _need_role(db, item["project_id"], uid, write=False)
            if body.new_due and item["kind"] != "milestone_approval":
                raise HTTPException(422, "only a milestone can change its due date")
            if item["kind"] in ("schedule_proposal", "meeting_proposal"):
                day, task_id = payload.get("date", today), payload.get("task_id")
                if payload.get("duty_key"):
                    available = heartbeat.duty_slot_available(db, ctx["user"], day, payload["start"], payload["end"],
                                                               project_id=item["project_id"])
                else:
                    available = not schedule.placement_error(
                        db, uid, day, payload["start"], payload["end"], project_id=item["project_id"],
                        focus=payload.get("block_kind", "focus") == "focus",
                    )
                if not available:
                    raise HTTPException(409, "slot no longer available")
                if task_id is not None:
                    task = db.execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone()
                    role = _task_role(db, task, uid)
                    if role is None or task["status"] == "done":
                        raise HTTPException(409, "proposal task is no longer available")
                if payload.get("duty_key") and task_id is not None:
                    scheduled = db.execute(
                        "SELECT 1 FROM schedule_blocks WHERE user_id=? AND task_id=? AND date=? AND track='human'",
                        (uid, task_id, day),
                    ).fetchone()
                    if role not in ROLES_WRITE or task["status"] == "done" or scheduled:
                        raise HTTPException(409, "duty proposal is no longer current")
                seed.add_block(db, uid, day, payload["start"], payload["end"], payload["title_zh"], payload["title_en"],
                               "human", payload.get("block_kind", "focus"), source=item["source_agent"], task_id=task_id)
                schedule.recompute_conflicts(db, uid, day)
            elif item["kind"] == "delegated_schedule":
                day = payload.get("date", today)
                if schedule.placement_error(db, uid, day, payload["start"], payload["end"], focus=False):
                    raise HTTPException(409, "slot no longer available")
                seed.add_block(
                    db, uid, day, payload["start"], payload["end"],
                    payload["title_zh"], payload["title_en"],
                    "human", payload.get("block_kind", "meeting"),
                    source=f"delegated:{payload.get('proposer', 'peer')}",
                )
                schedule.recompute_conflicts(db, uid, day)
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
                if task["status"] == "done" or task["due_date"] != payload.get("old_due"):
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
            elif item["kind"] == "friend_request":
                fid = int(payload.get("friendship_id") or 0)
                if fid:
                    try:
                        connections.accept_friend_request(db, uid, fid)
                    except (LookupError, PermissionError):
                        pass
        elif body.action == "dismiss" and item["kind"] == "friend_request":
            payload = json.loads(item["payload_json"])
            fid = int(payload.get("friendship_id") or 0)
            if fid:
                try:
                    connections.decline_friend_request(db, uid, fid)
                except (LookupError, PermissionError):
                    pass
        trash_id = None
        if body.action == "dismiss":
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
                focus_after = now_ts
                wake_at = body.wake_at
            else:
                wake_at = body.wake_at or now_ts + body.snooze_minutes * 60
            if wake_at is not None and wake_at <= now_ts:
                raise HTTPException(422, "choose a future reminder time")
        db.execute("UPDATE triage_items SET status=?,wake_at=?,focus_after=?,missed=0 WHERE id=?",
                   (status, wake_at, focus_after, item_id))
    bump()
    return {"status": status, **({"trash_id": trash_id} if trash_id is not None else {})}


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
        return schedule.week_schedule(db, user["id"], start)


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
        return schedule.month_schedule(db, user["id"], year, mon)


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
        block_task = None
        if body.block_id is not None:
            block = db.execute("SELECT task_id FROM schedule_blocks WHERE id=? AND user_id=?", (body.block_id, uid)).fetchone()
            if not block:
                raise HTTPException(404, "block not found")
            block_task = block["task_id"]
            if block_task is not None and body.task_id not in (None, block_task):
                raise HTTPException(422, "focus session task must match the linked block")
        task_id = body.task_id if body.task_id is not None else block_task
        if task_id is not None:
            task = db.execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone()
            if _task_role(db, task, uid) is None:
                if task_id != block_task:
                    raise HTTPException(404, "task not found")
                # The owner can still log time for an old block after its project access changes.
                task_id = None
        session = schedule.add_focus_session(db, uid, body.title, body.planned_min, body.actual_min, body.status,
                                             start, end, body.block_id, task_id, now)
        if body.status == "completed" and end <= now:
            heartbeat.wake_due_items(db, uid, int(end.timestamp()))
        summary = schedule.focus_summary(db, uid, tz, now)
    bump()
    return {"session": session, "today_focus_min": summary["today_focus_min"], "week_focus_min": summary["week_focus_min"]}


@app.post("/api/schedule/blocks", status_code=201)
def add_block(body: BlockCreate, ctx=Depends(auth)):
    uid = ctx["user"]["id"]
    if schedule.minutes(body.end) <= schedule.minutes(body.start):
        raise HTTPException(422, "end must be after start")
    day = body.date or _today(ctx["user"])
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        if body.task_id is not None:
            _need_task(db, body.task_id, uid)
        bid = seed.add_block(db, uid, day, body.start, body.end, body.title, body.title, "human", "focus", task_id=body.task_id)
        schedule.recompute_conflicts(db, uid, day)
    bump()
    return {"id": bid}


@app.patch("/api/schedule/blocks/{block_id}")
def patch_block(block_id: int, body: BlockPatch, ctx=Depends(auth)):
    uid = ctx["user"]["id"]
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT * FROM schedule_blocks WHERE id=? AND user_id=?", (block_id, uid)).fetchone()
        if not row:
            raise HTTPException(404, "block not found")
        new_start = body.start or row["start_time"]
        new_end = body.end or row["end_time"]
        new_date = body.date or row["date"]
        if schedule.minutes(new_end) <= schedule.minutes(new_start):
            raise HTTPException(422, "end must be after start")
        db.execute("UPDATE schedule_blocks SET start_time=?, end_time=?, date=? WHERE id=? AND user_id=?",
                   (new_start, new_end, new_date, block_id, uid))
        schedule.recompute_conflicts(db, uid, row["date"])
        if new_date != row["date"]:
            schedule.recompute_conflicts(db, uid, new_date)
    bump()
    return {"ok": True, "start": new_start, "end": new_end, "date": new_date}


@app.delete("/api/schedule/blocks/{block_id}")
def delete_block(block_id: int, ctx=Depends(auth)):
    uid = ctx["user"]["id"]
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT * FROM schedule_blocks WHERE id=? AND user_id=?", (block_id, uid)).fetchone()
        if not row:
            raise HTTPException(404, "block not found")
        trash_id = trash.archive_item(
            db, user_id=uid, cabin="schedule", entity_kind="schedule_block", original_id=block_id,
            title_zh=row["title_zh"], title_en=row["title_en"],
            subtitle_zh=f"{row['date']} {row['start_time']}–{row['end_time']}",
            subtitle_en=f"{row['date']} {row['start_time']}–{row['end_time']}",
            payload={"block": dict(row)},
        )
        db.execute("DELETE FROM schedule_blocks WHERE id=? AND user_id=?", (block_id, uid))
        schedule.recompute_conflicts(db, uid, row["date"])
    bump()
    return {"ok": True, "trash_id": trash_id}


@app.post("/api/schedule/timebox", status_code=201)
def timebox_task(body: TimeboxReq, ctx=Depends(auth)):
    uid = ctx["user"]["id"]
    day = body.date or _today(ctx["user"])
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        task = _need_task(db, body.task_id, uid)
        if body.start or body.end:
            if not body.start or not body.end or body.end <= body.start:
                raise HTTPException(422, "explicit timebox requires a valid start and end")
            start_s, end_s = body.start, body.end
            problem = schedule.placement_error(db, uid, day, start_s, end_s, project_id=task["project_id"])
            if problem:
                raise HTTPException(409, f"timebox unavailable ({problem}); shorten, split or choose another day")
        else:
            slots = schedule.upcoming_slots(db, uid, day, body.duration_min, capacity=ctx["user"]["daily_capacity_hours"],
                                            project_id=task["project_id"])
            if not slots:
                raise HTTPException(409, "no free slot is available for this timebox")
            start_s, end_s = slots[0]["start"], slots[0]["end"]
        bid = seed.add_block(db, uid, day, start_s, end_s, task["title_zh"], task["title_en"], "human", "focus",
                             source="timebox", task_id=task["id"])
        if task["status"] == "backlog" and _task_role(db, task, uid) in ROLES_WRITE:
            db.execute("UPDATE tasks SET status='in_progress', updated_at=? WHERE id=?", (int(time.time()), task["id"]))
        schedule.recompute_conflicts(db, uid, day)
    bump()
    return {"id": bid, "date": day, "start": start_s, "end": end_s}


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
    uid, user = ctx["user"]["id"], ctx["user"]
    day = body.target_date or _today(user)
    token = secrets.token_urlsafe(12)
    with get_db() as db:
        db.execute(
            "INSERT INTO booking_links(user_id,token,title_zh,title_en,duration_min,peer_tz,target_date,active,created_at)"
            " VALUES(?,?,?,?,?,?,?,1,?)",
            (uid, token, body.title_zh, body.title_en, body.duration_min, body.peer_tz, day, int(time.time())),
        )
    bump()
    return JSONResponse({"token": token, "path": f"/?meet={token}", "target_date": day},
                        status_code=201, headers=PUBLIC_LINK_HEADERS)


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
def _delegation_settings_dict(row) -> dict:
    return {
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
        "directory": directory,
    }


def _create_delegated_triage(db, host_user, proposer_label: str, body: DelegationProposalReq) -> int:
    host_uid = host_user["id"]
    host_tz = host_user["home_timezone"]
    hc = timezones.city_code(host_tz)
    if body.kind == "schedule":
        if not body.date or not body.start or not body.end:
            raise HTTPException(422, "date, start and end are required for schedule proposals")
        if schedule.minutes(body.end) <= schedule.minutes(body.start):
            raise HTTPException(422, "end must be after start")
        src_tz = body.proposer_tz if (body.proposer_tz and timezones.valid_tz(body.proposer_tz)) else host_tz
        src_day = date.fromisoformat(body.date)
        s_h, s_m = (int(v) for v in body.start.split(":"))
        e_h, e_m = (int(v) for v in body.end.split(":"))
        dt_start = datetime(src_day.year, src_day.month, src_day.day, s_h, s_m, tzinfo=ZoneInfo(src_tz)).astimezone(ZoneInfo(host_tz))
        dt_end = datetime(src_day.year, src_day.month, src_day.day, e_h, e_m, tzinfo=ZoneInfo(src_tz)).astimezone(ZoneInfo(host_tz))
        host_date = dt_start.date().isoformat()
        host_start = dt_start.strftime("%H:%M")
        host_end = dt_end.strftime("%H:%M") if dt_end.date() == dt_start.date() else "23:45"
        if schedule.minutes(host_end) <= schedule.minutes(host_start):
            host_end = schedule.clock(min(schedule.minutes(host_start) + 45, 23 * 60 + 45))
        free = schedule.is_slot_free(db, host_uid, host_date, host_start, host_end)
        conflict_zh = "冲突检测：该时段当前空闲，可直接排入" if free else "冲突预警：与现有日程或屏蔽时段重叠，接受后可一键重排"
        conflict_en = "Conflict check: slot is free" if free else "Conflict warning: overlaps existing block; can reflow after accepting"
        src_city = timezones.city_code(src_tz)
        tz_hint_zh = f" · 对方时间 {body.start}–{body.end} {src_city}" if src_tz != host_tz else ""
        tz_hint_en = f" · Peer {body.start}–{body.end} {src_city}" if src_tz != host_tz else ""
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
        cur = _ensure_delegation_settings(db, uid)
        link_enabled = int(body.link_enabled) if body.link_enabled is not None else cur["link_enabled"]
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
            "UPDATE user_delegation_settings SET link_enabled=?, passcode_hash=?, allow_view_schedule=?, "
            "schedule_detail_tier=?, include_trips=?, allow_propose=?, updated_at=? WHERE user_id=?",
            (link_enabled, passcode_hash, allow_view, tier, include_trips, allow_propose, int(time.time()), uid),
        )
        updated = db.execute("SELECT * FROM user_delegation_settings WHERE user_id=?", (uid,)).fetchone()
    bump()
    return _delegation_settings_dict(updated)


@app.post("/api/delegation/settings/rotate-token")
def rotate_delegation_token(ctx=Depends(auth)):
    uid = ctx["user"]["id"]
    with get_db() as db:
        _ensure_delegation_settings(db, uid)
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
        peer = db.execute("SELECT id, username, display_name FROM users WHERE username=? AND is_active=1", (username,)).fetchone()
        if not peer or peer["id"] == uid:
            raise HTTPException(404, "user not found")
        now_ts = int(time.time())
        db.execute(
            "INSERT INTO user_delegation_grants("
            "host_user_id,grantee_user_id,allow_view_schedule,schedule_detail_tier,include_trips,allow_propose,created_at,updated_at)"
            " VALUES(?,?,?,?,?,?,?,?) "
            "ON CONFLICT(host_user_id, grantee_user_id) DO UPDATE SET "
            "allow_view_schedule=excluded.allow_view_schedule, schedule_detail_tier=excluded.schedule_detail_tier, "
            "include_trips=excluded.include_trips, allow_propose=excluded.allow_propose, updated_at=excluded.updated_at",
            (uid, peer["id"], int(body.allow_view_schedule), body.schedule_detail_tier,
             int(body.include_trips), int(body.allow_propose), now_ts, now_ts),
        )
    bump()
    return {"ok": True, "username": peer["username"]}


@app.delete("/api/delegation/grants/{username}")
def revoke_delegation_grant(username: str, ctx=Depends(auth)):
    uid = ctx["user"]["id"]
    with get_db() as db:
        peer = db.execute("SELECT id FROM users WHERE username=?", (username,)).fetchone()
        if peer:
            db.execute("DELETE FROM user_delegation_grants WHERE host_user_id=? AND grantee_user_id=?", (uid, peer["id"]))
    bump()
    return {"ok": True}


@app.get("/api/delegation/peers/{username}/schedule")
def peer_shared_schedule(username: str, start_date: str | None = None, ctx=Depends(auth)):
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
        host_user = {"id": row["host_id"], "username": row["username"], "display_name": row["display_name"], "home_timezone": row["home_timezone"]}
        if start_date:
            try:
                day_start = date.fromisoformat(start_date)
            except ValueError as exc:
                raise HTTPException(422, "invalid start_date") from exc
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
            "SELECT g.allow_propose, u.id AS host_id, u.username, u.display_name, u.home_timezone "
            "FROM user_delegation_grants g JOIN users u ON u.id=g.host_user_id "
            "WHERE u.username=? AND g.grantee_user_id=? AND u.is_active=1",
            (username, uid),
        ).fetchone()
        if not row or not row["allow_propose"]:
            raise HTTPException(403, "propose permission not granted")
        host_user = {"id": row["host_id"], "username": row["username"], "display_name": row["display_name"], "home_timezone": row["home_timezone"]}
        if body.kind == "schedule" and not body.proposer_tz:
            body = body.model_copy(update={"proposer_tz": ctx["user"]["home_timezone"]})
        tid = _create_delegated_triage(db, host_user, proposer_label, body)
    bump()
    return {"ok": True, "triage_id": tid}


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
            try:
                day_start = date.fromisoformat(start_date)
            except ValueError as exc:
                raise HTTPException(422, "invalid start_date", headers=PUBLIC_LINK_HEADERS) from exc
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
        tid = _create_delegated_triage(db, host_user, proposer, body)
    bump()
    return JSONResponse({"ok": True, "triage_id": tid}, status_code=201, headers=PUBLIC_LINK_HEADERS)


# ---- life vault & daily rituals ----
def _habits(db, uid: int, today: date, habit_id: str | None = None) -> list[dict]:
    scope = "user_id=:uid"
    params = {"uid": uid, "today": today.isoformat(), "first": (today - timedelta(days=13)).isoformat()}
    habit_scope = log_scope = scope
    if habit_id is not None:
        params["habit_id"] = habit_id
        habit_scope += " AND id=:habit_id"
        log_scope += " AND habit_id=:habit_id"
    habits = {row["id"]: {**dict(row), "logs": []} for row in db.execute(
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
    user = ctx["user"]
    cadence = body.cadence or "daily"
    target = _habit_target(cadence, body.target_per_week)
    hid, stamp = uuid4().hex, schedule.utc_stamp(datetime.now(UTC))
    with get_db() as db:
        db.execute(
            "INSERT INTO habits(id,user_id,title,cadence,target_per_week,active,created_at) VALUES(?,?,?,?,?,?,?)",
            (hid, user["id"], body.title, cadence, target, int(body.active is not False), stamp),
        )
        habit = _habits(db, user["id"], date.fromisoformat(_today(user)), hid)[0]
    bump()
    return habit


@app.patch("/api/habits/{habit_id}")
def patch_habit(habit_id: str, body: HabitPatch, ctx=Depends(auth)):
    user = ctx["user"]
    changes = body.model_dump(exclude_none=True)
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        habit = db.execute("SELECT * FROM habits WHERE id=? AND user_id=?", (habit_id, user["id"])).fetchone()
        if habit is None:
            raise HTTPException(404, "habit not found")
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
def delete_habit(habit_id: str, ctx=Depends(auth)):
    uid = ctx["user"]["id"]
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        h = db.execute("SELECT * FROM habits WHERE id=? AND user_id=?", (habit_id, uid)).fetchone()
        if not h:
            raise HTTPException(404, "habit not found")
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
        db.execute(
            "INSERT INTO habit_logs(id,habit_id,user_id,log_date,created_at) VALUES(?,?,?,?,?) "
            "ON CONFLICT(habit_id,log_date) DO UPDATE SET done=1-habit_logs.done",
            (uuid4().hex, habit_id, user["id"], body.log_date, schedule.utc_stamp(datetime.now(UTC))),
        )
        result = _habits(db, user["id"], date.fromisoformat(today), habit_id)[0]
    bump()
    return result


def _journal_entries(db, uid: int, limit: int = -1) -> list[dict]:
    return [dict(row) for row in db.execute(
        "SELECT * FROM journal_entries WHERE user_id=? ORDER BY entry_date DESC, created_at DESC, rowid DESC LIMIT ?",
        (uid, limit),
    )]


@app.get("/api/journal")
def list_journal(ctx=Depends(auth)):
    with get_db() as db:
        return {"journal_entries": _journal_entries(db, ctx["user"]["id"])}


@app.post("/api/journal", status_code=201)
def create_journal_entry(body: JournalCreate, ctx=Depends(auth)):
    user = ctx["user"]
    stamp = schedule.utc_stamp(datetime.now(UTC))
    entry_id = uuid4().hex
    with get_db() as db:
        db.execute(
            "INSERT INTO journal_entries(id,user_id,entry_date,mood,title,body,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?)",
            (entry_id, user["id"], body.entry_date or _today(user), body.mood or "calm", body.title or "", body.body, stamp, stamp),
        )
        return_value = dict(db.execute(
            "SELECT * FROM journal_entries WHERE id=? AND user_id=?", (entry_id, user["id"]),
        ).fetchone())
    bump()
    return return_value


@app.patch("/api/journal/{entry_id}")
def patch_journal_entry(entry_id: str, body: JournalPatch, ctx=Depends(auth)):
    uid = ctx["user"]["id"]
    changes = body.model_dump(exclude_none=True)
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        entry = db.execute("SELECT * FROM journal_entries WHERE id=? AND user_id=?", (entry_id, uid)).fetchone()
        if entry is None:
            raise HTTPException(404, "journal entry not found")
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
    return dict(entry)


@app.delete("/api/journal/{entry_id}")
def delete_journal_entry(entry_id: str, ctx=Depends(auth)):
    uid = ctx["user"]["id"]
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT * FROM journal_entries WHERE id=? AND user_id=?", (entry_id, uid)).fetchone()
        if not row:
            raise HTTPException(404, "journal entry not found")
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
    uid = ctx["user"]["id"]
    with get_db() as db:
        vid = seed.add_vault_item(db, uid, body.kind, body.title, body.title, body.expiry_date, body.cadence_days, body.note, body.note)
        db.execute(
            "UPDATE life_vault SET amount=?, currency=?, billing_cycle=? WHERE id=?",
            (body.amount, body.currency, body.billing_cycle, vid),
        )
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
                             live["prompt_tokens"], live["completion_tokens"], "Life Vault parse")
            return {"draft": live["draft"], "engine": llm.last_call_diagnostic()}
    local = travel.parse_vault_local(body.text)
    return {"draft": local, "engine": llm.last_call_diagnostic()}


@app.patch("/api/life/vault/{item_id}")
def patch_vault_item(item_id: int, body: VaultPatch, ctx=Depends(auth)):
    uid = ctx["user"]["id"]
    with get_db() as db:
        row = db.execute("SELECT * FROM life_vault WHERE id=? AND user_id=?", (item_id, uid)).fetchone()
        if not row:
            raise HTTPException(404, "vault item not found")
        new_expiry = body.expiry_date or row["expiry_date"]
        if body.renew_days:
            base = max(date.fromisoformat(row["expiry_date"]), date.fromisoformat(_today(ctx["user"])))
            new_expiry = (base + timedelta(days=body.renew_days)).isoformat()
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
def delete_vault_item(item_id: int, ctx=Depends(auth)):
    uid = ctx["user"]["id"]
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT * FROM life_vault WHERE id=? AND user_id=?", (item_id, uid)).fetchone()
        if not row:
            raise HTTPException(404, "vault item not found")
        trash_id = trash.archive_item(
            db, user_id=uid, cabin="life", entity_kind="vault_item", original_id=item_id,
            title_zh=row["title_zh"], title_en=row["title_en"],
            subtitle_zh=f"{row['kind']} · {row['expiry_date']}", subtitle_en=f"{row['kind']} · {row['expiry_date']}",
            payload={"vault_item": dict(row)},
        )
        db.execute("DELETE FROM life_vault WHERE id=? AND user_id=?", (item_id, uid))
    bump()
    return {"ok": True, "trash_id": trash_id}


@app.post("/api/rituals/kickoff")
def ritual_kickoff(body: KickoffReq, ctx=Depends(auth)):
    uid, user = ctx["user"]["id"], ctx["user"]
    today = _today(user)
    slotted = 0
    with get_db() as db:
        db.execute("UPDATE users SET daily_capacity_hours=? WHERE id=?", (body.capacity_hours, uid))
        skipped = []
        for tid in dict.fromkeys(body.task_ids):
            task = db.execute("SELECT * FROM tasks WHERE id=?", (tid,)).fetchone()
            role = _task_role(db, task, uid)
            if role is None or task["status"] == "done":
                skipped.append({"id": tid, "reason": "unavailable"})
                continue
            if db.execute("SELECT 1 FROM schedule_blocks WHERE user_id=? AND date=? AND task_id=?",
                          (uid, today, tid)).fetchone():
                continue
            dur = max(15, min(120, int(task["estimate_min"] or (task["appetite_blocks"] or 1) * 45)))
            slots = schedule.upcoming_slots(db, uid, today, dur, capacity=body.capacity_hours, project_id=task["project_id"])
            if not slots:
                reason = "capacity" if round(schedule.planned_hours(db, uid, today) * 60) + dur > round(body.capacity_hours * 60) else "no_slot"
                alternatives = []
                if dur > 15:
                    short = schedule.upcoming_slots(db, uid, today, 15, capacity=body.capacity_hours,
                                                    project_id=task["project_id"])
                    if short:
                        alternatives.append({"date": today, "duration_min": 15, **short[0]})
                tomorrow = (date.fromisoformat(today) + timedelta(days=1)).isoformat()
                later = schedule.upcoming_slots(db, uid, tomorrow, dur, capacity=body.capacity_hours,
                                                project_id=task["project_id"])
                if later:
                    alternatives.append({"date": tomorrow, "duration_min": dur, **later[0]})
                skipped.append({"id": tid, "reason": reason, "alternatives": alternatives})
                continue
            seed.add_block(db, uid, today, slots[0]["start"], slots[0]["end"], task["title_zh"], task["title_en"],
                           "human", "focus", source="kickoff", task_id=tid)
            slotted += 1
            if task["status"] == "backlog" and role in ROLES_WRITE:
                db.execute("UPDATE tasks SET status='in_progress', updated_at=? WHERE id=?", (int(time.time()), tid))
        schedule.recompute_conflicts(db, uid, today)
        extra_zh = f" 另有 {len(skipped)} 项未排入，剩余容量或空档不足。可缩短、拆分或改天安排。" if skipped else ""
        extra_en = f" {len(skipped)} unscheduled due to capacity or availability. Shorten, split or pick another day." if skipped else ""
        seed.add_triage(
            db, uid, "briefing", "navi", "kickoff",
            f"晨间开舱完成：今日容量锁为 {body.capacity_hours:.1f} 小时，已自动排入 {slotted} 个专注块。{extra_zh}",
            f"Morning kickoff complete: capacity set to {body.capacity_hours:.1f}h, auto-slotted {slotted} focus block(s).{extra_en}",
        )
    bump()
    return {"ok": True, "slotted": slotted, "skipped": skipped, "capacity_hours": body.capacity_hours}


@app.post("/api/rituals/shutdown")
def ritual_shutdown(body: ShutdownReq, ctx=Depends(auth)):
    uid, user = ctx["user"]["id"], ctx["user"]
    today = _today(user)
    tomorrow = (date.fromisoformat(today) + timedelta(days=1)).isoformat()
    rolled = 0
    with get_db() as db:
        db.execute("UPDATE users SET focus_dnd=? WHERE id=?", (int(body.enable_dnd), uid))
        remaining = 0
        if body.roll_unfinished:
            rows = db.execute(
                "SELECT b.id,b.start_time,b.end_time,t.project_id FROM schedule_blocks b LEFT JOIN tasks t ON b.task_id=t.id "
                "WHERE b.user_id=? AND b.date=? AND track='human' AND kind='focus' AND conflict=1 ORDER BY b.start_time,b.id",
                (uid, today),
            ).fetchall()
            for r in rows:
                duration = schedule.minutes(r["end_time"]) - schedule.minutes(r["start_time"])
                slots = schedule.upcoming_slots(db, uid, tomorrow, duration, capacity=user["daily_capacity_hours"],
                                                project_id=r["project_id"])
                if not slots:
                    remaining += 1
                    continue
                start, end = r["start_time"], r["end_time"]
                if not schedule.is_slot_free(db, uid, tomorrow, start, end, project_id=r["project_id"]):
                    start, end = slots[0]["start"], slots[0]["end"]
                db.execute("UPDATE schedule_blocks SET date=?,start_time=?,end_time=?,conflict=0 WHERE id=?",
                           (tomorrow, start, end, r["id"]))
                rolled += 1
            schedule.recompute_conflicts(db, uid, today)
            schedule.recompute_conflicts(db, uid, tomorrow)
        if body.note:
            stamp = schedule.utc_stamp(datetime.now(UTC))
            db.execute(
                "INSERT INTO journal_entries(id,user_id,entry_date,body,source,created_at,updated_at) "
                "VALUES(?,?,?,?,'shutdown',?,?) "
                "ON CONFLICT(user_id,entry_date) WHERE source='shutdown' "
                "DO UPDATE SET body=excluded.body, updated_at=excluded.updated_at",
                (uuid4().hex, uid, today, body.note, stamp, stamp),
            )
        note_zh = f" 复盘：{body.note}" if body.note else ""
        note_en = f" Reflection: {body.note}" if body.note else ""
        dnd_zh, dnd_en = ("已开启", "enabled") if body.enable_dnd else ("已关闭", "disabled")
        extra_zh = f" 明天没有足够空档，{remaining} 项仍在今天。" if remaining else ""
        extra_en = f" {remaining} left today, no room tomorrow." if remaining else ""
        seed.add_triage(
            db, uid, "briefing", "navi", "shutdown",
            f"晚间关舱完成：已顺延 {rolled} 个冲突专注块至明日，专注静默{dnd_zh}。{extra_zh}{note_zh}".strip(),
            f"Evening shutdown complete: rolled {rolled} conflicting focus block(s) to tomorrow; Focus DND {dnd_en}.{extra_en}{note_en}".strip(),
        )
    bump()
    return {"ok": True, "rolled": rolled, "remaining": remaining, "focus_dnd": body.enable_dnd}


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
def reflow(dry_run: bool = False, date: str | None = None, ctx=Depends(auth)):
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
        result = schedule.reflow(db, uid, day, dry_run=dry_run)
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


@app.post("/api/agents/runs/{run_id}/undo")
def undo_duty(run_id: str, ctx=Depends(auth)):
    with get_db() as db:
        try:
            run = heartbeat.undo_autopilot_run(db, ctx["user"]["id"], run_id)
        except LookupError as exc:
            raise HTTPException(404, "duty run not found") from exc
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc
    bump()
    return run


@app.patch("/api/agents/{agent_id}")
def patch_agent(agent_id: int, body: AgentPatch, ctx=Depends(auth)):
    changes = {k: v for k, v in {
        "autonomy_gear": body.autonomy_gear,
        "animal_id": body.animal_id,
        "avatar_style": body.avatar_style,
        "primary_model": body.primary_model,
        "fallback_model": body.fallback_model,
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
def notification_policy_update(body: NotificationPolicy, ctx=Depends(auth)):
    with get_db() as db:
        result = notify.set_policy(db, ctx["user"]["id"], **body.model_dump())
    bump()
    return result


@app.patch("/api/channels/{channel_id}")
def patch_channel(channel_id: int, body: ChannelPatch, ctx=Depends(auth)):
    changes = {k: (int(v) if isinstance(v, bool) else v) for k, v in body.model_dump().items() if v is not None}
    with get_db() as db:
        row = db.execute("SELECT id FROM notification_channels WHERE id=? AND user_id=?", (channel_id, ctx["user"]["id"])).fetchone()
        if not row:
            raise HTTPException(404, "channel not found")
        for key, value in changes.items():
            db.execute(f"UPDATE notification_channels SET {key}=? WHERE id=?", (value, channel_id))
    bump()
    return {"ok": True}


class PushSubscribeReq(Body):
    endpoint: str = Field(min_length=12, max_length=2048)
    p256dh: str = Field(min_length=40, max_length=256)
    auth: str = Field(min_length=16, max_length=128)
    device_label: str = Field(default="", max_length=80)
    direct_client_id: str = Field(default="", max_length=80)


class DirectPushSubscribeReq(Body):
    client_id: str = Field(min_length=8, max_length=80, pattern="^[A-Za-z0-9_-]+$")
    device_label: str = Field(default="", max_length=80)


class QuickIngestReq(Body):
    visibility: Literal["shared", "private"] | None = None
    text: str = Field(default="", max_length=6000)
    image_data_url: str = Field(default="", max_length=4_500_000)
    filename: str = Field(default="", max_length=120)
    target: Literal["auto", "booking", "expense", "vault", "task"] = "auto"
    trip_id: int | None = None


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
    if re.search(r"\b([A-Z]{2}\d{2,4}|[GD]\d{2,4})\b", raw.upper()) or re.search(
        r"航班|机票|登机|航站楼|入住|退房|酒店|旅馆|民宿|确认号|flight|hotel|ryokan|check-in|boarding",
        low,
    ):
        return "booking"
    if re.search(
        r"护照|签证|身份证|驾照|订阅|会员|续费|到期|年付|月付|icloud|netflix|spotify|chatgpt|passport|visa|subscription",
        low,
    ):
        return "vault"
    if has_trip and re.search(r"合计|总计|小票|消费|买单|jpy|日元|円|usd|eur|gbp|hkd|sgd|[¥￥$€£]\s*\d+|\d+\s*元", low):
        return "expense"
    return "task"


@app.get("/api/pwa/status")
def pwa_status(ctx=Depends(auth)):
    uid = ctx["user"]["id"]
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        _, vapid_pub = webpush.get_or_create_vapid_keys(db)
        ingest_token = _get_or_create_ingest_token(db, uid)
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
            }
            for r in db.execute(
                "SELECT id, endpoint, direct_client_id, device_label, created_at, last_used_at FROM push_subscriptions WHERE user_id=? ORDER BY id DESC",
                (uid,),
            ).fetchall()
        ]
    return {
        "vapid_public_key": vapid_pub,
        "subscriptions": subs,
        "ingest_token": ingest_token,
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


@app.post("/api/pwa/push/subscribe", status_code=201)
def pwa_push_subscribe(body: PushSubscribeReq, request: Request, ctx=Depends(auth)):
    uid = ctx["user"]["id"]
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
        if direct_cid:
            db.execute(
                "DELETE FROM push_subscriptions WHERE user_id=? AND endpoint=?",
                (uid, f"{webpush.DIRECT_ENDPOINT_PREFIX}{direct_cid}"),
            )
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


@app.post("/api/pwa/push/subscribe/direct", status_code=201)
def pwa_push_subscribe_direct(body: DirectPushSubscribeReq, request: Request, ctx=Depends(auth)):
    uid = ctx["user"]["id"]
    ua = (request.headers.get("user-agent") or "")[:200]
    model_hint = (request.headers.get("sec-ch-ua-model") or "").strip('" ')[:60]
    label = _infer_push_device_label(ua, body.device_label, model_hint)
    cid = body.client_id.strip()
    endpoint = f"{webpush.DIRECT_ENDPOINT_PREFIX}{cid}"
    now_ts = int(time.time())
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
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
def pwa_push_pull(client_id: str, ctx=Depends(auth)):
    uid = ctx["user"]["id"]
    cid = "".join(ch for ch in (client_id or "").strip() if ch.isalnum() or ch in ("_", "-"))[:80]
    if len(cid) < 8:
        raise HTTPException(400, "invalid client_id")
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        now_ts = int(time.time())
        trip_notifications.prune_direct_queue(db, uid, cid, now_ts)
        rows = db.execute(
            "SELECT id, title, body, url, badge, tag, created_at FROM direct_notification_queue "
            "WHERE user_id=? AND client_id=? AND delivered_at IS NULL AND created_at>=? "
            "ORDER BY id ASC LIMIT 20",
            (uid, cid, now_ts - 86400),
        ).fetchall()
        if rows:
            ids = [r["id"] for r in rows]
            marks = ",".join("?" for _ in ids)
            db.execute(f"UPDATE direct_notification_queue SET delivered_at=? WHERE id IN ({marks})", (now_ts, *ids))
            db.execute(
                "UPDATE push_subscriptions SET last_used_at=? WHERE user_id=? AND (endpoint=? OR direct_client_id=?)",
                (now_ts, uid, f"{webpush.DIRECT_ENDPOINT_PREFIX}{cid}", cid),
            )
        pending_count = db.execute(
            "SELECT COUNT(*) FROM triage_items WHERE user_id=? AND tier='action' AND status='pending'",
            (uid,),
        ).fetchone()[0]
    return {"items": [dict(r) for r in rows], "badge": int(pending_count)}


@app.delete("/api/pwa/push/subscriptions/{sub_id}")
def pwa_push_unsubscribe(sub_id: int, ctx=Depends(auth)):
    uid = ctx["user"]["id"]
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        cur = db.execute("DELETE FROM push_subscriptions WHERE id=? AND user_id=?", (sub_id, uid))
        if cur.rowcount == 0:
            raise HTTPException(404, "subscription not found")
    bump()
    return {"ok": True}


@app.post("/api/pwa/push/test")
def pwa_push_test(ctx=Depends(auth)):
    uid = ctx["user"]["id"]
    lang = "en" if ctx["user"]["locale"] == "en" else "zh"
    title = "Orbit 桌面通知已就绪" if lang == "zh" else "Orbit notifications are live"
    msg = (
        "锁屏提醒、日程简报与快捷导入回执将直接送达本机。"
        if lang == "zh"
        else "Lock-screen alerts, daily briefings, and quick-import receipts will arrive right here."
    )
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        subs = db.execute("SELECT * FROM push_subscriptions WHERE user_id=? ORDER BY id", (uid,)).fetchall()
        if not subs:
            raise HTTPException(400, "no push subscriptions registered")
        pending_count = db.execute(
            "SELECT COUNT(*) FROM triage_items WHERE user_id=? AND tier='action' AND status='pending'",
            (uid,),
        ).fetchone()[0]
        sent = 0
        results = []
        now_ts = int(time.time())
        for sub in subs:
            ok, code, info = webpush.deliver_subscription_push(
                db,
                uid,
                dict(sub),
                {"title": title, "body": msg, "url": "/#triage", "badge": int(pending_count), "tag": "orbit-test"},
            )
            if ok:
                sent += 1
            results.append({"id": sub["id"], "device_label": sub["device_label"], "ok": ok, "status": code, "detail": info})
            log_status = "delivered_direct" if (ok and info.startswith(("queued", "direct"))) else ("delivered_webpush" if ok else "webpush_error")
            db.execute(
                "INSERT INTO notification_logs(user_id,provider,title,status,detail,created_at) VALUES(?,?,?,?,?,?)",
                (uid, "PWA Push", title, log_status, f"{sub['device_label']} · {info}", now_ts),
            )
    bump()
    return {"sent": sent, "total": len(subs), "results": results}


@app.post("/api/pwa/ingest-token/rotate")
def pwa_rotate_ingest_token(ctx=Depends(auth)):
    uid = ctx["user"]["id"]
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        token = _get_or_create_ingest_token(db, uid, rotate=True)
    return {"ingest_token": token}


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
    with get_db() as db:
        trips = [
            dict(r)
            for r in db.execute(
                "SELECT p.*, m.role FROM projects p JOIN project_members m ON m.project_id=p.id "
                "WHERE m.user_id=? AND p.domain='trip' AND m.role IN ('owner','editor') "
                "ORDER BY CASE WHEN p.end_date >= ? THEN 0 ELSE 1 END, p.start_date ASC, p.id DESC",
                (uid, today_str),
            ).fetchall()
        ]
    chosen_trip = next((p for p in trips if p["id"] == body.trip_id), None) if body.trip_id else next(iter(trips), None)
    if body.trip_id and chosen_trip is None:
        raise HTTPException(404, "writable trip not found")
    resolved = _detect_quick_ingest_target(body.text, bool(body.image_data_url), chosen_trip is not None) if body.target == "auto" else body.target
    now_ts = int(time.time())

    if resolved == "booking":
        original = None
        if body.image_data_url:
            try:
                declared, raw = trip_hub.parse_data_url(body.image_data_url)
                mime, ext = trip_hub.verify_vault_bytes(raw, declared, body.filename)
                original = (raw, mime, ext)
            except ValueError as exc:
                raise HTTPException(422, str(exc)) from exc
        if not chosen_trip:
            with get_db() as db:
                db.execute("BEGIN IMMEDIATE")
                slug = f"quick-trip-{now_ts}"
                cur = db.execute(
                    "INSERT INTO projects(owner_id,slug,name_zh,name_en,description_zh,description_en,visibility,cycle_label,"
                    "domain,timezone,start_date,end_date,destination_zh,destination_en,created_at,updated_at) "
                    "VALUES(?,?,?,?,?,?,'private','','trip',?,?,?,?,'',?,?)",
                    (uid, slug, "快捷导入行程", "Quick Imported Trip", "", "", user["home_timezone"], today_str, today_str, "待确认目的地", now_ts, now_ts),
                )
                tid = int(cur.lastrowid)
                db.execute("INSERT INTO project_members(project_id,user_id,role,joined_at) VALUES(?,?,'owner',?)", (tid, uid, now_ts))
                chosen_trip = dict(db.execute("SELECT * FROM projects WHERE id=?", (tid,)).fetchone())
        with get_db() as db:
            drafts, _, extracted_text = _parse_trip_file_or_text(
                db, uid, chosen_trip, text=body.text, filename=body.filename, file_data_url=body.image_data_url or "",
            )
        if original:
            drafts = [d for d in drafts if d.get("engine") != "image-fallback"]
        created_ids = []
        saved_document = None
        with get_db() as db:
            db.execute("BEGIN IMMEDIATE")
            current_trip = _need_trip(db, chosen_trip["id"], uid, write=True)
            roster = _trip_traveler_roster(db, chosen_trip["id"], current_trip)
            if original:
                raw, mime, ext = original
                saved_document = trip_hub.save_vault_document(
                    db, project_id=chosen_trip["id"], raw=raw, mime_type=mime, ext=ext,
                    original_name=body.filename or f"booking.{ext}", uploader_user_id=uid,
                    uploader_name=user["display_name"] or user["username"],
                    visibility=body.visibility,
                    doc_kind=trip_hub.infer_doc_kind(body.filename, extracted_text or body.text, drafts),
                    extracted_text=extracted_text,
                    parsed_summary=travel.booking_summary(drafts),
                )
            for d in drafts:
                track = [user["username"]] if d["kind"] == "transit" and len(roster) > 1 else []
                created_ids.append(_record_booking(db, current_trip, d, track, user["username"], saved_document["id"] if saved_document else None))
            if drafts:
                summary = f"{drafts[0].get('badge') or ''} {drafts[0]['title_zh']}".strip()
            else:
                summary = saved_document["original_name"] if saved_document else ""
            if len(drafts) > 1:
                summary += f" 等 {len(drafts)} 项"
            if via_token:
                notify.dispatch_notification(
                    db, user, "Roam 快捷导入成功", f"已录入行程：{summary}", tier="briefing", force=False, url="/#trips",
                )
        bump()
        return {"ok": True, "kind": "booking", "cabin": "trips", "trip_id": chosen_trip["id"], "ids": created_ids, "summary": summary,
                "document_id": saved_document["id"] if saved_document else None}

    if resolved == "expense" and chosen_trip:
        parsed = travel.parse_receipt_local(body.text)
        with get_db() as db:
            db.execute("BEGIN IMMEDIATE")
            cur = db.execute(
                "INSERT INTO trip_expenses(project_id,payer,amount,currency,category,title_zh,title_en,created_at,user_id,beneficiaries_json) "
                "VALUES(?,?,?,?,?,?,?,?,?,?)",
                (chosen_trip["id"], user["username"], parsed["amount"], parsed["currency"], parsed["category"],
                 parsed["title"], parsed["title"], now_ts, uid, "[]"),
            )
            eid = int(cur.lastrowid)
            summary = f"{parsed['title']} · {parsed['currency']} {parsed['amount']:g}"
            if via_token:
                notify.dispatch_notification(
                    db, user, "Roam 已记入同行账本", summary, tier="briefing", force=False, url="/#trips",
                )
        bump()
        return {"ok": True, "kind": "expense", "cabin": "trips", "trip_id": chosen_trip["id"], "id": eid, "summary": summary}

    if resolved == "vault":
        parsed = travel.parse_vault_local(body.text, today_str)
        with get_db() as db:
            db.execute("BEGIN IMMEDIATE")
            cur = db.execute(
                "INSERT INTO life_vault(user_id,kind,title_zh,title_en,expiry_date,cadence_days,note_zh,note_en,"
                "created_at,updated_at,amount,currency,billing_cycle) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (uid, parsed["kind"], parsed["title_zh"], parsed["title_en"], parsed["expiry_date"],
                 int(parsed["cadence_days"]), parsed["note"], parsed["note"], now_ts, now_ts,
                 float(parsed["amount"]), parsed["currency"], parsed["billing_cycle"]),
            )
            vid = int(cur.lastrowid)
            summary = f"{parsed['title_zh']}（到期 {parsed['expiry_date']}）"
            if via_token:
                notify.dispatch_notification(
                    db, user, "Iggy 已录入生活金库", summary, tier="briefing", force=False, url="/#life",
                )
        bump()
        return {"ok": True, "kind": "vault", "cabin": "life", "id": vid, "summary": summary}

    # Default: create a Work task
    lines = [ln.strip() for ln in body.text.splitlines() if ln.strip()]
    title = (lines[0] if lines else (body.filename or "快捷导入待办"))[:100]
    notes = "\n".join(lines[1:])[:2000] if len(lines) > 1 else ""
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        cur = db.execute(
            "INSERT INTO tasks(project_id,owner_id,title_zh,title_en,status,priority,assignee_kind,assignee,"
            "appetite_blocks,due_date,artifact_label_zh,artifact_label_en,is_milestone,notes_md,estimate_min,created_at,updated_at) "
            "VALUES(NULL,?,?,?,'backlog','P1','human',?,1,'','','',0,?,30,?,?)",
            (uid, title, title, user["username"], notes, now_ts, now_ts),
        )
        tid = int(cur.lastrowid)
        if via_token:
            notify.dispatch_notification(
                db, user, "Forge 已收入新待办", title, tier="briefing", force=False, url="/#work",
            )
    bump()
    return {"ok": True, "kind": "task", "cabin": "work", "id": tid, "summary": title}


@app.post("/api/notifications/test-briefing")
def test_morning_briefing(ctx=Depends(auth)):
    with get_db() as db:
        res = notify.build_morning_briefing(db, ctx["user"], force=False)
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
    return _store_chat_attachment(body, uid, mime, raw)


@app.put("/api/chat/attachments", status_code=201)
async def upload_chat_file(request: Request, ctx=Depends(auth)):
    body, raw, request_id = await _read_file_upload(request, AttachmentMetadata, agent_brain.MAX_PDF_ATTACHMENT_BYTES)
    uid = ctx["user"]["id"]

    def store():
        binding = resumable_upload.UploadBinding.from_bytes(request_id, raw, body.model_dump_json())
        return resumable_upload.direct_upload(
            uid, 0, binding, lambda: _store_chat_attachment(body, uid, _attachment_mime(body), raw, binding),
        )

    return await run_in_threadpool(store)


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
    if row["purged_at"] is not None:
        raise HTTPException(410, "attachment expired")
    return row


def _store_chat_attachment(body, uid, mime, raw, binding=None, *, transfer_request=None):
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
            if binding:
                db.execute("BEGIN IMMEDIATE")
                if transfer_request is not None:
                    _session(transfer_request, db)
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
        target_pid = body.project_id if body.project_id is not None else _pick_project(db, uid, "trip")
        if target_pid is None:
            raise HTTPException(404, "no writable trip found")
        _need_trip(db, target_pid, uid, write=True)
        if archive_candidate:
            proposed = archive_candidate.get("item_ids", [])
            allowed = {r[0] for r in db.execute(
                "SELECT id FROM trip_items WHERE project_id=? AND kind!='checklist'", (target_pid,),
            )}
            item_ids = [item for item in proposed if item in allowed]
        else:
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


def _message_row(m) -> dict:
    action = json.loads(m["action_json"]) if m["action_json"] else None
    results = []
    if action and action["kind"] == "structured_plan":
        results = action["results"]
        steps = []
        for item in action["queued"]:
            planned = item["action"]
            step = {"kind": planned["type"], "title": planned["title"], "title_en": planned.get("title_en", planned["title"])}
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
            if planned.get("start_time"):
                step.update(start=planned["start_time"], end=planned.get("end_time", ""))
            if planned["type"] == "create_trip":
                step.update(
                    destination=planned.get("destination", ""),
                    start_date=planned.get("start_date", ""),
                    end_date=planned.get("end_date", ""),
                )
            steps.append(step)
        action = {"kind": "manifest", "steps": steps} if steps else None
    return {"id": m["id"], "mode": m["mode"], "sender": m["sender_kind"], "speaker": m["speaker_slug"],
            "speaker_name": {"zh": m["speaker_zh"], "en": m["speaker_en"]},
            "content": {"zh": m["content_zh"], "en": m["content_en"]},
            "action": action, "action_state": m["action_state"], "action_results": results,
            "attachments": json.loads(m["attachments_json"]), "meta": json.loads(m["meta_json"])}


def _say(db, uid, pid, mode, slug, zh, en, action=None, *, observe_as=None, lang="zh", meta=None) -> None:
    if action and observe_as:
        steps = action["steps"] if action["kind"] == "manifest" else [action]
        agent_brain.record_chat_observations(db, uid, observe_as, lang, steps)
        action = {"kind": "structured_plan", "queued": [], "results": [
            {"type": step["kind"], "status": "observed", "title": step["title"]} for step in steps
        ]}
        zh, en = "已在观察模式下记录建议。", "Logged the proposals in Shadow mode."
    name = AGENT_NAMES[slug]
    db.execute(
        "INSERT INTO agent_messages(user_id,project_id,mode,sender_kind,speaker_slug,speaker_zh,speaker_en,content_zh,content_en,"
        "action_json,meta_json,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
        (uid, pid, mode, "agent", slug, name, name, zh, en, json.dumps(action, ensure_ascii=False) if action else "",
         json.dumps(meta or {}, ensure_ascii=False), int(time.time())),
    )


def _pick_project(db, uid: int, domain: str):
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


def _structured_chat_reply(plan: dict | None, explicit: dict | None, results: list[dict]) -> tuple[str, str]:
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
    if any(result["status"] == "observed" for result in results):
        return "已在观察模式下记录建议。", "Logged the proposals in Shadow mode."
    if any(result["status"] == "skipped" for result in results):
        return "部分建议未通过验证。下方列出了各项结果。", "Some proposed actions could not be verified. The results are shown below."
    return plan["reply"], plan["reply"]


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
        if traveler != "all" and traveler not in agent_brain.trip_roster_keys(db, pid):
            raise HTTPException(422, "selected traveler is not on this trip")
    if doc_id := page.get("document_id"):
        row = db.execute("SELECT * FROM trip_documents WHERE id=? AND project_id=?", (doc_id, pid)).fetchone()
        if row is None or not _doc_visible_to(row, uid):
            raise HTTPException(404, "document not found")
    return page


def _prepare_chat(body: ChatSend, user: dict) -> _ChatTurn:
    uid = user["id"]
    if not body.message.strip() and not body.attachment_ids:
        raise HTTPException(422, "a message or an image is required")
    lead = agent_brain.resolve_chat_routing(body.message, body.mode, body.target, body.cabin, LEAD)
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
        flight = None if attachments else agent_brain.flight_chat_context(db, uid, body.mode, lead, text, pid)
        if flight:
            if body.mode == "router":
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
        history = agent_brain.build_chat_history_window(db, uid, body.mode, lead, user["locale"])
        page = _chat_page(db, uid, body, pid, domain)
    return _ChatTurn(pid, domain, lead, text, seats, history, attachments, page, flight)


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
        action = {"kind": "create_block", "title": text[:120], "start": home_time, "end": end, "date": block_date,
                  "peer_time": peer_time, "peer_tz": peer}
        return _ChatReply("tempo", zh + " 已起草会议块，确认后写入日程。",
                          en + " Confirm the draft to add it to your schedule.", "proposal", action)
    if tool == "manifest" and turn.project_id is not None and not agent_brain.is_read_only_question(text):
        manifest = llm.build_multistep_manifest(db, uid, turn.project_id, turn.domain, text, today.isoformat())
        count = len(manifest["steps"])
        return _ChatReply(turn.lead, f"已拆解为 {count} 步变更清单，确认后可一次执行或撤销。",
                          f"I drafted a {count}-step Change Manifest you can apply or undo in one step.",
                          "proposal", manifest)
    if tool not in ("booking", "flights", "radar"):
        return None

    trip_id = turn.project_id if turn.domain == "trip" else _pick_project(db, uid, "trip")
    if trip_id is None:
        return None
    row = db.execute("SELECT * FROM projects WHERE id=?", (trip_id,)).fetchone()
    if row is None:
        raise HTTPException(404, "project not found")
    project = dict(row)
    start, end = project["start_date"], project["end_date"]
    days = max(1, (date.fromisoformat(end) - date.fromisoformat(start)).days + 1) if start and end else 5
    if tool == "booking":
        draft = travel.parse_booking(text, "", "", project["timezone"], start, days, use_gateway=False)
        action = {**draft, "kind": "create_booking", "kind_item": draft["kind"], "project_id": trip_id, "title": draft["title_zh"]}
        return _ChatReply(
            "roam", f"识别到订单 {draft['badge']} · {draft['title_zh']}（{draft['start_time']}–{draft['end_time']}）。确认后写入出行舱。",
            f"Parsed booking {draft['badge']} · {draft['title_en']} ({draft['start_time']}–{draft['end_time']}). Confirm to add it to Trips.",
            "proposal", action, trip_id,
        )
    if tool == "flights":
        airports = travel._extract_ordered_airports(text)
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
    brief = agent_brain.build_grounded_briefing(db, user, turn.text, body.cabin, seat, scope=scope)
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
        if scope == "external":
            zh.append(f"{name} · 本轮没有可引用的公开查证结果。")
            en.append(f"{name} · No citable public findings this turn.")
            continue
        brief = _grounded_reply(db, user, body, turn, seat, scope=scope)
        zh.append(f"{name} · {brief.zh}")
        en.append(f"{name} · {brief.en}")
        citations.extend(brief.citations or [])
    return _ChatReply(speaker or turn.lead, "\n".join(zh), "\n".join(en), "grounded_qa",
                      citations=list(dict.fromkeys(citations)))


def _flight_day(text, today, anchor=None):
    text = agent_brain.flight_public_text(text)
    if match := re.search(r"(?<!\d)\d{4}-\d\d-\d\d(?!\d)", text):
        try:
            return date.fromisoformat(match[0])
        except ValueError:
            return None
    if match := re.search(r"(?<!\d)(\d{1,2})月(\d{1,2})[日号]", text):
        candidates = []
        anchor = anchor or today
        for year in (anchor.year - 1, anchor.year, anchor.year + 1):
            try:
                candidates.append(date(year, int(match[1]), int(match[2])))
            except ValueError:
                continue
        return min(candidates, key=lambda value: abs(value - anchor), default=None)
    if re.search(r"昨天|\byesterday\b", text, re.I):
        return today - timedelta(days=1)
    if re.search(r"今天|明天|后天|\b(?:today|tomorrow)\b", text, re.I):
        return agent_brain.requested_day(text, today)
    return None


def _flight_itinerary(db, user, trip_id, number, day, today):
    """Select the requester's own or shared leg without guessing between service dates."""
    day = day.isoformat() if day is not None else None
    today = today.isoformat()
    rows = db.execute(
        "SELECT ti.*, p.start_date, p.timezone, date(p.start_date,printf('%+d days',ti.day_index-1)) AS service_day "
        "FROM trip_items ti JOIN projects p ON p.id=ti.project_id "
        "JOIN project_members m ON m.project_id=p.id AND m.user_id=? WHERE p.domain='trip' AND ti.kind='transit' "
        "AND (? IS NULL OR p.id=?) AND (?='' OR upper(replace(ti.code_badge,' ',''))=?) "
        "AND (? IS NULL OR date(p.start_date,printf('%+d days',ti.day_index-1))=?) "
        "AND (? IS NOT NULL OR ?!='' OR ? IS NOT NULL OR "
        "date(p.start_date,printf('%+d days',ti.day_index-1)) BETWEEN date(?,'-1 day') AND date(?,'+1 day'))",
        (user["id"], trip_id, trip_id, number, number, day, day, trip_id, number, day, today, today),
    )
    match = None
    for row in rows:
        numbers = agent_brain.flight_numbers(row["code_badge"])
        if len(numbers) != 1 or not row["service_day"] or not travel.item_applies_to_traveler(dict(row), user["username"]):
            continue
        if match is not None:
            return None
        match = row
    return match


def _chat_flight_status(db, user, body, turn, agent, on_stage):
    context = turn.flight
    if context.get("unavailable"):
        reply = _ChatReply(turn.lead, "无法沿用上一班次，请重新提供航班号和出发地当地日期。",
                           "Please provide the flight number and local departure date again.", "grounded_qa")
        return reply, None, {"unavailable": True}
    prior = context["prior"]
    if not followups.readable_flight(db, user["id"], prior):
        raise HTTPException(403, "This conversation is no longer available.")
    today = date.fromisoformat(_today(user))
    last_day = date.fromisoformat(prior["date"]) if prior.get("date") else _flight_day(prior.get("text", ""), today)
    day = _flight_day(turn.text, today, last_day)
    invalid_day = day is None and (prior.get("invalid_day") or re.search(
        r"\d{4}-\d\d-\d\d|\d{1,2}月\d{1,2}[日号]", agent_brain.flight_public_text(turn.text)
    ))
    if not invalid_day and day is None:
        day = last_day
    number = context["number"]
    trip_id = turn.project_id if turn.domain == "trip" else prior.get("trip_id")
    leg = None if context["ambiguous"] or invalid_day else _flight_itinerary(db, user, trip_id, number, day, today)
    if leg is not None:
        number = next(iter(agent_brain.flight_numbers(leg["code_badge"])))
        day = date.fromisoformat(leg["service_day"])
    disabled = context["offline"] or body.web_search is False or (
        prior.get("offline") and body.web_search is not True and not context["reopen"]
    )
    reference = {"number": number, "date": day.isoformat() if day else None, "offline": bool(disabled),
                 "offline_requested": context["offline"]}
    if invalid_day:
        reference["invalid_day"] = True
    if leg is not None:
        reference.update(trip_id=leg["project_id"], item_id=leg["id"])
    elif prior.get("trip_id"):
        reference.update(trip_id=prior["trip_id"], item_id=prior["item_id"])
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
        if updated := result["source_updated_at"]:
            source_time = updated.isoformat(timespec="minutes").replace("T", " ")
            zh += f" 来源更新时间 {source_time}。"
            en += f" Source updated at {source_time}."
        checked = live["checked_at"].isoformat(timespec="minutes").replace("T", " ")
        zh += f" 查询于 {checked}。公开状态可能滞后；预计时间仍可能变化。"
        en += f" Checked at {checked}. Public reports may lag, and estimated times can change."
        citations = [result["citation"], *(entry for entry in citations if entry != result["citation"])][:6]
    else:
        zh, en = (f"{label} 的实际状态尚未核实。", f"Actual status for {label} is unverified.") if label else ("航班实际状态尚未核实。", "Actual flight status is unverified.")
        if disabled:
            zh += " 本轮按你的设置离线处理。"
            en += " This turn was handled offline as requested."
        elif not (number and day):
            zh += " 请提供这一个航班的航班号和出发地当地日期。"
            en += " Provide the flight number and local departure date for the specific flight."
        elif live and live["web_searched"]:
            checked = live["checked_at"].isoformat(timespec="minutes").replace("T", " ")
            zh += f" {checked} 查询了公开来源，未取得该班次有日期的可靠动态。"
            en += f" Public sources were searched at {checked}, with no reliable dated status for this flight."
        else:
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


def _capability_reply(lead: str, engine: llm.EngineMeta) -> _ChatReply:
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
    examples = {
        "roam": ("你可以说“读一下 B 上传的机票”。我会在当前行程查找可见原件，把读到的航班、当地日期和乘客放进确认卡。在选定行程后，可以找回本人历史凭证。确认存入行程时，再选择仅自己可见或同行共享。",
                 "Ask me to read a companion’s ticket. I can find the trip original and draft flights with local dates and passengers for confirmation. With a trip selected, say “Recover my previous chat vouchers for this trip” to review your originals and choose who can see each one before saving."),
        "forge": ("选中任务后，可以让我查项目进度，或把无所属任务移入你指定的项目。移动前会列出任务和目标项目。",
                  "Select a task to check progress or move an unassigned task. I’ll show the task and destination for approval."),
    }
    zh, en = examples.get(lead, ("我可以查询你有权查看的工作区记录，并列出实际查阅的来源。",
                                 "I can look up workspace records you can access and show the sources I consulted."))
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
            citations=plan.get("citations"), bullets=plan.get("bullets"),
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
            passenger_labels[source_id] = {person["username"] for person in roster
                if any(agent_documents._mentions(label, name) for label in labels
                       for name in (person["username"], person["display_name"]))}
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
    if body.expense_ref is None:  # Keep receipts created by earlier clients replayable.
        fields.pop("expense_ref", None)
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
    messages = [_message_row(row) for row in reversed(rows)]
    last = messages[-1]
    return ({"messages": messages, "action_results": last["action_results"], "engine": last["meta"]["engine"],
             "replayed": True}, receipt["message_id"])



class FollowupDecision(Body):
    choice: str = Field(min_length=1, max_length=64)
    version: int = Field(gt=0)
    note: str | None = Field(None, max_length=240)
    check_at: int | None = None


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
        return _message_row(row)


@app.get("/api/chat/requests/{request_id}")
def get_chat_request(request_id: str, ctx=Depends(auth)):
    if not re.fullmatch(r"[0-9a-f]{32}", request_id):
        raise HTTPException(422, "invalid request id")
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
        messages = [_message_row(r) for r in rows]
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
    if not re.fullmatch(r"[0-9a-f]{32}", request_id):
        raise HTTPException(422, "invalid request id")
    uid = ctx["user"]["id"]
    with get_db() as db:
        # Serializes with the final write transaction, including a stop arriving before the POST.
        db.execute("INSERT INTO chat_requests(user_id,request_id) VALUES(?,?) ON CONFLICT DO NOTHING",
                   (uid, request_id))
        row = db.execute("SELECT message_id FROM chat_requests WHERE user_id=? AND request_id=?",
                         (uid, request_id)).fetchone()
        return {"status": "committed" if row["message_id"] is not None else "cancelled"}


def _finish_chat(body: ChatSend, user: dict, turn: _ChatTurn, *, on_delta=None, on_stage=None) -> tuple[dict, int]:
    uid, lang = user["id"], user["locale"]
    pid, lead, text = turn.project_id, turn.lead, turn.text
    history_mode = trip_hub.own_history_request(text) if not turn.attachments else None
    archive_requested = history_mode != "save" and chat_vouchers.explicit_archive_requested(
        text, has_attachments=bool(turn.attachments),
    )
    explicit = agent_brain.explicit_chat_action(text, lead)
    if explicit and explicit["type"] != "save_memory" and personal_requests.read_only(text):
        explicit = None
    plain = not (turn.attachments or history_mode or archive_requested or explicit)
    read_only = plain and personal_requests.read_only(text)
    reminder = (personal_requests.reminder(text, user["home_timezone"])
                if plain and not read_only and body.mode != "roundtable" else None)
    reported = trip_progress.arrival_report(text) if plain else None
    expense_request = bool(re.search(r"记一笔|记账|车费|费用|日元|[0-9]\s*元|¥|\b(?:expense|paid|jpy|cny)\b", text, re.I))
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
        agent = db.execute("SELECT * FROM personal_agents WHERE user_id=? AND slug=?", (uid, lead)).fetchone()
        llm.reset_call_diagnostic()
        # Gateway and domain tools can both wait on external services. SQLite writes begin after they return.
        history_trip = pid if turn.domain == "trip" and (body.project_id or turn.page.get("project_id")) == pid else None
        address_turn = None
        document_turn = None
        flight_reply = flight_ref = None
        flight_lookup = turn.flight is not None and plain and not mixed_arrival and not reminder
        local_plan = (followups.chat_context(db,user,body,turn,read_only,reported,expense_request,reminder)
                      if plain and not flight_lookup and body.mode!="roundtable" else None)
        reference_flights = plain and not flight_lookup and not body.web_search and agent_brain.chat_tool(text)=="flights"
        if not (flight_lookup or local_plan or reference_flights or history_mode or archive_requested or progress_requested or turn.attachments or read_only or reminder) and turn.domain == "trip" and pid is not None:
            address_text = agent_brain.address_followup(db, uid, pid, body.mode, text)
            address_turn = agent_brain.explicit_trip_address(db, uid, pid, address_text, turn.page, lang)
            if address_turn is None:
                document_turn = agent_documents.prepare_document_turn(db, user, pid, turn.page, text, lang, on_stage=on_stage)
        if flight_lookup:
            flight_reply, live, flight_ref = _chat_flight_status(db, user, body, turn, agent, on_stage)
        elif local_plan or reference_flights or history_mode or archive_requested or progress_requested or read_only or reminder or address_turn is not None or document_turn is not None:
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
            if body.web_search is not None:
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
        evidence = live.get("evidence", []) if live else []
        if flight_reply:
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
        elif intent == "capability" and not turn.attachments:
            replies = [_capability_reply(lead, engine)]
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
                            "travelers": [turn.page.get("traveler") if turn.page.get("traveler") not in (None, "all")
                                          else user["username"]] if d["kind"] == "transit" else [],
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
        projects = {pid, *(reply.project_id for reply in replies)}
        for project_id in projects - {None}:
            writes = bool(candidates or explicit or any(reply.action for reply in replies))
            _need_role(db, project_id, uid, write=writes)
        if flight_ref and (not followups.readable_flight(db, uid, flight_ref)
                           or not followups.readable_flight(db, uid, turn.flight.get("prior"))):
            raise HTTPException(403, "This conversation is no longer available.")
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
        if flight_ref:
            thread_meta["flight_lookup"] = flight_ref
        if local_plan or reminder or reported is not None or flight_ref:
            thread_meta["private_query"] = True
        if body.mode == "direct":
            thread_meta["direct_target"] = lead
        if turn.page.get("ledger_id"):
            thread_meta["ledger_id"] = turn.page["ledger_id"]
        user_message_id = db.execute(
            "INSERT INTO agent_messages(user_id,project_id,mode,sender_kind,speaker_slug,speaker_zh,speaker_en,"
            "content_zh,content_en,attachments_json,meta_json,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
            (uid, pid, body.mode, "user", lead, "你", "You", body.message, body.message,
             json.dumps([_attachment_row(row) for row in attached], ensure_ascii=False), json.dumps(thread_meta), int(time.time())),
        ).lastrowid
        db.executemany("UPDATE chat_attachments SET message_id=? WHERE id=? AND user_id=?",
                       [(user_message_id, row["id"], uid) for row in attached])

        current_agent = db.execute("SELECT autonomy_gear FROM personal_agents WHERE user_id=? AND slug=?", (uid, lead)).fetchone()
        gear = current_agent["autonomy_gear"] if current_agent else "copilot"
        final = replies[-1]
        if local_plan:
            followups.commit(db,user,body,turn,local_plan,user_message_id,gear,final,_expense_writer(user))
        if reminder:
            reminder_zh, reminder_en = personal_requests.set_reminder(db, user, reminder, gear)
            final.zh += reminder_zh
            final.en += reminder_en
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
        if explicit or candidates:
            result = agent_brain.run_chat_plan(db, uid, lead, gear, lang, pid, candidates, explicit,
                                               from_documents=document_turn is not None,
                                               existing_trip_leg=lambda a: _existing_voucher_leg(db, uid, a.get("trip_id"), a, attached))
            result["user_message_id"] = user_message_id
            if attached:
                result["voucher_attachments"] = recognized
                if image_flights:
                    result["voucher_flights"] = image_flights
            final.action = result
            final.kind = "proposal"
            final.zh, final.en = _structured_chat_reply({"reply": final.zh}, explicit, result["results"])
            final_intents.extend(agent_brain.intents_for_results(result["results"]))

        archive_candidates: list[dict] = []
        if archive_requested:
            final.zh, final.en, archive_candidates = _offer_chat_attachment_archive(
                db, uid, body, turn, attached, user_message_id, gear,
            )
        elif history_mode and history_trip is not None:
            if _role(db, history_trip, uid) in ROLES_WRITE:
                final.zh, final.en, archive_candidates = trip_hub.recover_own_chat_vouchers(db, user, history_trip, history_mode)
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
            meta = {
                **thread_meta,
                "engine": engine, "reply_kind": reply.kind,
                "citations": reply.citations or [], "bullets": reply.bullets or [],
            }
            if address_turn and address_turn.get("needs_date"):
                meta["address_clarification_source"] = user_message_id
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
        if live:
            llm.record_chat_usage(db, uid, meter_seat, body.mode, live, "Chat · " + body.mode)
        else:
            llm.record_local_reply(db, uid, meter_seat, body.mode, "Chat · " + body.mode)
        rows = [row for row in db.execute("SELECT * FROM agent_messages WHERE user_id=? ORDER BY id DESC LIMIT 60", (uid,))
                if followups.readable_chat(db, uid, row)]
        if body.request_id:
            db.execute(
                "INSERT INTO chat_requests(user_id,request_id,digest,message_id,last_id) VALUES(?,?,?,?,?)",
                (uid, body.request_id, _chat_digest(body), user_message_id, rows[0]["id"]),
            )
    bump()
    messages = [_message_row(row) for row in reversed(rows)]
    return {"messages": messages, "action_results": messages[-1]["action_results"], "engine": engine}, user_message_id


@app.post("/api/chat/send")
def chat_send(body: ChatSend, ctx: Annotated[dict, Depends(auth)]):
    user = ctx["user"]
    if body.temporary:
        return _temporary_chat(body,user)
    if body.request_id:
        with get_db() as db:
            if previous := _chat_receipt(db, user["id"], body):
                return previous[0]
    response, _ = _finish_chat(body, user, _prepare_chat(body, user))
    return response


def _chat_event(event: str, **data) -> str:
    return f"data: {json.dumps({'type': event, **data}, ensure_ascii=False)}\n\n"


@app.post("/api/chat/stream")
def chat_stream(body: ChatSend, ctx: Annotated[dict, Depends(auth)]):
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

    def stream():
        yield _chat_event("routed", seat=turn.lead, seats=turn.seats)
        yield _chat_event("grounded", history_turns=len(turn.history["recent_turns"]))
        yield _chat_event("seat_thinking", seats=turn.seats)
        events_q: queue.Queue[tuple[str, object]] = queue.Queue()
        emitted_parts: list[str] = []

        def push_delta(chunk: str) -> None:
            if chunk:
                emitted_parts.append(chunk)
                events_q.put(("delta", chunk))

        def push_stage(stage_name: str) -> None:
            if stage_name:
                events_q.put(("stage", stage_name))

        def worker() -> None:
            # A new thread does not inherit the request context.
            google_link.request_session.set(request_session)
            try:
                cb = None if body.mode == "roundtable" else push_delta
                res = _finish_chat(body, user, turn, on_delta=cb, on_stage=push_stage)
                events_q.put(("ok", res))
            except HTTPException as exc:
                events_q.put(("http_err", exc))
            except Exception:
                logger.exception("Could not complete chat stream")
                events_q.put(("err", None))

        t = threading.Thread(target=worker, daemon=True)
        t.start()
        response = None
        user_message_id = 0
        while True:
            try:
                kind, payload = events_q.get(timeout=12.0)
            except queue.Empty:
                yield ": keepalive\n\n"
                continue
            if kind == "stage":
                if payload in ("web_searching", "workspace_read"):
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

    return StreamingResponse(stream(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})


def _apply_single_step(db, uid: int, speaker: str, step: dict) -> dict:
    kind = step["kind"]
    if kind == "create_block":
        day, start, end = step["date"], step["start"], step["end"]
        if step.get("project_id"):
            _need_role(db, step["project_id"], uid, write=False)
        if schedule.placement_error(db, uid, day, start, end, project_id=step.get("project_id"),
                                    focus=step.get("block_kind", "focus") == "focus"):
            raise HTTPException(409, "slot no longer available")
        ref = seed.add_block(db, uid, day, start, end,
                             step.get("title", "Focus"), step.get("title_en", step.get("title", "Focus")),
                             "human", step.get("block_kind", "focus"), source=speaker)
        schedule.recompute_conflicts(db, uid, day)
        return {"table": "schedule_blocks", "id": ref, "new_date": day, "new_start": start, "new_end": end}
    _need_role(db, step["project_id"], uid, write=True)
    if kind == "create_trip_item":
        ref = seed.add_trip_item(db, step["project_id"], "activity", step["title"], step.get("title_en", step["title"]), 1, who=speaker)
        return {"table": "trip_items", "id": ref}
    if kind == "create_booking":
        item_kind = step.get("kind_item") or ("stay" if step.get("origin_tz", "") == "" and str(step.get("badge", "")).startswith("#") else "transit")
        ref = seed.add_trip_item(
            db, step["project_id"], item_kind, step.get("title_zh", step["title"]),
            step.get("title_en", step["title"]), int(step.get("day_index", 1)),
            step.get("start_time", ""), step.get("end_time", ""),
            step.get("origin_tz", ""), step.get("dest_tz", ""), int(step.get("day_offset", 0)),
            step.get("badge", ""), step.get("meta_zh", ""), step.get("meta_en", ""), who=speaker,
            departure_date=step.get("date") or "",
        )
        return {"table": "trip_items", "id": ref}
    ref = seed.add_task(db, step["project_id"], step["title"], step.get("title_en", step["title"]),
                        "backlog", step.get("priority", "P2"), "agent", speaker)
    return {"table": "tasks", "id": ref, "version": heartbeat.task_fingerprint(db, ref)}


def _decide_structured_plan(db, uid: int, message, plan: dict, decision: str) -> tuple[str, list[dict]]:
    if not plan["queued"]:
        raise HTTPException(404, "no pending chat actions")
    results = plan["results"]
    if decision == "approve":
        if message["action_state"] == "applied":
            raise HTTPException(409, "already applied")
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
        for item in plan["queued"]:
            index = item["index"]
            candidate = dict(item["action"])
            if candidate.get("type") in ("create_trip_item", "create_trip_todo") and not candidate.get("trip_id") and created_trip_id is not None:
                candidate["trip_id"] = created_trip_id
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
            reversals.append({"index": index, "undo": reversal})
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
        for ref in reversed(json.loads(message["applied_refs_json"])):
            try:
                undo = ref["undo"]
                if undo["kind"] == "unlink_trip_voucher":
                    trip_id, doc_id, item_id = undo["trip_id"], undo["document_id"], undo["item_id"]
                    _need_trip(db, trip_id, uid, write=True)
                    doc = db.execute("SELECT * FROM trip_documents WHERE id=? AND project_id=?", (doc_id, trip_id)).fetchone()
                    if not doc or not _doc_visible_to(doc, uid):
                        raise HTTPException(409, "voucher access changed")
                    current = voucher_links.item_ids(db, trip_id, doc_id)
                    voucher_links.replace_items(db, trip_id, doc_id, [iid for iid in current if iid != item_id])
                else:
                    heartbeat.reverse_run_action(db, uid, undo)
            except ValueError as exc:
                raise HTTPException(409, str(exc)) from exc
            results[ref["index"]]["status"] = "undone"
        reversals, state_name = [], "undone"
    db.execute("UPDATE agent_messages SET action_state=?,action_json=?,applied_refs_json=? WHERE id=? AND user_id=?",
               (state_name, json.dumps(plan, ensure_ascii=False), json.dumps(reversals), message["id"], uid))
    if receipt := _address_receipt(results):
        db.execute("UPDATE agent_messages SET content_zh=?,content_en=? WHERE id=? AND user_id=?",
                   (*receipt, message["id"], uid))
    return state_name, results


@app.post("/api/chat/messages/{message_id}/action")
def chat_action(message_id: int, body: Decision, ctx=Depends(auth)):
    uid = ctx["user"]["id"]
    if body.action not in ("approve", "dismiss"):
        raise HTTPException(422, "use approve (apply) or dismiss (undo)")
    results = []
    ui_intents: list[dict] = []
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        m = db.execute("SELECT * FROM agent_messages WHERE id=? AND user_id=?", (message_id, uid)).fetchone()
        if not m or not m["action_json"]:
            raise HTTPException(404, "action not found")
        if not followups.readable_chat(db, uid, m):
            if body.action == "approve" and not m["action_state"]:
                # Keep the existing stale-plan contract, without revealing revoked content.
                return {"action_state": "", "action_results": [{"status": "skipped", "effect": "access_changed"}],
                        "ui_intents": []}
            raise HTTPException(403, "This conversation is no longer available.")
        action = json.loads(m["action_json"])
        kind = action["kind"]
        if kind == "structured_plan":
            state_name, results = _decide_structured_plan(db, uid, m, action, body.action)
            if body.action == "approve":
                ui_intents = agent_brain.intents_for_results(results)
        elif body.action == "approve":
            if m["action_state"] == "applied":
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
                        raise HTTPException(409, str(exc)) from exc
            db.execute("UPDATE agent_messages SET action_state='undone', applied_task_id=NULL, applied_refs_json='[]' "
                       "WHERE id=? AND user_id=?", (message_id, uid))
            state_name = "undone"
        if ui_intents:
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


class LedgerCreate(Body):
    name: str = Field(min_length=1, max_length=80)
    kind: Literal["personal", "shared", "trip", "household", "work", "debt"] = "shared"
    base_currency: str = Field(default="CNY", min_length=3, max_length=4)
    monthly_budget: float = Field(default=0.0, ge=0.0, le=100_000_000.0)


class LedgerPatch(Body):
    name: str | None = Field(default=None, min_length=1, max_length=80)
    base_currency: str | None = Field(default=None, min_length=3, max_length=4)
    monthly_budget: float | None = Field(default=None, ge=0.0, le=100_000_000.0)
    share_enabled: bool | None = None
    share_allow_write: bool | None = None
    passcode: str | None = Field(default=None, max_length=40)
    clear_passcode: bool = False


class LedgerParticipantCreate(Body):
    username: str = Field(default="", max_length=60)
    display_name: str = Field(default="", max_length=60)
    role: Literal["editor", "viewer"] = "editor"


LedgerCategory = Literal["dining", "transit", "stay", "tickets", "shopping", "groceries", "utilities", "other"]
LedgerStage = Literal["posted", "itemizing", "estimate"]


class ExpenseItem(Body):
    title: str = Field(min_length=1, max_length=100)
    category: LedgerCategory
    amount: float = Field(strict=True, gt=0, le=100_000_000)


class LedgerEntryCreate(Body):
    stage: LedgerStage = "posted"
    allocation_pending: bool = Field(default=False, strict=True)
    items: list[ExpenseItem] = Field(default_factory=list, max_length=100)
    request_id: str | None = Field(None, min_length=16, max_length=64, pattern=r"^[a-zA-Z0-9-]+$")
    settle_suggestion: bool = False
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


def _ledger_summary(db, row, uid: int, today_str: str = "") -> dict:
    parts = [dict(p) for p in db.execute(
        "SELECT * FROM ledger_participants WHERE ledger_id=? ORDER BY (role='owner') DESC, id ASC",
        (row["id"],),
    )]
    entries = [dict(e) for e in db.execute(
        "SELECT * FROM ledger_entries WHERE ledger_id=? ORDER BY spent_date DESC, id DESC",
        (row["id"],),
    )]
    return ledger.summarize_ledger(row, parts, entries, viewer_uid=uid, today_str=today_str)


def _user_ledgers_state(db, uid: int, today_str: str) -> list[dict]:
    rows = db.execute(
        f"SELECT * FROM (SELECT l.*, {ledger.MEMBER_ROLE_SQL} AS access_role FROM ledgers l) WHERE access_role IS NOT NULL "
        "ORDER BY (project_id IS NOT NULL), updated_at DESC, id ASC",
        {"uid": uid},
    ).fetchall()
    out: list[dict] = []
    for r in rows:
        book = _ledger_summary(db, r, uid, today_str)
        book["entries"] = [entry for idx, entry in enumerate(book["entries"])
                           if idx < 200 or entry["stage"] != "posted" or entry["allocation_pending"]]
        out.append(book)
    return out


def _insert_ledger_entry(db, lrow, body: LedgerEntryCreate, *, creator_uid: int | None, creator_label: str, default_payer_key: str, today_str: str) -> dict:
    cur_code = body.currency.upper()
    if cur_code not in ledger.SUPPORTED_CURRENCIES:
        raise HTTPException(422, f"unsupported currency: {cur_code}")
    parts = db.execute("SELECT * FROM ledger_participants WHERE ledger_id=?", (lrow["id"],)).fetchall()
    valid_keys = {p["member_key"] for p in parts}
    payer_key = body.payer_key.strip() or default_payer_key
    debt_book = ledger.debt.is_debt(lrow)
    trip_book = lrow["project_id"] is not None
    digest = None
    if body.request_id and creator_uid is not None:
        # Keep the digest of requests from earlier clients stable.
        exclude = {"request_id"} if body.settle_suggestion else {"request_id", "settle_suggestion"}
        if body.stage == "posted":
            exclude.add("stage")
        if not body.allocation_pending:
            exclude.add("allocation_pending")
        if not body.items:
            exclude.add("items")
        digest = hashlib.sha256(json.dumps(body.model_dump(exclude=exclude), sort_keys=True).encode()).hexdigest()
        previous = db.execute("SELECT id,amount_base,fx_rate_to_base,request_digest FROM ledger_entries "
                              "WHERE ledger_id=? AND created_by_user_id=? AND request_id=?",
                              (lrow["id"], creator_uid, body.request_id)).fetchone()
        if previous:
            if previous["request_digest"] != digest:
                raise HTTPException(409, "this submission identifier belongs to another entry")
            return {k: previous[k] for k in ("id", "amount_base", "fx_rate_to_base")}
    if body.stage != "posted" or body.allocation_pending or body.items:
        if creator_uid is None or debt_book or body.entry_type != "expense" or body.guest_name:
            raise HTTPException(422, "Only members can record unfinished purchases in an expense ledger.")
        if (payer_key not in valid_keys or set(body.beneficiaries) - valid_keys
                or len(body.beneficiaries) != len(set(body.beneficiaries))):
            raise HTTPException(422, "Choose ledger participants for this expense.")
        if cur_code == lrow["base_currency"] and body.fx_rate_to_base not in (None, 1):
            raise HTTPException(422, "Use rate 1 for the book currency.")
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
    if body.settle_suggestion:
        # A second device may submit another request id for an already cleared
        # balance. Recompute inside the write transaction, after receipt lookup.
        if (creator_uid is None or debt_book or body.entry_type != "settlement"
                or body.split_mode != "reimburse" or body.splits or body.guest_name
                or cur_code != lrow["base_currency"] or body.fx_rate_to_base != 1):
            raise HTTPException(422, "invalid settlement suggestion")
        current = _ledger_summary(db, lrow, creator_uid, today_str)["settlements"]
        if not any(s["from_key"] == payer_key and [s["to_key"]] == body.beneficiaries
                   and s["amount_base"] == body.amount for s in current):
            raise HTTPException(409, "settlement changed, check the latest balances")
        # Never substitute a current payer for a former member on this exact,
        # server-verified transfer. No membership or other access is restored.
        valid_keys.update([payer_key, *body.beneficiaries])
    if creator_uid is not None and body.entry_type == "expense" and (
        (body.payer_key and payer_key not in valid_keys and not body.guest_name)
        or set(body.beneficiaries) - valid_keys
    ):
        raise HTTPException(422, "Choose current ledger participants.")
    if debt_book:
        if payer_key not in valid_keys or len(body.beneficiaries) != 1 or body.beneficiaries[0] not in valid_keys or body.beneficiaries[0] == payer_key:
            raise HTTPException(422, "choose two different ledger participants")
        if (body.split_mode != "reimburse" or cur_code != lrow["base_currency"] or body.fx_rate_to_base not in (None, 1)
                or body.splits or round(body.amount, 2) != body.amount):
            raise HTTPException(422, "record a positive amount in the ledger currency, with up to two decimal places")
        if body.spent_date:
            try:
                if date.fromisoformat(body.spent_date).isoformat() != body.spent_date:
                    raise ValueError
            except ValueError:
                raise HTTPException(422, "invalid date") from None
    if payer_key not in valid_keys:
        if body.guest_name.strip():
            # Auto-register guest contributor as a virtual participant
            new_key = ledger.make_member_key(body.guest_name.strip(), valid_keys)
            db.execute(
                "INSERT INTO ledger_participants(ledger_id,user_id,member_key,display_name,role,is_virtual,created_at) "
                "VALUES(?,NULL,?,?,'editor',1,?)",
                (lrow["id"], new_key, body.guest_name.strip(), int(time.time())),
            )
            payer_key = new_key
            valid_keys.add(new_key)
        elif valid_keys and not (trip_book and body.payer_key.strip()):
            payer_key = next(iter(valid_keys))
        else:
            raise HTTPException(422, "payer must be a ledger participant")
    if trip_book:
        if set(body.beneficiaries) - valid_keys:
            raise HTTPException(422, "beneficiaries must be ledger participants")
        if body.entry_type == "settlement" and (len(body.beneficiaries) != 1 or payer_key in body.beneficiaries):
            raise HTTPException(422, "choose two different ledger participants")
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
    if debt_book and body.entry_type == "settlement":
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
            body.title, body.title, body.note, spent_date,
            creator_uid, creator_label, now_ts, stage, int(body.allocation_pending), items_json,
        ),
    )
    entry_id = int(cur.lastrowid)
    if digest is not None:
        db.execute("UPDATE ledger_entries SET request_id=?,request_digest=? WHERE id=?", (body.request_id, digest, entry_id))
    db.execute("UPDATE ledgers SET updated_at=? WHERE id=?", (now_ts, lrow["id"]))
    entry_row = db.execute("SELECT * FROM ledger_entries WHERE id=?", (entry_id,)).fetchone()
    ledger.sync_ledger_entry_to_trip_expense(db, lrow, entry_row, creator_uid)
    return {"id": entry_id, "amount_base": amt_base, "fx_rate_to_base": rate}


@app.post("/api/ledgers", status_code=201)
def create_ledger_api(body: LedgerCreate, ctx=Depends(auth)):
    user = ctx["user"]
    uid = user["id"]
    base_cur = body.base_currency.upper()
    if base_cur not in ledger.SUPPORTED_CURRENCIES:
        raise HTTPException(422, "unsupported base_currency")
    now_ts = int(time.time())
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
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
    bump()
    return {"id": lid}


@app.get("/api/ledgers/{ledger_id}/conversion-entries")
def ledger_conversion_entries(ledger_id: int, ctx=Depends(auth)):
    uid = ctx["user"]["id"]
    with get_db() as db:
        book = _need_ledger(db, ledger_id, uid, owner_only=True)
        parts = [dict(p) for p in db.execute("SELECT * FROM ledger_participants WHERE ledger_id=?", (ledger_id,))]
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
        if body.share_enabled is not None:
            changes["share_enabled"] = int(body.share_enabled)
        if body.share_allow_write is not None:
            if body.share_allow_write and ledger.debt.is_debt(row):
                raise HTTPException(422, "shared debt links are read-only")
            changes["share_allow_write"] = int(body.share_allow_write)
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
        "share_allow_write": ledger.debt.guest_can_write(updated),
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
        book = _need_ledger(db, ledger_id, uid, write=True)
        existing = {
            r["member_key"]
            for r in db.execute("SELECT member_key FROM ledger_participants WHERE ledger_id=?", (ledger_id,)).fetchall()
        }
        now_ts = int(time.time())
        if body.username:
            u = db.execute("SELECT id, username, display_name FROM users WHERE username=? AND is_active=1", (body.username,)).fetchone()
            if not u:
                raise HTTPException(404, "user not found")
            member_role = body.role
            if book["project_id"] is not None:
                member_role = _role(db, book["project_id"], u["id"])
                if not member_role:
                    raise HTTPException(409, "invite this member to the trip first")
            existing_part = db.execute(
                "SELECT user_id,is_virtual FROM ledger_participants WHERE ledger_id=? AND member_key=?",
                (ledger_id, u["username"]),
            ).fetchone()
            name = u["display_name"] or u["username"]
            if not existing_part:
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
            res = {"member_key": u["username"], "display_name": u["display_name"] or u["username"], "is_virtual": False}
        else:
            dn = body.display_name.strip()
            if not dn:
                raise HTTPException(422, "provide username or display_name")
            mk = ledger.make_member_key(dn, existing)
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
def remove_ledger_participant_api(ledger_id: int, member_key: str, ctx=Depends(auth)):
    uid = ctx["user"]["id"]
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        _need_ledger(db, ledger_id, uid, owner_only=True)
        part = db.execute(
            "SELECT role FROM ledger_participants WHERE ledger_id=? AND member_key=?",
            (ledger_id, member_key),
        ).fetchone()
        if not part:
            raise HTTPException(404, "participant not found")
        if part["role"] == "owner":
            raise HTTPException(409, "cannot remove ledger owner")
        if ledger.debt.is_debt(_need_ledger(db, ledger_id, uid)) and db.execute(
            "SELECT 1 FROM ledger_entries e WHERE e.ledger_id=? AND (payer_key=? OR EXISTS("
            "SELECT 1 FROM json_each(e.beneficiaries_json) WHERE value=?)) LIMIT 1", (ledger_id, member_key, member_key)
        ).fetchone():
            raise HTTPException(409, "this participant is referenced by debt records")
        ledger.freeze_implicit_shares(db, ledger_id)
        db.execute("DELETE FROM ledger_participants WHERE ledger_id=? AND member_key=?", (ledger_id, member_key))
    bump()
    return {"ok": True}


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


def _ledger_entry_detail(db, book, entry_id: int, uid: int) -> dict:
    for entry in _ledger_summary(db, book, uid)["entries"]:
        if entry["id"] == entry_id:
            return entry
    raise HTTPException(404, "entry not found")


@app.get("/api/ledgers/{ledger_id}/entries/{entry_id}")
def get_ledger_entry_api(ledger_id: int, entry_id: int, ctx: Annotated[dict, Depends(auth)]):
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


class LedgerRefund(Body):
    amount: float = Field(gt=0, allow_inf_nan=False)
    refunded: float = Field(ge=0, default=0, allow_inf_nan=False)


@app.post("/api/ledgers/{ledger_id}/entries/{entry_id}/refund", status_code=201)
def record_refund(ledger_id: int, entry_id: int, body: LedgerRefund, ctx=Depends(auth)):
    """Local reversal only. Keep the original FX rate, payer and split weights."""
    user = ctx["user"]
    uid = user["id"]
    if round(body.amount, 2) != body.amount:
        raise HTTPException(422, "Use up to two decimals.")
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        book = _need_ledger(db, ledger_id, uid, write=True)
        original = db.execute("SELECT * FROM ledger_entries WHERE ledger_id=? AND id=?", (ledger_id, entry_id)).fetchone()
        if not original:
            raise HTTPException(404, "Expense not found")
        if uid not in (book["owner_id"], original["created_by_user_id"]):
            raise HTTPException(403, "Only the creator or book owner may record a refund.")
        if original["stage"] != "posted" or original["allocation_pending"]:
            raise HTTPException(409, "Confirm the expense, items and member shares before recording refunds.")
        if ledger.debt.is_debt(book) or original["entry_type"] != "expense" or original["amount"] <= 0 or original["refund_of"]:
            raise HTTPException(422, "Choose an original expense.")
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
        credit = round(original["amount_base"] * total / original["amount"], 2)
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
        snapshot = {"entry": dict(entry), "base_currency": lrow["base_currency"], "debt_entry": ledger.debt.is_debt(lrow)}
        if snapshot["debt_entry"]:
            snapshot["parties"] = ledger.debt.party_identities(db, ledger_id, entry)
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
        parts = [dict(p) for p in db.execute("SELECT * FROM ledger_participants WHERE ledger_id=?", (ledger_id,)).fetchall()]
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
                             live["prompt_tokens"], live["completion_tokens"], "Ledger smart parse")
            return {"draft": live["draft"], "engine": llm.last_call_diagnostic()}
    local = ledger.parse_ledger_text_local(body.text, lrow["base_currency"], parts, today_str)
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
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        rates, source, updated_at = ledger.get_fx_to_cny(db, force_refresh=True)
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
        row = _public_ledger_row(db, token)
        if not _check_public_ledger_passcode(row, token, request):
            return JSONResponse(
                {"locked": True, "name": {"zh": row["name_zh"], "en": row["name_en"]}},
                headers=PUBLIC_LINK_HEADERS,
            )
        parts = [dict(p) for p in db.execute(
            "SELECT * FROM ledger_participants WHERE ledger_id=? ORDER BY (role='owner') DESC, id ASC",
            (row["id"],),
        ).fetchall()]
        entries = [dict(e) for e in db.execute(
            "SELECT * FROM ledger_entries WHERE ledger_id=? ORDER BY spent_date DESC, id DESC",
            (row["id"],),
        ).fetchall()]
        fx_map, fx_source, fx_updated_at = ledger.get_fx_to_cny(db)
        summary = ledger.summarize_ledger(row, parts, entries, viewer_uid=None)
        summary["entries"] = summary["entries"][:200]
        summary["locked"] = False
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
        guest_label = body.guest_name.strip() or body.payer_key.strip() or "Guest"
        res = _insert_ledger_entry(
            db, row, body,
            creator_uid=None,
            creator_label=guest_label,
            default_payer_key=body.payer_key.strip(),
            today_str=datetime.now(UTC).date().isoformat(),
        )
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
        parts = [dict(p) for p in db.execute("SELECT * FROM ledger_participants WHERE ledger_id=?", (row["id"],)).fetchall()]
    today_str = datetime.now(UTC).date().isoformat()
    local = ledger.parse_ledger_text_local(body.text, row["base_currency"], parts, today_str)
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
        tok = work.ensure_share_token(db, project_id)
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
        if body.regenerate_token:
            tok = secrets.token_urlsafe(14)
            changes["share_token"] = tok
        if changes:
            changes["updated_at"] = int(time.time())
            sql = ", ".join(f"{k}=?" for k in changes)
            db.execute(f"UPDATE projects SET {sql} WHERE id=?", (*changes.values(), project_id))
        row = db.execute("SELECT * FROM projects WHERE id=?", (project_id,)).fetchone()
    bump()
    return {
        "enabled": bool(row["share_enabled"]),
        "token": row["share_token"],
        "has_passcode": bool(row["share_passcode_hash"]),
        "show_backlog": bool(row["share_show_backlog"]),
        "show_comments": bool(row["share_show_comments"]),
        "show_metrics": bool(row["share_show_metrics"]),
    }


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


@app.delete("/api/trash/{trash_id}")
def delete_trash_item_api(trash_id: int, ctx=Depends(auth)):
    uid = ctx["user"]["id"]
    with get_db() as db:
        if not trash.delete_trash_item(db, uid, trash_id):
            raise HTTPException(404, "trash item not found")
    bump()
    return {"ok": True}


@app.delete("/api/trash")
def empty_trash_api(cabin: str | None = None, ctx=Depends(auth)):
    uid = ctx["user"]["id"]
    with get_db() as db:
        removed = trash.empty_trash(db, uid, cabin=cabin)
    bump()
    return {"ok": True, "removed": removed}


@app.patch("/api/trash/settings")
def update_trash_settings_api(body: TrashSettingsPatch, ctx=Depends(auth)):
    uid = ctx["user"]["id"]
    with get_db() as db:
        summary = trash.update_retention(db, uid, body.retention_days)
    bump()
    return summary


# ---- live sync ----
@app.get("/api/events/stream")
async def events(request: Request, ctx=Depends(auth)):
    async def gen():
        last = -1
        last_bundle = -1
        while not await request.is_disconnected():
            index = config.WEB_DIST / "index.html"
            bundle = index.stat().st_mtime_ns if index.is_file() else 0
            if _revision["n"] != last or bundle != last_bundle:
                last = _revision["n"]
                last_bundle = bundle
                yield f"data: {json.dumps({'revision': last, 'bundle': bundle})}\n\n"
            else:
                yield ": ping\n\n"
            await asyncio.sleep(2)
    return StreamingResponse(gen(), media_type="text/event-stream", headers={"Cache-Control": "no-store"})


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


class FriendMetaPatch(Body):
    alias: str | None = Field(default=None, max_length=80)
    circle: str | None = Field(default=None, pattern="^(inner|friend|travel|work|external)$")
    role_title: str | None = Field(default=None, max_length=80)
    contact_hint: str | None = Field(default=None, max_length=120)
    important_date: str | None = Field(default=None, max_length=20)
    preferences: str | None = Field(default=None, max_length=240)
    notes: str | None = Field(default=None, max_length=1000)


class ExternalContactCreate(Body):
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


class ExternalContactPatch(Body):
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


class ExternalContactBindReq(Body):
    username: str = Field(min_length=2, max_length=40)


class FriendLinkPatchReq(Body):
    enabled: bool | None = None
    rotate_token: bool = False


class FriendInviteBundleReq(Body):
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
def delete_friendship(friendship_id: int, ctx=Depends(auth)):
    uid = ctx["user"]["id"]
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        try:
            connections.remove_friendship(db, uid, friendship_id)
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
    uid = ctx["user"]["id"]
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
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
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
    bump()
    return {"contact": contact}


@app.patch("/api/connections/contacts/{contact_id}")
def patch_network_contact(contact_id: int, body: ExternalContactPatch, ctx=Depends(auth)):
    uid = ctx["user"]["id"]
    changes = body.model_dump(exclude_none=True)
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        try:
            contact = connections.update_external_contact(db, uid, contact_id, changes)
        except LookupError as exc:
            raise HTTPException(404, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
    bump()
    return {"contact": contact}


@app.delete("/api/connections/contacts/{contact_id}")
def delete_network_contact(contact_id: int, ctx=Depends(auth)):
    uid = ctx["user"]["id"]
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute(
            "SELECT * FROM network_contacts WHERE id=? AND owner_id=? AND linked_user_id IS NULL",
            (contact_id, uid),
        ).fetchone()
        if not row:
            raise HTTPException(404, "contact not found")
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
        db.execute("DELETE FROM network_contacts WHERE id=? AND owner_id=?", (contact_id, uid))
    bump()
    return {"ok": True, "trash_id": trash_id}


@app.post("/api/connections/contacts/{contact_id}/bind")
def bind_network_contact(contact_id: int, body: ExternalContactBindReq, ctx=Depends(auth)):
    user = ctx["user"]
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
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
            link = connections.update_friend_link(db, uid, enabled=True)
        params: list[tuple[str, str]] = [("friend", link["token"])]
        contact_name = ""
        if body.contact_id is not None:
            c_row = db.execute(
                "SELECT display_name, bind_token FROM network_contacts WHERE id=? AND owner_id=? AND linked_user_id IS NULL",
                (body.contact_id, uid),
            ).fetchone()
            if c_row and c_row["bind_token"]:
                params.append(("bind", c_row["bind_token"]))
                contact_name = c_row["display_name"]
        signup_code = ""
        if body.include_signup_code:
            try:
                signup_code = connections.create_signup_invite_for_friend(db, user, label=contact_name or "Friend link")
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
    return JSONResponse(
        data,
        media_type="application/manifest+json",
        headers={"Cache-Control": "no-store, must-revalidate", "Vary": "Cookie"},
    )


# ---- SPA ----
if (config.WEB_DIST / "assets").is_dir():
    app.mount("/assets", StaticFiles(directory=config.WEB_DIST / "assets"), name="assets")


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
