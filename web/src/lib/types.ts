// Shapes of the Slate REST API (src/slate/api/schemas.py). Times are UTC ISO 8601 strings.

export type StatusKind = 'open' | 'active' | 'done' | 'cancelled';
export type Priority = 'urgent' | 'high' | 'normal' | 'low';
export type AccountKind = 'person' | 'agent';
export type Source = 'ui' | 'api' | 'mcp' | 'system';

export interface NextStep {
  item_id: string;
  title: string;
  assignee_ids: string[];
  due_at: string;
}

export interface Section {
  whiteboard_url?: string | null;
  id: string;
  name: string;
  slug: string;
  position: number;
  audience: 'personal' | 'ai' | 'work' | 'family';
  created_at: string;
  archived_at: string | null;
  color?: string | null;
  /** Hidden from members unless shared with them (owners and admins still see it). */
  private?: boolean;
  /** Whether this section is tracked as a project with a computed next step. */
  project?: boolean;
  /** Server-computed next actionable step for a project section, or null. */
  next_step?: NextStep | null;
}

export interface Status {
  id: string;
  name: string;
  kind: StatusKind;
  color: string | null;
  position?: number | null;
}

export type CustomFieldType = 'text' | 'dropdown' | 'number' | 'checkbox';
export type CustomFieldValue = string | number | boolean | null;

export interface CustomField {
  id: string;
  list_id: string;
  name: string;
  field_type: CustomFieldType;
  options: string[] | null;
  position: number;
  created_at: string;
  updated_at: string;
}

export interface CustomFieldCreate {
  name: string;
  field_type: CustomFieldType;
  options?: string[] | null;
  position?: number;
}

export interface CustomFieldUpdate {
  name?: string;
  options?: string[] | null;
  position?: number;
}

export interface List {
  id: string;
  section_id: string;
  name: string;
  slug: string;
  position: number;
  default_status_id: string | null;
  created_at: string;
  archived_at: string | null;
  private?: boolean;
  /** `tasks` (a board) or `drawer` (a list of documents). */
  kind?: 'tasks' | 'drawer';
  /** What belongs in this list and how a card here is finished (Markdown). */
  note_md?: string | null;
  /** A card created here with no assignees gets this account. */
  default_assignee_id?: string | null;
  /** Tag names added to a card created here. */
  default_tags?: string[];
  /** Holds material, not work: its open cards count nowhere as open or overdue work. */
  reference?: boolean;
  statuses: Status[];
  custom_fields?: CustomField[];
}

export interface Assignee {
  id: string;
  handle: string;
  display_name: string;
  kind: AccountKind;
}

export type Role = 'owner' | 'admin' | 'member' | 'guest';
export type Level = 'view' | 'comment' | 'edit';
export type SectionLevel = Level | 'partner';

/** How an agent is woken for a task (accounts.wake). */
export type Wake = 'push' | 'pull' | 'manual';
/** What a task's run control does: Run now, Nudge or Copy brief. */
export type RunMode = 'run' | 'nudge' | 'brief';

export interface Account extends Assignee {
  wake?: Wake;
  created_at?: string;
  disabled_at?: string | null;
  role?: Role;
  owner_account_id?: string | null;
  scope?: {
    section_ids?: string[];
    list_ids?: string[];
    level?: Level | null;
    denied_actions?: string[];
  } | null;
  timezone?: string | null;
}

export interface EffectiveAccess {
  account_id: string;
  handle: string;
  display_name: string;
  kind: AccountKind;
  role: Role;
  owner_account_id?: string | null;
  owner_active?: boolean | null;
  token_id?: string | null;
  token_label?: string | null;
  all_lists: boolean;
  max_level: Level | null;
  general: boolean;
  limited: boolean;
  projects: { id: string; name: string; level: SectionLevel | null; private: boolean }[];
  lists: { id: string; section_id: string; name: string; level: Level; private: boolean }[];
  actions_allowed: string[];
  actions_denied: string[];
  actions: { key: string; label: string; allowed: boolean; denied_by?: 'workspace' | 'owner' | null }[];
  sign_off: {
    hold_done: boolean;
    completion_mode: 'review_required' | 'auto_close';
    runtime_approvals: 'workspace_member_only' | 'not_applicable';
  };
}

