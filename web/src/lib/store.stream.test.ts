// @vitest-environment happy-dom
// The live stream once the board is up (docs/live-stream.md): a dropped stream resumes from its
// cursor with backoff, the browser's offline and online events drive it, and what an event
// cannot supply is fetched again in one batch. Only `fetch` and `EventSource` are faked
// (board/testkit.ts).
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { ev, item } from './fixtures';
import { STREAM_READY_TIMEOUT_MS, STREAM_STALL_MS } from './board/events';
import { FakeEventSource, ME, calls, deferred, freshBoard, requests, routes, settle, startLive, tearDown, withCursor, type Board } from './board/testkit';

let board: Board;

beforeEach(async () => {
  board = await freshBoard();
  routes.set('/items', () => [item(), item({ id: 'I2', title: 'Paint fence' })]);
  await startLive(board);
  await settle();
});
afterEach(() => tearDown(board));

const emit = async (...events: ReturnType<typeof ev>[]) => {
  for (const e of events) FakeEventSource.last.emit(e);
  await vi.advanceTimersByTimeAsync(1);
};

describe('resume', () => {
  it('a dropped stream reconnects from its cursor after 1 s, then 2 s, without a full load', async () => {
    await emit(ev({ field: 'title', after: 'Fixed' }));
    const cursor = board.lastEventId;
    const loads = () => calls.filter((p) => p === '/items').length;
    const first = loads();

    FakeEventSource.last.fail();
    expect(board.conn).toBe('reconnecting');
    expect(FakeEventSource.all.at(-1)!.closed).toBe(true);
    await vi.advanceTimersByTimeAsync(999);
    expect(FakeEventSource.all).toHaveLength(1);
    await vi.advanceTimersByTimeAsync(1);
    await settle(); // the reconnect's /me check, then the stream
    expect(FakeEventSource.all).toHaveLength(2);
    expect(FakeEventSource.last.url).toContain(`since=${cursor}`);

    FakeEventSource.last.fail(); // fails again before opening: the wait doubles
    await vi.advanceTimersByTimeAsync(1999);
    await settle();
    expect(FakeEventSource.all).toHaveLength(2);
    await vi.advanceTimersByTimeAsync(1);
    await settle();
    expect(FakeEventSource.all).toHaveLength(3);
    FakeEventSource.last.open();
    expect(board.conn).toBe('live');
    expect(loads()).toBe(first); // resumed, not reloaded
  });

  it('events replayed after a resume that the board already applied are dropped by id', async () => {
    const rename = ev({ field: 'title', after: 'Fixed' });
    const seen: string[] = [];
    board.onEvent((e) => seen.push(e.id));
    await emit(rename);
    FakeEventSource.last.fail();
    await vi.advanceTimersByTimeAsync(1000);
    await settle();
    FakeEventSource.last.open();
    await emit(rename, ev({ field: 'title', after: 'Fixed again' }));
    expect(seen).toHaveLength(2);
    expect(board.items.I1.title).toBe('Fixed again');
  });

  it('going offline drops the stream at once; coming back online resumes without waiting', async () => {
    await emit(ev({ field: 'priority', after: 'high' }));
    window.dispatchEvent(new Event('offline'));
    expect(board.online).toBe(false);
    expect(board.conn).toBe('reconnecting');
    expect(FakeEventSource.last.closed).toBe(true);
    window.dispatchEvent(new Event('online'));
    expect(board.online).toBe(true);
    await settle();
    expect(FakeEventSource.all).toHaveLength(2);
    expect(FakeEventSource.last.url).toContain('since=');
  });

  it('an old answer the browser kept is not taken for a restored server', async () => {
    // Offline, Firefox answers a read from its own cache unless the read says `no-store`.
    const answer = window.fetch;
    const seen: (string | undefined)[] = [];
    vi.stubGlobal('fetch', (url: string, init: RequestInit = {}) => {
      if (board.online) return answer(url, init);
      if (url === '/api/v1/me') seen.push(init.cache);
      return init.cache === 'no-store' ? Promise.reject(new TypeError('NetworkError')) : answer(url, init);
    });
    routes.set('/me', () => withCursor('00000000001', ME));
    await emit(ev({ field: 'title', after: 'Fixed' }));
    const cursor = board.lastEventId;
    window.dispatchEvent(new Event('offline'));
    await vi.advanceTimersByTimeAsync(10_000);
    await settle();
    expect(seen.length).toBeGreaterThan(1); // it did ask whether Slate is there
    expect(board.ready).toBe(true);
    expect(board.lastEventId).toBe(cursor);
    expect(board.items.I1.title).toBe('Fixed');
    routes.set('/me', () => withCursor(cursor, ME));
    window.dispatchEvent(new Event('online'));
    await settle();
    expect(FakeEventSource.last.url).toContain(`since=${cursor}`); // resumed, not loaded again
  });

  it('coming online while a reconnect is checking the token opens one stream, not two', async () => {
    await emit(ev({ field: 'priority', after: 'high' })); // a cursor: the reconnect resumes
    const me = deferred<unknown>();
    routes.set('/me', () => me.promise);
    FakeEventSource.last.fail();
    await vi.advanceTimersByTimeAsync(1000); // the backoff timer's reconnect now waits on /me
    window.dispatchEvent(new Event('online')); // the browser says it is back meanwhile
    me.resolve(ME);
    await settle();
    expect(FakeEventSource.all.filter((s) => !s.closed)).toHaveLength(1);
  });

  it('a reconnect whose /me check fails keeps backing off; one that is refused signs out', async () => {
    routes.set('/me', () => ({ status: 503, body: {} }));
    FakeEventSource.last.fail();
    await vi.advanceTimersByTimeAsync(1000);
    await settle();
    expect(FakeEventSource.all).toHaveLength(1); // no stream until /me answers
    routes.set('/me', () => ({ status: 401, body: {} }));
    await vi.advanceTimersByTimeAsync(2000);
    await settle();
    expect(board.token).toBeNull();
    await vi.advanceTimersByTimeAsync(60_000);
    expect(FakeEventSource.all).toHaveLength(1);
  });

  it('signing out closes the stream and stops every timer', async () => {
    const stream = FakeEventSource.last;
    board.signOut();
    expect(stream.closed).toBe(true);
    expect(board.token).toBeNull();
    stream.fail();
    await vi.advanceTimersByTimeAsync(60_000);
    expect(FakeEventSource.all).toHaveLength(1);
  });

  it('reconnecting while a task is open reloads live activity once and populates missed lines and approvals', async () => {
    const { liveActivity } = await import('./liveactivity.svelte');
    routes.set('/items/I1', () => ({ ...item(), subtasks: [], comments: [], events: [], checklists: [], attachments: [], watchers: [] }));
    await board.open('I1');
    await emit(ev({ field: 'title', after: 'Cursor' }));

    const activityCalls = () => calls.filter((p) => p === '/work/I1/activity').length;
    const before = activityCalls();
    routes.set('/work/I1/activity', () => ({
      lines: [{ at: '2026-01-01T00:00:01.000Z', text: 'terminal: pytest' }],
      approval: {
        request_id: 'ap-reconnect',
        tool: 'terminal',
        command: 'pytest -q',
        description: 'Run tests',
        choices: ['once', 'session', 'deny'],
        at: '2026-01-01T00:00:02.000Z',
        decided: null,
      },
    }));

    FakeEventSource.last.fail();
    await vi.advanceTimersByTimeAsync(1000);
    await settle();
    FakeEventSource.last.open();
    await settle();

    expect(activityCalls()).toBe(before + 1);
    expect(liveActivity.lines.I1).toEqual([{ at: '2026-01-01T00:00:01.000Z', text: 'terminal: pytest' }]);
    expect(liveActivity.approvals.I1?.request_id).toBe('ap-reconnect');
  });

  it('reconnecting with no open task does not request live activity', async () => {
    await emit(ev({ field: 'title', after: 'Cursor' }));
    const before = calls.filter((p) => p.startsWith('/work/')).length;

    FakeEventSource.last.fail();
    await vi.advanceTimersByTimeAsync(1000);
    await settle();
    FakeEventSource.last.open();
    await settle();

    expect(calls.filter((p) => p.startsWith('/work/')).length).toBe(before);
  });

  it('replayed item.approval_decided updates liveActivity.approvals immediately', async () => {
    const { liveActivity } = await import('./liveactivity.svelte');
    liveActivity.take({
      item_id: 'I1',
      after: {
        approval: {
          request_id: 'ap-replay',
          tool: 'terminal',
          command: 'ls',
          description: 'List files',
          choices: ['once', 'deny'],
          at: '2026-01-01T00:00:01.000Z',
          decided: null,
        },
      },
    });
    await emit(ev({ field: 'title', after: 'Cursor' }));

    FakeEventSource.last.fail();
    await vi.advanceTimersByTimeAsync(1000);
    await settle();
    FakeEventSource.last.open();

    await emit(
      ev({
        type: 'item.approval_decided',
        item_id: 'I1',
        actor_id: ME.account.id,
        at: '2026-01-01T00:00:05.000Z',
        after: { for: ['A_agent'], request_id: 'ap-replay', choice: 'once' },
      }),
    );

    expect(liveActivity.approvals.I1?.decided).toEqual({
      choice: 'once',
      by: ME.account.handle,
      at: '2026-01-01T00:00:05.000Z',
    });
  });

  it('signing out clears liveActivity synchronously and discards in-flight loads', async () => {
    const { liveActivity } = await import('./liveactivity.svelte');
    liveActivity.take({
      item_id: 'I1',
      after: {
        lines: [{ at: '2026-01-01T00:00:01.000Z', text: 'working' }],
        approval: {
          request_id: 'ap-signout',
          tool: 'terminal',
          command: 'echo hi',
          choices: ['once', 'deny'],
          at: '2026-01-01T00:00:02.000Z',
          decided: null,
        },
      },
    });
    const pending = deferred<unknown>();
    routes.set('/work/I1/activity', () => pending.promise);
    const loading = liveActivity.load('I1');

    board.signOut();
    expect(liveActivity.lines).toEqual({});
    expect(liveActivity.approvals).toEqual({});

    pending.resolve({
      lines: [{ at: '2026-01-01T00:00:03.000Z', text: 'stale' }],
      approval: {
        request_id: 'ap-stale',
        tool: 'terminal',
        command: 'echo stale',
        choices: ['once', 'deny'],
        at: '2026-01-01T00:00:03.000Z',
        decided: null,
      },
    });
    await loading;
    expect(liveActivity.lines).toEqual({});
    expect(liveActivity.approvals).toEqual({});
  });
});

