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
import ListLayout from './ListLayout.svelte';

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
  board.selection = { kind: 'list', id: 'L1' };
});

describe('ListLayout ARIA sort and rowgroup hierarchy', () => {
  it('sets aria-sort on sortable columnheaders and wraps group-head and Show more in role="row" / role="cell"', async () => {
    const config = {
      ...defaultConfig({ kind: 'list', id: 'L1' }),
      layout: 'list' as const,
      group_by: 'due' as const,
      sort: [{ field: 'due' as const, dir: 'desc' as const }],
    };
    const items = Array.from({ length: 101 }, (_, idx) => item({ id: `I${idx + 1}`, title: `Task ${idx + 1}` }));
    const groups: Group[] = [{ key: 'today', title: 'Today', items, drop: null }];

    const target = document.createElement('div');
    document.body.appendChild(target);
    const app = mount(ListLayout, { target, props: { groups, config, wide: true } });

    try {
      const headers = [...target.querySelectorAll<HTMLElement>('[role="columnheader"]')];
      const byText = (name: string) => headers.find((h) => h.textContent?.includes(name))!;

      expect(byText('Title').getAttribute('aria-sort')).toBe('none');
      expect(byText('Due').getAttribute('aria-sort')).toBe('descending');
      expect(byText('Priority').getAttribute('aria-sort')).toBe('none');
      expect(byText('List').hasAttribute('aria-sort')).toBe(false);
      expect(byText('Status').hasAttribute('aria-sort')).toBe(false);
      expect(byText('Who').hasAttribute('aria-sort')).toBe(false);
      expect(byText('Tags').hasAttribute('aria-sort')).toBe(false);

      const rowgroup = target.querySelector<HTMLElement>('[role="rowgroup"]')!;
      const directChildren = [...rowgroup.children].filter((el) => el.getAttribute('aria-hidden') !== 'true');
      expect(directChildren.length).toBe(102); // group-head row + 100 items + Show more row
      for (const child of directChildren) {
        expect(child.getAttribute('role')).toBe('row');
      }

      const groupHead = rowgroup.querySelector('button.group-head')!;
      const groupCell = groupHead.parentElement!;
      expect(groupCell.getAttribute('role')).toBe('cell');
      expect(groupCell.getAttribute('aria-colspan')).toBe(String(headers.length));
      expect(groupCell.parentElement!.getAttribute('role')).toBe('row');

      const showMore = rowgroup.querySelector('button.more')!;
      const moreCell = showMore.parentElement!;
      expect(moreCell.getAttribute('role')).toBe('cell');
      expect(moreCell.getAttribute('aria-colspan')).toBe(String(headers.length));
      expect(moreCell.parentElement!.getAttribute('role')).toBe('row');
    } finally {
      await unmount(app);
      target.remove();
    }
  });
});
