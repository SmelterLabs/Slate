// @vitest-environment happy-dom
// The store's stream lifecycle (docs/board.md "Live stream and catch-up"): the stream opens
// first and buffers, the REST load follows, a failed start retries, and reloads coalesce.
// `fetch` and `EventSource` are the only things faked (board/testkit.ts); the api layer and the
// reducer are real.
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { LIST, ev, item } from './fixtures';
import type { Account, AgentEntry, Favorite, Item, List, Me, SavedView, Section, SlateEvent } from './types';
import {
  FakeEventSource,
  ME,
  calls,
  deferred,
  freshBoard,
  routes,
  settle,
  startLive as live,
  tearDown,
  writes,
  type Answer,
  type Board,
  type Failure,
} from './board/testkit';

let board: Board;

beforeEach(async () => {
  board = await freshBoard();
});
afterEach(() => tearDown(board));

const startLive = () => live(board);

describe('Also show', () => {
  const other = {
    ...LIST, id: 'L2', section_id: 'S2', name: 'Other',
    statuses: LIST.statuses.map((s) => ({ ...s, id: `other-${s.id}` })),
  };
  beforeEach(async () => {
    routes.set('/sections', () => ['S1', 'S2', 'S3'].map((id) => ({ id, name: id, archived_at: null })));
    routes.set('/lists', () => [LIST, other, { ...other, id: 'ref', section_id: 'S3', reference: true }]);
    routes.set('/items', () => [
      item(), item({ id: 'foreign', list_id: other.id, status: other.statuses[0], assignees: [ME.account] }),
      item({ id: 'unassigned', list_id: other.id }), item({ id: 'closed', list_id: other.id, status: other.statuses[2] }),
      item({ id: 'done-today', list_id: other.id, status: other.statuses[2], completed_at: new Date().toISOString() }),
    ]);
    await startLive();
    board.selection = { kind: 'list', id: LIST.id };
  });

  it('counts eligible open cards and removes empty entries without removing other lists', async () => {
    const keep = { sections: ['S3'], everyone: true };
    board.me!.prefs = { also_show: { L1: { sections: ['S2', 'missing'] }, L2: keep } };
    routes.set('PATCH /me/prefs', (body) => body);
    expect(board.ctx.alsoShow).toEqual({ sections: ['S2'], everyone: false });
    expect(board.alsoShowOptions(LIST.id).map(({ section, count }) => [section.id, count])).toEqual([['S2', 1]]);
    await board.setAlsoShow(LIST.id, { sections: ['S2'], everyone: true });
    // Everyone: both open cards and the one finished today (still on the board), not the older one.
    expect(board.alsoShowOptions(LIST.id)[0].count).toBe(3);
    await board.setAlsoShow(LIST.id, { sections: [], everyone: true });
    expect(writes().at(-1)?.body).toEqual({ also_show: { L2: keep } });
    await board.setAlsoShow('L2', { sections: [], everyone: true });
    expect(writes().at(-1)?.body).toEqual({ also_show: null });
  });

  it('maps a status drop to the card’s own list and refuses missing kinds', async () => {
    await board.applyDrop('foreign', { kind: 'status', status: LIST.statuses[0] });
    expect(writes()).toEqual([]);
    const active = other.statuses[1];
    routes.set('PATCH /items/foreign', () => item({ id: 'foreign', list_id: other.id, status: active }));
    await board.applyDrop('foreign', { kind: 'status', status: LIST.statuses[1] });
    expect(writes()).toEqual([{ method: 'PATCH', path: '/items/foreign', body: { status: active.id } }]);
    await board.applyDrop('foreign', { kind: 'status', status: { ...LIST.statuses[0], kind: 'cancelled' } });
    expect(board.toast).toContain('Other has no cancelled status');
    expect(writes()).toHaveLength(1);
  });

  it('restores the saved switches when the server refuses the change', async () => {
    board.me!.prefs = { also_show: { L1: { sections: ['S2'] } } };
    routes.set('PATCH /me/prefs', () => ({ status: 422, body: { detail: 'Could not save' } }));
    await board.setAlsoShow(LIST.id, { sections: [], everyone: false });
    expect(board.alsoShowFor(LIST.id)).toEqual({ sections: ['S2'], everyone: false });
    expect(board.toast).toContain('Could not save');
  });

  it('keeps the exact bulk status for local cards and uses its kind for brought-in cards', async () => {
    routes.set('POST /items/bulk', () => []);
    const status = LIST.statuses[1];
    await board.bulkStatus(['I1', 'foreign'], status);
    expect(writes().map(({ body }) => body)).toEqual([
      { ids: ['I1'], changes: { status: status.id } },
      { ids: ['foreign'], changes: { status_kind: status.kind } },
    ]);
  });

  it('never writes another list’s positions from the list page', async () => {
    await board.reposition([{ id: 'foreign', position: 2048 }]);
    expect(writes()).toEqual([]);
  });

  it('writes no positions at all when a reorder names a brought-in card', async () => {
    // A renumbering worked out over a group that mixes two lists (a brought-in card dragged
    // under manual order) must not move the page list's own cards either.
    await board.reposition([{ id: 'I1', position: 1024 }, { id: 'foreign', position: 2048 }]);
    expect(writes()).toEqual([]);
    routes.set('PATCH /items/I1', () => item({ position: 1024 }));
    await board.reposition([{ id: 'I1', position: 1024 }]);
    expect(writes()).toEqual([{ method: 'PATCH', path: '/items/I1', body: { position: 1024 } }]);
  });
});