/** What this token reaches (GET /me `access`); the server enforces it either way. */
export interface MyAccess {
  all: boolean;
  level: Level;
  /** Owner or admin with an unlimited token: the Members page and sharing. */
  manage: boolean;
  general: boolean;
  /** The token is narrowed below its account (an agent's one-list token). */
  limited?: boolean;
  /** Section id -> level; null = seen only through one of its lists. */
  sections: Record<string, SectionLevel | null>;
  lists: Record<string, Level>;
}

export interface Share {
  id: string;
  account_id: string;
  scope_kind: 'section' | 'list';
  scope_id: string;
  level: SectionLevel;
  created_by: string;
  created_at: string;
}

export interface AccessRow {
  account_id: string;
  handle?: string | null;
  display_name?: string | null;
  kind?: AccountKind | null;
  role?: Role | null;
  level: SectionLevel;
  via: 'role' | 'section' | 'share';
  share_id: string | null;
  invited_by_id?: string | null;
  invited_by_name?: string | null;
}

export interface PrivateAffectedAccount {
  account_id: string;
  handle: string;
  display_name: string;
  kind: AccountKind;
  role: Role;
  assigned: number;
  asked: number;
  watching: number;
}

export interface PrivatePreview {
  already_private: boolean;
  affected: PrivateAffectedAccount[];
  other_losing_access: number;
}

export interface SectionRemovalResult {
  removed_shares: number;
  revoked_invitations: number;
  revoked_sessions: number;
  remaining_shares: number;
  removed_invited_guests?: number;
}

export interface Member {
  account: Account;
  role: Role;
  shares: number;
  last_active_at: string | null;
  invited_by_partner?: boolean;
  invited_by_name?: string | null;
}

export interface AuditActor {
  id: string;
  handle: string | null;
  display_name: string | null;
  kind: 'person' | 'agent' | null;
}

export type Reversibility = 'reversible' | 'external_irreversible' | 'not_reversible';
export type ExternalEffect = 'webhook' | 'email' | 'push';

export interface AuditEntry {
  id: string;
  at: string;
  type: string;
  field: string | null;
  before: unknown;
  after: unknown;
  source: string;
  session_ref: string | null;
  run_key?: string | null;
  run_label?: string | null;
  reversibility?: Reversibility;
  external_effects?: ExternalEffect[];
  actor: AuditActor;
  item_id: string | null;
  subject_id: string | null;
  item: { id: string; title: string; list_id: string; list_name: string | null } | null;
  summary: string;
}

export interface RunRevertStep {
  event_id: string;
  at: string;
  type: string;
  field: string | null;
  item_id: string | null;
  item_title: string | null;
  summary: string;
  status: 'ready' | 'conflict' | 'external_irreversible' | 'not_reversible';
  board_reversible: boolean;
  before: unknown;
  after: unknown;
  current: unknown;
  external_effects: ExternalEffect[];
  reason: string | null;
}

export interface RunRevertPreview {
  run_key: string | null;
  reversible_count: number;
  conflict_count: number;
  external_irreversible_count: number;
  not_reversible_count: number;
  can_revert: boolean;
  can_revert_partial: boolean;
  steps: RunRevertStep[];
}

export interface RunRevertResult {
  reverted: number;
  skipped_conflicts: number;
  external_irreversible_count: number;
  item_ids: string[];
}

export interface AuditPage {
  entries: AuditEntry[];
  next_before: string | null;
  has_more: boolean;
}

export interface ChatSource {
  channel: string;
  channel_name: string;
  thread_id: string;
  message_id: string;
  url: string;
}

export interface TaskSource {
  kind: 'doc' | 'chat';
  doc_id?: string | null;
  quote?: string | null;
  start?: number | null;
  end?: number | null;
  channel?: string | null;
  thread_id?: string | null;
  message_id?: string | null;
}

export interface LatestComment {
  id: string;
  author_id: string | null;
  author_handle: string | null;
  author_kind: 'person' | 'agent' | 'guest' | null;
  snippet: string;
  created_at: string;
  edited_at: string | null;
}

