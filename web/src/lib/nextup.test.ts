import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { get } from './api';
import { ev } from './fixtures';
import { NextUp } from './nextup.svelte';
import type { AgentPlan, PlanNext } from './plan';
import type { SlateEvent } from './types';
vi.mock('./api', () => ({ get: vi.fn() }));

/** A server's plan: who is on which task, answered whole or for some, as `GET /agents/plan` does. */
class Server {
  agents = new Map<string, string>(); // id -> handle
  on = new Map<string, Set<string>>(); // task -> agents on it
  blocked = new Set<string>();
  at = new Map<string, string>();
  asked: string[] = [];
  /** Before the parameter existed: every answer is the whole plan. */
  old = false;

  whole(): AgentPlan[] {
    const at = (n?: PlanNext) => (!n ? 2e15 : n.at ? Date.parse(n.at) : 0);
    return [...this.agents].map(([id, handle]) => {
      const next = [...this.on].filter(([t, who]) => who.has(id) && !this.blocked.has(t)).map(([t]): PlanNext => ({
        item_id: t, title: t, list: 'Todo', due_at: null, reason: 'due', at: this.at.get(t) ?? null,
      }));
      next.sort((a, b) => at(a) - at(b) || a.item_id.localeCompare(b.item_id));
      return { id, handle, display_name: handle, next, leases: [] };
    }).sort((a, b) => at(a.next[0]) - at(b.next[0]) || (a.handle < b.handle ? -1 : 1));
  }

  answer(path: string) {
    this.asked.push(path);
    const query = new URLSearchParams(path.split('?')[1] ?? '');
    if (this.old || !path.includes('?')) return { horizon_hours: 24, agents: this.whole() };
    const some = new Set((query.get('agents') ?? '').split(','));
    for (const t of (query.get('items') ?? '').split(',')) for (const id of this.on.get(t) ?? []) some.add(id);
    return { horizon_hours: 24, agents: this.whole().filter((a) => some.has(a.id)) };
  }
}

let server: Server;
let next: NextUp;
const failed = vi.fn();

beforeEach(async () => {
  vi.useFakeTimers();
  server = new Server();
  for (let n = 0; n < 30; n++) {
    server.agents.set(`A${n}`, `agent-${String(n).padStart(2, '0')}`);
    server.on.set(`T${n}`, new Set([`A${n}`]));
  }
  vi.mocked(get).mockImplementation(async (path) => structuredClone(server.answer(path)));
  next = new NextUp(failed);
  await next.load();
  server.asked = [];
});
afterEach(() => {
  next.stop();
  failed.mockClear();
  vi.useRealTimers();
});

const hear = (over: Partial<SlateEvent>) => next.onEvent(ev(over));
const soon = () => vi.advanceTimersByTimeAsync(1_000);
const shown = (plan: AgentPlan[] | null) => plan!.filter((a) => a.next.length || a.leases.length);
const query = (path: string) => Object.fromEntries(new URLSearchParams(path.split('?')[1]));

it('a report asks for the agents on that task only', async () => {
  hear({ type: 'item.reported', item_id: 'T3' });
  await soon();
  expect(server.asked.map(query)).toEqual([{ items: 'T3', agents: 'A3' }]);
  expect(next.plan).toEqual(server.whole());
});

it('what is about no task in particular reads the whole plan', async () => {
  const wide: Partial<SlateEvent>[] = [
    { type: 'items.changed' }, { type: 'account.disabled' }, { type: 'list.archived' }, { type: 'list.statuses_changed' },
    { type: 'section.participants_changed' }, { type: 'share.revoked' }, { type: 'settings.changed', field: 'workspace.schedule' },
    { type: 'item.updated' },
  ];
  for (const about of wide) {
    server.asked = [];
    hear({ item_id: null, ...about });
    hear({ type: 'item.updated', item_id: 'T1' });
    await soon();
    expect(server.asked, about.type).toEqual(['/agents/plan']);
  }
  server.asked = [];
  for (const type of ['message.posted', 'doc.updated', 'token.created', 'settings.changed', 'favorite.added']) hear({ type, item_id: null });
  await soon();
  expect(server.asked).toEqual([]);
});

it('after mixed changes the merged plan is what a fresh read gives', async () => {
  const same = async (what: string) => {
    await soon();
    expect(shown(next.plan), what).toEqual(shown(server.whole()));
  };
  server.on.set('T1', new Set(['A2']));
  hear({ type: 'item.assigned', item_id: 'T1' });
  await same('handed from one agent to another');
  server.on.get('T5')!.clear();
  hear({ type: 'item.assigned', item_id: 'T5' });
  await same('taken away');
  server.at.set('T7', '2026-11-03T12:00:00.5Z');
  server.at.set('T8', '2026-11-03T12:00:00Z');
  hear({ type: 'item.updated', item_id: 'T7' });
  hear({ type: 'item.updated', item_id: 'T8' });
  await same('dates set: the order of the agents changes');
  server.blocked.add('T9');
  hear({ type: 'item.blocked', item_id: 'T9' });
  await same('blocked');
  // The blocker is done on a card of its own; the card it held up gets its own event.
  server.on.delete('T10');
  server.blocked.delete('T9');
  hear({ type: 'item.status_changed', item_id: 'T10' });
  hear({ type: 'item.unblocked', item_id: 'T9' });
  await same('a blocker finished on another card');
  server.on.get('T11')!.add('A5').add('A12');
  hear({ type: 'comment.assigned', item_id: 'T11' });
  await same('asked');
  server.agents.delete('A20');
  hear({ type: 'account.disabled', item_id: null });
  await same('an agent disabled');
  server.agents.set('A99', 'a-new-agent');
  hear({ type: 'account.created', item_id: null });
  server.on.set('T99', new Set(['A99']));
  hear({ type: 'item.created', item_id: 'T99' });
  await same('an agent added, with work');
  // Out of reach: the server leaves it out although the board asks by its id.
  server.agents.delete('A14');
  hear({ type: 'item.assigned', item_id: 'T14' });
  await same('an agent no longer visible');
  expect(server.asked.filter((p) => p.includes('?')).length).toBeGreaterThan(5);
});