describe('start', () => {
  it('waits for the stream to open before reading anything over REST', async () => {
    const started = board.start();
    await settle();
    expect(calls).toEqual([]);
    FakeEventSource.last.open();
    await started;
    expect(calls[0]).toBe('/me');
    expect(board.ready).toBe(true);
    expect(board.items.I1.title).toBe('Fix gutter');
  });

  it('retries a failed first load with backoff instead of staying blank until a reload', async () => {
    routes.set('/me', () => ({ status: 503, body: { detail: 'restarting' } }));
    await startLive();
    expect(board.ready).toBe(false);
    expect(board.toast).toContain('restarting');
    expect(board.conn).toBe('reconnecting');
    expect(FakeEventSource.last.closed).toBe(true); // the stream from the failed start is dropped

    routes.set('/me', () => ME);
    await vi.advanceTimersByTimeAsync(999);
    expect(FakeEventSource.all).toHaveLength(1);
    await vi.advanceTimersByTimeAsync(1);
    await settle(); // the retry checks /me first, then starts over with a new stream
    expect(FakeEventSource.all).toHaveLength(2);
    FakeEventSource.last.open();
    await vi.waitFor(() => expect(board.ready).toBe(true));
    expect(board.conn).toBe('live');
    expect(board.items.I1.title).toBe('Fix gutter');
    // Only the retry's stream buffers from here on.
    FakeEventSource.last.emit(ev({ field: 'title', after: 'Live' }));
    await vi.advanceTimersByTimeAsync(1);
    expect(board.items.I1.title).toBe('Live');
  });

  it('backs off 1 s, 2 s, 4 s while the load keeps failing, and signOut cancels the retry', async () => {
    routes.set('/items', () => ({ status: 500, body: {} }));
    await startLive();
    for (const wait of [1000, 2000, 4000]) {
      const before = FakeEventSource.all.length;
      await vi.advanceTimersByTimeAsync(wait - 1);
      await settle();
      expect(FakeEventSource.all).toHaveLength(before);
      await vi.advanceTimersByTimeAsync(1);
      await settle();
      expect(FakeEventSource.all).toHaveLength(before + 1);
      FakeEventSource.last.open();
      await settle();
      expect(board.ready).toBe(false);
    }
    const streams = FakeEventSource.all.length;
    const meCalls = calls.filter((p) => p === '/me').length;
    board.signOut();
    await vi.advanceTimersByTimeAsync(60_000);
    expect(FakeEventSource.all).toHaveLength(streams);
    expect(calls.filter((p) => p === '/me')).toHaveLength(meCalls);
  });

  it('a stream that fails before opening starts over, without a REST read in between', async () => {
    void board.start();
    FakeEventSource.last.fail();
    await settle();
    expect(calls).toEqual([]);
    expect(board.conn).toBe('reconnecting');
    await vi.advanceTimersByTimeAsync(1000);
    await settle();
    expect(FakeEventSource.all).toHaveLength(2);
    FakeEventSource.last.open();
    await vi.waitFor(() => expect(board.ready).toBe(true));
  });

  it('a stream the server refuses (a revoked token) signs out instead of retrying forever', async () => {
    routes.set('/me', () => ({ status: 401, body: {} }));
    void board.start();
    FakeEventSource.last.fail(); // EventSource reports a 401 as an error, never as open
    await vi.advanceTimersByTimeAsync(1000);
    await settle(); // the retry asks /me first
    expect(board.token).toBeNull();
    await vi.advanceTimersByTimeAsync(60_000);
    expect(FakeEventSource.all).toHaveLength(1);
  });

  it('coming back online while a start waits to retry starts over at once, not a bare stream', async () => {
    routes.set('/me', () => ({ status: 503, body: {} }));
    await startLive();
    expect(board.conn).toBe('reconnecting');
    routes.set('/me', () => ME);
    window.dispatchEvent(new Event('online'));
    await settle(); // the reconnect's /me check, then start()
    FakeEventSource.last.open();
    await vi.waitFor(() => expect(board.ready).toBe(true));
    expect(board.items.I1.title).toBe('Fix gutter');
  });

  it('a 401 signs out and does not retry', async () => {
    routes.set('/me', () => ({ status: 401, body: {} }));
    await startLive();
    expect(board.token).toBeNull();
    vi.advanceTimersByTime(60_000);
    expect(FakeEventSource.all).toHaveLength(1);
  });
});

