// @vitest-environment happy-dom
import { mount, unmount } from 'svelte';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { LIST, item } from '../lib/fixtures';
import { defaultConfig, type Group } from '../lib/views';

vi.mock('../lib/api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../lib/api')>();
  return {
    ...actual,
    api: vi.fn(async () => undefined),
    get: vi.fn(async () => []),
    post: vi.fn(async () => ({})),
    patch: vi.fn(async () => ({})),
    put: vi.fn(async () => ({})),
  };
});

import { board } from '../lib/store.svelte';
import TableView from './TableView.svelte';

beforeEach(() => {
  board.me = {
    account: { id: 'me', handle: 'alex', display_name: 'Alex', kind: 'person', role: 'owner' },
    token_id: 'T1',
    scopes: ['admin'],
    prefs: {},
  };
  board.accounts = { me: { id: 'me', handle: 'alex', display_name: 'Alex', kind: 'person' } };
  board.lists = { L1: LIST };
  board.now = new Date('2026-10-29T12:00:00Z');
  board.selection = { kind: 'everything' };
});

describe('TableView ARIA sort headers', () => {
  it('sets aria-sort on sortable th elements and omits it on non-sortable columns', async () => {
    const scope = { kind: 'everything' as const };
    const config = {
      ...defaultConfig(scope),
      layout: 'table' as const,
      sort: [{ field: 'title' as const, dir: 'asc' as const }],
      card_fields: ['list', 'assignees', 'due', 'priority', 'tags'] as ('list' | 'assignees' | 'due' | 'priority' | 'tags')[],
    };
    const groups: Group[] = [{ key: 'all', title: 'All', items: [item()], drop: null }];

    const target = document.createElement('div');
    document.body.appendChild(target);
    const app = mount(TableView, { target, props: { groups, config, scope } });

    try {
      const ths = [...target.querySelectorAll<HTMLTableCellElement>('thead th')];
      const byText = (name: string) => ths.find((th) => th.textContent?.includes(name))!;

      expect(byText('Name').getAttribute('aria-sort')).toBe('ascending');
      expect(byText('Due date').getAttribute('aria-sort')).toBe('none');
      expect(byText('Start date').getAttribute('aria-sort')).toBe('none');
      expect(byText('Priority').getAttribute('aria-sort')).toBe('none');

      expect(byText('List').hasAttribute('aria-sort')).toBe(false);
      expect(byText('Status').hasAttribute('aria-sort')).toBe(false);
      expect(byText('Assignees').hasAttribute('aria-sort')).toBe(false);
      expect(byText('Tags').hasAttribute('aria-sort')).toBe(false);
    } finally {
      await unmount(app);
      target.remove();
    }
  });
});
