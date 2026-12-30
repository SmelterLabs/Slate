// @vitest-environment happy-dom
import { flushSync, mount, unmount } from 'svelte';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { ChatMessage } from '../../lib/chat';
import type { Account, Me } from '../../lib/types';

vi.mock('../../lib/clipboard', () => ({
  copyText: vi.fn(async () => true),
}));

vi.mock('../../lib/exposure', () => ({
  exposure: () => ({ destroy() {} }),
}));

const state = vi.hoisted(() => {
  const alex: Account = { id: 'alex', handle: 'alex', display_name: 'Alex', kind: 'person', role: 'owner' };
  return {
    accounts: { alex } as Record<string, Account>,
    me: {
      account: alex,
      scopes: ['write'],
      token_id: 't1',
      prefs: {},
      access: { all: true, level: 'edit', manage: true, general: true, sections: {}, lists: {} },
    } as Me,
  };
});

vi.mock('../../lib/store.svelte', () => ({
  board: {
    get me() {
      return state.me;
    },
    accounts: state.accounts,
    items: {},
    lists: {},
    now: new Date('2026-10-20T12:00:00Z'),
    onSignOut: vi.fn(),
    open: vi.fn(),
    flash: vi.fn(),
  },
}));

vi.mock('../../lib/chat.svelte', () => ({
  chat: {
    me: 'alex',
    pictures: { urls: {}, load: vi.fn() },
    expose: vi.fn(),
    channel: () => undefined,
    edit: vi.fn(async () => true),
    remove: vi.fn(async () => {}),
    react: vi.fn(async () => {}),
    markMessageRead: vi.fn(async () => {}),
    openFile: vi.fn(),
  },
}));

import { copyText } from '../../lib/clipboard';
import MessageItem from './MessageItem.svelte';

const mockedCopy = vi.mocked(copyText);

function msg(overrides: Partial<ChatMessage> = {}): ChatMessage {
  return {
    id: 'M1',
    channel: 'section:S1',
    parent_id: null,
    author_id: 'alex',
    body_md: 'Before:\n\n```sh\necho old\n```',
    mentions: [],
    item_id: null,
    linked_items: [],
    files: [],
    reactions: [],
    reply_count: 0,
    reply_author_ids: [],
    last_reply_at: null,
    created_at: '2026-10-20T11:00:00Z',
    edited_at: null,
    deleted_at: null,
    members_only: false,
    ...overrides,
  };
}

beforeEach(() => {
  document.body.innerHTML = '';
  mockedCopy.mockReset();
  mockedCopy.mockResolvedValue(true);
});

describe('MessageItem codeCopy re-rendering', () => {
  it('replaces a message ending in a fenced block cleanly when edited in place without going blank', async () => {
    const target = document.createElement('div');
    document.body.append(target);
    const props = $state({ m: msg({ body_md: 'Check:\n\n```sh\necho v1\n```', edited_at: null }) });
    const app = mount(MessageItem, { target, props });
    flushSync();

    try {
      expect(target.querySelectorAll('.md-code')).toHaveLength(1);
      expect(target.querySelectorAll('.md-code-bar')).toHaveLength(1);
      expect(target.querySelector('pre code')?.textContent).toBe('echo v1');

      flushSync(() => {
        props.m = msg({
          body_md: 'Updated:\n\n```bash\necho v2\n```',
          edited_at: '2026-10-20T11:05:00Z',
        });
      });

      expect(target.querySelector('.chat-body')?.textContent).toContain('Updated:');
      expect(target.querySelector('.chat-body')?.textContent).not.toContain('Check:');
      expect(target.querySelector('.chat-edited')?.textContent).toContain('(edited)');
      expect(target.querySelectorAll('.md-code')).toHaveLength(1);
      expect(target.querySelectorAll('.md-code-bar')).toHaveLength(1);
      expect(target.querySelector('.md-code-lang')?.textContent).toBe('bash');
      expect(target.querySelector('pre code')?.textContent).toBe('echo v2');

      target.querySelector<HTMLButtonElement>('button.md-code-copy')!.click();
      await Promise.resolve();
      expect(mockedCopy).toHaveBeenCalledWith('echo v2');
    } finally {
      void unmount(app);
    }
  });

  it('replaces a message starting with a fenced block cleanly without leaving stale bars or duplicated text', async () => {
    const target = document.createElement('div');
    document.body.append(target);
    const props = $state({ m: msg({ body_md: '```json\n{"step": 1}\n```\n\nFirst note.' }) });
    const app = mount(MessageItem, { target, props });
    flushSync();

    try {
      expect(target.querySelectorAll('.md-code')).toHaveLength(1);

      flushSync(() => {
        props.m = msg({
          body_md: '```json\n{"step": 2}\n```\n\nSecond note.',
          edited_at: '2026-10-20T11:06:00Z',
        });
      });

      const bodyText = target.querySelector('.chat-body')?.textContent ?? '';
      expect(bodyText).toContain('Second note.');
      expect(bodyText).not.toContain('First note.');
      expect(bodyText).not.toContain('"step": 1');
      expect(target.querySelectorAll('.md-code')).toHaveLength(1);
      expect(target.querySelectorAll('.md-code-bar')).toHaveLength(1);
      expect(target.querySelector('pre code')?.textContent).toBe('{"step": 2}');

      target.querySelector<HTMLButtonElement>('button.md-code-copy')!.click();
      await Promise.resolve();
      expect(mockedCopy).toHaveBeenCalledWith('{"step": 2}');
    } finally {
      void unmount(app);
    }
  });
});