export interface Item {
  id: string;
  list_id: string;
  parent_id: string | null;
  kind: 'task';
  title: string;
  /** Absent while only the open tasks have loaded (`board.partial`): not the same as empty. */
  body_md?: string;
  /** Whether it has a description, while `body_md` is absent; an older server does not say. */
  has_body?: boolean;
  /** Newest visible comment snippet, loaded on demand via `GET /items?fields=...,latest_comment`. */
  latest_comment?: LatestComment | null;
  source?: TaskSource | null;
  source_chat?: ChatSource | null;
  status: Status | null;
  priority: Priority | null;
  start_at: string | null;
  due_at: string | null;
  /** The due date was set without a time (stored as 17:00 workspace time; the time is not shown). */
  due_date_only?: boolean;
  completed_at: string | null;
  waiting_on_account_id: string | null;
  acceptance_md: string | null;
  recurrence_id: string | null;
  occurrence_at: string | null;
  external_ref: string | null;
  position: number;
  /** Null to a project's guest when a workspace agent filed it. */
  created_by: string | null;
  created_at: string;
  updated_at: string;
  archived_at: string | null;
  assignees: Assignee[];
  /** True for a guest when an account outside their project view is assigned to this card. */
  assigned_hidden?: boolean;
  tags: string[];
  custom_fields?: Record<string, CustomFieldValue>;
  subtask_count: number;
  comment_count: number;
  /** Account ids of the open Asks (assigned comments) on it: the card's "?" badge. */
  open_asks?: string[];
  // Task window (checklists and attachments); optional so older fixtures still type-check.
  checklist_done?: number;
  checklist_total?: number;
  attachment_count?: number;
  // ClickUp-parity fields; optional so older payloads and fixtures still type-check.
  blocked_by?: string[];
  blocking?: string[];
  related?: string[];
  /** Items this one duplicates (the originals), and the duplicates of this one. */
  duplicate_of?: string[];
  duplicated_by?: string[];
  /** Waits on at least one open item. */
  blocked?: boolean;
  /** The latest agent report while an agent is on it (POST /items/{id}/report). */
  agent?: AgentFlag | null;
  /** A structured question from an agent while the card waits on a person through it, else null. */
  ask?: ItemAsk | null;
  /** Where the card stands and whose move it is, set on agent reports/finishes, else null. */
  standing?: ItemStanding | null;
  /** True when an agent repeatedly ended a run with `answered` and left the open card stalled. */
  stalled?: boolean;
  /** Each agent's own conversation for this task (its session ref and a link to open it). */
  agent_threads?: AgentThread[];
  /** A Run now (or the due-time run stage) newer than the last take: asked, not picked up. */
  run_requested_at?: string | null;
  /** In the trash since (also sets archived_at); purge_at is when it goes for good. */
  trashed_at?: string | null;
  purge_at?: string | null;
  /** Server-computed for the caller: open card whose start/due is beyond lead_days. */
  later?: boolean;
  /** Parked waiting on an outside party until this date (YYYY-MM-DD or ISO). */
  parked_until?: string | null;
  parked_note?: string | null;
}

export type AgentState = 'working' | 'blocked' | 'review' | 'failed';

/** One question in an ask: a stable id, a line of text, its tap answers, and its per-question state. */
export interface AskQuestion {
  id?: string;
  question: string;
  options: string[];
  status?: 'open' | 'answered' | 'skipped';
  answer?: string | null;
}

/** The structured ask on the comment that carries an agent's ask: one to four questions.
 * `question` is the headline (the question, or "<n> questions: <first>"); `options` are the one
 * question's options, [] when there are several. */
export interface CommentAsk {
  question: string;
  options: string[];
  questions: AskQuestion[];
  /** A resolved ask: false when it was closed without an answer. Null while it is open. */
  answered?: boolean | null;
}

/** An item's open structured ask: the comment, its question, who asked and when. */
export interface ItemAsk extends CommentAsk {
  comment_id: string;
  by_id: string;
  at: string;
}

/** Where a card stands after an agent's report or finish, and whose move it is. */
export interface ItemStanding {
  line: string;
  by_id: string;
  at: string;
  move_id: string | null;
}

export interface AgentFlag {
  state: AgentState;
  /** Account id of the reporting agent. */
  by: string;
  at: string;
  note?: string | null;
  progress?: number | null;
  /** Where the agent is working (its chat, session or PR): the badge's Open link. */
  url?: string | null;
  /** On a review: the agent finished and the card is held open for a person's OK (closing it). */
  finished?: boolean | null;
  /** On blocked: connection was lost or Stop could not verify remote termination; confirm stopped. */
  reconciliation_required?: boolean;
  /** On failed: consecutive failed attempts since the last manual Run now. */
  attempts?: number | null;
  /** On failed: full machine error from the latest failed attempt. */
  last_error?: string | null;
  /** On failed: next scheduled retry time (UTC ISO), or null when paused / already queued. */
  next_retry_at?: string | null;
  /** On failed: whether automatic retries are currently paused. */
  retries_paused?: boolean;
}

