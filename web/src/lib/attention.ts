// "Needs you": the open cards that cannot move until the viewer acts. Pure; the store feeds it
// plain items. Deliberately narrow so the count stays worth trusting:
//   waiting  - someone (usually an agent reporting blocked) is waiting on me
//   asked    - an open Ask (assigned comment) is addressed to me
//   blocked  - an agent on my card reported blocked without naming anyone (not once answered)
//   review   - an agent on my card reported "Ready for review"
//   finished - an agent finished my card and the workspace holds it open for my OK
// A card whose agent run failed counts only when it waits on me or holds an Ask for me.
// Not counted: agents still working, dependency blocks (they clear themselves), overdue dates
// (the Overdue column and Today count already say so), and anything waiting on someone else.

import { isOpen, isParked } from './format';
import { atLeast, sectionLevel } from './permissions';
import type { Account, Item, List, LiveApproval, MyAccess, Section } from './types';
import { AGENT_BLOCKED, FINISHED, NEEDS_APPROVAL, READY_FOR_REVIEW, STALLED, waitingOn } from './words';

export type Need = 'approval' | 'waiting' | 'asked' | 'blocked' | 'review' | 'finished' | 'stalled';

export interface NeedOptions {
  approvals?: Record<string, LiveApproval | null>;
  canApprove?: boolean;
}

/** Most urgent first: this is also the sort order. The words are lib/words.ts's; `waiting`
 * names the viewer ("Waiting on Alex") through `needLabel`. */
export const NEEDS: { key: Need; label: string; short: string }[] = [
  { key: 'approval', label: NEEDS_APPROVAL, short: 'Approval' },
  { key: 'waiting', label: 'Waiting on you', short: 'Waiting' },
  { key: 'blocked', label: AGENT_BLOCKED, short: 'Blocked' },
  { key: 'asked', label: 'Asked of you', short: 'Asked' },
  { key: 'review', label: READY_FOR_REVIEW, short: 'Review' },
  { key: 'finished', label: FINISHED, short: 'Finished' },
  { key: 'stalled', label: STALLED, short: 'Stalled' },
];

/** The group's words for the viewer: "Waiting on Alex", "Agent blocked", ... */
export function needLabel(need: Need, myName: string | null | undefined): string {
  return need === 'waiting' ? waitingOn(myName) : NEEDS.find((n) => n.key === need)!.label;
}

export interface Attention {
  item: Item;
  need: Need;
}

const RANK: Record<Need, number> = {
  approval: 0,
  waiting: 1,
  blocked: 2,
  asked: 3,
  review: 4,
  finished: 5,
  stalled: 6,
};

/** The item's active undecided command approval prompt, merging live stream updates over the
 * server-hydrated item view. Returns null unless an agent is currently working on the item. */
export function pendingApproval(
  item: Pick<Item, 'id' | 'agent'>,
  approvals?: Record<string, LiveApproval | null>,
): LiveApproval | null {
  if (item.agent?.state !== 'working') return null;
  const ap = approvals && item.id in approvals ? approvals[item.id] : (item.agent.approval ?? null);
  return ap && !ap.decided ? ap : null;
}

/** Why this item needs `me`, or null. */
export function needOf(
  item: Item,
  me: string,
  accounts: Record<string, Account>,
  opts?: NeedOptions,
): Need | null {
  if (item.archived_at || item.trashed_at || !isOpen(item)) return null;
  // Set aside on purpose (parked, or not yet started): the server's Today leaves these out too.
  if (item.later || isParked(item)) return null;
  const canApprove = opts?.canApprove ?? accounts[me]?.role !== 'guest';
  if (canApprove && pendingApproval(item, opts?.approvals)) return 'approval';
  if (item.waiting_on_account_id === me) return 'waiting';
  // A run that failed is Slate's to retry, not the viewer's to chase; what was asked of the
  // viewer in so many words (a wait above, an Ask here) still stands, as on the server's Today.
  if (item.agent?.state === 'failed') return item.open_asks?.includes(me) ? 'asked' : null;
  // On my card: I filed it, I'm on it, or an agent filed it for nobody in particular.
  const mine =
    item.created_by === me ||
    item.assignees.some((a) => a.id === me) ||
    (item.created_by ? accounts[item.created_by]?.kind : undefined) !== 'person';
  const flag = item.agent;
  // Its reply is in (an open Ask for the agent): "Answered" until it picks it up, nothing to do.
  const answered = !!flag && !!item.open_asks?.includes(flag.by);
  if (flag?.state === 'blocked' && !item.waiting_on_account_id && !answered && mine) return 'blocked';
  if (item.open_asks?.includes(me)) return 'asked';
  if (flag?.state === 'review') {
    const reviewer = item.standing?.move_id;
    if (reviewer ? reviewer === me : mine) return flag.finished ? 'finished' : 'review';
  }
  if (item.stalled && (item.created_by === me || item.assignees.some((a) => a.id === me && a.kind === 'person'))) return 'stalled';
  return null;
}

/** Everything that needs `me`, most urgent first, then oldest flag first. Cards in a
 * reference list (`referenceLists`) are material, not work: they never need anyone. */
export function attention(
  items: Item[],
  me: string,
  accounts: Record<string, Account>,
  referenceLists: ReadonlySet<string> = new Set(),
  opts?: NeedOptions,
): Attention[] {
  if (!me) return [];
  const out: Attention[] = [];
  for (const item of items) {
    if (referenceLists.has(item.list_id)) continue;
    const need = needOf(item, me, accounts, opts);
    if (need) out.push({ item, need });
  }
  const at = (a: Attention) =>
    (a.need === 'approval' ? pendingApproval(a.item, opts?.approvals)?.at : undefined) ??
    a.item.ask?.at ??
    a.item.agent?.at ??
    a.item.updated_at;
  return out.sort((a, b) => RANK[a.need] - RANK[b.need] || at(a).localeCompare(at(b)));
}

export function countBy(list: Attention[]): Record<Need, number> {
  const n: Record<Need, number> = {
    approval: 0,
    waiting: 0,
    blocked: 0,
    asked: 0,
    review: 0,
    finished: 0,
    stalled: 0,
  };
  for (const a of list) n[a.need]++;
  return n;
}


/** Per list: how many cards need the viewer and the most urgent reason (the sidebar marker). */
export function byList(list: Attention[]): Map<string, { n: number; top: Need }> {
  const out = new Map<string, { n: number; top: Need }>();
  for (const a of list) {
    const cur = out.get(a.item.list_id);
    if (cur) cur.n++;
    else out.set(a.item.list_id, { n: 1, top: a.need }); // `list` is most urgent first
  }
  return out;
}

export interface ProjectNeed {
  section: Section;
}

/** Project sections with no computed next step that the viewer may manage. */
export function projectAttention(sections: Section[], access: MyAccess | undefined): ProjectNeed[] {
  return sections
    .filter((s) => !s.archived_at && s.project && !s.next_step && atLeast(sectionLevel(access, s.id), 'edit'))
    .map((section) => ({ section }));
}
