// @vitest-environment happy-dom
// Pictures on a task and in chat, through the real components: how often each one is downloaded,
// and what is still held in memory afterwards. The test answers every picture request itself, so
// it decides which lands, fails or is cut off, and when.
import { flushSync, mount, unmount } from 'svelte';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { ChatMessage } from '../lib/chat';
import { LIST, item } from '../lib/fixtures';
import type { Attachment, ItemDetail } from '../lib/types';

vi.mock('../lib/api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../lib/api')>()),
  api: vi.fn(async () => undefined),
  get: vi.fn(async () => []),
  post: vi.fn(async () => ({})),
}));
vi.mock('../lib/docs.svelte', () => ({ docs: { embedding: vi.fn(async () => []) } }));
vi.mock('../lib/liveactivity.svelte', () => ({
  liveActivity: { load: vi.fn(), clear: vi.fn(), lines: {}, approvals: {} },
}));

import { chat } from '../lib/chat.svelte';
import { board } from '../lib/store.svelte';
import MessageItem from './chat/MessageItem.svelte';
import TaskModal from './task/TaskModal.svelte';

/** One picture request the board made. */
interface Ask {
  id: string;
  stopped: boolean;
  land: () => Promise<void>;
  refuse: () => Promise<void>;
  cut: () => Promise<void>;
}
let asks: Ask[];
/** Object URLs made and not given back. */
let held: Set<string>;
let target: HTMLElement;
let app: Record<string, unknown> | null;

async function settle() {
  for (let i = 0; i < 20; i++) await Promise.resolve();
  await new Promise((r) => setTimeout(r));
  flushSync();
}
const asked = () => asks.map((a) => a.id);
const last = (id: string) => asks.filter((a) => a.id === id).at(-1)!;
const shown = () => [...target.querySelectorAll<HTMLImageElement>('.thumb img, .chat-file-image img')].map((i) => i.alt);

