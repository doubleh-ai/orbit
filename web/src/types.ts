export type Locale = "zh" | "en";
export type Theme = "light" | "dark";
export type Skin = "companion" | "minimal";
export type MinimalTone = "graphite" | "stone";
export type ProjectHealth = "on_track" | "at_risk" | "off_track";
export type Cabin = "triage" | "schedule" | "work" | "trips" | "ledger" | "life" | "connections" | "agents";
export type Bi = { zh: string; en: string };
export type TzState = "work" | "evening" | "quiet";
export interface TzSnap { tz: string; city: string; city_name?: Bi; offset: string; local_time: string; date: string; state: TzState }
export interface Member { username: string; display_name: string; role: "owner" | "editor" | "viewer"; timezone: TzSnap }
export interface TripTraveler {
  guest_id?: string;
  username: string;
  display_name: string;
  role: string;
  handle?: string;
  is_external?: boolean;
}
export interface ProjectMilestone {
  id: number;
  project_id: number;
  title: Bi;
  description?: Bi;
  target_date: string;
  sort_order: number;
  total_tasks: number;
  done_tasks: number;
  pct: number;
  is_current: boolean;
}
export interface ProjectUpdate {
  id: number;
  project_id: number;
  author_name: string;
  health: ProjectHealth;
  body: string;
  created_at: number;
}
export interface ProjectShareConfig {
  version: string;
  enabled: boolean;
  token: string;
  has_passcode: boolean;
  show_backlog: boolean;
  show_comments: boolean;
  show_metrics: boolean;
}
export interface Project {
  members_version?: string;
  version?: string;
  id: number; slug: string; domain: "work" | "trip" | "life"; name: Bi; description: Bi;
  visibility: "private" | "shared"; cycle: string; timezone: string; start_date: string; end_date: string;
  created_at?: number;
  destination: Bi; role: "owner" | "editor" | "viewer"; members: Member[];
  companions?: TripTraveler[];
  travelers?: TripTraveler[];
  status: string; target_date: string; color: string;
  health?: ProjectHealth;
  milestones?: ProjectMilestone[];
  updates?: ProjectUpdate[];
  latest_update?: ProjectUpdate | null;
  share?: ProjectShareConfig;
}
export interface Task {
  next_block?: ScheduleSlot & { id: number };
  id: number; project_id: number | null; milestone_id?: number | null; title: Bi; status: "backlog" | "in_progress" | "review" | "done";
  priority: "P0" | "P1" | "P2"; assignee_kind: "human" | "agent" | "cowork"; assignee: string;
  appetite_blocks: number; due_date: string; artifact: Bi | null; is_milestone: boolean;
  notes_md: string; estimate_min: number; actual_focus_min?: number; subtasks_total: number; subtasks_done: number; comments_count: number;
}
export interface TaskSubtask {
  id: string; task_id: string; user_id: string; title: string; done: boolean; sort_order: number;
  created_at: string; updated_at: string;
}
export interface TaskComment {
  id: string; task_id: string; user_id: string; author_type: "user" | "agent"; author_name: string;
  body: string; created_at: string;
}
export interface TaskDetails {
  task: Task; subtasks: TaskSubtask[]; comments: TaskComment[];
}
export type TripDocKind = "flight" | "train" | "hotel" | "ticket" | "visa" | "insurance" | "receipt" | "other";
export type TripTodoStage = "pre_trip" | "booking" | "on_trip" | "return";
export interface TripLinkedDoc {
  id: string;
  title: string;
  ext: string;
  mime_type: string;
  file_url: string;
}
export interface TripItem {
  transport_mode?: "rail";
  entry_flight_eligible?: boolean;
  mail_flight_code?: string;
  version?: string;
  id: number; project_id: number; day: number; end_day?: number; kind: "transit" | "stay" | "activity" | "checklist";
  start: string; end: string; origin_tz: string; dest_tz: string; day_offset: number; badge: string;
  origin_code?: string; dest_code?: string;
  title: Bi; meta: Bi; checked: boolean; assignee: string; date: string; duration_min: number | null;
  address?: string;
  location_note?: Bi;
  packing_category: string;
  packing_scope?: "shared" | "personal";
  travelers?: string[];
  home_hint: { time: string; day_delta: number; city: string } | null;
  linked_doc?: TripLinkedDoc | null;
  linked_docs?: TripLinkedDoc[];
}
export type DocumentVisibility = "private" | "shared";

