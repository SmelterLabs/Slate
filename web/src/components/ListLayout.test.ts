// @vitest-environment happy-dom
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { flushSync, mount, unmount } from 'svelte';
import ListLayout from './ListLayout.svelte';
import { board } from '../lib/store.svelte';
import { defaultConfig, type Group } from '../lib/views';
import { LIST, item } from '../lib/fixtures';
import type { CustomField } from '../lib/types';

const FIELDS: CustomField[] = [
  { id: 'cf_client', list_id: 'L1', name: 'Client', field_type: 'text', options: null, position: 0, created_at: '2026-11-01T00:00:00Z', updated_at: '2026-11-01T00:00:00Z' },
  { id: 'cf_ok', list_id: 'L1', name: 'Approved', field_type: 'checkbox', options: null, position: 1, created_at: '2026-11-01T00:00:00Z', updated_at: '2026-11-01T00:00:00Z' },
];

describe('ListLayout toggleable columns', () => {
  let target: HTMLDivElement;

  beforeEach(() => {
    target = document.createElement('div');
    document.body.appendChild(target);
    board.lists = {
      L1: { ...LIST, custom_fields: FIELDS },
      L2: { ...LIST, id: 'L2', name: 'Other', custom_fields: [] },
    };
    board.accounts = {
      u1: { id: 'u1', handle: 'alex', display_name: 'Alex', kind: 'person' },
    };
    board.clearSelection();
  });

  afterEach(() => {
    target.remove();
    vi.restoreAllMocks();
  });

  it('respects Customize column toggles including Description, Latest comment, and list custom fields', () => {
    const ensureSpy = vi.spyOn(board, 'ensureColumnData').mockResolvedValue();
    const it1 = item({
      id: 'I1',
      list_id: 'L1',
      title: 'Review vendor quote',
      body_md: 'Check pricing tiers and renewal terms',
      comment_count: 1,
      latest_comment: {
        id: 'C1',
        author_id: 'u1',
        author_handle: 'alex',
        author_kind: 'person',
        snippet: 'Approved by finance',
        created_at: '2026-11-01T10:00:00Z',
        edited_at: null,
      },
      custom_fields: { cf_client: 'Harbor', cf_ok: true },
    });
    const groups: Group[] = [{ key: 'all', title: 'All', items: [it1], drop: null }];
    const config = {
      ...defaultConfig({ kind: 'list', id: 'L1' }),
      layout: 'list' as const,
      group_by: 'none' as const,
      columns: ['due', 'description', 'latest_comment', 'cf:cf_client', 'cf:cf_ok'],
    };

    const app = mount(ListLayout, {
      target,
      props: { groups, config, wide: false, scope: { kind: 'list', id: 'L1' } },
    });
    try {
      flushSync();
      const headCols = [...target.querySelectorAll('.row.head [data-col]')].map((el) => el.getAttribute('data-col'));
      expect(headCols).toEqual(['due', 'description', 'latest_comment', 'cf:cf_client', 'cf:cf_ok']);
      expect(headCols).not.toContain('status');
      expect(headCols).not.toContain('priority');
      expect(headCols).not.toContain('tags');
      expect(ensureSpy).toHaveBeenCalledWith(['I1'], { description: true, latestComment: true });

      const row = target.querySelector('[data-item="I1"]')!;
      expect(row.querySelector('[data-col="description"]')?.textContent?.trim()).toBe('Check pricing tiers and renewal terms');
      expect(row.querySelector('[data-col="latest_comment"]')?.textContent).toContain('Alex:');
      expect(row.querySelector('[data-col="latest_comment"]')?.textContent).toContain('Approved by finance');
      expect(row.querySelector('[data-col="cf:cf_client"]')?.textContent?.trim()).toBe('Harbor');
      expect(row.querySelector('[data-col="cf:cf_ok"]')?.textContent?.trim()).toBe('✓');
    } finally {
      unmount(app);
    }
  });

  it('keeps Description and Latest comment off by default and scopes custom fields to their own list', () => {
    const ensureSpy = vi.spyOn(board, 'ensureColumnData').mockResolvedValue();
    const groups: Group[] = [{ key: 'all', title: 'All', items: [item({ id: 'I1', list_id: 'L1' })], drop: null }];
    const config = {
      ...defaultConfig({ kind: 'list', id: 'L2' }),
      layout: 'list' as const,
      group_by: 'none' as const,
      columns: ['status', 'cf:cf_client'],
    };

    const app = mount(ListLayout, {
      target,
      props: { groups, config, wide: false, scope: { kind: 'list', id: 'L2' } },
    });
    try {
      const headCols = [...target.querySelectorAll('.row.head [data-col]')].map((el) => el.getAttribute('data-col'));
      expect(headCols).toEqual(['status']);
      expect(ensureSpy).not.toHaveBeenCalled();
    } finally {
      unmount(app);
    }
  });

  it('hides the redundant Status column when grouped by status', () => {
    const groups: Group[] = [{ key: 'st_open', title: 'To do', items: [item({ id: 'I1', list_id: 'L1' })], drop: null }];
    const config = {
      ...defaultConfig({ kind: 'list', id: 'L1' }),
      layout: 'list' as const,
      group_by: 'status' as const,
      columns: ['status', 'due', 'priority'],
    };

    const app = mount(ListLayout, {
      target,
      props: { groups, config, wide: false, scope: { kind: 'list', id: 'L1' } },
    });
    try {
      const headCols = [...target.querySelectorAll('.row.head [data-col]')].map((el) => el.getAttribute('data-col'));
      const rowCols = [...target.querySelectorAll('[data-item="I1"] [data-col]')].map((el) => el.getAttribute('data-col'));
      expect(headCols).toEqual(['due', 'priority']);
      expect(rowCols).toEqual(['due', 'priority']);
    } finally {
      unmount(app);
    }
  });

  it('reorders columns via header pointer drag while preserving hidden status and avoiding row drags', () => {
    const setConfigSpy = vi.spyOn(board, 'setConfig').mockImplementation(() => {});
    const groups: Group[] = [{ key: 'st_open', title: 'To do', items: [item({ id: 'I1', list_id: 'L1' })], drop: null }];
    const config = {
      ...defaultConfig({ kind: 'list', id: 'L1' }),
      layout: 'list' as const,
      group_by: 'status' as const,
      columns: ['status', 'due', 'priority'],
    };

    const app = mount(ListLayout, {
      target,
      props: { groups, config, wide: false, scope: { kind: 'list', id: 'L1' } },
    });
    try {
      const dueHead = target.querySelector<HTMLElement>('.row.head [data-col="due"]')!;
      const prioHead = target.querySelector<HTMLElement>('.row.head [data-col="priority"]')!;
      vi.spyOn(dueHead, 'getBoundingClientRect').mockReturnValue({
        left: 200,
        right: 345,
        top: 0,
        bottom: 28,
        width: 145,
        height: 28,
        x: 200,
        y: 0,
        toJSON: () => ({}),
      });
      vi.spyOn(prioHead, 'getBoundingClientRect').mockReturnValue({
        left: 353,
        right: 429,
        top: 0,
        bottom: 28,
        width: 76,
        height: 28,
        x: 353,
        y: 0,
        toJSON: () => ({}),
      });

      const prioBtn = prioHead.querySelector<HTMLButtonElement>('button')!;
      prioBtn.dispatchEvent(
        new PointerEvent('pointerdown', { bubbles: true, cancelable: true, button: 0, pointerId: 4, clientX: 390, clientY: 14 }),
      );
      window.dispatchEvent(new PointerEvent('pointermove', { bubbles: true, pointerId: 4, clientX: 215, clientY: 14 }));
      flushSync();
      expect(dueHead.classList.contains('col-drop-before')).toBe(true);

      window.dispatchEvent(new PointerEvent('pointerup', { bubbles: true, pointerId: 4, clientX: 215, clientY: 14 }));
      flushSync();

      // Hidden `status` stays preserved while `priority` moves before `due`.
      expect(setConfigSpy).toHaveBeenCalledWith({ columns: ['status', 'priority', 'due'] });
    } finally {
      unmount(app);
    }
  });

  it('applies custom and live-resized column widths to --list-cols and --list-min-w and resets on double-click', () => {
    const setConfigSpy = vi.spyOn(board, 'setConfig').mockImplementation(() => {});
    const groups: Group[] = [{ key: 'all', title: 'All', items: [item({ id: 'I1', list_id: 'L1' })], drop: null }];
    const config = {
      ...defaultConfig({ kind: 'list', id: 'L1' }),
      layout: 'list' as const,
      group_by: 'none' as const,
      columns: ['status', 'due'],
      column_widths: { title: 300, due: 200 },
    };

    const app = mount(ListLayout, {
      target,
      props: { groups, config, wide: false, scope: { kind: 'list', id: 'L1' } },
    });
    try {
      const table = target.querySelector<HTMLElement>('.table')!;
      expect(table.style.getPropertyValue('--list-cols')).toBe('300px 110px 200px');
      expect(table.style.getPropertyValue('--list-min-w')).toBe(`${300 + 110 + 200 + 2 * 8 + 24}px`);

      const statusHead = target.querySelector<HTMLElement>('.row.head [data-col="status"]')!;
      const statusHandle = target.querySelector<HTMLElement>('[data-col-resize="status"]')!;
      vi.spyOn(statusHead, 'getBoundingClientRect').mockReturnValue({
        left: 308,
        right: 418,
        top: 0,
        bottom: 28,
        width: 110,
        height: 28,
        x: 308,
        y: 0,
        toJSON: () => ({}),
      });

      statusHandle.dispatchEvent(
        new PointerEvent('pointerdown', { bubbles: true, cancelable: true, button: 0, pointerId: 2, clientX: 418 }),
      );
      window.dispatchEvent(new PointerEvent('pointermove', { bubbles: true, pointerId: 2, clientX: 468 }));
      flushSync();

      // Live width updates --list-cols and --list-min-w immediately without calling setConfig.
      expect(setConfigSpy).not.toHaveBeenCalled();
      expect(table.style.getPropertyValue('--list-cols')).toBe('300px 160px 200px');
      expect(table.style.getPropertyValue('--list-min-w')).toBe(`${300 + 160 + 200 + 2 * 8 + 24}px`);

      window.dispatchEvent(new PointerEvent('pointerup', { bubbles: true, pointerId: 2, clientX: 468 }));
      flushSync();
      expect(setConfigSpy).toHaveBeenCalledTimes(1);
      expect(setConfigSpy).toHaveBeenCalledWith({ column_widths: { due: 200, status: 160, title: 300 } });

      // Double-click title resize handle removes only title from column_widths.
      const titleHandle = target.querySelector<HTMLElement>('[data-col-resize="title"]')!;
      titleHandle.dispatchEvent(new MouseEvent('dblclick', { bubbles: true, cancelable: true }));
      flushSync();
      expect(setConfigSpy).toHaveBeenLastCalledWith({ column_widths: { due: 200 } });
    } finally {
      unmount(app);
    }
  });

  it('does not shrink a flexible List Title wider than 800px when pressed or dragged right', () => {
    const setConfigSpy = vi.spyOn(board, 'setConfig').mockImplementation(() => {});
    const groups: Group[] = [{ key: 'all', title: 'All', items: [item({ id: 'I1', list_id: 'L1' })], drop: null }];
    const config = {
      ...defaultConfig({ kind: 'list', id: 'L1' }),
      layout: 'list' as const,
      group_by: 'none' as const,
      columns: ['due'],
    };

    const app = mount(ListLayout, {
      target,
      props: { groups, config, wide: false, scope: { kind: 'list', id: 'L1' } },
    });
    try {
      const table = target.querySelector<HTMLElement>('.table')!;
      const titleHead = target.querySelector<HTMLElement>('.row.head [data-col-head="title"]')!;
      const titleHandle = target.querySelector<HTMLElement>('[data-col-resize="title"]')!;
      vi.spyOn(titleHead, 'getBoundingClientRect').mockReturnValue({
        left: 0, right: 940, top: 0, bottom: 28, width: 940, height: 28, x: 0, y: 0, toJSON: () => ({}),
      });

      // Dragging right from 940px must not snap Title down to 800px or commit.
      titleHandle.dispatchEvent(
        new PointerEvent('pointerdown', { bubbles: true, cancelable: true, button: 0, pointerId: 7, clientX: 940 }),
      );
      window.dispatchEvent(new PointerEvent('pointermove', { bubbles: true, pointerId: 7, clientX: 1000 }));
      flushSync();
      expect(table.style.getPropertyValue('--list-cols')).toBe('minmax(220px, 3fr) 145px');
      window.dispatchEvent(new PointerEvent('pointerup', { bubbles: true, pointerId: 7, clientX: 1000 }));
      flushSync();
      expect(setConfigSpy).not.toHaveBeenCalled();

      // Dragging left below 800px narrows Title cleanly.
      titleHandle.dispatchEvent(
        new PointerEvent('pointerdown', { bubbles: true, cancelable: true, button: 0, pointerId: 8, clientX: 940 }),
      );
      window.dispatchEvent(new PointerEvent('pointermove', { bubbles: true, pointerId: 8, clientX: 700 }));
      flushSync();
      expect(table.style.getPropertyValue('--list-cols')).toBe('700px 145px');
      window.dispatchEvent(new PointerEvent('pointerup', { bubbles: true, pointerId: 8, clientX: 700 }));
      flushSync();
      expect(setConfigSpy).toHaveBeenCalledTimes(1);
      expect(setConfigSpy).toHaveBeenCalledWith({ column_widths: { title: 700 } });
    } finally {
      unmount(app);
    }
  });
});
