// @vitest-environment happy-dom
// Every reason `needOf` gives reaches every surface: the count on the list and the total, the pill
// and its rows, the ring and the "Needs you" label on the card, List row and Table row, and whose
// move the standing line says it is.
import { flushSync, mount, unmount } from 'svelte';
import { beforeEach, expect, it, vi } from 'vitest';
import { NEEDS, type Need } from '../lib/attention';
import { LIST, item } from '../lib/fixtures';
import type { Item, ItemStanding } from '../lib/types';
import { defaultConfig, runView } from '../lib/views';

vi.mock('../lib/api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../lib/api')>();
  return { ...actual, api: vi.fn(async () => undefined), get: vi.fn(async () => []) };
});

import { board } from '../lib/store.svelte';
import Card from './Card.svelte';
import ItemRow from './ItemRow.svelte';
import NeedsBadge from './NeedsBadge.svelte';
import TableRow from './TableRow.svelte';

const config = defaultConfig({ kind: 'list', id: 'L1' });
const at = '2026-10-29T11:00:00Z';
const agent = { id: 'sc', handle: 'my-agent', display_name: 'My Agent', kind: 'agent' as const };
const standing = (move_id: string | null): ItemStanding => ({ line: 'Where it stands.', by_id: 'sc', at, move_id });

/** One card per reason, with the `move_id` the server gives it, and the move mark it shows. */
const CASES: Record<Need, { card: Partial<Item>; move: string }> = {
  waiting: { card: { waiting_on_account_id: 'me', standing: standing('me') }, move: 'Your move' },
  blocked: { card: { agent: { state: 'blocked', by: 'sc', at }, standing: standing('sc') }, move: 'My Agent' },
  asked: { card: { open_asks: ['me'], standing: standing(null) }, move: 'Your move' },
  review: { card: { agent: { state: 'review', by: 'sc', at }, standing: standing('me') }, move: 'Your move' },
  finished: { card: { agent: { state: 'review', by: 'sc', at, finished: true }, standing: standing('me') }, move: 'Your move' },
  stalled: { card: { stalled: true, standing: standing('sc') }, move: 'My Agent' },
};

const load = (items: Item[]) => {
  board.items = Object.fromEntries(items.map((i) => [i.id, i]));
  (board as unknown as { syncAll(fresh: Item[]): void }).syncAll(items);
};
const surfaces = async (it: Item, check: (el: HTMLElement) => void) => {
  for (const [Row, props, tag] of [
    [Card, { item: it, config }, 'div'],
    [ItemRow, { item: it, config }, 'div'],
    [TableRow, { item: it, columns: [] }, 'tbody'],
  ] as const) {
    const target = document.createElement(tag);
    const app = mount(Row as typeof Card, { target, props: props as { item: Item; config: typeof config } });
    check(target);
    await unmount(app);
  }
};

beforeEach(() => {
  board.me = {
    account: { id: 'me', handle: 'alex', display_name: 'Alex', kind: 'person', role: 'owner' },
    token_id: 'T1', scopes: ['admin'], prefs: {},
  };
  board.accounts = { me: { id: 'me', handle: 'alex', display_name: 'Alex', kind: 'person' }, sc: agent };
  board.lists = { L1: LIST };
  board.now = new Date('2026-10-29T12:00:00Z');
  board.runRequested = {};
});

it.each(NEEDS.map((n) => n.key))('%s: the counts, the pill, the ring, the label and the move agree', async (need) => {
  const card = item({ created_by: 'me', assignees: [agent], ...CASES[need].card });
  const quiet = item({ id: 'quiet', created_by: 'me', assignees: [agent], standing: standing('me') });
  load([card, quiet]);

  expect(board.needsIn('L1')).toEqual({ n: 1, top: need });
  expect(board.needsTotal).toBe(1);
  const target = document.createElement('div');
  const pill = mount(NeedsBadge, { target, props: { mode: 'float' } });
  target.querySelector<HTMLElement>('[data-needs-badge="1"]')!.click();
  flushSync();
  expect([...target.querySelectorAll<HTMLElement>('[data-item]')].map((r) => [r.dataset.item, r.dataset.need])).toEqual([[card.id, need]]);
  await unmount(pill);
  await surfaces(card, (el) => {
    expect(el.querySelector('.needs-me')?.getAttribute('data-need')).toBe(need);
    expect(el.querySelector(`[data-needs-you="${need}"]`)?.textContent).toContain('Needs you');
    expect(el.querySelector('[data-standing-move]')?.textContent?.trim()).toBe(CASES[need].move);
  });
  await surfaces(quiet, (el) => {
    expect(el.querySelector('.needs-me, [data-needs-you], [data-standing-move]')).toBeNull();
  });
});

it('a subtask that needs the viewer is a card of its own on its list, and counted as one', () => {
  board.selection = { kind: 'list', id: 'L1' };
  board.sections = [{ id: 'S1', name: 'Personal', slug: 'p', position: 0, audience: 'personal', created_at: '', archived_at: null }];
  const parent = item({ id: 'parent', status: LIST.statuses[2], completed_at: '2026-10-27T12:00:00Z' });
  const held = item({ id: 'held', parent_id: 'parent', ...CASES.finished.card });
  const quiet = item({ id: 'quiet', parent_id: 'parent' });
  load([parent, held, quiet]);
  const shown = () => runView(board.plainItems, board.selection, config, board.ctx).flatMap((g) => g.items.map((i) => i.id));

  expect(board.needsIn('L1')?.n).toBe(1);
  expect(shown()).toEqual(['held']);
  expect(board.openCount('L1')).toBe(1);
  expect(board.alsoShowOwn('L1')?.count).toBe(1);

  // Dealt with: it is an ordinary subtask again.
  load([parent, { ...held, agent: null }, quiet]);
  expect(board.needsIn('L1')).toBeUndefined();
  expect(shown()).toEqual([]);
  expect(board.openCount('L1')).toBe(0);
  expect(board.alsoShowOwn('L1')?.count).toBe(0);
});

it('a card on a reference list needs nobody on any surface', async () => {
  board.lists = { L1: { ...LIST, reference: true } };
  const card = item({ created_by: 'me', ...CASES.waiting.card });
  load([card]);
  expect(board.needsIn('L1')).toBeUndefined();
  expect(board.needsTotal).toBe(0);
  await surfaces(card, (el) => {
    expect(el.querySelector('.needs-me, [data-needs-you], [data-standing-move]')).toBeNull();
  });
});
