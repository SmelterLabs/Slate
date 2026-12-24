// @vitest-environment happy-dom
// Who may manage an agent from the Agents page: an admin, and the member whose personal agent it
// is. Only `fetch` and `EventSource` are faked (board/testkit.ts).
import { afterEach, beforeEach, expect, it } from 'vitest';
import { ME, freshBoard, routes, settle, startLive, tearDown, writes, type Board } from '../lib/board/testkit';

const roster = (id: string, name: string, owner_account_id: string | null) => ({
  account: { id, handle: name.toLowerCase().replace(' ', '-'), display_name: name, kind: 'agent', owner_account_id },
  last_seen_at: null, last_seen_via: null, online: false, live_streams: 0, working: [],
  open_assigned: 0, events_24h: 0, last_event_at: null, throttled: 0, wake: 'push',
});
const usage = {
  days: [{ day: '2026-10-22', events: 0, by_source: {} }], events_in_window: 0, events_all_time: 0, top_types: [],
  tokens: [{ id: 'T9', label: 'laptop', scopes: ['write'], created_at: '2026-10-20T00:00:00Z', last_used_at: null, limit: null, requests: null }],
  throttled: 0, rate_limit: { reads: 0, writes: 0 },
};
let board: Board;
let target: HTMLDivElement;
let app: ReturnType<typeof import('svelte').mount>;
let svelte: typeof import('svelte');

beforeEach(async () => {
  board = await freshBoard();
  svelte = await import('svelte');
  routes.set('/me', () => ({
    ...ME,
    account: { ...ME.account, role: 'member' },
    allow_member_byo: true,
    access: { all: true, level: 'edit', manage: false, general: true, limited: false, sections: {}, lists: {} },
  }));
  routes.set('/agents', () => [roster('MINE', 'My Agent', ME.account.id), roster('THEIRS', 'Other Agent', 'M2'), roster('SHARED', 'Shared Agent', null)]);
  routes.set('/agents/plan', () => ({ horizon_hours: 24, agents: [] }));
  routes.set('/events', () => ({ events: [], next_after: null, has_more: false }));
  routes.set('/agent-connections', () => ({ connections: [], summary: null }));
  routes.set('/accounts/MINE/usage', () => usage);
  await startLive(board);
  await settle();
  target = document.createElement('div');
  document.body.appendChild(target);
  const { default: AgentsPage } = await import('./AgentsPage.svelte');
  app = svelte.mount(AgentsPage, { target });
  svelte.flushSync();
  await settle();
  svelte.flushSync();
});
afterEach(async () => {
  await svelte.unmount(app);
  target.remove();
  tearDown(board);
});

const card = (name: string) => [...target.querySelectorAll('article.agent')].find((a) => a.textContent?.includes(name))!;
const buttons = (el: Element) => [...el.querySelectorAll('button')].map((b) => b.textContent!.trim());

it('a member manages their own personal agent and no other', async () => {
  expect(buttons(card('My Agent'))).toEqual(expect.arrayContaining(['Access', 'Manage', 'Set up connection']));
  for (const name of ['Other Agent', 'Shared Agent']) expect(buttons(card(name))).toEqual(['Feed']);

  [...card('My Agent').querySelectorAll('button')].find((b) => b.textContent!.trim() === 'Manage')!.click();
  svelte.flushSync();
  await settle();
  svelte.flushSync();
  expect(card('My Agent').textContent).toContain('laptop');
  expect(buttons(card('My Agent'))).toEqual(expect.arrayContaining(['Revoke', 'New token', 'Disable agent…']));
});

it('a member sets how their own personal agent is reached', async () => {
  const pick = card('My Agent').querySelector<HTMLSelectElement>('.agent-wake select')!;
  routes.set('PATCH /accounts/MINE', () => ({ id: 'MINE', wake: 'manual' }));
  pick.value = 'manual';
  pick.dispatchEvent(new Event('change', { bubbles: true }));
  await settle();
  expect(writes().at(-1)).toEqual({ method: 'PATCH', path: '/accounts/MINE', body: { wake: 'manual' } });
  expect(card('Other Agent').querySelector('.agent-wake select')).toBeNull();
});

it('a member is not offered someone else’s personal agent to give work to', () => {
  expect(board.pickable.map((a) => a.id)).toEqual(expect.arrayContaining(['MINE', 'SHARED']));
  expect(board.pickable.map((a) => a.id)).not.toContain('THEIRS');
});
