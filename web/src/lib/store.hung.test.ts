// @vitest-environment happy-dom
// One request that never gets its answer while the live stream stays up (docs/board.md "A read
// that goes silent"): it is given up, asked again, and nothing waits behind it for ever. Only
// `fetch` and `EventSource` are faked (board/testkit.ts).
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { SILENCE_MS } from './api';
import { LOAD_SILENCE_MS } from './board/events';
import { ev, item } from './fixtures';
import { FakeEventSource, calls, deferred, freshBoard, routes, settle, startLive, tearDown, urls, withCursor, type Board } from './board/testkit';

let board: Board;
const never = () => new Promise(() => {});
const count = (path: string) => calls.filter((p) => p === path).length;
const asked = () => urls.filter((u) => u.includes('/items?ids=')).map((u) => new URL(u, 'http://x').searchParams.get('ids')!.split(','));
const assigned = (id: string, card: string) =>
  FakeEventSource.last.emit(ev({ id, type: 'item.assigned', item_id: card, subject_id: card }));
const wait = async (ms: number) => {
  await vi.advanceTimersByTimeAsync(ms);
  await settle();
};
const DETAIL = { ...item(), subtasks: [], comments: [], events: [], checklists: [], attachments: [], watchers: [] };

beforeEach(async () => {
  board = await freshBoard();
  routes.set('/items', () => withCursor('E10', [item(), item({ id: 'I2', title: 'Paint fence' })]));
  await startLive(board);
  await wait(1000);
});
afterEach(() => tearDown(board));

describe('a card refetch that never answers', () => {
  it('holds later changes up for the wait at most, and its own card is asked about again', async () => {
    let first = true;
    routes.set('/items', (_, q) => {
      if (first) return (first = false), never();
      return withCursor('E30', q.get('ids')!.split(',').map((id) => item({ id, title: `Newest ${id}` })));
    });
    assigned('E20', 'I1');
    await wait(100);
    assigned('E21', 'I2');
    await wait(SILENCE_MS - 1000);
    expect(asked()).toEqual([['I1']]); // one request at a time, as on any slow link
    await wait(1000);
    expect(board.items.I2.title).toBe('Newest I2');
    expect(board.conn).toBe('live');
    await wait(2000);
    expect(board.items.I1.title).toBe('Newest I1');
    expect(asked()).toEqual([['I1'], ['I2'], ['I1']]);
    await wait(120_000);
    expect(asked()).toHaveLength(3); // answered: nothing asks on
  });

  it('is waited for as long as its answer keeps coming', async () => {
    let pieces!: ReadableStreamDefaultController<Uint8Array>;
    routes.set('/items', () => new Response(new ReadableStream<Uint8Array>({ start: (c) => void (pieces = c) })));
    assigned('E20', 'I1');
    await wait(100);
    const body = JSON.stringify([item({ title: 'Came slowly' })]);
    for (let at = 0; at < body.length; at += 100) {
      pieces.enqueue(new TextEncoder().encode(body.slice(at, at + 100)));
      await wait(SILENCE_MS - 1000);
    }
    expect(asked()).toHaveLength(1);
    pieces.close();
    await wait(10);
    expect(board.items.I1.title).toBe('Came slowly');
    expect(asked()).toHaveLength(1);
  });

  it('a card asked about again and silent again does not stop the others', async () => {
    routes.set('/items', (_, q) => (q.get('ids') === 'I1' ? never() : withCursor('E30', [item({ id: 'I2', title: 'Newest' })])));
    assigned('E20', 'I1');
    await wait(SILENCE_MS + 3000); // the second try is out
    expect(asked()).toEqual([['I1'], ['I1']]);
    assigned('E21', 'I2');
    await wait(100);
    expect(board.items.I2.title).toBe('Newest');
  });
});

