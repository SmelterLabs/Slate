// @vitest-environment happy-dom
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { Channel, ChatMessage } from './chat';

const mocks = vi.hoisted(() => ({
  board: {
    me: { account: { id: 'A1' } },
    token: 'test-token',
    onEvent: vi.fn(() => () => {}),
    onRefresh: vi.fn<(fn: () => void) => () => void>(() => () => {}),
    loadFailed: vi.fn(),
    flash: vi.fn(),
    flashError: vi.fn(),
  },
  get: vi.fn(),
  post: vi.fn(),
  patch: vi.fn(),
  api: vi.fn(),
}));

vi.mock('./store.svelte', () => ({ board: mocks.board }));
vi.mock('./api', () => ({
  ...mocks,
  authHeaders: () => ({}),
  ApiError: class ApiError extends Error {
    constructor(public status: number, public detail: string) {
      super(detail);
    }
  },
}));

import { ApiError } from './api';
import { chat } from './chat.svelte';

const chan = (key = 'general', unread = 0): Channel => ({
  key,
  kind: 'general',
  name: key,
  list_id: null,
  section_id: null,
  position: 0,
  unread,
  mentions: 0,
  last_message_id: null,
  last_message_at: null,
  agent_turns: [],
});

const msg = (id: string, channel = 'general', parent_id: string | null = null): ChatMessage => ({
  id,
  channel,
  parent_id,
  author_id: 'A1',
  body_md: `msg ${id}`,
  mentions: [],
  item_id: null,
  created_at: '2026-10-23T12:00:00Z',
  edited_at: null,
  deleted_at: null,
  reactions: [],
  reply_count: 0,
  last_reply_at: null,
  reply_author_ids: [],
  linked_items: [],
  files: [],
});

async function settle() {
  for (let i = 0; i < 8; i++) await Promise.resolve();
}

beforeEach(() => {
  vi.clearAllMocks();
  chat.stop();
  chat.channels = [];
  chat.pages = {};
  chat.threads = {};
});

afterEach(() => {
  chat.stop();
});

describe('chat resync and retryable send', () => {
  it('subscribes to board.onRefresh, reloads channels plus loaded pages and threads, and coalesces concurrent resyncs', async () => {
    let onRefreshCb: (() => void) | null = null;
    const unsub = vi.fn();
    mocks.board.onRefresh.mockImplementationOnce((fn: () => void) => {
      onRefreshCb = fn;
      return unsub;
    });

    mocks.get.mockImplementation(async (path: string) => {
      if (path === '/channels') return [chan('general', 1)];
      if (path.startsWith('/channels/general/messages')) return [msg('M1')];
      if (path === '/messages/M1/thread') return [msg('M1'), msg('R1', 'general', 'M1')];
      return [];
    });

    chat.start();
    await settle();
    await chat.load('general');
    await chat.loadThread('M1');
    mocks.get.mockClear();

    // Defer /channels so we can verify concurrent resyncs coalesce.
    let resolveChans!: (v: Channel[]) => void;
    mocks.get.mockImplementation((path: string) => {
      if (path === '/channels') return new Promise<Channel[]>((r) => (resolveChans = r));
      if (path.startsWith('/channels/general/messages')) return Promise.resolve([msg('M1'), msg('M2')]);
      if (path === '/messages/M1/thread') return Promise.resolve([msg('M1'), msg('R1', 'general', 'M1'), msg('R2', 'general', 'M1')]);
      return Promise.resolve([]);
    });

    onRefreshCb!();
    onRefreshCb!();
    expect(mocks.get.mock.calls.filter(([p]) => p === '/channels')).toHaveLength(1);
    expect(mocks.get.mock.calls.filter(([p]) => p.startsWith('/channels/general/messages'))).toHaveLength(1);
    expect(mocks.get.mock.calls.filter(([p]) => p === '/messages/M1/thread')).toHaveLength(1);

    resolveChans([chan('general', 2)]);
    await settle();
    expect(chat.unread).toBe(2);
    expect(chat.pages.general.map((m) => m.id)).toEqual(['M1', 'M2']);
    expect(chat.threads.M1.map((m) => m.id)).toEqual(['M1', 'R1', 'R2']);

    chat.stop();
    expect(unsub).toHaveBeenCalledOnce();
  });

  it('chat.send reverts optimistic message and passes a retry callback to board.flashError on status 0', async () => {
    chat.pages.general = [msg('M1')];
    const netErr = new ApiError(0, 'Could not reach Slate');
    mocks.post.mockRejectedValueOnce(netErr);

    const ok = await chat.send('general', 'Hello offline');
    expect(ok).toBe(false);
    expect(chat.pages.general.map((m) => m.id)).toEqual(['M1']);
    expect(mocks.board.flashError).toHaveBeenCalledTimes(1);
    const [err, retry] = mocks.board.flashError.mock.calls[0] as [unknown, () => void];
    expect(err).toBe(netErr);
    expect(typeof retry).toBe('function');

    // Invoking the retry callback replays the POST and places the saved message.
    const saved = msg('M2');
    saved.body_md = 'Hello offline';
    mocks.post.mockResolvedValueOnce(saved);
    retry();
    await settle();
    expect(chat.pages.general.map((m) => m.id)).toEqual(['M1', 'M2']);
  });
});
