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

  it('sets aria-pressed accurately on Layout, Title lines, and Density segmented groups', async () => {
    const target = document.createElement('div');
    document.body.appendChild(target);
    const app = mount(Toolbar, { target, props: { canAdd: true } });

    try {
      const layoutGroup = target.querySelector<HTMLElement>('[role="group"][aria-label="Layout"]')!;
      const layoutBtns = [...layoutGroup.querySelectorAll<HTMLButtonElement>('button')];
      expect(layoutBtns.map((b) => [b.textContent, b.getAttribute('aria-pressed')])).toEqual([
        ['Board', 'true'],
        ['List', 'false'],
        ['Table', 'false'],
      ]);

      layoutBtns[1].click();
      flushSync();
      expect(layoutBtns.map((b) => [b.textContent, b.getAttribute('aria-pressed')])).toEqual([
        ['Board', 'false'],
        ['List', 'true'],
        ['Table', 'false'],
      ]);

      target.querySelector<HTMLButtonElement>('button[title="Customize"]')!.click();
      flushSync();
      const panel = document.querySelector<HTMLElement>('[aria-label="Customize view"]')!;

      const titleGroup = panel.querySelector<HTMLElement>('[role="group"][aria-label="Title lines"]')!;
      const titleBtns = [...titleGroup.querySelectorAll<HTMLButtonElement>('button')];
      expect(titleBtns.every((b) => b.getAttribute('aria-pressed') === 'true' || b.getAttribute('aria-pressed') === 'false')).toBe(true);
      titleBtns[0].click();
      flushSync();
      expect(titleBtns.map((b) => b.getAttribute('aria-pressed'))).toEqual(['true', 'false', 'false', 'false']);

      const densityGroup = panel.querySelector<HTMLElement>('[role="group"][aria-label="Density"]')!;
      const densityBtns = [...densityGroup.querySelectorAll<HTMLButtonElement>('button')];
      expect(densityBtns.map((b) => [b.textContent, b.getAttribute('aria-pressed')])).toEqual([
        ['Comfortable', 'true'],
        ['Compact', 'false'],
      ]);
      densityBtns[1].click();
      flushSync();
      expect(densityBtns.map((b) => [b.textContent, b.getAttribute('aria-pressed')])).toEqual([
        ['Comfortable', 'false'],
        ['Compact', 'true'],
      ]);
    } finally {
      await unmount(app);
      target.remove();
    }
  });
});
