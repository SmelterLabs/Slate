// @vitest-environment happy-dom
import { flushSync, mount, unmount } from 'svelte';
import { SvelteMap } from 'svelte/reactivity';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { Attention } from '../../lib/attention';
import type { Item } from '../../lib/types';

const { answer, answeringMap, askItem, boardState } = vi.hoisted(() => {
  const answeringMap = { current: null as SvelteMap<string, string> | null };
  const askItem: Item = {
    id: 'I1',
    list_id: 'L1',
    parent_id: null,
    kind: 'task' as const,
    title: 'Fix gutter',
    body_md: '',
    status: null,
    priority: null,
    start_at: null,
    due_at: null,
    completed_at: null,
    waiting_on_account_id: 'me',
    acceptance_md: null,
    recurrence_id: null,
    occurrence_at: null,
    external_ref: null,
    position: 1,
    created_by: 'sc',
    created_at: '2026-10-20T00:00:00Z',
    updated_at: '2026-10-20T00:00:00Z',
    archived_at: null,
    assignees: [],
    tags: [],
    subtask_count: 0,
    comment_count: 0,
    agent: { state: 'blocked' as const, by: 'sc', at: '2026-10-29T10:00:00Z', note: 'Long explanation' },
    ask: { comment_id: 'C1', question: 'Start the import now?', options: ['Yes', 'No'],
      questions: [{ question: 'Start the import now?', options: ['Yes', 'No'] }], by_id: 'sc', at: '2026-10-29T10:00:00Z' },
  };
  return {
    answer: vi.fn(async (_id: string, _option: string) => true),
    answeringMap,
    askItem,
    boardState: {
      needsMe: [{ item: askItem, need: 'waiting' }] as Attention[],
      me: { account: { id: 'me', display_name: 'Alex' } },
      now: new Date('2026-10-29T12:00:00Z'),
      lists: { L1: { name: 'Home' } },
      accountName: (id: string) => (id === 'sc' ? 'My Agent' : undefined),
      open: vi.fn(),
      showOnBoard: vi.fn(),
      canRun: (): boolean => true,
      runLabel: () => 'Run now',
      runAction: vi.fn(),
    },
  };
});

vi.mock('../../lib/store.svelte', () => ({ board: boardState }));
vi.mock('../../lib/task.svelte', () => ({
  task: {
    clearAgentFlag: vi.fn(),
    focusAnswer: vi.fn(),
    answer,
    get answering(): Record<string, string> {
      return answeringMap.current ? Object.fromEntries(answeringMap.current.entries()) : {};
    },
  },
}));

import { task as mockedTask } from '../../lib/task.svelte';
import NeedsPanel from './NeedsPanel.svelte';

beforeEach(() => {
  answeringMap.current = new SvelteMap();
  answer.mockReset();
  answer.mockResolvedValue(true);
});

describe('NeedsPanel ask row', () => {
  it('shows the question as headline, agent and title second, and tap answers call the answer endpoint', async () => {
    boardState.needsMe = [{ item: askItem, need: 'waiting' }];
    const target = document.createElement('div');
    const app = mount(NeedsPanel, { target });
    const row = target.querySelector('[data-item="I1"]');
    expect(row?.querySelector('[data-ask-question]')?.textContent).toContain('Start the import now?');
    expect(row?.querySelector('.nd-meta')?.textContent).toContain('My Agent');
    expect(row?.querySelector('.nd-meta')?.textContent).toContain('Fix gutter');
    const buttons = [...target.querySelectorAll<HTMLButtonElement>('[data-answer-option]')];
    expect(buttons.map((b) => b.textContent.trim())).toEqual(['Yes', 'No']);
    expect(buttons.every((b) => b.tagName === 'BUTTON')).toBe(true);
    buttons[0].click();
    expect(answer).toHaveBeenCalledWith('C1', 'Yes');
    await unmount(app);
  });

  it('renders duplicate option labels without throwing and puts options on their own wrapping row', async () => {
    const longOpt = 'Option with forty characters in the text';
    const options = [longOpt, longOpt, 'Third long option with forty characters!', 'Fourth long option with forty characters'];
    const ask = askItem.ask!;
    boardState.needsMe = [
      {
        item: {
          ...askItem,
          ask: { ...ask, options, questions: [{ question: ask.question, options }] },
        },
        need: 'waiting',
      },
    ];
    const target = document.createElement('div');
    const app = mount(NeedsPanel, { target });
    const row = target.querySelector('[data-item="I1"]');
    expect(row?.classList.contains('has-opts')).toBe(true);
    const buttons = [...target.querySelectorAll<HTMLButtonElement>('[data-answer-option]')];
    expect(buttons).toHaveLength(4);
    expect(buttons[0].textContent.trim()).toBe(longOpt);
    expect(buttons[1].textContent.trim()).toBe(longOpt);
    await unmount(app);
  });

  it('keeps someone else’s structured ask out of the viewer’s separate Ask row', async () => {
    boardState.needsMe = [{
      item: {
        ...askItem,
        waiting_on_account_id: 'other',
        open_asks: ['other', 'me'],
        agent: { ...askItem.agent!, note: askItem.ask!.question },
      },
      need: 'asked',
    }];
    const target = document.createElement('div');
    const app = mount(NeedsPanel, { target });
    try {
      const row = target.querySelector('[data-item="I1"]')!;
      expect(row.querySelector('[data-ask-question]')).toBeNull();
      expect(row.querySelector('[data-answer-option]')).toBeNull();
      expect(row.querySelector('.nd-title')?.textContent).toBe(askItem.title);
      expect(row.textContent).not.toContain(askItem.ask!.question);
      expect(row.querySelector('.nd-act')?.textContent?.trim()).toBe('Reply →');
    } finally {
      await unmount(app);
    }
  });

  it('shows a stalled row with a Run now action', async () => {
    boardState.needsMe = [
      {
        item: { ...askItem, id: 'I2', ask: null, agent: null, waiting_on_account_id: null, stalled: true },
        need: 'stalled',
      },
    ];
    const target = document.createElement('div');
    const app = mount(NeedsPanel, { target });
    const row = target.querySelector('[data-item="I2"]');
    expect(row?.getAttribute('data-need')).toBe('stalled');
    const runBtn = row?.querySelector<HTMLButtonElement>('[data-stalled-run]');
    expect(runBtn?.textContent?.trim()).toBe('Run now');
    runBtn?.click();
    expect(boardState.runAction).toHaveBeenCalled();
    await unmount(app);
  });
});

