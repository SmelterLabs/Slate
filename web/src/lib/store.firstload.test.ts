// @vitest-environment happy-dom
// The first visit in two steps: open tasks without descriptions, then everything. What may be
// asked for, what is held between the two answers, and what happens when the second one fails.
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { SILENCE_MS } from './api';
import { ev, item } from './fixtures';
import type { Item } from './types';
import {
  FakeEventSource,
  freshBoard,
  routes,
  settle,
  tearDown,
  urls,
  withCursor,
  writes,
  deferred,
  type Answer,
  type Board,
} from './board/testkit';

const DONE = { id: 'S2', name: 'Done', kind: 'done' as const, color: null, position: 1 };
const WHOLE = [
  item({ body_md: 'Bring the long ladder' }),
  item({ id: 'I2', title: 'Paint fence', status: DONE, completed_at: '2026-10-24T15:00:00Z', body_md: 'Two coats' }),
];
/** What the server answers when asked for open tasks and named fields. */
const open = (all: Item[]) =>
  all.filter((i) => i.status?.kind !== 'done').map(({ body_md: _, ...rest }) => rest);

let board: Board;
let rest: ReturnType<typeof deferred<Answer>>;
const itemReads = () => urls.filter((u) => /\/items(\?|$)/.test(u));
const mirror = (id: string) => board.plainItems.find((i) => i.id === id);

beforeEach(async () => {
  board = await freshBoard();
  rest = deferred<Answer>();
  routes.set('/items', (_, q) => (q.has('fields') ? withCursor('E01', open(WHOLE)) : rest.promise));
});
afterEach(() => tearDown(board));

/** Ready, with the second answer still on its way. */
async function start() {
  const started = board.start();
  FakeEventSource.last.open();
  await started;
  await settle();
}
const arrive = async (answer: Answer) => {
  rest.resolve(answer);
  await settle();
};
const fail = async () => {
  await arrive({ status: 503, body: { detail: 'busy' } });
  rest = deferred();
};

