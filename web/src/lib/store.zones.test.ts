// @vitest-environment happy-dom
// What the store sends when the signed-in person's zone (Tokyo) differs from the workspace's
// (Chicago). Only `fetch` and `EventSource` are faked (board/testkit.ts).
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { item } from './fixtures';
import type { Item, Me } from './types';
import { ME, freshBoard, routes, settle, startLive, tearDown, writes, type Board } from './board/testkit';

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
