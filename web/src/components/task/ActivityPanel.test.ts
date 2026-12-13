// @vitest-environment happy-dom
import { flushSync, mount, unmount } from 'svelte';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { item } from '../../lib/fixtures';
import { WORK_FRESH_MS } from '../../lib/pickup';
import type { Comment } from '../../lib/types';
import ActivityPanel from './ActivityPanel.svelte';

vi.mock('../../lib/store.svelte', () => {
  const accounts = {
    'my-agent': { id: 'my-agent', handle: 'my-agent', display_name: 'My Agent', kind: 'agent' },
    alex: { id: 'alex', handle: 'alex', display_name: 'Alex', kind: 'person' },
  };
  return {
    board: {
      accounts,
      accountName: (id: keyof typeof accounts) => accounts[id]?.display_name,
      now: new Date('2026-10-20T12:00:00Z'),
      pickable: Object.values(accounts),
      projectAgents: () => [],
      onSignOut: vi.fn(),
    },
  };
});
vi.mock('../../lib/task.svelte', () => ({ task: { me: 'alex', filter: 'all', loadActivity: vi.fn() } }));

const created = '2026-10-20T11:00:00Z';
const comments: Comment[] = [
  { id: 'resolved', item_id: 'I1', author_id: 'alex', body_md: 'Check the stock.', created_at: '2026-10-20T10:00:00Z', edited_at: null, assignee_id: 'my-agent', resolved_at: created },
  { id: 'open', item_id: 'I1', author_id: 'alex', body_md: 'Check the price too.', created_at: '2026-10-20T10:01:00Z', edited_at: null, assignee_id: 'my-agent' },
  { id: 'report', item_id: 'I1', author_id: 'my-agent', body_md: '**Twelve** in stock.\n\nThe next delivery is Friday.', created_at: created, edited_at: null },
  { id: 'answer', item_id: 'I1', author_id: 'my-agent', body_md: 'There is room for six more.', created_at: '2026-10-20T12:00:00Z', edited_at: null },
];

it('shows earlier comments as cards and toggles their previews in place', async () => {
  const target = document.createElement('div');
  const app = mount(ActivityPanel, {
    target,
    props: { item: { ...item(), subtasks: [], comments, events: [] }, onattach: vi.fn() },
  });

  try {
    const report = target.querySelector<HTMLElement>('article[data-comment="report"][data-chat-collapsed]')!;
    expect(report).not.toBeNull();
    expect(report.querySelector('.avatar.agent')).not.toBeNull();
    expect(report.querySelector('.who strong')?.textContent).toBe('My Agent');
    expect(report.querySelector('time')?.dateTime).toBe(created);
    expect(report.querySelector('time')?.textContent).toBeTruthy();
    expect(report.querySelector('.md strong')?.textContent).toBe('Twelve');
    const toggle = report.querySelector<HTMLButtonElement>('button[aria-expanded="false"]')!;
    expect(toggle.textContent?.trim()).toBe('Show all');
    expect(toggle.tabIndex).toBe(0);

    flushSync(() => toggle.click());
    expect(report.hasAttribute('data-chat-collapsed')).toBe(false);
    expect(report.querySelector('.md')?.textContent).toContain('The next delivery is Friday.');
    expect(toggle.textContent?.trim()).toBe('Show less');
    expect(toggle.getAttribute('aria-expanded')).toBe('true');

    flushSync(() => toggle.click());
    expect(report.hasAttribute('data-chat-collapsed')).toBe(true);
    expect(toggle.getAttribute('aria-expanded')).toBe('false');

    const person = target.querySelector('article[data-comment="resolved"][data-chat-collapsed]');
    expect(person?.querySelector('.who strong')?.textContent).toBe('Alex');
    expect(person?.classList.contains('from-agent')).toBe(false);
    expect(target.querySelector('article[data-comment="open"] [data-ask="open"]')).not.toBeNull();
    expect(target.querySelector('article[data-comment="open"][data-chat-collapsed]')).toBeNull();
  } finally {
    await unmount(app);
  }
});

