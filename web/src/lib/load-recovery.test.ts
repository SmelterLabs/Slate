// @vitest-environment happy-dom
// End-to-end unit coverage for inline LoadError recovery across all six core views and their stores:
// TaskModal, ChannelView (channel + thread), DocsPage, InboxPage, MembersPage, and the four
// Settings panels (AiSettings, AgentDoneSetting, AgentRules, InboxSetting).
import { flushSync, mount, unmount } from 'svelte';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { ApiError } from './api';
import { LIST, item } from './fixtures';
import type { ChatMessage } from './chat';
import type { Doc } from './docs';
import type { InboxEntry } from './inbox.svelte';
import type { ItemDetail, Member } from './types';

const { getMock, postMock } = vi.hoisted(() => ({
  getMock: vi.fn<(path: string) => Promise<unknown>>(),
  postMock: vi.fn<(path: string, body?: unknown) => Promise<unknown>>(),
}));

vi.mock('./api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('./api')>();
  return {
    ...actual,
    api: vi.fn(async () => undefined),
    get: getMock,
    post: postMock,
    patch: vi.fn(async () => ({})),
    put: vi.fn(async () => ({})),
  };
});

vi.mock('./liveactivity.svelte', () => ({
  liveActivity: { load: vi.fn(), clear: vi.fn(), lines: {}, approvals: {} },
}));

import { board } from './store.svelte';
import { chat } from './chat.svelte';
import { docs } from './docs.svelte';
import { inbox } from './inbox.svelte';
import { task } from './task.svelte';
import TaskModal from '../components/task/TaskModal.svelte';
import ChannelView from '../components/chat/ChannelView.svelte';
import DocsPage from '../components/docs/DocsPage.svelte';
import InboxPage from '../components/work/InboxPage.svelte';
import MembersPage from '../components/members/MembersPage.svelte';
import AiSettings from '../components/settings/AiSettings.svelte';
import AgentDoneSetting from '../components/settings/AgentDoneSetting.svelte';
import AgentRules from '../components/members/AgentRules.svelte';
import InboxSetting from '../components/members/InboxSetting.svelte';

async function settle(ticks = 6) {
  for (let i = 0; i < ticks; i++) await Promise.resolve();
  flushSync();
}

function makeDetail(over: Partial<ItemDetail> = {}): ItemDetail {
  return {
    ...item({ id: 'I1', list_id: 'L1', title: 'Ship release' }),
    comments: [],
    events: [],
    subtasks: [],
    checklists: [],
    attachments: [],
    watchers: [],
    ...over,
  };
}

function makeMessage(over: Partial<ChatMessage> = {}): ChatMessage {
  return {
    id: 'M1',
    channel: 'general',
    parent_id: null,
    author_id: 'me',
    body_md: 'Hello team',
    item_id: null,
    mentions: [],
    linked_items: [],
    reactions: [],
    files: [],
    reply_count: 0,
    reply_author_ids: [],
    last_reply_at: null,
    created_at: '2026-10-29T10:00:00Z',
    edited_at: null,
    deleted_at: null,
    ...over,
  };
}

function makeDoc(over: Partial<Doc> = {}): Doc {
  return {
    id: 'D1',
    title: 'Launch Notes',
    icon: null,
    kind: 'page',
    file: null,
    section_id: null,
    list_id: null,
    parent_id: null,
    position: 0,
    tags: [],
    archived_at: null,
    created_at: '2026-10-29T10:00:00Z',
    updated_at: '2026-10-29T10:00:00Z',
    created_by: 'me',
    updated_by: 'me',
    body_md: '# Launch Notes',
    revision: 1,
    version_no: 1,
    words: 2,
    path: [],
    children: [],
    outline: [],
    tasks: [],
    missing_tasks: [],
    docs: [],
    backlinks: [],
    files: [],
    revisions: [],
    ...over,
  };
}

function makeInboxEntry(id = 'E1'): InboxEntry {
  return {
    event: {
      id,
      type: 'item.commented',
      at: '2026-10-29T10:00:00Z',
      actor_id: 'a2',
      source: 'ui',
      item_id: 'I1',
      subject_id: 'I1',
      field: null,
      before: null,
      after: { body_md: 'Looks good' },
      session_ref: null,
    },
    reason: 'comment',
    read: false,
    item_title: 'Ship release',
    list_id: 'L1',
  };
}

function makeMember(): Member {
  return {
    account: { id: 'me', handle: 'alex', display_name: 'Alex', kind: 'person', role: 'owner' },
    role: 'owner',
    shares: 0,
    last_active_at: null,
  };
}

let mounted: (() => void)[] = [];