describe('buffer', () => {
  it('applies events that arrived during the load exactly once, after it', async () => {
    const items = deferred<Item[]>();
    routes.set('/items', () => items.promise);
    const seen: SlateEvent[] = [];
    board.onEvent((e) => seen.push(e));
    const started = board.start();
    FakeEventSource.last.open();
    await settle(); // /me answered; /items still pending
    const renamed = ev({ field: 'title', before: 'Fix gutter', after: 'Fixed' });
    FakeEventSource.last.emit(renamed);
    FakeEventSource.last.emit(renamed); // the server's replay may repeat an id: dropped by cursor
    expect(seen).toEqual([]);
    expect(board.lastEventId).toBe(renamed.id);
    items.resolve([item()]);
    await started;
    expect(board.ready).toBe(true);
    expect(seen).toEqual([renamed]);
    expect(board.items.I1.title).toBe('Fixed');
    // Live now: the next event is applied straight away, not buffered.
    FakeEventSource.last.emit(ev({ field: 'title', after: 'Live' }));
    await vi.advanceTimersByTimeAsync(1);
    expect(seen).toHaveLength(2);
    expect(board.items.I1.title).toBe('Live');
  });
});

describe('refresh', () => {
  it('a pull to refresh whose load fails starts over, so events buffered during it are not lost', async () => {
    await startLive();
    expect(board.ready).toBe(true);
    const items = deferred<Item[] | Failure>();
    routes.set('/items', () => items.promise);
    const refreshed = board.refresh();
    FakeEventSource.last.open();
    await settle(); // /me answered; /items pending
    const renamed = ev({ field: 'title', before: 'Fix gutter', after: 'Fixed' });
    FakeEventSource.last.emit(renamed); // buffered, and the cursor moves past it
    items.resolve({ status: 502, body: { detail: 'bad gateway' } });
    await refreshed;
    expect(board.conn).toBe('reconnecting');

    // What the server holds now; only a full load (not a resumed stream) brings it in.
    routes.set('/items', () => [item({ title: 'Fixed' })]);
    await vi.advanceTimersByTimeAsync(1000);
    await settle();
    expect(FakeEventSource.last.url).not.toContain('since=');
    FakeEventSource.last.open();
    await vi.waitFor(() => expect(board.items.I1.title).toBe('Fixed'));
  });
});