it('marks an open agent Ask as working while the agent is handling it, and keeps unread mid-run Asks open', async () => {
  const target = document.createElement('div');
  const activeComments: Comment[] = [
    { id: 'c1', item_id: 'I1', author_id: 'alex', body_md: 'Raise the limit?', created_at: '2026-10-20T10:00:00Z', edited_at: null, assignee_id: 'my-agent' },
    { id: 'c2', item_id: 'I1', author_id: 'alex', body_md: 'Also check logs.', created_at: '2026-10-20T10:02:00Z', edited_at: null, assignee_id: 'my-agent' },
  ];
  const events = [
    { id: '01', item_id: 'I1', subject_id: 'c1', type: 'comment.assigned', actor_id: 'alex', source: 'ui', at: '2026-10-20T10:00:00Z', field: null, before: null, after: null },
    { id: '02', item_id: 'I1', subject_id: 'I1', type: 'item.work_started', actor_id: 'my-agent', source: 'api', at: '2026-10-20T10:00:05Z', field: null, before: null, after: {} },
    { id: '03', item_id: 'I1', subject_id: 'c2', type: 'comment.assigned', actor_id: 'alex', source: 'ui', at: '2026-10-20T10:02:00Z', field: null, before: null, after: null },
  ] as import('../../lib/types').SlateEvent[];
  const app = mount(ActivityPanel, {
    target,
    props: {
      item: {
        ...item(),
        agent: { state: 'working', by: 'my-agent', at: '2026-10-20T10:00:05Z', note: null, progress: null, url: null, finished: false },
        subtasks: [],
        comments: activeComments,
        events,
      },
      onattach: vi.fn(),
    },
  });

  try {
    const handledNow = target.querySelector<HTMLElement>('article[data-comment="c1"] .ask-pill')!;
    expect(handledNow.textContent).toContain('Sent to My Agent · Working on it');
    expect(handledNow.classList.contains('working')).toBe(true);

    const midRun = target.querySelector<HTMLElement>('article[data-comment="c2"] .ask-pill')!;
    expect(midRun.textContent).toContain('Sent to My Agent · Not handled yet');
    expect(midRun.classList.contains('working')).toBe(false);
  } finally {
    await unmount(app);
  }
});

describe('ActivityPanel live working bubble', () => {
  beforeEach(() => {
    vi.useFakeTimers();
    vi.setSystemTime(new Date('2026-10-20T12:00:00Z'));
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  it('keeps <time data-live-age> outside role=status so 1-second ticks do not mutate the live region', async () => {
    const target = document.createElement('div');
    const app = mount(ActivityPanel, {
      target,
      props: {
        item: {
          ...item(),
          agent: { state: 'working', by: 'my-agent', at: '2026-10-20T11:59:55Z', progress: 40, note: 'Running tests' },
          subtasks: [],
          comments: [],
          events: [],
        },
        onattach: vi.fn(),
      },
    });
    flushSync();

    try {
      const bubble = target.querySelector<HTMLElement>('[data-live-bubble]')!;
      const status = bubble.querySelector<HTMLElement>('[role="status"]')!;
      const age = bubble.querySelector<HTMLElement>('[data-live-age]')!;

      expect(bubble.getAttribute('role')).toBeNull();
      expect(status).not.toBeNull();
      expect(status.contains(age)).toBe(false);
      expect(status.textContent).toContain('My Agent');
      expect(status.textContent).toContain('40%');
      expect(status.textContent).toContain('Running tests');
      expect(age.textContent).toBe('updated 5 s ago');

      const beforeStatus = status.innerHTML;
      vi.advanceTimersByTime(3000);
      flushSync();

      expect(age.textContent).toBe('updated 8 s ago');
      expect(status.innerHTML).toBe(beforeStatus);
      expect(bubble.classList.contains('stale')).toBe(false);
    } finally {
      await unmount(app);
    }
  });

  it('dims working flags older than WORK_FRESH_MS and runs no 1-second interval', async () => {
    const setIntervalSpy = vi.spyOn(globalThis, 'setInterval');
    const staleAt = new Date(Date.now() - WORK_FRESH_MS - 60_000).toISOString();
    const target = document.createElement('div');
    const app = mount(ActivityPanel, {
      target,
      props: {
        item: {
          ...item(),
          agent: { state: 'working', by: 'my-agent', at: staleAt, progress: null, note: 'Old work' },
          subtasks: [],
          comments: [],
          events: [],
        },
        onattach: vi.fn(),
      },
    });
    flushSync();

    try {
      const bubble = target.querySelector<HTMLElement>('[data-live-bubble]')!;
      expect(bubble.classList.contains('stale')).toBe(true);
      expect(bubble.hasAttribute('data-live-stale')).toBe(true);
      expect(setIntervalSpy.mock.calls.filter(([, ms]) => ms === 1000)).toHaveLength(0);
    } finally {
      setIntervalSpy.mockRestore();
      await unmount(app);
    }
  });

  it('stops the 1-second interval once a fresh working flag crosses WORK_FRESH_MS', async () => {
    const clearIntervalSpy = vi.spyOn(globalThis, 'clearInterval');
    const almostStaleAt = new Date(Date.now() - WORK_FRESH_MS + 1500).toISOString();
    const target = document.createElement('div');
    const app = mount(ActivityPanel, {
      target,
      props: {
        item: {
          ...item(),
          agent: { state: 'working', by: 'my-agent', at: almostStaleAt, progress: null, note: 'Finishing' },
          subtasks: [],
          comments: [],
          events: [],
        },
        onattach: vi.fn(),
      },
    });
    flushSync();

    try {
      const bubble = target.querySelector<HTMLElement>('[data-live-bubble]')!;
      expect(bubble.classList.contains('stale')).toBe(false);

      vi.advanceTimersByTime(2000);
      flushSync();

      expect(bubble.classList.contains('stale')).toBe(true);
      expect(clearIntervalSpy).toHaveBeenCalled();
    } finally {
      clearIntervalSpy.mockRestore();
      await unmount(app);
    }
  });
});
