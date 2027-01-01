// @vitest-environment happy-dom
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { flushSync, mount, unmount } from 'svelte';
import TableView from './TableView.svelte';
import { board } from '../lib/store.svelte';
import { defaultConfig, type Group } from '../lib/views';
import type { Item, List, SavedView } from '../lib/types';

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

    const app = mount(TableView, { target, props: { groups, config, scope: { kind: 'list', id: 'L1' }, viewKey: 'list:L1' } });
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

  it('keeps Description and Latest comment off by default and does not request on-demand column data', () => {
    const ensureSpy = vi.spyOn(board, 'ensureColumnData').mockResolvedValue();
    const it1 = makeItem('I1', 'Draft roadmap', { body_md: undefined, has_body: true, comment_count: 2 });
    const groups: Group[] = [{ key: 'all', title: 'All', items: [it1], drop: null }];
    const config = { ...defaultConfig({ kind: 'list', id: 'L1' }), layout: 'table' as const, group_by: 'none' as const };

    const app = mount(TableView, { target, props: { groups, config, scope: { kind: 'list', id: 'L1' }, viewKey: 'list:L1' } });
    try {
      const cols = [...target.querySelectorAll('thead th[data-col]')].map((el) => el.getAttribute('data-col'));
      expect(cols).toEqual(['status', 'assignees', 'due', 'priority', 'tags']);
      expect(cols).not.toContain('description');
      expect(cols).not.toContain('latest_comment');
      expect(ensureSpy).not.toHaveBeenCalled();
    } finally {
      unmount(app);
    }
  });

  it('renders toggled built-in columns (Description inline edit, Latest comment snippet) and triggers on-demand loading', async () => {
    const ensureSpy = vi.spyOn(board, 'ensureColumnData').mockResolvedValue();
    const updateSpy = vi.spyOn(board, 'update').mockResolvedValue(true);
    const openSpy = vi.spyOn(board, 'open').mockResolvedValue();
    board.accounts = {
      u1: { id: 'u1', handle: 'alex', display_name: 'Alex', kind: 'person' },
    };
    const it1 = makeItem('I1', 'Ship onboarding', {
      body_md: 'Initial **plan** for rollout',
      comment_count: 1,
      latest_comment: {
        id: 'C1',
        author_id: 'u1',
        author_handle: 'alex',
        author_kind: 'person',
        snippet: 'Looks good to ship tomorrow',
        created_at: '2026-11-01T12:00:00Z',
        edited_at: null,
      },
    });
    const groups: Group[] = [{ key: 'all', title: 'All', items: [it1], drop: null }];
    const config = {
      ...defaultConfig({ kind: 'everything' }),
      layout: 'table' as const,
      group_by: 'none' as const,
      columns: ['list', 'start', 'description', 'latest_comment'],
    };

    const app = mount(TableView, { target, props: { groups, config, scope: { kind: 'everything' }, viewKey: 'everything' } });
    try {
      flushSync();
      const cols = [...target.querySelectorAll('thead th[data-col]')].map((el) => el.getAttribute('data-col'));
      expect(cols).toEqual(['list', 'start', 'description', 'latest_comment']);
      expect(ensureSpy).toHaveBeenCalledWith(['I1'], { description: true, latestComment: true });

      // Description preview & click-to-edit inline save
      const descBtn = target.querySelector<HTMLButtonElement>('td[data-col="description"] .t-desc-btn')!;
      expect(descBtn.textContent?.trim()).toBe('Initial plan for rollout');
      descBtn.click();
      flushSync();
      const descInput = target.querySelector<HTMLInputElement>('td[data-col="description"] input.t-desc-edit')!;
      descInput.value = 'Updated rollout notes';
      descInput.dispatchEvent(new Event('input', { bubbles: true }));
      descInput.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true }));
      flushSync();
      expect(updateSpy).toHaveBeenCalledWith('I1', { body_md: 'Updated rollout notes' });

      // Latest comment read-only snippet opens the card on click
      const commentBtn = target.querySelector<HTMLButtonElement>('td[data-col="latest_comment"] .t-comment-btn')!;
      expect(commentBtn.textContent).toContain('Alex:');
      expect(commentBtn.textContent).toContain('Looks good to ship tomorrow');
      commentBtn.click();
      expect(openSpy).toHaveBeenCalledWith('I1');
    } finally {
      unmount(app);
    }
  });

  it('renders and inline-edits list-scoped custom fields in TableView and hides them on other lists', async () => {
    const fields = [
      { id: 'cf_text', list_id: 'L1', name: 'Client', field_type: 'text' as const, options: null, position: 0, created_at: '2026-11-01T00:00:00Z', updated_at: '2026-11-01T00:00:00Z' },
      { id: 'cf_drop', list_id: 'L1', name: 'Stage', field_type: 'dropdown' as const, options: ['Draft', 'Active'], position: 1, created_at: '2026-11-01T00:00:00Z', updated_at: '2026-11-01T00:00:00Z' },
      { id: 'cf_num', list_id: 'L1', name: 'Budget', field_type: 'number' as const, options: null, position: 2, created_at: '2026-11-01T00:00:00Z', updated_at: '2026-11-01T00:00:00Z' },
      { id: 'cf_chk', list_id: 'L1', name: 'Approved', field_type: 'checkbox' as const, options: null, position: 3, created_at: '2026-11-01T00:00:00Z', updated_at: '2026-11-01T00:00:00Z' },
    ];
    board.lists = {
      L1: { ...list, custom_fields: fields },
      L2: { ...list, id: 'L2', name: 'Other', custom_fields: [] },
    };
    const updateSpy = vi.spyOn(board, 'update').mockResolvedValue(true);
    const it1 = makeItem('I1', 'Launch Q2', {
      custom_fields: { cf_text: 'Harbor', cf_drop: 'Draft', cf_num: 1200, cf_chk: false },
    });
    const groups: Group[] = [{ key: 'all', title: 'All', items: [it1], drop: null }];
    const config = {
      ...defaultConfig({ kind: 'list', id: 'L1' }),
      layout: 'table' as const,
      group_by: 'none' as const,
      columns: ['status', 'cf:cf_text', 'cf:cf_drop', 'cf:cf_num', 'cf:cf_chk'],
    };

    const app = mount(TableView, { target, props: { groups, config, scope: { kind: 'list', id: 'L1' }, viewKey: 'list:L1' } });
    try {
      const cols = [...target.querySelectorAll('thead th[data-col]')].map((el) => el.getAttribute('data-col'));
      expect(cols).toEqual(['status', 'cf:cf_text', 'cf:cf_drop', 'cf:cf_num', 'cf:cf_chk']);

      // Hover/arm the row to mount text/dropdown/number inline inputs.
      const row = target.querySelector<HTMLTableRowElement>('tr[data-item="I1"]')!;
      row.dispatchEvent(new Event('mouseenter', { bubbles: true }));
      flushSync();

      const textInput = row.querySelector<HTMLInputElement>('td[data-col="cf:cf_text"] input')!;
      textInput.focus();
      textInput.value = 'Northstar';
      textInput.dispatchEvent(new Event('input', { bubbles: true }));
      textInput.blur();
      await vi.waitFor(() => expect(updateSpy).toHaveBeenCalledWith('I1', { custom_fields: { cf_text: 'Northstar' } }));

      const dropSelect = row.querySelector<HTMLSelectElement>('td[data-col="cf:cf_drop"] select')!;
      dropSelect.value = 'Active';
      dropSelect.dispatchEvent(new Event('change', { bubbles: true }));
      await vi.waitFor(() => expect(updateSpy).toHaveBeenCalledWith('I1', { custom_fields: { cf_drop: 'Active' } }));

      const numInput = row.querySelector<HTMLInputElement>('td[data-col="cf:cf_num"] input')!;
      numInput.focus();
      numInput.value = '2500';
      numInput.dispatchEvent(new Event('input', { bubbles: true }));
      numInput.blur();
      await vi.waitFor(() => expect(updateSpy).toHaveBeenCalledWith('I1', { custom_fields: { cf_num: 2500 } }));

      const chkInput = row.querySelector<HTMLInputElement>('td[data-col="cf:cf_chk"] input[type="checkbox"]')!;
      chkInput.click();
      await vi.waitFor(() => expect(updateSpy).toHaveBeenCalledWith('I1', { custom_fields: { cf_chk: true } }));
    } finally {
      unmount(app);
    }

    // Same columns config on L2 (or multi-list scope) never shows L1's custom fields.
    const appOther = mount(TableView, { target, props: { groups, config, scope: { kind: 'list', id: 'L2' }, viewKey: 'list:L2' } });
    try {
      const cols = [...target.querySelectorAll('thead th[data-col]')].map((el) => el.getAttribute('data-col'));
      expect(cols).toEqual(['status']);
    } finally {
      unmount(appOther);
    }
  });

  it('reorders columns via header pointer drag without triggering sort or row drops, materializing default columns', () => {
    const setConfigSpy = vi.spyOn(board, 'setConfig').mockImplementation(() => {});
    const applyDropSpy = vi.spyOn(board, 'applyDrop').mockResolvedValue(undefined);
    const groups: Group[] = [
      { key: 'open', title: 'Open', items: [makeItem('I1', 'Task A')], drop: { kind: 'status_kind', value: 'open' } },
    ];
    const config = {
      ...defaultConfig({ kind: 'list', id: 'L1' }),
      layout: 'table' as const,
      group_by: 'status' as const,
    };
    delete config.columns;

    const app = mount(TableView, { target, props: { groups, config, scope: { kind: 'list', id: 'L1' }, viewKey: 'list:L1' } });
    try {
      const titleHead = target.querySelector<HTMLElement>('thead th[data-col-head="title"]')!;
      expect(titleHead.classList.contains('col-draggable')).toBe(false);

      const headers = [...target.querySelectorAll<HTMLElement>('thead th[data-col]')];
      headers.forEach((el, idx) => {
        vi.spyOn(el, 'getBoundingClientRect').mockReturnValue({
          left: 100 + idx * 120,
          right: 220 + idx * 120,
          top: 0,
          bottom: 32,
          width: 120,
          height: 32,
          x: 100 + idx * 120,
          y: 0,
          toJSON: () => ({}),
        });
      });

      const prioHead = target.querySelector<HTMLElement>('thead th[data-col="priority"]')!;
      const statusHead = target.querySelector<HTMLElement>('thead th[data-col="status"]')!;
      const prioBtn = prioHead.querySelector<HTMLButtonElement>('button')!;

      // Drag starting right on the sortable `<button>` label of Priority toward left half of Status.
      prioBtn.dispatchEvent(
        new PointerEvent('pointerdown', { bubbles: true, cancelable: true, button: 0, pointerId: 3, clientX: 500, clientY: 16 }),
      );
      window.dispatchEvent(new PointerEvent('pointermove', { bubbles: true, pointerId: 3, clientX: 120, clientY: 16 }));
      flushSync();
      expect(prioHead.classList.contains('col-dragging')).toBe(true);
      expect(statusHead.classList.contains('col-drop-before')).toBe(true);

      window.dispatchEvent(new PointerEvent('pointerup', { bubbles: true, pointerId: 3, clientX: 120, clientY: 16 }));
      flushSync();

      expect(applyDropSpy).not.toHaveBeenCalled();
      expect(setConfigSpy).toHaveBeenCalledTimes(1);
      expect(setConfigSpy).toHaveBeenCalledWith({
        columns: ['priority', 'status', 'assignees', 'due', 'tags'],
      });
      // Immediate stray click on sortable header right after drag must not trigger sort.
      prioBtn.click();
      expect(setConfigSpy).toHaveBeenCalledTimes(1);
    } finally {
      unmount(app);
    }
  });

  it('resizes columns live with pointer events, commits once on release, and resets on double-click', () => {
    const setConfigSpy = vi.spyOn(board, 'setConfig').mockImplementation(() => {});
    const groups: Group[] = [{ key: 'all', title: 'All', items: [makeItem('I1', 'Task A')], drop: null }];
    const config = {
      ...defaultConfig({ kind: 'list', id: 'L1' }),
      layout: 'table' as const,
      group_by: 'none' as const,
      column_widths: { due: 180 },
    };

    const app = mount(TableView, { target, props: { groups, config, scope: { kind: 'list', id: 'L1' }, viewKey: 'list:L1' } });
    try {
      const table = target.querySelector<HTMLTableElement>('table.grid-table')!;
      expect(table.classList.contains('has-col-widths')).toBe(true);

      const titleHead = target.querySelector<HTMLElement>('thead th[data-col-head="title"]')!;
      const titleHandle = target.querySelector<HTMLElement>('[data-col-resize="title"]')!;
      vi.spyOn(titleHead, 'getBoundingClientRect').mockReturnValue({
        left: 0,
        right: 260,
        top: 0,
        bottom: 32,
        width: 260,
        height: 32,
        x: 0,
        y: 0,
        toJSON: () => ({}),
      });

      titleHandle.dispatchEvent(
        new PointerEvent('pointerdown', { bubbles: true, cancelable: true, button: 0, pointerId: 1, clientX: 260 }),
      );
      window.dispatchEvent(new PointerEvent('pointermove', { bubbles: true, pointerId: 1, clientX: 340 }));
      flushSync();

      // Live preview updates width on header and cells without calling setConfig yet.
      expect(setConfigSpy).not.toHaveBeenCalled();
      expect(titleHead.style.getPropertyValue('--col-w')).toBe('340px');
      expect(target.querySelector<HTMLElement>('tr[data-item="I1"] td.t-title')?.style.getPropertyValue('--col-w')).toBe('340px');

      // Release commits once with merged column_widths.
      window.dispatchEvent(new PointerEvent('pointerup', { bubbles: true, pointerId: 1, clientX: 340 }));
      flushSync();
      expect(setConfigSpy).toHaveBeenCalledTimes(1);
      expect(setConfigSpy).toHaveBeenCalledWith({ column_widths: { due: 180, title: 340 } });

      // Clicking the handle does not sort.
      titleHandle.click();
      expect(setConfigSpy).toHaveBeenCalledTimes(1);

      // Double-clicking the due resize handle resets due (removing its key -> undefined when last).
      const dueHandle = target.querySelector<HTMLElement>('[data-col-resize="due"]')!;
      dueHandle.dispatchEvent(new MouseEvent('dblclick', { bubbles: true, cancelable: true }));
      flushSync();
      expect(setConfigSpy).toHaveBeenCalledTimes(2);
      expect(setConfigSpy).toHaveBeenLastCalledWith({ column_widths: undefined });
    } finally {
      unmount(app);
    }
  });

  it('does not flicker on bare pointerdown and keeps sibling columns held during and after release without saving them', () => {
    const prevMe = board.me;
    const prevSelection = board.selection;
    board.me = {
      account: { id: 'me', handle: 'alex', display_name: 'Alex', kind: 'person', role: 'owner' },
      token_id: 'T1',
      scopes: ['admin'],
      prefs: {},
      ai_add: false,
      inbox_list_id: 'L1',
    };
    board.selection = { kind: 'list', id: 'L1' };
    board.views = {};
    board.viewId = null;
    board.revert();
    const setConfigSpy = vi.spyOn(board, 'setConfig');
    const groups: Group[] = [{ key: 'all', title: 'All', items: [makeItem('I1', 'Task A')], drop: null }];

    const app = mount(TableView, {
      target,
      props: {
        groups,
        get config() {
          return { ...board.active.config, layout: 'table' as const, group_by: 'none' as const };
        },
        scope: { kind: 'list', id: 'L1' },
        viewKey: 'list:L1',
      },
    });
    try {
      const table = target.querySelector<HTMLTableElement>('table.grid-table')!;
      const titleHead = target.querySelector<HTMLElement>('thead th[data-col-head="title"]')!;
      const dueHead = target.querySelector<HTMLElement>('thead th[data-col="due"]')!;
      const dueHandle = target.querySelector<HTMLElement>('[data-col-resize="due"]')!;
      vi.spyOn(titleHead, 'getBoundingClientRect').mockReturnValue({
        left: 0, right: 380, top: 0, bottom: 32, width: 380, height: 32, x: 0, y: 0, toJSON: () => ({}),
      });
      vi.spyOn(dueHead, 'getBoundingClientRect').mockReturnValue({
        left: 500, right: 660, top: 0, bottom: 32, width: 160, height: 32, x: 500, y: 0, toJSON: () => ({}),
      });

      // Bare pointerdown + pointerup without moving must not switch table to has-col-widths or save.
      dueHandle.dispatchEvent(
        new PointerEvent('pointerdown', { bubbles: true, cancelable: true, button: 0, pointerId: 5, clientX: 660 }),
      );
      flushSync();
      expect(table.classList.contains('has-col-widths')).toBe(false);
      window.dispatchEvent(new PointerEvent('pointerup', { bubbles: true, pointerId: 5, clientX: 660 }));
      flushSync();
      expect(setConfigSpy).not.toHaveBeenCalled();

      // Moving freezes sibling Title at 380px during the drag; release saves only Due while holding Title at 380px.
      dueHandle.dispatchEvent(
        new PointerEvent('pointerdown', { bubbles: true, cancelable: true, button: 0, pointerId: 6, clientX: 660 }),
      );
      window.dispatchEvent(new PointerEvent('pointermove', { bubbles: true, pointerId: 6, clientX: 720 }));
      flushSync();
      expect(table.classList.contains('has-col-widths')).toBe(true);
      expect(titleHead.style.getPropertyValue('--col-w')).toBe('380px');
      expect(dueHead.style.getPropertyValue('--col-w')).toBe('220px');

      window.dispatchEvent(new PointerEvent('pointerup', { bubbles: true, pointerId: 6, clientX: 720 }));
      flushSync();
      expect(setConfigSpy).toHaveBeenCalledTimes(1);
      expect(setConfigSpy).toHaveBeenCalledWith({ column_widths: { due: 220 } });
      expect(board.active.config.column_widths).toEqual({ due: 220 });
      expect(titleHead.style.getPropertyValue('--col-w')).toBe('380px');
      expect(dueHead.style.getPropertyValue('--col-w')).toBe('220px');

      // Resetting the last custom width clears held sibling widths too.
      dueHandle.dispatchEvent(new MouseEvent('dblclick', { bubbles: true, cancelable: true }));
      flushSync();
      expect(setConfigSpy).toHaveBeenLastCalledWith({ column_widths: undefined });
      expect(board.active.config.column_widths).toBeUndefined();
      expect(table.classList.contains('has-col-widths')).toBe(false);
      expect(titleHead.style.getPropertyValue('--col-w')).toBe('');
    } finally {
      board.revert();
      board.me = prevMe;
      board.selection = prevSelection;
      unmount(app);
    }
  });

  it('never applies widths held in one view to another view that has its own saved width', () => {
    const prevMe = board.me;
    const prevSelection = board.selection;
    board.me = {
      account: { id: 'me', handle: 'alex', display_name: 'Alex', kind: 'person', role: 'owner' },
      token_id: 'T1',
      scopes: ['admin'],
      prefs: {},
      ai_add: false,
      inbox_list_id: 'L1',
    };
    board.selection = { kind: 'list', id: 'L1' };
    const view = (id: string, position: number, column_widths?: Record<string, number>): SavedView => ({
      id,
      name: id,
      scope_kind: 'list',
      scope_id: 'L1',
      position,
      config: { ...defaultConfig({ kind: 'list', id: 'L1' }), layout: 'table', group_by: 'none', column_widths },
      owner_id: null,
      shared: true,
      created_at: '2026-11-01T00:00:00Z',
      updated_at: '2026-11-01T00:00:00Z',
      archived_at: null,
    });
    board.views = { A: view('A', 0), B: view('B', 1, { title: 300 }) };
    board.viewId = 'A';
    const groups: Group[] = [{ key: 'all', title: 'All', items: [makeItem('I1', 'Task A')], drop: null }];

    const app = mount(TableView, {
      target,
      props: {
        groups,
        get config() {
          return board.active.config;
        },
        scope: { kind: 'list', id: 'L1' },
        get viewKey() {
          return board.active.key;
        },
      },
    });
    const width = (key: string) =>
      target.querySelector<HTMLElement>(`thead th[data-col-head="${key}"]`)!.style.getPropertyValue('--col-w');
    try {
      const statusHead = target.querySelector<HTMLElement>('thead th[data-col="status"]')!;
      vi.spyOn(statusHead, 'getBoundingClientRect').mockReturnValue({
        left: 380, right: 470, top: 0, bottom: 32, width: 90, height: 32, x: 380, y: 0, toJSON: () => ({}),
      });
      target.querySelector<HTMLElement>('[data-col-resize="due"]')!.dispatchEvent(
        new PointerEvent('pointerdown', { bubbles: true, cancelable: true, button: 0, pointerId: 7, clientX: 660 }),
      );
      window.dispatchEvent(new PointerEvent('pointermove', { bubbles: true, pointerId: 7, clientX: 720 }));
      window.dispatchEvent(new PointerEvent('pointerup', { bubbles: true, pointerId: 7, clientX: 720 }));
      flushSync();
      expect(width('status')).toBe('90px');
      expect(width('due')).not.toBe('');

      board.viewId = 'B';
      flushSync();
      expect(width('title')).toBe('300px');
      expect(width('status')).toBe('');
      expect(width('due')).toBe('');

      // Back in A only its own resized column is fixed: the held widths are gone, not parked.
      board.viewId = 'A';
      flushSync();
      expect(width('due')).not.toBe('');
      expect(width('status')).toBe('');
      expect(width('title')).toBe('');
    } finally {
      unmount(app);
      board.viewId = 'A';
      board.revert();
      board.views = {};
      board.viewId = null;
      board.me = prevMe;
      board.selection = prevSelection;
    }
  });

  it('portals TagEditor suggestions and DatePicker popovers outside narrowed resized Table cells', async () => {
    const updateSpy = vi.spyOn(board, 'update').mockResolvedValue(true);
    vi.spyOn(board, 'loadTags').mockResolvedValue();
    board.tags = [
      { id: 't1', name: 'urgent-ops', color: null },
      { id: 't2', name: 'design', color: null },
    ];
    board.now = new Date('2026-11-23T16:00:00Z');
    const groups: Group[] = [{ key: 'all', title: 'All', items: [makeItem('I1', 'Task A')], drop: null }];
    const config = {
      ...defaultConfig({ kind: 'list', id: 'L1' }),
      layout: 'table' as const,
      group_by: 'none' as const,
      columns: ['due', 'tags'],
      column_widths: { due: 80, tags: 90 },
    };

    const app = mount(TableView, { target, props: { groups, config, scope: { kind: 'list', id: 'L1' }, viewKey: 'list:L1' } });
    try {
      const row = target.querySelector<HTMLTableRowElement>('tr[data-item="I1"]')!;
      row.dispatchEvent(new Event('mouseenter', { bubbles: true }));
      flushSync();

      // Open TagEditor suggestions in the narrowed Tags column: portaled under document.body with real coordinates even at phone width.
      const origMatchMedia = window.matchMedia;
      window.matchMedia = vi.fn().mockImplementation((query: string) => ({
        matches: query.includes('760px'),
        media: query,
        onchange: null,
        addListener: () => {},
        removeListener: () => {},
        addEventListener: () => {},
        removeEventListener: () => {},
        dispatchEvent: () => false,
      }));
      try {
        const tagInput = row.querySelector<HTMLInputElement>('td[data-col="tags"] input[aria-label="Add tag"]')!;
        tagInput.focus();
        flushSync();
        const suggest = document.body.querySelector<HTMLUListElement>('ul.suggest.floating');
        expect(suggest).not.toBeNull();
        expect(row.contains(suggest)).toBe(false);
        expect(suggest!.style.top).toMatch(/^\d+px$/);
        expect(suggest!.style.left).toMatch(/^\d+px$/);
        const designBtn = [...suggest!.querySelectorAll<HTMLButtonElement>('button')].find((b) =>
          b.textContent?.includes('#design'),
        )!;
        designBtn.click();
        flushSync();
        await vi.waitFor(() => expect(updateSpy).toHaveBeenCalledWith('I1', { tags: ['design'] }));
      } finally {
        window.matchMedia = origMatchMedia;
      }

      // Open DatePicker in the narrowed Due column: portaled under document.body.
      const dueBtn = row.querySelector<HTMLButtonElement>('td[data-col="due"] .datepick-value')!;
      dueBtn.click();
      flushSync();
      const datePop = document.body.querySelector<HTMLDivElement>('.datepick-pop.floating');
      expect(datePop).not.toBeNull();
      expect(row.contains(datePop)).toBe(false);
      const todayPick = [...datePop!.querySelectorAll<HTMLButtonElement>('button.pick')].find(
        (b) => b.textContent?.trim() === 'Today',
      )!;
      todayPick.click();
      flushSync();
      await vi.waitFor(() => expect(updateSpy).toHaveBeenCalledWith('I1', { due_at: '2026-11-23' }));
    } finally {
      unmount(app);
    }
  });
});
