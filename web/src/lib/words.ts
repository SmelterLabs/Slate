// One word per mechanism. The card, the task window, My Work,
// Needs you, the Inbox, Everything and the pill all say these and no others:
//   a person has to answer      -> "Waiting on Alex" (the person's first name; an agent's whole name)
//   another task has to finish  -> "Depends on"
//   an agent stopped, named nobody -> "Agent blocked"
//   an agent says the work is done -> "Ready for review"
//   an agent finished and the workspace holds the card for a person's OK -> "Finished"
//   an agent's run broke        -> "Could not run"
// The person field in the task window keeps its label "Waiting on"; the dependency picker says
// "Depends on". What leaving the board does is said once, here, and shown when you press it.

import type { Account } from './types';

export const DEPENDS_ON = 'Depends on';
export const AGENT_BLOCKED = 'Agent blocked';
export const READY_FOR_REVIEW = 'Ready for review';
export const FINISHED = 'Finished';
export const APPROVE_CLOSE = '✓ Approve and close';
export const REPLY_SENT = 'Reply sent';
export const COULD_NOT_RUN = 'Could not run';
export const STALLED = 'Stalled';

/** The first word of a display name; "someone" when the account is unknown. */
export function firstName(display: string | null | undefined): string {
  return display?.trim().split(/\s+/)[0] || 'someone';
}

/** "Waiting on Alex"; an agent keeps its whole name ("Waiting on My Agent"). */
export function waitingOn(who: string | Pick<Account, 'display_name' | 'kind'> | null | undefined): string {
  if (who && typeof who === 'object') return `Waiting on ${who.kind === 'agent' ? who.display_name : firstName(who.display_name)}`;
  return `Waiting on ${firstName(who)}`;
}

/** What each way off the board does, in one sentence: the toast after the press and the
 * button's tooltip say the same thing. The task verb is "Put away", so it never shares a name
 * with the Archive page (which keeps its four tabs: Done, Put away, Lists and sections, Trash).
 * The API and MCP keep `archive`: agents' words do not change. */
export const LEAVES = {
  complete: 'Done: on the board until midnight, still searchable.',
  putAway: 'Off the board, history kept; bring it back from Archive.',
  trash: 'Deleted for good in 30 days unless you restore it.',
} as const;

export const PUT_AWAY = 'Put away';