export interface TripDocument {
  id: string;
  project_id: number;
  trip_item_id: number | null;
  trip_item_ids?: number[];
  uploader_user_id?: number | null;
  visibility?: "shared" | "private";
  uploader_name: string;
  title: string;
  doc_kind: TripDocKind;
  mime_type: string;
  ext: string;
  original_name: string;
  byte_size: number;
  parsed_summary: string;
  has_extracted_text: boolean;
  storage_backend: "local" | "local+gdrive" | string;
  gdrive_file_id: string;
  gdrive_web_url: string;
  gdrive_synced_at: number;
  created_at: number;
  file_url: string;
}
export interface TripTodo {
  version?: string;
  id: number;
  project_id: number;
  title: string;
  stage: TripTodoStage;
  assignee: string;
  due_date: string;
  done: boolean;
  note: string;
  created_by: string;
  created_at: number;
  updated_at: number;
}
export interface TripMemo {
  version?: string;
  body_md: string;
  updated_by: string;
  updated_at: number;
}
export interface TripCoopSettings {
  enabled: boolean;
  token: string;
  share_path: string;
  allow_write: boolean;
  has_passcode: boolean;
  include_vault: boolean;
  include_memo: boolean;
}
export interface TripGDriveConfig {
  configured: boolean;
  auth_mode: "oauth_refresh" | "access_token";
  folder_id: string;
  folder_name: string;
  auto_sync: boolean;
  last_sync_at: number;
  last_error: string;
}
export interface TripStorageStats {
  server_total_bytes: number;
  server_free_bytes: number;
  trip_doc_count: number;
  trip_used_bytes: number;
  account_used_bytes?: number;
  gdrive: Pick<TripGDriveConfig, "configured"> & Partial<TripGDriveConfig>;
}
export interface RecoverableTripAttachment {
  match: "confirmed" | "suggested";
  id: string; original_name: string; mime_type: string; byte_size: number; created_at: number;
}

