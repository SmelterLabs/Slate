// @vitest-environment happy-dom
// A board that was away (docs/live-stream.md "Catching a board up"): the server names the cards
// that changed, the board fetches each once, one request at a time, and what the link cuts off is
// asked for again. Only `fetch` and `EventSource` are faked (board/testkit.ts).
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { ev, item } from './fixtures';
import type { SlateEvent } from './types';
import { FakeEventSource, ME, calls, deferred, freshBoard, routes, settle, startLive, tearDown, urls, withCursor, type Board } from './board/testkit';

let board: Board;

beforeEach(async () => {
  board = await freshBoard();
  routes.set('/items', () => withCursor('E10', [item(), item({ id: 'I2', title: 'Paint fence' })]));
  await startLive(board);
  FakeEventSource.last.emit(ev({ id: 'E10', field: 'priority', after: 'high' }));
  await vi.advanceTimersByTimeAsync(1000);
  await settle();
});
afterEach(() => tearDown(board));

const changed = (ids: string[] | null) =>
  FakeEventSource.last.emit({ type: 'items.changed', ids } as unknown as SlateEvent);
/** Drop the stream and open the next one, up to its headers. */
async function reconnect(wait = 1000) {
  FakeEventSource.last.fail();
  await vi.advanceTimersByTimeAsync(wait);
  await settle();
  FakeEventSource.last.open(false);
}
const ready = (cursor: string) => FakeEventSource.last.emitControl('ready', { cursor, generation: 'G1', reset: false });
const count = (path: string) => calls.filter((p) => p === path).length;
const asked = () => urls.filter((u) => u.includes('/items?ids=')).map((u) => new URL(u, 'http://x').searchParams.get('ids')!.split(','));

describe('catching up', () => {
  it('asks to be told by card only when it resumes', async () => {
    expect(FakeEventSource.last.url).not.toContain('coalesce');
    await reconnect();
    expect(FakeEventSource.last.url).toContain('since=E10');
    expect(FakeEventSource.last.url).toContain('coalesce=1');
  });

  it('fetches the named cards once, drops the ones that are gone, and reads the rest once', async () => {
    routes.set('/items', () => withCursor('E90', [item({ title: 'New title' })]));
    board.runRequested = { I1: 1 };
    const heard: string[] = [];
    board.onEvent((e) => heard.push(e.type));
    const before = { items: count('/items'), lists: count('/lists'), dots: count('/me/comment-dots') };
    await reconnect();
    changed(['I1', 'I2']);
    ready('E90');
    await vi.advanceTimersByTimeAsync(1000);
    await settle();
    expect(asked()).toEqual([['I1', 'I2']]);
    expect(board.items.I1.title).toBe('New title');
    expect(board.items.I2).toBeUndefined();
    expect(board.plainItems.map((i) => i.id)).toEqual(['I1']);
    expect(board.runRequested).toEqual({});
    expect(board.lastEventId).toBe('E90');
    expect(count('/items')).toBe(before.items + 1);
    expect(count('/lists')).toBe(before.lists + 1);
    expect(count('/me/comment-dots')).toBe(before.dots + 1);
    expect(heard).toEqual(['items.changed']);
  });

  it('a server that replays every event still works', async () => {
    await reconnect();
    FakeEventSource.last.emit(ev({ id: 'E20', field: 'title', after: 'Replayed' }));
    ready('E20');
    await vi.advanceTimersByTimeAsync(1000);
    expect(board.items.I1.title).toBe('Replayed');
    expect(asked()).toEqual([]);
  });

  it('fetches many cards 200 at a time, one request in flight', async () => {
    const answers = [deferred<unknown>(), deferred<unknown>(), deferred<unknown>()];
    let n = 0;
    routes.set('/items', () => answers[n++].promise);
    await reconnect();
    changed(Array.from({ length: 450 }, (_, i) => `C${i}`));
    ready('E90');
    await settle();
    expect(asked().map((ids) => ids.length)).toEqual([200]);
    answers[0].resolve([]);
    await settle();
    expect(asked().map((ids) => ids.length)).toEqual([200, 200]);
    answers[1].resolve([]);
    await settle();
    expect(asked().map((ids) => ids.length)).toEqual([200, 200, 50]);
  });

  it('the cards come first; then the rest once, however many lists changed too', async () => {
    const slow = deferred<unknown>();
    routes.set('/items', () => slow.promise);
    const lists = count('/lists');
    await reconnect();
    changed(['I1']);
    for (const n of [1, 2, 3]) {
      FakeEventSource.last.emit(ev({ id: `E2${n}`, type: 'list.updated', item_id: null, subject_id: 'L1', field: 'name', after: `Name ${n}` }));
      await vi.advanceTimersByTimeAsync(200);
    }
    ready('E90');
    await vi.advanceTimersByTimeAsync(500);
    expect(count('/lists')).toBe(lists);
    slow.resolve(withCursor('E90', [item()]));
    await vi.advanceTimersByTimeAsync(500);
    expect(count('/lists')).toBe(lists + 1);
  });

  it('changed access loads the board again', async () => {
    const seen = { ...ME, scopes: ['read'] };
    routes.set('/me', () => seen);
    routes.set('/items', () => withCursor('E90', [item({ id: 'I2', title: 'Still mine' })]));
    await reconnect();
    changed(null);
    ready('E90');
    await vi.advanceTimersByTimeAsync(1000);
    await settle();
    expect(Object.keys(board.items)).toEqual(['I2']);
    expect(board.me?.scopes).toEqual(['read']);
    expect(asked()).toEqual([]);
  });
});

