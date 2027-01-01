// @vitest-environment happy-dom
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { FakeEventSource, ME, freshBoard, routes, settle, startLive, tearDown, type Board } from '../lib/board/testkit';
import { LIST, ev, item } from '../lib/fixtures';
import type { AgentEntry, Section } from '../lib/types';
import type { InboxEntry } from '../lib/inbox.svelte';
import type { PlanOut } from '../lib/plan';

const section: Section = {
  id: 'S1', name: 'Work', slug: 'work', audience: 'work', position: 0,
  archived_at: null, created_at: '2026-10-20T00:00:00Z',
};
const agent = { id: 'A_agent', handle: 'my-agent', display_name: 'My Agent', kind: 'agent' } as const;
const reading = { ...LIST, name: 'Reading' };
const card = item({
  title: 'File the old article',
  due_at: '2026-10-01T00:00:00Z',
  assignees: [ME.account, agent],
});
const referenceEvent = ev({
  type: 'list.updated', subject_id: reading.id, item_id: null, actor_id: ME.account.id,
  field: 'reference', before: false, after: true,
});

let board: Board;
let target: HTMLDivElement;
const mounted: (() => Promise<void>)[] = [];

beforeEach(async () => {
  board = await freshBoard();
  vi.setSystemTime(new Date('2026-10-29T12:00:00Z'));
  routes.set('/sections', () => [section]);
  routes.set('/lists', () => [reading, { ...LIST, id: 'L2', name: 'Work list' }]);
  routes.set('/items', () => [card, item({ id: 'I2', list_id: 'L2', title: 'A task' })]);
  await startLive(board);
  await settle();
  target = document.createElement('div');
  document.body.appendChild(target);
});

afterEach(async () => {
  for (const destroy of mounted.splice(0)) await destroy();
  target.remove();
  tearDown(board);
});

it('a live reference change updates the sidebar, project attention, Inbox and Agents page', async () => {
  const [{ default: Nav }, { default: ProjectHome }, { default: AgentsPage }, { inbox }, { flushSync, mount, unmount }] = await Promise.all([
    import('./Nav.svelte'), import('./ProjectHome.svelte'), import('./AgentsPage.svelte'),
    import('../lib/inbox.svelte'), import('svelte'),
  ]);
  let reference = false;
  routes.set('/lists', () => [{ ...reading, reference }, { ...LIST, id: 'L2', name: 'Work list' }]);
  routes.set('/sections/S1/project', () => ({ section, participants: [] }));
  routes.set('/sections/S1/documents', () => ({
    drawers: [], pages: [], needs_you: [], counts: { docs: 0, files: 0, open_threads: 0 },
  }));
  routes.set('/stats', () => ({ routes: [], live_streams: 0 }));
  routes.set('/events', () => ({ events: [] }));
  const due: InboxEntry = {
    event: ev({ type: 'item.overdue', item_id: card.id }), reason: 'due', read: false,
    item_title: card.title, list_id: reading.id,
  };
  routes.set('/inbox', () => reference ? [] : [due]);
  const presence = {
    online: false, last_seen_at: null, last_seen_via: null, live_streams: 0,
    working: [], events_24h: 0, last_event_at: null, throttled: 0,
  };
  routes.set('/agents', (): AgentEntry[] => [
    { ...presence, account: ME.account, open_assigned: 0 },
    { ...presence, account: agent, open_assigned: reference ? 0 : 1 },
  ]);
  routes.set('/agents/plan', (): PlanOut => ({
    horizon_hours: 24,
    agents: [{ ...agent, leases: [], next: reference ? [] : [
      { item_id: card.id, title: card.title, list: reading.name, due_at: card.due_at, reason: 'due', at: null },
    ] }],
  }));
  inbox.start();
  mounted.push(async () => inbox.stop());
  const nav = mount(Nav, { target });
  const project = mount(ProjectHome, { target, props: { id: section.id } });
  const agents = mount(AgentsPage, { target });
  mounted.push(() => unmount(agents), () => unmount(project), () => unmount(nav));
  flushSync();
  await settle();
  flushSync();

  const readingRow = target.querySelector('[data-list="Reading"]')!;
  const workRow = target.querySelector('[data-list="Work list"]')!;
  const everything = target.querySelector('[href="#/everything"]')!;
  const attention = target.querySelector('[aria-label="Your project attention"]')!;
  const projectLists = target.querySelector('[aria-label="Project work and ideas"]')!;
  const agentsPage = target.querySelector('[aria-label="Agents"]')!;
  const assigned = () => agentsPage.querySelector('[title="Open items assigned"]')?.textContent;
  expect(readingRow.querySelector('.count')?.textContent).toBe('1');
  expect(everything.querySelector('.count.hot')?.textContent).toBe('1');
  expect(attention.textContent).toContain('2 owned tasks');
  expect(attention.textContent).toContain(card.title);
  expect(projectLists.textContent).toContain('1 open');
  expect(inbox.unread).toBe(1);
  expect(assigned()).toBe('1 assigned');
  expect(agentsPage.textContent).toContain(card.title);

  reference = true;
  FakeEventSource.last.emit(referenceEvent);
  await vi.advanceTimersByTimeAsync(1_000);
  await settle();
  flushSync();

  expect(readingRow.querySelector('[data-reference]')?.textContent).toBe('Reference');
  expect(readingRow.querySelector('.count')).toBeNull();
  expect(workRow.querySelector('.count')?.textContent).toBe('1');
  expect(everything.querySelector('.count')).toBeNull();
  expect.soft(attention.textContent).toContain('1 owned tasks');
  expect.soft(attention.textContent).not.toContain(card.title);
  expect.soft(projectLists.querySelector('[data-reference]')?.textContent).toBe('Reference');
  expect.soft(inbox.entries).toEqual([]);
  expect.soft(inbox.unread).toBe(0);
  expect.soft(assigned()).toBe('0 assigned');
  expect.soft(agentsPage.textContent).not.toContain(card.title);
});