export interface TripHubState {
  vault_scope?: Record<DocumentVisibility, string>;
  vault_auto_sync?: boolean;
  recoverable_attachments?: RecoverableTripAttachment[];
  project_id: number;
  documents: TripDocument[];
  todos: TripTodo[];
  memo: TripMemo;
  coop: TripCoopSettings;
  storage: TripStorageStats;
  can_manage_coop: boolean;
}
export interface PublicTripCoopItem {
  transport_mode?: "rail";
  id: number;
  location_note?: Bi;
  address?: string;
  day: number;
  end_day?: number;
  kind: "transit" | "stay" | "activity";
  start: string;
  end: string;
  origin_tz: string;
  dest_tz: string;
  day_offset: number;
  badge: string;
  title: Bi;
  meta: Bi;
  who: string;
  travelers?: string[];
}
export interface TripConvergenceHint {
  day: number;
  kind: "meetup" | "split";
  last_arrival_at?: number;
  location_code: string;
  location_name: Bi;
  wait_min: number;
  travelers: string[];
  arrivals: { username: string; display_name: string; time: string; badge: string; code: string }[];
  title: Bi;
  detail: Bi;
}
export interface PublicTripCoopData {
  locked: boolean;
  title?: Bi;
  destination?: Bi;
  allow_write?: boolean;
  include_vault?: boolean;
  include_memo?: boolean;
  linked_ledger_path?: string;
  trip?: {
    id: number;
    name: Bi;
    destination: Bi;
    timezone: string;
    tz_offset: string;
    start_date: string;
    end_date: string;
    members: { username: string; display_name: string; role: string }[];
    travelers?: TripTraveler[];
    roster_token?: string;
  };
  items?: PublicTripCoopItem[];
  convergences?: TripConvergenceHint[];
  documents?: TripDocument[];
  todos?: TripTodo[];
  memo?: TripMemo;
}
export interface Block {
  edit_version?: string;
  is_sample?: boolean;
  id: number; date?: string; start: string; end: string; task_id?: number | null; title: Bi; track: "human" | "agent";
  kind: "focus" | "meeting" | "external_cal" | "agent_duty" | "trip"; source: string; agent: string; conflict: boolean;
  local_conflict?: boolean;
  trip_id?: number; trip_item_id?: number; badge?: string; local_hint?: string;
  transport_mode?: "rail";
  transit?: { departure: string; arrival: string | null };
}
export interface WeekTripBanner {
  trip_id: number; title: Bi; destination: Bi; day_index: number; total_days: number; timezone: string; city: string;
}
export interface WeekDay {
  date: string; weekday: number; blocks: Block[]; total_busy_min: number; focus_min: number; trip?: WeekTripBanner | null;
}
export interface ScheduleWeek { start_date: string; days: WeekDay[] }
export interface MonthDay extends WeekDay {
  in_month: boolean;
  conflict_count?: number;
}
export interface ScheduleMonth { month: string; start_date: string; end_date: string; days: MonthDay[] }
export interface FocusSession {
  id: string; user_id: string; block_id: number | null; task_id: number | null; title: string;
  planned_min: number; actual_min: number; status: "completed" | "cancelled";
  started_at: string; ended_at: string; created_at: string;
}
export interface FocusClock {
  revision: number;
  active: {
    id: string; title: string; planned_min: number; block_id: number | null; task_id: number | null;
    running: boolean; remaining_ms: number; as_of_ms: number;
  } | null;
  received_ms?: number;
}
export interface FocusSummary { today_focus_min: number; week_focus_min: number; recent_sessions: FocusSession[] }
export interface Followup {
  id: number; title: Bi; detail: Bi; agent: string; kind: string;
  expense?: {
    origin: number; last_message_id: number; entry_id?: number; label: string; amount: number; currency: string;
    headcount?: number; participant_names?: string[]; can_split: boolean; needs_members: boolean;
    reminder?: { title: string; at: string; timezone: string };
  };
  expense_scope?: { mode: Message["mode"]; target: string; cabin: Cabin; project_id: number | null; ledger_id: number | null };
  status: "waiting" | "paused" | "done" | "cancelled" | "failed"; check_at: number | null; version: number;
  description?: Bi; note?: string; summary_only?: boolean; notice_id?: number;
  choices: { value: string; label: Bi }[];
  message_id?: number;
  can_discard?: boolean;
  updated_at?: number;
  cabin?: Cabin;
  mode?: Message["mode"];
  target?: string;
  ledger_id?: number;
  stale?: boolean;
}
export interface ScheduleSlot { date: string; start: string; end: string }
export interface TriageItem {
  meeting_reply?: MeetingWindow & { ref: string; username: string; title: string; note?: string; peer?: MeetingWindow };
  reschedulable?: boolean;
  conflict_block?: { id: number; date: string; start: string; end: string };
  scheduled_block?: { id: number; date: string };
  check_day?: string;
  slot_reason?: "unchecked" | "past" | "capacity" | "occupied" | "scheduled" | "unavailable";
  is_sample?: boolean; stale?: boolean; missed?: boolean; wake_on_focus?: boolean; wake_at?: number | null; snooze_count?: number;
  task_id?: number | null; old_due?: string; new_due?: string;
  id: number; tier: "action" | "briefing" | "pulse"; agent: string; kind: string; project_id: number | null;
  title: Bi; bullets: { zh: string[]; en: string[] }; repeat: number;
}
export interface Agent {
  id: number; slug: string; name: string; animal_id: string; avatar_style: string; avatar_url: string;
  role: Bi; charter: Bi; gear: "shadow" | "copilot" | "autopilot"; primary_model: string; fallback_model: string;
  effective_model?: string;
  connectors: string[]; today_cost_cny: number; monthly_budget_cny: number;
}
export type MemoryCategory = "preference" | "schedule_rule" | "fact" | "style";
export type MemoryScope = "global" | "trip" | "project" | "once";
export interface CompanionMemory {
  scope?: MemoryScope; project_id?: number | null; expires_at?: number | null; exception?: boolean; expired?: boolean;
  id: string; user_id: string; agent_key: string; category: MemoryCategory; content: string;
  rule_json: { blocked_weekdays?: number[]; start_min?: number; end_min?: number; after_hour?: number };
  importance: number; source: "user" | "chat" | "autopilot"; active: boolean; created_at: string; updated_at: string;
}
export interface AutopilotRun {
  id: string; user_id: string; agent_key: string; gear: Agent["gear"]; action_type: string;
  title: string; title_zh?: string; title_en?: string; summary: string; summary_zh?: string; summary_en?: string;
  status: "completed" | "undone" | "skipped"; undo_payload: Record<string, unknown>; created_at: string; undone_at: string | null;
}
export interface Channel { version: string; id: number; provider: string; label: string; enabled: boolean; min_tier: string; respect_focus_dnd: boolean; webhook_url?: string }
export interface ManifestStep {
  kind: string; title: string; title_en?: string; start?: string; end?: string; date?: string;
  connection_warning?: { short_min: number; buffer_min: number; badge: string };
  [k: string]: unknown;
}
export type ChatActionKind = "create_trip" | "create_task" | "update_task" | "move_task" | "create_trip_item" | "update_trip_item" | "delete_trip_item" | "create_trip_todo" | "update_trip_memo" | "add_trip_expense" | "add_ledger_expense" | "create_booking" | "create_block" | "move_block" | "delete_block" | "toggle_habit" | "create_vault_item" | "update_vault_item" | "create_contact" | "save_memory" | "manifest";
export interface ChatAction { kind: ChatActionKind; title: string; steps?: ManifestStep[]; booking_trip?: Bi; [k: string]: unknown }
export interface ChatActionResult {
  task_focus?: boolean;
  shift_until?: string;
  type: ChatActionKind; status: "applied" | "queued" | "observed" | "skipped" | "undone"; id?: string | number; title?: string;
}
export interface VaultItem {
  version?: string;
  id: number; kind: "document" | "subscription" | "routine"; title: Bi; expiry_date: string; cadence_days: number;
  note: Bi; days_left: number | null; status: "urgent" | "warn" | "ok" | "invalid";
  amount?: number; currency?: string; billing_cycle?: "once" | "monthly" | "quarterly" | "yearly"; monthly_cny?: number | null;
}
export interface HabitLog {
  id: string; habit_id: string; log_date: string; done: number; created_at: string;
}
export interface Habit {
  version?: string;
  id: string; title: string; cadence: "daily" | "weekdays"; target_per_week: number; active: number;
  created_at: string; logs: HabitLog[]; current_streak: number; longest_streak: number;
}
export interface JournalEntry {
  version?: string;
  id: string; entry_date: string; mood: "energized" | "calm" | "focused" | "tired" | "stressed";
  title: string; body: string; source: "manual" | "shutdown"; created_at: string; updated_at: string;
}
export interface TripExpenseItem { delete_version?: string; ledger_id: number | null; entry_id: number | null; owed_cny: Record<string, number>; id: number; project_id: number; payer: string; amount: number; currency: string; amount_cny: number; category: string; title: Bi; can_delete: boolean; beneficiaries?: string[] }
export interface ExpenseSummary { pending_cny?: number; total_cny: number; fair_share_cny: number; paid_cny: Record<string, number>; owed_cny: Record<string, number>; balance_cny: Record<string, number>; settlements: { from_user: string; to_user: string; amount_cny: number }[]; items: TripExpenseItem[]; rates: Record<string, number> }
export type LedgerKind = "personal" | "shared" | "trip" | "household" | "work" | "debt";
export type LedgerSplitMode = "equal" | "shares" | "exact" | "reimburse";
export interface LedgerParticipant {
  historical?: boolean;
  id: number;
  member_key: string;
  display_name: string;
  role: "owner" | "editor" | "viewer";
  is_virtual: boolean;
  user_id: number | null;
  paid_base: number;
  pending_base?: number;
  owed_base: number;
  net_base: number;
}
export interface LedgerEntryDetailsItem extends LedgerEntryItem {
  can_edit: boolean;
  version: string;
  owed: Record<string, number>;
  owed_base: Record<string, number>;
}
export type ExpenseStage = "posted" | "itemizing" | "estimate";
export interface ExpenseLine { title: string; category: string; amount: number }
export interface LedgerEntryItem {
  stage?: ExpenseStage;
  version?: string;
  items?: ExpenseLine[];
  allocation_pending?: boolean;
  remaining?: number;
  estimated_amount?: number | null;
  estimated_currency?: string | null;
  category_base?: Record<string, number>;
  can_refund?: boolean;
  refunded?: number;
  refund_of?: number | null;
  id: number;
  ledger_id: number;
  entry_type: "expense" | "settlement";
  payer_key: string;
  payer_name: string;
  amount: number;
  currency: string;
  fx_rate_to_base: number;
  amount_base: number;
  category: string;
  split_mode: LedgerSplitMode;
  splits: Record<string, number>;
  beneficiaries: string[];
  title: Bi;
  note: string;
  spent_date: string;
  created_by_label: string;
  created_at: number;
  can_delete: boolean;
}
export interface LedgerSettlement {
  from_key: string;
  from_name: string;
  to_key: string;
  to_name: string;
  amount_base: number;
}
export interface DebtAmounts {
  advanced_base: number;
  repaid_base: number;
  outstanding_base: number;
}
export interface DebtSummary extends DebtAmounts {
  pairs: (DebtAmounts & { debtor_key: string; creditor_key: string })[];
}
export interface LedgerBook {
  members_version?: string;
  id: number;
  owner_id: number;
  project_id: number | null;
  name: Bi;
  kind: LedgerKind;
  base_currency: string;
  monthly_budget: number;
  month_total_base: number;
  posted_count?: number;
  entry_count?: number;
  history_window?: number;
  history_version?: string;
  guest_preview?: { name: Bi; members: string[]; count: number };
  estimated_base?: number;
  pending_base?: number;
  budget_pct: number;
  total_base: number;
  by_currency: Record<string, number>;
  by_category: Record<string, number>;
  participants: LedgerParticipant[];
  settlements: LedgerSettlement[];
  settlement_version?: string;
  entries: LedgerEntryItem[];
  share_enabled: boolean;
  share_allow_write: boolean;
  share_has_passcode: boolean;
  share_token: string;
  is_owner: boolean;
  debt_summary?: DebtSummary;
}
export interface LedgerDraft {
  review?: boolean;
  title: string;
  amount: number;
  currency: string;
  category: string;
  spent_date: string;
  payer_key?: string;
  split_mode: LedgerSplitMode;
  beneficiaries: string[];
  splits?: Record<string, number>;
  engine?: string;
}
export interface FxRatesInfo {
  rates: Record<string, number>;
  source: string;
  updated_at: number;
}
// This view has no account, project, edit or history identifiers.
export interface PublicLedgerData extends Pick<LedgerBook, "name" | "kind" | "base_currency" |
  "total_base" | "share_allow_write" | "debt_summary"> {
  locked: false;
  truncated: boolean;
  confirmed_entry_id?: number;
  confirmed_payer_key?: string;
  fx_rates?: FxRatesInfo;
  participants: Pick<LedgerParticipant, "member_key" | "display_name" | "is_virtual" | "net_base">[];
  entries: (Pick<LedgerEntryItem, "id" | "title" | "entry_type" | "spent_date" | "currency" |
    "amount" | "amount_base" | "payer_key" | "payer_name" | "beneficiaries" | "splits" |
    "split_mode" | "allocation_pending" | "refund_of"> & { created_by_label?: string; category?: string })[];
}
export interface GeoBbox {
  min_lat: number; max_lat: number; min_lon: number; max_lon: number;
  cos_lat: number; pad_x: number; pad_y: number; width: number; height: number;
}
export interface RouteStop { id: number; day: number; end_day?: number; kind: string; time: string; badge: string; travelers?: string[]; title: Bi; meta: Bi; lat: number; lon: number; x: number; y: number; gx?: number; gy?: number; local_name: string; local_address: string; local_note: string; address?: string; position_source?: string }
export interface UnlocatedRouteStop { id: number; day: number; kind: string; title: Bi; meta: Bi; address: string; badge?: string }
export interface RouteLeg { seq?: number; day: number; from_id: number; to_id: number; from_code?: string; to_code?: string; from_title: Bi; to_title: Bi; x1: number; y1: number; x2: number; y2: number; distance_km: number; transit_min: number; badge?: string; kind?: string; travelers?: string[] }
export interface RouteMapData {
  city: Bi; mode?: "local" | "transit" | "empty"; stops: RouteStop[]; legs: RouteLeg[];
  unlocated_stops?: UnlocatedRouteStop[];
  warnings: { day: number; severity: string; title: Bi; detail: Bi }[]; total_km: number;
  bbox?: GeoBbox;
  transit_stops?: RouteStop[]; transit_legs?: RouteLeg[]; transit_km?: number;
  transit_bbox?: GeoBbox;
}
export interface BookingLink { id: number; token: string; title: Bi; duration_min: number; peer_tz: string; target_date: string }
export interface IcsSub { id: number; label: string; url: string; last_synced_at: number; imported_count: number }
export interface LedgerEntry {
  id: number; agent_slug: string; model: string; mode: string; prompt_tokens: number; completion_tokens: number;
  cost_cny: number; summary: string; created_at: number;
  requested_model?: string; model_source?: "" | "reported" | "requested"; model_route?: "" | "vision" | "fallback";
}
export interface NotifLog {
  id: number; provider: string; title: string; status: string; detail: string; created_at: number;
  attempts?: number | null; device_label?: string | null;
}
export interface TzJump { badge: string; title: Bi; start: string; end: string; origin_tz: string; origin_city: string; origin_offset: string; dest_tz: string; dest_city: string; dest_offset: string }
export interface BookingDraft {
  date?: string;
  address?: string;
  kind: "transit" | "stay" | "activity"; day_index: number; end_day?: number; badge: string; title_zh: string; title_en: string;
  start_time: string; end_time: string; origin_tz: string; dest_tz: string; day_offset: number;
  meta_zh: string; meta_en: string; engine: string;
  travelers?: string[];
}
export interface BookingParseResponse {
  audience_version?: string;
  draft: BookingDraft;
  drafts?: BookingDraft[];
  engine?: ChatEngineMeta;
  vault_doc?: TripDocument | null;
}
export interface WeatherDay { date: string; min_c: number; max_c: number; precip_pct: number; condition: string; label: Bi }
export interface RadarAlert {
  kind: string; severity: "warn" | "info"; agent: string; title: Bi; detail: Bi;
  travelers?: string[];
  suggested_search?: { origin: string; destination: string; date: string };
}
export interface RadarData { city: Bi; timezone: string; weather_source: string; weather: WeatherDay[]; alerts: RadarAlert[]; convergences?: TripConvergenceHint[] }
export interface FlightOption {
  badge: string; carrier: Bi; origin_code: string; dest_code: string; origin_tz: string; dest_tz: string;
  start_time: string; end_time: string; day_offset: number; duration_min: number; price_cny: number;
  title_zh: string; title_en: string; meta_zh: string; meta_en: string;
}
export interface FlightSearchResult {
  origin: { code: string; city: Bi; tz: string };
  destination: { code: string; city: Bi; tz: string };
  date: string; source: string; flights: FlightOption[];
  links: { google_flights: string; trip_com: string };
}
export interface ChatAttachment {
  visibility?: DocumentVisibility;
  id: string; url: string; mime_type: string; filename: string;
  byte_size: number; width: number; height: number;
}
export type ChatEngineMode = "live_gateway" | "local_planner" | "circuit_open" | "gateway_error";
export interface ChatEngineMeta {
  mode: ChatEngineMode; provider: string; label: Bi;
  model_origin?: "ops" | "environment" | "default";
  model?: string; vision_capable?: boolean; reason?: string;
  model_source?: "reported" | "requested";
}
export interface OrbitUiIntent {
  protocol: "orbit.ui_intent.v1";
  action_id: string;
  change_kind: "navigate" | "write";
  cabin: Cabin;
  target_kind?: "cabin" | "trip" | "task" | "block" | "trip_item" | "vault" | "memory" | "ritual" | "week" | "contact";
  target_id?: string | number;
  date?: string;
  label: Bi;
}
export interface TripArchiveCandidate {
  attachment_id: string; project_id: number; project_name: Bi; original_name: string; doc_kind: string; item_ids?: number[];
  archived_doc?: { id: string; project_id: number; title: string; ext: string; file_url: string } | null;
}
type MeetingTime = { date: string; start: string; end: string };
export interface MeetingOffer {
  username: string; display_name: string; grant_version: string;
  home_zone: string; peer_zone: string; search_zone: string; unavailable: string | null;
  slots: (MeetingTime & { peer: MeetingTime; utc_start: number })[];
  sent?: { title: string; slot_index: number };
}

