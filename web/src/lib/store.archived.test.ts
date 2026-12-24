// @vitest-environment happy-dom
// Cards of an archived list or section leave My Work, its counts and every picker as soon as the
// board hears of it, and come back on restore. The board keeps the cards; it stops holding the
// list. Only `fetch` and `EventSource` are faked (board/testkit.ts).
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { LIST, ev, item } from './fixtures';
import type { Item, List, SlateEvent } from './types';
import { FakeEventSource, ME, calls, freshBoard, routes, settle, startLive, tearDown, urls, type Board } from './board/testkit';

const NOW = new Date('2026-10-22T20:00:00Z'); // Thu 15:00 in Chicago
const L2: List = { ...LIST, id: 'L2', section_id: 'S2', name: 'Launch', slug: 'launch' };
const L3: List = { ...L2, id: 'L3', name: 'Later on', slug: 'later-on' };
const mine = (over: Partial<Item>) => item({ assignees: [ME.account], ...over });
const CARDS = [
  mine({ id: 'KEEP', due_at: '2026-10-22T22:00:00Z', due_date_only: true }),
  mine({ id: 'LATE', list_id: 'L2', due_at: '2026-10-20T15:00:00Z' }),
  mine({ id: 'TODAY', list_id: 'L2', due_at: '2026-10-22T22:00:00Z', due_date_only: true }),
  item({ id: 'WAIT', list_id: 'L2', created_by: 'guest', waiting_on_account_id: ME.account.id }),
];

let board: Board;
let myWork: typeof import('./mywork').myWork;
let lists: List[];

beforeEach(async () => {
  board = await freshBoard();
  ({ myWork } = await import('./mywork'));
  lists = [LIST, L2];
  routes.set('/lists', () => lists);
  // As the server answers: the cards of an archived list are left out of the default load.
  routes.set('/items', () => CARDS.filter((c) => lists.some((l) => l.id === c.list_id)));
  await startLive(board);
  await settle();
  board.now = NOW;
});
afterEach(() => tearDown(board));

async function hear(e: Partial<SlateEvent>) {
  FakeEventSource.last.emit(ev({ item_id: null, ...e }));
  await vi.advanceTimersByTimeAsync(400);
  await settle();
}
const seen = () => ({
  open: myWork(board.workItems, ME.account.id, NOW).openCount,
  needs: board.needsMe.map((a) => a.item.id),
  total: board.needsTotal,
  inList: board.needsIn('L2')?.n,
  overdue: board.overdueCount,
  today: board.todayCount,
  offered: board.liveItems.map((i) => i.id).sort(),
});
const ALL = { open: 3, needs: ['WAIT'], total: 1, inList: 1, overdue: 1, today: 3, offered: ['KEEP', 'LATE', 'TODAY', 'WAIT'] };
const KEPT = { open: 1, needs: [], total: 0, inList: undefined, overdue: 0, today: 1, offered: ['KEEP'] };

describe('archiving where cards are', () => {
  it.each([
    ['list', { subject_id: 'L2' }],
    ['section', { subject_id: 'S2' }],
  ])('a %s archived elsewhere takes its cards out at once, without reloading them; restoring brings them back', async (kind, on) => {
    expect(seen()).toEqual(ALL);
    lists = [LIST];
    const before = calls.filter((c) => c === '/items').length;
    await hear({ type: `${kind}.archived`, ...on });
    expect(seen()).toEqual(KEPT);
    expect(calls.filter((c) => c === '/items').length).toBe(before);

    lists = [LIST, L2];
    await hear({ type: `${kind}.unarchived`, ...on });
    expect(seen()).toEqual(ALL);
  });

  it('counts again when one list goes as another appears', async () => {
    expect(seen()).toEqual(ALL);
    lists = [LIST, L3];
    await hear({ type: 'list.archived', subject_id: 'L2' });
    expect(seen()).toEqual(KEPT);
  });

  it('archiving from this board does the same', async () => {
    routes.set('PATCH /lists/L2', () => {
      lists = [LIST];
      return { ...L2, archived_at: '2026-10-22T20:00:00Z' };
    });
    await board.setListArchived('L2', true);
    expect(seen()).toEqual(KEPT);
  });
});

it('a reference list’s cards are offered but are not work', async () => {
  lists = [LIST, { ...L2, reference: true }];
  await hear({ type: 'list.updated', subject_id: 'L2', field: 'reference', after: true });
  expect(seen()).toEqual({ ...KEPT, offered: ALL.offered });
});

describe('repeating rules', () => {
  it('ending a rule takes its card out of the Recurring filter, and a reload keeps it out', async () => {
    const { matchFilter } = await import('./views');
    const recurring = (value: boolean) => {
      const filter = { op: 'and' as const, rules: [{ field: 'recurring' as const, cmp: 'is', value }] };
      return board.plainItems.filter((i) => matchFilter(i, filter, board.ctx)).map((i) => i.id).sort();
    };
    let ended_at: string | null = null;
    const rule = () => ({ id: 'R1', rrule: 'FREQ=WEEKLY', list_id: 'L1', ended_at });
    routes.set('/recurrences', () => [rule()]);
    routes.set('/recurrences/R1', rule);
    routes.set('/items', () => [mine({ id: 'KEEP', recurrence_id: 'R1' }), mine({ id: 'ONCE' })]);
    const reload = async () => {
      const again = board.refresh();
      FakeEventSource.last.open();
      await again;
      await settle();
    };
    await reload();
    expect([recurring(true), recurring(false)]).toEqual([['KEEP'], ['ONCE']]);
    ended_at = '2026-10-22T20:00:00Z';
    await hear({ type: 'recurrence.ended', subject_id: 'R1' });
    expect([recurring(true), recurring(false)]).toEqual([[], ['KEEP', 'ONCE']]);
    await reload();
    expect([recurring(true), recurring(false)]).toEqual([[], ['KEEP', 'ONCE']]);
  });

  it('loads ended rules too, and no longer calls their cards repeating', async () => {
    const rule = { rrule: 'FREQ=WEEKLY', list_id: 'L1' };
    routes.set('/recurrences', () => [
      { ...rule, id: 'R1', ended_at: null },
      { ...rule, id: 'R2', ended_at: '2026-10-20T00:00:00Z' },
    ]);
    await board.loadRules();
    expect(urls.at(-1)).toMatch(/\/recurrences\?include_ended=true$/);
    expect(Object.keys(board.recurrences)).toEqual(['R1', 'R2']);
    expect(board.repeats(item({ recurrence_id: 'R1' }))).toBe(true);
    expect(board.repeats(item({ recurrence_id: 'R2' }))).toBe(false);
    expect(board.repeats(item({ recurrence_id: 'NOT_LOADED' }))).toBe(true);
    expect(board.repeats(item())).toBe(false);
  });
});
