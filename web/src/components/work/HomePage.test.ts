// @vitest-environment happy-dom
import { flushSync, mount, unmount } from 'svelte';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { Item } from '../../lib/types';

const { boardState, inboxState } = vi.hoisted(() => ({
  boardState: {
    plainItems: [] as Item[],
    items: {} as Record<string, Item>,
    needsMe: [],
    projectNeeds: [],
    needsTotal: 0,
    me: { account: { id: 'me', display_name: 'Alex Owner', handle: 'alex' } },
    now: new Date('2026-10-29T12:00:00Z'),
    prefs: { sweep_weekday: 4 },
    sections: [{ id: 'S1', name: 'Product', position: 1, private: false, color: null }],
    lists: {
      L1: { id: 'L1', section_id: 'S1', name: 'Sprint 1', position: 1, statuses: [], reference: false, private: false },
    },
    listsOf: () => [
      { id: 'L1', section_id: 'S1', name: 'Sprint 1', position: 1, statuses: [], reference: false, private: false },
    ],
    levelOn: () => 'edit',
    referenceListIds: () => new Set<string>(),
    accountName: () => 'Alex Owner',
    quickAddList: () => 'L1',
    rememberQuickAddList: vi.fn(),
    workspaceInboxList: () => 'L1',
    quickAdd: vi.fn(async () => true),
    aiAddOn: false,
    aiReady: false,
    rev: 1,
    open: vi.fn(),
    loadFailed: vi.fn(),
  },
  inboxState: {
    loaded: true,
    entries: [],
    unread: 0,
    open: vi.fn(),
  },
}));

vi.mock('../../lib/api', () => ({ get: vi.fn(async () => []) }));
vi.mock('../../lib/store.svelte', () => ({ board: boardState }));
vi.mock('../../lib/inbox.svelte', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../../lib/inbox.svelte')>();
  return { ...actual, inbox: inboxState };
});

import HomePage from './HomePage.svelte';

let target: HTMLDivElement;
let app: ReturnType<typeof mount>;

beforeEach(() => {
  boardState.plainItems = [];
  boardState.needsTotal = 0;
  location.hash = '#/home';
  target = document.createElement('div');
  document.body.appendChild(target);
  app = mount(HomePage, { target });
  flushSync();
});

afterEach(async () => {
  await unmount(app);
  target.remove();
});

describe('HomePage triage controls', () => {
  it('renders all six summary tiles as interactive buttons or links (no inert divs)', () => {
    const tiles = [...target.querySelectorAll('.work-tile')];
    expect(tiles).toHaveLength(6);
    expect(tiles.filter((t) => t.tagName === 'DIV')).toHaveLength(0);
    expect(tiles.filter((t) => t.tagName === 'BUTTON')).toHaveLength(5);
    expect(tiles.filter((t) => t.tagName === 'A')).toHaveLength(1);
    expect(tiles.find((t) => t.tagName === 'A')?.getAttribute('href')).toBe('#/inbox');
  });

  it('renders QuickAddBar with #quick-add and shows a single unified empty state when openCount is 0', () => {
    const quickAdd = target.querySelector<HTMLInputElement>('#quick-add');
    expect(quickAdd).not.toBeNull();

    const emptyLines = [...target.querySelectorAll('.work-main p.pad-row')];
    expect(emptyLines).toHaveLength(1);
    expect(emptyLines[0].textContent).toContain('Nothing due today');
    expect(emptyLines[0].textContent).toContain('Quick Add');
  });

  it('unfolds a folded bucket when clicking the Open tile', async () => {
    await unmount(app);
    const noDueItem: Item = {
      id: 'I_NONE',
      list_id: 'L1',
      parent_id: null,
      kind: 'task',
      title: 'Backlog task',
      body_md: '',
      status: null,
      priority: null,
      start_at: null,
      due_at: null,
      completed_at: null,
      waiting_on_account_id: null,
      acceptance_md: null,
      recurrence_id: null,
      occurrence_at: null,
      external_ref: null,
      position: 1,
      created_by: 'me',
      created_at: '2026-10-20T00:00:00Z',
      updated_at: '2026-10-20T00:00:00Z',
      archived_at: null,
      assignees: [{ id: 'me', handle: 'alex', display_name: 'Alex Owner', kind: 'person' }],
      tags: [],
      subtask_count: 0,
      comment_count: 0,
    };
    boardState.plainItems = [noDueItem];
    app = mount(HomePage, { target });
    flushSync();

    const noneHead = target.querySelector<HTMLButtonElement>('[data-bucket="none"] .work-group-head')!;
    expect(noneHead.getAttribute('aria-expanded')).toBe('false');

    const openTile = target.querySelector<HTMLButtonElement>('[data-tile="open"]')!;
    openTile.click();
    flushSync();
    expect(noneHead.getAttribute('aria-expanded')).toBe('true');
  });

  it('navigates to #/archive when clicking Done this week with no recent done items', () => {
    const doneTile = target.querySelector<HTMLButtonElement>('[data-tile="done"]')!;
    doneTile.click();
    expect(location.hash).toBe('#/archive');
  });
});
