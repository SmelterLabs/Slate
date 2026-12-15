// @vitest-environment happy-dom
import { flushSync, mount, unmount } from 'svelte';
import { beforeEach, describe, expect, it, vi } from 'vitest';

const postMock = vi.fn(async (..._args: unknown[]) => ({}));

vi.mock('../lib/api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../lib/api')>();
  return {
    ...actual,
    api: vi.fn(async () => undefined),
    get: vi.fn(async () => []),
    post: (...args: unknown[]) => postMock(...args),
    patch: vi.fn(async () => ({})),
    put: vi.fn(async () => ({})),
  };
});

import { chat } from '../lib/chat.svelte';
import { chatPanel } from '../lib/chatpanel.svelte';
import { inbox, type InboxEntry } from '../lib/inbox.svelte';
import { board } from '../lib/store.svelte';
import InboxBell from './InboxBell.svelte';

function makeEntry(reason: InboxEntry['reason'], id: string, itemId: string, title: string, body = 'hello'): InboxEntry {
  return {
    event: {
      id,
      type: 'item.commented',
      item_id: itemId,
      actor_id: 'ag1',
      source: 'mcp',
      at: '2026-12-05T12:00:00Z',
      field: null,
      before: null,
      after: { body_md: body },
      subject_id: 'c1',
      session_ref: null,
    },
    reason,
    read: false,
    item_title: title,
    list_id: 'L1',
  };
}

describe('InboxBell', () => {
  beforeEach(() => {
    postMock.mockClear();
    board.me = {
      account: { id: 'me', handle: 'alex', display_name: 'Alex', kind: 'person', role: 'owner' },
      token_id: 'T1',
      scopes: ['admin'],
      prefs: {},
    };
    board.accounts = {
      me: { id: 'me', handle: 'alex', display_name: 'Alex', kind: 'person' },
      ag1: { id: 'ag1', handle: 'my-agent', display_name: 'My Agent', kind: 'agent' },
    };
    board.now = new Date('2026-12-05T12:05:00Z');
    inbox.entries = [];
    inbox.unread = 0;
    chat.channels = [];
    chatPanel.hide();
    location.hash = '#/everything';
  });

  it('shows combined inbox + chat unread count and clears both queues on Mark all read', async () => {
    inbox.entries = [
      makeEntry('comment', 'e1', 'I1', 'Release notes', 'Updated v0.2 notes'),
      makeEntry('mention', 'e2', 'I2', 'Design review', '@alex does this look right?'),
    ];
    inbox.unread = inbox.entries.length;
    chat.channels = [
      {
        key: 'agent:ag1',
        kind: 'agent',
        name: 'My Agent',
        list_id: null,
        section_id: null,
        account_id: 'ag1',
        position: 0,
        unread: 3,
        mentions: 1,
        last_message_id: 'm2',
        last_message_at: '2026-12-05T12:01:00Z',
      },
    ];

    const target = document.createElement('div');
    document.body.appendChild(target);
    const app = mount(InboxBell, { target });
    flushSync();

    const btn = target.querySelector<HTMLButtonElement>('.inbox-bell')!;
    expect(btn.getAttribute('aria-label')).toBe('Notifications, 5 unread');
    expect(btn.querySelector('[data-unread-total="5"]')?.textContent).toBe('5');

    btn.click();
    flushSync();
    await Promise.resolve();

    const menu = document.body.querySelector('.ib-menu')!;
    expect(menu).not.toBeNull();
    expect(menu.textContent).toContain('2 inbox');
    expect(menu.textContent).toContain('3 chat');
    expect(menu.textContent).toContain('Release notes');
    expect(menu.textContent).toContain('Design review');
    expect(menu.textContent).toContain('My Agent');

    // Clicking the unread agent chat on desktop opens the slide-over panel without leaving the board.
    Object.defineProperty(window, 'innerWidth', { value: 1440, configurable: true });
    const chatLink = menu.querySelector<HTMLAnchorElement>('a.ib-row')!;
    chatLink.click();
    expect(chatPanel.open).toBe(true);
    expect(chatPanel.channel).toBe('agent:ag1');
    expect(location.hash).toBe('#/everything');

    // Reopen and verify Mark all read runs inbox.readAll() and chat.readAll() in parallel.
    btn.click();
    flushSync();
    await Promise.resolve();
    const markBtn = [...document.body.querySelectorAll<HTMLButtonElement>('.ib-foot button')].find(
      (b) => b.textContent?.trim() === 'Mark all read',
    )!;
    expect(markBtn).toBeDefined();
    markBtn.click();
    await Promise.resolve();
    flushSync();

    expect(inbox.unread).toBe(0);
    expect(chat.unread).toBe(0);
    expect(inbox.entries.every((e) => e.read)).toBe(true);
    expect(postMock).toHaveBeenCalledWith('/inbox/read', { all: true });
    expect(postMock).toHaveBeenCalledWith('/channels/read-all');
    expect(btn.querySelector('[data-unread-total]')).toBeNull();

    await unmount(app);
    target.remove();
  });

  it('traps Tab inside the floating dialog and dismisses on Escape without leaking to window', async () => {
    const rects = vi.spyOn(HTMLElement.prototype, 'getClientRects').mockReturnValue([{}] as unknown as DOMRectList);
    const windowEsc = vi.fn();
    const onWindowKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') windowEsc(e);
    };
    window.addEventListener('keydown', onWindowKey);

    const target = document.createElement('div');
    document.body.appendChild(target);
    const app = mount(InboxBell, { target });
    try {
      const btn = target.querySelector<HTMLButtonElement>('.inbox-bell')!;
      btn.focus();
      btn.click();
      flushSync();
      await Promise.resolve();

      const menu = document.body.querySelector<HTMLElement>('.ib-menu')!;
      expect(menu).not.toBeNull();
      expect(menu.contains(document.activeElement)).toBe(true);

      const links = [...menu.querySelectorAll<HTMLElement>('a[href], button:not(:disabled)')];
      expect(links.length).toBeGreaterThanOrEqual(2);
      links.at(-1)!.focus();

      const tabFwd = new KeyboardEvent('keydown', { key: 'Tab', bubbles: true, cancelable: true });
      links.at(-1)!.dispatchEvent(tabFwd);
      expect(tabFwd.defaultPrevented).toBe(true);
      expect(document.activeElement).toBe(links[0]);

      const tabBack = new KeyboardEvent('keydown', { key: 'Tab', shiftKey: true, bubbles: true, cancelable: true });
      links[0].dispatchEvent(tabBack);
      expect(tabBack.defaultPrevented).toBe(true);
      expect(document.activeElement).toBe(links.at(-1));

      const esc = new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true });
      document.activeElement!.dispatchEvent(esc);
      flushSync();

      expect(document.body.querySelector('.ib-menu')).toBeNull();
      expect(document.activeElement).toBe(btn);
      expect(windowEsc).not.toHaveBeenCalled();
    } finally {
      window.removeEventListener('keydown', onWindowKey);
      rects.mockRestore();
      await unmount(app);
      target.remove();
    }
  });
});
