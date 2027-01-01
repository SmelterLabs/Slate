// Roles, sharing levels and the audit log, as the board shows them. Pure helpers: the server
// (service/access.py) decides what anyone can do; these only decide what the board offers.

import { workspaceDate, workspaceFormatter, workspaceInstant } from './timezone';
import { addDays } from './when';
import type { Account, AuditActor, AuditEntry, Level, Me, MyAccess, Role, SectionLevel, SlateEvent } from './types';

export const ROLES: Role[] = ['owner', 'admin', 'member', 'guest'];
export const LEVELS: Level[] = ['view', 'comment', 'edit'];
export const SECTION_LEVELS: SectionLevel[] = ['view', 'comment', 'edit', 'partner'];

export const ROLE_LABEL: Record<Role, string> = {
  owner: 'Owner',
  admin: 'Admin',
  member: 'Member',
  guest: 'Guest',
};

export const ROLE_HINT: Record<Role, string> = {
  owner: 'Everything, including who is an admin. There is one owner.',
  admin: 'Everything: members, sharing, private lists.',
  member: 'Every section and list that is not private.',
  guest: 'Only the sections and lists shared with them.',
};

export const LEVEL_LABEL: Record<SectionLevel, string> = {
  view: 'Can view',
  comment: 'Can comment',
  edit: 'Can edit',
  partner: 'Partner',
};

const RANK: Record<SectionLevel, number> = { view: 1, comment: 2, edit: 3, partner: 4 };

export function atLeast(have: SectionLevel | null | undefined, need: SectionLevel): boolean {
  return !!have && RANK[have] >= RANK[need];
}

/** This token's level on a list, or null when it cannot see it. No access info = everything. */
export function listLevel(access: MyAccess | undefined, listId: string | null | undefined): Level | null {
  if (!listId) return null;
  if (!access || access.all) return access?.level ?? 'edit';
  return access.lists[listId] ?? null;
}

export function sectionLevel(access: MyAccess | undefined, sectionId: string): SectionLevel | null {
  if (!access || access.all) return access?.level ?? 'edit';
  return access.sections[sectionId] ?? null;
}

/** Whether this caller holds Partner authority on `sectionId`. */
export function isPartnerOn(access: MyAccess | undefined, sectionId: string | null | undefined): boolean {
  return !!sectionId && sectionLevel(access, sectionId) === 'partner';
}

/** Owner/admin with an unlimited admin token, or a Partner on `sectionId`. */
export function canManageSection(me: Me | null, sectionId: string | null | undefined): boolean {
  if (!me?.access || me.access.manage) return true;
  return isPartnerOn(me.access, sectionId);
}

/** Can this token create sections (members and up, unlimited tokens)? */
export function canCreateSections(me: Me | null): boolean {
  if ((me?.account.role ?? 'member') === 'guest') return false;
  return !me?.access?.limited && atLeast(me?.access?.level ?? 'edit', 'edit');
}

/** Whether this token carries at least `write` scope (mirrors src/slate/api/auth.py WriteAuth). */
export function hasWriteScope(me: Me | null): boolean {
  if (!me) return false;
  return (me.scopes ?? []).some((s) => s === 'write' || s === 'admin');
}

/** Sign-in token scopes for an invited person of `role` (mirrors src/slate/service/access.py grants_admin). */
export function inviteTokenScopes(role: Role): ('write' | 'admin')[] {
  return role === 'admin' || role === 'owner' ? ['write', 'admin'] : ['write'];
}

/** Whether an account is a workspace agent rather than a project guest agent or the system account
 * (mirrors src/slate/service/guests.py workspace_agent). */
export function isWorkspaceAgent(account: Pick<Account, 'kind' | 'role' | 'handle'> | null | undefined): boolean {
  return !!account && account.kind === 'agent' && account.role !== 'guest' && account.handle !== 'slate';
}

/** Can this viewer stop the active agent run on `listId`? Mirrors WriteAuth, edit list level, and
 * guest workspace-agent isolation (src/slate/service/work.py request_stop). Fails closed when `me` is null. */
export function canStopRun(
  me: Me | null,
  listId: string | null | undefined,
  agent?: Pick<Account, 'kind' | 'role' | 'handle'> | null,
): boolean {
  if (!me || !hasWriteScope(me)) return false;
  if (!atLeast(me.access?.level ?? 'edit', 'edit') || !atLeast(listLevel(me.access, listId), 'edit')) return false;
  if (me.account.role === 'guest') {
    return !!agent && !isWorkspaceAgent(agent);
  }
  return true;
}

/** Whether this viewer may give an account work (mirrors src/slate/service/guests.py may_reach): a
 * guest never a workspace agent, and nobody but its owner a member's personal agent. */