function mountEl<P extends Record<string, unknown>>(Comp: unknown, props?: P) {
  const target = document.createElement('div');
  document.body.appendChild(target);
  const opts = props ? { target, props } : { target };
  const app = mount(Comp as never, opts as never);
  flushSync();
  mounted.push(() => {
    unmount(app);
    target.remove();
  });
  return target;
}

beforeEach(() => {
  vi.clearAllMocks();
  getMock.mockResolvedValue([]);
  postMock.mockResolvedValue({});
  board.toast = null;
  board.me = {
    account: { id: 'me', handle: 'alex', display_name: 'Alex', kind: 'person', role: 'owner' },
    token_id: 'T1',
    scopes: ['admin'],
    prefs: {},
  };
  board.accounts = {
    me: { id: 'me', handle: 'alex', display_name: 'Alex', kind: 'person' },
    a2: { id: 'a2', handle: 'my-agent', display_name: 'My Agent', kind: 'agent' },
  };
  board.lists = { L1: LIST };
  board.sections = [{ id: 'S1', name: 'Work', slug: 'work', audience: 'work', position: 0, archived_at: null, created_at: '2026-10-20T00:00:00Z' }];
  board.items = {};
  board.openId = null;
  board.detail = null;
  board.detailError = null;
  board.now = new Date('2026-10-29T12:00:00Z');
  task.reset();

  chat.channels = [];
  chat.pages = {};
  chat.channelError = {};
  chat.older = {};
  chat.threads = {};
  chat.threadError = {};
  chat.turns = {};

  docs.stop();

  inbox.entries = [];
  inbox.unread = 0;
  inbox.loaded = false;
  inbox.loadError = null;
});

afterEach(() => {
  for (const fn of mounted.splice(0)) fn();
});

describe('TaskModal + BoardLoad', () => {
  it('shows LoadError on 500 without a toast, and recovers on Try again', async () => {
    const detail = makeDetail();
    let fail = true;
    getMock.mockImplementation(async (path) => {
      if (path === '/items/I1') {
        if (fail) throw new ApiError(500, 'Backend timeout');
        return detail;
      }
      return [];
    });

    await board.open('I1');
    const target = mountEl(TaskModal);
    expect(board.toast).toBeNull();
    expect(target.querySelector('[role="alert"]')?.textContent).toContain('Could not load this task');
    expect(target.querySelector('[role="alert"]')?.textContent).toContain('Backend timeout');

    fail = false;
    target.querySelector<HTMLButtonElement>('[role="alert"] button.primary')!.click();
    await settle();
    expect(target.querySelector('[role="alert"]')).toBeNull();
    expect(board.detail?.id).toBe('I1');
  });

  it('shows Reload Slate when offline (status 0) and keeps 404 closing behavior', async () => {
    getMock.mockRejectedValueOnce(new ApiError(0, 'offline'));
    await board.open('I1');
    const target = mountEl(TaskModal);
    expect(board.toast).toBeNull();
    expect(target.querySelector('[role="alert"]')?.textContent).toContain('Reload Slate');

    getMock.mockRejectedValueOnce(new ApiError(404, 'Not found'));
    await board.refreshDetail();
    expect(board.openId).toBeNull();
    expect(board.detailError).toBeNull();
  });
});

describe('ChannelView + Chat', () => {
  it('shows LoadError in channel pane on 500/offline and recovers on Try again', async () => {
    let fail: ApiError | null = new ApiError(0, 'offline');
    getMock.mockImplementation(async (path) => {
      if (path.startsWith('/channels/general/messages')) {
        if (fail) throw fail;
        return [makeMessage()];
      }
      return [];
    });

    const target = mountEl(ChannelView, { channelKey: 'general' });
    await settle();
    expect(board.toast).toBeNull();
    const alert = target.querySelector('.chat-scroll [role="alert"]');
    expect(alert?.textContent).toContain('Could not load messages');
    expect(alert?.textContent).toContain('Reload Slate');

    fail = null;
    alert!.querySelector<HTMLButtonElement>('button.primary')!.click();
    await settle();
    expect(target.querySelector('.chat-scroll [role="alert"]')).toBeNull();
    expect(target.textContent).toContain('Hello team');
  });

  it('shows compact LoadError in thread pane on failure and recovers on Try again', async () => {
    chat.pages = { general: [makeMessage()] };
    let fail = true;
    getMock.mockImplementation(async (path) => {
      if (path.startsWith('/channels/general/messages')) return [makeMessage()];
      if (path === '/messages/M1/thread') {
        if (fail) throw new ApiError(500, 'Thread query failed');
        return [makeMessage(), makeMessage({ id: 'M2', parent_id: 'M1', body_md: 'Reply text' })];
      }
      return [];
    });

    const target = mountEl(ChannelView, { channelKey: 'general', threadId: 'M1' });
    await settle();
    expect(board.toast).toBeNull();
    const alert = target.querySelector('.chat-thread [role="alert"]');
    expect(alert?.classList.contains('compact')).toBe(true);
    expect(alert?.textContent).toContain('Could not load this thread');

    fail = false;
    alert!.querySelector<HTMLButtonElement>('button.primary')!.click();
    await settle();
    expect(target.querySelector('.chat-thread [role="alert"]')).toBeNull();
    expect(target.querySelector('.chat-thread')?.textContent).toContain('Reply text');
  });
});

