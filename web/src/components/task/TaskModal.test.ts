// @vitest-environment happy-dom
import { flushSync, mount, unmount } from 'svelte';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { LIST, ev, item } from '../../lib/fixtures';
import { consumeTaskHistoryBack, isTaskHistoryBackPending } from '../../lib/route';
import type { Comment, ItemDetail } from '../../lib/types';

const { getMock, postMock, copyTextMock } = vi.hoisted(() => ({
  getMock: vi.fn(async (): Promise<unknown[]> => []),
  postMock: vi.fn(async () => ({})),
  copyTextMock: vi.fn(async () => true),
}));

vi.mock('../../lib/clipboard', () => ({
  copyText: copyTextMock,
}));

vi.mock('../../lib/api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../../lib/api')>();
  return {
    ...actual,
    api: vi.fn(async () => undefined),
    get: getMock,
    post: postMock,
    patch: vi.fn(async () => ({})),
    put: vi.fn(async () => ({})),
  };
});

vi.mock('../../lib/docs.svelte', () => ({
  docs: { embedding: vi.fn(async () => []) },
}));

vi.mock('../../lib/liveactivity.svelte', () => ({
  liveActivity: { load: vi.fn(), clear: vi.fn(), lines: {}, approvals: {} },
}));

import { board } from '../../lib/store.svelte';
import { task } from '../../lib/task.svelte';
import TaskModal from './TaskModal.svelte';

function makeDetail(over: Partial<ItemDetail> = {}): ItemDetail {
  return {
    ...item({
      id: 'I1',
      list_id: 'L1',
      title: 'Import data',
      waiting_on_account_id: 'me',
      agent: { state: 'blocked', by: 'sc', at: '2026-10-29T10:00:00Z', note: 'Start the import now?' },
    }),
    comments: [],
    events: [],
    subtasks: [],
    checklists: [],
    attachments: [],
    watchers: [],
    ...over,
  };
}

function makeComment(over: Partial<Comment> = {}): Comment {
  return {
    id: 'C1',
    item_id: 'I1',
    author_id: 'sc',
    author_handle: 'my-agent',
    body_md: 'The file is ready.',
    created_at: '2026-10-29T10:00:00Z',
    edited_at: null,
    mentions: [],
    assignee_id: 'me',
    resolved_at: null,
    resolved_by_id: null,
    reactions: [],
    ask: null,
    ...over,
  };
}

beforeEach(() => {
  vi.clearAllMocks();
  getMock.mockResolvedValue([]);
  postMock.mockResolvedValue({});
  copyTextMock.mockResolvedValue(true);
  board.toast = null;
  board.me = {
    account: { id: 'me', handle: 'alex', display_name: 'Alex', kind: 'person', role: 'owner' },
    token_id: 'T1',
    scopes: ['admin'],
    prefs: {},
  };
  board.accounts = {
    me: { id: 'me', handle: 'alex', display_name: 'Alex', kind: 'person' },
    sc: { id: 'sc', handle: 'my-agent', display_name: 'My Agent', kind: 'agent' },
  };
  board.lists = { L1: LIST };
  board.sections = [{ id: 'S1', name: 'Work', slug: 'work', audience: 'work', position: 0, archived_at: null, created_at: '2026-10-20T00:00:00Z' }];
  board.now = new Date('2026-10-29T12:00:00Z');
  board.openId = 'I1';
  task.reset();
  task.filter = 'all';
});

it('requires both a note and a future date to park, and clears them together', async () => {
  const detail = makeDetail({ waiting_on_account_id: null, agent: null });
  board.items = { I1: detail };
  board.detail = detail;
  const update = vi.spyOn(board, 'update').mockResolvedValue(true);
  const target = document.createElement('div');
  document.body.appendChild(target);
  const app = mount(TaskModal, { target });
  flushSync();

  // Details starts collapsed; expand it and switch Waiting to External date mode.
  target.querySelector<HTMLButtonElement>('[data-refs-toggle]')!.click();
  flushSync();
  target.querySelector<HTMLButtonElement>('[data-waiting-mode="external"]')!.click();
  flushSync();

  const button = target.querySelector<HTMLButtonElement>('[data-park-save]')!;
  const note = target.querySelector<HTMLInputElement>('[aria-label="Waiting on note"]')!;
  const date = target.querySelector<HTMLInputElement>('[aria-label="Waiting until date"]')!;
  const fill = (el: HTMLInputElement, value: string) => {
    el.value = value;
    el.dispatchEvent(new Event('input', { bubbles: true }));
    flushSync();
  };
  try {
    expect(button.disabled).toBe(true);
    fill(note, '  Bank reply  ');
    fill(date, '2026-10-29');
    expect(button.disabled).toBe(true);
    fill(date, '2026-10-30');
    expect(button.disabled).toBe(false);
    button.click();
    const parked = { parked_note: 'Bank reply', parked_until: '2026-10-30' };
    expect(update).toHaveBeenLastCalledWith('I1', parked);

    board.items.I1 = { ...detail, ...parked };
    board.detail = { ...detail, ...parked };
    flushSync();
    target.querySelector<HTMLButtonElement>('[data-park-clear]')!.click();
    expect(update).toHaveBeenLastCalledWith('I1', { parked_note: null, parked_until: null });
  } finally {
    await unmount(app);
    target.remove();
    update.mockRestore();
  }
});