describe('NeedsPanel Show on board', () => {
  it('is a named button on a task row that points at the card and does not open it', async () => {
    boardState.needsMe = [{ item: askItem, need: 'waiting' }];
    boardState.open.mockClear();
    const target = document.createElement('div');
    const app = mount(NeedsPanel, { target });
    const show = target.querySelector<HTMLButtonElement>('button[data-show-on-board]')!;
    expect(show.getAttribute('aria-label')).toBe('Show on board: Fix gutter');
    show.click();
    expect(boardState.showOnBoard).toHaveBeenCalledWith('I1');
    expect(boardState.open).not.toHaveBeenCalled();
    await unmount(app);
  });
});

describe('NeedsPanel project row', () => {
  const section = { id: 'S1', name: 'Launch', slug: 'launch', position: 0, audience: 'work' as const,
    created_at: '2026-10-20T00:00:00Z', archived_at: null, project: true, next_step: null };

  it('names the project, says what clears it, and can stop tracking it as a project', async () => {
    const state = boardState as typeof boardState & { projectNeeds?: unknown; updateSection?: unknown };
    const updateSection = vi.fn();
    boardState.needsMe = [];
    state.projectNeeds = [{ section }];
    state.updateSection = updateSection;
    const target = document.createElement('div');
    const app = mount(NeedsPanel, { target, props: { layout: 'groups' } });
    const row = target.querySelector('[data-project-need="S1"]');
    expect(row?.querySelector('.nd-title')?.textContent).toBe('Launch');
    expect(row?.querySelector('.nd-meta')?.textContent).toContain('owner and a due date');
    expect(target.querySelector('.nd-group h3')?.textContent).toContain('Project with no next step');
    expect(row?.querySelector('[data-show-on-board]')).toBeNull(); // a project is not on a board
    // the group heading already says the reason and the count
    expect(target.querySelector('.nd-legend')).toBeNull();
    row?.querySelector<HTMLButtonElement>('[data-not-project]')?.click();
    expect(updateSection).toHaveBeenCalledWith('S1', { project: false });
    await unmount(app);
    delete state.projectNeeds;
  });
});

