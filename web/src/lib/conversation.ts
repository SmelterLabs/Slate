// The card is the conversation: what the task window shows of
// an agent's turns. Comments by an agent, and the comments addressed to an agent (Asks and the
// replies that answer its questions), read as a chat. Each exchange ends with the agent's
// answer; every exchange older than the newest starts folded. The live bubble and
// the badge words come from the item's agent flag. Pure; the components feed it plain data.

import type { Account, AgentFlag, Comment, Item, SlateEvent } from './types';
import type { Row } from './activity';
import { FINISHED, REPLY_SENT, waitingOn } from './words';
import { PICKUP_WAIT_MS } from './pickup';

/** Is this comment part of a conversation with an agent? */
export function isChat(c: Comment, isAgent: (id: string) => boolean): boolean {
  return (!!c.author_id && isAgent(c.author_id)) || (!!c.assignee_id && isAgent(c.assignee_id));
}

/** The ids of chat comments to show collapsed: every exchange but the newest. An exchange is a
 * run of chat comments closed by an agent's comment; comments after the last agent comment
 * (an answer waiting for the agent) stay with the newest exchange. An open Ask stays open. */
export function collapsedChat(rows: Row[], isAgent: (id: string) => boolean): Set<string> {
  const chat = rows.flatMap((r) => (r.kind === 'comment' && isChat(r.comment, isAgent) ? [r.comment] : []));
  const exchanges: Comment[][] = [];
  let current: Comment[] = [];
  for (const c of chat) {
    current.push(c);
    if (c.author_id && isAgent(c.author_id)) {
      exchanges.push(current);
      current = [];
    }
  }
  // The newest exchange is the last one closed by the agent, plus anything after it.
  const keep = exchanges.length - 1;
  const out = new Set<string>();
  exchanges.forEach((ex, i) => {
    // An open question is never hidden, however old.
    if (i < keep) for (const c of ex) if (!(c.assignee_id && !c.resolved_at)) out.add(c.id);
  });
  return out;
}

