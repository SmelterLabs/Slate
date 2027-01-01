// @vitest-environment happy-dom
import { flushSync, mount, unmount } from 'svelte';
import { beforeEach, expect, it, vi } from 'vitest';
import { agents } from '../../lib/agents.svelte';
import { item } from '../../lib/fixtures';
import type { Account, AgentEntry, Comment, Me } from '../../lib/types';
import ActivityPanel from './ActivityPanel.svelte';

const state = vi.hoisted(() => {
  const accounts: Record<string, Account> = {
    'my-agent': { id: 'my-agent', handle: 'my-agent', display_name: 'My Agent', kind: 'agent', role: 'member' },
    'other-agent': { id: 'other-agent', handle: 'other-agent', display_name: 'Project Agent', kind: 'agent', role: 'guest' },
    alex: { id: 'alex', handle: 'alex', display_name: 'Alex', kind: 'person', role: 'owner' },
  };
  return {
    accounts,
    me: {
      account: accounts.alex,
      scopes: ['write'],
      token_id: 't1',
      prefs: {},
      access: { all: true, level: 'edit', manage: true, general: true, sections: {}, lists: {} },
    } as Me | null,
    stopRun: vi.fn(async () => true),
  };
});

vi.mock('../../lib/store.svelte', () => ({
  board: {
    get me() {
      return state.me;
    },
    accounts: state.accounts,
    accountName: (id: string) => state.accounts[id]?.display_name,
    now: new Date('2026-10-20T12:00:00Z'),
    pickable: Object.values(state.accounts),
    projectAgents: () => [],
    onSignOut: vi.fn(),
    stopRun: state.stopRun,
  },
}));
vi.mock('../../lib/task.svelte', () => ({
  task: { me: 'alex', filter: 'all', loadActivity: vi.fn(), answering: {}, clearAgentFlag: vi.fn(async () => true) },
}));

beforeEach(() => {
  state.me = {
    account: state.accounts.alex,
    scopes: ['write'],
    token_id: 't1',
    prefs: {},
    access: { all: true, level: 'edit', manage: true, general: true, sections: {}, lists: {} },
  };
  state.stopRun.mockClear();
});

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

function activeRunItem(agentId: string, listId = 'L1') {
  const activeComments: Comment[] = [
    { id: 'c1', item_id: 'I1', author_id: 'alex', body_md: 'Run checks', created_at: '2026-10-20T10:00:00Z', edited_at: null, assignee_id: agentId },
  ];
  const events = [
    { id: '01', item_id: 'I1', subject_id: 'c1', type: 'comment.assigned', actor_id: 'alex', source: 'ui', at: '2026-10-20T10:00:00Z', field: null, before: null, after: null },
    { id: '02', item_id: 'I1', subject_id: 'I1', type: 'item.work_started', actor_id: agentId, source: 'api', at: '2026-10-20T10:00:05Z', field: null, before: null, after: {} },
  ] as import('../../lib/types').SlateEvent[];
  return {
    ...item({ list_id: listId }),
    agent: { state: 'working' as const, by: agentId, at: '2026-10-20T10:00:05Z', note: null, progress: null, url: null, finished: false },
    subtasks: [],
    comments: activeComments,
    events,
  };
}

it('shows Stop for an authorized workspace member and hides it for read-only, view/comment shares, or guests on workspace agents', async () => {
  async function hasStop(agentId: string): Promise<boolean> {
    const target = document.createElement('div');
    const app = mount(ActivityPanel, {
      target,
      props: { item: activeRunItem(agentId, 'L1'), onattach: vi.fn() },
    });
    try {
      return target.querySelector('[data-stop-run]') !== null;
    } finally {
      await unmount(app);
    }
  }

  // Owner with write scope and edit access sees Stop.
  expect(await hasStop('my-agent')).toBe(true);

  // Null me fails closed.
  state.me = null;
  expect(await hasStop('my-agent')).toBe(false);

  // Read-only token hides Stop.
  state.me = {
    account: state.accounts.alex,
    scopes: ['read'],
    token_id: 't1',
    prefs: {},
    access: { all: true, level: 'edit', manage: true, general: true, sections: {}, lists: {} },
  };
  expect(await hasStop('my-agent')).toBe(false);

  // Comment-only list share hides Stop.
  state.me = {
    account: { id: 'member1', handle: 'member1', display_name: 'Member', kind: 'person', role: 'member' },
    scopes: ['write'],
    token_id: 't1',
    prefs: {},
    access: { all: false, level: 'edit', manage: false, general: true, sections: {}, lists: { L1: 'comment' } },
  };
  expect(await hasStop('my-agent')).toBe(false);

  // Guest on a workspace agent run hides Stop even with edit access on the list.
  state.me = {
    account: { id: 'guest1', handle: 'guest1', display_name: 'Guest', kind: 'person', role: 'guest' },
    scopes: ['write'],
    token_id: 't1',
    prefs: {},
    access: { all: false, level: 'edit', manage: false, general: false, sections: {}, lists: { L1: 'edit' } },
  };
  expect(await hasStop('my-agent')).toBe(false);

  // Guest with write token and edit access still sees Stop for a project guest agent.
  expect(await hasStop('other-agent')).toBe(true);
});

