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
import BoardView from './BoardView.svelte';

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

describe('BoardView ARIA hierarchy', () => {
  it('exposes role="region" on columns, role="list" on .cards, and role="listitem" on direct card children', async () => {
    const scope = { kind: 'list' as const, id: 'L1' };
    const config = defaultConfig(scope);
    const items = Array.from({ length: 26 }, (_, idx) => item({ id: `I${idx + 1}`, title: `Task ${idx + 1}` }));
    const groups: Group[] = [
      { key: 'todo', title: 'To do', items, drop: { kind: 'status', status: LIST.statuses[0] } },
    ];

    const target = document.createElement('div');
    document.body.appendChild(target);
    const app = mount(BoardView, {
      target,
      props: { groups, config, wide: false, scope, viewKey: 'list:L1', canAdd: true },
    });

    try {
      const col = target.querySelector<HTMLElement>('.column[data-group="todo"]')!;
      expect(col.getAttribute('role')).toBe('region');
      expect(col.getAttribute('aria-label')).toBe('To do');

      const cardsEl = col.querySelector<HTMLElement>('.cards')!;
      expect(cardsEl.getAttribute('role')).toBe('list');
      expect(cardsEl.getAttribute('aria-label')).toBe('To do tasks');

      const directChildren = [...cardsEl.children].filter((el) => el.getAttribute('aria-hidden') !== 'true');
      expect(directChildren).toHaveLength(25);
      for (const child of directChildren) {
        expect(child.getAttribute('role')).toBe('listitem');
        expect(child.matches('.card[data-item]')).toBe(true);
      }

      // Show more and ColumnAdd stay inside the column but outside the role="list" container.
      expect(cardsEl.querySelector('button.more')).toBeNull();
      expect(cardsEl.querySelector('.col-add-btn')).toBeNull();
      expect(col.querySelector('button.more')).not.toBeNull();
      expect(col.querySelector('.col-add-btn')).not.toBeNull();
    } finally {
      await unmount(app);
      target.remove();
    }
  });
});