describe('the first visit', () => {
  it('waits for one read of open tasks, without descriptions, and asks for the rest after it', async () => {
    const first = deferred<Answer>();
    routes.set('/items', (_, q) => (q.has('fields') ? first.promise : rest.promise));
    const started = start();
    await settle();
    expect(itemReads()).toHaveLength(1);
    const asked = new URL(itemReads()[0], 'http://board').searchParams;
    expect(asked.get('closed')).toBe('false');
    expect(asked.get('fields')!.split(',')).not.toContain('body_md');
    expect(asked.get('fields')!.split(',')).toContain('has_body');
    expect(board.ready).toBe(false);
    first.resolve(withCursor('E01', open(WHOLE)));
    await started;
    expect(board.ready).toBe(true);
    expect(board.partial).toBe(true);
    expect(Object.keys(board.items)).toEqual(['I1']);
    expect(itemReads()).toEqual([itemReads()[0], '/api/v1/items']);
    await arrive(withCursor('E01', structuredClone(WHOLE)));
    expect(board.partial).toBe(false);
    expect(board.plainItems).toEqual(WHOLE);
    expect(itemReads()).toHaveLength(2);
  });

  it('an older server that refuses has_body is asked again without it', async () => {
    const refused = { status: 422, body: { detail: "unknown field(s) ['has_body']" } };
    routes.set('/items', (_, q) =>
      q.get('fields')?.includes('has_body') ? refused : q.has('fields') ? withCursor('E01', open(WHOLE)) : rest.promise,
    );
    await start();
    expect(board.ready).toBe(true);
    expect(board.toast).toBeNull();
    expect(Object.keys(board.items)).toEqual(['I1']);
    expect(itemReads()).toHaveLength(3);
    await arrive(withCursor('E01', structuredClone(WHOLE)));
    expect(board.plainItems).toEqual(WHOLE);
  });

  it('any other failure of the first read is a failed load, not a reason to ask for less', async () => {
    routes.set('/items', () => ({ status: 503, body: { detail: 'busy' } }));
    await start();
    expect(board.ready).toBe(false);
    expect(itemReads()).toHaveLength(1);
  });

  it('shows its cards with the repeat rules in, and without them when that read fails or goes silent', async () => {
    const rules = deferred<Answer>();
    routes.set('/recurrences', () => rules.promise);
    const started = start();
    await settle();
    expect(board.ready).toBe(false);
    rules.resolve({ status: 503, body: { detail: 'busy' } });
    await started;
    expect(board.ready).toBe(true);

    routes.set('/recurrences', () => new Promise(() => {}));
    board.signOut();
    board.token = 'tok';
    const again = start();
    await vi.advanceTimersByTimeAsync(SILENCE_MS + 1);
    await again;
    expect(board.ready).toBe(true);
  });

  it('a board that is up reloads whole: nothing on it goes missing for a moment', async () => {
    await start();
    await arrive(withCursor('E01', structuredClone(WHOLE)));
    urls.length = 0;
    routes.set('/items', () => withCursor('E02', structuredClone(WHOLE)));
    const refreshed = board.refresh();
    FakeEventSource.last.open();
    await refreshed;
    await settle();
    expect(itemReads()).toEqual(['/api/v1/items']);
    expect(board.partial).toBe(false);
  });

  it('keeps an edit still being saved when the rest arrives', async () => {
    await start();
    const saved = deferred<Answer>();
    routes.set('PATCH /items/I1', () => saved.promise);
    const status = { id: 'S9', name: 'Doing', kind: 'active' as const, color: null, position: 2 };
    const move = board.moveToStatus('I1', status);
    await arrive(withCursor('E01', structuredClone(WHOLE)));
    expect(mirror('I1')).toMatchObject({ status: { id: 'S9' }, body_md: 'Bring the long ladder' });
    saved.resolve({ status: 422, body: { detail: 'no' } });
    await move;
    expect(mirror('I1')).toEqual(WHOLE[0]);
  });

  it('counts a subtask filed while the rest was on its way', async () => {
    await start();
    const child = item({ id: 'I3', title: 'Buy screws', parent_id: 'I1' });
    routes.set('/items', (_, q) => (q.has('ids') ? withCursor('E03', [structuredClone(child)]) : rest.promise));
    const { status, ...columns } = child;
    FakeEventSource.last.emit(
      ev({ id: 'E02', type: 'item.created', item_id: 'I3', subject_id: 'I3', after: { ...columns, status_id: status!.id } }),
    );
    await vi.advanceTimersByTimeAsync(100); // applied, and its row read again (`later`)
    expect(mirror('I1')?.subtask_count).toBe(1);
    await arrive(withCursor('E01', structuredClone(WHOLE))); // what the server knew before it
    expect(mirror('I1')).toMatchObject({ subtask_count: 1, body_md: 'Bring the long ladder' });
    expect(mirror('I3')?.title).toBe('Buy screws');
  });

  it('a description written before the old one arrived is saved, and undo puts the old one back', async () => {
    await start();
    routes.set('/items/I1', () => ({ ...WHOLE[0], subtasks: [], comments: [], events: [], checklists: [] }));
    routes.set('PATCH /items/I1', (b) => withCursor('E02', { ...WHOLE[0], ...(b as object) }));
    await board.open('I1');
    expect(board.detail?.body_md).toBe('Bring the long ladder');
    await board.update('I1', { body_md: 'Bring gloves' });
    expect(mirror('I1')?.body_md).toBe('Bring gloves');
    await board.undoLast();
    expect(writes().find((w) => w.path === '/items/bulk')?.body).toEqual({
      ids: ['I1'],
      changes: { body_md: 'Bring the long ladder' },
    });
  });

  it('a task opened by link and changed before the board has any task can be undone', async () => {
    const first = deferred<Answer>();
    routes.set('/items', (_, q) => (q.has('fields') ? first.promise : rest.promise));
    routes.set('/items/I1', () => ({ ...WHOLE[0], subtasks: [], comments: [], events: [], checklists: [] }));
    routes.set('PATCH /items/I1', (b) => withCursor('E02', { ...WHOLE[0], ...(b as object) }));
    const started = board.start();
    FakeEventSource.last.open();
    await settle();
    await board.open('I1');
    expect(board.items.I1).toBeUndefined();
    await board.update('I1', { body_md: 'Bring gloves' });
    first.resolve(withCursor('E01', open(WHOLE)));
    await started;
    await board.undoLast();
    expect(writes().find((w) => w.path === '/items/bulk')?.body).toEqual({
      ids: ['I1'],
      changes: { body_md: 'Bring the long ladder' },
    });
  });

  it('offers no undo of a description it never had, rather than blanking it', async () => {
    await start();
    routes.set('PATCH /items/I1', (b) => withCursor('E02', { ...WHOLE[0], ...(b as object) }));
    await board.update('I1', { body_md: 'Bring gloves' });
    await board.undoLast();
    expect(writes().map((w) => w.path)).toEqual(['/items/I1']);
  });

  it('a repeat rule made before the description arrived still gets it', async () => {
    await start();
    routes.set('/items/I1', () => WHOLE[0]);
    routes.set('POST /recurrences', () => ({ id: 'R1' }));
    await board.createRule(board.items.I1, { rrule: 'FREQ=DAILY' });
    expect(writes().find((w) => w.path === '/recurrences')?.body).toMatchObject({
      body_template_md: 'Bring the long ladder',
    });
  });
});

