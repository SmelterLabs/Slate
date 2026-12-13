// @vitest-environment happy-dom
import { flushSync, mount, unmount } from 'svelte';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { LIST } from '../lib/fixtures';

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
import FavoritesBar from './FavoritesBar.svelte';

beforeEach(() => {
  vi.clearAllMocks();
  board.sections = [
    { id: 'S1', name: 'Work', slug: 'work', audience: 'work', position: 0, archived_at: null, created_at: '2026-10-20T00:00:00Z' },
  ];
  board.lists = {
    L1: { ...LIST, id: 'L1', section_id: 'S1', name: 'Roadmap', position: 0 },
  };
  board.items = {};
  board.views = {};
  board.favorites = [];
});

describe('FavoritesBar', () => {
  it('renders nothing when zero favorites are pinned and renders chips when at least one is pinned', async () => {
    const target = document.createElement('div');
    document.body.appendChild(target);
    const app = mount(FavoritesBar, { target });

    expect(target.querySelector('.favbar')).toBeNull();

    board.favorites = [{
      id: 'F1',
      kind: 'list',
      target_id: 'L1',
      position: 0,
      created_at: '2026-10-20T00:00:00Z',
      name: 'Roadmap',
      scope_kind: 'list',
      scope_id: 'L1',
      available: true,
    }];
    flushSync();

    const bar = target.querySelector('.favbar');
    expect(bar).toBeTruthy();
    expect(bar?.textContent).toContain('Roadmap');

    await unmount(app);
    target.remove();
  });
});