describe('reload', () => {
  it('coalesces a burst of events that each ask for a full reload into one', async () => {
    await startLive();
    const loads = () => calls.filter((p) => p === '/lists').length;
    expect(loads()).toBe(1);
    for (let i = 0; i < 3; i++) FakeEventSource.last.emit(ev({ type: 'list.statuses_changed', item_id: null, subject_id: 'L1' }));
    await vi.advanceTimersByTimeAsync(1); // the drain applies the batch
    expect(loads()).toBe(1);
    await vi.advanceTimersByTimeAsync(100);
    expect(loads()).toBe(2);
    await vi.advanceTimersByTimeAsync(1000);
    expect(loads()).toBe(2);
  });

  it('an older load that answers late never overwrites a newer one', async () => {
    await startLive();
    const slow = deferred<Item[]>();
    let answers: (() => Answer)[] = [() => slow.promise, () => [item({ title: 'Newer' })]];
    routes.set('/items', () => (answers.shift() ?? (() => []))());
    FakeEventSource.last.emit(ev({ type: 'list.unarchived', item_id: null, subject_id: 'L1' }));
    await vi.advanceTimersByTimeAsync(101); // the reload is under way, waiting on /items
    const refreshed = board.refresh(); // pull to refresh: a second full load behind a new stream
    FakeEventSource.last.open();
    await refreshed;
    expect(board.items.I1.title).toBe('Newer');
    slow.resolve([item({ title: 'Older' })]);
    await settle();
    expect(board.items.I1.title).toBe('Newer');
    answers = [];
  });
});

