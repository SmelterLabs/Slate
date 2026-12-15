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
    docs.remote = null;
    docs.pendingNavigation = null;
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

      const archiveItem = [...target.querySelectorAll<HTMLButtonElement>('[role="menuitem"]')].find((b) =>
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

  it('expands inline conflict diff with Side by side and Unified tabs plus title diff', () => {
    board.accounts.other = { id: 'other', handle: 'my-agent', display_name: 'Agent', kind: 'agent' };
    docs.remote = {
      ...sampleDoc,
      revision: 2,
      updated_by: 'other',
      title: 'Remote title',
      body_md: 'Shared line\nTheir line',
    };
    docs.draft = {
      title: 'Local title',
      icon: sampleDoc.icon,
      body_md: 'Shared line\nMy local line\nExtra line',
    };
    docs.phase = 'conflict';

    const target = document.createElement('div');
    document.body.appendChild(target);
    const app = mount(DocPage, { target, props: { doc: sampleDoc, onmove: vi.fn() } });
    flushSync();

    try {
      const banner = target.querySelector('.doc-conflict')!;
      expect(banner.textContent).toContain('Agent changed this page while you were typing.');
      const toggle = [...banner.querySelectorAll('button')].find((b) => b.textContent?.trim() === 'Compare changes')!;
      expect(toggle).toBeTruthy();
      expect(target.querySelector('[data-testid="conflict-diff"]')).toBeNull();

      toggle.click();
      flushSync();
      expect(toggle.textContent?.trim()).toBe('Hide diff');
      expect(target.querySelector('[data-testid="conflict-diff-count"]')?.textContent).toMatch(/\+2\s*−1/);
      expect(target.querySelector('[data-testid="conflict-title-diff"]')?.textContent).toContain('Remote title');
      expect(target.querySelector('[data-testid="conflict-title-diff"]')?.textContent).toContain('Local title');
      expect(target.querySelector('[data-testid="conflict-side-by-side"]')?.textContent).toContain('Their line');
      expect(target.querySelector('[data-testid="conflict-side-by-side"]')?.textContent).toContain('My local line');

      const unifiedTab = [...target.querySelectorAll<HTMLButtonElement>('[role="tab"]')].find(
        (b) => b.textContent?.trim() === 'Unified',
      )!;
      unifiedTab.click();
      flushSync();
      expect(target.querySelector('[data-testid="conflict-unified"]')?.textContent).toContain('− Their line');
      expect(target.querySelector('[data-testid="conflict-unified"]')?.textContent).toContain('+ My local line');
    } finally {
      unmount(app);
      target.remove();
    }
  });

  it('shows local recovery banner without collaborator blame and renders inline leave confirmation', () => {
    docs.phase = 'recovered';
    docs.draft = { title: sampleDoc.title, icon: sampleDoc.icon, body_md: 'Recovered local edit' };
    docs.pendingNavigation = '#/docs/D2';

    const target = document.createElement('div');
    document.body.appendChild(target);
    const app = mount(DocPage, { target, props: { doc: sampleDoc, onmove: vi.fn() } });
    flushSync();

    try {
      const recovery = target.querySelector('[data-testid="doc-recovery"]')!;
      expect(recovery).not.toBeNull();
      expect(recovery.textContent).toContain('Unsaved local draft restored');
      expect(recovery.textContent).not.toContain('changed this page while you were typing');
      const recoveryButtons = [...recovery.querySelectorAll('button')].map((b) => b.textContent?.trim());
      expect(recoveryButtons).toEqual(['Download my draft', 'Discard draft', 'Save draft']);

      const leaveBar = target.querySelector('[data-testid="doc-leave-confirm"]')!;
      expect(leaveBar).not.toBeNull();
      const leaveButtons = [...leaveBar.querySelectorAll('button')].map((b) => b.textContent?.trim());
      expect(leaveButtons).toEqual(['Stay and resolve', 'Download draft', 'Leave anyway']);

      leaveBar.querySelector<HTMLButtonElement>('button')!.click();
      flushSync();
      expect(docs.pendingNavigation).toBeNull();
      expect(target.querySelector('[data-testid="doc-leave-confirm"]')).toBeNull();
    } finally {
      unmount(app);
      target.remove();
    }
  });
});