describe('NeedsPanel questions and reviews', () => {
  it('shows an ask with several questions by its headline, with Answer → instead of options', async () => {
    const several = {
      ...askItem.ask!,
      question: '2 questions: Start the import now?',
      options: [],
      questions: [
        { question: 'Start the import now?', options: ['Yes', 'No'] },
        { question: 'Which file first?', options: [] },
      ],
    };
    boardState.needsMe = [{ item: { ...askItem, ask: several }, need: 'waiting' }];
    const target = document.createElement('div');
    const app = mount(NeedsPanel, { target });
    const row = target.querySelector('[data-item="I1"]')!;
    expect(row.querySelector('[data-ask-question]')?.textContent).toBe('2 questions: Start the import now?');
    expect(row.querySelectorAll('[data-answer-option]')).toHaveLength(0);
    expect(row.classList.contains('has-opts')).toBe(false);
    expect(row.querySelector('.nd-act')?.textContent?.trim()).toBe('Answer →');
    row.querySelector<HTMLButtonElement>('.nd-main')!.click();
    expect(boardState.open).toHaveBeenCalledWith('I1');
    await unmount(app);
  });

  it('renders Reply, Answer, Open and Unblock as real buttons that open the card and focus answers when appropriate', async () => {
    boardState.open.mockClear();
    vi.mocked(mockedTask.focusAnswer).mockClear();
    const canRunOrig = boardState.canRun;
    boardState.canRun = () => false;
    boardState.needsMe = [
      {
        item: { ...askItem, id: 'I_ASKED', waiting_on_account_id: null, ask: null, open_asks: ['me'] },
        need: 'asked',
      },
      {
        item: {
          ...askItem,
          id: 'I_WAIT',
          ask: { ...askItem.ask!, comment_id: 'C_WAIT', options: [], questions: [{ question: 'Which date?', options: [] }] },
        },
        need: 'waiting',
      },
      {
        item: { ...askItem, id: 'I_STALLED', ask: null, agent: null, waiting_on_account_id: null, stalled: true },
        need: 'stalled',
      },
      {
        item: { ...askItem, id: 'I_BLOCKED', ask: null, waiting_on_account_id: null },
        need: 'blocked',
      },
    ];
    const target = document.createElement('div');
    const app = mount(NeedsPanel, { target });
    try {
      const cases = [
        { id: 'I_ASKED', label: 'Reply →', focus: ['I_ASKED', null] },
        { id: 'I_WAIT', label: 'Answer →', focus: ['I_WAIT', 'C_WAIT'] },
        { id: 'I_STALLED', label: 'Open →', focus: null },
        { id: 'I_BLOCKED', label: 'Unblock →', focus: null },
      ] as const;
      for (const c of cases) {
        boardState.open.mockClear();
        vi.mocked(mockedTask.focusAnswer).mockClear();
        const act = target.querySelector(`[data-item="${c.id}"] .nd-act`);
        expect(act?.tagName).toBe('BUTTON');
        expect(act?.textContent?.trim()).toBe(c.label);
        (act as HTMLButtonElement).click();
        expect(boardState.open).toHaveBeenCalledWith(c.id);
        if (c.focus) {
          expect(mockedTask.focusAnswer).toHaveBeenCalledWith(c.focus[0], c.focus[1]);
        } else {
          expect(mockedTask.focusAnswer).not.toHaveBeenCalled();
        }
      }
    } finally {
      boardState.canRun = canRunOrig;
      await unmount(app);
    }
  });

  it('gives a review row what to check, not the first line of the reply', async () => {
    const review: Item = {
      ...askItem,
      id: 'I3',
      ask: null,
      waiting_on_account_id: null,
      agent: { state: 'review', by: 'sc', at: '2026-10-29T10:00:00Z', note: 'Here is the weekly report.' },
      standing: { line: 'Check the totals in the March column', by_id: 'sc', at: '2026-10-29T10:00:00Z', move_id: 'me' },
    };
    boardState.needsMe = [{ item: review, need: 'review' }];
    const target = document.createElement('div');
    const app = mount(NeedsPanel, { target });
    const meta = target.querySelector('[data-item="I3"] .nd-meta')!;
    expect(meta.textContent).toContain('Check the totals in the March column');
    expect(meta.textContent).not.toContain('weekly report');
    await unmount(app);
  });

  it('disables all option buttons for a question while an answer is in flight', async () => {
    boardState.needsMe = [{ item: askItem, need: 'waiting' }];
    answer.mockImplementation(async (id: string, option: string) => {
      answeringMap.current!.set(id, option);
      return true;
    });
    const target = document.createElement('div');
    const app = mount(NeedsPanel, { target });
    try {
      const buttons = [...target.querySelectorAll<HTMLButtonElement>('[data-answer-option]')];
      expect(buttons.map((b) => b.disabled)).toEqual([false, false]);

      flushSync(() => buttons[0].click());
      expect(answer).toHaveBeenCalledTimes(1);
      expect(answer).toHaveBeenCalledWith('C1', 'Yes');
      expect(buttons.map((b) => b.disabled)).toEqual([true, true]);

      // Rapid second click on sibling button while disabled does not fire a second request.
      flushSync(() => buttons[1].click());
      expect(answer).toHaveBeenCalledTimes(1);

      // Re-enables once in-flight state clears (e.g. after error).
      flushSync(() => answeringMap.current!.delete('C1'));
      expect(buttons.map((b) => b.disabled)).toEqual([false, false]);
    } finally {
      await unmount(app);
    }
  });
});