describe('when the rest does not come', () => {
  it('says so, keeps the open tasks up, and asks again until it arrives', async () => {
    await start();
    await fail();
    expect(board.restLate).toBe(true);
    expect(board.partial).toBe(true);
    expect(board.ready).toBe(true);
    expect(board.toast).toContain('busy');
    expect(Object.keys(board.items)).toEqual(['I1']);
    board.toast = null;
    await vi.advanceTimersByTimeAsync(2_000);
    expect(itemReads()).toHaveLength(3);
    await fail();
    expect(board.toast).toBeNull(); // said once
    await vi.advanceTimersByTimeAsync(3_999);
    expect(itemReads()).toHaveLength(3); // the wait doubles
    await vi.advanceTimersByTimeAsync(1);
    await arrive(withCursor('E01', structuredClone(WHOLE)));
    expect(board.partial).toBe(false);
    expect(board.restLate).toBe(false);
    expect(board.plainItems).toEqual(WHOLE);
  });

  it('an answer cut mid-way is a failure, not an empty board', async () => {
    await start();
    await arrive(null);
    expect(board.partial).toBe(true);
    expect(board.restLate).toBe(true);
    expect(Object.keys(board.items)).toEqual(['I1']);
  });

  it('stops asking after signing out', async () => {
    await start();
    await fail();
    board.signOut();
    const asked = itemReads().length;
    await vi.advanceTimersByTimeAsync(60_000);
    expect(itemReads()).toHaveLength(asked);
    expect(board.partial).toBe(false);
    expect(board.restLate).toBe(false);
  });

  it('a full reload that lands first is the rest: a late answer changes nothing', async () => {
    await start();
    const renamed = [{ ...WHOLE[0], title: 'Fix the ladder' }, WHOLE[1]];
    const late = rest;
    routes.set('/items', () => withCursor('E05', renamed));
    // @ts-expect-error reloadEverything is protected: the reload a list change causes
    await board.reloadEverything();
    expect(board.partial).toBe(false);
    late.resolve(withCursor('E01', structuredClone(WHOLE)));
    await settle();
    expect(mirror('I1')?.title).toBe('Fix the ladder');
  });
});