describe('DocsPage + Docs', () => {
  it('shows LoadError instead of aria-busy skeleton on non-404 error and recovers on retry', async () => {
    let mode: 'fail500' | 'fail0' | 'ok' | 'fail404' = 'fail500';
    getMock.mockImplementation(async (path) => {
      if (path === '/docs/D1') {
        if (mode === 'fail500') throw new ApiError(500, 'Storage unavailable');
        if (mode === 'fail0') throw new ApiError(0, 'offline');
        if (mode === 'fail404') throw new ApiError(404, 'Gone');
        return makeDoc();
      }
      return [];
    });

    const target = mountEl(DocsPage, { id: 'D1' });
    await settle();
    expect(board.toast).toBeNull();
    expect(target.querySelector('.doc-loading')).toBeNull();
    expect(target.querySelector('[role="alert"]')?.textContent).toContain('Could not load this page');

    mode = 'fail0';
    target.querySelector<HTMLButtonElement>('[role="alert"] button.primary')!.click();
    await settle();
    expect(target.querySelector('[role="alert"]')?.textContent).toContain('Reload Slate');

    mode = 'ok';
    target.querySelector<HTMLButtonElement>('[role="alert"] button.primary')!.click();
    await settle();
    expect(target.querySelector('[role="alert"]')).toBeNull();
    expect(docs.current?.id).toBe('D1');
  });

  it('keeps 404 That page is gone state unchanged', async () => {
    getMock.mockImplementation(async (path) => {
      if (path === '/docs/D404') throw new ApiError(404, 'Gone');
      return [];
    });
    const target = mountEl(DocsPage, { id: 'D404' });
    await settle();
    expect(docs.missing).toBe(true);
    expect(docs.loadError).toBeNull();
    expect(target.textContent).toContain('That page is gone');
  });
});

describe('InboxPage + Inbox', () => {
  it('shows LoadError on initial failure, recovers on retry, and keeps rows on later refresh failure', async () => {
    let mode: 'fail0' | 'ok' | 'fail500' = 'fail0';
    getMock.mockImplementation(async (path) => {
      if (path === '/inbox?limit=200') {
        if (mode === 'fail0') throw new ApiError(0, 'offline');
        if (mode === 'fail500') throw new ApiError(500, 'Temporary blip');
        return [makeInboxEntry()];
      }
      return [];
    });

    await inbox.refresh();
    const target = mountEl(InboxPage);
    expect(board.toast).toBeNull();
    expect(target.querySelector('[role="alert"]')?.textContent).toContain('Could not load your inbox');
    expect(target.querySelector('[role="alert"]')?.textContent).toContain('Reload Slate');

    mode = 'ok';
    target.querySelector<HTMLButtonElement>('[role="alert"] button.primary')!.click();
    await settle();
    expect(target.querySelector('[role="alert"]')).toBeNull();
    expect(target.textContent).toContain('Ship release');

    mode = 'fail500';
    await inbox.refresh();
    flushSync();
    expect(inbox.loaded).toBe(true);
    expect(inbox.entries).toHaveLength(1);
    expect(target.querySelector('[role="alert"]')).toBeNull();
    expect(target.textContent).toContain('Ship release');
    expect(board.toast).toContain('Temporary blip');
  });
});

describe('MembersPage', () => {
  it('shows LoadError instead of Nobody here yet on initial failure and recovers on retry', async () => {
    let mode: 'fail500' | 'fail0' | 'ok' = 'fail500';
    getMock.mockImplementation(async (path) => {
      if (path === '/members') {
        if (mode === 'fail500') throw new ApiError(500, 'Directory error');
        if (mode === 'fail0') throw new ApiError(0, 'offline');
        return [makeMember()];
      }
      return [];
    });

    const target = mountEl(MembersPage);
    await settle();
    expect(board.toast).toBeNull();
    expect(target.textContent).not.toContain('Nobody here yet');
    expect(target.querySelector('[role="alert"]')?.textContent).toContain('Could not load members');

    mode = 'fail0';
    target.querySelector<HTMLButtonElement>('[role="alert"] button.primary')!.click();
    await settle();
    expect(target.querySelector('[role="alert"]')?.textContent).toContain('Reload Slate');

    mode = 'ok';
    target.querySelector<HTMLButtonElement>('[role="alert"] button.primary')!.click();
    await settle();
    expect(target.querySelector('[role="alert"]')).toBeNull();
    expect(target.textContent).toContain('Alex');
  });
});