/** An agent's own session for a task in its runtime: opaque to Slate. */
export interface AgentThread {
  account_id: string;
  ref: string;
  url?: string | null;
}

/** One row of GET /agents: an account's presence and current work. */
export interface AgentEntry {
  account: Assignee;
  /** How a task reaches it: a runner (push), its own app (pull) or a person (manual). */
  wake?: Wake;
  last_seen_at: string | null;
  last_seen_via: string | null;
  online: boolean;
  live_streams: number;
  /** How many tasks its runner runs at once, and how many it holds now; null when no runner said. */
  slots?: number | null;
  running?: number | null;
  working: {
    item_id: string;
    title: string;
    list_id: string;
    state: AgentState;
    note: string | null;
    progress: number | null;
    at: string;
  }[];
  open_assigned: number;
  events_24h: number;
  last_event_at: string | null;
  throttled: number;
}

export interface WaitingEntry {
  kind: 'question' | 'waiting';
  item_id: string;
  item_title: string;
  list_id: string;
  list_name: string;
  comment_id: string | null;
  text: string | null;
  since: string;
}

export interface WaitingPerson {
  person_id: string;
  person_handle: string;
  person_name: string;
  entries: WaitingEntry[];
}

export interface Comment {
  id: string;
  item_id: string;
  author_id: string | null;
  body_md: string;
  created_at: string;
  edited_at: string | null;
  reactions?: Reaction[];
  /** Handles @mentioned in the body. */
  mentions?: string[];
  /** A structured ask on this comment (its question and tap answers), else null. */
  ask?: CommentAsk | null;
  /** An Ask: the account it is addressed to; open while resolved_at is null. */
  assignee_id?: string | null;
  resolved_at?: string | null;
  resolved_by_id?: string | null;
  resolved_reason?: 'answered' | 'resolved' | null;
  /** When the Ask's agent read it while it was already working on the card (else null). */
  seen_at?: string | null;
  seen_by_id?: string | null;
  /** Lines in the run log kept with an agent's answer (`GET /comments/{id}/run`), else null. */
  run_steps?: number | null;
  /** person, agent or guest: who wrote it (the server's view, for agents' adapters). */
  author_handle?: string | null;
  author_kind?: 'person' | 'agent' | 'guest' | null;
  /** Who shared this workspace-agent answer with the project's guests (always null for guests). */
  shared_by_id?: string | null;
  shared_at?: string | null;
}

export interface Reaction {
  emoji: string;
  account_ids: string[];
}

export interface ChecklistEntry {
  id: string;
  checklist_id: string;
  title: string;
  done: boolean;
  done_at: string | null;
  assignee_id: string | null;
  position: number;
}

export interface Checklist {
  id: string;
  item_id: string;
  name: string;
  position: number;
  created_at: string;
  items: ChecklistEntry[];
}

export interface Attachment {
  id: string;
  item_id: string;
  filename: string;
  content_type: string;
  size: number;
  /** Null to a guest when a workspace agent uploaded it. */
  uploaded_by: string | null;
  comment_id?: string | null;
  created_at: string;
}

/** GET /items/{id}/activity: comments and history in one time-ordered list. */
export interface ActivityEntry {
  kind: 'comment' | 'event';
  at: string;
  comment: Comment | null;
  event: SlateEvent | null;
}

export interface SlateEvent {
  id: string;
  type: string;
  item_id: string | null;
  subject_id: string | null;
  actor_id: string;
  source: Source;
  field: string | null;
  before: unknown;
  after: unknown;
  session_ref: string | null;
  at: string;
}

export interface ItemDetail extends Item {
  body_md: string;
  subtasks: Item[];
  comments: Comment[];
  checklists?: Checklist[];
  attachments?: Attachment[];
  watchers?: Assignee[];
  events: SlateEvent[];
}

