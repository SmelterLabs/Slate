import { beforeEach, describe, expect, it, vi } from 'vitest';
import { baseConfig, type Group, type ViewConfig } from './views';
import type { Item, Status } from './types';

const board = vi.hoisted(() => ({
  items: {} as Record<string, Item>,
  viewGroups: [] as Group[],
  selection: { kind: 'list', id: 'L1' } as { kind: 'everything' } | { kind: 'section'; id: string } | { kind: 'list'; id: string },
  active: {
    key: 'default:list:L1',
    saved: null,
    name: 'Default',
    config: null as unknown as ViewConfig,
    dirty: false,
  },
  focusId: null as string | null,
  reposition: vi.fn(async () => true),
  applyDrop: vi.fn(async () => undefined),
  announce: vi.fn(),
}));

vi.mock('./store.svelte', () => ({ board }));

import { changeItemStatus, moveItemAcrossGroups, moveItemInGroup, reorderMeta } from './reorder';

const ST_TODO: Status = { id: 'S1', name: 'To do', kind: 'open', color: '#999', position: 0 };
const ST_PROG: Status = { id: 'S2', name: 'In progress', kind: 'active', color: '#3b82f6', position: 1 };
const ST_DONE: Status = { id: 'S3', name: 'Done', kind: 'done', color: '#22c55e', position: 2 };

function makeItem(id: string, title: string, position: number, listId = 'L1', status: Status = ST_TODO): Item {
  return {
    id,
    list_id: listId,
    title,
    position,
    status,
    priority: null,
    due_at: null,
    due_date_only: false,
    start_at: null,
    tags: [],
    assignees: [],
    parent_id: null,
    subtask_count: 0,
    comment_count: 0,
    body_md: '',
    blocked: false,
    archived_at: null,
    created_at: '2026-01-01T00:00:00Z',
    updated_at: '2026-01-01T00:00:00Z',
  } as unknown as Item;
}

function setupBoard(sortField: 'manual' | 'due' = 'manual') {
  const i1 = makeItem('I1', 'First task', 1024);
  const i2 = makeItem('I2', 'Second task', 2048);
  const i3 = makeItem('I3', 'Third task', 3072);
  const foreign = makeItem('I4', 'Brought in task', 4096, 'L2');

  board.items = { I1: i1, I2: i2, I3: i3, I4: foreign };
  board.selection = { kind: 'list', id: 'L1' };
  const cfg = baseConfig();
  cfg.group_by = 'status';
  cfg.sort = [{ field: sortField, dir: 'asc' }];
  board.active.config = cfg;
  board.viewGroups = [
    { key: 'S1', title: 'To do', items: [i1, i2, i3, foreign], drop: { kind: 'status', status: ST_TODO } },
    { key: 'nodrop', title: 'Readonly', items: [], drop: null },
    { key: 'S2', title: 'In progress', items: [], drop: { kind: 'status', status: ST_PROG } },
    { key: 'S3', title: 'Done', items: [], drop: { kind: 'status', status: ST_DONE } },
  ];
}

beforeEach(() => {
  board.reposition.mockClear();
  board.applyDrop.mockClear();
  board.announce.mockClear();
  board.focusId = null;
  setupBoard('manual');
});

describe('reorderMeta', () => {
  it('computes manual reorder bounds and skips non-droppable adjacent groups', () => {
    const m1 = reorderMeta('I1', board.viewGroups, board.active.config, board.selection);
    expect(m1.manual).toBe(true);
    expect(m1.index).toBe(0);
    expect(m1.total).toBe(3); // excludes brought-in I4 from L2
    expect(m1.canMoveUp).toBe(false);
    expect(m1.canMoveDown).toBe(true);
    expect(m1.prevGroup).toBeNull();
    expect(m1.nextGroup?.key).toBe('S2'); // skipped nodrop

    const m2 = reorderMeta('I2', board.viewGroups, board.active.config, board.selection);
    expect(m2.canMoveUp).toBe(true);
    expect(m2.canMoveDown).toBe(true);

    const m3 = reorderMeta('I3', board.viewGroups, board.active.config, board.selection);
    expect(m3.canMoveUp).toBe(true);
    expect(m3.canMoveDown).toBe(false);
  });

  it('disables manual reorder when active sort is not manual', () => {
    setupBoard('due');
    const m2 = reorderMeta('I2', board.viewGroups, board.active.config, board.selection);
    expect(m2.manual).toBe(false);
    expect(m2.canMoveUp).toBe(false);
    expect(m2.canMoveDown).toBe(false);
    expect(m2.nextGroup?.key).toBe('S2');
  });

  it('respects cross-list guardrail on a list page for brought-in cards', () => {
    const m4 = reorderMeta('I4', board.viewGroups, board.active.config, board.selection);
    expect(m4.manual).toBe(false);
    expect(m4.canMoveUp).toBe(false);
    expect(m4.canMoveDown).toBe(false);
  });
});

describe('reorder actions', () => {
  it('moveItemInGroup computes slotFor writes, calls board.reposition, and announces position', async () => {
    const moved = await moveItemInGroup('I1', 1);
    expect(moved).toBe(true);
    expect(board.reposition).toHaveBeenCalledWith([{ id: 'I1', position: 2560 }]);
    expect(board.announce).toHaveBeenCalledWith('Moved First task to position 2 of 3 in To do');

    // Moving first item up does nothing.
    board.reposition.mockClear();
    expect(await moveItemInGroup('I1', -1)).toBe(false);
    expect(board.reposition).not.toHaveBeenCalled();
  });

  it('moveItemAcrossGroups invokes board.applyDrop on the adjacent droppable group and announces it', async () => {
    const moved = await moveItemAcrossGroups('I1', 1);
    expect(moved).toBe(true);
    expect(board.applyDrop).toHaveBeenCalledWith('I1', { kind: 'status', status: ST_PROG }, 'S1');
    expect(board.announce).toHaveBeenCalledWith('Moved First task to In progress');

    // No previous group for first column.
    board.applyDrop.mockClear();
    expect(await moveItemAcrossGroups('I1', -1)).toBe(false);
    expect(board.applyDrop).not.toHaveBeenCalled();
  });

  it('changeItemStatus invokes board.applyDrop with status drop and announces the change', async () => {
    const changed = await changeItemStatus('I1', ST_DONE);
    expect(changed).toBe(true);
    expect(board.applyDrop).toHaveBeenCalledWith('I1', { kind: 'status', status: ST_DONE });
    expect(board.announce).toHaveBeenCalledWith('Changed First task status to Done');

    // Selecting the current status is a no-op.
    board.applyDrop.mockClear();
    expect(await changeItemStatus('I1', ST_TODO)).toBe(false);
    expect(board.applyDrop).not.toHaveBeenCalled();
  });
});