describe('the open card', () => {
  it('is read again when its refresh never answers, and shows the change that came meanwhile', async () => {
    routes.set('/items/I1', () => DETAIL);
    await board.open('I1');
    routes.set('/items/I1', never);
    FakeEventSource.last.emit(ev({ id: 'E20', type: 'item.commented', after: {} }));
    await wait(100);
    routes.set('/items/I1', () => ({ ...DETAIL, title: 'Newest' }));
    FakeEventSource.last.emit(ev({ id: 'E21', type: 'item.commented', after: {} }));
    await wait(SILENCE_MS);
    expect(board.detail?.title).toBe('Newest');
  });

  it('is read again without another change to call for it, waiting longer each time', async () => {
    routes.set('/items/I1', () => DETAIL);
    await board.open('I1');
    const before = count('/items/I1');
    routes.set('/items/I1', () => {
      throw new TypeError('Failed to fetch');
    });
    FakeEventSource.last.emit(ev({ id: 'E20', type: 'item.commented', after: {} }));
    await wait(100);
    expect(count('/items/I1')).toBe(before + 1);
    await wait(2000);
    expect(count('/items/I1')).toBe(before + 2);
    await wait(3700);
    expect(count('/items/I1')).toBe(before + 2);
    routes.set('/items/I1', () => ({ ...DETAIL, title: 'Newest' }));
    await wait(500);
    expect(board.detail?.title).toBe('Newest');
    const done = count('/items/I1');
    await wait(120_000);
    expect(count('/items/I1')).toBe(done);
  });

  it('opens in the end when the first read never answers, unless it was closed', async () => {
    routes.set('/items/I1', never);
    void board.open('I1');
    await wait(SILENCE_MS);
    routes.set('/items/I1', () => DETAIL);
    await wait(2000);
    expect(board.detail?.id).toBe('I1');
    routes.set('/items/I1', never);
    void board.refreshDetail();
    await wait(SILENCE_MS);
    board.close();
    const before = calls.length;
    await wait(60_000);
    expect(calls.slice(before)).toEqual([]);
  });

  it('never goes back to an older answer that arrives after a newer one', async () => {
    routes.set('/items/I1', () => DETAIL);
    await board.open('I1');
    const late = deferred<unknown>();
    routes.set('/items/I1', () => late.promise);
    void board.refreshDetail();
    await settle();
    routes.set('/items/I1', () => ({ ...DETAIL, title: 'Newest' }));
    await board.refreshDetail();
    late.resolve({ ...DETAIL, title: 'Older' });
    await settle();
    expect(board.detail?.title).toBe('Newest');
  });
});

describe('the other reads a live board waits for', () => {
  it('reconnecting gets past a `/me` that never answers', async () => {
    routes.set('/me', never);
    FakeEventSource.last.fail();
    await wait(1000);
    expect(board.conn).toBe('reconnecting');
    const streams = FakeEventSource.all.length;
    routes.set('/me', () => ({ account: { id: 'A_alex', handle: 'alex' }, scopes: ['read'], prefs: {}, timezone: 'UTC' }));
    await wait(SILENCE_MS + 2500);
    expect(FakeEventSource.all.length).toBe(streams + 1);
  });

  it('the finished tasks behind a first load are asked for again', async () => {
    tearDown(board);
    board = await freshBoard();
    routes.set('/items', (_, q) => (q.has('closed') ? [item()] : never()));
    await startLive(board);
    expect(board.partial).toBe(true);
    await wait(LOAD_SILENCE_MS);
    routes.set('/items', () => [item(), item({ id: 'I3', title: 'Finished' })]);
    await wait(2000);
    expect(board.partial).toBe(false);
    expect(Object.keys(board.items)).toEqual(['I1', 'I3']);
  });

  it('pull to refresh does not keep live changes back for ever', async () => {
    routes.set('/views', never);
    void board.refresh();
    FakeEventSource.last.open();
    await settle();
    FakeEventSource.last.emit(ev({ id: 'E20', field: 'title', after: 'Meanwhile' }));
    await wait(100);
    routes.delete('/views');
    routes.set('/items', () => withCursor('E20', [item({ title: 'Meanwhile' })]));
    await wait(LOAD_SILENCE_MS + 1500);
    FakeEventSource.last.open();
    await wait(100);
    expect(board.items.I1.title).toBe('Meanwhile');
    FakeEventSource.last.emit(ev({ id: 'E21', field: 'title', after: 'And after' }));
    await wait(100);
    expect(board.items.I1.title).toBe('And after');
  });

  it.each([
    ['a list changed its statuses', () => ev({ id: 'E20', type: 'list.statuses_changed', item_id: null, subject_id: 'L1' }), '/items', LOAD_SILENCE_MS],
    ['a list was renamed', () => ev({ id: 'E20', type: 'list.updated', item_id: null, subject_id: 'L1', field: 'color' }), '/lists', SILENCE_MS],
    ['access changed', () => ev({ id: 'E20', type: 'account.role_changed', item_id: null, subject_id: 'A_alex' }), '/me', SILENCE_MS],
  ])('%s: the reload it needs is asked for again, once it is given up', async (_, event, path, silence) => {
    const answer = routes.get(path)!;
    const before = count(path);
    routes.set(path, never);
    FakeEventSource.last.emit(event());
    await wait(200);
    expect(count(path)).toBe(before + 1);
    routes.set(path, answer);
    await wait(silence + 2000);
    expect(count(path)).toBe(before + 2);
    await wait(120_000);
    expect(count(path)).toBe(before + 2);
  });

  it('asks for nothing more after signing out', async () => {
    for (const path of ['/items', '/lists', '/me', '/items/I1']) routes.set(path, never);
    void board.open('I1');
    assigned('E20', 'I1');
    FakeEventSource.last.emit(ev({ id: 'E21', type: 'account.role_changed', item_id: null, subject_id: 'A_alex' }));
    FakeEventSource.last.emit(ev({ id: 'E22', type: 'list.updated', item_id: null, subject_id: 'L1', field: 'color' }));
    await wait(SILENCE_MS + 500);
    board.signOut();
    const before = calls.length;
    await wait(300_000);
    expect(calls.slice(before)).toEqual([]);
  });
});