/** `GET /today?fields=id`: the board only counts these (the Agenda view runs over the store). */
export interface Today {
  now: string;
  day_ends_at: string;
  overdue: { id: string }[];
  today: { id: string }[];
  waiting: { id: string }[];
  asked?: { id: string }[];
}

export interface Occurrence {
  local: string;
  utc: string;
  due_at: string;
}

export type MissedPolicy = 'spawn_always' | 'roll_forward' | 'skip_if_open';

export interface Recurrence {
  id: string;
  list_id: string;
  title_template: string;
  rrule: string;
  timezone: string;
  paused_at: string | null;
  ended_at: string | null;
  next_occurrences: Occurrence[];
  // Full rule fields (GET /recurrences/{id}); optional so older fixtures still type-check.
  description?: string;
  body_template_md?: string | null;
  priority?: Priority | null;
  tags?: string[];
  assignee_ids?: string[];
  dtstart?: string;
  lead_days?: number;
  missed_policy?: MissedPolicy;
  /** The rule carries no time: each of its dates is a whole day, the same for everyone. */
  date_only?: boolean;
  next_run_at?: string | null;
  trigger?: RecurTrigger;
  skip_weekends?: boolean;
  reopen?: boolean;
  copy_checklists?: boolean;
}

export type RecurTrigger = 'schedule' | 'on_done';

/** GET /recurrences/preview: a rule tried without saving it. */
export interface RulePreview {
  rrule: string;
  description: string;
  timezone: string;
  dtstart: string;
  /** The lead a new rule gets unless its maker names one: 7, or 0 when it repeats more often. */
  default_lead_days: number;
  occurrences: Occurrence[];
}

export interface Tag {
  id: string;
  name: string;
  color: string | null;
  item_count?: number | null;
}

/** Board looks that follow the account to every device (PATCH /me/prefs). */
export interface Prefs {
  theme?: 'auto' | 'light' | 'dark';
  /** Classic, or Quiet glass. Absent is Classic. */
  style?: 'classic' | 'glass';
  /** Clock format: follow the browser's language (auto/absent), 12-hour, or 24-hour. */
  time_format?: 'auto' | '12h' | '24h';
  /** Day/month order for quick-add slash dates and file-name dates. */
  date_order?: 'auto' | 'mdy' | 'dmy';
  /** Per view key: column key -> folded (true) or open (false), where the viewer flipped it. */
  collapsed?: Record<string, Record<string, boolean>>;
  /** Task ids most recently opened from the command palette, newest first. */
  recent_tasks?: string[];
  /** Daily digest on (default: on for people, off for agents) and its hour, workspace time. */
  digest?: boolean;
  digest_hour?: number;
  /** Inbox reasons pushed to phone and desktop (default lib/push DEFAULT_PUSH_REASONS). */
  push_reasons?: string[];
  /** Quiet notification hours in workspace time. */
  quiet_hours?: { from: string; to: string } | null;
  /** Minutes before an unanswered question escalates to the phone (0 turns it off). */
  escalate_after_minutes?: number;
  /** Where email notifications go, and which inbox reasons are emailed when still unseen
   * after five minutes (default lib/push DEFAULT_EMAIL_REASONS). */
  email_to?: string;
  /** The address its owner confirmed with a mailed code (or the proven sign-in address). Mail
   * goes to `email_to` only while the two are the same. Set by the server alone. */
  email_to_confirmed?: string;
  email_reasons?: string[];
  /** Start watching a task when I create it, am assigned it, or comment on it (default: on for
   * people, off for agents; service/watchers.py). */
  auto_watch?: { created?: boolean; assigned?: boolean; commented?: boolean };
  /** Minutes after which chat still unread is pushed once more (default 10; 0 = never). */
  /** Doc pages unfolded in the Docs tree (their subpages show). */
  docs_expanded?: string[];
  /** Per scope key (`everything`, `list:<id>`...): the view tab last open there. */
  last_view?: Record<string, string>;
  /** Per view key: unsaved toolbar changes, as the settings that differ from the saved view. */
  view_drafts?: Record<string, Record<string, unknown>>;
  /** Hide open cards due more than this many days away (default 14; 0 turns off). */
  lead_days?: number;
  /** Weekly sweep day for old overdue cards (0 = Monday .. 6 = Sunday; default 4, Friday). */
  sweep_weekday?: number;
  also_show?: Record<string, { sections: string[]; everyone?: boolean; hide_own?: boolean }>;
  /** Chat channel keys whose non-mention notifications are muted for this account. */
  muted_channels?: string[];
  /** Whether the compact Project home details panel is folded for this account. */
  project_home_folded?: boolean;
}