it('retains the document count on a drawer with a stored reference flag', async () => {
  const [{ default: Nav }, { docs }, { mount, unmount }] = await Promise.all([
    import('./Nav.svelte'), import('../lib/docs.svelte'), import('svelte'),
  ]);
  board.lists.L1 = { ...reading, kind: 'drawer', reference: true };
  const at = '2026-10-20T00:00:00Z';
  docs.list = [{
    id: 'D1', kind: 'page', file: null, title: 'Reading notes', icon: null,
    parent_id: null, section_id: section.id, list_id: reading.id, position: 0,
    revision: 1, version_no: 1, created_by: ME.account.id, updated_by: ME.account.id,
    created_at: at, updated_at: at, archived_at: null,
  }];
  const nav = mount(Nav, { target });
  mounted.push(() => unmount(nav));

  const drawer = target.querySelector('[data-list="Reading"]')!;
  expect(drawer.querySelector('.count')?.textContent).toBe('1');
  expect(drawer.querySelector('[data-reference]')).toBeNull();
});

it('shows the server next step and updates to No next step after a live completion', async () => {
  const board = await freshBoard();
  const { flushSync, mount, unmount } = await import('svelte');
  const { shortDate } = await import('../lib/format');
  const step = { item_id: 'I1', title: 'Send the draft', assignee_ids: [ME.account.id], due_at: '2026-11-02T22:00:00Z' };
  const section: Section = {
    id: 'S1', name: 'Launch', slug: 'launch', audience: 'work', position: 0,
    created_at: '2026-10-01T00:00:00Z', archived_at: null, project: true, next_step: step,
  };
  routes.set('/sections', () => [section]);
  await startLive(board);
  board.now = new Date('2026-10-29T12:00:00Z');
  const { default: Nav } = await import('./Nav.svelte');
  const target = document.createElement('div');
  document.body.appendChild(target);
  const app = mount(Nav, { target });
  try {
    const next = target.querySelector('[data-next-step="S1"]');
    expect(next?.textContent?.trim()).toBe(`Next: Send the draft · Alex · ${shortDate(step.due_at, board.now)}`);
    expect(next?.getAttribute('href')).toBe('#/section/S1?task=I1');
    routes.set('/sections', () => [{ ...section, next_step: null }]);
    FakeEventSource.last.emit(ev({ type: 'item.status_changed', field: 'status_id', after: 'st_done' }));
    await vi.advanceTimersByTimeAsync(400);
    flushSync();
    expect(target.querySelector('[data-next-step="S1"]')).toBeNull();
    expect(target.querySelector('[data-no-next-step="S1"]')?.textContent?.trim()).toBe('No next step');
  } finally {
    await unmount(app);
    target.remove();
    tearDown(board);
  }
});