beforeEach(() => {
  asks = [];
  held = new Set();
  let n = 0;
  vi.spyOn(URL, 'createObjectURL').mockImplementation(() => {
    const url = `blob:${++n}`;
    held.add(url);
    return url;
  });
  vi.spyOn(URL, 'revokeObjectURL').mockImplementation((url) => void held.delete(url));
  vi.stubGlobal('fetch', (url: string, init: RequestInit = {}) => {
    const id = /\/(?:attachments|message-files)\/(\w+)$/.exec(url)?.[1];
    if (!id) return Promise.resolve(new Response('[]'));
    return new Promise<Response>((resolve, reject) => {
      const ask: Ask = {
        id,
        stopped: false,
        land: () => (resolve(new Response('picture')), settle()),
        refuse: () => (resolve(new Response('', { status: 503 })), settle()),
        cut: () => (reject(new TypeError('Failed to fetch')), settle()),
      };
      init.signal?.addEventListener('abort', () => {
        ask.stopped = true;
        reject(new DOMException('Aborted', 'AbortError'));
      });
      asks.push(ask);
    });
  });
  board.me = {
    account: { id: 'me', handle: 'alex', display_name: 'Alex', kind: 'person', role: 'owner' },
    token_id: 'T1',
    scopes: ['admin'],
    prefs: {},
  };
  board.accounts = { me: { id: 'me', handle: 'alex', display_name: 'Alex', kind: 'person' } };
  board.lists = { L1: LIST };
  board.conn = 'live';
  target = document.createElement('div');
  document.body.appendChild(target);
  app = null;
});
afterEach(async () => {
  await close();
  chat.stop();
  target.remove();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

const picture = (id: string) => ({ id, filename: id, content_type: 'image/png', size: 10, created_at: '2026-10-29T10:00:00Z' });

function show(id: string, pictures: string[]) {
  board.openId = id;
  board.detail = {
    ...item({ id }),
    comments: [],
    events: [],
    subtasks: [],
    checklists: [],
    watchers: [],
    attachments: pictures.map(picture) as unknown as Attachment[],
  } as ItemDetail;
  flushSync();
}
function openTask(id: string, pictures: string[]) {
  show(id, pictures);
  app = mount(TaskModal, { target });
  flushSync();
}
/** As App does: the window goes when no task is open. */
async function close() {
  board.close();
  if (app) await unmount(app);
  app = null;
  await settle();
}

describe('pictures on a task', () => {
  const TEN = Array.from({ length: 10 }, (_, i) => `P${i}`);

  it('downloads each of ten once, however they land, and holds none after closing', async () => {
    openTask('I1', TEN);
    for (const id of TEN) await last(id).land();
    expect(asked()).toEqual(TEN);
    expect(shown()).toEqual(TEN);
    expect(held.size).toBe(10);
    await close();
    expect(held.size).toBe(0);
  });

  it('closing mid-download stops the rest, and one that lands late is not kept', async () => {
    openTask('I1', TEN);
    await last('P0').land();
    await close();
    expect(asks.slice(1).every((a) => a.stopped)).toBe(true);
    for (const a of [...asks]) await a.land();
    expect(held.size).toBe(0);
    expect(asks).toHaveLength(10);
  });

  it('switching tasks stops the old downloads at once, before the next task has loaded', async () => {
    openTask('I1', ['A1', 'A2']);
    await last('A1').land();
    board.openId = 'I2';
    board.detail = null;
    flushSync();
    expect(last('A2').stopped).toBe(true);
    expect(held.size).toBe(0);

    show('I2', ['B1', 'B2']);
    show('I3', ['C1', 'C2']);
    for (const a of [...asks]) await a.land();
    expect(asked()).toEqual(['A1', 'A2', 'B1', 'B2', 'C1', 'C2']);
    expect(asks.map((a) => a.stopped)).toEqual([false, true, true, true, false, false]);
    expect(shown()).toEqual(['C1', 'C2']);
    expect(held.size).toBe(2);
  });

  it('one that failed keeps its file icon and is asked for again when the task refreshes', async () => {
    openTask('I1', ['P1', 'P2', 'P3']);
    await last('P1').refuse();
    await last('P2').land();
    await last('P3').land();
    expect(shown()).toEqual(['P2', 'P3']);

    show('I1', ['P1', 'P2', 'P3']);
    await last('P1').land();
    expect(asked()).toEqual(['P1', 'P2', 'P3', 'P1']);
    expect(shown()).toEqual(['P1', 'P2', 'P3']);
  });

  it('one the line cut off is asked for again when the line is back; the others are not', async () => {
    openTask('I1', ['P1', 'P2']);
    await last('P1').land();
    await last('P2').cut();
    board.conn = 'reconnecting';
    flushSync();
    await last('P2').cut();
    board.conn = 'live';
    flushSync();
    await last('P2').land();
    expect(asked().filter((id) => id === 'P1')).toHaveLength(1);
    expect(shown()).toEqual(['P1', 'P2']);
    expect(held.size).toBe(2);
  });

  it('one that is removed or replaced while the task is open is let go; the others stay', async () => {
    openTask('I1', ['P1', 'P2', 'P3']);
    await last('P1').land();
    await last('P2').land();
    show('I1', ['P2', 'P4']); // P1 removed, P3 replaced before it had landed
    expect(last('P3').stopped).toBe(true);
    expect(held.size).toBe(1);
    await last('P4').land();
    expect(asked()).toEqual(['P1', 'P2', 'P3', 'P4']);
    expect(shown()).toEqual(['P2', 'P4']);
    expect(held.size).toBe(2);
  });
});

describe('pictures in chat', () => {
  function openMessage(pictures: string[]) {
    const m: ChatMessage = {
      id: 'M1',
      channel: 'general',
      parent_id: null,
      author_id: 'me',
      body_md: 'Look',
      mentions: [],
      item_id: null,
      created_at: '2026-10-29T10:00:00Z',
      edited_at: null,
      deleted_at: null,
      reactions: [],
      reply_count: 0,
      last_reply_at: null,
      reply_author_ids: [],
      linked_items: [],
      files: pictures.map(picture),
    };
    app = mount(MessageItem, { target, props: { m } });
    flushSync();
  }

  it('downloads each of ten in a message once, and keeps them for the next visit', async () => {
    const ten = Array.from({ length: 10 }, (_, i) => `F${i}`);
    openMessage(ten);
    for (const id of ten) await last(id).land();
    expect(shown()).toEqual(ten);
    await close();
    openMessage(ten);
    expect(asked()).toEqual(ten);
  });

  it('more pictures than it keeps does not start them over', async () => {
    openMessage(Array.from({ length: 203 }, (_, i) => `F${i}`));
    for (let i = 0; i < asks.length && i < 400; i++) void asks[i].land();
    await settle();
    await settle();
    expect(asks).toHaveLength(203);
    expect(held.size).toBe(200);
  });

  it('asks again for one that failed when the line is back', async () => {
    openMessage(['F1', 'F2']);
    await last('F1').land();
    await last('F2').cut();
    board.conn = 'reconnecting';
    flushSync();
    await last('F2').cut();
    board.conn = 'live';
    flushSync();
    await last('F2').land();
    expect(asked().filter((id) => id === 'F1')).toHaveLength(1);
    expect(shown()).toEqual(['F1', 'F2']);
  });

  it('signing out mid-download stops it, and nothing is kept', async () => {
    openMessage(['F1', 'F2']);
    await last('F1').land();
    chat.stop();
    await last('F2').land();
    expect(last('F2').stopped).toBe(true);
    expect(held.size).toBe(0);
  });
});