export function mayDirect(me: Me | null, account: Pick<Account, 'kind' | 'role' | 'handle' | 'owner_account_id'> | null | undefined): boolean {
  if (me?.account.role === 'guest' && isWorkspaceAgent(account)) return false;
  return !account?.owner_account_id || account.owner_account_id === me?.account.id;
}

/** Can this viewer approve or deny a pending command of `agent` on `listId`? Mirrors WriteAuth, edit list
 * level, person account kind, non-guest role and a personal agent's owner (src/slate/service/work.py
 * decide_approval). Fails closed when `me` is null. */
export function canDecideApproval(me: Me | null, listId: string | null | undefined, agent?: Account | null): boolean {
  if (!me || !hasWriteScope(me) || !mayDirect(me, agent)) return false;
  if (me.account.kind !== 'person' || me.account.role === 'guest') return false;
  return atLeast(me.access?.level ?? 'edit', 'edit') && atLeast(listLevel(me.access, listId), 'edit');
}

/** A live event that may change what this board can see: reload /me and the board. */
export function affectsMyAccess(ev: SlateEvent, me: Me | null): boolean {
  if (!me) return false;
  const mine = me.account.id;
  if (ev.type.startsWith('share.')) {
    const row = (ev.after ?? ev.before) as { account_id?: string } | null;
    return row?.account_id === mine;
  }
  if (ev.type === 'account.role_changed') return ev.subject_id === mine;
  if (ev.field === 'private' && (ev.type === 'section.updated' || ev.type === 'list.updated')) {
    return !me.access?.all;
  }
  return !!me.access && !me.access.all && (ev.type === 'list.created' || ev.type === 'section.created');
}

export interface AuditFilters {
  actor: string;
  kind: '' | 'person' | 'agent';
  source: '' | 'ui' | 'api' | 'mcp' | 'system';
  type: string;
  section: string;
  list: string;
  since: string; // YYYY-MM-DD (local)
  until: string; // YYYY-MM-DD (local, inclusive)
  q: string;
}

export const NO_FILTERS: AuditFilters = {
  actor: '',
  kind: '',
  source: '',
  type: '',
  section: '',
  list: '',
  since: '',
  until: '',
  q: '',
};

/** Midnight at the start of a day on the board's clock, as a UTC ISO instant. */
function dayStart(day: string): string {
  return workspaceInstant(day, 0).toISOString();
}

/** Query string for GET /audit and /audit.csv. */
export function auditQuery(f: AuditFilters, extra: Record<string, string> = {}): string {
  const q = new URLSearchParams();
  if (f.actor) q.set('actor', f.actor);
  if (f.kind) q.set('actor_kind', f.kind);
  if (f.source) q.set('source', f.source);
  if (f.type) q.set('type', f.type);
  if (f.list) q.set('list_id', f.list);
  else if (f.section) q.set('section_id', f.section);
  if (f.since) q.set('since', dayStart(f.since));
  if (f.until) q.set('until', dayStart(addDays(f.until, 1)));
  if (f.q.trim()) q.set('q', f.q.trim());
  for (const [k, v] of Object.entries(extra)) q.set(k, v);
  const s = q.toString();
  return s ? `?${s}` : '';
}

export function activeFilters(f: AuditFilters): number {
  return (Object.keys(f) as (keyof AuditFilters)[]).filter((k) => f[k] !== '').length;
}

/** Entries grouped by workspace day, newest first (entries arrive newest first). */
export function byDay(entries: AuditEntry[], now = new Date()): { day: string; label: string; entries: AuditEntry[] }[] {
  const out: { day: string; label: string; entries: AuditEntry[] }[] = [];
  const key = (d: Date) => workspaceDate(d);
  const today = key(now);
  const yesterday = key(new Date(now.getTime() - 86_400_000));
  const fmt = workspaceFormatter(undefined, { weekday: 'long', month: 'short', day: 'numeric' });
  for (const e of entries) {
    const d = new Date(e.at);
    const k = key(d);
    let group = out[out.length - 1];
    if (!group || group.day !== k) {
      const label = k === today ? 'Today' : k === yesterday ? 'Yesterday' : fmt.format(d);
      group = { day: k, label, entries: [] };
      out.push(group);
    }
    group.entries.push(e);
  }
  return out;
}

export interface AuditRunGroup {
  kind: 'run';
  runKey: string;
  runLabel: string;
  actor: AuditActor;
  source: string;
  newestAt: string;
  oldestAt: string;
  entries: AuditEntry[];
  reversibleCount: number;
  externalIrreversibleCount: number;
}

