// @vitest-environment happy-dom
// The live activity box's lines (lib/liveactivity.svelte.ts) and how the stream hands them over:
// an `item.activity` message has no id, so it must not touch the cursor, the reducer or the task.
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { ev } from './fixtures';
import { FakeEventSource, calls, deferred, freshBoard, routes, settle, startLive, tearDown, type Board } from './board/testkit';
import { LIVE_KEEP, mergeLines, type LiveApproval } from './liveactivity.svelte';
import type { SlateEvent } from './types';

const line = (n: number, text = `line ${n}`) => ({ at: `2026-01-01T00:00:${String(n).padStart(2, '0')}.000Z`, text });
const approval = (overrides: Partial<LiveApproval> = {}): LiveApproval => ({
  request_id: 'ap-1',
  tool: 'terminal',
  command: 'rm -rf /tmp/demo',
  description: 'Clean temp dir',
  choices: ['once', 'session', 'deny'],
  at: line(2).at,
  decided: null,
  ...overrides,
});

describe('mergeLines', () => {
  it('adds new lines in time order and shows a line once', () => {
    const have = [line(1), line(2)];
    expect(mergeLines(have, [line(2), line(3)])).toEqual([line(1), line(2), line(3)]);
    expect(mergeLines(have, [line(1)])).toBe(have);
    expect(mergeLines([line(3)], [line(1)])).toEqual([line(1), line(3)]);
  });
  it('keeps the newest lines only', () => {
    const many = Array.from({ length: LIVE_KEEP + 5 }, (_, n) => ({ at: new Date(Date.UTC(2026, 0, 1, 0, 0, n)).toISOString(), text: `t${n}` }));
    const kept = mergeLines([], many);
    expect(kept).toHaveLength(LIVE_KEEP);
    expect(kept.at(-1)!.text).toBe(`t${LIVE_KEEP + 4}`);
  });
});