describe('applying events', () => {
  it('items an event names but cannot fill in are fetched again, together, once', async () => {
    routes.set('/items', () => [item({ assignees: [{ id: 'A_alex', handle: 'alex', display_name: 'Alex', kind: 'person' }] }), item({ id: 'I2' })]);
    const before = requests.length;
    await emit(ev({ type: 'item.assigned' }), ev({ type: 'item.assigned', item_id: 'I2', subject_id: 'I2' }), ev({ type: 'item.assigned' }));
    expect(requests.length).toBe(before); // batched behind a short wait
    await vi.advanceTimersByTimeAsync(50);
    await settle();
    const refetches = requests.slice(before).filter((r) => r.path === '/items');
    expect(refetches).toHaveLength(1);
    expect(board.items.I1.assignees.map((a) => a.handle)).toEqual(['alex']);
  });

  it('a refetch that fails is asked again until it answers', async () => {
    let down = true;
    routes.set('/items', () => (down ? { status: 503, body: { detail: 'busy' } } : [item({ title: 'Fresh' })]));
    await emit(ev({ type: 'item.assigned' }));
    await vi.advanceTimersByTimeAsync(50);
    await settle();
    expect(board.items.I1.title).not.toBe('Fresh');
    down = false;
    await vi.advanceTimersByTimeAsync(2000);
    await settle();
    expect(board.items.I1.title).toBe('Fresh');
  });

  it('a refetch the server refuses is not asked again', async () => {
    routes.set('/items', () => ({ status: 422, body: { detail: 'bad ids' } }));
    await emit(ev({ type: 'item.assigned' }));
    await vi.advanceTimersByTimeAsync(50);
    await settle();
    const asked = requests.length;
    await vi.advanceTimersByTimeAsync(60_000);
    expect(requests.filter((r) => r.path === '/items').length).toBe(requests.slice(0, asked).filter((r) => r.path === '/items').length);
  });

  it('a Later card is asked about when its due lead window opens, not only at midnight', async () => {
    // Pin away from Chicago midnight so the first 30 s tick cannot cross a day rollover.
    vi.setSystemTime(new Date('2026-10-23T18:00:00Z'));
    board.now = new Date('2026-10-23T18:00:00Z');
    const due = new Date(Date.now() + 14 * 86_400_000 + 45_000).toISOString();
    board.items.I1.later = true;
    board.items.I1.start_at = null;
    board.items.I1.due_at = due;
    routes.set('/items', () => [item({ later: false, due_at: due })]);
    await vi.advanceTimersByTimeAsync(30_000);
    await settle();
    expect(board.items.I1.later).toBe(true);
    await vi.advanceTimersByTimeAsync(30_000);
    await settle();
    expect(board.items.I1.later).toBe(false);
  });

  it('a column change shows on the card and in the plain copy the views read', async () => {
    await emit(ev({ field: 'priority', before: null, after: 'urgent' }));
    expect(board.items.I1.priority).toBe('urgent');
    expect(board.plainItems.find((i) => i.id === 'I1')?.priority).toBe('urgent');
  });

  it("this account's prefs changed on another device: the board shows the same", async () => {
    await emit(ev({ type: 'account.prefs_changed', item_id: null, subject_id: ME.account.id, after: { theme: 'light' } }));
    expect(board.prefs.theme).toBe('light');
    await emit(ev({ type: 'account.prefs_changed', item_id: null, subject_id: 'A_other', after: { theme: 'dark' } }));
    expect(board.prefs.theme).toBe('light');
  });

  it('a structure event reloads the nav, not the items', async () => {
    const items = () => calls.filter((p) => p === '/items').length;
    const lists = () => calls.filter((p) => p === '/lists').length;
    const [i0, l0] = [items(), lists()];
    await emit(ev({ type: 'list.updated', item_id: null, subject_id: 'L1' }));
    await vi.advanceTimersByTimeAsync(100);
    await settle();
    expect(lists()).toBe(l0 + 1);
    expect(items()).toBe(i0);
  });

  it.each([503, 403])('applies the failed-read rule to a structure reload returning %i', async (status) => {
    const before = board.sections;
    routes.set('/sections', () => ({ status, body: { detail: 'Unavailable' } }));
    await emit(ev({ type: 'list.updated', item_id: null, subject_id: 'L1' }));
    await vi.advanceTimersByTimeAsync(100);
    await settle();
    expect(board.toast).toBe(status === 503 ? 'Could not refresh board structure: Unavailable' : null);
    expect(board.sections).toBe(before);
  });

  it("an event about the open task refreshes the task window's detail", async () => {
    routes.set('/items/I1', () => ({ ...item(), subtasks: [], comments: [], events: [], checklists: [], attachments: [], watchers: [] }));
    await board.open('I1');
    const detail = () => calls.filter((p) => p === '/items/I1').length;
    const before = detail();
    await emit(ev({ type: 'item.commented', after: { body_md: 'Done?' } }));
    await settle();
    expect(detail()).toBe(before + 1);
  });

  it('a tag created or recoloured elsewhere reloads the tag list', async () => {
    routes.set('/tags', () => [{ id: 'T1', name: 'garden', color: '#C8102E' }]);
    const tagLoads = () => calls.filter((p) => p === '/tags').length;
    const before = tagLoads();
    await emit(
      ev({ type: 'tag.created', item_id: null, subject_id: 'T1' }),
      ev({ type: 'tag.updated', item_id: null, subject_id: 'T1', field: 'color', after: '#C8102E' }),
    );
    await vi.advanceTimersByTimeAsync(50);
    await settle();
    expect(tagLoads()).toBe(before + 1); // a burst of tag events is one reload
    expect(board.tags.find((t) => t.name === 'garden')?.color).toBe('#C8102E');
  });

  it('an item event in a project section schedules one debounced structure reload', async () => {
    board.sections = [
      { id: 'S1', name: 'Launch', slug: 'launch', position: 0, audience: 'work', created_at: '2026-10-20T00:00:00Z', archived_at: null, project: true, next_step: null },
    ];
    const sections = () => calls.filter((p) => p === '/sections').length;
    const before = sections();
    await emit(ev({ field: 'due_at', after: '2026-11-01T22:00:00Z' }), ev({ field: 'title', after: 'Again' }));
    await vi.advanceTimersByTimeAsync(50);
    expect(sections()).toBe(before);
    await vi.advanceTimersByTimeAsync(100);
    await settle();
    expect(sections()).toBe(before + 1); // a burst is one reload
  });

  it('an item event outside a project section schedules no structure reload', async () => {
    board.sections = [
      { id: 'S1', name: 'Plain', slug: 'plain', position: 0, audience: 'work', created_at: '2026-10-20T00:00:00Z', archived_at: null, project: false, next_step: null },
    ];
    const sections = () => calls.filter((p) => p === '/sections').length;
    const before = sections();
    await emit(ev({ field: 'due_at', after: '2026-11-01T22:00:00Z' }));
    await vi.advanceTimersByTimeAsync(1000);
    await settle();
    expect(sections()).toBe(before);
  });

  it('moving the next step out of its project refreshes the source section', async () => {
    const project = { id: 'S1', name: 'Launch', slug: 'launch', position: 0, audience: 'work' as const, created_at: '2026-10-20T00:00:00Z', archived_at: null, project: true };
    const step = { item_id: 'I1', title: 'Launch', assignee_ids: [ME.account.id], due_at: '2026-11-01' };
    board.sections = [{ ...project, next_step: step }];
    board.lists.L2 = { ...board.lists.L1, id: 'L2', section_id: 'S2' };
    routes.set('/sections', () => [{ ...project, next_step: null }]);
    routes.set('/items', () => [item({ list_id: 'L2' })]);

    await emit(ev({ type: 'item.moved', field: 'list_id', before: 'L1', after: 'L2' }));
    await vi.advanceTimersByTimeAsync(400);
    expect(board.items.I1.list_id).toBe('L2');
    expect(board.sections[0].next_step).toBeNull();
    expect(board.projectNeeds.map((need) => need.section.id)).toEqual(['S1']);
  });

  it('refreshes a project when an uncached restored card returns to it', async () => {
    const project = { id: 'S1', name: 'Launch', slug: 'launch', position: 0, audience: 'work' as const, created_at: '2026-10-20T00:00:00Z', archived_at: null, project: true };
    board.sections = [{ ...project, next_step: null }];
    const step = { item_id: 'I3', title: 'Send the draft', assignee_ids: [ME.account.id], due_at: '2026-11-01' };
    routes.set('/items', () => [item({ id: 'I3', title: step.title })]);
    routes.set('/sections', () => [{ ...project, next_step: step }]);
    await emit(ev({ type: 'item.restored', item_id: 'I3', after: { archived_at: null, trashed_at: null } }));
    await vi.advanceTimersByTimeAsync(400);
    expect(board.items.I3.title).toBe(step.title);
    expect(board.sections[0].next_step).toEqual(step);
  });

  it('signing out cancels a queued project refresh', async () => {
    board.sections = [{ id: 'S1', name: 'Launch', slug: 'launch', position: 0, audience: 'work', created_at: '2026-10-20T00:00:00Z', archived_at: null, project: true }];
    const before = calls.filter((path) => path === '/sections').length;
    await emit(ev({ field: 'title', after: 'Rename' }));
    board.signOut();
    await vi.advanceTimersByTimeAsync(400);
    expect(calls.filter((path) => path === '/sections')).toHaveLength(before);
  });

  it('a slow project refresh cannot replace a newer next step', async () => {
    const project = { id: 'S1', name: 'Launch', slug: 'launch', position: 0, audience: 'work' as const, created_at: '2026-10-20T00:00:00Z', archived_at: null, project: true };
    board.sections = [{ ...project, next_step: null }];
    const older = deferred<unknown>();
    routes.set('/sections', () => older.promise);
    await emit(ev({ field: 'title', after: 'Old next step' }));
    await vi.advanceTimersByTimeAsync(400);
    const step = { item_id: 'I1', title: 'New next step', assignee_ids: [ME.account.id], due_at: '2026-11-01' };
    routes.set('/sections', () => [{ ...project, next_step: step }]);
    await emit(ev({ field: 'title', after: step.title }));
    await vi.advanceTimersByTimeAsync(400);
    expect(board.sections[0].next_step).toEqual(step);
    older.resolve([{ ...project, next_step: null }]);
    await settle();
    expect(board.sections[0].next_step).toEqual(step);
  });

  it('a lead-days change from another device refetches held cards', async () => {
    routes.set('/items', () => [item({ later: true }), item({ id: 'I2' })]);
    await emit(ev({ type: 'account.prefs_changed', item_id: null, subject_id: ME.account.id, after: { lead_days: 2 } }));
    await vi.advanceTimersByTimeAsync(400);
    expect(board.prefs.lead_days).toBe(2);
    expect(board.items.I1.later).toBe(true);
  });

  it('when the board day rolls over, later cards are refetched so they can come back', async () => {
    board.items.I1 = { ...board.items.I1, later: true, due_at: '2026-10-24T22:00:00Z' };
    routes.set('/items', () => [item({ later: false, due_at: '2026-10-24T22:00:00Z' })]);
    // 2026-10-22 23:59:50 in Chicago (UTC-5): the next 30 s clock tick crosses midnight.
    vi.setSystemTime(new Date('2026-10-23T04:59:50Z'));
    board.now = new Date('2026-10-23T04:59:50Z');
    const before = requests.length;
    await vi.advanceTimersByTimeAsync(30_000);
    await settle();
    const refetches = requests.slice(before).filter((r) => r.path === '/items');
    expect(refetches).toHaveLength(1); // one batch for the Later cards, nothing else
    expect(board.items.I1.later).toBe(false); // the server's recomputed flag replaced the stale one
    expect(board.items.I2.title).toBe('Paint fence');
  });

  it('the needs total counts item needs and project needs together', async () => {
    board.sections = [
      { id: 'S1', name: 'Launch', slug: 'launch', position: 0, audience: 'work', created_at: '2026-10-20T00:00:00Z', archived_at: null, project: true, next_step: null },
    ];
    expect(board.projectNeeds.map((p) => p.section.id)).toEqual(['S1']);
    expect(board.needsTotal).toBe(board.needsMe.length + 1);
  });

  it('a lone event applies on the next tick, with no batching wait', async () => {
    FakeEventSource.last.emit(ev({ field: 'title', after: 'One' }));
    await vi.advanceTimersByTimeAsync(0);
    expect(board.items.I1.title).toBe('One');
  });

  it('a scheduled due run request on a card already in review does not arm the pickup warning', async () => {
    board.items.I1 = {
      ...board.items.I1,
      agent: { state: 'review', note: 'Finished', progress: null, by: 'P', at: '2026-10-23T04:00:00Z', url: null, finished: true },
    };
    await emit(ev({ type: 'item.run_requested', at: '2026-10-23T11:00:00Z', after: { reason: 'due', for: ['P'] } }));
    expect(board.runRequested.I1).toBeUndefined();
    await emit(ev({ type: 'item.run_requested', at: '2026-10-23T11:05:00Z', after: { reason: 'now', for: ['P'] } }));
    expect(board.runRequested.I1).toBe(Date.parse('2026-10-23T11:05:00Z'));
  });
});