describe('parallel startup and progressive accounts', () => {
  const ADMIN_ME: Me = { ...ME, scopes: ['read', 'write', 'admin'] };
  const PRIVATE_SECTION: Section = {
    id: 'S_priv',
    slug: 'secret-project',
    name: 'Secret Project',
    position: 0,
    audience: 'work',
    color: null,
    private: true,
    project: true,
    archived_at: null,
    created_at: '2026-01-01T00:00:00Z',
  };
  const PROJECT_AGENT: Account = {
    id: 'A_proj',
    handle: 'my-agent',
    display_name: 'My Agent',
    kind: 'agent',
  };
  const EXTRA_ADMIN_ACCOUNT: Account = {
    id: 'A_other',
    handle: 'other-person',
    display_name: 'Other Person',
    kind: 'person',
  };

  it('runs /me and all six core reads concurrently after SSE onopen, does not block ready on accounts or projects, and replays buffered events in order', async () => {
    const meDef = deferred<Me>();
    const sectionsDef = deferred<Section[]>();
    const listsDef = deferred<List[]>();
    const itemsDef = deferred<Item[]>();
    const viewsDef = deferred<SavedView[]>();
    const favoritesDef = deferred<Favorite[]>();
    const agentsDef = deferred<AgentEntry[]>();
    const accountsDef = deferred<Account[]>();
    const projectDef = deferred<{ participants: Account[] }>();

    routes.set('/me', () => meDef.promise);
    routes.set('/sections', () => sectionsDef.promise);
    routes.set('/lists', () => listsDef.promise);
    routes.set('/items', () => itemsDef.promise);
    routes.set('/views', () => viewsDef.promise);
    routes.set('/favorites', () => favoritesDef.promise);
    routes.set('/agents', () => agentsDef.promise);
    routes.set('/accounts', () => accountsDef.promise);
    routes.set('/sections/S_priv/project', () => projectDef.promise);

    const seen: SlateEvent[] = [];
    board.onEvent((e) => seen.push(e));

    const started = board.start();
    await settle();
    // Zero REST requests before EventSource.onopen
    expect(calls).toEqual([]);

    FakeEventSource.last.open();
    await settle();

    // /me and all six core endpoints are in flight concurrently before any resolves
    expect(calls).toEqual(
      expect.arrayContaining(['/me', '/sections', '/lists', '/items', '/views', '/favorites', '/agents']),
    );
    expect(calls).not.toContain('/accounts');
    expect(calls).not.toContain('/sections/S_priv/project');
    expect(board.ready).toBe(false);

    // Emit two buffered SSE events during the parallel load (with a duplicate id)
    const ev1 = ev({ id: 'E1', field: 'title', before: 'Fix gutter', after: 'Step 1' });
    const ev2 = ev({ id: 'E2', field: 'title', before: 'Step 1', after: 'Step 2' });
    FakeEventSource.last.emit(ev1);
    FakeEventSource.last.emit(ev1); // duplicate cursor dropped
    FakeEventSource.last.emit(ev2);
    expect(seen).toEqual([]);

    // Resolving /me with admin scope starts /accounts immediately while /items is still pending
    meDef.resolve(ADMIN_ME);
    await settle();
    expect(board.me?.account.id).toBe(ADMIN_ME.account.id);
    expect(board.authenticated).toBe(true);
    expect(calls).toContain('/accounts');
    expect(board.ready).toBe(false);

    // Resolving /sections starts /sections/S_priv/project in the background while /items is still pending
    sectionsDef.resolve([PRIVATE_SECTION]);
    await settle();
    expect(calls).toContain('/sections/S_priv/project');
    expect(board.ready).toBe(false);

    // Resolve remaining core reads while /accounts and /sections/S_priv/project are STILL pending
    listsDef.resolve([LIST]);
    itemsDef.resolve([item()]);
    viewsDef.resolve([]);
    favoritesDef.resolve([]);
    agentsDef.resolve([]);
    await started;

    // board.ready turns true without waiting for /accounts or /sections/S_priv/project
    expect(board.ready).toBe(true);
    // Buffered SSE events applied once in order before ready
    expect(seen.map((e) => e.id)).toEqual(['E1', 'E2']);
    expect(board.items.I1.title).toBe('Step 2');
    // Self account seeded synchronously before ready
    expect(board.accounts[ADMIN_ME.account.id]?.handle).toBe('alex');
    expect(board.accounts[EXTRA_ADMIN_ACCOUNT.id]).toBeUndefined();
    expect(board.sectionAgents.S_priv).toBeUndefined();

    // Resolving /accounts and /sections/S_priv/project updates accounts and sectionAgents reactively
    accountsDef.resolve([ADMIN_ME.account, EXTRA_ADMIN_ACCOUNT]);
    projectDef.resolve({ participants: [PROJECT_AGENT] });
    await settle();
    expect(board.accounts[EXTRA_ADMIN_ACCOUNT.id]?.display_name).toBe('Other Person');
    expect(board.accounts[PROJECT_AGENT.id]?.handle).toBe('my-agent');
    expect(board.sectionAgents.S_priv?.map((a) => a.handle)).toEqual(['my-agent']);
  });

  it('bounds background private project participant fetches to 4 concurrent requests', async () => {
    const privateSections: Section[] = Array.from({ length: 10 }, (_, idx) => ({
      id: `S_${idx}`,
      slug: `project-${idx}`,
      name: `Project ${idx}`,
      position: idx,
      audience: 'work',
      color: null,
      private: true,
      project: true,
      archived_at: null,
      created_at: '2026-01-01T00:00:00Z',
    }));
    routes.set('/sections', () => privateSections);

    let inFlight = 0;
    let maxInFlight = 0;
    const pending: Array<{ id: string; def: ReturnType<typeof deferred<{ participants: Account[] }>> }> = [];
    for (const s of privateSections) {
      routes.set(`/sections/${s.id}/project`, () => {
        inFlight++;
        maxInFlight = Math.max(maxInFlight, inFlight);
        const def = deferred<{ participants: Account[] }>();
        pending.push({ id: s.id, def });
        return def.promise.finally(() => {
          inFlight--;
        });
      });
    }

    await startLive();
    expect(board.ready).toBe(true);
    await settle();
    expect(inFlight).toBe(4);
    expect(maxInFlight).toBe(4);

    // Drain all 10 project fetches in batches
    while (pending.length) {
      const batch = pending.splice(0, pending.length);
      for (const { id, def } of batch) {
        def.resolve({
          participants: [{ id: `A_${id}`, handle: `agent-${id}`, display_name: `Agent ${id}`, kind: 'agent' }],
        });
      }
      await settle();
    }
    expect(maxInFlight).toBe(4);
    expect(Object.keys(board.sectionAgents)).toHaveLength(10);
  });

  it('never calls /accounts for non-admin tokens and signs out without retrying on 401 from parallel core reads', async () => {
    await startLive();
    await settle();
    expect(calls).not.toContain('/accounts');

    // A 401 on a parallel core read (while /me succeeds) signs out without retrying
    board = await freshBoard();
    routes.set('/items', () => ({ status: 401, body: { detail: 'unauthorized' } }));
    await startLive();
    expect(board.token).toBeNull();
    expect(board.authenticated).toBe(false);
    expect(board.ready).toBe(false);
    await vi.advanceTimersByTimeAsync(60_000);
    expect(FakeEventSource.all).toHaveLength(1);
  });

  it('discards stale background /accounts and project participant responses after signOut', async () => {
    const accountsDef = deferred<Account[]>();
    const projectDef = deferred<{ participants: Account[] }>();
    routes.set('/me', () => ADMIN_ME);
    routes.set('/sections', () => [PRIVATE_SECTION]);
    routes.set('/accounts', () => accountsDef.promise);
    routes.set('/sections/S_priv/project', () => projectDef.promise);

    await startLive();
    expect(board.ready).toBe(true);

    board.signOut();
    accountsDef.resolve([EXTRA_ADMIN_ACCOUNT]);
    projectDef.resolve({ participants: [PROJECT_AGENT] });
    await settle();
    expect(board.accounts[EXTRA_ADMIN_ACCOUNT.id]).toBeUndefined();
    expect(board.sectionAgents.S_priv).toBeUndefined();
  });

  it('starts inbox, docs, and chat once board.me is set (before /items finishes) and delivers buffered events to all three', async () => {
    const { inbox } = await import('./inbox.svelte');
    const { docs } = await import('./docs.svelte');
    const { chat } = await import('./chat.svelte');

    const meDef = deferred<Me>();
    const itemsDef = deferred<Item[]>();
    routes.set('/me', () => meDef.promise);
    routes.set('/items', () => itemsDef.promise);
    routes.set('/inbox', () => []);
    routes.set('/docs', () => []);
    routes.set('/channels', () => []);

    const docsStop = vi.spyOn(docs, 'stop');

    try {
      const started = board.start();
      FakeEventSource.last.open();
      await settle();

      // Before /me resolves, board is not yet authenticated
      expect(board.me).toBeNull();
      expect(board.authenticated).toBe(false);

      // Emit buffered events for inbox, docs, and chat while /items is still pending
      FakeEventSource.last.emit(ev({ id: 'E_doc', type: 'doc.created', item_id: null, subject_id: 'D1', actor_id: 'A_other' }));
      FakeEventSource.last.emit(ev({ id: 'E_msg', type: 'message.posted', item_id: null, subject_id: 'M1', actor_id: 'A_other', after: { channel: 'general' } }));

      // Resolve /me while /items is still pending
      meDef.resolve(ME);
      await settle();

      expect(board.me?.account.id).toBe(ME.account.id);
      expect(board.authenticated).toBe(true);
      expect(board.ready).toBe(false);

      // Start secondary stores as App.svelte's board.authenticated effects do
      inbox.start();
      docs.start();
      chat.start();
      await settle();

      expect(calls).toEqual(expect.arrayContaining(['/inbox', '/docs', '/channels']));

      // Calling docs.start() again with the same loaded account keeps the account without calling stop()
      docsStop.mockClear();
      docs.start();
      expect(docsStop).not.toHaveBeenCalled();

      // Now resolve /items so #buffer drains; buffered events should trigger refreshes in all three stores
      const inboxBefore = calls.filter((p) => p === '/inbox').length;
      const docsBefore = calls.filter((p) => p === '/docs').length;
      const channelsBefore = calls.filter((p) => p === '/channels').length;
      itemsDef.resolve([item()]);
      await started;
      expect(board.ready).toBe(true);

      // Advance debounce timers for inbox (600ms), docs (150ms), chat (300ms)
      await vi.advanceTimersByTimeAsync(700);
      await settle();
      expect(calls.filter((p) => p === '/inbox').length).toBeGreaterThan(inboxBefore);
      expect(calls.filter((p) => p === '/docs').length).toBeGreaterThan(docsBefore);
      expect(calls.filter((p) => p === '/channels').length).toBeGreaterThan(channelsBefore);
    } finally {
      inbox.stop();
      docs.stop();
      chat.stop();
    }
  });
});

