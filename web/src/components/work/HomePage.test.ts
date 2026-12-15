// @vitest-environment happy-dom
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { freshBoard, ME, routes, settle, startLive, tearDown, type Board } from '../../lib/board/testkit';
import { LIST, item } from '../../lib/fixtures';

let board: Board;
let target: HTMLDivElement;
let svelte: typeof import('svelte');
let app: ReturnType<typeof import('svelte').mount>;

describe('HomePage', () => {
  beforeEach(async () => {
    board = await freshBoard();
    svelte = await import('svelte');
    const doneStatus = LIST.statuses.find((s) => s.kind === 'done')!;
    const needsItem = item({
      id: 'I_NEED',
      list_id: LIST.id,
      title: 'Answer question',
      waiting_on_account_id: ME.account.id,
    });
    const staleItem = item({
      id: 'I_OLD',
      list_id: LIST.id,
      title: 'Old overdue task',
      due_at: '2026-10-01T22:00:00Z',
      due_date_only: true,
      assignees: [ME.account],
    });
    const todayItem = item({
      id: 'I_TODAY',
      list_id: LIST.id,
      title: 'Today task',
      due_at: '2026-10-23T22:00:00Z',
      due_date_only: true,
      assignees: [ME.account],
    });
    const doneItem = item({
      id: 'I_DONE',
      list_id: LIST.id,
      title: 'Finished task',
      status: doneStatus,
      completed_at: '2026-10-22T12:00:00Z',
      assignees: [ME.account],
    });
    routes.set('/lists', () => [LIST]);
    routes.set('/items', () => [needsItem, staleItem, todayItem, doneItem]);
    routes.set('/today/sweep', () => [staleItem]);
    await startLive(board);
    // 2026-10-23 is a Friday (default sweep_weekday = 4).
    board.now = new Date('2026-10-23T15:00:00Z');
    target = document.createElement('div');
    document.body.appendChild(target);
    const { default: HomePage } = await import('./HomePage.svelte');
    app = svelte.mount(HomePage, { target });
    svelte.flushSync();
    await settle();
    svelte.flushSync();
  });

  afterEach(async () => {
    vi.restoreAllMocks();
    await svelte.unmount(app);
    target.remove();
    tearDown(board);
  });

  it('renders four interactive jump buttons, omits the sidebar Inbox card, and keeps NeedsPanel above DecidePanel on sweep days', async () => {
    const tiles = [...target.querySelectorAll<HTMLButtonElement>('button.work-tile')];
    expect(tiles).toHaveLength(4);
    expect(tiles.map((t) => t.dataset.jump)).toEqual(['needs', 'overdue', 'today', 'done']);
    expect(target.querySelectorAll('a.work-tile, div.work-tile')).toHaveLength(0);

    // No sidebar Inbox preview card.
    const side = target.querySelector('.work-side')!;
    expect(side.querySelector('a[href="#/inbox"]')).toBeNull();

    // NeedsPanel stays permanently above DecidePanel even on sweep day, and DecidePanel shows Sweep day tag.
    const needs = target.querySelector('section.needs')!;
    const decide = target.querySelector('section.decide')!;
    expect(needs).not.toBeNull();
    expect(decide).not.toBeNull();
    expect(needs.compareDocumentPosition(decide) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(decide.querySelector('[data-sweep-day]')?.textContent).toBe('Sweep day');

    // Collapsing the Overdue bucket then clicking the Overdue jump button expands it and scrolls smoothly.
    const overdueHead = target.querySelector<HTMLButtonElement>('[data-bucket="overdue"] .work-group-head')!;
    overdueHead.click();
    svelte.flushSync();
    expect(overdueHead.getAttribute('aria-expanded')).toBe('false');

    const overdueGroup = target.querySelector<HTMLElement>('[data-bucket="overdue"]')!;
    const scrollSpy = vi.fn();
    overdueGroup.scrollIntoView = scrollSpy;

    target.querySelector<HTMLButtonElement>('button.work-tile[data-jump="overdue"]')!.click();
    await settle();
    svelte.flushSync();

    expect(overdueHead.getAttribute('aria-expanded')).toBe('true');
    expect(scrollSpy).toHaveBeenCalledWith({ behavior: 'smooth', block: 'start' });
  });
});
