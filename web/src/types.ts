export type Locale = "zh" | "en";
export type Theme = "light" | "dark";
export type Cabin = "triage" | "schedule" | "work" | "trips" | "life" | "agents";
export type Bi = { zh: string; en: string };
export type TzState = "work" | "evening" | "quiet";
export interface TzSnap { tz: string; city: string; offset: string; local_time: string; date: string; state: TzState }
export interface Member { username: string; display_name: string; role: "owner" | "editor" | "viewer"; timezone: TzSnap }
export interface Project {
  id: number; slug: string; domain: "work" | "trip" | "life"; name: Bi; description: Bi;
  visibility: "private" | "shared"; cycle: string; timezone: string; start_date: string; end_date: string;
  destination: Bi; role: "owner" | "editor" | "viewer"; members: Member[];
}
export interface Task {
  id: number; project_id: number; title: Bi; status: "backlog" | "in_progress" | "review" | "done";
  priority: "P0" | "P1" | "P2"; assignee_kind: "human" | "agent" | "cowork"; assignee: string;
  appetite_blocks: number; due_date: string; artifact: Bi | null; is_milestone: boolean;
}
export interface TripItem {
  id: number; project_id: number; day: number; kind: "transit" | "stay" | "activity" | "checklist";
  start: string; end: string; origin_tz: string; dest_tz: string; day_offset: number; badge: string;
  title: Bi; meta: Bi; checked: boolean; assignee: string; date: string; duration_min: number | null;
  home_hint: { time: string; day_delta: number; city: string } | null;
}
export interface Block {
  id: number; start: string; end: string; title: Bi; track: "human" | "agent";
  kind: "focus" | "meeting" | "external_cal" | "agent_duty"; source: string; agent: string; conflict: boolean;
}
export interface TriageItem {
  id: number; tier: "action" | "briefing" | "pulse"; agent: string; kind: string; project_id: number | null;
  title: Bi; bullets: { zh: string[]; en: string[] }; repeat: number;
}
export interface Agent {
  id: number; slug: string; name: string; animal_id: string; avatar_style: string; avatar_url: string;
  role: Bi; charter: Bi; gear: "shadow" | "copilot" | "autopilot"; primary_model: string; fallback_model: string;
  connectors: string[]; today_cost_cny: number; monthly_budget_cny: number;
}
export interface Channel { id: number; provider: string; label: string; enabled: boolean; min_tier: string; respect_focus_dnd: boolean }
export interface ChatAction { kind: "create_task" | "create_trip_item" | "create_booking" | "create_block"; title: string; [k: string]: unknown }
export interface BookingDraft {
  kind: "transit" | "stay"; day_index: number; badge: string; title_zh: string; title_en: string;
  start_time: string; end_time: string; origin_tz: string; dest_tz: string; day_offset: number;
  meta_zh: string; meta_en: string; engine: string;
}
export interface WeatherDay { date: string; min_c: number; max_c: number; precip_pct: number; condition: string; label: Bi }
export interface RadarAlert {
  kind: string; severity: "warn" | "info"; agent: string; title: Bi; detail: Bi;
  suggested_search?: { origin: string; destination: string; date: string };
}
export interface RadarData { city: Bi; timezone: string; weather_source: string; weather: WeatherDay[]; alerts: RadarAlert[] }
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
export interface Message {
  id: number; mode: "router" | "direct" | "roundtable"; sender: "user" | "agent"; speaker: string;
  speaker_name: Bi; content: Bi; action: ChatAction | null; action_state: "" | "applied" | "undone";
}
export interface Overlap { start: string; end: string }
export interface UserInfo {
  id: number; username: string; display_name: string; locale: Locale; theme: Theme; focus_dnd: boolean;
  daily_capacity_hours: number; home_timezone: string; secondary_timezone: string; quiet_hours: string; ics_path: string;
}
export interface Shield {
  project_id: number; name: Bi; destination: Bi; timezone: string; start_date: string; end_date: string;
  active: boolean; days_until: number;
}
export interface AppState {
  user: UserInfo; today: string; projects: Project[]; tasks: Task[]; trip_items: TripItem[]; schedule: Block[];
  capacity: { planned: number; limit: number };
  timezones: {
    home: TzSnap; secondary: TzSnap; catalog: { tz: string; city: string; offset: string }[];
    overlap_secondary: Overlap[]; overlap_team: Overlap[];
    team: { username: string; display_name: string; timezone: TzSnap }[];
  };
  travel_shield: Shield | null;
  mascots: { animals: { id: string; name: Bi }[]; styles: { id: string; name: Bi }[] };
  triage: TriageItem[]; agents: Agent[]; channels: Channel[]; messages: Message[]; revision: number;
}
