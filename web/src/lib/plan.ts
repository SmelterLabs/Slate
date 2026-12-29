// The agent plan (GET /agents/plan): what each agent is about to run, for the Agents page's
// "Next up" block. Pure helpers here; the page fetches and listens.

import { workspaceDay } from './quickadd';
import { workspaceFormatter } from './timezone';

export type PlanReason = 'due' | 'run_requested' | 'ask';

export interface PlanNext {
  item_id: string;
  title: string;
  list: string | null;
  due_at: string | null;
  reason: PlanReason;
  /** When it becomes takeable; null = now. */
  at: string | null;
}

export interface PlanLease {
  item_id: string;
  title: string | null;
  claimed_at: string;
  until: string;
  /** working: a run holds it. expired: the run timed out and the task waits for a Clear. */
  state: LeaseState;
  age_seconds: number;
}

export type LeaseState = 'working' | 'expired';

export interface AgentPlan {
  id: string;
  handle: string;
  display_name: string;
  next: PlanNext[];
  leases: PlanLease[];
}

export interface PlanOut {
  horizon_hours: number;
  agents: AgentPlan[];
}

const timeFmt = workspaceFormatter(undefined, { hour: 'numeric', minute: '2-digit' });
const dayFmt = workspaceFormatter(undefined, { weekday: 'short' });

/** "now", "6:00 AM" (today), "Tue 6:00 AM" (another day); a past time reads "now". */
export function planWhen(at: string | null, now: Date = new Date()): string {
  if (!at) return 'now';
  const d = new Date(at);
  if (!Number.isFinite(d.getTime()) || d.getTime() <= now.getTime()) return 'now';
  const time = timeFmt.format(d);
  return workspaceDay(d) === workspaceDay(now) ? time : `${dayFmt.format(d)} ${time}`;
}

export const REASON_LABEL: Record<PlanReason, string> = {
  due: 'due',
  run_requested: 'Run now',
  ask: 'asked',
};

/** Events after which the plan is re-read (anything that moves a task's gate or an Ask). */
export function movesPlan(type: string): boolean {
  return type === 'items.changed' || type.startsWith('item.') || type.startsWith('comment.') || type.startsWith('account.');
}

/** The two words of a held task's line: a live run is "holding … held 4 min"; one whose lease
 * ran out is "timed out … clear its badge to free it", so a dead run never reads as work. */
export function leaseLine(l: Pick<PlanLease, 'state' | 'age_seconds'>): { when: string; why: string } {
  return l.state === 'expired'
    ? { when: 'timed out', why: 'clear its badge to free it' }
    : { when: 'holding', why: heldFor(l.age_seconds) };
}

/** "held 4 min" / "held 2 h 05 min": how long an agent has had a lease. */
export function heldFor(seconds: number): string {
  const m = Math.floor(Math.max(0, seconds) / 60);
  if (m < 1) return 'held under a minute';
  if (m < 60) return `held ${m} min`;
  const h = Math.floor(m / 60);
  const rest = m % 60;
  return rest ? `held ${h} h ${String(rest).padStart(2, '0')} min` : `held ${h} h`;
}