describe('SSE ready/heartbeat watchdog, jittered reconnect, and stale cursor reset', () => {
  it('resets the stall watchdog on heartbeat frames and drops a half-open stalled stream', async () => {
    await startLive();
    const first = FakeEventSource.last;
    first.emitControl('ready', {
      cursor: 'E1',
      head: 'E1',
      generation: 'G1',
      stale: false,
      ping_seconds: 15,
    });
    expect(board.conn).toBe('live');
    expect(board.lastEventId).toBe('E1');

    // Heartbeat within the stall window keeps the connection alive.
    await vi.advanceTimersByTimeAsync(30_000);
    first.emitControl('heartbeat', { cursor: 'E1', at: '2026-01-01T00:00:30Z' });
    expect(board.conn).toBe('live');
    expect(first.closed).toBe(false);

    // Silence past the stall window (15s * 2.5 = 37.5s) drops the half-open stream and reconnects.
    await vi.advanceTimersByTimeAsync(37_500);
    expect(first.closed).toBe(true);
    expect(board.conn).toBe('reconnecting');

    await vi.advanceTimersByTimeAsync(1000);
    await settle();
    expect(FakeEventSource.all.length).toBeGreaterThan(1);
    expect(FakeEventSource.last.url).toContain('since=E1');
  });

  it('adds bounded jitter to reconnect backoff delays', async () => {
    await startLive();
    vi.spyOn(Math, 'random').mockReturnValue(0.8);
    FakeEventSource.last.fail();
    expect(board.conn).toBe('reconnecting');
    const before = FakeEventSource.all.length;

    // Base 1000ms + floor(0.8 * 250) = 1200ms: not yet at 1000ms, fires at 1200ms.
    await vi.advanceTimersByTimeAsync(1199);
    await settle();
    expect(FakeEventSource.all).toHaveLength(before);
    await vi.advanceTimersByTimeAsync(1);
    await settle();
    expect(FakeEventSource.all).toHaveLength(before + 1);
  });

  it('resets cursor and performs a full reload when ready reports a stale cursor or restored DB generation', async () => {
    await startLive();
    FakeEventSource.last.emitControl('ready', {
      cursor: 'E9',
      head: 'E9',
      generation: 'G1',
      stale: false,
      ping_seconds: 15,
    });
    expect(board.lastEventId).toBe('E9');

    // Drop and reconnect; server reports stale=true from a restored older backup.
    FakeEventSource.last.fail();
    await vi.advanceTimersByTimeAsync(1000);
    await settle();
    routes.set('/items', () => [item({ title: 'Restored backup' })]);
    FakeEventSource.last.open();
    FakeEventSource.last.emitControl('ready', {
      cursor: 'E2',
      head: 'E2',
      generation: 'G1',
      stale: true,
      ping_seconds: 15,
    });
    await settle();

    // Board opened a fresh stream without `since=` and reloaded the restored snapshot.
    expect(FakeEventSource.last.url).not.toContain('since=');
    FakeEventSource.last.open();
    await vi.waitFor(() => expect(board.items.I1.title).toBe('Restored backup'));
  });
});

