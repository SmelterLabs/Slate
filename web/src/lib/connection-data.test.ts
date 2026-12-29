import { afterEach, expect, it, vi } from 'vitest';
import { connections } from './connection-data.svelte';
import { api, get, ApiError } from './api';
import { ev } from './fixtures';
vi.mock('./api', async (load) => ({ ...await load<typeof import('./api')>(), get: vi.fn(), api: vi.fn() }));
afterEach(() => { connections.reset(); vi.clearAllMocks(); vi.useRealTimers(); });

it('initial fetch unwraps connections, then only a visible connection event refreshes watched accounts', async () => {
  vi.useFakeTimers();
  vi.mocked(get).mockResolvedValue({ connections: [] });
  const stop = connections.watch('A');
  await vi.waitFor(() => expect(connections.byAccount.A?.loaded).toBe(true));
  expect(get).toHaveBeenCalledWith('/agent-connections?account_id=A');
  await vi.advanceTimersByTimeAsync(300_000);
  expect(get).toHaveBeenCalledTimes(1);
  connections.onEvent(ev({ type: 'item.updated' }));
  expect(get).toHaveBeenCalledTimes(1);
  connections.onEvent(ev({ type: 'agent.connection_ready', after: { account_id: 'B' } }));
  expect(get).toHaveBeenCalledTimes(1);
  connections.onEvent(ev({ type: 'agent.connection_ready', after: { account_id: 'A' } }));
  await vi.waitFor(() => expect(get).toHaveBeenCalledTimes(2));
  stop();
  connections.onEvent(ev({ type: 'agent.connection_revoked', after: { account_id: 'A' } }));
  expect(get).toHaveBeenCalledTimes(2);
});

it('a late response cannot restore private connections after logout or scope reset', async () => {
  let resolve!: (value: unknown) => void;
  vi.mocked(get).mockImplementation(() => new Promise((done) => { resolve = done; }));
  const loading = connections.load('A');
  connections.reset();
  resolve({ connections: [{ id: 'private', account_id: 'A' }] });
  await loading;
  expect(connections.byAccount.A).toBeUndefined();
});

it('permission failure clears formerly known health instead of claiming offline or retaining ready', async () => {
  vi.mocked(get).mockResolvedValueOnce({ connections: [{ id: 'C', state: 'ready' }] });
  await connections.load('A');
  vi.mocked(get).mockRejectedValueOnce(new ApiError(403, 'Forbidden'));
  await connections.load('A');
  expect(connections.byAccount.A.rows).toEqual([]);
  expect(connections.byAccount.A.error).toMatch(/not available.*access/i);
});

it('revoke reads back the exact account before claiming disconnection', async () => {
  vi.mocked(api).mockResolvedValue(undefined);
  vi.mocked(get).mockResolvedValue({ connections: [{ id: 'C', state: 'revoked' }] });
  await connections.revoke('A', 'C');
  expect(api).toHaveBeenCalledWith('DELETE', '/agent-connections/C');
  expect(get).toHaveBeenCalledWith('/agent-connections?account_id=A');
  expect(connections.byAccount.A.rows[0].state).toBe('revoked');
});

it('with a new roster, reads again only what no event would put right, and not at once', async () => {
  vi.useFakeTimers();
  const answers: Record<string, unknown> = {
    empty: { connections: [] },
    gone: { connections: [{ id: 'C1', state: 'revoked' }] },
    live: { connections: [{ id: 'C2', state: 'ready' }] },
    mine: { connections: [{ id: 'C3', state: 'ready' }] },
  };
  const asked = () => vi.mocked(get).mock.calls.map(([path]) => path.split('=')[1]);
  vi.mocked(get).mockImplementation(async (path) => {
    const id = path.split('=')[1];
    if (id === 'broken') throw new Error('down');
    return answers[id];
  });
  const stops = ['empty', 'gone', 'live', 'broken'].map((id) => connections.watch(id));
  stops.push(connections.watch('mine', false)); // a member's own agent: its events go to admins
  await vi.advanceTimersByTimeAsync(0);

  const after = async (ms: number) => {
    vi.mocked(get).mockClear();
    await vi.advanceTimersByTimeAsync(ms);
    for (let i = 0; i < 20; i++) connections.recheck();
    await vi.advanceTimersByTimeAsync(0);
    return asked();
  };
  expect(await after(9_000)).toEqual([]);
  expect(await after(1_000)).toEqual(['broken', 'mine']);
  expect(await after(1_000)).toEqual([]);
  expect(await after(109_000)).toEqual(['live', 'broken', 'mine']);
  for (const stop of stops) stop();
  expect(await after(600_000)).toEqual([]);
});