it('archive alertdialog traps Tab, dismisses on Escape without leaking, and returns focus', async () => {
  const rects = vi.spyOn(HTMLElement.prototype, 'getClientRects').mockReturnValue([{}] as unknown as DOMRectList);
  const windowEsc = vi.fn();
  const onWindowKey = (e: KeyboardEvent) => {
    if (e.key === 'Escape') windowEsc(e);
  };
  window.addEventListener('keydown', onWindowKey);
  const [{ default: Nav }, { flushSync, mount, unmount }] = await Promise.all([
    import('./Nav.svelte'),
    import('svelte'),
  ]);

  const nav = mount(Nav, { target });
  mounted.push(() => unmount(nav));
  flushSync();

  try {
    const menuBtn = target.querySelector<HTMLButtonElement>('[aria-label="Reading options"]')!;
    menuBtn.focus();
    menuBtn.click();
    flushSync();

    const archiveItem = [...document.body.querySelectorAll<HTMLButtonElement>('[role="menuitem"]')].find((b) =>
      b.textContent?.includes('Archive'),
    )!;
    archiveItem.focus();
    archiveItem.click();
    flushSync();

    const dialog = target.querySelector<HTMLElement>('[role="alertdialog"][aria-label="Confirm archive"]')!;
    expect(dialog).not.toBeNull();
    expect(document.activeElement).toBe(dialog);

    const buttons = [...dialog.querySelectorAll<HTMLButtonElement>('button')];
    expect(buttons.length).toBe(2);
    buttons[1].focus();
    const tab = new KeyboardEvent('keydown', { key: 'Tab', bubbles: true, cancelable: true });
    buttons[1].dispatchEvent(tab);
    expect(tab.defaultPrevented).toBe(true);
    expect(document.activeElement).toBe(buttons[0]);

    const esc = new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true });
    buttons[0].dispatchEvent(esc);
    flushSync();

    expect(target.querySelector('[role="alertdialog"][aria-label="Confirm archive"]')).toBeNull();
    expect(document.activeElement).toBe(menuBtn);
    expect(windowEsc).not.toHaveBeenCalled();
  } finally {
    window.removeEventListener('keydown', onWindowKey);
    rects.mockRestore();
  }
});

it('opening a page kept under More shows it there, though More was left closed', async () => {
  const [{ default: Nav }, { flushSync, mount, unmount }] = await Promise.all([import('./Nav.svelte'), import('svelte')]);
  const me = board.me;
  localStorage.setItem(`slate.nav.more.${ME.account.id}`, 'false');
  board.me = null; // the page opens before the account has loaded
  const nav = mount(Nav, { target, props: { page: 'archive' } });
  mounted.push(() => unmount(nav));
  flushSync();
  const more = () => target.querySelector<HTMLElement>('#nav-more')!;
  expect(more().hidden).toBe(false);
  board.me = me;
  flushSync();
  expect(more().hidden).toBe(false);
  target.querySelector<HTMLButtonElement>('[aria-controls="nav-more"]')!.click();
  flushSync();
  expect(more().hidden).toBe(true); // a person can still close it
});

it.each([['owner', false], ['member', false], ['guest', true]] as const)(
  'a signed-in %s sees when access ends: %s',
  async (role, shown) => {
    const [{ default: Nav }, { COOKIE_SESSION }, { flushSync, mount, unmount }] = await Promise.all([
      import('./Nav.svelte'), import('../lib/collaboration'), import('svelte'),
    ]);
    board.token = COOKIE_SESSION;
    board.me = { ...ME, account: { ...ME.account, role }, session_expires_at: '2026-11-28T12:00:00Z' };
    const app = mount(Nav, { target });
    mounted.push(() => unmount(app));
    flushSync();
    expect(target.querySelector('.me-ends') !== null).toBe(shown);
  },
);
