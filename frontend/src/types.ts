export interface Person {
  id: string;
  name: string;
  title?: string;
  email?: string;
  team_id?: string | null;
  team_name?: string | null;
}

export interface Team {
  id: string;
  name: string;
  active?: boolean;
  lead_id?: string | null;
  lead_name?: string | null;
  member_count?: number | null;
  open_count?: number | null;
  overdue_count?: number | null;
}

export type FieldKind = "text" | "number" | "select" | "textarea";

export type FieldValue = string | number | null;

export type FieldValues = Record<string, FieldValue>;

export interface FieldDef {
  key: string;
  label: string;
  kind: FieldKind;
  required?: boolean;
  unit?: string;
  min?: number;
  max?: number;
  options?: string[];
}

export interface ItemField extends FieldDef {
  value: FieldValue;
}

export interface WorkType {
  id: string;
  name: string;
  description: string;
  default_checklist: string[];
  default_recurrence_days: number | null;
  require_photo?: boolean;
  require_signoff?: boolean;
  fields?: FieldDef[];
  created_at?: string;
  item_count?: number;
  open_count?: number;
}

export interface ItemTag {
  id?: string;
  name: string;
}

export interface TagInfo {
  id?: string;
  name: string;
  count?: number;
  item_count?: number;
}

export interface SavedView {
  id: string;
  name: string;
  query_params?: Record<string, unknown> | string | null;
  created_at?: string;
}

export interface BulkResult {
  id: string;
  ok: boolean;
  error?: string;
}

export interface BulkResponse {
  results?: BulkResult[];
  updated?: number;
}

export interface WorkItem {
  id: string;
  type_id: string;
  title: string;
  subject: string;
  details: string;
  owner_id: string | null;
  priority: string;
  state: string;
  due_on: string | null;
  created_at: string;
  created_by: string | null;
  started_at: string | null;
  completed_at: string | null;
  completed_by: string | null;
  proof_note: string;
  blocked_reason: string;
  recurrence_id: string | null;
  updated_at: string;
  type_name: string;
  owner_name: string | null;
  completed_by_name: string | null;
  team_id?: string | null;
  team_name?: string | null;
  asset_id?: string | null;
  asset_name?: string | null;
  asset_path?: string | null;
  steps_total: number;
  steps_done: number;
  parts_total?: number;
  parts_done?: number;
  parts_overdue?: number;
  rollup_overdue?: boolean;
  require_photo?: boolean;
  require_signoff?: boolean;
  verified_at?: string | null;
  verified_by?: string | null;
  verified_by_name?: string | null;
  unverified?: boolean;
  source_product?: string | null;
  source_kind?: string | null;
  source_id?: string | null;
  source_title?: string | null;
  decided_by?: string | null;
  decided_at?: string | null;
  source_url?: string | null;
  context_snapshot?: string | null;
  fields?: ItemField[];
  field_values?: FieldValues;
  steps?: ChecklistStep[];
  events?: ItemEvent[];
  attachments?: Attachment[];
  parent?: ItemParent | null;
  parts?: ItemPart[];
  tags?: ItemTag[];
  archived_at?: string | null;
}

export interface AuditEntry {
  id: string;
  at: string;
  actor_label?: string | null;
  action: string;
  entity_kind?: string | null;
  entity_id?: string | null;
  details?: Record<string, unknown> | string | null;
}

export interface AuditList {
  items?: AuditEntry[];
  total?: number;
  limit?: number;
  offset?: number;
}

export interface Asset {
  id: string;
  name: string;
  kind?: string | null;
  parent_id?: string | null;
  active?: boolean;
  path?: string | null;
  open_count?: number | null;
  overdue_count?: number | null;
}

export interface AssetList {
  assets?: Asset[];
}

export interface ItemParent {
  id: string;
  title: string;
  state: string;
  parts_total?: number;
  parts_done?: number;
  parts_overdue?: number;
  rollup_overdue?: boolean;
}

