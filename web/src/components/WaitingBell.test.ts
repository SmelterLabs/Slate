// @vitest-environment happy-dom
import { mount, unmount } from 'svelte';
import { beforeEach, describe, expect, it, vi } from 'vitest';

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

import { chat } from '../lib/chat.svelte';
import { chatPanel } from '../lib/chatpanel.svelte';
import { inbox, type InboxEntry } from '../lib/inbox.svelte';
import { board } from '../lib/store.svelte';
import WaitingBell from './WaitingBell.svelte';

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

describe('WaitingBell', () => {
  beforeEach(() => {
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
    inbox.entries = [];
    inbox.unread = 0;
    chat.channels = [];
    chatPanel.hide();
    location.hash = '#/everything';
  });

  it('ignores routine card comments and watching noise, showing only @mentions and unread chats with clear labels', async () => {
    inbox.entries = [
      makeEntry('comment', 'e1', 'I1', 'Noisy agent report', 'Finished daily backup'),
      makeEntry('watching', 'e2', 'I1', 'Noisy agent report'),
      makeEntry('status', 'e3', 'I1', 'Noisy agent report'),
      makeEntry('waiting', 'e4', 'I2', 'Waiting card'),
      makeEntry('mention', 'e5', 'I3', 'Design review', '@alex does this look right?'),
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
        unread: 2,
        mentions: 0,
        last_message_id: 'm2',
        last_message_at: '2026-12-05T12:01:00Z',
      },
    ];

    const target = document.createElement('div');
    document.body.appendChild(target);
    const app = mount(WaitingBell, { target });

    const btn = target.querySelector<HTMLButtonElement>('.waiting-bell')!;
    expect(btn.textContent).toContain('Messages');
    expect(btn.querySelector('[data-waiting-tags="1"]')?.textContent).toBe('@1');
    expect(btn.querySelector('[data-waiting-messages="2"]')?.textContent).toBe('2');

    btn.click();
    await Promise.resolve();

    const menu = document.body.querySelector('.wb-menu')!;
    expect(menu).not.toBeNull();
    // Noise cards are absent; only the @mentioned card and the unread agent chat appear.
    expect(menu.textContent).not.toContain('Noisy agent report');
    expect(menu.textContent).not.toContain('Waiting card');
    expect(menu.textContent).toContain('Design review');
    expect(menu.textContent).toContain('@alex does this look right?');
    expect(menu.textContent).toContain('My Agent');
    expect(menu.textContent).toContain('2 unread');
    // No unlabeled `.count` numbers anywhere in the menu.
    expect(menu.querySelectorAll('.wb-row .count').length).toBe(0);

    // Clicking the unread agent chat on desktop opens the slide-over panel without leaving the board.
    Object.defineProperty(window, 'innerWidth', { value: 1440, configurable: true });
    const chatLink = menu.querySelector<HTMLAnchorElement>('a.wb-row')!;
    chatLink.click();
    expect(chatPanel.open).toBe(true);
    expect(chatPanel.channel).toBe('agent:ag1');
    expect(location.hash).toBe('#/everything');

    // Reopen and verify Mark all read clears both unread chats and @mention entries.
    btn.click();
    await Promise.resolve();
    const markBtn = [...document.body.querySelectorAll<HTMLButtonElement>('.wb-foot button')].find(
      (b) => b.textContent === 'Mark all read',
    )!;
    expect(markBtn).toBeDefined();
    markBtn.click();
    await Promise.resolve();
    expect(chat.unread).toBe(0);
    expect(inbox.entries.find((e) => e.event.id === 'e5')?.read).toBe(true);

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
    const { flushSync } = await import('svelte');

    const target = document.createElement('div');
    document.body.appendChild(target);
    const app = mount(WaitingBell, { target });
    try {
      const btn = target.querySelector<HTMLButtonElement>('.waiting-bell')!;
      btn.focus();
      btn.click();
      flushSync();
      await Promise.resolve();

      const menu = document.body.querySelector<HTMLElement>('.wb-menu')!;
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

      expect(document.body.querySelector('.wb-menu')).toBeNull();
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