describe('snapshot-bound cursor replay and per-field optimistic layer', () => {
  it('replays newer SSE events over a slower loadAll and refetchItems snapshot using X-Slate-Cursor', async () => {
    await startLive();
    const slowReload = deferred<{ body: Item[]; headers: Record<string, string> }>();
    routes.set('/items', () => slowReload.promise);

    // Trigger a live full reload; while in flight, SSE event E5 renames I1.
    FakeEventSource.last.emit(ev({ id: 'E3', type: 'list.statuses_changed', item_id: null, subject_id: 'L1' }));
    await vi.advanceTimersByTimeAsync(101);
    FakeEventSource.last.emit(ev({ id: 'E5', field: 'title', before: 'Fix gutter', after: 'Live Title' }));
    await vi.advanceTimersByTimeAsync(1);
    expect(board.items.I1.title).toBe('Live Title');

    // Snapshot from cursor E4 arrives after E5: E5 must be replayed on top so Live Title stays.
    slowReload.resolve({ body: [item({ title: 'Old Snapshot' })], headers: { 'X-Slate-Cursor': 'E4' } });
    await settle();
    expect(board.items.I1.title).toBe('Live Title');

    // Same for targeted refetchItems: E7 arrives while refetch (cursor E6) is in flight.
    const slowRefetch = deferred<{ body: Item[]; headers: Record<string, string> }>();
    routes.set('/items', () => slowRefetch.promise);
    const refetching = board.refetchItems(['I1']);
    FakeEventSource.last.emit(ev({ id: 'E7', field: 'title', before: 'Live Title', after: 'Even Newer' }));
    await vi.advanceTimersByTimeAsync(1);
    slowRefetch.resolve({ body: [item({ title: 'Stale Refetch' })], headers: { 'X-Slate-Cursor': 'E6' } });
    await refetching;
    expect(board.items.I1.title).toBe('Even Newer');
  });

  it('failed optimistic drag never overwrites another tab committed edit', async () => {
    await startLive();
    const pendingPatch = deferred<Failure>();
    routes.set('PATCH /items/I1', () => pendingPatch.promise);

    // Tab 1 drags I1 to Doing (optimistic).
    const drag = board.moveToStatus('I1', LIST.statuses[1]);
    expect(board.items.I1.status?.id).toBe(LIST.statuses[1].id);

    // While Tab 1's drag is in flight, Tab 2 commits Done + a new title over SSE.
    FakeEventSource.last.emit(
      ev({ id: 'E10', type: 'item.status_changed', field: 'status_id', after: LIST.statuses[2].id }),
    );
    FakeEventSource.last.emit(ev({ id: 'E11', field: 'title', before: 'Fix gutter', after: 'Tab 2 Title' }));
    await vi.advanceTimersByTimeAsync(1);
    // Tab 2's committed status and title supersede the stale in-flight overlay immediately.
    expect(board.items.I1.status?.id).toBe(LIST.statuses[2].id);
    expect(board.items.I1.title).toBe('Tab 2 Title');

    // Tab 1's drag fails: it must NOT revert to old To do; Tab 2's committed Done + title stay.
    pendingPatch.resolve({ status: 409, body: { detail: 'conflict' } });
    await drag;
    expect(board.items.I1.status?.id).toBe(LIST.statuses[2].id);
    expect(board.items.I1.title).toBe('Tab 2 Title');
  });

  it('ignores reversed PATCH responses so an older slow response never clobbers a newer write', async () => {
    await startLive();
    const first = deferred<Item>();
    const second = deferred<Item>();
    let n = 0;
    routes.set('PATCH /items/I1', () => (++n === 1 ? first.promise : second.promise));

    const p1 = board.update('I1', { title: 'First' });
    const p2 = board.update('I1', { title: 'Second' });

    // Second write finishes first; first write finishes late with stale title.
    second.resolve(item({ title: 'Second' }));
    await p2;
    expect(board.items.I1.title).toBe('Second');

    first.resolve(item({ title: 'First' }));
    await p1;
    expect(board.items.I1.title).toBe('Second');
  });

  it('preserves concurrent cross-field PATCHes when responses arrive out of order', async () => {
    await startLive();
    const titleReq = deferred<Item>();
    const prioReq = deferred<Item>();
    routes.set('PATCH /items/I1', (body) =>
      'title' in (body as Record<string, unknown>) ? titleReq.promise : prioReq.promise,
    );

    const pTitle = board.update('I1', { title: 'Renamed' });
    const pPrio = board.update('I1', { priority: 'high' });

    prioReq.resolve(item({ title: 'Fix gutter', priority: 'high' }));
    await pPrio;
    expect(board.items.I1.priority).toBe('high');

    titleReq.resolve(item({ title: 'Renamed', priority: 'normal' }));
    await pTitle;
    expect(board.items.I1.title).toBe('Renamed');
    expect(board.items.I1.priority).toBe('high');
  });

  it('refetches and reports accurately on partial multi-batch reorder failure', async () => {
    const many = Array.from({ length: 120 }, (_, i) => item({ id: `I_${i}`, position: i * 1024 }));
    routes.set('/items', () => many);
    await startLive();
    board.selection = { kind: 'list', id: LIST.id };

    let batchCalls = 0;
    routes.set('POST /batch', () => {
      batchCalls++;
      if (batchCalls === 1) return { results: [] };
      return { status: 500, body: { detail: 'second batch failed' } };
    });
    const refetched = many.map((it, i) => ({ ...it, position: i < 100 ? (i + 1) * 512 : it.position }));
    routes.set('/items', () => refetched);

    const moves = many.map((it, i) => ({ id: it.id, position: (i + 1) * 512 }));
    const ok = await board.reposition(moves);
    await settle();

    expect(ok).toBe(false);
    expect(batchCalls).toBe(2);
    expect(board.toast).toContain('Partially reordered (100 of 120 saved)');
    expect(calls.filter((p) => p === '/items').length).toBeGreaterThanOrEqual(2);
    expect(board.items.I_0.position).toBe(512);
    expect(board.items.I_110.position).toBe(110 * 1024);
  });
});
