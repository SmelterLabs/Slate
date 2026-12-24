// @vitest-environment happy-dom
// What the store sends when the signed-in person's zone (Tokyo) differs from the workspace's
// (Chicago). Only `fetch` and `EventSource` are faked (board/testkit.ts).
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { ev, item } from './fixtures';
import type { Item, Me } from './types';
import { FakeEventSource, ME, freshBoard, routes, settle, startLive, tearDown, urls, writes, type Board } from './board/testkit';

const TOKYO: Me = { ...ME, timezone: 'Asia/Tokyo', workspace_timezone: 'America/Chicago' };
let board: Board;

beforeEach(async () => {
  board = await freshBoard();
  routes.set('/me', () => TOKYO);
  routes.set('/items', () => [item()]);
  routes.set('PATCH /items/I1', (body) => ({ ...JSON.parse(JSON.stringify(board.items.I1)), ...(body as object) }) as Item);
  await startLive(board);
  await settle();
  // The store was loaded fresh, so its helpers are the fresh copies too.
  ({ parseQuickAdd } = await import('./quickadd'));
  ({ joinWhen } = await import('./when'));
  ({ scheduleTimezone, workspaceTimezone } = await import('./timezone'));
});
afterEach(() => tearDown(board));

let parseQuickAdd: typeof import('./quickadd').parseQuickAdd;
let joinWhen: typeof import('./when').joinWhen;
let scheduleTimezone: typeof import('./timezone').scheduleTimezone;
let workspaceTimezone: typeof import('./timezone').workspaceTimezone;
const now = new Date('2026-10-22T20:00:00Z'); // Fri Oct 23, 05:00 in Tokyo
const sent = () => writes().at(-1)?.body as Record<string, unknown>;

it('takes both zones from /me', () => {
  expect(workspaceTimezone()).toBe('Asia/Tokyo');
  expect(scheduleTimezone()).toBe('America/Chicago');
});

it('a picked due time is sent as its moment', async () => {
  await board.setDue('I1', joinWhen('2026-11-25', '09:00'));
  expect(sent()).toEqual({ due_at: '2026-11-25T00:00:00.000Z' });
  expect(board.items.I1.due_at).toBe('2026-11-25T00:00:00.000Z');
});

it('a bare day is sent bare and shown at once where the server will store it', async () => {
  board.items.I1.due_at = null;
  let shown: string | null = null;
  routes.set('PATCH /items/I1', (body) => {
    shown = board.items.I1.due_at;
    return { ...JSON.parse(JSON.stringify(board.items.I1)), ...(body as object) };
  });
  await board.reschedule('I1', '2026-10-28');
  expect(sent()).toEqual({ due_at: '2026-10-28' });
  expect(shown).toBe('2026-10-28T22:00:00.000Z'); // 17:00 in Chicago
});

it('a drag to another day keeps the clock time on the person’s calendar', async () => {
  board.items.I1.due_at = '2026-11-20T00:00:00Z'; // 9:00 on the 20th in Tokyo
  board.items.I1.due_date_only = false;
  await board.reschedule('I1', '2026-11-25');
  expect(sent()).toEqual({ due_at: '2026-11-25T00:00:00.000Z' });
});

it('snooze reads a bare date’s day on the workspace calendar', async () => {
  vi.setSystemTime(now);
  board.now = now;
  board.items.I1.due_at = '2026-10-24T22:00:00Z'; // the bare date Oct 24: tomorrow in Tokyo
  board.items.I1.due_date_only = true;
  await board.snooze('I1');
  expect(writes()).toEqual([]);
  expect(board.toast).toContain('already due tomorrow');
});

it('quick add and subtasks send a typed time as its moment', async () => {
  routes.set('POST /items', () => item({ id: 'N1' }));
  await board.quickAdd('L1', parseQuickAdd('Call today 4pm', now));
  expect(sent()).toMatchObject({ due_at: '2026-10-23T07:00:00.000Z' });
  await board.addSubtask('I1', parseQuickAdd('Call today 4pm', now), { refresh: false });
  expect(sent()).toMatchObject({ due_at: '2026-10-23T07:00:00.000Z' });
});

