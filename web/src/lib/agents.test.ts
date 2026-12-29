import { afterEach, describe, expect, it, vi } from 'vitest';
import { agents, isOnline, toFeed } from './agents.svelte';
import { get } from './api';
import { ev } from './fixtures';
import type { AgentEntry } from './types';
vi.mock('./api', () => ({ get: vi.fn() }));

afterEach(() => {
  agents.resetRoster();
  vi.restoreAllMocks();
});

it('a concurrent presence refresh does not leave the Agents page loading forever', async () => {
  let resolveTail!: (value: { events: never[] }) => void;
  vi.mocked(get).mockImplementation(async (path) => {
    if (path.startsWith('/events')) return new Promise((resolve) => { resolveTail = resolve; });
    return [];
  });
  const load = agents.load();
  await agents.refreshRoster(vi.fn());
  resolveTail({ events: [] });
  await load;
  expect(agents.loaded).toBe(true);
});

it('a roster response from a signed-out scope cannot restore presence', async () => {
  let resolve!: (value: never[]) => void;
  vi.mocked(get).mockImplementation(() => new Promise((done) => { resolve = done; }));
  const refresh = agents.refreshRoster(vi.fn());
  agents.resetRoster();
  resolve([]);
  await refresh;
  expect(agents.rosterAt).toBeNull();
});
it('a failed roster refresh is reported once with what failed; a stale one is not', async () => {
  const report = vi.fn();
  const boom = new Error('database is locked');
  vi.mocked(get).mockRejectedValueOnce(boom);
  await agents.refreshRoster(report);
  expect(report).toHaveBeenCalledWith('refresh agent roster', boom);
  expect(agents.rosterAt).toBeNull();

  let reject!: (e: Error) => void;
  vi.mocked(get).mockImplementationOnce(() => new Promise((_, no) => { reject = no; }));
  const stale = agents.refreshRoster(report);
  agents.resetRoster();
  reject(boom);
  await stale;
  expect(report).toHaveBeenCalledTimes(1);
});

it('the first roster is pending until one answers or the newest one fails, whichever door asked', async () => {
  const entry = { account: { id: 'A', handle: 'my-agent', display_name: 'My Agent', kind: 'agent' } } as AgentEntry;
  const asked: { ok: (r: AgentEntry[]) => void; no: (e: Error) => void }[] = [];
  vi.mocked(get).mockImplementation((path) =>
    path.startsWith('/events') ? Promise.resolve({ events: [] }) : new Promise((ok, no) => asked.push({ ok, no })),
  );
  // The board asks, the Agents page overtakes it, and both fail.
  const reads = [agents.refreshRoster(vi.fn()), agents.load()];
  asked[0].no(new Error('down'));
  await reads[0];
  expect(agents.rosterPending).toBe(true);
  asked[1].no(new Error('down'));
  await reads[1];
  expect(agents.rosterPending).toBe(false);

  // An answer overtaken by a later request counts, until the later one lands.
  agents.resetRoster();
  expect(agents.rosterPending).toBe(true);
  const [first, second] = [agents.refreshRoster(vi.fn()), agents.refreshRoster(vi.fn())];
  asked[2].ok([entry]);
  await first;
  expect([agents.rosterPending, agents.roster.length]).toEqual([false, 1]);
  asked[3].ok([]);
  await second;
  expect(agents.roster).toEqual([]);
});

it('reports that never stop still bring the roster, about once a second and one at a time', async () => {
  vi.useFakeTimers();
  try {
    let out = 0;
    let most = 0;
    vi.mocked(get).mockReset().mockImplementation(async () => {
      most = Math.max(most, ++out);
      await new Promise((done) => setTimeout(done, 400));
      out -= 1;
      return [];
    });
    void agents.refreshRoster(vi.fn());
    await vi.advanceTimersByTimeAsync(1_000);
    vi.mocked(get).mockClear();
    for (let ms = 0; ms < 12_000; ms += 100) {
      agents.onEvent(ev({ type: 'item.reported', actor_id: 'A' }), vi.fn());
      await vi.advanceTimersByTimeAsync(100);
    }
    expect(vi.mocked(get).mock.calls.length).toBeGreaterThanOrEqual(11);
    expect(vi.mocked(get).mock.calls.length).toBeLessThanOrEqual(12);
    expect(most).toBe(1);
  } finally {
    vi.useRealTimers();
  }
});

const AT = '2026-10-23T22:00:00.000000Z';

describe('toFeed', () => {
  it('newest first, without due-time noise or the comment a report echoes', () => {
    const report = ev({ type: 'item.reported', at: AT, after: { state: 'working', note: 'On it' } });
    const echo = ev({ type: 'item.commented', at: AT, after: { body_md: '**Working** · On it' } });
    const due = ev({ type: 'item.due_soon', at: AT });
    const later = ev({ type: 'item.commented', at: '2026-10-23T22:05:00.000000Z' });
    expect(toFeed([report, echo, due, later]).map((e) => e.id)).toEqual([later.id, report.id]);
  });

  it("keeps a comment on another item or by someone else", () => {
    const report = ev({ type: 'item.reported', at: AT });
    const other = ev({ type: 'item.commented', at: AT, item_id: 'I2' });
    expect(toFeed([report, other])).toHaveLength(2);
  });
});

describe('isOnline', () => {
  const base: AgentEntry = {
    account: { id: 'A', handle: 'agent', display_name: 'Agent', kind: 'agent' },
    last_seen_at: null,
    last_seen_via: null,
    online: false,
    live_streams: 0,
    working: [],
    open_assigned: 0,
    events_24h: 0,
    last_event_at: null,
    throttled: 0,
  };
  const now = new Date('2026-10-23T22:10:00Z');

  it('a live stream or a request in the last two minutes', () => {
    expect(isOnline({ ...base, live_streams: 1 }, now)).toBe(true);
    expect(isOnline({ ...base, last_seen_at: '2026-10-23T22:09:00Z' }, now)).toBe(true);
    expect(isOnline({ ...base, last_event_at: '2026-10-23T22:00:00Z' }, now)).toBe(false);
    expect(isOnline(base, now)).toBe(false);
  });
});

