// @vitest-environment happy-dom
import { flushSync, mount, unmount } from 'svelte';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { LIST } from '../lib/fixtures';

const patchMock = vi.fn(async () => ({}));

vi.mock('../lib/api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../lib/api')>();
  return {
    ...actual,
    api: vi.fn(async () => undefined),
    get: vi.fn(async () => []),
    post: vi.fn(async () => ({})),
    patch: (...args: unknown[]) => patchMock(...(args as [])),
    put: vi.fn(async () => ({})),
  };
});

import { board } from '../lib/store.svelte';
import Toolbar from './Toolbar.svelte';

beforeEach(() => {
  vi.clearAllMocks();
  board.me = {
    account: { id: 'me', handle: 'alex', display_name: 'Alex', kind: 'person', role: 'owner' },
    token_id: 'T1',
    scopes: ['admin'],
    prefs: {},
    ai_add: false,
    inbox_list_id: 'L1',
  };
  board.sections = [
    { id: 'S1', name: 'Personal', slug: 'personal', audience: 'personal', position: 0, archived_at: null, created_at: '2026-10-20T00:00:00Z' },
    { id: 'S2', name: 'Work', slug: 'work', audience: 'work', position: 1, archived_at: null, created_at: '2026-10-20T00:00:00Z' },
  ];
  board.lists = {
    L1: { ...LIST, id: 'L1', section_id: 'S1', name: 'Todo', position: 0 },
    L2: { ...LIST, id: 'L2', section_id: 'S2', name: 'Roadmap', position: 0 },
  };
  board.items = {};
  board.selection = { kind: 'list', id: 'L1' };
  board.views = {};
  board.viewId = null;
  board.revert();
});