it('a repeating quick add makes a rule in the person’s zone', async () => {
  routes.set('POST /recurrences', () => ({ id: 'R1' }));
  await board.quickAdd('L1', parseQuickAdd('Standup every day 9am', now));
  expect(sent()).toMatchObject({ dtstart: '2026-10-23T00:00:00.000Z', timezone: 'Asia/Tokyo' });
});

it('AI add names the zone its words are in', async () => {
  board.me = { ...TOKYO, ai_add: true };
  routes.set('POST /items/ai', () => item({ id: 'N1' }));
  await board.aiAdd('L1', 'Call tomorrow at 4pm');
  expect(sent()).toMatchObject({ text: 'Call tomorrow at 4pm', timezone: 'Asia/Tokyo' });
});

describe('a card that starts Oct 28 while it is Oct 28 in Tokyo and Oct 27 in Chicago', () => {
  const at = new Date('2026-10-27T18:00:00Z'); // 03:00 in Tokyo, 13:00 in Chicago, 08:00 in Honolulu
  let zone: string | null; // the person's own, as the server holds it
  let workspace: string;
  let app: ReturnType<typeof import('svelte').mount>;
  let svelte: typeof import('svelte');
  let target: HTMLDivElement;
  const asked = () => urls.filter((u) => /\/items\?ids=/.test(u)).length;

  beforeEach(async () => {
    zone = 'Asia/Tokyo';
    workspace = 'America/Chicago';
    routes.set('PUT /me/timezone', (body) => {
      zone = (body as { timezone: string | null }).timezone;
      return { ...ME.account, timezone: zone };
    });
    // The server's own rule: later while the start day is ahead of today in the viewer's zone.
    const today = () => new Intl.DateTimeFormat('en-CA', { timeZone: zone ?? workspace }).format(at);
    routes.set('/items', () => [item({ start_at: '2026-10-28T22:00:00Z', later: '2026-10-28' > today() })]);
    vi.setSystemTime(at);
    board.me = { ...TOKYO, account: { ...ME.account, timezone: zone } };
    await board.refetchItems(['I1']);
    board.now = at;
    svelte = await import('svelte');
    const { default: Account } = await import('../components/settings/Account.svelte');
    target = document.createElement('div');
    document.body.appendChild(target);
    app = svelte.mount(Account, { target });
    svelte.flushSync();
  });
  afterEach(async () => {
    await svelte.unmount(app);
    target.remove();
  });

  async function pick(value: string) {
    const input = target.querySelector<HTMLInputElement>('input[role="combobox"]')!;
    input.value = value;
    input.dispatchEvent(new Event('input', { bubbles: true }));
    input.dispatchEvent(new FocusEvent('blur'));
    svelte.flushSync();
    input.closest('form')!.requestSubmit();
    await settle();
    svelte.flushSync();
  }

  it('is in Later or not by the zone just set, changed or cleared, with no reload', async () => {
    expect(board.openCount('L1')).toBe(1);
    const seen: [string, number][] = [];
    for (const value of ['', 'Asia/Tokyo', 'Pacific/Honolulu', 'Asia/Tokyo', '']) {
      await pick(value);
      expect(zone).toBe(value || null);
      seen.push([workspaceTimezone(), board.openCount('L1')]);
    }
    expect(seen).toEqual([
      ['America/Chicago', 0], ['Asia/Tokyo', 1], ['Pacific/Honolulu', 0], ['Asia/Tokyo', 1], ['America/Chicago', 0],
    ]);
  });

  it('asks for nothing again when the zone it reads in stays the same', async () => {
    await pick('');
    const before = asked();
    await pick('America/Chicago');
    expect(asked()).toBe(before);
  });

  it('follows the workspace’s zone for someone with none of their own', async () => {
    await pick('');
    workspace = 'Asia/Tokyo';
    FakeEventSource.last.emit(ev({ type: 'settings.changed', field: 'workspace.schedule', item_id: null, after: { timezone: 'Asia/Tokyo' } }));
    await vi.advanceTimersByTimeAsync(100);
    await settle();
    expect([workspaceTimezone(), board.openCount('L1')]).toEqual(['Asia/Tokyo', 1]);
  });
});
