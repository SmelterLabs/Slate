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
    expect(FakeEventSource.last.url).not.toContain('token=');
    FakeEventSource.last.open();
    await started;
    expect(calls[0]).toBe('/me');
    expect(board.ready).toBe(true);
    expect(board.items.I1.title).toBe('Fix gutter');
  });

  it('migrates a legacy slate_ token in localStorage before opening SSE without ?token=', async () => {
    const legacy = 'slate_cccc_test';
    board.token = legacy;
    localStorage.setItem('slate.token', legacy);
    routes.set('POST /session/exchange', () => ({ session_id: 's1' }));
    const started = board.start();
    await settle();
    expect(writes()).toEqual([{ method: 'POST', path: '/session/exchange', body: { token: legacy } }]);
    expect(board.token).toBe('@browser-session');
    expect(localStorage.getItem('slate.token')).toBe('@browser-session');
    expect(FakeEventSource.last.url).not.toContain('token=');
    FakeEventSource.last.open();
    await started;
    expect(board.ready).toBe(true);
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

    // Resolve remaining core reads while /agents, /accounts and /sections/S_priv/project are STILL pending
    listsDef.resolve([LIST]);
    itemsDef.resolve([item()]);
    viewsDef.resolve([]);
    favoritesDef.resolve([]);
    await started;

    // board.ready turns true without waiting for /agents, /accounts or /sections/S_priv/project
    expect(board.ready).toBe(true);
    // Buffered SSE events applied once in order before ready
    expect(seen.map((e) => e.id)).toEqual(['E1', 'E2']);
    expect(board.items.I1.title).toBe('Step 2');
    // Self account seeded synchronously before ready
    expect(board.accounts[ADMIN_ME.account.id]?.handle).toBe('alex');
    expect(board.accounts[EXTRA_ADMIN_ACCOUNT.id]).toBeUndefined();
    expect(board.sectionAgents.S_priv).toBeUndefined();

    // Resolving /accounts and /sections/S_priv/project updates accounts and sectionAgents reactively
    agentsDef.resolve([]);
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

  it('leaves nothing of one account for the next to sign in on the same page', async () => {
    routes.set('/me', () => ADMIN_ME);
    routes.set('/sections', () => [PRIVATE_SECTION]);
    await startLive();
    board.openId = 'T1';
    board.detail = { id: 'T1', title: 'Private task' } as typeof board.detail;
    board.signOut();
    expect([board.openId, board.detail, board.sections, board.lists, board.items, board.accounts]).toEqual([null, null, [], {}, {}, {}]);
    expect(board.plainItems).toEqual([]);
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

describe('the first load keeps one copy of the tasks', () => {
  it('copies each answer once for $state, with or without an edit in flight', async () => {
    routes.set('/items', () => Array.from({ length: 50 }, (_, i) => item({ id: `I${i}`, tags: ['a'] })));
    const copies = vi.spyOn(globalThis, 'structuredClone');
    await startLive();
    expect(board.plainItems).toHaveLength(50);
    expect(copies).toHaveBeenCalledTimes(2); // the open tasks, then all of them

    // The mirror and the live map never share an object.
    board.items.I1.tags.push('b');
    expect(board.plainItems.find((i) => i.id === 'I1')?.tags).toEqual(['a']);

    const saved = deferred<Failure>();
    routes.set('PATCH /items/I2', () => saved.promise);
    const move = board.moveToStatus('I2', LIST.statuses[1]);
    const shown = () => [board.items.I2, board.plainItems.find((i) => i.id === 'I2')].map((i) => i?.status?.id);
    copies.mockClear();
    // @ts-expect-error reloadEverything is protected: the reload a list change causes
    await board.reloadEverything();
    const tasksCopied = copies.mock.calls.flatMap(([v]) => v as Item | Item[]).filter((v) => v && typeof v === 'object' && 'list_id' in v);
    expect(tasksCopied).toHaveLength(50);
    expect(shown()).toEqual([LIST.statuses[1].id, LIST.statuses[1].id]);
    // Refused: what the server sent comes back.
    saved.resolve({ status: 409, body: { detail: 'no' } });
    await move;
    expect(shown()).toEqual([item().status?.id, item().status?.id]);
  });
});

describe('cards before the agents list arrives', () => {
  const BOT: Account = { id: 'A_bot', handle: 'my-agent', display_name: 'My Agent', kind: 'agent' };
  const OTHER_BOT: Account = { id: 'A_bot2', handle: 'other-agent', display_name: 'Other Agent', kind: 'agent' };
  const PERSON: Account = { id: 'A_two', handle: 'two', display_name: 'Two', kind: 'person' };
  const entry = (account: Account): AgentEntry => ({
    account: { ...account, owner_account_id: null } as AgentEntry['account'], last_seen_at: null, last_seen_via: null, online: false, live_streams: 0,
    working: [], open_assigned: 0, events_24h: 0, last_event_at: null, throttled: 0,
  });
  const flag = (state: 'working' | 'review') => ({ state, by: BOT.id, at: new Date().toISOString() });
  const LATE = '2020-01-01T00:00:00Z';
  let roster: ReturnType<typeof deferred<AgentEntry[] | Failure>>;

  beforeEach(() => {
    roster = deferred();
    routes.set('/agents', () => roster.promise);
    routes.set('/items', () => [
      item({ id: 'working', assignees: [BOT], agent: flag('working') }),
      item({ id: 'due', assignees: [BOT], due_at: LATE }),
      item({ id: 'by-person', created_by: PERSON.id, agent: flag('review') }),
      item({ id: 'by-agent', created_by: OTHER_BOT.id, agent: flag('review') }),
      item({ id: 'asked', created_by: PERSON.id, open_asks: [ME.account.id] }),
    ]);
  });
  const needs = () => board.needsMe.map((a) => a.item.id).sort();

  it('shows them with the names on them, and claims nothing it cannot know yet', async () => {
    await startLive();
    expect(board.ready).toBe(true);
    expect(board.accounts[BOT.id].display_name).toBe('My Agent');
    expect(board.items.working.agent?.state).toBe('working');
    // Who filed these two is unknown: neither is called the viewer's. What names the viewer is.
    expect(needs()).toEqual(['asked']);
    expect(board.needFor(board.items['by-person'])).toBeNull();
    expect(board.pickup(board.items.due)).toBeNull();
    // Its card holds room for what the list may say, once it is known that a runner wakes the agent.
    expect(board.pickupToCome(board.items.due)).toBeNull();
    board.accounts[BOT.id] = { ...BOT, wake: 'push' };
    expect(board.pickupToCome(board.items.due)).toBe('No live connection seen for My Agent. Check agent status.');
    expect(board.pickupToCome(board.items.working)).toBeNull();
    board.accounts[BOT.id] = { ...BOT, wake: 'pull' };
    expect(board.pickupToCome(board.items.due)).toBeNull();
    board.accounts[BOT.id] = BOT;

    // Half a minute later nothing has changed; a press of Run now still says it is waiting.
    await vi.advanceTimersByTimeAsync(30_000);
    expect(board.stalled).toBe(false);
    expect(needs()).toEqual(['asked']);
    board.runRequested.due = Date.now();
    expect(board.pickup(board.items.due)?.state).toBe('requested');
    delete board.runRequested.due;

    roster.resolve([BOT, OTHER_BOT, PERSON].map(entry));
    await settle();
    expect(needs()).toEqual(['asked', 'by-agent']);
    expect(board.accounts[PERSON.id].display_name).toBe('Two');
    expect(board.pickup(board.items.due)?.state).toBe('no-runner');
    expect(board.pickupToCome(board.items.due)).toBeNull();
  });

  it('a list that fails leaves the board up, says so once, and holds nothing back', async () => {
    await startLive();
    roster.resolve({ status: 500, body: { detail: 'roster down' } });
    await settle();
    expect(board.ready).toBe(true);
    expect(board.toast).toContain('roster down');
    expect(needs()).toEqual(['asked', 'by-agent', 'by-person']); // as when the list never named them
    expect(board.pickup(board.items.due)?.state).toBe('unclaimed');
  });

  it('a guest keeps the project role of a shared agent when the list lands', async () => {
    routes.set('/me', () => ({ ...ME, account: { ...ME.account, role: 'guest' } }));
    routes.set('/sections', () => [{ id: 'S1', name: 'Project', position: 0, private: true, project: true, archived_at: null }]);
    routes.set('/sections/S1/project', () => ({ participants: [{ ...OTHER_BOT, role: 'guest' }] }));
    await startLive();
    await settle();
    expect(board.pickable.map((a) => a.id)).toContain(OTHER_BOT.id);
    roster.resolve([entry(OTHER_BOT)]);
    await settle();
    expect(board.accounts[OTHER_BOT.id].role).toBe('guest');
    expect(board.pickable.map((a) => a.id)).toContain(OTHER_BOT.id);
    expect(calls).not.toContain('/accounts');
  });

  it('a list that lands after sign-out names no one', async () => {
    await startLive();
    board.signOut();
    roster.resolve([entry(BOT)]);
    await settle();
    expect(board.accounts).toEqual({});
  });

  it('live events meanwhile do not ask for the list again, unless they change it', async () => {
    await startLive();
    const asked = () => calls.filter((p) => p === '/agents').length;
    for (let i = 1; i <= 5; i++) {
      FakeEventSource.last.emit(ev({ id: `E${i}`, item_id: 'due', actor_id: OTHER_BOT.id, field: 'title', after: `t${i}` }));
      await vi.advanceTimersByTimeAsync(400);
    }
    expect(asked()).toBe(1);
    // A report does ask again, and the first answer is still used when it comes.
    FakeEventSource.last.emit(ev({ id: 'E6', type: 'item.reported', item_id: 'working', actor_id: BOT.id, after: { state: 'working' } }));
    const first = roster;
    roster = deferred();
    await vi.advanceTimersByTimeAsync(400);
    expect(asked()).toBe(2);
    first.resolve([entry(OTHER_BOT)]);
    await settle();
    expect(board.accounts[OTHER_BOT.id].display_name).toBe('Other Agent');
  });
});

describe('"Can\'t reach Slate"', () => {
  /** An answer whose body the test sends piece by piece. */
  function pieces() {
    let out!: ReadableStreamDefaultController<Uint8Array>;
    const body = new ReadableStream<Uint8Array>({ start: (c) => void (out = c) });
    return {
      answer: new Response(body, { headers: { 'Content-Type': 'application/json' } }),
      send: async (text: string) => {
        out.enqueue(new TextEncoder().encode(text));
        await vi.advanceTimersByTimeAsync(0);
      },
      end: () => out.close(),
      cut: () => out.error(new TypeError('network error')),
    };
  }
  const wait = (ms: number) => vi.advanceTimersByTimeAsync(ms);

  it('after eight seconds in which nothing came', async () => {
    void board.start();
    await wait(7_900);
    expect(board.stalled).toBe(false);
    await wait(200);
    expect(board.stalled).toBe(true);
    board.signOut();
    expect(board.stalled).toBe(false);
  });

  it('not while the tasks are still coming down, however long that takes', async () => {
    const tasks = pieces();
    routes.set('/items', () => tasks.answer);
    const started = startLive();
    await wait(0);
    await tasks.send('[');
    for (let i = 0; i < 6; i++) {
      await wait(7_000);
      expect(board.stalled).toBe(false);
      await tasks.send(`${i ? ',' : ''}${JSON.stringify(item({ id: `I${i}` }))}`);
    }
    // The line goes quiet mid-way: now it says so, and takes it back when data comes again.
    await wait(8_100);
    expect(board.stalled).toBe(true);
    await tasks.send(']');
    expect(board.stalled).toBe(false);
    tasks.end();
    await started;
    expect(board.ready).toBe(true);
    expect(Object.keys(board.items)).toHaveLength(6);
    await wait(20_000);
    expect(board.stalled).toBe(false);
  });

  it('a server that answers /me and refuses the tasks on every retry is not reached', async () => {
    const me = () => new Response(JSON.stringify(ME));
    routes.set('/me', me);
    routes.set('/items', () => ({ status: 503, body: { detail: 'busy' } }));
    await startLive();
    const said: boolean[] = [];
    for (let i = 0; i < 40; i++) {
      await wait(1_000);
      if (!FakeEventSource.last.closed) FakeEventSource.last.open();
      said.push(board.stalled);
    }
    expect(said.indexOf(true)).toBeLessThanOrEqual(9);
    expect(said.slice(said.indexOf(true))).not.toContain(false); // it does not blink with each retry
    const tasks = pieces();
    routes.set('/items', () => tasks.answer);
    for (let i = 0; i < 31 && !board.ready && board.stalled; i++) {
      await wait(1_000);
      if (!FakeEventSource.last.closed) FakeEventSource.last.open();
      if (tasks.answer.body?.locked) await tasks.send(' ');
    }
    expect(board.stalled).toBe(false); // the tasks are coming: back to the outline
  });

  it('a line cut mid-way through the tasks starts over', async () => {
    const tasks = pieces();
    routes.set('/items', () => tasks.answer);
    const started = startLive();
    await wait(0);
    await tasks.send('[{"id":');
    tasks.cut();
    await started;
    expect(board.ready).toBe(false);
    expect(board.conn).toBe('reconnecting');
    routes.set('/items', () => [item()]);
    await wait(2_000);
    FakeEventSource.last.open();
    await settle();
    expect(board.ready).toBe(true);
    expect(board.stalled).toBe(false);
  });
});