export interface ItemPart {
  id: string;
  title: string;
  owner_name?: string | null;
  state: string;
  due_on?: string | null;
}

export interface ChecklistStep {
  id: string;
  item_id: string;
  position: number;
  label: string;
  done: boolean;
  done_at: string | null;
  done_by: string | null;
  done_by_name?: string | null;
}

export interface AppNotification {
  id: string;
  kind: string;
  title: string;
  body: string;
  link?: string | null;
  read_at?: string | null;
  created_at: string;
}

export interface NotificationsResult {
  notifications?: AppNotification[];
  unread_count?: number;
}

export interface ItemComment {
  id: string;
  item_id?: string;
  author_id?: string | null;
  author_label: string;
  body: string;
  created_at: string;
}

export interface ItemEvent {
  seq: number;
  id: string;
  item_id: string;
  at: string;
  actor_id: string | null;
  actor_label: string;
  action: string;
  detail: Record<string, unknown>;
}

export interface OverviewCounts {
  overdue: number;
  due_today: number;
  next_7_days: number;
  unscheduled: number;
  open_total: number;
  in_progress: number;
  blocked: number;
  done_this_week: number;
}

export interface Overview {
  today: string;
  counts: OverviewCounts;
  buckets: {
    overdue: WorkItem[];
    due_today: WorkItem[];
    next_7_days: WorkItem[];
    unscheduled: WorkItem[];
  };
}

export interface ItemList {
  items: WorkItem[];
  total: number;
  limit: number;
  offset: number;
}

export interface RecurrenceRule {
  id: string;
  type_id: string;
  title: string;
  subject: string;
  details: string;
  owner_id: string | null;
  checklist: string[];
  interval_days: number;
  next_due_on: string;
  active: boolean;
  last_spawned_on: string | null;
  created_at: string;
  type_name: string;
  owner_name: string | null;
  spawned_count: number;
}

export interface RunResult {
  today: string;
  created: { id: string; title: string; due_on: string; recurrence_id: string }[];
}

export interface AppConfig {
  company: string;
  slug: string;
  config_version: number;
  states: string[];
  open_states: string[];
  priorities: string[];
  test_mode?: boolean;
  ask_enabled?: boolean;
  stt_enabled?: boolean;
  workers_see_all?: boolean;
  visibility?: { workers_see_all?: boolean };
}

export interface ContextItem {
  id: string;
  source_product: string;
  kind: string;
  source_id: string;
  title: string;
  summary?: string | null;
  decided_by?: string | null;
  decided_at?: string | null;
  source_url?: string | null;
  source_updated_at?: string | null;
  synced_at?: string | null;
}

export interface AskSource {
  kind: string;
  id: string;
  title: string;
}

export interface AskAction {
  type?: string;
  kind?: string;
  action?: string;
  id?: string;
  target_id?: string;
  item_id?: string;
  context_id?: string;
  label?: string;
}

export interface AskResult {
  answer: string;
  sources?: AskSource[];
  actions?: AskAction[];
  not_found?: boolean;
  model?: string | null;
  truncated?: boolean;
}

export type Role = "admin" | "manager" | "member" | "viewer";

export interface ImpersonatedUser {
  id: string;
  name: string;
  email: string;
  role: Role;
}

export interface AuthUser {
  id: string;
  email: string;
  name: string;
  role: Role;
  person_id: string | null;
  active: boolean;
  created_at?: string;
  is_tester?: boolean;
  impersonating?: ImpersonatedUser | null;
}

export interface LoginResult {
  user: AuthUser;
}

export interface UsersResult {
  users: AuthUser[];
}

export interface CreateUserResult {
  user: AuthUser;
  generated_password?: string;
}

export interface ResetPasswordResult {
  generated_password: string;
}

export interface Attachment {
  id: string;
  item_id?: string;
  step_id: string | null;
  filename: string;
  mime: string;
  size_bytes: number;
  caption: string | null;
  uploaded_by?: string | null;
  uploaded_by_name?: string | null;
  created_at: string;
}
