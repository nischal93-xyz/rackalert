export type AlarmStateName = "normal" | "active_unacked" | "active_acked" | "cleared_unacked" | "shelved";

export interface Alarm {
  tag: string;
  point: string;
  description: string;
  priority: 1 | 2 | 3 | 4;
  priority_label: string;
  area: string;
  asset: string;
  location: string;
  condition: string;
  setpoint: number;
  deadband: number;
  units: string;
  state: AlarmStateName;
  state_label: string;
  condition_active: boolean;
  value: number | null;
  last_update_at: string | null;
  active_since: string | null;
  acked_by: string | null;
  acked_at: string | null;
  shelve: { actor: string; reason: string; shelved_at: string; expires_at: string } | null;
  silenced_until: string | null;
  chattering: boolean;
  max_shelve_s: number;
}

export interface AlarmHistoryItem {
  kind: string;
  at: string;
  from_state: string;
  to_state: string;
  actor: string | null;
  note: string | null;
  value: number | null;
}

export interface AlarmDetail extends Alarm {
  history: AlarmHistoryItem[];
  trend: [number, number][];
}

export interface PointValue {
  point: string;
  value: number | null;
  quality: string;
  ts: number;
}

export interface PointMeta {
  id: string;
  asset: string;
  asset_type: string;
  area: string;
  signal: string;
  units: string;
  location: string;
  discrete: boolean;
  lo: number | null;
  hi: number | null;
  value: number | null;
  quality: string;
  ts: number | null;
}

export interface User {
  id: number;
  email: string;
  display_name: string;
  role: "admin" | "engineer" | "viewer";
  totp_enabled: boolean;
  recovery_codes_left: number;
  ntfy_topic: string | null;
}

export interface Incident {
  tag: string;
  priority: number;
  policy: string;
  started_at: string;
  next_due_at: string | null;
  next_step: number | null;
  pages: { step_index: number; user_id: number; label: string; at: string }[];
}

export interface AuditEntry {
  id: number;
  at: string;
  actor: string;
  action: string;
  target: string | null;
  outcome: string;
  step_up: boolean;
  ip: string | null;
  details: Record<string, unknown>;
  entry_hash: string;
}