describe('TaskModal compact property strip and collapsible Details', () => {
  it('renders essential properties in a compact strip above Description and Done means with Details collapsed by default', async () => {
    const detail = makeDetail({
      waiting_on_account_id: null,
      agent: null,
      priority: 'urgent',
      due_at: '2026-10-30T15:00:00Z',
      tags: ['auth', 'bug'],
      body_md: 'Investigate Safari bfcache refresh race.',
      acceptance_md: '- [ ] Coalesce concurrent refreshes\n- [ ] Add vitest unit test',
    });
    board.items = { I1: detail };
    board.detail = detail;

    const target = document.createElement('div');
    document.body.appendChild(target);
    const app = mount(TaskModal, { target });
    flushSync();

    try {
      const strip = target.querySelector('[data-prop-strip]')!;
      expect(strip).not.toBeNull();
      expect(strip.querySelector('.assignee-picker')).not.toBeNull();
      expect(strip.querySelector('.prio')).not.toBeNull();
      expect(strip.querySelectorAll('.datepick')).toHaveLength(2);
      expect(strip.querySelector('.tag-editor')).not.toBeNull();

      // Details starts collapsed; secondary drawer and empty Dependencies are hidden.
      const toggle = target.querySelector<HTMLButtonElement>('[data-refs-toggle]')!;
      expect(toggle.getAttribute('aria-expanded')).toBe('false');
      expect(target.querySelector('[data-details-drawer]')).toBeNull();
      expect(target.querySelector('.deps')).toBeNull();

      // Core content appears immediately below the strip.
      const desc = target.querySelector('section.desc')!;
      const doneMeans = target.querySelector('section.done-means')!;
      expect(desc).not.toBeNull();
      expect(doneMeans).not.toBeNull();
      expect(strip.compareDocumentPosition(desc) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
      expect(desc.compareDocumentPosition(doneMeans) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();

      // Inline List row is removed; header breadcrumb and Move button remain.
      expect(target.querySelector('.tw-list-pick')).toBeNull();
      expect(target.querySelector('.crumbs .crumb')?.textContent?.trim()).toBe(LIST.name);
      expect(target.querySelector('.tw-move')).not.toBeNull();

      // Reminders and Repeats sit directly on the visible property strip.
      expect(strip.querySelector('.rem')).not.toBeNull();
      expect(strip.querySelector('[data-tw-repeat]')).not.toBeNull();

      // Expanding Details reveals Waiting and Dependencies below Done means.
      toggle.click();
      flushSync();
      expect(toggle.getAttribute('aria-expanded')).toBe('true');
      const drawer = target.querySelector('[data-details-drawer]')!;
      expect(drawer).not.toBeNull();
      expect(doneMeans.compareDocumentPosition(drawer) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
      expect(drawer.querySelector('[data-waiting-control]')).not.toBeNull();
      expect(drawer.querySelector('.deps')).not.toBeNull();
    } finally {
      await unmount(app);
      target.remove();
    }
  });

  it('shows concise summary chips on collapsed Details for populated secondary fields and unifies Waiting modes', async () => {
    getMock.mockImplementation(async (path?: string) =>
      path === '/items/I1/reminders'
        ? [
            {
              id: 'R1',
              item_id: 'I1',
              account_id: 'me',
              account: 'alex',
              remind_at: '2026-10-30T14:00:00Z',
              before_minutes: null,
              at: '2026-10-30T14:00:00Z',
              note: null,
              fired: false,
            },
          ]
        : [],
    );
    const detail = makeDetail({
      waiting_on_account_id: 'sc',
      agent: null,
      parked_until: '2026-11-05',
      parked_note: 'Vendor reply',
      recurrence_id: 'REC1',
      blocked_by: ['I2'],
    });
    board.items = { I1: detail };
    board.detail = detail;
    const update = vi.spyOn(board, 'update').mockResolvedValue(true);

    const target = document.createElement('div');
    document.body.appendChild(target);
    const app = mount(TaskModal, { target });
    flushSync();
    await Promise.resolve();
    await Promise.resolve();
    flushSync();

    try {
      const summary = target.querySelector('[data-refs-summary]')!;
      expect(summary).not.toBeNull();
      const chips = [...summary.querySelectorAll('.refs-chip')].map((c) => c.textContent?.trim());
      expect(chips).toContain('Waiting on My Agent');
      expect(chips.some((c) => c?.startsWith('Parked until'))).toBe(true);
      expect(chips).toContain('1 link');
      expect(chips).not.toContain('1 reminder');
      expect(chips).not.toContain('Repeats');

      // Expand Details and verify unified Waiting switches between person select and external park inputs.
      target.querySelector<HTMLButtonElement>('[data-refs-toggle]')!.click();
      flushSync();
      expect(target.querySelector('select[aria-label="Waiting on"]')).not.toBeNull();
      expect(target.querySelector('[aria-label="Waiting on note"]')).toBeNull();

      target.querySelector<HTMLButtonElement>('[data-waiting-mode="external"]')!.click();
      flushSync();
      expect(target.querySelector('select[aria-label="Waiting on"]')).toBeNull();
      expect(target.querySelector('[aria-label="Waiting on note"]')).not.toBeNull();
      expect(target.querySelector('[aria-label="Waiting until date"]')).not.toBeNull();
    } finally {
      await unmount(app);
      target.remove();
      update.mockRestore();
    }
  });

  it('opens Details into add-dependency mode from the + Dependency quick action', async () => {
    const detail = makeDetail({ waiting_on_account_id: null, agent: null });
    board.items = { I1: detail };
    board.detail = detail;

    const target = document.createElement('div');
    document.body.appendChild(target);
    const app = mount(TaskModal, { target });
    flushSync();

    try {
      const addDep = target.querySelector<HTMLButtonElement>('[data-add-dependency]')!;
      expect(addDep).not.toBeNull();
      addDep.click();
      flushSync();

      expect(target.querySelector('[data-details-drawer]')).not.toBeNull();
      expect(target.querySelector('input[aria-label="Find item"]')).not.toBeNull();
    } finally {
      await unmount(app);
      target.remove();
    }
  });
});

describe('TaskModal ask and waiting banner', () => {
  it('shows the question as heading, "<Agent> asks" below it, renders duplicate option labels, and removes buttons when answered while open', async () => {
    const ask = {
      comment_id: 'C1',
      question: 'Start the import now?',
      options: ['Yes', 'Yes'],
      questions: [{ question: 'Start the import now?', options: ['Yes', 'Yes'] }],
      by_id: 'sc',
      at: '2026-10-29T10:00:00Z',
    };
    const askComment = makeComment({
      id: 'C1',
      ask: { question: ask.question, options: ask.options, questions: ask.questions },
    });
    const detail = makeDetail({ ask, comments: [askComment] });
    board.items = { I1: { ...detail } };
    board.detail = detail;
    task.activity = [{ kind: 'comment', at: askComment.created_at, comment: askComment, event: null }];

    const target = document.createElement('div');
    document.body.appendChild(target);
    const app = mount(TaskModal, { target });

    const banner = target.querySelector('[data-banner="waiting"]');
    expect(banner).not.toBeNull();
    expect(banner?.querySelector('[data-waiting-question]')?.textContent?.trim()).toBe('Start the import now?');
    expect(banner?.textContent).toContain('My Agent asks');
    expect(banner?.textContent).not.toContain('My Agent is waiting on you');

    const bannerButtons = [...target.querySelectorAll<HTMLButtonElement>('[data-banner="waiting"] [data-answer-option]')];
    expect(bannerButtons.map((b) => b.textContent?.trim())).toEqual(['Yes', 'Yes']);

    const commentButtons = [...target.querySelectorAll<HTMLButtonElement>('[data-comment="C1"] [data-answer-option]')];
    expect(commentButtons.map((b) => b.textContent?.trim())).toEqual(['Yes', 'Yes']);

    // Answer while the task window stays open.
    bannerButtons[0].click();
    expect(postMock).toHaveBeenCalledWith('/comments/C1/answer', { option: 'Yes' });

    const resolved = { ...askComment, resolved_at: '2026-10-29T12:00:00Z', resolved_by_id: 'me' };
    const reply = makeComment({
      id: 'C2',
      author_id: 'me',
      author_handle: 'alex',
      body_md: 'Yes',
      created_at: '2026-10-29T12:00:01Z',
      assignee_id: null,
    });
    board.items.I1 = { ...board.items.I1, waiting_on_account_id: null, ask: null, agent: null };
    board.detail = makeDetail({
      waiting_on_account_id: null,
      ask: null,
      agent: null,
      comments: [resolved, reply],
    });
    task.activity = [
      { kind: 'comment', at: resolved.created_at, comment: resolved, event: null },
      { kind: 'comment', at: reply.created_at, comment: reply, event: null },
    ];
    flushSync();

    expect(target.querySelector('[data-banner="waiting"]')).toBeNull();
    expect(target.querySelectorAll('[data-answer-option]')).toHaveLength(0);
    const plainOptions = [...target.querySelectorAll<HTMLElement>('[data-comment="C1"] [data-ask-option]')];
    expect(plainOptions.map((el) => el.textContent?.trim())).toEqual(['Yes', 'Yes']);
    expect(plainOptions.every((el) => el.tagName === 'SPAN')).toBe(true);

    await unmount(app);
    target.remove();
  });

  it('lets the live row ask: null win over a stale detail snapshot ask', async () => {
    const staleAsk = {
      comment_id: 'C1',
      question: 'Stale question?',
      options: ['A', 'B'],
      questions: [{ question: 'Stale question?', options: ['A', 'B'] }],
      by_id: 'sc',
      at: '2026-10-29T10:00:00Z',
    };
    const detail = makeDetail({
      ask: staleAsk,
      comments: [makeComment({ id: 'C1', body_md: 'Which branch should I use?', assignee_id: null })],
      events: [ev({ field: 'waiting_on_account_id', after: 'me', actor_id: 'sc', at: '2026-10-29T10:00:00Z' })],
    });
    // Live board row already cleared ask to null.
    board.items = { I1: { ...detail, ask: null } };
    board.detail = detail;
    task.activity = [];

    const target = document.createElement('div');
    document.body.appendChild(target);
    const app = mount(TaskModal, { target });

    const banner = target.querySelector('[data-banner="waiting"]');
    expect(banner?.querySelectorAll('[data-answer-option]')).toHaveLength(0);
    expect(banner?.textContent).toContain('My Agent is waiting on you');
    expect(banner?.querySelector('[data-waiting-question]')).toBeNull();

    await unmount(app);
    target.remove();
  });

  it('keeps a typed reply working without treating prose as an Ask', async () => {
    const comment = makeComment({ id: 'C1', body_md: 'Which branch should I use?', assignee_id: null });
    const detail = makeDetail({
      ask: null,
      comments: [comment],
      events: [ev({ field: 'waiting_on_account_id', after: 'me', actor_id: 'sc', at: '2026-10-29T10:00:00Z' })],
    });
    board.items = { I1: { ...detail } };
    board.detail = detail;
    task.activity = [{ kind: 'comment', at: comment.created_at, comment, event: null }];

    const target = document.createElement('div');
    document.body.appendChild(target);
    const app = mount(TaskModal, { target });

    const banner = target.querySelector('[data-banner="waiting"]');
    expect(banner?.textContent).toContain('My Agent is waiting on you');
    expect(banner?.textContent).not.toContain('Which branch should I use?');
    expect(banner?.querySelector('[data-waiting-question]')).toBeNull();
    expect(banner?.querySelectorAll('[data-answer-option]')).toHaveLength(0);

    const textarea = target.querySelector<HTMLTextAreaElement>('.compose textarea');
    expect(textarea).not.toBeNull();
    textarea!.value = 'Use main';
    textarea!.dispatchEvent(new Event('input', { bubbles: true }));
    flushSync();

    const sendBtn = target.querySelector<HTMLButtonElement>('.compose button.send');
    expect(sendBtn).not.toBeNull();
    sendBtn!.click();
    await Promise.resolve();

    expect(postMock).toHaveBeenCalledWith(
      '/items/I1/comments',
      expect.objectContaining({ body_md: 'Use main' }),
    );

    await unmount(app);
    target.remove();
  });

  it('shows standing and stalled at the top of the task window, but hides standing when an open ask is shown', async () => {
    const standing = {
      line: 'Check the draft linked above.',
      by_id: 'sc',
      at: '2026-10-29T11:00:00Z',
      move_id: 'me',
    };
    const detail = makeDetail({
      waiting_on_account_id: 'me',
      agent: null,
      ask: null,
      assignees: [{ id: 'sc', handle: 'my-agent', display_name: 'My Agent', kind: 'agent' }],
      standing,
      stalled: true,
    });
    board.items = { I1: { ...detail } };
    board.detail = detail;
    task.activity = [];

    const target = document.createElement('div');
    document.body.appendChild(target);
    const app = mount(TaskModal, { target });

    expect(target.querySelector('[data-standing-line]')?.textContent?.trim()).toBe(standing.line);
    expect(target.querySelector('[data-standing-move]')?.textContent?.trim()).toBe('Your move');
    expect(target.querySelector('[data-stalled]')?.textContent).toContain('Stalled');
    expect(target.querySelector('[data-stalled-run]')?.textContent).toContain('Run now');

    // When an open ask is shown, the question box already says it: do not show both.
    const ask = {
      comment_id: 'C1',
      question: 'Start the import now?',
      options: ['Yes', 'No'],
      questions: [{ question: 'Start the import now?', options: ['Yes', 'No'] }],
      by_id: 'sc',
      at: '2026-10-29T11:30:00Z',
    };
    board.items.I1 = { ...board.items.I1, waiting_on_account_id: 'me', ask, stalled: false };
    board.detail = makeDetail({
      waiting_on_account_id: 'me',
      ask,
      standing: { ...standing, line: ask.question },
      stalled: false,
    });
    flushSync();

    expect(target.querySelector('[data-banner="waiting"]')).not.toBeNull();
    expect(target.querySelector('[data-standing]')).toBeNull();

    await unmount(app);
    target.remove();
  });
});

describe('TaskModal questions and reviews', () => {
  const THREE = {
    question: '3 questions: Which branch should I ship?',
    options: [],
    questions: [
      { question: 'Which branch should I ship?', options: ['main', 'next'] },
      { question: 'Tell the customer today?', options: ['Yes', 'No'] },
      { question: 'Who signs off the invoice?', options: [] },
    ],
  };

  async function open(detail: ItemDetail) {
    board.items = { I1: { ...detail } };
    board.detail = detail;
    task.activity = [
      ...detail.comments.map((comment) => ({ kind: 'comment' as const, at: comment.created_at, comment, event: null })),
    ];
    const target = document.createElement('div');
    document.body.appendChild(target);
    const app = mount(TaskModal, { target });
    flushSync();
    return {
      target,
      close: async () => {
        await unmount(app);
        target.remove();
      },
    };
  }

  it('puts the question block first in the comment, above its author and body', async () => {
    const ask = { ...THREE, comment_id: 'C1', by_id: 'sc', at: '2026-10-29T10:00:00Z' };
    const comment = makeComment({ body_md: 'A long weekly report.\n\nWith many paragraphs.', ask: THREE });
    const { target, close } = await open(makeDetail({ ask, comments: [comment] }));
    try {
      const card = target.querySelector('[data-comment="C1"]')!;
      expect(card.firstElementChild?.matches('[data-ask-box]')).toBe(true);
      expect(card.querySelectorAll('[data-ask-box]')).toHaveLength(1);
      expect(card.querySelector('.ask-pill')).toBeNull();
      // Three questions: nothing in the thread answers them one tap at a time.
      expect(card.querySelectorAll('[data-answer-option]')).toHaveLength(0);
      expect(target.querySelector('[data-banner="waiting"] .wq-heading')?.textContent?.trim()).toBe('My Agent needs 3 answers from you');
    } finally {
      await close();
    }
  });

  it('keeps the question block in full on a folded comment', async () => {
    const asked = makeComment({ id: 'C1', ask: THREE, resolved_at: '2026-10-29T10:30:00Z', resolved_by_id: 'me' });
    const reply = makeComment({
      id: 'C2',
      author_id: 'me',
      author_handle: 'alex',
      body_md: 'Answers',
      created_at: '2026-10-29T10:30:00Z',
      assignee_id: null,
    });
    const later = makeComment({ id: 'C3', body_md: 'Done, shipped.', created_at: '2026-10-29T11:00:00Z', assignee_id: null });
    const { target, close } = await open(
      makeDetail({ waiting_on_account_id: null, agent: null, ask: null, comments: [asked, reply, later] }),
    );
    try {
      const article = target.querySelector('article[data-chat-collapsed][data-comment="C1"]')!;
      expect(article).not.toBeNull();
      const block = article.querySelector(':scope > [data-ask-box]:first-child')!;
      expect(block).not.toBeNull();
      expect(block.closest('[inert]')).toBeNull();
      expect(article.querySelector('.comment-content[inert]')).not.toBeNull();
      expect(block.getAttribute('data-ask-state')).toBe('answered');
      expect([...block.querySelectorAll('[data-ask-question]')].map((q) => q.textContent?.trim())).toEqual(
        THREE.questions.map((q) => q.question),
      );
    } finally {
      await close();
    }
  });

  it('does not offer a new live Ask when the detail still says the viewer is waiting', async () => {
    const q = { question: 'Start the import now?', options: ['Yes', 'No'] };
    const ask = { ...q, questions: [q], comment_id: 'C1', by_id: 'sc', at: '2026-10-29T10:00:00Z' };
    const detail = makeDetail({ ask });
    const { target, close } = await open(detail);
    try {
      expect(target.querySelector('[data-banner="waiting"] [data-answer-option]')).not.toBeNull();
      board.items = { I1: {
        ...detail,
        waiting_on_account_id: 'other',
        ask: { ...ask, comment_id: 'C2', question: 'Should the next report wait?',
          questions: [{ ...q, question: 'Should the next report wait?' }] },
      } };
      flushSync();
      expect(target.querySelector('[data-banner="waiting"]')).toBeNull();
    } finally {
      await close();
    }
  });

  it('keeps asking for the rest once part of an ask is answered, without the red badge', async () => {
    const questions = THREE.questions.map((q, i) => ({ ...q, id: `q${i + 1}`, status: i ? ('open' as const) : ('answered' as const), answer: i ? null : 'main' }));
    const comment = makeComment({ ask: { ...THREE, questions } });
    const agent = { state: 'blocked' as const, by: 'sc', at: '2026-10-29T10:00:00Z', note: THREE.question };
    const { target, close } = await open(
      makeDetail({ waiting_on_account_id: null, ask: null, agent, open_asks: ['me', 'sc'], comments: [comment] }),
    );
    try {
      const banner = target.querySelector('[data-banner="waiting"]')!;
      expect(banner.querySelector('.wq-heading')?.textContent?.trim()).toBe('My Agent needs 2 answers from you');
      expect(banner.querySelector('[data-not-waiting]')).toBeNull(); // the card waits on the agent now
      expect(target.querySelector('.agent-badge')).toBeNull();
    } finally {
      await close();
    }
  });

  it('shows a review for the viewer as a banner saying what to check, in place of the badge', async () => {
    const standing = { line: 'Check the totals in the March column', by_id: 'sc', at: '2026-10-29T11:00:00Z', move_id: 'me' };
    const agent = { state: 'review' as const, by: 'sc', at: '2026-10-29T11:00:00Z', note: 'Here is the weekly report.' };
    const { target, close } = await open(makeDetail({ waiting_on_account_id: null, ask: null, agent, standing }));
    try {
      const banner = target.querySelector('[data-banner="review"]')!;
      expect(banner.querySelector('.wq-heading')?.textContent?.trim()).toBe(standing.line);
      expect(target.querySelector('.tw-head')?.textContent).not.toContain('weekly report');
      expect(target.querySelector('.agent-badge')).toBeNull();
      expect(target.querySelector('[data-standing]')).toBeNull();
      banner.querySelector<HTMLButtonElement>('[data-keep-open]')!.click();
      expect(postMock).toHaveBeenCalledWith('/items/I1/report', { state: 'idle', comment: false });
    } finally {
      await close();
    }
  });

  it('shows no move mark when the card is assigned to the viewer but needs nothing from them', async () => {
    const me = { id: 'me', handle: 'alex', display_name: 'Alex', kind: 'person' as const };
    const standing = { line: "Waiting on the vendor's reply", by_id: 'sc', at: '2026-10-29T11:00:00Z', move_id: 'me' };
    const { target, close } = await open(
      makeDetail({ waiting_on_account_id: null, ask: null, agent: null, assignees: [me], standing }),
    );
    try {
      expect(target.querySelector('[data-standing-line]')?.textContent).toBe(standing.line);
      expect(target.querySelector('[data-standing-move]')).toBeNull();
    } finally {
      await close();
    }
  });

  it('keeps the review badge and shows no move mark or banner on a parked review', async () => {
    const standing = { line: 'Check the totals in the March column', by_id: 'sc', at: '2026-10-29T11:00:00Z', move_id: 'me' };
    const agent = { state: 'review' as const, by: 'sc', at: '2026-10-29T11:00:00Z', note: 'Here is the weekly report.' };
    const { target, close } = await open(
      makeDetail({ waiting_on_account_id: null, ask: null, agent, standing, parked_until: '2026-12-01', parked_note: 'Vendor reply' }),
    );
    try {
      expect(target.querySelector('[data-banner="review"]')).toBeNull();
      expect(target.querySelector('[data-standing-move]')).toBeNull();
      expect(target.querySelector('.agent-badge [data-approve]')).not.toBeNull();
    } finally {
      await close();
    }
  });

  it('shows another viewer the review badge with what to check in place of the note', async () => {
    const standing = { line: 'Check the totals in the March column', by_id: 'sc', at: '2026-10-29T11:00:00Z', move_id: 'sc' };
    const agent = { state: 'review' as const, by: 'sc', at: '2026-10-29T11:00:00Z', note: 'Here is the weekly report.' };
    const { target, close } = await open(makeDetail({ waiting_on_account_id: null, ask: null, agent, standing }));
    try {
      expect(target.querySelector('[data-banner="review"]')).toBeNull();
      const badge = target.querySelector('.agent-badge')!;
      expect(badge.querySelector('.note')?.textContent?.trim()).toBe(standing.line);
      expect(badge.getAttribute('title')).not.toContain('weekly report');
      expect(target.querySelector('[data-standing-move]')?.textContent?.trim()).toBe('My Agent');
      expect(target.querySelectorAll('[data-standing-line]')).toHaveLength(0);
    } finally {
      await close();
    }
  });

  it('closes the task window when approving a held finished card', async () => {
    const standing = { line: 'Drafted the quarterly memo', by_id: 'sc', at: '2026-10-29T11:00:00Z', move_id: 'me' };
    const agent = { state: 'review' as const, finished: true, by: 'sc', at: '2026-10-29T11:00:00Z', note: 'Done.' };
    const { patch } = await import('../../lib/api');
    vi.mocked(patch).mockResolvedValueOnce({ ...item({ id: 'I1', list_id: 'L1', status: LIST.statuses[2] }) });
    const { target, close } = await open(makeDetail({ waiting_on_account_id: null, ask: null, agent, standing }));
    try {
      const okBtn = target.querySelector<HTMLButtonElement>('[data-approve]')!;
      expect(okBtn).not.toBeNull();
      okBtn.click();
      await Promise.resolve();
      await Promise.resolve();
      expect(board.openId).toBeNull();
    } finally {
      await close();
    }
  });
});

describe('TaskModal ID copy feedback', () => {
  it('shows inline copied state on the ID button and clears it after 1400ms', async () => {
    vi.useFakeTimers();
    const detail = makeDetail({ id: 'abc123def456', waiting_on_account_id: null, agent: null });
    board.items = { [detail.id]: detail };
    board.detail = detail;
    board.openId = detail.id;
    const target = document.createElement('div');
    document.body.appendChild(target);
    const app = mount(TaskModal, { target });
    flushSync();

    try {
      const btn = target.querySelector<HTMLButtonElement>('.tw-top .id')!;
      expect(btn).not.toBeNull();
      expect(btn.classList.contains('copied')).toBe(false);
      expect(btn.getAttribute('aria-label')).toBe('Copy task ID');
      expect(btn.getAttribute('title')).toBe(`Copy ID ${detail.id}`);
      expect(btn.querySelector('[role="status"]')).toBeNull();

      btn.click();
      await Promise.resolve();
      await Promise.resolve();
      flushSync();

      expect(copyTextMock).toHaveBeenCalledWith(detail.id);
      expect(btn.classList.contains('copied')).toBe(true);
      expect(btn.getAttribute('aria-label')).toBe('Copied task ID');
      expect(btn.getAttribute('title')).toBe('Copied!');
      expect(btn.querySelector('[role="status"]')?.textContent?.trim()).toBe('Copied');

      vi.advanceTimersByTime(1399);
      flushSync();
      expect(btn.classList.contains('copied')).toBe(true);

      vi.advanceTimersByTime(1);
      flushSync();
      expect(btn.classList.contains('copied')).toBe(false);
      expect(btn.getAttribute('aria-label')).toBe('Copy task ID');
      expect(btn.getAttribute('title')).toBe(`Copy ID ${detail.id}`);
      expect(btn.querySelector('[role="status"]')).toBeNull();
    } finally {
      await unmount(app);
      target.remove();
      vi.useRealTimers();
    }
  });

  it('clears copied state when switching to another task', async () => {
    vi.useFakeTimers();
    const first = makeDetail({ id: 'first1234567', waiting_on_account_id: null, agent: null });
    const second = makeDetail({ id: 'second123456', waiting_on_account_id: null, agent: null });
    board.items = { [first.id]: first, [second.id]: second };
    board.detail = first;
    board.openId = first.id;
    const target = document.createElement('div');
    document.body.appendChild(target);
    const app = mount(TaskModal, { target });
    flushSync();

    try {
      const btn = target.querySelector<HTMLButtonElement>('.tw-top .id')!;
      btn.click();
      await Promise.resolve();
      await Promise.resolve();
      flushSync();
      expect(btn.classList.contains('copied')).toBe(true);

      board.detail = second;
      board.openId = second.id;
      flushSync();
      expect(btn.classList.contains('copied')).toBe(false);
      expect(btn.getAttribute('title')).toBe(`Copy ID ${second.id}`);
    } finally {
      await unmount(app);
      target.remove();
      vi.useRealTimers();
    }
  });

  it('falls back to flashing the raw ID without marking copied when clipboard copy fails', async () => {
    copyTextMock.mockResolvedValueOnce(false);
    const detail = makeDetail({ id: 'fail12345678', waiting_on_account_id: null, agent: null });
    board.items = { [detail.id]: detail };
    board.detail = detail;
    board.openId = detail.id;
    const target = document.createElement('div');
    document.body.appendChild(target);
    const app = mount(TaskModal, { target });
    flushSync();

    try {
      const btn = target.querySelector<HTMLButtonElement>('.tw-top .id')!;
      btn.click();
      await Promise.resolve();
      await Promise.resolve();
      flushSync();

      expect(copyTextMock).toHaveBeenCalledWith(detail.id);
      expect(btn.classList.contains('copied')).toBe(false);
      expect(btn.querySelector('[role="status"]')).toBeNull();
      expect(board.toast).toBe(detail.id);
    } finally {
      await unmount(app);
      target.remove();
    }
  });
});

describe('TaskModal history synchronization', () => {
  it('pushes a tagged history entry preserving unrelated query params and pops on close', async () => {
    history.replaceState(null, '', '#/archive?tab=trash');
    const pushSpy = vi.spyOn(history, 'pushState');
    const backSpy = vi.spyOn(history, 'back').mockImplementation(() => {});

    const detail = makeDetail({ id: 'taskpush1234', waiting_on_account_id: null, agent: null });
    board.items = { [detail.id]: detail };
    board.detail = detail;
    board.openId = detail.id;
    const target = document.createElement('div');
    document.body.appendChild(target);
    const app = mount(TaskModal, { target });
    flushSync();

    try {
      expect(pushSpy).toHaveBeenCalledWith(
        expect.objectContaining({ slateTaskModal: true }),
        '',
        '#/archive?tab=trash&task=taskpush1234',
      );
      expect(location.hash).toBe('#/archive?tab=trash&task=taskpush1234');
    } finally {
      await unmount(app);
      target.remove();
    }
    expect(backSpy).toHaveBeenCalledTimes(1);
    expect(isTaskHistoryBackPending()).toBe(true);
    expect(consumeTaskHistoryBack()).toBe(true);
    history.replaceState(null, '', '#/everything');
  });

  it('defers URL sync when a new task opens before a prior history.back() settles', async () => {
    history.replaceState(null, '', '#/list/L1');
    const backSpy = vi.spyOn(history, 'back').mockImplementation(() => {});
    const replaceSpy = vi.spyOn(history, 'replaceState');

    const first = makeDetail({ id: 'firsttask123', waiting_on_account_id: null, agent: null });
    const second = makeDetail({ id: 'secondtask12', waiting_on_account_id: null, agent: null });
    board.items = { [first.id]: first, [second.id]: second };
    board.detail = first;
    board.openId = first.id;
    const target = document.createElement('div');
    document.body.appendChild(target);
    const app1 = mount(TaskModal, { target });
    flushSync();
    await unmount(app1);
    expect(backSpy).toHaveBeenCalledTimes(1);
    expect(isTaskHistoryBackPending()).toBe(true);

    replaceSpy.mockClear();
    board.detail = second;
    board.openId = second.id;
    const app2 = mount(TaskModal, { target });
    flushSync();
    try {
      expect(replaceSpy).not.toHaveBeenCalled();
    } finally {
      consumeTaskHistoryBack();
      await unmount(app2);
      target.remove();
      consumeTaskHistoryBack();
      history.replaceState(null, '', '#/everything');
    }
  });

  it('strips ?task= in place without calling history.back() for a direct deep link', async () => {
    history.replaceState(null, '', '#/archive?tab=trash&task=deep12345678');
    const pushSpy = vi.spyOn(history, 'pushState');
    const replaceSpy = vi.spyOn(history, 'replaceState');
    const backSpy = vi.spyOn(history, 'back').mockImplementation(() => {});

    const detail = makeDetail({ id: 'deep12345678', waiting_on_account_id: null, agent: null });
    board.items = { [detail.id]: detail };
    board.detail = detail;
    board.openId = detail.id;
    const target = document.createElement('div');
    document.body.appendChild(target);
    const app = mount(TaskModal, { target });
    flushSync();

    try {
      expect(pushSpy).not.toHaveBeenCalled();
    } finally {
      await unmount(app);
      target.remove();
    }
    expect(backSpy).not.toHaveBeenCalled();
    expect(replaceSpy).toHaveBeenCalledWith(null, '', '#/archive?tab=trash');
    expect(location.hash).toBe('#/archive?tab=trash');
    history.replaceState(null, '', '#/everything');
  });

  it('does not touch history on destroy when navigation already removed ?task=', async () => {
    history.replaceState(null, '', '#/list/L1');
    const backSpy = vi.spyOn(history, 'back').mockImplementation(() => {});
    const replaceSpy = vi.spyOn(history, 'replaceState');

    const detail = makeDetail({ id: 'navaway12345', waiting_on_account_id: null, agent: null });
    board.items = { [detail.id]: detail };
    board.detail = detail;
    board.openId = detail.id;
    const target = document.createElement('div');
    document.body.appendChild(target);
    const app = mount(TaskModal, { target });
    flushSync();

    // Simulate navigating away (e.g. via g chord or sidebar link) before unmount.
    replaceSpy.mockClear();
    history.replaceState(null, '', '#/inbox');
    replaceSpy.mockClear();

    await unmount(app);
    target.remove();

    expect(backSpy).not.toHaveBeenCalled();
    expect(replaceSpy).not.toHaveBeenCalled();
    expect(location.hash).toBe('#/inbox');
  });
});

it('a refused title goes back to the one the task still has', async () => {
  const detail = makeDetail();
  board.detail = detail;
  board.openId = 'I1';
  const update = vi.spyOn(board, 'update').mockResolvedValue(false);
  const target = document.createElement('div');
  document.body.appendChild(target);
  const app = mount(TaskModal, { target });
  try {
    flushSync();
    const box = target.querySelector<HTMLTextAreaElement>('textarea[aria-label="Title"]')!;
    box.focus();
    box.value = 'Not allowed';
    box.dispatchEvent(new Event('input', { bubbles: true }));
    box.blur();
    await vi.waitFor(() => {
      flushSync();
      expect(box.value).toBe('Import data');
    });
    expect(update).toHaveBeenCalledWith('I1', { title: 'Not allowed' });
  } finally {
    update.mockRestore();
    await unmount(app);
    target.remove();
  }
});

describe('custom fields in TaskModal', () => {
  it('renders no custom fields section when the list defines none', async () => {
    const detail = makeDetail({ waiting_on_account_id: null, agent: null });
    board.lists = { L1: { ...LIST, custom_fields: [] } };
    board.items = { I1: detail };
    board.detail = detail;
    const target = document.createElement('div');
    document.body.appendChild(target);
    const app = mount(TaskModal, { target });
    try {
      flushSync();
      expect(target.querySelector('[data-custom-fields]')).toBeNull();
    } finally {
      await unmount(app);
      target.remove();
    }
  });

  it('renders all four custom field types, saves via board.update, and stays live over SSE', async () => {
    const fields = [
      { id: 'cf_text', list_id: 'L1', name: 'Client', field_type: 'text' as const, options: null, position: 0, created_at: '2026-10-20T00:00:00Z', updated_at: '2026-10-20T00:00:00Z' },
      { id: 'cf_drop', list_id: 'L1', name: 'Stage', field_type: 'dropdown' as const, options: ['Draft', 'Active'], position: 1, created_at: '2026-10-20T00:00:00Z', updated_at: '2026-10-20T00:00:00Z' },
      { id: 'cf_num', list_id: 'L1', name: 'Budget', field_type: 'number' as const, options: null, position: 2, created_at: '2026-10-20T00:00:00Z', updated_at: '2026-10-20T00:00:00Z' },
      { id: 'cf_chk', list_id: 'L1', name: 'Approved', field_type: 'checkbox' as const, options: null, position: 3, created_at: '2026-10-20T00:00:00Z', updated_at: '2026-10-20T00:00:00Z' },
    ];
    board.lists = { L1: { ...LIST, custom_fields: fields } };
    const detail = makeDetail({
      waiting_on_account_id: null,
      agent: null,
      custom_fields: { cf_text: 'Harbor', cf_drop: 'Draft', cf_num: 1200, cf_chk: false },
    });
    board.items = { I1: { ...detail } };
    board.detail = detail;

    const update = vi.spyOn(board, 'update').mockImplementation(async (_id, changes) => {
      const cf = (changes as { custom_fields?: Record<string, string | number | boolean | null> }).custom_fields;
      if (cf) {
        const next = { ...(board.items.I1.custom_fields ?? {}) };
        for (const [k, v] of Object.entries(cf)) {
          if (v === null) delete next[k];
          else next[k] = v;
        }
        board.items.I1 = { ...board.items.I1, custom_fields: next };
        board.detail = { ...board.detail!, custom_fields: next };
      }
      return true;
    });

    const target = document.createElement('div');
    document.body.appendChild(target);
    const app = mount(TaskModal, { target });
    try {
      flushSync();
      expect(target.querySelector('[data-custom-fields]')).not.toBeNull();

      const textInput = target.querySelector<HTMLInputElement>('[aria-label="Client"]')!;
      const dropSelect = target.querySelector<HTMLSelectElement>('[aria-label="Stage"]')!;
      const numInput = target.querySelector<HTMLInputElement>('[aria-label="Budget"]')!;
      const chkInput = target.querySelector<HTMLInputElement>('[aria-label="Approved"]')!;

      expect(textInput.value).toBe('Harbor');
      expect(dropSelect.value).toBe('Draft');
      expect(numInput.value).toBe('1200');
      expect(chkInput.checked).toBe(false);

      // Edit Short text
      textInput.focus();
      textInput.value = 'Northstar';
      textInput.dispatchEvent(new Event('input', { bubbles: true }));
      textInput.blur();
      await vi.waitFor(() => expect(update).toHaveBeenCalledWith('I1', { custom_fields: { cf_text: 'Northstar' } }));

      // Change Dropdown
      dropSelect.value = 'Active';
      dropSelect.dispatchEvent(new Event('change', { bubbles: true }));
      await vi.waitFor(() => expect(update).toHaveBeenCalledWith('I1', { custom_fields: { cf_drop: 'Active' } }));

      // Edit Number, then clear to null
      numInput.focus();
      numInput.value = '2500.5';
      numInput.dispatchEvent(new Event('input', { bubbles: true }));
      numInput.blur();
      await vi.waitFor(() => expect(update).toHaveBeenCalledWith('I1', { custom_fields: { cf_num: 2500.5 } }));

      numInput.focus();
      numInput.value = '';
      numInput.dispatchEvent(new Event('input', { bubbles: true }));
      numInput.blur();
      await vi.waitFor(() => expect(update).toHaveBeenCalledWith('I1', { custom_fields: { cf_num: null } }));

      // Toggle Checkbox
      chkInput.click();
      await vi.waitFor(() => expect(update).toHaveBeenCalledWith('I1', { custom_fields: { cf_chk: true } }));

      // Live SSE update on board.items updates the modal immediately
      board.items.I1 = {
        ...board.items.I1,
        custom_fields: { ...(board.items.I1.custom_fields ?? {}), cf_text: 'Beacon' },
      };
      flushSync();
      expect(textInput.value).toBe('Beacon');
    } finally {
      update.mockRestore();
      await unmount(app);
      target.remove();
    }
  });
});