export interface Message {
  id: number; mode: "router" | "direct" | "roundtable"; sender: "user" | "agent"; speaker: string;
  speaker_name: Bi; content: Bi; action: ChatAction | null; action_state: "" | "applied" | "undone" | "dismissed";
  can_discard?: boolean;
  user_message_id?: number;
  schedule_retry?: { date: string; start: string; until: string; duration: number; timezone: string; version: number; scheduled: boolean };
  action_results?: ChatActionResult[];
  attachments?: ChatAttachment[];
  meta?: {
    direct_target?: string;
    single_agent?: boolean;
    schedule_continuation?: boolean;
    delegation?: string;
    google_day?: { day: string; zone: string; details: boolean };
    meeting_offer?: MeetingOffer;
    shared_skill_request?: "previous_memory";
    scope_project?: number | null;
    cabin?: Cabin;
    ledger_id?: number;
    engine?: ChatEngineMeta;
    reply_kind?: string;
    citations?: string[];
    flight_board?: { number: string; airport: string; direction: "departure" | "arrival"; scheduled: string; revised?: string };
    evidence?: { tool: string; label: string; document_id?: string }[];
    bullets?: string[];
    ui_intents?: OrbitUiIntent[];
    trip_archive_candidates?: TripArchiveCandidate[];
    archived_trip_docs?: { id: string; project_id: number; title: string; ext: string; file_url: string }[];
  };
}
export interface ChatStreamDone {
  type: "done"; messages: Message[]; action_results: ChatActionResult[]; engine: ChatEngineMeta;
}
export type ChatStreamPacket =
  | { type: "routed"; seat: string; seats: string[] }
  | { type: "grounded"; history_turns: number }
  | { type: "seat_thinking"; seats: string[] }
  | { type: "workspace_read" | "web_searching" | "understanding" | "checking_records"; seat: string }
  | { type: "delta"; seat: string; text: string }
  | { type: "seat_message"; seat: string; message: Message }
  | { type: "error"; status: number; detail: string }
  | ChatStreamDone;