describe('watchdog, jitter, DB generation resets and snapshot cursor replay', () => {
  it('tears down a half-open connect that hangs or opens headers without emitting ready, then recovers', async () => {
    board = await freshBoard();
    // 1. Handshake hangs completely before HTTP 200 headers: no REST loads run, watchdog drops it.
    const hungStart = board.start();
    await settle();
    expect(calls).toEqual([]);
    expect(board.ready).toBe(false);
    await vi.advanceTimersByTimeAsync(STREAM_READY_TIMEOUT_MS - 1);
    expect(FakeEventSource.last.closed).toBe(false);
    await vi.advanceTimersByTimeAsync(1);
    await hungStart;
    expect(FakeEventSource.last.closed).toBe(true);
    expect(board.conn).toBe('reconnecting');

    // 2. Next attempt opens HTTP 200 headers (`onopen`) via a proxy, but `ready` never arrives:
    // conn never reaches `live`, and the ready-timeout watchdog tears down the half-open stream.
    await vi.advanceTimersByTimeAsync(1000);
    await settle();
    expect(FakeEventSource.all).toHaveLength(2);
    const halfOpen = FakeEventSource.last;
    halfOpen.open(false);
    await settle();
    expect(board.conn).not.toBe('live');
    await vi.advanceTimersByTimeAsync(STREAM_READY_TIMEOUT_MS - 1);
    expect(halfOpen.closed).toBe(false);
    await vi.advanceTimersByTimeAsync(1);
    expect(halfOpen.closed).toBe(true);
    expect(board.conn).toBe('reconnecting');

    // 3. Recovery once the server delivers `ready`.
    await vi.advanceTimersByTimeAsync(2000);
    await settle();
    expect(FakeEventSource.all).toHaveLength(3);
    FakeEventSource.last.open({ cursor: 'E05', generation: 'G1' });
    await vi.waitFor(() => expect(board.ready).toBe(true));
    expect(board.conn).toBe('live');
    expect(board.lastEventId).toBe('E05');
  });

  it('stays live while heartbeats arrive and reconnects when a half-open live stream stalls', async () => {
    await emit(ev({ id: 'E10', field: 'title', after: 'Before stall' }));
    const liveSource = FakeEventSource.last;

    // 90 s of normal 15 s heartbeats: stream remains live without reconnecting.
    await vi.advanceTimersByTimeAsync(90_000);
    expect(board.conn).toBe('live');
    expect(liveSource.closed).toBe(false);
    expect(FakeEventSource.all).toHaveLength(1);

    // Socket freezes half-open right after a fresh heartbeat: no heartbeats, no events, no onerror.
    liveSource.emitControl('heartbeat', { cursor: 'E10', generation: 'G1' });
    liveSource.stall();
    await vi.advanceTimersByTimeAsync(STREAM_STALL_MS - 1);
    expect(board.conn).toBe('live');
    await vi.advanceTimersByTimeAsync(1);
    expect(liveSource.closed).toBe(true);
    expect(board.conn).toBe('reconnecting');

    await vi.advanceTimersByTimeAsync(1000);
    await settle();
    expect(FakeEventSource.all).toHaveLength(2);
    expect(FakeEventSource.last.url).toContain('since=E10');
    expect(FakeEventSource.last.url).toContain('generation=G1');
    FakeEventSource.last.open({ cursor: 'E10', generation: 'G1' });
    expect(board.conn).toBe('live');
  });

  it('jitters reconnect backoff across [0.8x, 1.2x] so tabs do not stampede together', async () => {
    await emit(ev({ id: 'E10', field: 'title', after: 'Jitter' }));

    // Min jitter (Math.random() = 0 -> 0.8 * 1000 = 800 ms)
    vi.spyOn(Math, 'random').mockReturnValue(0);
    FakeEventSource.last.fail();
    await vi.advanceTimersByTimeAsync(799);
    await settle();
    expect(FakeEventSource.all).toHaveLength(1);
    await vi.advanceTimersByTimeAsync(1);
    await settle();
    expect(FakeEventSource.all).toHaveLength(2);

    // Max jitter on doubled base 2000 ms (Math.random() = 1 -> 1.2 * 2000 = 2400 ms)
    vi.spyOn(Math, 'random').mockReturnValue(1);
    FakeEventSource.last.fail();
    await vi.advanceTimersByTimeAsync(2399);
    await settle();
    expect(FakeEventSource.all).toHaveLength(2);
    await vi.advanceTimersByTimeAsync(1);
    await settle();
    expect(FakeEventSource.all).toHaveLength(3);
  });

  it('resets cursor and discards phantom items when ready or heartbeat reports a stale cursor or restored DB generation', async () => {
    // Post-backup card I_phantom exists locally at E20 before the server restores to E05.
    await emit(
      ev({
        id: 'E20',
        type: 'item.created',
        item_id: 'I_phantom',
        subject_id: 'I_phantom',
        after: { ...item({ id: 'I_phantom', title: 'Phantom after backup' }), status_id: 'st_open', later: false },
      }),
    );
    expect(board.items.I_phantom?.title).toBe('Phantom after backup');

    // Server restored to backup at E05 (I_phantom gone, I1 back to Restored).
    routes.set('/items', () => withCursor('E05', [item({ id: 'I1', title: 'Restored from backup' })]));
    FakeEventSource.last.fail();
    await vi.advanceTimersByTimeAsync(1000);
    await settle();
    expect(FakeEventSource.last.url).toContain('since=E20');

    // Server signals reset: true on `ready`.
    FakeEventSource.last.open({ cursor: 'E05', generation: 'G1', reset: true });
    await settle();
    // Store immediately starts a clean full reload without `since=`.
    expect(FakeEventSource.last.url).not.toContain('since=');
    FakeEventSource.last.open({ cursor: 'E05', generation: 'G1', reset: false });
    await vi.waitFor(() => expect(board.ready).toBe(true));
    expect(board.items.I_phantom).toBeUndefined();
    expect(board.items.I1?.title).toBe('Restored from backup');
    expect(board.lastEventId).toBe('E05');

    // A live heartbeat reporting a brand-new DB generation G2 also triggers a clean full reset.
    routes.set('/items', () => withCursor('N01', [item({ id: 'I1', title: 'New generation' })]));
    FakeEventSource.last.emitControl('heartbeat', { cursor: 'N01', generation: 'G2' });
    await settle();
    expect(FakeEventSource.last.url).not.toContain('since=');
    FakeEventSource.last.open({ cursor: 'N01', generation: 'G2' });
    await vi.waitFor(() => expect(board.items.I1?.title).toBe('New generation'));
    expect(board.lastEventId).toBe('N01');
  });

  it('replays newer SSE events over older snapshot loads and ignores out-of-order refetches', async () => {
    const slowLoad = deferred<unknown>();
    routes.set('/items', () => slowLoad.promise);

    // Trigger a full reload (`list.unarchived` -> loadAll after 100 ms debounce).
    await emit(ev({ id: 'E10', type: 'list.unarchived', item_id: null, subject_id: 'L1' }));
    await vi.advanceTimersByTimeAsync(101);
    await settle(); // GET /items is now in flight (server sampled snapshot at E10)

    // While GET /items (at E10) is in flight, E11 renames I1 and E12 creates I3 over SSE!
    await emit(
      ev({ id: 'E11', field: 'title', before: 'Fix gutter', after: 'Renamed at E11' }),
      ev({
        id: 'E12',
        type: 'item.created',
        item_id: 'I3',
        subject_id: 'I3',
        after: { ...item({ id: 'I3', title: 'Created at E12' }), status_id: 'st_open', later: false },
      }),
    );
    expect(board.items.I1.title).toBe('Renamed at E11');
    expect(board.items.I3?.title).toBe('Created at E12');

    // Now the older E10 snapshot resolves: E11 and E12 are replayed on top so neither is lost!
    slowLoad.resolve(withCursor('E10', [item({ id: 'I1', title: 'Stale snapshot E10' }), item({ id: 'I2', title: 'Paint fence' })]));
    await settle();
    expect(board.items.I1.title).toBe('Renamed at E11');
    expect(board.plainItems.find((i) => i.id === 'I1')?.title).toBe('Renamed at E11');
    expect(board.items.I3?.title).toBe('Created at E12');

    // Two concurrent refetches of I1 whose HTTP responses arrive in reversed order (E15 before E13):
    const r1 = deferred<unknown>();
    const r2 = deferred<unknown>();
    const queue = [() => r1.promise, () => r2.promise];
    routes.set('/items', () => (queue.shift() ?? (() => []))());

    const p1 = board.refetchItems(['I1']);
    const p2 = board.refetchItems(['I1']);
    r2.resolve(withCursor('E15', [item({ id: 'I1', title: 'Newer refetch E15' })]));
    await p2;
    expect(board.items.I1.title).toBe('Newer refetch E15');

    r1.resolve(withCursor('E13', [item({ id: 'I1', title: 'Older refetch E13' })]));
    await p1;
    expect(board.items.I1.title).toBe('Newer refetch E15');
    expect(board.plainItems.find((i) => i.id === 'I1')?.title).toBe('Newer refetch E15');
  });

  it('keeps list custom fields and item custom field values synced over SSE', async () => {
    const cf1 = {
      id: 'cf1',
      list_id: 'L1',
      name: 'Client',
      field_type: 'text' as const,
      options: null,
      position: 0,
      created_at: '2026-10-20T00:00:00Z',
      updated_at: '2026-10-20T00:00:00Z',
    };
    const cf2 = {
      id: 'cf2',
      list_id: 'L1',
      name: 'Budget',
      field_type: 'number' as const,
      options: null,
      position: 1,
      created_at: '2026-10-20T00:00:00Z',
      updated_at: '2026-10-20T00:00:00Z',
    };
    await emit(
      ev({ type: 'list.custom_field_created', item_id: null, subject_id: 'L1', after: cf1 }),
      ev({ type: 'list.custom_field_created', item_id: null, subject_id: 'L1', after: cf2 }),
      ev({ type: 'item.custom_field_updated', item_id: 'I1', field: 'cf1', before: null, after: 'Harbor' }),
      ev({ type: 'item.custom_field_updated', item_id: 'I1', field: 'cf2', before: null, after: 450 }),
    );
    expect(board.lists.L1.custom_fields?.map((f) => f.id)).toEqual(['cf1', 'cf2']);
    expect(board.items.I1.custom_fields).toEqual({ cf1: 'Harbor', cf2: 450 });
    expect(board.plainItems.find((i) => i.id === 'I1')?.custom_fields).toEqual({ cf1: 'Harbor', cf2: 450 });

    await emit(ev({ type: 'list.custom_field_deleted', item_id: null, subject_id: 'L1', before: cf1, after: null }));
    expect(board.lists.L1.custom_fields?.map((f) => f.id)).toEqual(['cf2']);
    expect(board.items.I1.custom_fields).toEqual({ cf2: 450 });
    expect(board.plainItems.find((i) => i.id === 'I1')?.custom_fields).toEqual({ cf2: 450 });
  });

  it('loads opt-in Description and Latest comment on demand and invalidates latest_comment on comment SSE events', async () => {
    board.items.I1 = { ...board.items.I1, body_md: undefined, has_body: true, comment_count: 1, latest_comment: undefined };
    board.items.I2 = { ...board.items.I2, body_md: '', has_body: false, comment_count: 0, latest_comment: undefined };

    const seenQueries: string[] = [];
    routes.set('/items', (_body, params) => {
      seenQueries.push(params.toString());
      return [
        {
          id: 'I1',
          body_md: 'Loaded on demand',
          latest_comment: {
            id: 'C1',
            author_id: 'me',
            author_handle: 'alex',
            author_kind: 'person',
            snippet: 'First comment',
            created_at: '2026-10-20T00:00:00Z',
            edited_at: null,
          },
        },
      ];
    });

    await board.ensureColumnData(['I1', 'I2'], { description: true, latestComment: true });
    // I2 had body_md already loaded and comment_count === 0, so only I1 is requested.
    expect(seenQueries).toHaveLength(1);
    expect(seenQueries[0]).toContain('ids=I1');
    expect(seenQueries[0]).toContain('fields=id%2Cbody_md%2Clatest_comment');
    expect(board.items.I1.body_md).toBe('Loaded on demand');
    expect(board.items.I1.latest_comment?.snippet).toBe('First comment');

    // A second call when data is already present makes no redundant network request.
    await board.ensureColumnData(['I1', 'I2'], { description: true, latestComment: true });
    expect(seenQueries).toHaveLength(1);

    // An SSE comment edit invalidates latest_comment so the next ensureColumnData refreshes it.
    await emit(ev({ type: 'comment.edited', item_id: 'I1', subject_id: 'C1' }));
    expect(board.items.I1.latest_comment).toBeUndefined();
  });

  it('discards a stale latest_comment response and refetches when a comment arrives mid-flight', async () => {
    board.items.I1 = { ...board.items.I1, comment_count: 1, latest_comment: undefined };

    const first = deferred<unknown>();
    const second = deferred<unknown>();
    let latestCalls = 0;
    routes.set('/items', (_body, params) => {
      if (params.get('fields')?.includes('latest_comment')) {
        latestCalls += 1;
        return latestCalls === 1 ? first.promise : second.promise;
      }
      return [item({ id: 'I1', comment_count: 2 })];
    });

    const p1 = board.ensureColumnData(['I1'], { latestComment: true });
    expect(latestCalls).toBe(1);

    // While the first column fetch is still in flight, a new comment lands over SSE.
    await emit(ev({ type: 'item.commented', item_id: 'I1', after: { id: 'C2', body_md: 'Newer comment' } }));

    // The older in-flight response arrives with the stale comment: it must be discarded and trigger a retry.
    first.resolve([
      {
        id: 'I1',
        latest_comment: {
          id: 'C1',
          author_id: 'me',
          author_handle: 'alex',
          author_kind: 'person',
          snippet: 'Stale pre-event comment',
          created_at: '2026-10-20T00:00:00Z',
          edited_at: null,
        },
      },
    ]);
    await p1;
    await settle();
    expect(latestCalls).toBe(2);
    expect(board.items.I1.latest_comment).toBeUndefined();

    // The retry resolves with the newest comment.
    second.resolve([
      {
        id: 'I1',
        latest_comment: {
          id: 'C2',
          author_id: 'me',
          author_handle: 'alex',
          author_kind: 'person',
          snippet: 'Newer comment',
          created_at: '2026-10-20T00:01:00Z',
          edited_at: null,
        },
      },
    ]);
    await settle();
    expect(board.items.I1.latest_comment?.snippet).toBe('Newer comment');
  });
});