describe('a link that keeps dropping', () => {
  it('asks again for the cards whose request the drop swallowed', async () => {
    routes.set('/items', () => new Promise(() => {})); // never answered: the link is dead
    await reconnect();
    changed(['I1']);
    ready('E90');
    await settle();
    routes.set('/items', () => withCursor('E91', [item({ title: 'At last' })]));
    await reconnect();
    expect(FakeEventSource.last.url).toContain('since=E90');
    ready('E90');
    await settle();
    expect(asked()).toEqual([['I1'], ['I1']]);
    expect(board.items.I1.title).toBe('At last');
  });

  it('asks for fewer cards at a time after a cut, and for many again once the link holds', async () => {
    const many = Array.from({ length: 200 }, (_, i) => `C${i}`);
    routes.set('/items', () => new Promise(() => {}));
    await reconnect();
    changed(many);
    ready('E90');
    await settle();
    await reconnect();
    ready('E90');
    await settle();
    expect(asked().map((ids) => ids.length)).toEqual([200, 100]);
    routes.set('/items', () => withCursor('E91', []));
    await reconnect();
    ready('E90');
    await vi.advanceTimersByTimeAsync(100);
    expect(asked().slice(2).map((ids) => ids.length)).toEqual([50, 50, 50, 50]);
    FakeEventSource.last.emitControl('heartbeat', { cursor: 'E90', generation: 'G1' });
    await reconnect();
    changed(many);
    ready('E92');
    await settle();
    expect(asked().at(-1)?.length).toBe(200);
  });

  it('reads the nav and the dots again until the link has held', async () => {
    await reconnect();
    changed(['I1']);
    ready('E90');
    await vi.advanceTimersByTimeAsync(500);
    const [lists, dots] = [count('/lists'), count('/me/comment-dots')];
    await reconnect();
    ready('E90');
    await vi.advanceTimersByTimeAsync(500);
    expect([count('/lists'), count('/me/comment-dots')]).toEqual([lists + 1, dots + 1]);
    FakeEventSource.last.emitControl('heartbeat', { cursor: 'E90', generation: 'G1' });
    await reconnect();
    ready('E90');
    await vi.advanceTimersByTimeAsync(500);
    expect([count('/lists'), count('/me/comment-dots')]).toEqual([lists + 1, dots + 1]);
  });

  it('a full reload the drop cut off is asked for again, however long the link had held', async () => {
    routes.set('/items', () => new Promise(() => {})); // still coming down when the link drops
    await reconnect();
    changed(null);
    ready('E90');
    await vi.advanceTimersByTimeAsync(500);
    FakeEventSource.last.emitControl('heartbeat', { cursor: 'E90', generation: 'G1' });
    routes.set('/items', () => withCursor('E91', [item({ id: 'I2', title: 'Still mine' })]));
    await reconnect();
    ready('E90');
    await vi.advanceTimersByTimeAsync(500);
    await settle();
    expect(Object.keys(board.items)).toEqual(['I2']);
    const before = count('/items');
    await reconnect();
    ready('E90');
    await vi.advanceTimersByTimeAsync(500);
    expect(count('/items')).toBe(before);
  });

  it('reads the open card again, whose request the drop may have cut off', async () => {
    const detail = { ...item(), subtasks: [], comments: [], events: [], checklists: [], attachments: [], watchers: [] };
    routes.set('/items/I1', () => new Promise(() => {}));
    void board.open('I1');
    await settle();
    routes.set('/items/I1', () => detail);
    await reconnect();
    ready('E90');
    await settle();
    expect(board.detail?.id).toBe('I1');
  });

  it('is told again when it drops before ready, and does not wait longer each time it got further', async () => {
    await reconnect();
    changed(['I1']);
    FakeEventSource.last.emit(ev({ id: 'E20', type: 'message.posted', item_id: null }));
    for (const id of ['E30', 'E40', 'E50']) {
      await reconnect(1000); // still one second, though `ready` never came
      expect(FakeEventSource.last.closed).toBe(false);
      FakeEventSource.last.emit(ev({ id, type: 'message.posted', item_id: null }));
    }
    await reconnect(1000);
    expect(FakeEventSource.last.url).toContain('since=E50');
  });
});