it('shows honest Sent, Working, Stop requested and Connection lost states without premature typing copy', async () => {
  // 1. Unpicked Ask: Sent, no fake typing dots or "is typing" copy.
  const sentTarget = document.createElement('div');
  const sentApp = mount(ActivityPanel, {
    target: sentTarget,
    props: {
      item: {
        ...item(),
        agent: null,
        subtasks: [],
        comments: [
          {
            id: 'c1',
            item_id: 'I1',
            author_id: 'alex',
            body_md: 'Can you check?',
            created_at: new Date().toISOString(),
            edited_at: null,
            assignee_id: 'my-agent',
          },
        ],
        events: [],
      },
      onattach: vi.fn(),
    },
  });
  try {
    const sent = sentTarget.querySelector('[data-agent-pending="sent"]')!;
    expect(sent).not.toBeNull();
    expect(sent.textContent).toContain('Sent');
    expect(sent.textContent).not.toContain('is typing');
    expect(sent.querySelector('.dots')).toBeNull();
  } finally {
    await unmount(sentApp);
  }

  // 2. Active run after Stop pressed: Stop requested.
  const stoppingTarget = document.createElement('div');
  const baseRun = activeRunItem('my-agent');
  const stoppingApp = mount(ActivityPanel, {
    target: stoppingTarget,
    props: {
      item: {
        ...baseRun,
        events: [
          ...baseRun.events,
          {
            id: '04',
            item_id: 'I1',
            subject_id: 'I1',
            type: 'item.stop_requested',
            actor_id: 'alex',
            source: 'ui',
            at: '2026-10-20T10:00:10Z',
            field: null,
            before: null,
            after: { for: ['my-agent'] },
            session_ref: null,
          },
        ],
      },
      onattach: vi.fn(),
    },
  });
  try {
    const stopRow = stoppingTarget.querySelector('[data-agent-pending="working"]')!;
    expect(stopRow).not.toBeNull();
    expect(stopRow.textContent).toContain('Stop requested');
  } finally {
    await unmount(stoppingApp);
  }

  // 3. Quarantined run: Connection lost + Confirm stopped.
  const lostTarget = document.createElement('div');
  const lostApp = mount(ActivityPanel, {
    target: lostTarget,
    props: {
      item: {
        ...item({ id: 'I9', list_id: 'L1' }),
        agent: {
          state: 'blocked',
          by: 'my-agent',
          at: '2026-10-20T11:50:00Z',
          note: 'Connection lost — outcome unknown. Confirm stopped before running again.',
          reconciliation_required: true,
        },
        subtasks: [],
        comments: [],
        events: [],
      },
      onattach: vi.fn(),
    },
  });
  try {
    const lostRow = lostTarget.querySelector('[data-agent-pending="lost"]')!;
    expect(lostRow).not.toBeNull();
    expect(lostRow.textContent).toContain('Connection lost');
    expect(lostTarget.querySelector('[data-confirm-stopped]')?.textContent).toContain('Confirm stopped');
  } finally {
    await unmount(lostApp);
  }
});

it('an Ask waiting on a full agent says it is in line, and warns again once the agent has room', async () => {
  const at = new Date(Date.now() - 4 * 60_000).toISOString();
  const target = document.createElement('div');
  const entry = (running: number) => ({ account: state.accounts['my-agent'], live_streams: 1, slots: 4, running }) as AgentEntry;
  agents.roster = [entry(4)];
  const app = mount(ActivityPanel, {
    target,
    props: {
      item: {
        ...item(),
        subtasks: [],
        comments: [{ id: 'c1', item_id: 'I1', author_id: 'alex', body_md: 'Send the link.', created_at: at, edited_at: null, assignee_id: 'my-agent' }],
        events: [],
      },
      onattach: vi.fn(),
    },
  });
  const line = () => target.querySelector('[data-agent-pending]')!;
  try {
    flushSync();
    expect(line().getAttribute('data-agent-pending')).toBe('full');
    expect(line().textContent!.replace(/\s+/g, ' ').trim()).toBe(
      'My Agent is at its limit of 4 tasks at once. This is waiting its turn (asked 4 min ago).',
    );
    agents.roster = [entry(3)];
    flushSync();
    expect(line().getAttribute('data-agent-pending')).toBe('unpicked');
  } finally {
    agents.roster = [];
    await unmount(app);
  }
});