describe('NeedsPanel approve with board store', () => {
  it('optimistically closes, rolls back on failure and keeps what the agent reported meanwhile', async () => {
    vi.doUnmock('../../lib/store.svelte');
    vi.doUnmock('../../lib/task.svelte');
    const { ev, item } = await import('../../lib/fixtures');
    const { FakeEventSource, deferred, freshBoard, routes, settle, startLive, tearDown } = await import('../../lib/board/testkit');

    const board = await freshBoard();
    const svelte = await import('svelte');
    const reviewItem = item({
      id: 'I1',
      title: 'Weekly report',
      agent: { state: 'review', by: 'A_agent', at: '2026-10-29T10:00:00Z', note: 'Ready to check' },
    });
    routes.set('/items', () => [reviewItem]);
    await startLive(board);
    await settle();

    const { default: LiveNeedsPanel } = await import('./NeedsPanel.svelte');
    const target = document.createElement('div');
    const app = svelte.mount(LiveNeedsPanel, { target });
    svelte.flushSync();

    try {
      // 1. Failure rollback: optimistic hide, then restore with toast and matching legend counts.
      expect(target.querySelector('[data-item="I1"]')).not.toBeNull();
      expect(target.querySelector('.nd-n')?.textContent?.trim()).toBe('1');
      expect(target.querySelector('.nd-legend')?.textContent).toContain('1 Ready for review');
      expect(board.needsTotal).toBe(1);

      const failAnswer = deferred<unknown>();
      routes.set('PATCH /items/I1', () => failAnswer.promise);
      target.querySelector<HTMLButtonElement>('[data-approve]')!.click();
      svelte.flushSync();

      // Immediately hidden and all store counts decremented in the same reactive cycle.
      expect(target.querySelector('[data-item="I1"]')).toBeNull();
      expect(target.querySelector('.needs')).toBeNull();
      expect(board.needsMe).toHaveLength(0);
      expect(board.needsTotal).toBe(0);

      failAnswer.resolve({ status: 500, body: { detail: 'Could not close it' } });
      await settle();
      svelte.flushSync();

      expect(board.toast).toBe('Could not close it');
      expect(target.querySelector('[data-item="I1"]')).not.toBeNull();
      expect(target.querySelector('.nd-n')?.textContent?.trim()).toBe('1');
      expect(target.querySelector('.nd-legend')?.textContent).toContain('1 Ready for review');
      expect(board.needsTotal).toBe(1);

      // 2. Concurrent SSE update protection: a failed close does not overwrite a newer blocked state.
      const raceAnswer = deferred<unknown>();
      routes.set('PATCH /items/I1', () => raceAnswer.promise);
      target.querySelector<HTMLButtonElement>('[data-approve]')!.click();
      svelte.flushSync();
      expect(target.querySelector('[data-item="I1"]')).toBeNull();

      FakeEventSource.last.emit(
        ev({
          type: 'item.reported',
          item_id: 'I1',
          actor_id: 'A_agent',
          at: '2026-10-29T10:05:00Z',
          after: { state: 'blocked', note: 'Needs API key' },
        }),
      );
      await vi.advanceTimersByTimeAsync(1);
      svelte.flushSync();

      raceAnswer.resolve({ status: 500, body: { detail: 'Stale failure' } });
      await settle();
      svelte.flushSync();
      expect(target.querySelector('[data-item="I1"]')?.getAttribute('data-need')).toBe('blocked');
      expect(target.querySelector('.nd-legend')?.textContent).toContain('1 Agent blocked');

      // 3. A close that works takes the row away for good.
      FakeEventSource.last.emit(
        ev({
          type: 'item.reported',
          item_id: 'I1',
          actor_id: 'A_agent',
          at: '2026-10-29T10:06:00Z',
          after: { state: 'review', note: 'Ready again' },
        }),
      );
      await vi.advanceTimersByTimeAsync(1);
      svelte.flushSync();
      expect(target.querySelector('[data-item="I1"]')?.getAttribute('data-need')).toBe('review');

      routes.set('PATCH /items/I1', () => ({ ...reviewItem, status: board.lists.L1.statuses.find((s) => s.kind === 'done'), agent: null }));
      target.querySelector<HTMLButtonElement>('[data-approve]')!.click();
      svelte.flushSync();
      expect(target.querySelector('[data-item="I1"]')).toBeNull();
      expect(board.needsTotal).toBe(0);
      await settle();
      svelte.flushSync();
      expect(target.querySelector('[data-item="I1"]')).toBeNull();
    } finally {
      await svelte.unmount(app);
      tearDown(board);
    }
  });
});
