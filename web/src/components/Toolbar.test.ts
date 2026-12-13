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
  board.accounts = {};
  board.sections = [
    { id: 'S1', name: 'Personal', slug: 'personal', audience: 'personal', position: 0, archived_at: null, created_at: '2026-10-20T00:00:00Z', color: '#7b68ee' },
    { id: 'S2', name: 'Work', slug: 'work', audience: 'work', position: 1, archived_at: null, created_at: '2026-10-20T00:00:00Z', color: '#1684aa' },
  ];
  board.lists = {
    L1: { ...LIST, id: 'L1', section_id: 'S1', name: 'Todo', position: 0 },
    L2: { ...LIST, id: 'L2', section_id: 'S2', name: 'Roadmap', position: 0 },
  };
  board.items = {};
  board.views = {};
  board.selection = { kind: 'list', id: 'L1' };
  board.viewId = null;
  board.q = '';
});

describe('Toolbar and ViewOptionsDrawer', () => {
  it('renders a compact four-control strip when canAdd is true and hides + Task when canAdd is false', async () => {
    const target = document.createElement('div');
    document.body.appendChild(target);
    const onadd = vi.fn();

    const editable = mount(Toolbar, { target, props: { canAdd: true, onadd } });
    const bar = target.querySelector('[role="toolbar"]')!;
    expect(bar.querySelector('#filter-btn')).toBeTruthy();
    expect(bar.querySelector('#options-btn')).toBeTruthy();
    const addBtn = bar.querySelector<HTMLButtonElement>('#add-task-btn');
    expect(addBtn).toBeTruthy();
    addBtn!.click();
    expect(onadd).toHaveBeenCalledTimes(1);
    await unmount(editable);

    const readonly = mount(Toolbar, { target, props: { canAdd: false, onadd } });
    expect(target.querySelector('#add-task-btn')).toBeNull();
    await unmount(readonly);
    target.remove();
  });

  it('opens unified ViewOptionsDrawer with Group, Sort, Me, Subtasks, Closed, Customize, and AlsoShow without duplicate switches, and closes on Escape', async () => {
    const target = document.createElement('div');
    document.body.appendChild(target);
    const app = mount(Toolbar, { target, props: { canAdd: true } });

    const optionsBtn = target.querySelector<HTMLButtonElement>('#options-btn')!;
    optionsBtn.click();
    flushSync();

    const dialog = document.body.querySelector<HTMLElement>('[role="dialog"][aria-label="View options"]')!;
    expect(dialog).toBeTruthy();
    expect(dialog.querySelector('select[aria-label="Group by"]')).toBeTruthy();
    expect(dialog.textContent).toContain('Sort');
    expect(dialog.textContent).toContain('Only assigned to me');
    expect(dialog.querySelector('[role="group"][aria-label="Also show"]')).toBeTruthy();

    // Subtasks and Closed appear exactly once each (no duplicates).
    const switches = [...dialog.querySelectorAll<HTMLInputElement>('input[role="switch"]')];
    const labels = switches.map((el) => el.closest('label')?.textContent?.trim() ?? '');
    expect(labels.filter((l) => l.includes('Subtasks as their own cards'))).toHaveLength(1);
    expect(labels.filter((l) => l.includes('Closed items'))).toHaveLength(1);

    // Toggling Subtasks increments the modified-settings badge on Options.
    const subtasksSwitch = switches.find((el) => el.closest('label')?.textContent?.includes('Subtasks as their own cards'))!;
    subtasksSwitch.click();
    flushSync();
    expect(optionsBtn.querySelector('.pill')?.textContent?.trim()).toBe('1');

    // Escape closes the drawer.
    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true }));
    flushSync();
    expect(document.body.querySelector('[role="dialog"][aria-label="View options"]')).toBeNull();

    await unmount(app);
    target.remove();
  });
});