export type AuditUnit = { kind: 'entry'; entry: AuditEntry } | AuditRunGroup;

/** Within one day's entries (newest first), coalesce entries sharing a `run_key` into a run group
 * anchored at the run's newest entry on that day. */
export function groupByRun(entries: AuditEntry[]): AuditUnit[] {
  const units: AuditUnit[] = [];
  const byRun = new Map<string, AuditRunGroup>();
  for (const e of entries) {
    const rk = e.run_key ?? null;
    if (!rk) {
      units.push({ kind: 'entry', entry: e });
      continue;
    }
    let grp = byRun.get(rk);
    if (!grp) {
      grp = {
        kind: 'run',
        runKey: rk,
        runLabel: e.run_label || e.session_ref || rk,
        actor: e.actor,
        source: e.source,
        newestAt: e.at,
        oldestAt: e.at,
        entries: [],
        reversibleCount: 0,
        externalIrreversibleCount: 0,
      };
      byRun.set(rk, grp);
      units.push(grp);
    }
    grp.entries.push(e);
    if (e.at < grp.oldestAt) grp.oldestAt = e.at;
    if (e.at > grp.newestAt) grp.newestAt = e.at;
    if (e.reversibility === 'reversible') grp.reversibleCount += 1;
    if (e.reversibility === 'external_irreversible' || (e.external_effects?.length ?? 0) > 0) {
      grp.externalIrreversibleCount += 1;
    }
  }
  return units;
}

/** The kind of change, for the colored dot in the log: create, delete, access, or change. */
export function auditTone(type: string): 'create' | 'remove' | 'access' | 'change' {
  if (type.startsWith('share.') || type === 'account.role_changed' || type.startsWith('token.')) return 'access';
  if (/\.(created|posted|logged|granted|started)$/.test(type)) return 'create';
  if (/\.(deleted|archived|trashed|purged|revoked|disabled)$/.test(type)) return 'remove';
  return 'change';
}

/** A short before -> after line for a field change; null when there is nothing to show. */
export function changeLine(e: AuditEntry): string | null {
  if (!e.field) return null;
  // A person's settings: which ones, not the stored text.
  if (e.type === 'account.prefs_changed') {
    const before = (e.before ?? {}) as Record<string, unknown>;
    const after = (e.after ?? {}) as Record<string, unknown>;
    const keys = [...new Set([...Object.keys(before), ...Object.keys(after)])];
    return keys.filter((k) => JSON.stringify(before[k]) !== JSON.stringify(after[k])).map((k) => k.replace(/_/g, ' ')).join(', ') || null;
  }
  const show = (v: unknown): string => {
    if (v === null || v === undefined || v === '') return '—';
    if (typeof v === 'string') return v.length > 60 ? `${v.slice(0, 57)}…` : v;
    if (typeof v === 'boolean') return v ? 'yes' : 'no';
    if (typeof v === 'number') return String(v);
    const s = JSON.stringify(v);
    return s.length > 60 ? `${s.slice(0, 57)}…` : s;
  };
  // Ids and whole records are in Details; on the line they say nothing.
  if (/_id$/.test(e.field) || [e.before, e.after].some((v) => v && typeof v === 'object' && !Array.isArray(v))) return null;
  return `${show(e.before)} → ${show(e.after)}`;
}

/** "Everything", or "2 sections, 3 lists" for an account's reach. */
export function reachLabel(access: { all: boolean; sections: Record<string, unknown>; lists: Record<string, unknown> }): string {
  if (access.all) return 'Everything';
  const s = Object.keys(access.sections).length;
  const l = Object.keys(access.lists).length;
  if (!s && !l) return 'Nothing shared yet';
  const parts = [];
  if (s) parts.push(`${s} section${s === 1 ? '' : 's'}`);
  if (l) parts.push(`${l} list${l === 1 ? '' : 's'}`);
  return parts.join(', ');
}

/** The workspace's agent deny-list (`GET /settings/agents`, service/agent_rules.py). */
export interface AgentRules {
  denied: string[];
  default: boolean;
  actions: { key: string; label: string }[];
}

/** `denied` with `key` turned on or off, kept in the vocabulary's order (what PUT expects). */
export function toggleDenied(rules: AgentRules, key: string, deny: boolean): string[] {
  const next = new Set(rules.denied);
  if (deny) next.add(key);
  else next.delete(key);
  return rules.actions.map((a) => a.key).filter((k) => next.has(k));
}

/** Whether a live event changed the agent rules (the Members page reloads them). */
export function changesAgentRules(ev: Pick<SlateEvent, 'type' | 'field'>): boolean {
  return ev.type === 'settings.changed' && ev.field === 'agents.denied';
}