it('a change that comes while a read is out is read after it, against the merged plan', async () => {
  let release!: () => void;
  vi.mocked(get).mockImplementationOnce(async (path) => {
    const early = structuredClone(server.answer(path));
    await new Promise<void>((done) => (release = done));
    return early;
  });
  server.on.set('T1', new Set(['A2']));
  hear({ type: 'item.assigned', item_id: 'T1' });
  await soon();
  // Meanwhile A2 hands it on: only the answer still on its way says that A2 has it.
  server.on.set('T1', new Set(['A3']));
  hear({ type: 'item.assigned', item_id: 'T1' });
  await soon();
  expect(server.asked).toHaveLength(1);
  release();
  await soon();
  expect(server.asked.map(query)).toEqual([{ items: 'T1', agents: 'A1' }, { items: 'T1', agents: 'A2' }]);
  expect(next.plan).toEqual(server.whole());
});

it('a read that fails, or never ends, is made up for by a whole one', async () => {
  vi.mocked(get).mockRejectedValueOnce(new Error('down'));
  server.on.set('T1', new Set(['A2']));
  hear({ type: 'item.assigned', item_id: 'T1' });
  await soon();
  expect(failed).toHaveBeenCalledTimes(1);
  expect(next.plan).toHaveLength(30); // what was known stays up
  hear({ type: 'item.updated', item_id: 'T4' });
  await soon();
  expect(server.asked).toEqual(['/agents/plan']);
  expect(next.plan).toEqual(server.whole());

  let late!: (v: unknown) => void;
  vi.mocked(get).mockImplementationOnce(() => new Promise((done) => (late = done)));
  server.on.set('T1', new Set(['A6']));
  hear({ type: 'item.assigned', item_id: 'T1' });
  await soon();
  hear({ type: 'item.updated', item_id: 'T4' });
  await vi.advanceTimersByTimeAsync(20_000);
  expect(server.asked).toEqual(['/agents/plan', '/agents/plan']);
  late({ horizon_hours: 24, agents: [] });
  await soon();
  expect(next.plan).toEqual(server.whole());
});

it('a guest reads the whole plan each time: they are not told what a workspace agent did', async () => {
  const theirs = new NextUp(failed, true);
  await theirs.load();
  server.asked = [];
  server.on.set('T1', new Set(['A2'])); // withheld from the guest
  theirs.onEvent(ev({ type: 'item.updated', item_id: 'T4' }));
  await soon();
  expect(server.asked).toEqual(['/agents/plan']);
  expect(theirs.plan).toEqual(server.whole());
  theirs.stop();
});

it('a server that does not know the parameter answers with everyone, and that is the plan', async () => {
  server.old = true;
  server.on.set('T1', new Set(['A2']));
  hear({ type: 'item.assigned', item_id: 'T1' });
  await soon();
  expect(next.plan).toEqual(server.whole());
});

it('what time alone moves is caught within a minute of board activity', async () => {
  hear({ type: 'item.updated', item_id: 'T1' });
  await soon();
  server.on.set('T50', new Set(['A4'])); // comes within the day; no event says so
  await vi.advanceTimersByTimeAsync(60_000);
  hear({ type: 'item.updated', item_id: 'T1' });
  await soon();
  expect(server.asked.map((p) => p.includes('?'))).toEqual([true, false]);
  expect(next.plan).toEqual(server.whole());
});

it('a change to very many tasks at once reads the whole plan instead of naming them all', async () => {
  for (let n = 0; n < 101; n++) hear({ type: 'item.updated', item_id: `X${n}` });
  await soon();
  expect(server.asked).toEqual(['/agents/plan']);
});

it('on a slow link the first read is not started over by the events that come meanwhile', async () => {
  const slow = new NextUp(failed);
  let answer!: () => void;
  vi.mocked(get).mockImplementationOnce(async (path) => {
    await new Promise<void>((done) => (answer = done));
    return server.answer(path);
  });
  const first = slow.load();
  for (let i = 0; i < 20; i++) {
    slow.onEvent(ev({ type: 'item.updated', item_id: 'T1' }));
    await soon();
    if (i === 10) answer();
  }
  await first;
  expect(server.asked[0]).toBe('/agents/plan');
  expect(server.asked.slice(1).every((p) => p.startsWith('/agents/plan?items=T1&'))).toBe(true);
  expect(slow.plan).toEqual(server.whole());
  slow.stop();
});

it('stop: an answer still on its way changes nothing', async () => {
  let late!: (v: unknown) => void;
  vi.mocked(get).mockImplementationOnce(() => new Promise((done) => (late = done)));
  hear({ type: 'item.updated', item_id: 'T1' });
  await soon();
  next.stop();
  late({ horizon_hours: 24, agents: [] });
  await soon();
  expect(next.plan).toHaveLength(30);
});