export interface Me {
  /** Workspace or account IANA zone; when missing the board falls back to UTC. */
  timezone?: string;
  /** The workspace's own zone, whatever this account's: dates with no time are days in it. */
  workspace_timezone?: string;
  /** Workspace default HH:MM clock time for date-only due dates (default "17:00"). */
  default_due_time?: string;
  /** Workspace default HH:MM clock time for date-only agent starts (default "06:00"). */
  agent_start_time?: string;
  account: Account;
  scopes: string[];
  token_id: string;
  prefs: Prefs;
  access?: MyAccess;
  /** URL schemes the server accepts for an agent's Open link (SLATE_LINK_SCHEMES); the board
   * opens no other. Absent on an older server: http(s) only. */
  link_schemes?: string[];
  /** AI add is set up on the server (POST /items/ai). */
  ai_add?: boolean;
  /** Workspace default filing list when this caller can file in it, else null. */
  inbox_list_id?: string | null;
  /** Email notifications are set up on the server (SLATE_SMTP_HOST). */
  email?: boolean;
  /** When this browser session (an accepted invitation or human sign-in) ends; null for a bearer token. */
  session_expires_at?: string | null;
  /** True when this browser session was exchanged from an API token (still needs password step-up for host updates). */
  session_exchanged?: boolean;
  /** Whether workspace members may register and connect their own personal BYO agents. */
  allow_member_byo?: boolean;
  /** Account id of Slate's built-in system account (`slate`), so system reminders read as Slate. */
  system_account_id?: string | null;
  account_email?: string | null;
  has_password?: boolean;
}

export interface AuthMethods {
  bootstrapped: boolean;
  password: boolean;
  magic_link: boolean;
  oidc: boolean;
  oidc_provider_name: string | null;
  setup_secret_required: boolean;
}

export interface DeviceSession {
  id: string;
  label: string | null;
  user_agent: string | null;
  created_at: string;
  last_used_at: string | null;
  expires_at: string | null;
  current: boolean;
}

export interface CalendarFeedStatus {
  active: boolean;
  id: string | null;
  created_at: string | null;
  last_used_at: string | null;
}

export interface CalendarFeedCreated {
  id: string;
  token: string;
  url: string;
  created_at: string;
}

export interface Template {
  id: string;
  name: string;
  kind: 'task' | 'list';
  description: string | null;
  payload: Record<string, unknown>;
  owner_id: string | null;
  shared: boolean;
  created_at: string;
  updated_at: string;
}

export interface CsvRowError {
  row: number;
  field: string;
  message: string;
}

export interface CsvPreview {
  list_id: string;
  total_rows: number;
  valid_rows: number;
  errors: CsvRowError[];
  sample: Record<string, unknown>[];
}

export interface CsvImportResult {
  list_id: string;
  total_rows: number;
  created: number;
  skipped: number;
  item_ids: string[];
  errors: CsvRowError[];
}

export interface SavedView {
  id: string;
  name: string;
  scope_kind: 'everything' | 'section' | 'list';
  scope_id: string | null;
  /** A ViewConfig (lib/views.ts); stored as JSON and validated by the server. */
  config: Record<string, unknown>;
  position: number;
  owner_id: string | null;
  shared: boolean;
  can_edit?: boolean;
  created_at: string;
  updated_at: string;
  archived_at: string | null;
}

export type FavoriteKind = 'list' | 'section' | 'view' | 'item' | 'doc';

/** One of your pinned lists, sections, views or items: a chip on the favorites bar. */
export interface Favorite {
  id: string;
  kind: FavoriteKind;
  target_id: string;
  position: number;
  created_at: string;
  /** The target's name when the server answered; the board prefers its own live copy. */
  name: string | null;
  scope_kind: 'everything' | 'section' | 'list' | 'doc' | null;
  scope_id: string | null;
  /** False when the target is archived or gone: the chip hides until it is restored. */
  available: boolean;
}

/** A link from one item's side (POST /items/{id}/links). */
export type LinkKind = 'blocks' | 'blocked_by' | 'relates' | 'duplicate_of' | 'duplicated_by';
