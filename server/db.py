"""SQLite storage: WAL, foreign keys, schema."""

import secrets
import sqlite3
from contextlib import contextmanager

from . import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  username TEXT NOT NULL UNIQUE,
  display_name TEXT NOT NULL,
  password_hash TEXT NOT NULL,
  locale TEXT NOT NULL DEFAULT 'zh' CHECK(locale IN ('zh','en')),
  theme TEXT NOT NULL DEFAULT 'light' CHECK(theme IN ('light','dark')),
  skin TEXT NOT NULL DEFAULT 'companion' CHECK(skin IN ('companion','minimal')),
  focus_dnd INTEGER NOT NULL DEFAULT 1,
  daily_capacity_hours REAL NOT NULL DEFAULT 5,
  home_timezone TEXT NOT NULL DEFAULT 'Asia/Shanghai',
  secondary_timezone TEXT NOT NULL DEFAULT 'Europe/London',
  quiet_hours TEXT NOT NULL DEFAULT '23:00-08:00',
  ics_token TEXT NOT NULL UNIQUE,
  created_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS sessions (
  token_hash TEXT PRIMARY KEY,
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  csrf_token TEXT NOT NULL,
  expires_at INTEGER NOT NULL,
  created_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS projects (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  owner_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  slug TEXT NOT NULL,
  name_zh TEXT NOT NULL,
  name_en TEXT NOT NULL,
  description_zh TEXT NOT NULL DEFAULT '',
  description_en TEXT NOT NULL DEFAULT '',
  visibility TEXT NOT NULL DEFAULT 'private' CHECK(visibility IN ('private','shared')),
  cycle_label TEXT NOT NULL DEFAULT '',
  domain TEXT NOT NULL DEFAULT 'work' CHECK(domain IN ('work','trip','life')),
  timezone TEXT NOT NULL DEFAULT 'Asia/Shanghai',
  start_date TEXT NOT NULL DEFAULT '',
  end_date TEXT NOT NULL DEFAULT '',
  destination_zh TEXT NOT NULL DEFAULT '',
  destination_en TEXT NOT NULL DEFAULT '',
  created_at INTEGER NOT NULL,
  updated_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS trip_items (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
  day_index INTEGER NOT NULL DEFAULT 1,
  kind TEXT NOT NULL CHECK(kind IN ('transit','stay','activity','checklist')),
  start_time TEXT NOT NULL DEFAULT '',
  end_time TEXT NOT NULL DEFAULT '',
  origin_tz TEXT NOT NULL DEFAULT '',
  dest_tz TEXT NOT NULL DEFAULT '',
  day_offset INTEGER NOT NULL DEFAULT 0,
  code_badge TEXT NOT NULL DEFAULT '',
  title_zh TEXT NOT NULL,
  title_en TEXT NOT NULL,
  meta_zh TEXT NOT NULL DEFAULT '',
  meta_en TEXT NOT NULL DEFAULT '',
  checked INTEGER NOT NULL DEFAULT 0,
  assignee TEXT NOT NULL DEFAULT '',
  created_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS project_members (
  project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  role TEXT NOT NULL CHECK(role IN ('owner','editor','viewer')),
  joined_at INTEGER NOT NULL,
  PRIMARY KEY (project_id, user_id)
);
CREATE TABLE IF NOT EXISTS tasks (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  project_id INTEGER REFERENCES projects(id) ON DELETE SET NULL,
  title_zh TEXT NOT NULL,
  title_en TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'backlog' CHECK(status IN ('backlog','in_progress','review','done')),
  priority TEXT NOT NULL DEFAULT 'P2' CHECK(priority IN ('P0','P1','P2')),
  assignee_kind TEXT NOT NULL DEFAULT 'human' CHECK(assignee_kind IN ('human','agent','cowork')),
  assignee TEXT NOT NULL DEFAULT '',
  appetite_blocks INTEGER NOT NULL DEFAULT 1,
  due_date TEXT NOT NULL DEFAULT '',
  artifact_label_zh TEXT NOT NULL DEFAULT '',
  artifact_label_en TEXT NOT NULL DEFAULT '',
  is_milestone INTEGER NOT NULL DEFAULT 0,
  created_at INTEGER NOT NULL,
  updated_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS task_subtasks (
  id TEXT PRIMARY KEY,
  task_id TEXT NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
  user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  title TEXT NOT NULL,
  done INTEGER NOT NULL DEFAULT 0,
  sort_order INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS task_subtasks_task_sort ON task_subtasks(task_id, sort_order);
CREATE TABLE IF NOT EXISTS task_comments (
  id TEXT PRIMARY KEY,
  task_id TEXT NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
  user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  author_type TEXT NOT NULL DEFAULT 'user' CHECK(author_type IN ('user','agent')),
  author_name TEXT NOT NULL DEFAULT '',
  body TEXT NOT NULL,
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS task_comments_task_created ON task_comments(task_id, created_at);
CREATE TABLE IF NOT EXISTS schedule_blocks (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  task_id INTEGER REFERENCES tasks(id) ON DELETE SET NULL,
  date TEXT NOT NULL,
  start_time TEXT NOT NULL,
  end_time TEXT NOT NULL,
  title_zh TEXT NOT NULL,
  title_en TEXT NOT NULL,
  track TEXT NOT NULL CHECK(track IN ('human','agent')),
  kind TEXT NOT NULL CHECK(kind IN ('focus','meeting','external_cal','agent_duty')),
  source TEXT NOT NULL DEFAULT '',
  agent_slug TEXT NOT NULL DEFAULT '',
  conflict INTEGER NOT NULL DEFAULT 0,
  created_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS schedule_user_date ON schedule_blocks(user_id, date);
CREATE TABLE IF NOT EXISTS notification_test_runs (
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  kind TEXT NOT NULL CHECK(kind IN ('briefing','push')),
  token TEXT NOT NULL,
  expires_at INTEGER NOT NULL,
  PRIMARY KEY(user_id,kind)
);
-- Keep the revision after clearing the timer so a delayed start cannot revive it.
CREATE TABLE IF NOT EXISTS focus_timers (
  user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
  revision INTEGER NOT NULL DEFAULT 0,
  id TEXT,
  title TEXT,
  planned_min INTEGER,
  task_id INTEGER,
  block_id INTEGER,
  started_ms INTEGER,
  resumed_ms INTEGER,
  paused_ms INTEGER,
  elapsed_ms INTEGER
);
CREATE TABLE IF NOT EXISTS focus_sessions (
  id TEXT PRIMARY KEY,
  user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  block_id TEXT REFERENCES schedule_blocks(id) ON DELETE SET NULL,
  task_id TEXT REFERENCES tasks(id) ON DELETE SET NULL,
  title TEXT NOT NULL,
  planned_min INTEGER NOT NULL DEFAULT 25,
  actual_min INTEGER NOT NULL DEFAULT 25,
  status TEXT NOT NULL DEFAULT 'completed' CHECK(status IN ('completed','cancelled')),
  started_at TEXT NOT NULL,
  ended_at TEXT NOT NULL,
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS focus_sessions_user_created ON focus_sessions(user_id, created_at);
CREATE INDEX IF NOT EXISTS focus_sessions_completed_task ON focus_sessions(task_id, user_id, actual_min)
  WHERE status='completed';
CREATE TABLE IF NOT EXISTS triage_items (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  project_id INTEGER REFERENCES projects(id) ON DELETE SET NULL,
  tier TEXT NOT NULL CHECK(tier IN ('action','briefing','pulse')),
  source_agent TEXT NOT NULL DEFAULT '',
  kind TEXT NOT NULL DEFAULT '',
  title_zh TEXT NOT NULL,
  title_en TEXT NOT NULL,
  bullets_json TEXT NOT NULL DEFAULT '{"zh":[],"en":[]}',
  payload_json TEXT NOT NULL DEFAULT '{}',
  repeat_count INTEGER NOT NULL DEFAULT 1,
  status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending','approved','snoozed','dismissed')),
  created_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS assistant_followups (
    id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    origin INTEGER REFERENCES agent_messages(id) ON DELETE CASCADE, kind TEXT NOT NULL,
    agent TEXT NOT NULL, scope TEXT NOT NULL, payload TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'waiting', version INTEGER NOT NULL DEFAULT 1,
    check_at INTEGER, notified INTEGER REFERENCES triage_items(id) ON DELETE SET NULL,
    created_at INTEGER NOT NULL, updated_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS followups_uid ON assistant_followups(user_id,status,updated_at);
CREATE INDEX IF NOT EXISTS followups_due ON assistant_followups(check_at) WHERE check_at IS NOT NULL;
CREATE TABLE IF NOT EXISTS assistant_pauses (
    user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE, day TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS chat_requests (
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  request_id TEXT NOT NULL,
  digest TEXT NOT NULL DEFAULT '',
  message_id INTEGER,
  last_id INTEGER,
  created_at INTEGER NOT NULL DEFAULT (unixepoch()),
  PRIMARY KEY(user_id,request_id)
);
CREATE TABLE IF NOT EXISTS ritual_receipts (
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  request_id TEXT NOT NULL,
  digest TEXT NOT NULL,
  result_json TEXT NOT NULL,
  PRIMARY KEY(user_id,request_id)
);
CREATE TABLE IF NOT EXISTS creation_receipts (
  kind TEXT,
  scope_id INTEGER,
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  request_id TEXT NOT NULL,
  digest TEXT NOT NULL,
  record_id INTEGER NOT NULL,
  PRIMARY KEY(user_id,request_id)
);
CREATE TABLE IF NOT EXISTS chat_jobs (
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  request_id TEXT NOT NULL, digest TEXT, worker TEXT, cabin TEXT,
  status TEXT NOT NULL DEFAULT 'pending', stage TEXT,
  background INTEGER NOT NULL DEFAULT 0, acknowledged INTEGER NOT NULL DEFAULT 0,
  created_at INTEGER NOT NULL DEFAULT (unixepoch()),
  updated_at INTEGER NOT NULL DEFAULT (unixepoch()),
  PRIMARY KEY(user_id,request_id)
);
CREATE INDEX IF NOT EXISTS chat_jobs_expiry ON chat_jobs(status,updated_at);
CREATE TABLE IF NOT EXISTS personal_agents (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  slug TEXT NOT NULL,
  name TEXT NOT NULL,
  animal_id TEXT NOT NULL DEFAULT 'aby',
  avatar_style TEXT NOT NULL DEFAULT 'cel' CHECK(avatar_style IN ('cel','matte','print','planar')),
  role_zh TEXT NOT NULL,
  role_en TEXT NOT NULL,
  charter_zh TEXT NOT NULL DEFAULT '',
  charter_en TEXT NOT NULL DEFAULT '',
  autonomy_gear TEXT NOT NULL DEFAULT 'copilot' CHECK(autonomy_gear IN ('shadow','copilot','autopilot')),
  primary_model TEXT NOT NULL DEFAULT '',
  fallback_model TEXT NOT NULL DEFAULT '',
  connectors_json TEXT NOT NULL DEFAULT '[]',
  today_cost_cny REAL NOT NULL DEFAULT 0,
  monthly_budget_cny REAL NOT NULL DEFAULT 10,
  UNIQUE(user_id, slug)
);
CREATE TABLE IF NOT EXISTS agent_messages (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  project_id INTEGER REFERENCES projects(id) ON DELETE SET NULL,
  mode TEXT NOT NULL CHECK(mode IN ('router','direct','roundtable')),
  sender_kind TEXT NOT NULL CHECK(sender_kind IN ('user','agent')),
  speaker_slug TEXT NOT NULL DEFAULT '',
  speaker_zh TEXT NOT NULL DEFAULT '',
  speaker_en TEXT NOT NULL DEFAULT '',
  content_zh TEXT NOT NULL,
  content_en TEXT NOT NULL,
  action_json TEXT NOT NULL DEFAULT '',
  action_state TEXT NOT NULL DEFAULT '' CHECK(action_state IN ('','applied','undone')),
  applied_task_id INTEGER,
  attachments_json TEXT NOT NULL DEFAULT '[]',
  meta_json TEXT NOT NULL DEFAULT '{}',
  created_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS agent_messages_user_id ON agent_messages(user_id, id);
CREATE INDEX IF NOT EXISTS agent_messages_pending ON agent_messages(user_id, id)
  WHERE sender_kind='agent' AND action_state='' AND action_json!='';
CREATE TABLE IF NOT EXISTS chat_attachments (
  id TEXT PRIMARY KEY,
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  message_id INTEGER REFERENCES agent_messages(id) ON DELETE SET NULL,
  mime_type TEXT NOT NULL,
  ext TEXT NOT NULL,
  original_name TEXT NOT NULL DEFAULT '',
  byte_size INTEGER NOT NULL,
  width INTEGER NOT NULL DEFAULT 0,
  height INTEGER NOT NULL DEFAULT 0,
  sha256 TEXT NOT NULL DEFAULT '',
  purged_at INTEGER,
  created_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS chat_attachments_user_created ON chat_attachments(user_id, created_at);
CREATE TABLE IF NOT EXISTS notification_channels (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  provider TEXT NOT NULL,
  label TEXT NOT NULL,
  enabled INTEGER NOT NULL DEFAULT 0,
  min_tier TEXT NOT NULL DEFAULT 'action' CHECK(min_tier IN ('action','briefing','pulse')),
  respect_focus_dnd INTEGER NOT NULL DEFAULT 1,
  webhook_url TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS llm_ledger (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  agent_slug TEXT NOT NULL,
  model TEXT NOT NULL,
  requested_model TEXT NOT NULL DEFAULT '',
  model_source TEXT NOT NULL DEFAULT '',
  model_route TEXT NOT NULL DEFAULT '',
  mode TEXT NOT NULL DEFAULT 'router',
  prompt_tokens INTEGER NOT NULL DEFAULT 0,
  completion_tokens INTEGER NOT NULL DEFAULT 0,
  cost_cny REAL NOT NULL DEFAULT 0,
  summary TEXT NOT NULL DEFAULT '',
  created_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS llm_ledger_user_created ON llm_ledger(user_id, created_at);
CREATE TABLE IF NOT EXISTS notification_logs (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  provider TEXT NOT NULL,
  title TEXT NOT NULL,
  status TEXT NOT NULL,
  detail TEXT NOT NULL DEFAULT '',
  created_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS pending_briefing_targets (
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  local_day TEXT NOT NULL,
  home_timezone TEXT NOT NULL,
  target BLOB NOT NULL,
  PRIMARY KEY (user_id, local_day, target)
);
CREATE TABLE IF NOT EXISTS trip_notification_claims (
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  item_id INTEGER NOT NULL REFERENCES trip_items(id) ON DELETE CASCADE,
  kind TEXT NOT NULL,
  scheduled_at INTEGER NOT NULL,
  PRIMARY KEY (user_id, item_id, kind, scheduled_at)
);
CREATE TABLE IF NOT EXISTS trip_notification_targets (
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
  item_id INTEGER NOT NULL REFERENCES trip_items(id) ON DELETE CASCADE,
  tag TEXT NOT NULL,
  target BLOB NOT NULL,
  expires_at INTEGER NOT NULL,
  status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending','attempted','failed')),
  PRIMARY KEY (user_id, tag, target)
);
CREATE INDEX IF NOT EXISTS trip_notification_targets_expiry ON trip_notification_targets(user_id, expires_at);
CREATE TABLE IF NOT EXISTS booking_links (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  token TEXT NOT NULL UNIQUE,
  title_zh TEXT NOT NULL,
  title_en TEXT NOT NULL,
  duration_min INTEGER NOT NULL DEFAULT 45,
  peer_tz TEXT NOT NULL DEFAULT 'Europe/London',
  target_date TEXT NOT NULL,
  active INTEGER NOT NULL DEFAULT 1,
  created_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS ics_subscriptions (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  label TEXT NOT NULL,
  url TEXT NOT NULL DEFAULT '',
  last_synced_at INTEGER NOT NULL DEFAULT 0,
  imported_count INTEGER NOT NULL DEFAULT 0,
  created_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS trip_expenses (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
  payer TEXT NOT NULL,
  amount REAL NOT NULL,
  currency TEXT NOT NULL DEFAULT 'JPY',
  category TEXT NOT NULL DEFAULT 'stay',
  title_zh TEXT NOT NULL,
  title_en TEXT NOT NULL,
  created_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS life_vault (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  kind TEXT NOT NULL CHECK(kind IN ('document','subscription','routine')),
  title_zh TEXT NOT NULL,
  title_en TEXT NOT NULL,
  expiry_date TEXT NOT NULL,
  cadence_days INTEGER NOT NULL DEFAULT 0,
  note_zh TEXT NOT NULL DEFAULT '',
  note_en TEXT NOT NULL DEFAULT '',
  created_at INTEGER NOT NULL,
  updated_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS companion_memories (
  id TEXT PRIMARY KEY,
  user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  agent_key TEXT NOT NULL DEFAULT 'orbit',
  category TEXT NOT NULL DEFAULT 'preference',
  content TEXT NOT NULL,
  rule_json TEXT NOT NULL DEFAULT '{}',
  importance INTEGER NOT NULL DEFAULT 3,
  source TEXT NOT NULL DEFAULT 'user',
  active INTEGER NOT NULL DEFAULT 1,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS companion_memories_user_active ON companion_memories(user_id, active);
CREATE TABLE IF NOT EXISTS autopilot_runs (
  id TEXT PRIMARY KEY,
  user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  agent_key TEXT NOT NULL,
  gear TEXT NOT NULL,
  action_type TEXT NOT NULL,
  title TEXT NOT NULL,
  summary TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'completed',
  undo_payload TEXT NOT NULL DEFAULT '{}',
  created_at TEXT NOT NULL,
  undone_at TEXT
);
CREATE INDEX IF NOT EXISTS autopilot_runs_user_created ON autopilot_runs(user_id, created_at);
CREATE TABLE IF NOT EXISTS system_settings (
  key TEXT PRIMARY KEY,
  value TEXT NOT NULL,
  updated_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS geo_cache (
  query_key TEXT PRIMARY KEY,
  lat REAL NOT NULL,
  lon REAL NOT NULL,
  name_zh TEXT NOT NULL DEFAULT '',
  name_en TEXT NOT NULL DEFAULT '',
  address TEXT NOT NULL DEFAULT '',
  tz TEXT NOT NULL DEFAULT '',
  source TEXT NOT NULL DEFAULT 'open-meteo',
  updated_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS push_subscriptions (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  endpoint TEXT NOT NULL,
  p256dh TEXT NOT NULL,
  auth TEXT NOT NULL,
  device_label TEXT NOT NULL DEFAULT '',
  user_agent TEXT NOT NULL DEFAULT '',
  direct_client_id TEXT NOT NULL DEFAULT '',
  created_at INTEGER NOT NULL,
  last_used_at INTEGER NOT NULL,
  UNIQUE(user_id, endpoint)
);
CREATE INDEX IF NOT EXISTS push_subscriptions_user ON push_subscriptions(user_id);
CREATE TABLE IF NOT EXISTS direct_notification_queue (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  client_id TEXT NOT NULL,
  title TEXT NOT NULL,
  body TEXT NOT NULL,
  url TEXT NOT NULL DEFAULT '/#triage',
  badge INTEGER NOT NULL DEFAULT 0,
  tag TEXT NOT NULL DEFAULT 'orbit-push',
  created_at INTEGER NOT NULL,
  delivered_at INTEGER
);
CREATE INDEX IF NOT EXISTS direct_notif_client_pending ON direct_notification_queue(user_id, client_id, delivered_at, id);
CREATE TABLE IF NOT EXISTS user_ingest_tokens (
  user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
  token_hash TEXT NOT NULL UNIQUE,
  raw_token TEXT NOT NULL,
  created_at INTEGER NOT NULL,
  last_used_at INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS invite_codes (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  code TEXT NOT NULL UNIQUE,
  label TEXT NOT NULL DEFAULT '',
  max_uses INTEGER NOT NULL DEFAULT 1,
  used_count INTEGER NOT NULL DEFAULT 0,
  expires_at INTEGER NOT NULL,
  created_by TEXT NOT NULL DEFAULT 'ops',
  created_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS trip_shares (
  id TEXT PRIMARY KEY,
  trip_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
  user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  token TEXT NOT NULL UNIQUE,
  expires_at TEXT,
  revoked INTEGER NOT NULL DEFAULT 0 CHECK(revoked IN (0,1)),
  include_details INTEGER NOT NULL DEFAULT 0 CHECK(include_details IN (0,1)),
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS trip_shares_trip_active ON trip_shares(trip_id, revoked, created_at);
CREATE TABLE IF NOT EXISTS trip_expense_shares (
  trip_id INTEGER PRIMARY KEY REFERENCES projects(id) ON DELETE CASCADE,
  owner_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  token TEXT NOT NULL UNIQUE
);
CREATE TABLE IF NOT EXISTS habits (
  id TEXT PRIMARY KEY,
  user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  title TEXT NOT NULL,
  cadence TEXT NOT NULL DEFAULT 'daily' CHECK(cadence IN ('daily','weekdays')),
  target_per_week INTEGER NOT NULL DEFAULT 7 CHECK(target_per_week BETWEEN 1 AND 7),
  active INTEGER NOT NULL DEFAULT 1 CHECK(active IN (0,1)),
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS habits_user_active ON habits(user_id, active, created_at);
CREATE TABLE IF NOT EXISTS habit_logs (
  id TEXT PRIMARY KEY,
  habit_id TEXT NOT NULL REFERENCES habits(id) ON DELETE CASCADE,
  user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  log_date TEXT NOT NULL,
  done INTEGER NOT NULL DEFAULT 1 CHECK(done IN (0,1)),
  created_at TEXT NOT NULL,
  UNIQUE(habit_id, log_date)
);
CREATE INDEX IF NOT EXISTS habit_logs_user_date ON habit_logs(user_id, log_date);
CREATE TABLE IF NOT EXISTS journal_entries (
  id TEXT PRIMARY KEY,
  user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  entry_date TEXT NOT NULL,
  mood TEXT NOT NULL DEFAULT 'calm' CHECK(mood IN ('energized','calm','focused','tired','stressed')),
  title TEXT NOT NULL DEFAULT '',
  body TEXT NOT NULL,
  source TEXT NOT NULL DEFAULT 'manual' CHECK(source IN ('manual','shutdown')),
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS journal_entries_user_date ON journal_entries(user_id, entry_date DESC, created_at DESC);
CREATE UNIQUE INDEX IF NOT EXISTS journal_entries_shutdown_day ON journal_entries(user_id, entry_date)
  WHERE source = 'shutdown';
CREATE TABLE IF NOT EXISTS ops_audit_logs (
  id TEXT PRIMARY KEY,
  actor TEXT NOT NULL DEFAULT 'ops-admin',
  action TEXT NOT NULL,
  target TEXT NOT NULL DEFAULT '',
  detail TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ops_audit_logs_created ON ops_audit_logs(created_at DESC);
CREATE TABLE IF NOT EXISTS user_delegation_settings (
  user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
  link_enabled INTEGER NOT NULL DEFAULT 0 CHECK(link_enabled IN (0,1)),
  link_token TEXT NOT NULL UNIQUE,
  passcode_hash TEXT NOT NULL DEFAULT '',
  allow_view_schedule INTEGER NOT NULL DEFAULT 1 CHECK(allow_view_schedule IN (0,1)),
  schedule_detail_tier TEXT NOT NULL DEFAULT 'free_busy' CHECK(schedule_detail_tier IN ('free_busy','full')),
  include_trips INTEGER NOT NULL DEFAULT 0 CHECK(include_trips IN (0,1)),
  allow_propose INTEGER NOT NULL DEFAULT 1 CHECK(allow_propose IN (0,1)),
  updated_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS user_delegation_grants (
  host_user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  grantee_user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  allow_view_schedule INTEGER NOT NULL DEFAULT 1 CHECK(allow_view_schedule IN (0,1)),
  schedule_detail_tier TEXT NOT NULL DEFAULT 'free_busy' CHECK(schedule_detail_tier IN ('free_busy','full')),
  include_trips INTEGER NOT NULL DEFAULT 0 CHECK(include_trips IN (0,1)),
  allow_propose INTEGER NOT NULL DEFAULT 1 CHECK(allow_propose IN (0,1)),
  created_at INTEGER NOT NULL,
  updated_at INTEGER NOT NULL,
  PRIMARY KEY (host_user_id, grantee_user_id),
  CHECK (host_user_id != grantee_user_id)
);
CREATE INDEX IF NOT EXISTS delegation_grants_grantee ON user_delegation_grants(grantee_user_id);
-- Keep stable block ids across trash / restore. Deletion must not re-arm an add.
CREATE TABLE IF NOT EXISTS meeting_receipts (
  triage_id INTEGER PRIMARY KEY REFERENCES triage_items(id) ON DELETE CASCADE,
  ref TEXT NOT NULL UNIQUE,
  sender_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  message_id INTEGER UNIQUE REFERENCES agent_messages(id) ON DELETE CASCADE,
  grant_version TEXT NOT NULL,
  title TEXT NOT NULL,
  sender_zone TEXT NOT NULL,
  reply TEXT NOT NULL DEFAULT '' CHECK(reply IN ('','accepted','declined','withdrawn')),
  host_block INTEGER,
  own_block INTEGER
);
CREATE INDEX IF NOT EXISTS sender_meetings ON meeting_receipts(sender_id,triage_id);
CREATE TABLE IF NOT EXISTS ledgers (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  owner_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  project_id INTEGER UNIQUE REFERENCES projects(id) ON DELETE CASCADE,
  name_zh TEXT NOT NULL,
  name_en TEXT NOT NULL,
  kind TEXT NOT NULL DEFAULT 'personal' CHECK(kind IN ('personal','shared','trip','household','work')),
  base_currency TEXT NOT NULL DEFAULT 'CNY',
  monthly_budget REAL NOT NULL DEFAULT 0,
  share_token TEXT NOT NULL UNIQUE,
  share_enabled INTEGER NOT NULL DEFAULT 0 CHECK(share_enabled IN (0,1)),
  share_allow_write INTEGER NOT NULL DEFAULT 1 CHECK(share_allow_write IN (0,1)),
  share_passcode_hash TEXT NOT NULL DEFAULT '',
  created_at INTEGER NOT NULL,
  updated_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS ledgers_owner ON ledgers(owner_id, updated_at DESC);
CREATE TABLE IF NOT EXISTS ledger_participants (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  ledger_id INTEGER NOT NULL REFERENCES ledgers(id) ON DELETE CASCADE,
  user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
  member_key TEXT NOT NULL,
  display_name TEXT NOT NULL,
  role TEXT NOT NULL DEFAULT 'editor' CHECK(role IN ('owner','editor','viewer')),
  is_virtual INTEGER NOT NULL DEFAULT 0 CHECK(is_virtual IN (0,1)),
  created_at INTEGER NOT NULL,
  UNIQUE(ledger_id, member_key)
);
CREATE INDEX IF NOT EXISTS ledger_participants_user ON ledger_participants(user_id, ledger_id);
-- Only an original account may reclaim a recorded key after being re-invited.
-- This is not a membership or permission. Virtual names need no extra record.
CREATE TABLE IF NOT EXISTS ledger_retired_keys (
  ledger_id INTEGER NOT NULL REFERENCES ledgers(id) ON DELETE CASCADE,
  member_key TEXT NOT NULL,
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  PRIMARY KEY (ledger_id, member_key)
);
CREATE TABLE IF NOT EXISTS ledger_report_shares (
  ledger_id INTEGER NOT NULL REFERENCES ledgers(id) ON DELETE CASCADE,
  member_key TEXT NOT NULL,
  owner_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  token_hash TEXT NOT NULL UNIQUE,
  report_json TEXT NOT NULL,
  shared_at INTEGER NOT NULL,
  PRIMARY KEY (ledger_id, member_key)
);
-- A departed person may also be a payer or settlement counterparty in another
-- person's snapshot. Retire the entire book's links at the membership boundary.
CREATE TRIGGER IF NOT EXISTS retire_participant_reports AFTER DELETE ON ledger_participants BEGIN
  DELETE FROM ledger_report_shares WHERE ledger_id=OLD.ledger_id;
END;
CREATE TRIGGER IF NOT EXISTS retire_trip_member_reports AFTER DELETE ON project_members BEGIN
  DELETE FROM ledger_report_shares WHERE ledger_id IN (SELECT id FROM ledgers WHERE project_id=OLD.project_id);
END;
CREATE TABLE IF NOT EXISTS ledger_entries (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  ledger_id INTEGER NOT NULL REFERENCES ledgers(id) ON DELETE CASCADE,
  entry_type TEXT NOT NULL DEFAULT 'expense' CHECK(entry_type IN ('expense','settlement')),
  payer_key TEXT NOT NULL,
  amount REAL NOT NULL,
  currency TEXT NOT NULL DEFAULT 'CNY',
  fx_rate_to_base REAL NOT NULL DEFAULT 1.0,
  amount_base REAL NOT NULL DEFAULT 0,
  category TEXT NOT NULL DEFAULT 'other',
  split_mode TEXT NOT NULL DEFAULT 'equal' CHECK(split_mode IN ('equal','shares','exact','reimburse')),
  splits_json TEXT NOT NULL DEFAULT '{}',
  beneficiaries_json TEXT NOT NULL DEFAULT '[]',
  title_zh TEXT NOT NULL,
  title_en TEXT NOT NULL,
  note TEXT NOT NULL DEFAULT '',
  spent_date TEXT NOT NULL DEFAULT '',
  source_trip_expense_id INTEGER,
  created_by_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
  created_by_label TEXT NOT NULL DEFAULT '',
  created_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS ledger_entries_ledger_created ON ledger_entries(ledger_id, spent_date DESC, id DESC);
CREATE TABLE IF NOT EXISTS trash_items (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  cabin TEXT NOT NULL CHECK(cabin IN ('triage','schedule','work','trips','ledger','life','connections','agents')),
  entity_kind TEXT NOT NULL,
  original_id TEXT NOT NULL,
  title_zh TEXT NOT NULL,
  title_en TEXT NOT NULL,
  subtitle_zh TEXT NOT NULL DEFAULT '',
  subtitle_en TEXT NOT NULL DEFAULT '',
  payload_json TEXT NOT NULL,
  deleted_at INTEGER NOT NULL,
  purge_after INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS trash_items_user_deleted ON trash_items(user_id, deleted_at DESC, id DESC);
CREATE INDEX IF NOT EXISTS trash_items_purge ON trash_items(purge_after);
CREATE TABLE IF NOT EXISTS project_milestones (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
  title_zh TEXT NOT NULL,
  title_en TEXT NOT NULL,
  description_zh TEXT NOT NULL DEFAULT '',
  description_en TEXT NOT NULL DEFAULT '',
  target_date TEXT NOT NULL DEFAULT '',
  sort_order INTEGER NOT NULL DEFAULT 0,
  created_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS project_milestones_proj ON project_milestones(project_id, sort_order, id);
CREATE TABLE IF NOT EXISTS project_updates (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
  author_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
  author_name TEXT NOT NULL DEFAULT '',
  health TEXT NOT NULL DEFAULT 'on_track' CHECK(health IN ('on_track','at_risk','off_track')),
  body TEXT NOT NULL,
  created_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS project_updates_proj ON project_updates(project_id, created_at DESC, id DESC);
CREATE TABLE IF NOT EXISTS trip_documents (
  id TEXT PRIMARY KEY,
  project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
  trip_item_id INTEGER REFERENCES trip_items(id) ON DELETE SET NULL,
  uploader_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
  uploader_name TEXT NOT NULL DEFAULT '',
  title TEXT NOT NULL,
  doc_kind TEXT NOT NULL DEFAULT 'other' CHECK(doc_kind IN ('flight','train','hotel','ticket','visa','insurance','receipt','other')),
  mime_type TEXT NOT NULL,
  ext TEXT NOT NULL,
  original_name TEXT NOT NULL DEFAULT '',
  byte_size INTEGER NOT NULL,
  sha256 TEXT NOT NULL DEFAULT '',
  extracted_text TEXT NOT NULL DEFAULT '',
  parsed_summary TEXT NOT NULL DEFAULT '',
  storage_backend TEXT NOT NULL DEFAULT 'local',
  local_rel_path TEXT NOT NULL DEFAULT '',
  gdrive_file_id TEXT NOT NULL DEFAULT '',
  gdrive_web_url TEXT NOT NULL DEFAULT '',
  gdrive_synced_at INTEGER NOT NULL DEFAULT 0,
  created_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS trip_documents_proj ON trip_documents(project_id, created_at DESC);
CREATE UNIQUE INDEX IF NOT EXISTS trip_documents_id_project ON trip_documents(id, project_id);
CREATE TABLE IF NOT EXISTS trip_import_receipts (
  project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  request_id TEXT NOT NULL,
  digest TEXT NOT NULL,
  committed_ids TEXT NOT NULL,
  saved_at INTEGER NOT NULL DEFAULT 0,
  source_documents TEXT,
  PRIMARY KEY(project_id,user_id,request_id)
);
CREATE TABLE IF NOT EXISTS trip_coop_receipts (
  project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
  link_hash TEXT NOT NULL,
  request_id TEXT NOT NULL,
  digest TEXT NOT NULL,
  operation TEXT NOT NULL,
  object_id TEXT NOT NULL,
  committed_ids TEXT NOT NULL,
  PRIMARY KEY(project_id,link_hash,request_id)
);
CREATE TABLE IF NOT EXISTS trip_upload_receipts (
  project_id INTEGER NOT NULL,
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  request_id TEXT NOT NULL,
  digest TEXT NOT NULL,
  document_id TEXT NOT NULL,
  committed_ids TEXT NOT NULL,
  PRIMARY KEY(project_id,user_id,request_id),
  FOREIGN KEY(document_id,project_id) REFERENCES trip_documents(id,project_id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS resumable_upload_receipts (
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  scope_id INTEGER NOT NULL,
  request_id TEXT NOT NULL,
  fingerprint TEXT NOT NULL,
  PRIMARY KEY(user_id,scope_id,request_id)
);
CREATE INDEX IF NOT EXISTS trip_upload_receipts_document ON trip_upload_receipts(document_id,project_id);
CREATE TRIGGER IF NOT EXISTS trip_upload_receipts_scope_on_document_move
BEFORE UPDATE OF project_id ON trip_documents
WHEN NEW.project_id <> OLD.project_id BEGIN
  DELETE FROM trip_upload_receipts WHERE document_id=OLD.id AND project_id=OLD.project_id;
END;
CREATE UNIQUE INDEX IF NOT EXISTS trip_items_id_project ON trip_items(id, project_id);
CREATE TABLE IF NOT EXISTS trip_document_items (
  project_id INTEGER NOT NULL,
  document_id TEXT NOT NULL,
  trip_item_id INTEGER NOT NULL,
  PRIMARY KEY(document_id, trip_item_id),
  FOREIGN KEY(document_id, project_id) REFERENCES trip_documents(id, project_id)
    ON DELETE CASCADE DEFERRABLE INITIALLY DEFERRED,
  FOREIGN KEY(trip_item_id, project_id) REFERENCES trip_items(id, project_id)
    ON DELETE CASCADE DEFERRABLE INITIALLY DEFERRED
);
CREATE INDEX IF NOT EXISTS trip_document_items_project_item ON trip_document_items(project_id, trip_item_id);
CREATE TRIGGER IF NOT EXISTS trip_documents_insert_primary AFTER INSERT ON trip_documents
WHEN NEW.trip_item_id IS NOT NULL BEGIN
  INSERT INTO trip_document_items(project_id,document_id,trip_item_id) VALUES(NEW.project_id,NEW.id,NEW.trip_item_id);
END;
CREATE TRIGGER IF NOT EXISTS trip_documents_update_primary AFTER UPDATE OF trip_item_id ON trip_documents
WHEN NEW.trip_item_id IS NOT NULL AND NEW.trip_item_id IS NOT OLD.trip_item_id BEGIN
  INSERT OR IGNORE INTO trip_document_items(project_id,document_id,trip_item_id) VALUES(NEW.project_id,NEW.id,NEW.trip_item_id);
END;
CREATE TRIGGER IF NOT EXISTS trip_items_promote_document_primary BEFORE DELETE ON trip_items BEGIN
  UPDATE trip_documents SET trip_item_id=(
    SELECT MIN(l.trip_item_id) FROM trip_document_items l
    WHERE l.document_id=trip_documents.id AND l.trip_item_id!=OLD.id
  ) WHERE trip_item_id=OLD.id;
END;
CREATE TABLE IF NOT EXISTS chat_trip_archives (
  attachment_id TEXT NOT NULL REFERENCES chat_attachments(id) ON DELETE CASCADE,
  project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
  document_id TEXT NOT NULL,
  PRIMARY KEY (attachment_id, project_id)
);
CREATE TABLE IF NOT EXISTS trip_todos (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
  title TEXT NOT NULL,
  stage TEXT NOT NULL DEFAULT 'pre_trip' CHECK(stage IN ('pre_trip','booking','on_trip','return')),
  assignee TEXT NOT NULL DEFAULT '',
  due_date TEXT NOT NULL DEFAULT '',
  done INTEGER NOT NULL DEFAULT 0 CHECK(done IN (0,1)),
  note TEXT NOT NULL DEFAULT '',
  created_by TEXT NOT NULL DEFAULT '',
  created_at INTEGER NOT NULL,
  updated_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS trip_todos_proj ON trip_todos(project_id, done, id);
CREATE TABLE IF NOT EXISTS user_gdrive_configs (
  user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
  auth_mode TEXT NOT NULL DEFAULT 'oauth_refresh' CHECK(auth_mode IN ('oauth_refresh','access_token')),
  credentials_json TEXT NOT NULL DEFAULT '{}',
  folder_id TEXT NOT NULL DEFAULT '',
  folder_name TEXT NOT NULL DEFAULT '',
  auto_sync INTEGER NOT NULL DEFAULT 0 CHECK(auto_sync IN (0,1)),
  last_sync_at INTEGER NOT NULL DEFAULT 0,
  last_error TEXT NOT NULL DEFAULT '',
  updated_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS user_friend_links (
  user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
  token TEXT NOT NULL UNIQUE,
  enabled INTEGER NOT NULL DEFAULT 1 CHECK(enabled IN (0,1)),
  updated_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS friend_link_exclusions (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  host_id INTEGER NOT NULL REFERENCES user_friend_links(user_id) ON DELETE CASCADE,
  peer_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  UNIQUE(host_id, peer_id)
);
CREATE TABLE IF NOT EXISTS friendships (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  requester_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  addressee_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending','accepted')),
  note TEXT NOT NULL DEFAULT '',
  triage_id INTEGER,
  created_at INTEGER NOT NULL,
  updated_at INTEGER NOT NULL,
  UNIQUE(requester_id, addressee_id),
  CHECK(requester_id != addressee_id)
);
CREATE INDEX IF NOT EXISTS friendships_addressee ON friendships(addressee_id, status);
CREATE INDEX IF NOT EXISTS friendships_requester ON friendships(requester_id, status);
CREATE TABLE IF NOT EXISTS network_contacts (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  owner_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  linked_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
  display_name TEXT NOT NULL,
  handle TEXT NOT NULL DEFAULT '',
  circle TEXT NOT NULL DEFAULT 'friend' CHECK(circle IN ('inner','friend','travel','work','external')),
  role_title TEXT NOT NULL DEFAULT '',
  timezone TEXT NOT NULL DEFAULT 'Asia/Shanghai',
  contact_hint TEXT NOT NULL DEFAULT '',
  important_date TEXT NOT NULL DEFAULT '',
  preferences TEXT NOT NULL DEFAULT '',
  notes TEXT NOT NULL DEFAULT '',
  bind_token TEXT NOT NULL DEFAULT '',
  created_at INTEGER NOT NULL,
  updated_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS friend_signup_invites (
  invite_id INTEGER PRIMARY KEY REFERENCES invite_codes(id) ON DELETE CASCADE,
  owner_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  contact_id INTEGER REFERENCES network_contacts(id) ON DELETE SET NULL
);
CREATE TABLE IF NOT EXISTS friend_contact_invites (
  contact_id INTEGER NOT NULL REFERENCES network_contacts(id) ON DELETE CASCADE,
  generation INTEGER NOT NULL,
  token TEXT NOT NULL UNIQUE,
  PRIMARY KEY(contact_id, generation)
);
CREATE INDEX IF NOT EXISTS network_contacts_owner ON network_contacts(owner_id, circle, id);
CREATE UNIQUE INDEX IF NOT EXISTS network_contacts_owner_linked ON network_contacts(owner_id, linked_user_id)
  WHERE linked_user_id IS NOT NULL;
"""


@contextmanager
def get_db():
    conn = sqlite3.connect(config.db_path(), timeout=5)
    try:
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA busy_timeout=5000")
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA foreign_keys=ON")
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _ensure_column(db, table: str, column: str, ddl: str) -> bool:
    cols = {r["name"] for r in db.execute(f"PRAGMA table_info({table})").fetchall()}
    if column in cols:
        return False
    db.execute(f"ALTER TABLE {table} ADD COLUMN {column} {ddl}")
    return True


def _allow_unassigned_tasks(db) -> None:
    """Relax the original project constraint in place, keeping task IDs and incoming references."""
    schema = db.execute("SELECT sql FROM sqlite_schema WHERE type='table' AND name='tasks'").fetchone()[0]
    old = "project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE"
    new = "project_id INTEGER REFERENCES projects(id) ON DELETE SET NULL"
    if new in schema:
        return
    if schema.count(old) != 1:
        raise RuntimeError("Unexpected task project constraint")

    # SQLite's ALTER TABLE procedure (§8) supports removing constraints without rebuilding the table.
    version = db.execute("PRAGMA schema_version").fetchone()[0]
    db.execute("PRAGMA writable_schema=ON")
    try:
        db.execute("UPDATE sqlite_schema SET sql=? WHERE type='table' AND name='tasks'", (schema.replace(old, new),))
        db.execute(f"PRAGMA schema_version={version + 1}")
    finally:
        db.execute("PRAGMA writable_schema=RESET")
        db.execute("PRAGMA writable_schema=OFF")
    project_column = next(r for r in db.execute("PRAGMA table_info('tasks')") if r["name"] == "project_id")
    project_key = next(r for r in db.execute("PRAGMA foreign_key_list('tasks')") if r["from"] == "project_id")
    if (project_column["notnull"] or project_key["on_delete"] != "SET NULL"
            or db.execute("PRAGMA integrity_check('tasks')").fetchone()[0] != "ok"
            or db.execute("PRAGMA foreign_key_check('tasks')").fetchone()):
        raise RuntimeError("Task project constraint migration failed its integrity checks")


def _allow_cel_avatar_style(db) -> None:
    """Expand personal_agents.avatar_style CHECK constraint in place to include 'cel' as default."""
    row = db.execute("SELECT sql FROM sqlite_schema WHERE type='table' AND name='personal_agents'").fetchone()
    if not row:
        return
    schema = row[0]
    new_check = "avatar_style TEXT NOT NULL DEFAULT 'cel' CHECK(avatar_style IN ('cel','matte','print','planar'))"
    old_check = "avatar_style TEXT NOT NULL DEFAULT 'matte' CHECK(avatar_style IN ('matte','print','planar'))"
    if new_check in schema:
        return
    if schema.count(old_check) != 1:
        return

    version = db.execute("PRAGMA schema_version").fetchone()[0]
    db.execute("PRAGMA writable_schema=ON")
    try:
        db.execute(
            "UPDATE sqlite_schema SET sql=? WHERE type='table' AND name='personal_agents'",
            (schema.replace(old_check, new_check),),
        )
        db.execute(f"PRAGMA schema_version={version + 1}")
    finally:
        db.execute("PRAGMA writable_schema=RESET")
        db.execute("PRAGMA writable_schema=OFF")
    if db.execute("PRAGMA integrity_check('personal_agents')").fetchone()[0] != "ok":
        raise RuntimeError("personal_agents avatar_style constraint migration failed integrity check")


def _allow_connections_trash_cabin(db) -> None:
    """Expand trash_items.cabin CHECK constraint in place to include 'connections'."""
    row = db.execute("SELECT sql FROM sqlite_schema WHERE type='table' AND name='trash_items'").fetchone()
    if not row:
        return
    schema = row[0]
    new_check = "cabin TEXT NOT NULL CHECK(cabin IN ('triage','schedule','work','trips','ledger','life','connections','agents'))"
    old_check = "cabin TEXT NOT NULL CHECK(cabin IN ('triage','schedule','work','trips','ledger','life','agents'))"
    if new_check in schema or schema.count(old_check) != 1:
        return
    version = db.execute("PRAGMA schema_version").fetchone()[0]
    db.execute("PRAGMA writable_schema=ON")
    try:
        db.execute(
            "UPDATE sqlite_schema SET sql=? WHERE type='table' AND name='trash_items'",
            (schema.replace(old_check, new_check),),
        )
        db.execute(f"PRAGMA schema_version={version + 1}")
    finally:
        db.execute("PRAGMA writable_schema=RESET")
        db.execute("PRAGMA writable_schema=OFF")
    if db.execute("PRAGMA integrity_check('trash_items')").fetchone()[0] != "ok":
        raise RuntimeError("trash_items cabin constraint migration failed integrity check")


def _care_schema(db):
    """Add optional scopes without changing the meaning of existing accounts or chat history."""
    _ensure_column(db, "companion_memories", "scope", "TEXT NOT NULL DEFAULT 'global'")
    _ensure_column(db, "companion_memories", "project_id", "INTEGER REFERENCES projects(id) ON DELETE CASCADE")
    _ensure_column(db, "companion_memories", "expires_at", "INTEGER")
    _ensure_column(db, "companion_memories", "exception", "INTEGER NOT NULL DEFAULT 0")
    _ensure_column(db, "triage_items", "focus_after", "INTEGER")
    _ensure_column(db, "triage_items", "missed", "INTEGER NOT NULL DEFAULT 0")
    _ensure_column(db, "friendships", "request_bind", "TEXT NOT NULL DEFAULT ''")
    _ensure_column(db, "friendships", "request_circle", "TEXT NOT NULL DEFAULT 'friend'")
    _ensure_column(db, "users", "notify_summary", "INTEGER NOT NULL DEFAULT 0")
    _ensure_column(db, "users", "notify_urgent", "TEXT NOT NULL DEFAULT 'all'")
    db.execute("""CREATE TABLE IF NOT EXISTS notification_holds(
        id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        topic TEXT NOT NULL, project_id INTEGER REFERENCES projects(id) ON DELETE CASCADE,
        due_at INTEGER NOT NULL, expires_at INTEGER NOT NULL, created_at INTEGER NOT NULL,
        UNIQUE(user_id,topic))""")
    db.execute("CREATE INDEX IF NOT EXISTS holds_due ON notification_holds(due_at,user_id)")
    _ensure_column(db, "tasks", "due_date", "TEXT NOT NULL DEFAULT ''")
    # Capture the proposed task's state at creation, never at approval. Cover old cards once.
    baseline = """UPDATE triage_items SET payload_json=json_set(payload_json,
                  '$.old_due', COALESCE((SELECT due_date FROM tasks WHERE id=json_extract(payload_json,'$.task_id')),''))
                  WHERE kind='milestone_approval' AND status IN ('pending','snoozed')
                  AND json_valid(payload_json) AND json_extract(payload_json,'$.old_due') IS NULL"""
    db.execute(baseline)
    db.execute("CREATE TRIGGER IF NOT EXISTS triage_baseline AFTER INSERT ON triage_items "
               "WHEN NEW.kind='milestone_approval' BEGIN " + baseline + " AND id=NEW.id; END")


def init_db() -> None:
    from . import google_link, shared_skills, trip_watch
    with get_db() as db:
        db.executescript(
            "BEGIN IMMEDIATE;\n"
            "CREATE TEMP TABLE legacy_trip_vault AS SELECT "
            "(EXISTS(SELECT 1 FROM sqlite_master WHERE type='table' AND name='trip_documents') "
            "AND NOT EXISTS(SELECT 1 FROM sqlite_master WHERE type='table' AND name='trip_document_items')) AS needs_upgrade;\n"
            + SCHEMA + "\n" + trip_watch.SCHEMA + "\n" + shared_skills.SCHEMA
        )
        google_link.init(db)
        # Receipts persist beyond both the granting session and its busy cache.
        db.execute("""UPDATE trip_watch_receipts SET result_json=json_remove(result_json, '$.conflict.google')
                      WHERE json_type(CASE WHEN json_valid(result_json) THEN result_json END,
                                      '$.conflict.google') IS NOT NULL""")
        db.execute("INSERT OR IGNORE INTO system_settings(key,value,updated_at) "
                   "VALUES('trip_expense_alias_secret',?,strftime('%s','now'))", (secrets.token_hex(32),))
        db.execute("INSERT OR IGNORE INTO system_settings(key,value,updated_at) "
                   "VALUES('meeting_option_secret',?,strftime('%s','now'))", (secrets.token_hex(32),))
        _ensure_column(db, "tasks", "is_sample", "INTEGER NOT NULL DEFAULT 0")
        _ensure_column(db, "triage_items", "is_sample", "INTEGER NOT NULL DEFAULT 0")
        _ensure_column(db, "triage_items", "snooze_count", "INTEGER NOT NULL DEFAULT 0")
        _ensure_column(db, "meeting_receipts", "request_change", "INTEGER NOT NULL DEFAULT 0")
        _ensure_column(db, "meeting_receipts", "decision_ref", "TEXT")
        _ensure_column(db, "meeting_receipts", "superseded_by", "INTEGER")
        _ensure_column(db, "meeting_receipts", "replacement_key", "TEXT")
        _ensure_column(db, "schedule_blocks", "is_sample", "INTEGER NOT NULL DEFAULT 0")
        # ON DELETE SET NULL must not turn linked time into a standalone block
        # eligible for automatic moves. Only remember the fact, not the deleted task.
        if _ensure_column(db, "schedule_blocks", "task_detached", "INTEGER NOT NULL DEFAULT 0"):
            db.execute("""UPDATE schedule_blocks SET task_detached=1 WHERE task_id IS NULL AND (
                source IN ('kickoff','timebox','autopilot') OR id IN (
                  SELECT CAST(link.key AS INTEGER) FROM trash_items AS t,
                    json_each(CASE WHEN t.entity_kind='task' AND json_valid(t.payload_json)
                                   THEN t.payload_json END, '$.time_links.schedule_blocks') AS link
                ))""")
        db.execute("""CREATE TRIGGER IF NOT EXISTS schedule_task_link AFTER UPDATE OF task_id ON schedule_blocks
                      WHEN OLD.task_id IS NOT NEW.task_id BEGIN
                        UPDATE schedule_blocks SET task_detached=(NEW.task_id IS NULL) WHERE id=NEW.id;
                      END""")
        _ensure_column(db, "ledger_entries", "refund_of", "INTEGER")
        _ensure_column(db, "ledger_entries", "edit_revision", "INTEGER NOT NULL DEFAULT 0")
        _ensure_column(db, "ledger_entries", "stage",
                       "TEXT NOT NULL DEFAULT 'posted' CHECK(stage IN ('posted','itemizing','estimate'))")
        _ensure_column(db, "ledger_entries", "allocation_pending",
                       "INTEGER NOT NULL DEFAULT 0 CHECK(allocation_pending IN (0,1))")
        _ensure_column(db, "ledger_entries", "items_json", "TEXT NOT NULL DEFAULT '[]'")
        _ensure_column(db, "ledger_entries", "estimated_amount", "REAL")
        _ensure_column(db, "ledger_entries", "estimated_currency", "TEXT")
        db.execute("CREATE INDEX IF NOT EXISTS ledger_trip_entries ON ledger_entries(source_trip_expense_id,ledger_id) "
                   "WHERE source_trip_expense_id IS NOT NULL")
        db.execute("CREATE INDEX IF NOT EXISTS ledger_refunds ON ledger_entries(refund_of) WHERE refund_of IS NOT NULL")
        _ensure_column(db, "notification_channels", "webhook_url", "TEXT NOT NULL DEFAULT ''")
        _ensure_column(db, "agent_messages", "applied_refs_json", "TEXT NOT NULL DEFAULT '[]'")
        _ensure_column(db, "agent_messages", "attachments_json", "TEXT NOT NULL DEFAULT '[]'")
        _ensure_column(db, "agent_messages", "meta_json", "TEXT NOT NULL DEFAULT '{}'")
        # Existing rows only have a display name. Never infer upstream confirmation from it.
        for column in ("requested_model", "model_source", "model_route"):
            _ensure_column(db, "llm_ledger", column, "TEXT NOT NULL DEFAULT ''")
        _ensure_column(db, "triage_items", "wake_at", "INTEGER")
        _care_schema(db)
        db.execute("CREATE INDEX IF NOT EXISTS triage_user_kind ON triage_items(user_id,kind,status)")
        db.execute("CREATE INDEX IF NOT EXISTS triage_wake ON triage_items(wake_at,user_id) WHERE status='snoozed'")
        _ensure_column(db, "users", "is_owner", "INTEGER NOT NULL DEFAULT 0")
        _ensure_column(db, "users", "is_active", "INTEGER NOT NULL DEFAULT 1")
        _ensure_column(db, "users", "skin", "TEXT NOT NULL DEFAULT 'companion'")
        _ensure_column(db, "users", "minimal_tone", "TEXT NOT NULL DEFAULT 'graphite'")
        _ensure_column(db, "users", "trash_retention_days", "INTEGER NOT NULL DEFAULT 30")
        _ensure_column(db, "user_delegation_grants", "access_revision", "TEXT NOT NULL DEFAULT ''")
        _ensure_column(db, "creation_receipts", "kind", "TEXT")
        _ensure_column(db, "creation_receipts", "scope_id", "INTEGER")
        _ensure_column(db, "ledger_entries", "request_id", "TEXT")
        _ensure_column(db, "ledger_entries", "request_digest", "TEXT")
        db.execute("CREATE UNIQUE INDEX IF NOT EXISTS ledger_entry_request ON ledger_entries(ledger_id,created_by_user_id,request_id) "
                   "WHERE request_id IS NOT NULL")
        _ensure_column(db, "ledgers", "purpose", "TEXT NOT NULL DEFAULT '' CHECK(purpose IN ('','debt'))")
        # History cursors must notice edits even to rows outside the workspace
        # preview, including linked trip changes, trash restoration and moves.
        _ensure_column(db, "ledgers", "history_revision", "INTEGER NOT NULL DEFAULT 0")
        # A revision number may recur after rollback or in another database.
        # Mint a distinct stamp in the same transaction for each new history.
        _ensure_column(db, "ledgers", "history_stamp", "TEXT NOT NULL DEFAULT ''")
        db.execute("UPDATE ledgers SET history_stamp=hex(randomblob(16)) WHERE history_stamp=''")
        db.execute("""CREATE TRIGGER IF NOT EXISTS stamp_ledger_history
            AFTER UPDATE OF history_revision ON ledgers BEGIN
                UPDATE ledgers SET history_stamp=hex(randomblob(16)) WHERE id=NEW.id;
            END""")
        for action, affected in (("INSERT", "NEW.ledger_id"), ("DELETE", "OLD.ledger_id"),
                                 ("UPDATE", "OLD.ledger_id, NEW.ledger_id")):
            db.execute(f"""CREATE TRIGGER IF NOT EXISTS ledger_history_{action}
                AFTER {action} ON ledger_entries BEGIN
                    UPDATE ledgers SET history_revision=history_revision+1 WHERE id IN ({affected});
                END""")
        _ensure_column(db, "users", "trip_document_visibility", "TEXT NOT NULL DEFAULT 'shared' CHECK(trip_document_visibility IN ('shared','private'))")
        _ensure_column(db, "chat_attachments", "visibility", "TEXT CHECK(visibility IN ('shared','private'))")
        _ensure_column(db, "chat_attachments", "upload_id", "TEXT")
        db.execute("CREATE UNIQUE INDEX IF NOT EXISTS chat_attachment_upload ON chat_attachments(user_id,upload_id) "
                   "WHERE upload_id IS NOT NULL")
        _ensure_column(db, "project_milestones", "description_zh", "TEXT NOT NULL DEFAULT ''")
        _ensure_column(db, "project_milestones", "description_en", "TEXT NOT NULL DEFAULT ''")
        _ensure_column(db, "autopilot_runs", "title_zh", "TEXT")
        _ensure_column(db, "autopilot_runs", "title_en", "TEXT")
        _ensure_column(db, "autopilot_runs", "summary_zh", "TEXT")
        _ensure_column(db, "autopilot_runs", "summary_en", "TEXT")
        _ensure_column(db, "autopilot_runs", "duty_key", "TEXT NOT NULL DEFAULT ''")
        _ensure_column(db, "trip_notification_targets", "part_tags", "TEXT NOT NULL DEFAULT ''")
        _ensure_column(db, "push_subscriptions", "direct_client_id", "TEXT NOT NULL DEFAULT ''")
        # Queue ids are never reused. Keep the reference after withdrawal so the UI can
        # distinguish a cancelled copy from a legacy delivery with no tracking.
        _ensure_column(db, "notification_logs", "queue_id", "INTEGER")
        _ensure_column(db, "notification_logs", "attempts", "INTEGER")
        db.execute("CREATE INDEX IF NOT EXISTS notification_history ON notification_logs(user_id,id)")
        db.execute("CREATE INDEX IF NOT EXISTS notification_pickup ON notification_logs(queue_id) WHERE queue_id IS NOT NULL")
        _ensure_column(db, "push_subscriptions", "last_test_id", "INTEGER REFERENCES notification_logs(id) ON DELETE SET NULL")
        _ensure_column(db, "direct_notification_queue", "pickup_hash", "TEXT")
        _ensure_column(db, "direct_notification_queue", "handoff_hash", "TEXT")
        _ensure_column(db, "direct_notification_queue", "handoff_status", "TEXT")
        db.execute("CREATE UNIQUE INDEX IF NOT EXISTS notification_handoff ON direct_notification_queue(handoff_hash) "
                   "WHERE handoff_hash IS NOT NULL")
        _ensure_column(db, "direct_notification_queue", "test_log_id", "INTEGER REFERENCES notification_logs(id) ON DELETE SET NULL")
        # Token rotation replaces the original user_ingest_tokens row. Cascade its
        # receipts without copying the token or its hash into notification data.
        _ensure_column(db, "direct_notification_queue", "ingest_user_id",
                       "INTEGER REFERENCES user_ingest_tokens(user_id) ON DELETE CASCADE")
        _ensure_column(db, "direct_notification_queue", "ingest_project_id",
                       "INTEGER REFERENCES projects(id) ON DELETE CASCADE")
        # Rejoining a trip must not restore an old private receipt.
        for action, condition in (("DELETE", ""), ("UPDATE", "WHEN OLD.role!=NEW.role AND NEW.role='viewer'")):
            db.execute(f"""CREATE TRIGGER IF NOT EXISTS retire_ingest_receipts_{action}
                AFTER {action} ON project_members {condition} BEGIN
                    DELETE FROM direct_notification_queue
                    WHERE user_id=OLD.user_id AND ingest_project_id=OLD.project_id;
                END""")
        if _ensure_column(db, "direct_notification_queue", "subscription_id",
                          "INTEGER REFERENCES push_subscriptions(id) ON DELETE CASCADE"):
            # The legacy client ID cannot prove which subscription queued a private notification.
            # Like a zero-TTL enqueue, age it past the inclusive pull window and leave it for normal cleanup.
            db.execute("UPDATE direct_notification_queue SET created_at=unixepoch()-86401 "
                       "WHERE delivered_at IS NULL AND subscription_id IS NULL AND created_at>=unixepoch()-86400")
        db.execute("CREATE INDEX IF NOT EXISTS autopilot_runs_user_duty ON autopilot_runs(user_id, duty_key)")
        _allow_unassigned_tasks(db)
        _allow_cel_avatar_style(db)
        _allow_connections_trash_cabin(db)
        if not db.execute("SELECT 1 FROM system_settings WHERE key='companions_cel_default_v1'").fetchone():
            db.execute("UPDATE personal_agents SET avatar_style='cel' WHERE avatar_style='matte'")
            db.execute(
                "INSERT INTO system_settings(key,value,updated_at) VALUES('companions_cel_default_v1','1',strftime('%s','now'))"
            )
        if not db.execute("SELECT 1 FROM system_settings WHERE key='companions_six_seats_v1'").fetchone():
            db.execute("UPDATE personal_agents SET animal_id='devon' WHERE slug='navi' AND animal_id='aby'")
            db.execute("UPDATE personal_agents SET animal_id='aby' WHERE slug='scout' AND animal_id='devon'")
            db.execute(
                "UPDATE personal_agents SET role_zh='出行与差旅管家', role_en='Voyage & Trip Concierge',"
                " charter_zh='专管出行舱：行程排线、双时区票务、天气打包清单与分享通行证。',"
                " charter_en='Owns Trips: itineraries, dual-timezone tickets, smart packing and shareable trip passes.'"
                " WHERE slug='roam'"
            )
            for (uid,) in db.execute("SELECT id FROM users").fetchall():
                db.execute(
                    "INSERT OR IGNORE INTO personal_agents("
                    "user_id,slug,name,animal_id,avatar_style,role_zh,role_en,charter_zh,charter_en,"
                    "autonomy_gear,primary_model,fallback_model,connectors_json,today_cost_cny,monthly_budget_cny)"
                    " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        uid, "iggy", "Iggy", "iggy", "cel",
                        "节律与习惯陪跑官", "Rhythm & Habit Coach",
                        "专管生活舱：守护专注计时 HUD、14 天习惯连续打卡、早晚仪式与证照随笔。",
                        "Owns Life: Focus Timer HUD, 14-day habit streaks, daily rituals, vault and journal.",
                        "copilot", "deepseek-v4-flash", "minimax-m4",
                        '["Focus HUD","14d Habits","Daily Rituals"]', 0.0, 10.0,
                    ),
                )
            db.execute(
                "INSERT INTO system_settings(key,value,updated_at) VALUES('companions_six_seats_v1','1',strftime('%s','now'))"
            )
        _ensure_column(db, "tasks", "notes_md", "TEXT NOT NULL DEFAULT ''")
        _ensure_column(db, "tasks", "estimate_min", "INTEGER NOT NULL DEFAULT 30")
        _ensure_column(db, "tasks", "owner_id", "INTEGER REFERENCES users(id) ON DELETE CASCADE")
        _ensure_column(db, "tasks", "milestone_id", "INTEGER REFERENCES project_milestones(id) ON DELETE SET NULL")
        _ensure_column(db, "projects", "status", "TEXT NOT NULL DEFAULT 'active'")
        _ensure_column(db, "projects", "target_date", "TEXT NOT NULL DEFAULT ''")
        _ensure_column(db, "projects", "color", "TEXT NOT NULL DEFAULT ''")
        _ensure_column(db, "projects", "health", "TEXT NOT NULL DEFAULT 'on_track'")
        _ensure_column(db, "projects", "share_token", "TEXT NOT NULL DEFAULT ''")
        _ensure_column(db, "projects", "share_enabled", "INTEGER NOT NULL DEFAULT 0")
        _ensure_column(db, "projects", "share_passcode_hash", "TEXT NOT NULL DEFAULT ''")
        _ensure_column(db, "projects", "share_show_backlog", "INTEGER NOT NULL DEFAULT 0")
        _ensure_column(db, "projects", "share_show_comments", "INTEGER NOT NULL DEFAULT 0")
        _ensure_column(db, "projects", "share_show_metrics", "INTEGER NOT NULL DEFAULT 1")
        _ensure_column(db, "trip_coop_receipts", "operation", "TEXT NOT NULL DEFAULT ''")
        # Old receipts remain usable for exact retries. Never invent a date
        # that would surface a historical import as a recent confirmation.
        _ensure_column(db, "trip_import_receipts", "saved_at", "INTEGER NOT NULL DEFAULT 0")
        _ensure_column(db, "trip_import_receipts", "source_documents", "TEXT")
        db.execute("CREATE INDEX IF NOT EXISTS trip_import_recent "
                   "ON trip_import_receipts(project_id,user_id,saved_at)")
        _ensure_column(db, "projects", "coop_token", "TEXT NOT NULL DEFAULT ''")
        _ensure_column(db, "projects", "coop_enabled", "INTEGER NOT NULL DEFAULT 0")
        _ensure_column(db, "projects", "coop_allow_write", "INTEGER NOT NULL DEFAULT 1")
        _ensure_column(db, "projects", "coop_passcode_hash", "TEXT NOT NULL DEFAULT ''")
        _ensure_column(db, "projects", "coop_include_vault", "INTEGER NOT NULL DEFAULT 1")
        _ensure_column(db, "projects", "coop_include_memo", "INTEGER NOT NULL DEFAULT 1")
        _ensure_column(db, "projects", "trip_memo_md", "TEXT NOT NULL DEFAULT ''")
        _ensure_column(db, "projects", "trip_memo_updated_by", "TEXT NOT NULL DEFAULT ''")
        _ensure_column(db, "projects", "trip_memo_updated_at", "INTEGER NOT NULL DEFAULT 0")
        _ensure_column(db, "projects", "companions_json", "TEXT NOT NULL DEFAULT '[]'")
        # A remove/reinvite can reuse the same username, role, ledger row and
        # second-resolution timestamp. Stamp the roster inside the write, even
        # when a change originates from the other side of a linked trip book.
        for table in ("projects", "ledgers"):
            _ensure_column(db, table, "members_version", "TEXT NOT NULL DEFAULT ''")
            db.execute(f"UPDATE {table} SET members_version=hex(randomblob(16)) WHERE members_version=''")
        for action, ref in (("INSERT", "NEW"), ("DELETE", "OLD"), ("UPDATE", "NEW")):
            db.execute(f"""CREATE TRIGGER IF NOT EXISTS stamp_project_members_{action}
                AFTER {action} ON project_members BEGIN
                    UPDATE projects SET members_version=hex(randomblob(16)) WHERE id={ref}.project_id;
                    UPDATE ledgers SET members_version=hex(randomblob(16)) WHERE project_id={ref}.project_id;
                END""")
            db.execute(f"""CREATE TRIGGER IF NOT EXISTS stamp_ledger_members_{action}
                AFTER {action} ON ledger_participants BEGIN
                    UPDATE ledgers SET members_version=hex(randomblob(16)) WHERE id={ref}.ledger_id;
                    UPDATE projects SET members_version=hex(randomblob(16))
                      WHERE id=(SELECT project_id FROM ledgers WHERE id={ref}.ledger_id);
                END""")
        db.execute("""CREATE TRIGGER IF NOT EXISTS stamp_trip_companions
            AFTER UPDATE OF companions_json ON projects WHEN OLD.companions_json != NEW.companions_json BEGIN
                UPDATE projects SET members_version=hex(randomblob(16)) WHERE id=NEW.id;
                UPDATE ledgers SET members_version=hex(randomblob(16)) WHERE project_id=NEW.id;
            END""")
        db.execute("""CREATE TRIGGER IF NOT EXISTS retire_trip_companion_reports
            AFTER UPDATE OF companions_json ON projects
            WHEN OLD.companions_json != NEW.companions_json AND EXISTS (
                SELECT value FROM json_each(CASE WHEN json_valid(OLD.companions_json) THEN OLD.companions_json ELSE '[null]' END)
                EXCEPT SELECT value FROM json_each(CASE WHEN json_valid(NEW.companions_json) THEN NEW.companions_json ELSE '[]' END)
            ) BEGIN
                DELETE FROM ledger_report_shares WHERE ledger_id IN (SELECT id FROM ledgers WHERE project_id=OLD.id);
            END""")
        _ensure_column(db, "trip_shares", "include_details", "INTEGER NOT NULL DEFAULT 0 CHECK(include_details IN (0,1))")
        if db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='trip_documents'").fetchone():
            _ensure_column(db, "trip_documents", "visibility", "TEXT NOT NULL DEFAULT 'shared'")
        if db.execute("INSERT OR IGNORE INTO system_settings(key,value,updated_at) "
                      "VALUES('trip_document_legacy_links_v1','1',strftime('%s','now'))").rowcount:
            db.execute("UPDATE trip_documents SET trip_item_id=NULL WHERE trip_item_id IS NOT NULL AND NOT EXISTS "
                       "(SELECT 1 FROM trip_items i WHERE i.id=trip_documents.trip_item_id AND i.project_id=trip_documents.project_id)")
            db.execute("INSERT OR IGNORE INTO trip_document_items(project_id,document_id,trip_item_id) "
                       "SELECT project_id,id,trip_item_id FROM trip_documents WHERE trip_item_id IS NOT NULL")
        if _ensure_column(db, "trip_items", "address", "TEXT NOT NULL DEFAULT ''"):
            from .trip_locations import legacy_address
            for row in db.execute("SELECT id,meta_zh,meta_en FROM trip_items WHERE kind IN ('stay','activity')"):
                address = legacy_address(row["meta_zh"], row["meta_en"])
                if address:
                    db.execute("UPDATE trip_items SET address=? WHERE id=?", (address, row["id"]))
        _ensure_column(db, "trip_items", "packing_category", "TEXT NOT NULL DEFAULT ''")
        _ensure_column(db, "trip_items", "packing_user_id", "INTEGER REFERENCES users(id) ON DELETE SET NULL")
        _ensure_column(db, "trip_items", "travelers_json", "TEXT NOT NULL DEFAULT '[]'")
        _ensure_column(db, "trip_items", "end_day", "INTEGER NOT NULL DEFAULT 0")
        added_packing_scope = _ensure_column(db, "trip_items", "packing_scope", "TEXT NOT NULL DEFAULT 'personal'")
        if added_packing_scope:
            db.execute("UPDATE trip_items SET packing_scope='shared' WHERE kind='checklist' AND packing_category=''")
        if db.execute("SELECT needs_upgrade FROM legacy_trip_vault").fetchone()[0]:
            from .trip_link_manifest import import_verified_manifest
            import_verified_manifest(db)
        added_expense_owner = _ensure_column(db, "trip_expenses", "user_id", "INTEGER REFERENCES users(id) ON DELETE SET NULL")
        _ensure_column(db, "trip_expenses", "beneficiaries_json", "TEXT NOT NULL DEFAULT '[]'")
        _ensure_column(db, "life_vault", "amount", "REAL NOT NULL DEFAULT 0")
        _ensure_column(db, "life_vault", "currency", "TEXT NOT NULL DEFAULT 'CNY'")
        _ensure_column(db, "life_vault", "billing_cycle", "TEXT NOT NULL DEFAULT ''")
        _ensure_column(db, "focus_timers", "paused_ms", "INTEGER")
        _ensure_column(db, "schedule_blocks", "external_uid", "TEXT NOT NULL DEFAULT ''")
        _ensure_column(db, "schedule_blocks", "subscription_id", "INTEGER REFERENCES ics_subscriptions(id) ON DELETE CASCADE")
        _ensure_column(db, "users", "last_briefing_date", "TEXT NOT NULL DEFAULT ''")
        db.execute("CREATE INDEX IF NOT EXISTS schedule_user_ext_uid ON schedule_blocks(user_id, external_uid)")
        db.execute("CREATE INDEX IF NOT EXISTS trip_expenses_user_project ON trip_expenses(user_id, project_id)")
        if added_expense_owner and db.execute("SELECT 1 FROM trip_expenses LIMIT 1").fetchone():
            # Earlier databases recorded the payer instead of the account that entered the expense.
            db.execute(
                "UPDATE trip_expenses SET user_id=COALESCE("
                "(SELECT m.user_id FROM project_members m JOIN users u ON u.id=m.user_id "
                "WHERE m.project_id=trip_expenses.project_id AND u.username=trip_expenses.payer), "
                "(SELECT owner_id FROM projects WHERE id=trip_expenses.project_id)) WHERE user_id IS NULL",
            )
        db.execute("UPDATE tasks SET owner_id=(SELECT owner_id FROM projects WHERE id=tasks.project_id) "
                   "WHERE owner_id IS NULL AND project_id IS NOT NULL")
        cleaned = db.execute(
            "INSERT OR IGNORE INTO system_settings(key,value,updated_at) "
            "VALUES('cleanup_v061_prism_and_starter_duties','1',strftime('%s','now'))"
        )
        has_username = "username" in {r["name"] for r in db.execute("PRAGMA table_info(users)")}
        if has_username and db.execute("INSERT OR IGNORE INTO system_settings(key,value,updated_at) "
                                       "VALUES('exact_traveler_logins_v1','1',strftime('%s','now'))").rowcount:
            from . import trip_members
            trip_members.migrate_account_tracks(db)
        if cleaned.rowcount and has_username:
            db.execute(
                "DELETE FROM schedule_blocks WHERE track='agent' AND kind='agent_duty' AND source='' "
                "AND user_id NOT IN (SELECT id FROM users WHERE username='avery')"
            )
            db.execute(
                "DELETE FROM triage_items WHERE (kind IN ('prism_bridge','prism_sync') "
                "OR title_zh LIKE 'Prism 投研事件：%' OR title_zh LIKE 'Prism 期货巡检：%') "
                "AND user_id NOT IN (SELECT id FROM users WHERE username='avery')"
            )
            db.execute(
                "UPDATE personal_agents SET connectors_json='[\"GitHub\",\"Tasks\",\"Codex\"]',"
                " charter_zh='专管工作舱：推进看板、追踪里程碑、拆解子任务与生成周报。',"
                " charter_en='Owns the Work area: board, milestones, task breakdown and weekly reports.'"
                " WHERE slug='forge' AND charter_zh LIKE '%Prism%'"
                " AND user_id NOT IN (SELECT id FROM users WHERE username='avery')"
            )
        v064 = db.execute(
            "INSERT OR IGNORE INTO system_settings(key,value,updated_at) "
            "VALUES('cleanup_v064_cel_and_triage_copy','1',strftime('%s','now'))"
        )
        if v064.rowcount:
            db.execute("UPDATE personal_agents SET avatar_style='cel' WHERE avatar_style != 'cel'")
            db.execute("UPDATE triage_items SET title_zh = REPLACE(title_zh, '待拍板', '待确认') WHERE title_zh LIKE '%待拍板%'")
        has_domain = "domain" in {r["name"] for r in db.execute("PRAGMA table_info(projects)")}
        if has_domain:
            import secrets as _secrets
            for (pid,) in db.execute("SELECT id FROM projects WHERE domain='work' AND (share_token IS NULL OR share_token='')").fetchall():
                db.execute("UPDATE projects SET share_token=? WHERE id=?", (_secrets.token_urlsafe(14), pid))
            v0100 = db.execute(
                "INSERT OR IGNORE INTO system_settings(key,value,updated_at) "
                "VALUES('seed_v0100_work_milestones','1',strftime('%s','now'))"
            )
            if v0100.rowcount and has_username:
                import time as _time
                now_ts = int(_time.time())
                work_rows = db.execute("SELECT id, owner_id, target_date FROM projects WHERE domain='work'").fetchall()
                for wp in work_rows:
                    has_ms = db.execute("SELECT 1 FROM project_milestones WHERE project_id=? LIMIT 1", (wp["id"],)).fetchone()
                    if has_ms:
                        continue
                    tdate = wp["target_date"] or ""
                    m1 = db.execute(
                        "INSERT INTO project_milestones(project_id,title_zh,title_en,target_date,sort_order,created_at) VALUES(?,?,?,?,?,?)",
                        (wp["id"], "M1 · 核心能力交付", "M1 · Core Delivery", tdate, 1, now_ts),
                    ).lastrowid
                    m2 = db.execute(
                        "INSERT INTO project_milestones(project_id,title_zh,title_en,target_date,sort_order,created_at) VALUES(?,?,?,?,?,?)",
                        (wp["id"], "M2 · 联调验收与上线", "M2 · QA & Launch", tdate, 2, now_ts),
                    ).lastrowid
                    ptasks = db.execute("SELECT id, status FROM tasks WHERE project_id=? ORDER BY id", (wp["id"],)).fetchall()
                    for idx, tk in enumerate(ptasks):
                        target_ms = m1 if (tk["status"] in ("done", "review") or idx < max(1, len(ptasks) // 2)) else m2
                        db.execute("UPDATE tasks SET milestone_id=? WHERE id=?", (target_ms, tk["id"]))
                    owner_row = db.execute("SELECT display_name FROM users WHERE id=?", (wp["owner_id"],)).fetchone()
                    author_name = owner_row["display_name"] if owner_row else "Orbit"
                    db.execute(
                        "INSERT INTO project_updates(project_id,author_id,author_name,health,body,created_at) VALUES(?,?,?,?,?,?)",
                        (wp["id"], wp["owner_id"], author_name, "on_track",
                         "项目按计划推进，当前聚焦 M1 核心交付与关键阻塞排查。", now_ts),
                    )