export interface Overlap { start: string; end: string }
export interface UserInfo {
  trip_document_visibility?: DocumentVisibility;
  id: number; username: string; display_name: string; locale: Locale; theme: Theme; skin?: Skin; minimal_tone?: MinimalTone;
  trash_retention_days?: number; focus_dnd: boolean;
  daily_capacity_hours: number; home_timezone: string; secondary_timezone: string; quiet_hours: string; ics_path: string;
}
export interface TrashSummary {
  total: number;
  retention_days: number;
  by_cabin: Record<Cabin, number>;
}
export interface TrashItem {
  id: number;
  version: string;
  cabin: Cabin;
  entity_kind: string;
  original_id: string;
  title: Bi;
  subtitle: Bi;
  deleted_at: number;
  purge_after: number;
  days_left: number;
}
export interface TrashListResponse extends TrashSummary {
  versions: Record<Cabin | "all", string>;
  retention_options: Record<number, { expires_now: number; version: string }>;
  items: TrashItem[];
}
export interface PublicProjectTask {
  id: number;
  title: Bi;
  status: Task["status"];
  priority: Task["priority"];
  due_date: string;
  milestone_id: number | null;
  milestone_title: Bi | null;
  is_milestone: boolean;
  subtasks_total: number;
  subtasks_done: number;
  comments_count?: number;
}
export interface PublicProjectPortalData {
  locked: boolean;
  project_name?: Bi;
  project?: {
    id: number;
    name: Bi;
    description: Bi;
    cycle: string;
    target_date: string;
    timezone: string;
    health: ProjectHealth;
    status: string;
    owner_name: string;
    member_count: number;
    updated_at: number;
  };
  metrics?: {
    total_tasks: number;
    done_tasks: number;
    in_progress_tasks: number;
    review_tasks: number;
    backlog_tasks: number;
    completion_pct: number;
    overdue_tasks: number;
    high_priority_open: number;
    focus_min: number;
    estimate_min: number;
    by_status: Record<string, number>;
    by_priority: Record<string, number>;
  } | null;
  milestones?: ProjectMilestone[];
  updates?: ProjectUpdate[];
  tasks?: PublicProjectTask[];
  options?: {
    show_backlog: boolean;
    show_comments: boolean;
    show_metrics: boolean;
  };
}
export interface Shield {
  project_id: number; name: Bi; destination: Bi; timezone: string; start_date: string; end_date: string;
  active: boolean; days_until: number; starts_at?: string; ends_at?: string; departure_tz?: string;
}
export interface DelegationSettings {
  version?: string;
  link_enabled: boolean;
  link_token: string;
  link_path: string;
  has_passcode: boolean;
  allow_view_schedule: boolean;
  schedule_detail_tier: "free_busy" | "full";
  include_trips: boolean;
  allow_propose: boolean;
}
export type PeerScheduleTarget = { username: string; version: string; day: string; viewerDay: string };

