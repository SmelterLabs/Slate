// @vitest-environment happy-dom
import { flushSync, mount, unmount } from 'svelte';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

vi.mock('../../lib/api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../../lib/api')>();
  return {
    ...actual,
    api: vi.fn(async () => undefined),
    get: vi.fn(async () => []),
    post: vi.fn(async () => ({})),
    patch: vi.fn(async () => ({})),
    put: vi.fn(async () => ({})),
  };
});

import { ICON_CHOICES, type Doc } from '../../lib/docs';
import { docs } from '../../lib/docs.svelte';
import { board } from '../../lib/store.svelte';
import DocPage from './DocPage.svelte';

const sampleDoc: Doc = {
  id: 'D1',
  kind: 'page',
  file: null,
  title: 'Architecture notes',
  icon: ICON_CHOICES[2],
  parent_id: null,
  section_id: 'S1',
  list_id: null,
  position: 0,
  revision: 1,
  version_no: 1,
  created_by: 'me',
  created_at: '2026-10-01T00:00:00Z',
  updated_by: 'me',
  updated_at: '2026-10-01T00:00:00Z',
  archived_at: null,
  body_md: 'Hello world',
  path: [],
  children: [],
  outline: [],
  tasks: [],
  missing_tasks: [],
  docs: [],
  backlinks: [],
  files: [],
  revisions: [],
  words: 2,
};

describe('DocPage', () => {
  beforeEach(() => {
    board.me = {
      account: { id: 'me', handle: 'alex', display_name: 'Alex', kind: 'person', role: 'owner' },
      token_id: 'T1',
      scopes: ['admin'],
      prefs: {},
    };
    board.accounts = {
      me: { id: 'me', handle: 'alex', display_name: 'Alex', kind: 'person' },
    };
    docs.current = sampleDoc;
    docs.draft = { title: sampleDoc.title, icon: sampleDoc.icon, body_md: sampleDoc.body_md };
    docs.phase = 'idle';
    docs.saveFailed = false;
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('icon picker focuses selected icon, navigates with arrows/Home/End, and dismisses on Escape returning focus', () => {
    const windowEsc = vi.fn();
    window.addEventListener('keydown', windowEsc);

    const target = document.createElement('div');
    document.body.appendChild(target);
    const app = mount(DocPage, { target, props: { doc: sampleDoc, onmove: vi.fn() } });
    flushSync();

    try {
      const trigger = target.querySelector<HTMLButtonElement>('button.doc-icon')!;
      trigger.focus();
      trigger.click();
      flushSync();

      const grid = target.querySelector<HTMLElement>('.icon-grid[role="listbox"]')!;
      expect(grid).not.toBeNull();
      const opts = [...grid.querySelectorAll<HTMLButtonElement>('button')];
      expect(document.activeElement).toBe(opts[2]);

      opts[2].dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowDown', bubbles: true, cancelable: true }));
      expect(document.activeElement).toBe(opts[3]);

      opts[3].dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowUp', bubbles: true, cancelable: true }));
      expect(document.activeElement).toBe(opts[2]);

      opts[2].dispatchEvent(new KeyboardEvent('keydown', { key: 'Home', bubbles: true, cancelable: true }));
      expect(document.activeElement).toBe(opts[0]);

      opts[0].dispatchEvent(new KeyboardEvent('keydown', { key: 'End', bubbles: true, cancelable: true }));
      expect(document.activeElement).toBe(opts.at(-1));

      opts.at(-1)!.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true }));
      flushSync();

      expect(target.querySelector('.icon-grid')).toBeNull();
      expect(document.activeElement).toBe(trigger);
      expect(windowEsc).not.toHaveBeenCalled();
    } finally {
      window.removeEventListener('keydown', windowEsc);
      unmount(app);
      target.remove();
    }
  });

  it('archive alertdialog traps Tab, dismisses on Escape without leaking, and returns focus', () => {
    vi.spyOn(HTMLElement.prototype, 'getClientRects').mockReturnValue([{}] as unknown as DOMRectList);
    const windowEsc = vi.fn();
    const onWindowKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') windowEsc(e);
    };
    window.addEventListener('keydown', onWindowKey);

    const target = document.createElement('div');
    document.body.appendChild(target);
    const app = mount(DocPage, { target, props: { doc: sampleDoc, onmove: vi.fn() } });
    flushSync();

    try {
      const menuBtn = target.querySelector<HTMLButtonElement>('button[aria-label="Page actions"]')!;
      menuBtn.focus();
      menuBtn.click();
      flushSync();

      const archiveItem = [...document.body.querySelectorAll<HTMLButtonElement>('[role="menuitem"]')].find((b) =>
        b.textContent?.includes('Archive'),
      )!;
      archiveItem.focus();
      archiveItem.click();
      flushSync();

      const dialog = target.querySelector<HTMLElement>('.doc-confirm[role="alertdialog"]')!;
      expect(dialog).not.toBeNull();
      expect(document.activeElement).toBe(dialog);

      const buttons = [...dialog.querySelectorAll<HTMLButtonElement>('button')];
      expect(buttons.length).toBe(2);
      buttons[1].focus();

      const tab = new KeyboardEvent('keydown', { key: 'Tab', bubbles: true, cancelable: true });
      buttons[1].dispatchEvent(tab);
      expect(tab.defaultPrevented).toBe(true);
      expect(document.activeElement).toBe(buttons[0]);

      const esc = new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true });
      buttons[0].dispatchEvent(esc);
      flushSync();

      expect(target.querySelector('.doc-confirm')).toBeNull();
      expect(document.activeElement).toBe(menuBtn);
      expect(windowEsc).not.toHaveBeenCalled();
    } finally {
      window.removeEventListener('keydown', onWindowKey);
      unmount(app);
      target.remove();
    }
  });
});