/** A comment's first line as plain text, for the waiting-question summary. */
export function firstLine(md: string, max = 140): string {
  const line =
    md
      .split('\n')
      .map((l) => l.replace(/^[\s#>*-]+/, '').replace(/[*_`]/g, '').trim())
      .find((l) => l) ?? '';
  return line.length > max ? `${line.slice(0, max - 1)}…` : line;
}

/** Whether the card's next move is its agent's: it asked or handed in work, a reply is in (an open
 * Ask for it), and it has not picked that up yet. */
export function replied(item: Pick<Item, 'agent' | 'waiting_on_account_id' | 'open_asks'> | null | undefined): boolean {
  const flag = item?.agent;
  return (
    !!flag &&
    (flag.state === 'blocked' || flag.state === 'review') &&
    !flag.reconciliation_required &&
    !item.waiting_on_account_id &&
    !!item.open_asks?.includes(flag.by)
  );
}

/** The badge's words (lib/words.ts): "Waiting on Alex" while an agent's blocked report names a
 * person, "Answered" once the reply is in (`replied`; "Reply sent" on a review), "Agent blocked"
 * when it named nobody, else the state's label. */
export function badgeLabel(
  flag: AgentFlag,
  item: Pick<Item, 'waiting_on_account_id' | 'open_asks'> | null | undefined,
  nameOf: (id: string) => Parameters<typeof waitingOn>[0],
  labels: Record<string, string>,
): string {
  if (flag.state === 'blocked' && flag.reconciliation_required) return 'Connection lost';
  if (flag.state === 'blocked' && item) {
    if (item.waiting_on_account_id) return waitingOn(nameOf(item.waiting_on_account_id));
  }
  if (item && replied({ ...item, agent: flag })) return flag.state === 'review' ? REPLY_SENT : 'Answered';
  if (flag.state === 'review' && flag.finished) return FINISHED;
  return labels[flag.state] ?? flag.state;
}

/** An agent's Open link the board may render, or null. Only an absolute URL whose scheme the
 * server told us it accepts (`Me.link_schemes`; http and https when it said nothing): the server
 * checks too, but a link is never trusted blind, and a desktop app's scheme (`myapp://`) is
 * only followed when the server was configured to allow it. */
export function safeAgentUrl(url: string | null | undefined, schemes: string[] | undefined): string | null {
  if (!url) return null;
  const m = /^([a-z][a-z0-9+.-]*):\/\/./i.exec(url);
  if (!m) return null;
  const allowed = schemes?.length ? schemes : ['http', 'https'];
  return allowed.some((s) => s.toLowerCase() === m[1].toLowerCase()) ? url : null;
}

/** The percent worth showing for an agent's report, or null. Older runners send 5 the moment a
 * task starts and never update it, so 5 or less says nothing: only a value an agent actually
 * moved past that start shows as a percent or bar. */
export function shownProgress(progress: unknown): number | null {
  return typeof progress === 'number' && progress > 5 ? Math.min(100, progress) : null;
}

/** "updated 12 s ago" for the live bubble (seconds matter while an agent works). */
export function updatedAgo(iso: string, now: Date): string {
  const s = Math.max(0, Math.round((now.getTime() - new Date(iso).getTime()) / 1000));
  if (s < 60) return `updated ${s} s ago`;
  const m = Math.round(s / 60);
  if (m < 60) return `updated ${m} min ago`;
  return `updated ${Math.round(m / 60)} h ago`;
}

/** Short age for a card's working badge: "now", "4 min", "2 h" (the board's clock ticks every
 * 30 s, so seconds would lie). */
export function shortAge(iso: string, now: Date): string {
  const s = Math.max(0, Math.round((now.getTime() - new Date(iso).getTime()) / 1000));
  if (s < 60) return 'now';
  if (s < 3600) return `${Math.round(s / 60)} min`;
  return `${Math.round(s / 3600)} h`;
}

/** Who the Ask picker starts on for this card: the card's agent assignee, else the project's
 * agent (`project`: handles of the agents shared on the card's private section, its own guest
 * agent first; a project's question goes to the project's agent, not to whichever agent the
 * viewer asked last somewhere else), else the agent last asked or reporting on the card, else
 * the agent that filed it if a runner wakes it (its question, so its answer), else the agent
 * the viewer asked last anywhere (`remembered`), else the oldest agent with a runner.
 * '' (a plain comment) when there is no agent at all, and on a card a person filed that no agent is
 * assigned to, was asked on, wrote on or reports on. Returns a handle. */
export function defaultAsk(
  item: Pick<Item, 'assignees'> & Partial<Pick<Item, 'agent' | 'created_by'>>,
  comments: (Pick<Comment, 'assignee_id' | 'created_at'> & Partial<Pick<Comment, 'author_id'>>)[],
  accounts: Account[],
  remembered: string | null,
  project: string[] = [],
): string {
  const agents = accounts.filter((a) => a.kind === 'agent' && !a.disabled_at && a.handle !== 'slate');
  const byId = (id: string | null | undefined) => agents.find((a) => a.id === id)?.handle;
  const assigned = item.assignees.find((a) => byId(a.id));
  if (assigned) return assigned.handle;
  // A person's card no agent has had any part in: what is written there is a note, not work.
  const filedByPerson = accounts.some((a) => a.id === item.created_by && a.kind === 'person');
  if (filedByPerson && !byId(item.agent?.by) && !comments.some((c) => byId(c.assignee_id) || byId(c.author_id))) return '';
  const own = project.find((h) => agents.some((a) => a.handle === h));
  if (own) return own;
  const asked = [...comments]
    .filter((c) => byId(c.assignee_id))
    .sort((a, b) => a.created_at.localeCompare(b.created_at))
    .at(-1);
  if (asked) return byId(asked.assignee_id)!;
  if (byId(item.agent?.by)) return byId(item.agent?.by)!;
  const filer = agents.find((a) => a.id === item.created_by && a.wake === 'push');
  if (filer) return filer.handle;
  if (remembered && agents.some((a) => a.handle === remembered)) return remembered;
  const runners = agents
    .filter((a) => a.wake === 'push')
    .sort((a, b) => (a.created_at ?? '').localeCompare(b.created_at ?? ''));
  return runners[0]?.handle ?? '';
}

/** The first agent `@mentioned` in a draft, as a handle, or ''. Typing "@my-agent can you…" means
 * the question is for that agent: the composer addresses the Ask to it unless the viewer picked
 * someone by hand. */
export function mentionedAgent(text: string, accounts: Account[]): string {
  for (const m of (text || '').matchAll(/(?<![\w@])@([a-z][a-z0-9_-]{1,31})/gi)) {
    const handle = m[1].toLowerCase();
    if (accounts.some((a) => a.handle === handle && a.kind === 'agent' && !a.disabled_at && handle !== 'slate')) {
      return handle;
    }
  }
  return '';
}

/** Who a draft's Ask goes to: the first agent it @mentions; '' (a plain comment) when it
 * @mentions only people, because "@alex did you…" is for Alex, not the card's default agent;
 * else `fallback` (the picker's default). */
export function askFor(text: string, accounts: Account[], fallback: string): string {
  const agent = mentionedAgent(text, accounts);
  if (agent) return agent;
  for (const m of (text || '').matchAll(/(?<![\w@])@([a-z][a-z0-9_-]{1,31})/gi)) {
    if (accounts.some((a) => a.handle === m[1].toLowerCase())) return '';
  }
  return fallback;
}

/** When a draft @mentions exactly one person and contains a question mark (with no agent
 * mentioned and no Ask recipient already picked), offer that person for a one-click "Ask Name"
 * toggle. Never picks or sends an Ask on its own. */
export function offerAskPerson(
  text: string,
  askable: Account[],
  currentAsk: string,
): Account | null {
  if (currentAsk || !text || !text.includes('?')) return null;
  if (mentionedAgent(text, askable)) return null;
  const people = new Map<string, Account>();
  for (const m of text.matchAll(/(?<![\w@])@([a-z][a-z0-9_-]{1,31})/gi)) {
    const handle = m[1].toLowerCase();
    const hit = askable.find((a) => a.handle.toLowerCase() === handle && a.kind === 'person' && !a.disabled_at);
    if (hit) people.set(hit.id, hit);
  }
  return people.size === 1 ? [...people.values()][0] : null;
}

/** The agent the card is waiting on to answer, for the "working" dots at the foot of the
 * thread: the agent working on it now, else the agent with an open Ask (sent, not yet
 * picked up). `picked` says whether it has started; `since` is when an unpicked Ask was sent. */
export function pendingAgent(
  item: { agent?: AgentFlag | null },
  comments: (Pick<Comment, 'assignee_id' | 'resolved_at' | 'created_at'> & { id?: string })[],
  isAgent: (id: string) => boolean,
  events: SlateEvent[] = [],
): { id: string; picked: boolean; since?: string } | null {
  const assignments = new Map<string, string>();
  const settled = new Map<string, string>();
  const started = new Map<string, string>();
  const finished = new Map<string, string>();
  for (const event of events) {
    if (event.type === 'comment.assigned' && event.subject_id && event.id > (assignments.get(event.subject_id) ?? '')) {
      assignments.set(event.subject_id, event.id);
    }
    if (event.type === 'item.work_started' && event.actor_id && event.id > (started.get(event.actor_id) ?? '')) {
      started.set(event.actor_id, event.id);
    }
    if (event.type === 'item.work_finished') {
      const after = event.after as { through?: string | null; reconciled?: boolean; agent_id?: string } | null;
      const who = after?.agent_id || event.actor_id;
      if (who) {
        if (event.id > (finished.get(who) ?? '')) finished.set(who, event.id);
        const through = after?.through;
        if (!after?.reconciled && typeof through === 'string' && through > (settled.get(who) ?? '')) {
          settled.set(who, through);
        }
      }
    }
  }
  const open = comments
    .filter((c) => c.assignee_id && !c.resolved_at && isAgent(c.assignee_id))
    .filter((c) => !c.id || !assignments.has(c.id) || !settled.has(c.assignee_id!) || assignments.get(c.id)! > settled.get(c.assignee_id!)!)
    .sort((a, b) => a.created_at.localeCompare(b.created_at))
    .at(-1);
  if (item.agent?.state === 'working') {
    const by = item.agent.by;
    const activeRun = (started.get(by) ?? '') > (finished.get(by) ?? '');
    if (open && open.assignee_id !== by && !activeRun && (!item.agent.at || open.created_at > item.agent.at)) {
      return { id: open.assignee_id!, picked: false, since: open.created_at };
    }
    return { id: by, picked: true };
  }
  return open ? { id: open.assignee_id!, picked: false, since: open.created_at } : null;
}

/** What happened in the run `agentId` has going on the card, from the card's events: `start`
 * is the event id of its latest take (null: no run in view), `stopping` whether someone has
 * asked that run to stop. */
export function runNow(
  events: Pick<SlateEvent, 'id' | 'type' | 'actor_id' | 'after'>[],
  agentId: string,
): { start: string | null; stopping: boolean } {
  let start: string | null = null;
  let stop: string | null = null;
  for (const event of events) {
    if (event.type === 'item.work_started' && event.actor_id === agentId && event.id > (start ?? '')) start = event.id;
    const who = (event.after as { for?: string[] } | null)?.for;
    if (event.type === 'item.stop_requested' && who?.includes(agentId) && event.id > (stop ?? '')) stop = event.id;
  }
  return { start, stopping: start !== null && stop !== null && stop > start };
}

/** A message sent to the agent after its run began that it has not read yet: the thread says
 * so until the run reads it (`seen_at`) or ends. */
export function unreadMidRun(
  comment: Pick<Comment, 'id' | 'assignee_id' | 'resolved_at' | 'seen_at'>,
  events: Pick<SlateEvent, 'id' | 'type' | 'subject_id'>[],
  agentId: string,
  start: string | null,
): boolean {
  if (!start || comment.assignee_id !== agentId || comment.resolved_at || comment.seen_at) return false;
  return events.some((e) => e.type === 'comment.assigned' && e.subject_id === comment.id && e.id > start);
}

export type AgentAskStatus = 'handled' | 'working' | 'open';

/** Status of an Ask addressed to an agent, for the comment's pill: 'handled' once resolved,
 * 'working' while that agent's active run is handling it (sent before the run began, or read
 * mid-run), else 'open' (not yet picked up, or sent mid-run and still unread). */
export function agentAskStatus(
  comment: Pick<Comment, 'id' | 'assignee_id' | 'resolved_at' | 'seen_at'>,
  pending: { id: string; picked: boolean } | null,
  events: Pick<SlateEvent, 'id' | 'type' | 'subject_id'>[],
  start: string | null,
): AgentAskStatus {
  if (comment.resolved_at) return 'handled';
  if (pending?.picked && pending.id === comment.assignee_id && !unreadMidRun(comment, events, pending.id, start)) {
    return 'working';
  }
  return 'open';
}

/** An Ask no agent has taken within the pickup wait: the thread says so instead of showing
 * typing dots, because nothing may be listening (no runner, or an agent that only reads Slate
 * when someone opens its session). */
export function unpickedAsk(pending: { picked: boolean; since?: string } | null, now: Date): boolean {
  if (!pending || pending.picked || !pending.since) return false;
  const sent = Date.parse(pending.since);
  return Number.isFinite(sent) && now.getTime() - sent > PICKUP_WAIT_MS;
}

/** The setter of a manual wait and the comment to open for context, when available. */
export function waitingContext(
  item: Pick<Item, 'waiting_on_account_id'>,
  comments: Pick<Comment, 'id' | 'author_id' | 'created_at'>[],
  events: Pick<SlateEvent, 'id' | 'type' | 'field' | 'after' | 'actor_id' | 'at'>[],
  me: string,
): { by: string | null; commentId: string | null } | null {
  if (!me || item.waiting_on_account_id !== me) return null;
  const wait = events
    .filter((e) => e.type === 'item.updated' && e.field === 'waiting_on_account_id' && e.after === me)
    .sort((a, b) => a.at.localeCompare(b.at) || a.id.localeCompare(b.id))
    .at(-1);
  const by = wait && wait.actor_id !== me ? wait.actor_id : null;
  const limit = wait ? new Date(new Date(wait.at).getTime() + 60_000).toISOString() : null;
  const ordered = [...comments].sort((a, b) => a.created_at.localeCompare(b.created_at));
  const said = ordered
    .filter((c) => (by ? c.author_id === by : c.author_id !== me))
    .filter((c) => !limit || !by || c.created_at <= limit)
    .at(-1);
  return { by: by ?? said?.author_id ?? null, commentId: said?.id ?? null };
}