export interface DelegationGrant {
  version?: string;
  username: string;
  display_name: string;
  timezone: TzSnap;
  allow_view_schedule: boolean;
  schedule_detail_tier: "free_busy" | "full";
  include_trips: boolean;
  allow_propose: boolean;
}
export interface PeerDirectoryEntry {
  username: string;
  display_name: string;
  timezone: TzSnap;
}
export interface MeetingWindow {
  date: string; start: string; end: string; timezone: string;
}
export interface MeetingReceipt extends MeetingWindow {
  ref: string; username: string; title: string; message_id: number | null;
  peer?: MeetingWindow; can_replace?: boolean;
  status: "reschedule" | "waiting" | "accepted" | "declined" | "changed" | "withdrawn" | "zone_changed" | "past";
  mine?: { id: number; date: string }; moved?: boolean; removed?: boolean;
}
export interface DelegationState {
  meetings?: MeetingReceipt[];
  settings: DelegationSettings;
  grants: DelegationGrant[];
  shared_with_me: DelegationGrant[];
  directory: PeerDirectoryEntry[];
}
export interface SharedScheduleBlock {
  id: string;
  date: string;
  start: string;
  end: string;
  viewer_start: string;
  viewer_end: string;
  day_delta: number;
  end_day_delta?: number;
  kind: string;
  title: Bi;
}
export interface SharedFreeSlot {
  start: string;
  end: string;
  viewer_start: string;
  viewer_end: string;
  day_delta: number;
}
export interface SharedDay {
  date: string;
  weekday: number;
  total_busy_min: number;
  blocks: SharedScheduleBlock[];
  free_slots: SharedFreeSlot[];
}
export interface SharedTripItem {
  day: number;
  date: string;
  kind: string;
  badge: string;
  start: string;
  end: string;
  title: Bi;
}
export interface SharedTrip {
  id: number;
  title?: Bi;
  destination: Bi;
  timezone: string;
  city: string;
  offset: string;
  start_date: string;
  end_date: string;
  active: boolean;
  items: SharedTripItem[];
}
export interface SharedScheduleData {
  locked?: boolean;
  host_name?: string;
  host: { username: string; display_name: string; timezone: TzSnap };
  viewer_tz: string;
  viewer_city: string;
  permissions: {
    allow_view_schedule: boolean;
    schedule_detail_tier: "free_busy" | "full";
    include_trips: boolean;
    allow_propose: boolean;
  };
  start_date: string;
  days: SharedDay[];
  trips: SharedTrip[];
  catalog?: { tz: string; city: string; offset: string }[];
}
export type ConnectionCircle = "inner" | "friend" | "travel" | "work" | "external";
export interface FriendLinkInfo {
  enabled: boolean;
  token: string;
  path: string;
}
export interface PlatformFriend {
  version?: string;
  friendship_id: number;
  contact_id: number | null;
  user_id: number;
  username: string;
  display_name: string;
  alias: string;
  circle: ConnectionCircle;
  role_title: string;
  timezone: TzSnap;
  contact_hint: string;
  important_date: string;
  preferences: string;
  notes: string;
  connected_at: number;
}
export interface ExternalContact {
  version?: string;
  id: number;
  display_name: string;
  handle: string;
  circle: ConnectionCircle;
  role_title: string;
  timezone: TzSnap;
  contact_hint: string;
  important_date: string;
  preferences: string;
  notes: string;
  bind_token: string;
  created_at: number;
  updated_at: number;
}
export interface IncomingFriendRequest {
  id: number;
  from_user_id: number;
  username: string;
  display_name: string;
  timezone: TzSnap;
  note: string;
  created_at: number;
}
export interface OutgoingFriendRequest {
  id: number;
  to_user_id: number;
  username: string;
  display_name: string;
  timezone: TzSnap;
  note: string;
  created_at: number;
}
export interface ConnectionsState {
  friends: PlatformFriend[];
  external_contacts: ExternalContact[];
  incoming_requests: IncomingFriendRequest[];
  outgoing_requests: OutgoingFriendRequest[];
  friend_link: FriendLinkInfo;
  can_issue_signup_invite: boolean;
}
export interface PublicFriendLinkData {
  host: {
    username: string;
    display_name: string;
    timezone: string;
    city: string;
    city_name: Bi;
    offset: string;
  };
  bind_contact_name: string;
  registration_mode: "open" | "invite_only" | "closed" | "bootstrap";
}
export interface OrbitState {
  recommendation?: { is_sample?: boolean; title: Bi; reason: Bi; minutes: number; task_id?: number; triage_id?: number; preference?: string } | null;
  followups?: Followup[];
  briefing_version: string;
  notification_policy?: { summary_only: boolean; urgent: "all" | "travel" | "none" };
  snoozed?: (TriageItem & { wake_at: number | null })[];
  today_schedule?: Block[];
  today_capacity?: { planned: number; limit: number };
  user: UserInfo; today: string; schedule_date: string; version?: string; projects: Project[]; tasks: Task[]; trip_items: TripItem[];
  trip_expenses: Record<number, ExpenseSummary>; schedule: Block[]; tz_jump: TzJump | null; free_slots: Overlap[];
  focus_summary?: FocusSummary;
  focus_timer?: FocusClock;
  booking_links: BookingLink[]; ics_subscriptions: IcsSub[]; life_vault: VaultItem[];
  subscription_estimate?: { monthly_cny: number; annual_cny: number; has_fx: boolean; missing_rates: string[] };
  habits: Habit[]; journal_entries: JournalEntry[];
  llm_gateway: ChatEngineMeta; llm_ledger: LedgerEntry[]; notification_logs: NotifLog[];
  capacity: { planned: number; limit: number };
  timezones: {
    home: TzSnap; secondary: TzSnap; catalog: { tz: string; city: string; city_name?: Bi; offset: string }[];
    overlap_secondary: Overlap[]; overlap_team: Overlap[];
    team: { username: string; display_name: string; timezone: TzSnap }[];
  };
  travel_shield: Shield | null;
  mascots: { animals: { id: string; name: Bi }[]; styles: { id: string; name: Bi }[] };
  triage: TriageItem[]; agents: Agent[]; channels: Channel[]; messages: Message[]; revision: number;
  memories: CompanionMemory[]; autopilot_runs: AutopilotRun[];
  delegation: DelegationState;
  connections?: ConnectionsState;
  ledgers?: LedgerBook[];
  fx_rates?: FxRatesInfo;
  trash_summary?: TrashSummary;
}
export type AppState = OrbitState;
