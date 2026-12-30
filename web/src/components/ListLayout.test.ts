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
});
