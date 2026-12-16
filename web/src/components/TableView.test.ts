// @vitest-environment happy-dom
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { flushSync, mount, unmount } from 'svelte';
import TableView from './TableView.svelte';
import { board } from '../lib/store.svelte';
import { defaultConfig, type Group } from '../lib/views';
import type { Item, List } from '../lib/types';

const list: List = {
  id: 'L1',
  section_id: 'S1',
  name: 'Todo',
  slug: 'todo',
  position: 0,
  default_status_id: 'st-open',
  created_at: '2026-11-01T00:00:00Z',
  archived_at: null,
  statuses: [
    { id: 'st-open', name: 'To do', kind: 'open', color: '#64748b' },
    { id: 'st-done', name: 'Done', kind: 'done', color: '#22c55e' },
  ],
};

function makeItem(id: string, title: string, extra: Partial<Item> = {}): Item {
  return {
    id,
    list_id: 'L1',
    parent_id: null,
    kind: 'task',
    title,
    body_md: '',
    status: list.statuses[0],
    priority: 'normal',
    start_at: null,
    due_at: null,
    completed_at: null,
    waiting_on_account_id: null,
    acceptance_md: null,
    recurrence_id: null,
    occurrence_at: null,
    external_ref: null,
    position: 0,
    created_by: 'u1',
    created_at: '2026-11-01T00:00:00Z',
    updated_at: '2026-11-01T00:00:00Z',
    archived_at: null,
    assignees: [],
    tags: [],
    subtask_count: 0,
    comment_count: 0,
    ...extra,
  };
}

describe('TableView', () => {
  let target: HTMLDivElement;

  beforeEach(() => {
    target = document.createElement('div');
    document.body.appendChild(target);
    board.lists = { L1: list };
    board.clearSelection();
  });

  afterEach(() => {
    target.remove();
    vi.restoreAllMocks();
  });

  it('opens a task when clicking anywhere on the row and supports Later group folding + column sorting', () => {
    const openSpy = vi.spyOn(board, 'open').mockResolvedValue();
    const setConfigSpy = vi.spyOn(board, 'setConfig').mockImplementation(() => {});
    const it1 = makeItem('I1', 'Draft roadmap');
    const it2 = makeItem('I2', 'Deferred item', { later: true });
    const groups: Group[] = [
      { key: 'all', title: 'All', items: [it1], drop: null },
      { key: 'later', title: 'Later', hint: 'Deferred', items: [it2], drop: null },
    ];
    const config = {
      ...defaultConfig({ kind: 'list', id: 'L1' }),
      layout: 'table' as const,
      group_by: 'none' as const,
      card_fields: ['status', 'assignees', 'due', 'priority', 'tags'] as ReturnType<typeof defaultConfig>['card_fields'],
    };

    const app = mount(TableView, { target, props: { groups, config, scope: { kind: 'list', id: 'L1' } } });
    try {
      // Later starts folded even when group_by === 'none'.
      expect(target.querySelector('tr[data-item="I1"]')).toBeTruthy();
      expect(target.querySelector('tr[data-item="I2"]')).toBeNull();

      // Expand Later group.
      const laterHead = target.querySelector<HTMLButtonElement>('tbody[data-group="later"] .group-head');
      expect(laterHead?.getAttribute('aria-expanded')).toBe('false');
      laterHead?.click();
      flushSync();
      expect(target.querySelector('tr[data-item="I2"]')).toBeTruthy();

      // Click-to-open on a non-interactive cell of the row.
      const prioCell = target.querySelector<HTMLTableCellElement>('tr[data-item="I1"] td.t-priority');
      prioCell?.click();
      expect(openSpy).toHaveBeenCalledWith('I1');

      // Keyboard Enter on focused row opens the task.
      const row = target.querySelector<HTMLTableRowElement>('tr[data-item="I1"]');
      row?.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true }));
      expect(openSpy).toHaveBeenCalledTimes(2);

      // Clicking a sortable column header updates sort.
      const nameSort = target.querySelector<HTMLButtonElement>('thead th.t-title button');
      nameSort?.click();
      expect(setConfigSpy).toHaveBeenCalledWith({
        sort: [
          { field: 'title', dir: 'asc' },
          { field: 'manual', dir: 'asc' },
        ],
      });
    } finally {
      unmount(app);
    }
  });
});
