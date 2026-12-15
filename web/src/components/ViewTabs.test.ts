// @vitest-environment happy-dom
import { flushSync, mount, unmount } from 'svelte';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { LIST } from '../lib/fixtures';
import { defaultConfig } from '../lib/views';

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
import ViewTabs from './ViewTabs.svelte';

beforeEach(() => {
  board.me = {
    account: { id: 'me', handle: 'alex', display_name: 'Alex', kind: 'person', role: 'owner' },
    token_id: 'T1',
    scopes: ['admin'],
    prefs: {},
  };
  board.sections = [
    { id: 'S1', name: 'Work', slug: 'work', audience: 'work', position: 0, archived_at: null, created_at: '2026-10-20T00:00:00Z' },
  ];
  board.lists = { L1: LIST };
  board.selection = { kind: 'list', id: 'L1' };
  const cfg = defaultConfig({ kind: 'list', id: 'L1' });
  const at = '2026-10-20T00:00:00Z';
  board.views = {
    V1: {
      id: 'V1', scope_kind: 'list', scope_id: 'L1', name: 'Board',
      config: { ...cfg } as Record<string, unknown>, position: 0,
      owner_id: 'me', shared: true, created_at: at, updated_at: at, archived_at: null,
    },
    V2: {
      id: 'V2', scope_kind: 'list', scope_id: 'L1', name: 'List',
      config: { ...cfg, layout: 'list' } as Record<string, unknown>, position: 1,
      owner_id: 'me', shared: true, created_at: at, updated_at: at, archived_at: null,
    },
  };
  board.viewId = 'V1';
  board.revert();
});

describe('ViewTabs ARIA tablist hierarchy', () => {
  it('places only focusable role="tab" links inside role="tablist" and renders menus, forms, and actions outside', async () => {
    const target = document.createElement('div');
    document.body.appendChild(target);
    const app = mount(ViewTabs, { target });

    try {
      // Dirty the active view so .view-actions renders too.
      board.setConfig({ density: 'compact' });
      flushSync();

      const tablist = target.querySelector<HTMLElement>('[role="tablist"]')!;
      expect(tablist).not.toBeNull();
      expect(tablist.getAttribute('aria-label')).toBe('Views');

      // Every direct child of role="tablist" is a focusable <a> with role="tab" and aria-selected.
      const children = [...tablist.children];
      expect(children.length).toBe(3); // Board, List, Chat
      for (const child of children) {
        expect(child.tagName).toBe('A');
        expect(child.getAttribute('role')).toBe('tab');
        expect(['true', 'false']).toContain(child.getAttribute('aria-selected'));
        expect(child.getAttribute('href')).toBeTruthy();
      }
      expect(children[0].getAttribute('aria-selected')).toBe('true');
      expect(children[1].getAttribute('aria-selected')).toBe('false');
      expect(children[2].getAttribute('aria-selected')).toBe('false');

      // Non-tab controls sit outside role="tablist".
      expect(tablist.querySelector('button, form, input')).toBeNull();
      const viewMenuBtn = target.querySelector<HTMLButtonElement>('button[title="View menu"]')!;
      const addViewBtn = target.querySelector<HTMLButtonElement>('button.view-tab.add')!;
      const actions = target.querySelector<HTMLElement>('.view-actions')!;
      expect(viewMenuBtn).not.toBeNull();
      expect(addViewBtn).not.toBeNull();
      expect(actions).not.toBeNull();
      expect(tablist.contains(viewMenuBtn)).toBe(false);
      expect(tablist.contains(addViewBtn)).toBe(false);
      expect(tablist.contains(actions)).toBe(false);

      // Opening rename form keeps it outside role="tablist".
      viewMenuBtn.click();
      flushSync();
      const renameBtn = [...target.querySelectorAll<HTMLButtonElement>('.menu button')].find((b) => b.textContent === 'Rename')!;
      renameBtn.click();
      flushSync();
      const renameForm = target.querySelector('form')!;
      expect(renameForm).not.toBeNull();
      expect(tablist.contains(renameForm)).toBe(false);
      expect(tablist.querySelector('form, input')).toBeNull();

      // Opening save-as form keeps it outside role="tablist".
      addViewBtn.click();
      flushSync();
      const saveAsInput = target.querySelector('input[aria-label="New view name"]')!;
      expect(saveAsInput).not.toBeNull();
      expect(tablist.contains(saveAsInput)).toBe(false);
    } finally {
      await unmount(app);
      target.remove();
    }
  });
});
