// @vitest-environment happy-dom
import { flushSync, mount, unmount } from 'svelte';
import { expect, it, vi } from 'vitest';
import { item } from '../../lib/fixtures';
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

it('keeps InlineApprovalCard, Stop, and collapsible live log pinned while viewing History, and keeps Reply/Resolve visible', async () => {
  const { task } = await import('../../lib/task.svelte');
  const { liveActivity } = await import('../../lib/liveactivity.svelte');
  task.filter = 'events';
  liveActivity.lines.I1 = [{ at: '2026-10-20T10:00:06.000Z', text: 'terminal: uv run pytest' }];
  const target = document.createElement('div');
  const events = [
    { id: '02', item_id: 'I1', subject_id: 'I1', type: 'item.work_started', actor_id: 'my-agent', source: 'api', at: '2026-10-20T10:00:05Z', field: null, before: null, after: {} },
  ] as import('../../lib/types').SlateEvent[];
  const app = mount(ActivityPanel, {
    target,
    props: {
      item: {
        ...item(),
        agent: {
          state: 'working',
          by: 'my-agent',
          at: '2026-10-20T10:00:05Z',
          note: null,
          progress: null,
          url: null,
          finished: false,
          approval: {
            request_id: 'req-hist',
            tool: 'terminal',
            command: 'uv run scripts/verify.py',
            description: 'Verify config',
            choices: ['once', 'session', 'deny'],
            at: '2026-10-20T10:00:07Z',
            decided: null,
          },
        },
        subtasks: [],
        comments: [
          { id: 'c-ask', item_id: 'I1', author_id: 'my-agent', body_md: 'Please check', created_at: '2026-10-20T10:00:01Z', edited_at: null, assignee_id: 'alex' },
        ],
        events,
      },
      onattach: vi.fn(),
    },
  });

  try {
    expect(target.querySelector('[data-run-strip]')).not.toBeNull();
    expect(target.querySelector('[data-inline-approval="req-hist"]')).not.toBeNull();
    expect(target.querySelector('[data-stop-run]')).not.toBeNull();
    // Live log starts collapsed when waiting for approval and expands on click.
    expect(target.querySelector('[data-live-activity]')).toBeNull();
    const toggle = target.querySelector<HTMLButtonElement>('[data-toggle-live-log]')!;
    expect(toggle.textContent?.trim()).toBe('Show live log');
    flushSync(() => toggle.click());
    expect(target.querySelector('[data-live-activity]')).not.toBeNull();
    expect(toggle.textContent?.trim()).toBe('Hide live log');

    // Switch back to All and verify Reply & Resolve buttons carry .act-visible.
    task.filter = 'all';
    await unmount(app);
    const target2 = document.createElement('div');
    const app2 = mount(ActivityPanel, {
      target: target2,
      props: {
        item: {
          ...item(),
          subtasks: [],
          comments: [
            { id: 'c-ask', item_id: 'I1', author_id: 'my-agent', body_md: 'Please check', created_at: '2026-10-20T10:00:01Z', edited_at: null, assignee_id: 'alex' },
          ],
          events: [],
        },
        onattach: vi.fn(),
      },
    });
    const visibleActs = [...target2.querySelectorAll('article[data-comment="c-ask"] .act.act-visible')].map((el) => el.textContent?.trim());
    expect(visibleActs).toEqual(['Reply', 'Resolve']);
    await unmount(app2);
  } finally {
    task.filter = 'all';
    liveActivity.clear('I1');
  }
});