describe('a board still waiting for its finished tasks', () => {
  /** Open tasks up, the whole list asked for and not answered; then the link drops and returns. */
  async function halfLoaded() {
    tearDown(board);
    board = await freshBoard();
    const rest = [deferred<unknown>(), deferred<unknown>()];
    let n = 0;
    const open = () => withCursor('E10', [item(), item({ id: 'I2', title: 'Paint fence' })]);
    routes.set('/items', (_body, query) => {
      if (query.has('closed')) return open();
      if (query.has('ids')) return withCursor('E90', []); // I2 was deleted meanwhile
      return rest[n++].promise;
    });
    await startLive(board);
    expect(board.partial).toBe(true);
    await reconnect();
    changed(['I2']);
    await settle();
    return rest;
  }
  const whole = () => urls.filter((u) => u.endsWith('/items')).length;

  it('never lets an answer from before the drop bring a deleted card back', async () => {
    const rest = await halfLoaded();
    ready('E90');
    await settle();
    rest[0].resolve(withCursor('E10', [item(), item({ id: 'I2', title: 'Paint fence' })]));
    await settle();
    expect(Object.keys(board.items)).toEqual(['I1']);
    rest[1].resolve(withCursor('E91', [item(), item({ id: 'I3', title: 'Finished' })]));
    await settle();
    expect(Object.keys(board.items)).toEqual(['I1', 'I3']);
    expect(board.partial).toBe(false);
  });

  it('asks for them again once, when the named cards are in', async () => {
    await halfLoaded();
    const before = whole();
    ready('E90');
    await settle();
    expect(whole()).toBe(before + 1);
  });
});

describe('live changes on a slow link', () => {
  it('changes to the open card share the next fetch instead of each starting one', async () => {
    const detail = { ...item(), subtasks: [], comments: [], events: [], checklists: [], attachments: [], watchers: [] };
    routes.set('/items/I1', () => detail);
    await board.open('I1');
    const before = count('/items/I1');
    const slow = deferred<unknown>();
    routes.set('/items/I1', () => slow.promise);
    for (let n = 0; n < 40; n++) FakeEventSource.last.emit(ev({ id: `F${10 + n}`, type: 'item.commented', after: {} }));
    await vi.advanceTimersByTimeAsync(100);
    expect(count('/items/I1')).toBe(before + 1);
    routes.set('/items/I1', () => ({ ...detail, title: 'Newest' }));
    slow.resolve(detail);
    await vi.advanceTimersByTimeAsync(100);
    expect(count('/items/I1')).toBe(before + 2);
    expect(board.detail?.title).toBe('Newest');
  });

  it('a renamed tag is fetched for the cards that carry it', async () => {
    board.items.I2.tags = ['old'];
    FakeEventSource.last.emit(
      ev({ id: 'F10', type: 'tag.updated', item_id: null, subject_id: 'T1', field: 'name', before: 'old', after: 'new' }),
    );
    await vi.advanceTimersByTimeAsync(100);
    expect(asked()).toEqual([['I2']]);
  });
});
