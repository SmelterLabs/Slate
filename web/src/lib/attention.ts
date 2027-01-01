// "Needs you": the open cards that cannot move until the viewer acts. Pure; the store feeds it
// plain items. Deliberately narrow so the count stays worth trusting:
//   waiting  - someone (usually an agent reporting blocked) is waiting on me
//   asked    - an open Ask (assigned comment) is addressed to me
//   blocked  - an agent on my card reported blocked without naming anyone (not once answered)
//   review   - an agent on my card reported "Ready for review" (not once sent back)
//   finished - an agent finished my card and the workspace holds it open for my OK
// A card whose agent run failed counts only when it waits on me or holds an Ask for me.
// Not counted: agents still working, dependency blocks (they clear themselves), overdue dates
// (the Overdue column and Today count already say so), and anything waiting on someone else.

import { replied } from './conversation';
import { isOpen, isParked } from './format';
import { atLeast, sectionLevel } from './permissions';
import type { Account, Item, List, MyAccess, Section } from './types';
import { AGENT_BLOCKED, FINISHED, READY_FOR_REVIEW, STALLED, waitingOn } from './words';

export type Need = 'waiting' | 'asked' | 'blocked' | 'review' | 'finished' | 'stalled';

/** Most urgent first: this is also the sort order. The words are lib/words.ts's; `waiting`
 * names the viewer ("Waiting on Alex") through `needLabel`. */
export const NEEDS: { key: Need; label: string; short: string }[] = [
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

const RANK: Record<Need, number> = { waiting: 0, blocked: 1, asked: 2, review: 3, finished: 4, stalled: 5 };

/** Why this item needs `me`, or null. While `naming` (accounts are still being loaded) a filer
 * `accounts` does not hold may be a person, so their card is not called the viewer's yet. */
export function needOf(item: Item, me: string, accounts: Record<string, Account>, naming = false): Need | null {
  if (item.archived_at || item.trashed_at || !isOpen(item)) return null;
  // Set aside on purpose (parked, or not yet started): the server's Today leaves these out too.
  if (item.later || isParked(item)) return null;
  if (item.waiting_on_account_id === me) return 'waiting';
  // A run that failed is Slate's to retry, not the viewer's to chase; what was asked of the
  // viewer in so many words (a wait above, an Ask here) still stands, as on the server's Today.
  if (item.agent?.state === 'failed') return item.open_asks?.includes(me) ? 'asked' : null;
  // On my card: I filed it, I'm on it, or an agent filed it for nobody in particular.
  const filer = item.created_by ? accounts[item.created_by] : undefined;
  const mine =
    item.created_by === me ||
    item.assignees.some((a) => a.id === me) ||
    (filer ? filer.kind !== 'person' : !(naming && item.created_by));
  const flag = item.agent;
  const withAgent = replied(item); // nothing to do until the agent picks the reply up
  if (flag?.state === 'blocked' && !item.waiting_on_account_id && !withAgent && mine) return 'blocked';
  if (item.open_asks?.includes(me)) return 'asked';
  if (flag?.state === 'review' && !withAgent) {
    const reviewer = item.standing?.move_id;
    if (reviewer ? reviewer === me : mine) return flag.finished ? 'finished' : 'review';
  }
  if (item.stalled && (item.created_by === me || item.assignees.some((a) => a.id === me && a.kind === 'person'))) return 'stalled';
  return null;
}

/** Whether the card's standing says "Your move" to `me`: it needs them (`need`, from
 * `board.needFor`), and the server names nobody else as the one to move. */
export function isMyMove(item: Item, me: string, need: Need | null): boolean {
  const mover = item.standing?.move_id;
  return !!need && (!mover || mover === me);
}

/** Everything that needs `me`, most urgent first, then oldest flag first. `items` are the
 * board's `workItems`: a card in an archived or reference list never needs anyone. */
export function attention(
  items: Item[],
  me: string,
  accounts: Record<string, Account>,
  naming = false,
): Attention[] {
  if (!me) return [];
  const out: Attention[] = [];
  for (const item of items) {
    const need = needOf(item, me, accounts, naming);
    if (need) out.push({ item, need });
  }
  const at = (a: Attention) => a.item.ask?.at ?? a.item.agent?.at ?? a.item.updated_at;
  return out.sort((a, b) => RANK[a.need] - RANK[b.need] || at(a).localeCompare(at(b)));
}

export function countBy(list: Attention[]): Record<Need, number> {
  const n: Record<Need, number> = { waiting: 0, blocked: 0, asked: 0, review: 0, finished: 0, stalled: 0 };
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