describe('the stream', () => {
  let board: Board;
  beforeEach(async () => {
    board = await freshBoard();
    await startLive(board);
    await settle();
  });
  afterEach(() => tearDown(board));

  it('an id-less item.activity fills the box and leaves the cursor, the reducer and the task alone', async () => {
    const { liveActivity } = await import('./liveactivity.svelte');
    FakeEventSource.last.emit(ev({ field: 'title', after: 'Fixed' }));
    await vi.advanceTimersByTimeAsync(1);
    const cursor = board.lastEventId;
    const heard: string[] = [];
    board.onEvent((e) => heard.push(e.type));
    const asked = calls.length;

    const said = { type: 'item.activity', item_id: 'I1', subject_id: 'I1', actor_id: 'A_agent', at: line(1).at, after: { lines: [line(1, 'terminal: ls')] } };
    FakeEventSource.last.emit(said as unknown as SlateEvent);
    await vi.advanceTimersByTimeAsync(60);
    await settle();

    expect(liveActivity.lines.I1).toEqual([line(1, 'terminal: ls')]);
    expect(board.lastEventId).toBe(cursor);
    expect(heard).toEqual([]);
    expect(calls.length).toBe(asked);

    routes.set('/work/I1/activity', () => ({
      by: 'A_agent',
      lines: [line(1, 'terminal: ls'), line(2, 'read_file: a.md')],
      approval: {
        request_id: 'ap-1',
        tool: 'terminal',
        command: 'rm -rf /tmp/demo',
        description: 'Clean temp dir',
        choices: ['once', 'session', 'deny'],
        at: line(2).at,
        decided: null,
      },
    }));
    await liveActivity.load('I1');
    expect(liveActivity.lines.I1.map((l) => l.text)).toEqual(['terminal: ls', 'read_file: a.md']);
    expect(liveActivity.approvals.I1?.request_id).toBe('ap-1');

    const cleared = { type: 'item.activity', item_id: 'I1', subject_id: 'I1', actor_id: 'A_agent', at: line(3).at, after: { approval: null } };
    FakeEventSource.last.emit(cleared as unknown as SlateEvent);
    await vi.advanceTimersByTimeAsync(60);
    await settle();
    expect(liveActivity.approvals.I1).toBeNull();

    liveActivity.clear('I1');
    expect(liveActivity.lines.I1).toBeUndefined();
    expect(liveActivity.approvals.I1).toBeUndefined();
  });

  it('a slow load() does not overwrite a newer approval from take()', async () => {
    const { liveActivity } = await import('./liveactivity.svelte');
    const pending = deferred<unknown>();
    routes.set('/work/I1/activity', () => pending.promise);

    const loading = liveActivity.load('I1');
    liveActivity.take({
      item_id: 'I1',
      after: {
        lines: [line(3, 'newer line')],
        approval: approval({ request_id: 'ap-2', command: 'echo newer' }),
      },
    });

    pending.resolve({
      lines: [line(1, 'older line')],
      approval: approval({ request_id: 'ap-1', command: 'echo older' }),
    });
    await loading;

    expect(liveActivity.lines.I1.map((l) => l.text)).toEqual(['older line', 'newer line']);
    expect(liveActivity.approvals.I1?.request_id).toBe('ap-2');
  });

  it('a slow load() does not overwrite an approval decided by item.approval_decided', async () => {
    const { liveActivity } = await import('./liveactivity.svelte');
    liveActivity.take({ item_id: 'I1', after: { approval: approval({ request_id: 'ap-1' }) } });

    const pending = deferred<unknown>();
    routes.set('/work/I1/activity', () => pending.promise);
    const loading = liveActivity.load('I1');

    FakeEventSource.last.emit(
      ev({
        type: 'item.approval_decided',
        item_id: 'I1',
        actor_id: 'A_alex',
        at: line(4).at,
        after: { for: ['A_agent'], request_id: 'ap-1', choice: 'deny' },
      }),
    );
    await vi.advanceTimersByTimeAsync(1);
    expect(liveActivity.approvals.I1?.decided).toEqual({
      choice: 'deny',
      by: 'alex',
      at: line(4).at,
    });

    pending.resolve({
      lines: [line(1, 'from snapshot')],
      approval: approval({ request_id: 'ap-1', decided: null }),
    });
    await loading;

    expect(liveActivity.lines.I1.map((l) => l.text)).toEqual(['from snapshot']);
    expect(liveActivity.approvals.I1?.decided).toEqual({
      choice: 'deny',
      by: 'alex',
      at: line(4).at,
    });
  });

  it('item.approval_decided ignores non-matching request_ids', async () => {
    const { liveActivity } = await import('./liveactivity.svelte');
    liveActivity.take({ item_id: 'I1', after: { approval: approval({ request_id: 'ap-1' }) } });

    FakeEventSource.last.emit(
      ev({
        type: 'item.approval_decided',
        item_id: 'I1',
        actor_id: 'A_alex',
        at: line(4).at,
        after: { for: ['A_agent'], request_id: 'ap-other', choice: 'once' },
      }),
    );
    await vi.advanceTimersByTimeAsync(1);
    expect(liveActivity.approvals.I1?.decided).toBeNull();
  });

  it('a slow load() does not repopulate state after clear() or reset()', async () => {
    const { liveActivity } = await import('./liveactivity.svelte');

    const pendingClear = deferred<unknown>();
    routes.set('/work/I1/activity', () => pendingClear.promise);
    const loadForClear = liveActivity.load('I1');
    liveActivity.clear('I1');
    pendingClear.resolve({ lines: [line(1)], approval: approval() });
    await loadForClear;
    expect(liveActivity.lines.I1).toBeUndefined();
    expect(liveActivity.approvals.I1).toBeUndefined();

    const pendingReset = deferred<unknown>();
    routes.set('/work/I1/activity', () => pendingReset.promise);
    const loadForReset = liveActivity.load('I1');
    liveActivity.reset();
    pendingReset.resolve({ lines: [line(2)], approval: approval() });
    await loadForReset;
    expect(liveActivity.lines).toEqual({});
    expect(liveActivity.approvals).toEqual({});
  });
});
