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

vi.mock('../../lib/docmd', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../../lib/docmd')>();
  return { ...actual, renderDoc: vi.fn(actual.renderDoc) };
});

import { renderDoc } from '../../lib/docmd';
import { ICON_CHOICES, type Doc } from '../../lib/docs';
import { docs } from '../../lib/docs.svelte';
import { board } from '../../lib/store.svelte';
import DocPage from './DocPage.svelte';
import payloads from '../../lib/server-payloads.json';
import type { SlateEvent } from '../../lib/types';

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

  it('shows the agents on the page above it until the discussion panel, which has them, is opened', () => {
    board.accounts = {
      ...board.accounts,
      MY_AGENT: { id: 'MY_AGENT', handle: 'my-agent', display_name: 'My Agent', kind: 'agent' },
      OTHER_AGENT: { id: 'OTHER_AGENT', handle: 'other-agent', display_name: 'Other Agent', kind: 'agent' },
    };
    const mention = payloads['doc.mentioned_agent'] as unknown as SlateEvent;
    docs.applyTurn({ ...mention, after: { ...(mention.after as object), doc_id: 'D1', thread_id: null } });
    // Asked again in a thread: still one line for the agent on its way.
    docs.applyTurn({ ...mention, after: { doc_id: 'D1', thread_id: 'T1', for: ['OTHER_AGENT'] } });
    const target = document.createElement('div');
    document.body.appendChild(target);
    const app = mount(DocPage, { target, props: { doc: sampleDoc, onmove: vi.fn() } });
    try {
      flushSync();
      const lines = () => [...target.querySelectorAll('[data-agent-turn]')];
      expect(lines().map((l) => [l.getAttribute('data-agent'), l.getAttribute('data-agent-turn')]).sort()).toEqual([
        ['MY_AGENT', 'unsupported'],
        ['OTHER_AGENT', 'unpicked'],
      ]);
      expect(target.textContent).toContain('My Agent can’t answer here');
      expect(target.textContent).toContain('Its runner does not answer on pages');
      target.querySelector<HTMLButtonElement>('.dd-toggle')!.click();
      flushSync();
      expect(lines()).toHaveLength(2); // in the panel now (its thread is not loaded here), not twice
      expect(target.querySelector('.doc-main [data-agent-turn]')).toBeNull();
    } finally {
      unmount(app);
      target.remove();
      docs.turns = {};
    }
  });

  it('typing draws nothing again: only a change from outside, or leaving the text, does', async () => {
    vi.useFakeTimers();
    document.execCommand ??= () => true;
    docs.start(); // takes the account; then the page is opened by hand
    docs.current = sampleDoc;
    docs.draft = { title: sampleDoc.title, icon: sampleDoc.icon, body_md: sampleDoc.body_md };
    const target = document.createElement('div');
    document.body.appendChild(target);
    const app = mount(DocPage, { target, props: { doc: sampleDoc, onmove: vi.fn() } });
    try {
      flushSync();
      const text = target.querySelector<HTMLElement>('[aria-label="Page text"]')!;
      text.focus();
      flushSync();
      vi.mocked(renderDoc).mockClear();
      const line = text.querySelector('p')!;
      for (const typed of ['Hello world,', 'Hello world, a', 'Hello world, ag']) {
        line.textContent = typed;
        text.dispatchEvent(new InputEvent('input', { bubbles: true, inputType: 'insertText', data: typed.at(-1) }));
        flushSync();
        expect(docs.draft?.body_md).toBe(typed);
      }
      expect(renderDoc).not.toHaveBeenCalled();
      expect(text.contains(line)).toBe(true); // the same paragraph, caret and all

      docs.draft = { ...docs.draft!, body_md: 'Someone **else**' };
      flushSync();
      expect(text.querySelector('strong')?.textContent).toBe('else');

      vi.mocked(renderDoc).mockClear();
      text.querySelector('p')!.textContent = 'Not **bold** until I leave';
      text.dispatchEvent(new InputEvent('input', { bubbles: true, inputType: 'insertText', data: 'e' }));
      flushSync();
      expect(renderDoc).not.toHaveBeenCalled();
      const shown = docs.draft!.body_md;
      text.blur();
      await vi.advanceTimersByTimeAsync(200);
      flushSync();
      expect(renderDoc).toHaveBeenCalled();
      expect(vi.mocked(renderDoc).mock.lastCall![0]).toBe(shown);
    } finally {
      unmount(app);
      target.remove();
      docs.stop();
      vi.useRealTimers();
    }
  });
});