describe('Toolbar compact chrome and gating', () => {
  it('omits top-level Subtasks and Closed buttons, keeps them in Customize, and shows active badge count', async () => {
    const target = document.createElement('div');
    document.body.appendChild(target);
    const app = mount(Toolbar, { target, props: { canAdd: true } });

    expect(target.querySelector('button[title="Show subtasks as their own cards"]')).toBeNull();
    expect(target.querySelector('button[title="Show tasks closed on earlier days"]')).toBeNull();

    const customizeBtn = target.querySelector<HTMLButtonElement>('button[title="Customize"]')!;
    expect(customizeBtn.querySelector('.pill')).toBeNull();

    customizeBtn.click();
    flushSync();

    const panel = document.querySelector<HTMLElement>('[aria-label="Customize view"]')!;
    expect(panel).not.toBeNull();

    const switches = [...panel.querySelectorAll<HTMLInputElement>('input[role="switch"]')];
    const subtasksSwitch = switches.find((el) => el.closest('label')?.textContent?.includes('Subtasks as their own cards'))!;
    const closedSwitch = switches.find((el) => el.closest('label')?.textContent?.includes('Closed items'))!;
    expect(subtasksSwitch).toBeTruthy();
    expect(closedSwitch).toBeTruthy();

    subtasksSwitch.checked = true;
    subtasksSwitch.dispatchEvent(new Event('change', { bubbles: true }));
    flushSync();
    expect(customizeBtn.querySelector('.pill')?.textContent).toBe('1');
    expect(customizeBtn.classList.contains('active')).toBe(true);

    closedSwitch.checked = true;
    closedSwitch.dispatchEvent(new Event('change', { bubbles: true }));
    flushSync();
    expect(customizeBtn.querySelector('.pill')?.textContent).toBe('2');

    await unmount(app);
    target.remove();
  });

  it('hides + Task when canAdd is false and renders it when canAdd is true', async () => {
    const target = document.createElement('div');
    document.body.appendChild(target);

    const readonly = mount(Toolbar, { target, props: { canAdd: false } });
    expect(target.querySelector('.add-task')).toBeNull();
    await unmount(readonly);

    const editable = mount(Toolbar, { target, props: { canAdd: true } });
    expect(target.querySelector('.add-task')).not.toBeNull();
    await unmount(editable);
    target.remove();
  });

  it('offers Cross-section cards in Customize on list scopes and counts it in the badge when enabled', async () => {
    const target = document.createElement('div');
    document.body.appendChild(target);
    const app = mount(Toolbar, { target, props: { canAdd: true } });

    const customizeBtn = target.querySelector<HTMLButtonElement>('button[title="Customize"]')!;
    customizeBtn.click();
    flushSync();

    const group = document.querySelector<HTMLElement>('[aria-label="Cross-section cards"]')!;
    expect(group).not.toBeNull();
    const workChip = [...group.querySelectorAll('button')].find((b) => b.textContent?.includes('Work'))!;
    expect(workChip.getAttribute('aria-pressed')).toBe('false');

    workChip.click();
    await vi.waitFor(() => expect(patchMock).toHaveBeenCalled());
    flushSync();

    expect(board.alsoShowFor('L1').sections).toEqual(['S2']);
    expect(customizeBtn.querySelector('.pill')?.textContent).toBe('1');

    await unmount(app);
    target.remove();
  });

  it('shows toggleable built-in and list-scoped custom field columns in Customize for Table and List views', async () => {
    board.lists.L1 = {
      ...board.lists.L1,
      custom_fields: [
        { id: 'cf1', list_id: 'L1', name: 'Client', field_type: 'text', options: null, position: 0, created_at: '2026-10-20T00:00:00Z', updated_at: '2026-10-20T00:00:00Z' },
        { id: 'cf2', list_id: 'L1', name: 'Budget', field_type: 'number', options: null, position: 1, created_at: '2026-10-20T00:00:00Z', updated_at: '2026-10-20T00:00:00Z' },
      ],
    };
    board.lists.L2 = { ...board.lists.L2, custom_fields: [] };
    board.setLens({ layout: 'table' });

    const target = document.createElement('div');
    document.body.appendChild(target);
    const app = mount(Toolbar, { target, props: { canAdd: true } });

    try {
      target.querySelector<HTMLButtonElement>('button[title="Customize"]')!.click();
      flushSync();

      const colChips = [...document.querySelectorAll<HTMLLabelElement>('[data-customize-columns] label')];
      const labels = colChips.map((l) => l.textContent?.trim());
      expect(labels).toEqual(['Status', 'Assignees', 'Due date', 'Start date', 'Priority', 'Tags', 'Description', 'Latest comment']);
      expect(labels).not.toContain('List');

      // Description and Latest comment start off by default.
      const chipInput = (name: string) =>
        [...document.querySelectorAll<HTMLLabelElement>('[aria-label="Customize view"] .cz-chip')]
          .find((l) => l.textContent?.trim() === name)!
          .querySelector<HTMLInputElement>('input')!;
      expect(chipInput('Description').checked).toBe(false);
      expect(chipInput('Latest comment').checked).toBe(false);
      expect(chipInput('Status').checked).toBe(true);

      // L1 custom fields appear on L1.
      const cfLabels = [...document.querySelectorAll<HTMLLabelElement>('[data-customize-custom-fields] label')].map((l) => l.textContent?.trim());
      expect(cfLabels).toEqual(['Client', 'Budget']);
      expect(chipInput('Client').checked).toBe(false);

      // Toggle Description and Client on, Status off -> saved into view config.columns.
      chipInput('Description').click();
      chipInput('Client').click();
      chipInput('Status').click();
      flushSync();
      expect(board.active.config.columns).toContain('description');
      expect(board.active.config.columns).toContain('cf:cf1');
      expect(board.active.config.columns).not.toContain('status');

      // Switching to L2 hides L1's custom fields completely.
      board.selection = { kind: 'list', id: 'L2' };
      board.setLens({ layout: 'list' });
      flushSync();
      expect(document.querySelector('[data-customize-custom-fields]')).toBeNull();

      // Multi-list scope shows the List column and never shows custom fields.
      board.selection = { kind: 'everything' };
      board.setLens({ layout: 'table' });
      flushSync();
      const multiLabels = [...document.querySelectorAll<HTMLLabelElement>('[data-customize-columns] label')].map((l) => l.textContent?.trim());
      expect(multiLabels).toContain('List');
      expect(document.querySelector('[data-customize-custom-fields]')).toBeNull();
    } finally {
      await unmount(app);
      target.remove();
    }
  });

  it('preserves custom column order when toggling columns on or off in Customize', async () => {
    board.lists.L1 = {
      ...board.lists.L1,
      custom_fields: [
        { id: 'cf1', list_id: 'L1', name: 'Client', field_type: 'text', options: null, position: 0, created_at: '2026-10-20T00:00:00Z', updated_at: '2026-10-20T00:00:00Z' },
      ],
    };
    board.setLens({ layout: 'table' });
    board.setConfig({ columns: ['priority', 'cf:cf1', 'due', 'status'] });

    const target = document.createElement('div');
    document.body.appendChild(target);
    const app = mount(Toolbar, { target, props: { canAdd: true } });

    try {
      target.querySelector<HTMLButtonElement>('button[title="Customize"]')!.click();
      flushSync();

      const chipInput = (name: string) =>
        [...document.querySelectorAll<HTMLLabelElement>('[aria-label="Customize view"] .cz-chip')]
          .find((l) => l.textContent?.trim() === name)!
          .querySelector<HTMLInputElement>('input')!;

      // Enabling a new column appends at the end without re-sorting existing custom order.
      chipInput('Description').click();
      flushSync();
      expect(board.active.config.columns).toEqual(['priority', 'cf:cf1', 'due', 'status', 'description']);

      // Hiding a column removes only that column.
      chipInput('Due date').click();
      flushSync();
      expect(board.active.config.columns).toEqual(['priority', 'cf:cf1', 'status', 'description']);

      // Re-enabling appends at the end.
      chipInput('Due date').click();
      flushSync();
      expect(board.active.config.columns).toEqual(['priority', 'cf:cf1', 'status', 'description', 'due']);

      // In List layout grouped by status, toggling another column keeps hidden `status` in its custom position.
      board.setLens({ layout: 'list' });
      flushSync();
      chipInput('Tags').click();
      flushSync();
      expect(board.active.config.columns).toEqual(['priority', 'cf:cf1', 'status', 'description', 'due', 'tags']);
    } finally {
      await unmount(app);
      target.remove();
    }
  });
});