describe('Settings panels', () => {
  it('AiSettings renders compact LoadError on failure and recovers on Try again', async () => {
    let fail = true;
    getMock.mockImplementation(async (path) => {
      if (path === '/settings/ai') {
        if (fail) throw new ApiError(0, 'offline');
        return {
          enabled: false,
          active: false,
          source: 'none',
          provider: 'anthropic',
          model: 'claude-sonnet-4-6',
          url: '',
          has_api_key: false,
          oauth_connected: false,
          oauth_account: null,
          secret_key_ready: true,
          cli_detected: { claude: false, codex: false },
          defaults: { anthropic: 'claude-sonnet-4-6' },
          backup: { enabled: false, active: false, provider: null, model: '', url: '', has_api_key: false },
        };
      }
      return [];
    });

    const target = mountEl(AiSettings);
    await settle();
    expect(board.toast).toBeNull();
    const alert = target.querySelector('[role="alert"]');
    expect(alert?.classList.contains('compact')).toBe(true);
    expect(alert?.textContent).toContain('Could not load AI settings');
    expect(alert?.textContent).toContain('Reload Slate');

    fail = false;
    alert!.querySelector<HTMLButtonElement>('button.primary')!.click();
    await settle();
    expect(target.querySelector('[role="alert"]')).toBeNull();
    expect(target.querySelector('.ai-settings')).not.toBeNull();
  });

  it('AgentDoneSetting renders compact LoadError on failure and recovers on Try again', async () => {
    let fail = true;
    getMock.mockImplementation(async (path) => {
      if (path === '/settings/agent-done') {
        if (fail) throw new ApiError(500, 'Settings unavailable');
        return { hold: true };
      }
      return [];
    });

    const target = mountEl(AgentDoneSetting);
    await settle();
    expect(board.toast).toBeNull();
    const alert = target.querySelector('[role="alert"]');
    expect(alert?.classList.contains('compact')).toBe(true);
    expect(alert?.textContent).toContain('Could not load agent settings');

    fail = false;
    alert!.querySelector<HTMLButtonElement>('button.primary')!.click();
    await settle();
    expect(target.querySelector('[role="alert"]')).toBeNull();
    expect(target.querySelector<HTMLInputElement>('[data-hold-done]')?.checked).toBe(true);
  });

  it('AgentRules renders compact LoadError on failure and recovers on Try again', async () => {
    let fail = true;
    getMock.mockImplementation(async (path) => {
      if (path === '/settings/agents') {
        if (fail) throw new ApiError(0, 'offline');
        return { default: true, denied: [], actions: [{ key: 'delete_item', label: 'Delete tasks' }] };
      }
      return [];
    });

    const target = mountEl(AgentRules);
    await settle();
    expect(board.toast).toBeNull();
    const alert = target.querySelector('[role="alert"]');
    expect(alert?.classList.contains('compact')).toBe(true);
    expect(alert?.textContent).toContain('Could not load agent rules');
    expect(alert?.textContent).toContain('Reload Slate');

    fail = false;
    alert!.querySelector<HTMLButtonElement>('button.primary')!.click();
    await settle();
    expect(target.querySelector('[role="alert"]')).toBeNull();
    expect(target.textContent).toContain('Delete tasks');
  });

  it('InboxSetting renders compact LoadError on failure and recovers on Try again', async () => {
    let fail = true;
    getMock.mockImplementation(async (path) => {
      if (path === '/settings/inbox') {
        if (fail) throw new ApiError(500, 'Cannot read inbox setting');
        return { inbox_list_id: 'L1' };
      }
      return [];
    });

    const target = mountEl(InboxSetting);
    await settle();
    expect(board.toast).toBeNull();
    const alert = target.querySelector('[role="alert"]');
    expect(alert?.classList.contains('compact')).toBe(true);
    expect(alert?.textContent).toContain('Could not load default list');

    fail = false;
    alert!.querySelector<HTMLButtonElement>('button.primary')!.click();
    await settle();
    expect(target.querySelector('[role="alert"]')).toBeNull();
    expect(target.querySelector<HTMLSelectElement>('select')?.value).toBe('L1');
  });
});
