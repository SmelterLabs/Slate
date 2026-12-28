// @vitest-environment happy-dom
// The Archive page over a long archive: what it draws, reads and asks for stays small while agents
// work, and every row is still in reach. Only `fetch` and `EventSource` are faked (board/testkit.ts).
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { ev, item } from '../lib/fixtures';
import { FakeEventSource, freshBoard, routes, settle, startLive, tearDown, urls, writes, type Board } from '../lib/board/testkit';
import type { Item, SlateEvent } from '../lib/types';

const N = 600;
const AT = '2026-10-21T00:00:00Z';
let board: Board;
let target: HTMLDivElement;
let app: ReturnType<typeof import('svelte').mount> | undefined;
let svelte: typeof import('svelte');
let served: Item[];
let idReads: number;

/** Row n of the archive, counting each read of its id. Row 0's parent is the last row. */
function row(n: number): Item {
  const it = item({ title: `Task ${n}`, archived_at: AT, trashed_at: AT, parent_id: n === 0 ? `R${N - 1}` : null });
  return Object.defineProperty(it, 'id', { enumerable: true, configurable: true, get: () => (idReads++, `R${n}`) });
}

beforeEach(async () => {
  idReads = 0;
  served = Array.from({ length: N }, (_, n) => row(n));
  board = await freshBoard();
  svelte = await import('svelte');
  await startLive(board);
  await settle();
  routes.set('/items', () => served);
  target = document.createElement('div');
  document.body.appendChild(target);
});
afterEach(async () => {
  if (app) await svelte.unmount(app);
  app = undefined;
  target.remove();
  location.hash = '';
  tearDown(board);
});

async function show() {
  svelte.flushSync();
  await settle();
  svelte.flushSync();
}
async function open(tab: 'done' | 'archived' | 'trash') {
  location.hash = `#/archive?tab=${tab}`;
  const { default: ArchivePage } = await import('./ArchivePage.svelte');
  app = svelte.mount(ArchivePage, { target });
  await show();
  urls.length = 0;
}
async function hear(over: Partial<SlateEvent>) {
  FakeEventSource.last.emit(ev({ item_id: 'I1', ...over }));
  await vi.advanceTimersByTimeAsync(500);
  await show();
}
async function filter(text: string) {
  const box = target.querySelector<HTMLInputElement>('.arch-search')!;
  box.value = text;
  box.dispatchEvent(new Event('input', { bubbles: true }));
  await show();
}
const drawn = () => [...target.querySelectorAll('.arch-row')];
const more = () => target.querySelector<HTMLButtonElement>('button.more');
const button = (el: Element, name: string) => [...el.querySelectorAll('button')].find((b) => b.textContent!.trim() === name)!;
/** The page's own reads: the board refetches single cards by `ids=`. */
const reloads = () => urls.filter((u) => /[?&](archived|trashed)=true|closed=true/.test(u) && !u.includes('ids='));

it('draws the first 100 rows, and Show more adds the rest', async () => {
  await open('archived');
  expect(drawn()).toHaveLength(100);
  expect(more()!.textContent!.trim()).toBe('Show 300 more of 500');
  more()!.click();
  await show();
  expect(drawn()).toHaveLength(400);
  expect(more()!.textContent!.trim()).toBe('Show 200 more of 200');
  more()!.click();
  await show();
  expect(drawn()).toHaveLength(N);
  expect(more()).toBeNull();
});

it('names a parent past the last drawn row without searching the list for each row', async () => {
  for (const it of served.slice(1)) it.parent_id = 'gone'; // not in the list: a search would read every row
  idReads = 0;
  await open('archived');
  expect(drawn()[0].textContent).toContain(`in Task ${N - 1}`);
  expect(drawn()[1].textContent).not.toContain('in ');
  expect(idReads).toBeLessThan(10 * N);
});

it('filters every row, drawn or not, and acts on what it finds', async () => {
  routes.set('POST /items/R599/unarchive', () => item({ id: 'R599', title: 'Task 599' }));
  await open('archived');
  await filter('task 599');
  expect(drawn().map((r) => r.getAttribute('data-item'))).toEqual(['R599']);
  expect(more()).toBeNull();
  button(drawn()[0], 'Bring back').click();
  await show();
  expect(writes().map((w) => w.path)).toEqual(['/items/R599/unarchive']);
  await filter('');
  expect(more()!.textContent!.trim()).toBe('Show 300 more of 498'); // its subtask left with it
});

it('a trashed subtask waits for its parent, drawn or not', async () => {
  await open('trash');
  expect(button(drawn()[0], 'Restore').disabled).toBe(true);
  expect(button(drawn()[1], 'Restore').disabled).toBe(false);
});

it.each(['done', 'archived', 'trash'] as const)('%s: work that changes no row asks for nothing', async (tab) => {
  await open(tab);
  await hear({ type: 'item.commented', after: { comment_id: 'C1' } });
  await hear({ type: 'item.reported', field: 'agent_state', after: { state: 'working' } });
  await hear({ type: 'item.updated', field: 'priority', after: 'high' });
  await hear({ type: 'item.assigned', after: ['A_agent'] });
  expect(reloads()).toEqual([]);
});

it.each([
  ['done', 'item.created', null],
  ['done', 'item.status_changed', 'status_id'],
  ['done', 'item.updated', 'completed_at'],
  ['done', 'item.archived', 'archived_at'],
  ['archived', 'item.archived', 'archived_at'],
  ['archived', 'item.unarchived', 'archived_at'],
  ['archived', 'item.updated', 'title'],
  ['archived', 'item.moved', 'list_id'],
  ['archived', 'item.trashed', 'trashed_at'],
  ['trash', 'item.trashed', 'trashed_at'],
  ['trash', 'item.restored', 'trashed_at'],
  ['trash', 'item.purged', null],
  ['trash', 'item.deleted', null],
] as const)('%s: %s (%s) reads the list again, only the fields a row shows', async (tab, type, field) => {
  await open(tab);
  more()!.click();
  await show();
  served = [item({ id: 'NEW', title: 'Just in', archived_at: AT, trashed_at: AT }), ...served];
  await hear({ type, field });
  expect(reloads()).toHaveLength(1);
  expect(new URL(reloads()[0], 'http://x').searchParams.get('fields')).toBe(
    'title,list_id,parent_id,status,completed_at,archived_at,trashed_at,purge_at',
  );
  expect(drawn()[0].textContent).toContain('Just in');
  expect(drawn()).toHaveLength(400); // what was opened stays open
});
