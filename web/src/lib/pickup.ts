// Presentation evidence, not a runner queue: Slate exposes reports, presence and how full a runner
// says it is, not receipt, queue position or an ETA. A passed due gate alone never means a request
// was sent.
import type { AgentEntry, AgentFlag, Item } from './types';
import { agentStartTime, parseHHMM, scheduleTimezone, whenDay, workspaceInstant } from './timezone';
import { isClosed } from './views';

export const PICKUP_WAIT_MS = 2 * 60_000;
/** How long a `working` report counts as fresh; the agent badge dims one older than this. */
export const WORK_FRESH_MS = 6 * 60 * 60_000;
export type WorkingItems = Record<string, string[]>;

/** A `working` report nobody has refreshed for so long that the run is probably abandoned. */
export function isStale(flag: AgentFlag, now: Date): boolean {
  return flag.state === 'working' && now.getTime() - Date.parse(flag.at) > WORK_FRESH_MS;
}

/** Is the agent really working on this card now? The one rule for whether its card and pill move. */
export function isWorking(flag: AgentFlag | null | undefined, item: Item | null, now: Date): boolean {
  if (flag?.state !== 'working' || isStale(flag, now)) return false;
  return !item || !(item.stalled || item.archived_at || isClosed(item));
}

/** Build once per board update, not one full-board scan per waiting card. */
export function workingItems(items: Item[], now: Date): WorkingItems {
  const out: WorkingItems = {};
  for (const i of items) {
    if (i.agent && isWorking(i.agent, i, now)) (out[i.agent.by] ??= []).push(i.id);
  }
  return out;
}

/** When an item's due gate opens (ms): workspace agent start time for date-only due dates, else due_at. */
export function dueRunAt(item: Pick<Item, 'due_at' | 'due_date_only'>): number | undefined {
  if (!item.due_at) return;
  const due = new Date(item.due_at);
  if (!Number.isFinite(due.getTime())) return;
  if (!item.due_date_only) return due.getTime();
  return workspaceInstant(whenDay(item.due_at, true), ...parseHHMM(agentStartTime()), scheduleTimezone()).getTime();
}

/** Latest timestamp of an agent report on the card (live badge or standing line from an idle finish). */
function reportedAt(item: Item): number | undefined {
  const times = [item.agent?.at, item.standing?.at]
    .map((v) => (v ? Date.parse(v) : NaN))
    .filter((t) => Number.isFinite(t));
  return times.length ? Math.max(...times) : undefined;
}

/** Explicit requests, or a due task with no report yet (also works on a fresh page). */
export function pickupSince(item: Item, requested: number | undefined, now: Date): number | undefined {
  if (isClosed(item) || item.archived_at || item.agent?.state === 'working') return;
  const reported = reportedAt(item);
  if (requested != null && Number.isFinite(requested) && (reported == null || requested > reported)) return requested;
  if (item.agent || item.stalled || item.blocked || item.waiting_on_account_id || item.parked_until || !item.due_at) return;
  if (item.start_at && Date.parse(item.start_at) > now.getTime()) return;
  const at = dueRunAt(item);
  if (at != null && at <= now.getTime()) {
    const created = Date.parse(item.created_at);
    const since = Math.max(at, Number.isFinite(created) ? created : at);
    if (reported != null && reported >= since) return;
    return since;
  }
}

/** What a waiting card, Ask or mention says when the agent's connected runner already runs as many
 * tasks as it can: it is in line, not lost. Null when the agent has room or its runner never said. */
export function fullText(a: AgentEntry | undefined): string | null {
  if (!a?.live_streams || !a.slots || (a.running ?? 0) < a.slots) return null;
  return `is at its limit of ${a.slots} task${a.slots === 1 ? '' : 's'} at once. This is waiting its turn`;
}

export interface PickupStatus {
  state: 'waiting' | 'requested' | 'full' | 'no-runner' | 'unclaimed';
  text: string;
  warning: boolean;
  title: string;
}

/** What a card says when none of its agents has a live connection. */
export const noRunnerText = (names: string[]) => `No live connection seen for ${names.join(' and ')}. Check agent status.`;

export function pickupStatus(
  item: Item, since: number, ids: string[], work: WorkingItems,
  roster: AgentEntry[], rosterAt: number | null, now: Date,
): PickupStatus {
  const entries = roster.filter((a) => ids.includes(a.account.id));
  const recentRoster = rosterAt != null && now.getTime() - rosterAt <= PICKUP_WAIT_MS;
  // `work` (the agent's other working cards) is no reason to wait: agents run several cards at
  // once, and a working badge may come from another session of the agent, not its runner. Only a
  // runner that says it is full is one.
  void work;
  const full = entries.length === ids.length ? entries.map(fullText) : [];
  if (full.length && full.every(Boolean)) return {
    state: 'full', warning: false,
    text: `${entries[0].account.display_name} ${full[0]}.`,
    title: 'It starts when one of the tasks the agent is on now ends. Open Agents to see them.',
  };
  // Only call a connection absent when every relevant agent was included in a fresh snapshot.
  const disconnected = recentRoster && entries.length === ids.length && ids.length > 0 && entries.every((a) => a.live_streams === 0);
  if (disconnected) return {
    state: 'no-runner', warning: true,
    text: noRunnerText(entries.map((a) => a.account.display_name)),
    title: 'No live stream in the latest roster check. Open Agents to check its connection; this is not proof the agent is offline.',
  };
  const late = now.getTime() - since > PICKUP_WAIT_MS;
  return {
    state: late ? 'unclaimed' : 'requested', warning: late,
    text: late ? 'Not picked up yet. Check agent status.' : 'Waiting for pickup…',
    title: 'No working report for this card. Open Agents to check the connection and current work; a live stream alone does not confirm receipt.',
  };
}
