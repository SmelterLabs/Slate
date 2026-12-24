// @vitest-environment happy-dom
// The store's writes (docs/board.md, the store's layers): what shows at once, what is put back
// when Slate refuses, and what Undo sends. Only `fetch` and `EventSource` are faked
// (board/testkit.ts); the api layer, the store and the reducer are real.
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { LIST, ev, item } from './fixtures';
import { LEAVES } from './words';
import type { Favorite, Item, Section } from './types';
import { FakeEventSource, calls, deferred, freshBoard, routes, settle, startLive, tearDown, withCursor, writes, type Board } from './board/testkit';

let board: Board;

beforeEach(async () => {
  board = await freshBoard();
  routes.set('/items', () => [item(), item({ id: 'I2', title: 'Paint fence', position: 2 })]);
  await startLive(board);
  await settle();
});
afterEach(() => tearDown(board));

const plain = (id: string) => board.plainItems.find((i) => i.id === id);
const refuse = (detail: string) => ({ status: 409, body: { detail } });
const lastWrite = () => writes().at(-1);
/** A PATCH /items/{id} that answers with the item as the change leaves it. */
function acceptPatch(id = 'I1') {
  routes.set(`PATCH /items/${id}`, (body) => {
    const { status, ...rest } = body as Record<string, unknown>;
    const out = { ...JSON.parse(JSON.stringify(board.items[id])), ...rest } as Item;
    if (status) out.status = LIST.statuses.find((s) => s.id === status) ?? null;
    return out;
  });
}
/** POST /items/bulk answering with each item as the change leaves it. */
function acceptBulk() {
  routes.set('POST /items/bulk', (body) => {
    const { ids, changes } = body as { ids: string[]; changes: Record<string, unknown> };
    const { status, ...rest } = changes;
    return ids
      .filter((id) => board.items[id])
      .map((id) => {
        const out = { ...JSON.parse(JSON.stringify(board.items[id])), ...rest } as Item;
        if (typeof status === 'string') out.status = LIST.statuses.find((s) => s.id === status) ?? null;
        return out;
      });
  });
}

describe('optimistic edits', () => {
  it('a drag to a column shows at once and goes back when Slate refuses it', async () => {
    const answer = deferred<unknown>();
    routes.set('PATCH /items/I1', () => answer.promise);
    const moved = board.moveToStatus('I1', LIST.statuses[2]);
    expect(board.items.I1.status?.id).toBe('st_done');
    expect(plain('I1')?.status?.id).toBe('st_done'); // the views read the plain copy
    answer.resolve(refuse('Blocked by another task'));
    await moved;
    expect(board.items.I1.status?.id).toBe('st_open');
    expect(plain('I1')?.status?.id).toBe('st_open');
    expect(board.toast).toBe('Blocked by another task');
    expect(board.undoDepth).toBe(0);
  });

  it('a refused priority change puts the old value back in the item and its plain copy', async () => {
    const answer = deferred<unknown>();
    routes.set('PATCH /items/I1', () => answer.promise);
    const done = board.setPriority('I1', 'high');
    expect(board.items.I1.priority).toBe('high');
    expect(plain('I1')?.priority).toBe('high');
    answer.resolve(refuse('Read-only list'));
    await done;
    expect(board.items.I1.priority).toBeNull();
    expect(plain('I1')?.priority).toBeNull();
    expect(board.toast).toBe('Read-only list');
    expect(board.toastFailed).toBe(true);
  });

  it("an accepted change keeps the server's copy, and Undo sends the old value back", async () => {
    acceptPatch();
    await board.setPriority('I1', 'high');
    expect(lastWrite()).toEqual({ method: 'PATCH', path: '/items/I1', body: { priority: 'high' } });
    expect(board.items.I1.priority).toBe('high');
    expect(board.undoDepth).toBe(1);
    acceptBulk();
    await board.undoLast();
    expect(lastWrite()).toEqual({
      method: 'POST',
      path: '/items/bulk',
      body: { ids: ['I1'], changes: { priority: null } },
    });
    expect(board.items.I1.priority).toBeNull();
    expect(board.undoDepth).toBe(0);
    expect(board.toast).toBe('Undone: Changed priority on task');
    expect(board.toastFailed).toBe(false);
  });

  it('changing lead_days refetches items so later is recomputed with the new pref', async () => {
    const items = () => calls.filter((p) => p === '/items').length;
    const before = items();
    await board.setPrefs({ lead_days: 7 });
    await settle();
    expect(items()).toBeGreaterThan(before);
  });

  it('a sweep This-week edit (due_at through update) is one Undo back', async () => {
    acceptPatch();
    const old = board.items.I1.due_at;
    await board.update('I1', { due_at: '2026-10-23' });
    expect(board.items.I1.due_at).toBe('2026-10-23');
    expect(board.undoDepth).toBe(1);
    acceptBulk();
    await board.undoLast();
    expect(board.items.I1.due_at).toBe(old);
    expect(board.undoDepth).toBe(0);
  });

  it('signing out forgets the undo history: the next account cannot replay it', async () => {
    acceptPatch();
    await board.setPriority('I1', 'high');
    expect(board.undoDepth).toBe(1);
    board.signOut();
    expect(board.undoDepth).toBe(0);
    const before = writes().length;
    await board.undoLast();
    expect(board.toast).toBe('Nothing to undo');
    expect(writes().length).toBe(before);
  });

  it('an undo is not itself remembered, and an empty history says so', async () => {
    acceptPatch();
    await board.update('I1', { title: 'Fix the gutter' });
    acceptBulk();
    await board.undoLast();
    expect(board.items.I1.title).toBe('Fix gutter');
    expect(board.undoDepth).toBe(0);
    await board.undoLast();
    expect(board.toast).toBe('Nothing to undo');
  });

  it('keeps at most 50 changes to undo', async () => {
    acceptPatch();
    for (let i = 0; i < 52; i++) await board.update('I1', { title: `Title ${i}` });
    expect(board.undoDepth).toBe(50);
  });

  it('a multi-card reorder is one batch, and every position goes back if it fails', async () => {
    const answer = deferred<unknown>();
    routes.set('POST /batch', () => answer.promise);
    const done = board.reposition([
      { id: 'I1', position: 5 },
      { id: 'I2', position: 6 },
    ]);
    expect([board.items.I1.position, board.items.I2.position]).toEqual([5, 6]);
    expect([plain('I1')?.position, plain('I2')?.position]).toEqual([5, 6]);
    answer.resolve(refuse('Conflict'));
    expect(await done).toBe(false);
    expect([board.items.I1.position, board.items.I2.position]).toEqual([1, 2]);
    expect([plain('I1')?.position, plain('I2')?.position]).toEqual([1, 2]);
    const batches = writes().filter((w) => w.path === '/batch');
    expect(batches).toHaveLength(1);
    expect((batches[0].body as { ops: unknown[] }).ops).toEqual([
      { tool: 'item', action: 'update', params: { id: 'I1', position: 5 } },
      { tool: 'item', action: 'update', params: { id: 'I2', position: 6 } },
    ]);
    expect(board.toast).toBe('Conflict');
  });

  it('a single reorder is one PATCH', async () => {
    acceptPatch();
    expect(await board.reposition([{ id: 'I1', position: 3 }])).toBe(true);
    expect(lastWrite()).toEqual({ method: 'PATCH', path: '/items/I1', body: { position: 3 } });
    expect(board.items.I1.position).toBe(3);
  });

  it('rescheduling a date-only task sends a bare date; a timed one keeps its time of day', async () => {
    acceptPatch();
    await board.reschedule('I1', '2026-11-25');
    expect(lastWrite()?.body).toEqual({ due_at: '2026-11-25' });

    acceptPatch('I2');
    board.items.I2.due_at = '2026-11-20T15:30:00.000Z';
    board.items.I2.due_date_only = false;
    await board.reschedule('I2', '2026-11-25');
    expect(lastWrite()?.body).toEqual({ due_at: '2026-11-25T15:30:00.000Z' });
  });

  it('a write for an item the board does not hold sends nothing', async () => {
    const before = writes().length;
    await board.setPriority('nope', 'high');
    await board.moveToStatus('nope', LIST.statuses[1]);
    expect(writes()).toHaveLength(before);
  });
});

describe('drops', () => {
  it('dropping on an assignee group shows the account at once, sends handles, and reverts', async () => {
    const answer = deferred<unknown>();
    routes.set('PATCH /items/I1', () => answer.promise);
    const done = board.applyDrop('I1', { kind: 'assignee', handle: 'alex' });
    expect(board.items.I1.assignees.map((a) => a.handle)).toEqual(['alex']);
    expect(lastWrite()?.body).toEqual({ assignees: ['alex'] });
    answer.resolve(refuse('No access'));
    await done;
    expect(board.items.I1.assignees).toEqual([]);
  });

  it('a tag column swaps the tag the card came from for the new one', async () => {
    board.items.I1.tags = ['home', 'urgent'];
    acceptPatch();
    await board.applyDrop('I1', { kind: 'tag', tag: 'garden' }, 'home');
    expect(lastWrite()?.body).toEqual({ tags: ['urgent', 'garden'] });
  });

  it('a section with several lists refuses the drop with a note and sends nothing', async () => {
    board.lists.L2 = { ...LIST, id: 'L2', section_id: 'S2', name: 'Beds' };
    board.lists.L3 = { ...LIST, id: 'L3', section_id: 'S2', name: 'Paths' };
    board.sections = [{ id: 'S2', name: 'Garden' } as Section];
    const before = writes().length;
    await board.applyDrop('I1', { kind: 'section', sectionId: 'S2' });
    expect(board.toast).toBe('Garden has 2 lists. Group by List to pick which one.');
    expect(writes()).toHaveLength(before);
  });

  it('a section with one list moves the card there, and the toast offers Undo', async () => {
    board.lists.L2 = { ...LIST, id: 'L2', section_id: 'S2', name: 'Beds' };
    board.sections = [{ id: 'S2', name: 'Garden' } as Section];
    acceptBulk();
    await board.applyDrop('I1', { kind: 'section', sectionId: 'S2' });
    expect(lastWrite()).toEqual({
      method: 'POST',
      path: '/items/bulk',
      body: { ids: ['I1'], changes: { list_id: 'L2' } },
    });
    expect(board.items.I1.list_id).toBe('L2');
    expect(board.toast).toBe('Moved task to another list');
    board.toastAction!.run();
    await settle();
    expect(lastWrite()?.body).toEqual({ ids: ['I1'], changes: { list_id: 'L1' } });
    expect(board.items.I1.list_id).toBe('L1');
  });

  it('a status kind the list does not have is refused with a note', async () => {
    const before = writes().length;
    await board.applyDrop('I1', { kind: 'status_kind', value: 'cancelled' });
    expect(board.toast).toBe('Home has no cancelled status');
    expect(writes()).toHaveLength(before);
  });

  it("dropping on Done completes the card, and the toast's Undo reopens it", async () => {
    acceptPatch();
    acceptBulk();
    await board.applyDrop('I1', { kind: 'done' });
    expect(lastWrite()?.body).toEqual({ status: 'st_done' });
    expect(board.toast).toBe(`Completed “Fix gutter”. ${LEAVES.complete}`);
    board.toastAction!.run();
    await settle();
    expect(lastWrite()?.body).toEqual({ ids: ['I1'], changes: { status: 'st_open' } });
    expect(board.items.I1.status?.id).toBe('st_open');
  });

  it('a column gives a new card what the column means, when the list has it', () => {
    expect(board.columnDefaults({ kind: 'status', status: LIST.statuses[1] }, 'L1')).toEqual({ status: 'st_ready' });
    expect(board.columnDefaults({ kind: 'status_kind', value: 'done' }, 'L1')).toEqual({ status: 'st_done' });
    expect(board.columnDefaults({ kind: 'status_kind', value: 'cancelled' }, 'L1')).toEqual({});
    expect(board.columnDefaults({ kind: 'due', day: '2026-11-25' }, 'L1')).toEqual({ due_at: '2026-11-25' });
    expect(board.columnDefaults({ kind: 'assignee', handle: 'alex' }, 'L1')).toEqual({ assignees: ['alex'] });
    expect(board.columnDefaults(null, 'L1')).toEqual({});
  });
});

describe('bulk, trash and quick add', () => {
  it('a bulk change to several tasks offers Undo, which sends one call per distinct old value', async () => {
    board.items.I2.priority = 'low';
    acceptBulk();
    expect(await board.bulk(['I1', 'I2'], { priority: 'high' })).toBe(true);
    expect(board.toast).toBe('Changed priority on 2 tasks');
    board.toastAction!.run();
    await settle();
    const reverts = writes().slice(-2).map((w) => w.body);
    expect(reverts).toEqual([
      { ids: ['I1'], changes: { priority: null } },
      { ids: ['I2'], changes: { priority: 'low' } },
    ]);
  });

  it('a refused bulk change records no undo', async () => {
    routes.set('POST /items/bulk', () => refuse('Too many'));
    expect(await board.bulk(['I1', 'I2'], { priority: 'high' })).toBe(false);
    expect(board.undoDepth).toBe(0);
    expect(board.toast).toBe('Too many');
  });

  it('trash closes the open task, and Undo restores it', async () => {
    routes.set('POST /items/I1/trash', () => item({ trashed_at: '2026-11-13T12:00:00Z', archived_at: '2026-11-13T12:00:00Z' }));
    routes.set('POST /items/I1/restore', () => item());
    routes.set('/items/I1', () => ({ ...item(), subtasks: [], comments: [], events: [], checklists: [], attachments: [], watchers: [] }));
    await board.open('I1');
    await board.trash('I1');
    expect(board.openId).toBeNull();
    expect(board.items.I1.trashed_at).toBeTruthy();
    expect(board.toast).toBe(`Moved “Fix gutter” to the trash. ${LEAVES.trash}`);
    board.toastAction!.run();
    await settle();
    expect(lastWrite()?.path).toBe('/items/I1/restore');
    expect(board.items.I1.trashed_at).toBeFalsy();
  });

  it('completing or moving the open task to done/cancelled closes its window, while reopening or completing another card keeps it open', async () => {
    const detail = (over: Partial<Item> = {}) => ({
      ...item(over),
      subtasks: [],
      comments: [],
      events: [],
      checklists: [],
      attachments: [],
      watchers: [],
    });
    routes.set('/items/I1', () => detail());
    acceptPatch('I1');
    acceptPatch('I2');

    await board.open('I1');
    expect(board.openId).toBe('I1');

    // Completing a different card (e.g. a subtask) leaves I1 open.
    await board.toggleComplete('I2');
    expect(board.openId).toBe('I1');

    // Moving I1 to an active/open status keeps I1 open.
    await board.moveToStatus('I1', LIST.statuses[1]);
    expect(board.openId).toBe('I1');

    // Completing I1 closes its window and offers Undo.
    await board.toggleComplete('I1');
    expect(board.openId).toBeNull();
    expect(board.detail).toBeNull();
    expect(board.toast).toBe(`Completed “Fix gutter”. ${LEAVES.complete}`);

    // Reopening a closed card opened in the window keeps the window open.
    routes.set('/items/I1', () => detail({ status: LIST.statuses[2] }));
    await board.open('I1');
    await board.toggleComplete('I1');
    expect(board.openId).toBe('I1');
    expect(board.items.I1.status?.id).toBe('st_open');

    // A refused move to done keeps the window open.
    routes.set('PATCH /items/I1', () => refuse('Read-only'));
    await board.moveToStatus('I1', LIST.statuses[2]);
    expect(board.openId).toBe('I1');

    // Bulk-moving to done also closes the open window when the open card is in the batch.
    routes.set('POST /items/bulk', () => [{ ...board.items.I1, status: LIST.statuses[2] }]);
    await board.bulkKind(['I1'], 'done');
    expect(board.openId).toBeNull();
  });

  it('trashing many sends at most 500 ids per call', async () => {
    routes.set('POST /items/bulk', () => []);
    const ids = Array.from({ length: 501 }, (_, i) => `X${i}`);
    expect(await board.trashMany(ids)).toBe(true);
    const sent = writes().filter((w) => w.path === '/items/bulk').map((w) => (w.body as { ids: string[] }).ids.length);
    expect(sent).toEqual([500, 1]);
    expect(board.toast).toBe(`Moved 501 tasks to the trash. ${LEAVES.trash}`);
  });

  it('quick add files exactly one item, the words winning over the column, and Undo deletes it', async () => {
    routes.set('POST /items', () => item({ id: 'N1', title: 'Call plumber' }));
    const ok = await board.quickAdd(
      'L1',
      { title: 'Call plumber', tags: ['home'], assignees: ['alex'], priority: 'high', due: '2026-11-20', start: null, list: null, rrule: null },
      { priority: 'low', status: 'st_ready' },
    );
    expect(ok).toBe(true);
    const posts = writes().filter((w) => w.path === '/items');
    expect(posts).toEqual([
      {
        method: 'POST',
        path: '/items',
        body: {
          priority: 'high',
          status: 'st_ready',
          list_id: 'L1',
          title: 'Call plumber',
          tags: ['home'],
          assignees: ['alex'],
          due_at: '2026-11-20',
        },
      },
    ]);
    await board.undoLast();
    expect(lastWrite()).toEqual({ method: 'DELETE', path: '/items/N1', body: undefined });
  });

  it('a quick add that repeats makes a rule instead of an item and Undo ends it', async () => {
    routes.set('POST /recurrences', () => ({ id: 'R1' }));
    routes.set('PATCH /recurrences/R1', () => ({ id: 'R1', ended_at: '2026-11-16T00:00:00Z' }));
    await board.quickAdd('L1', { title: 'Bins out', tags: [], assignees: [], priority: null, due: '2026-11-16', start: null, list: null, rrule: 'FREQ=WEEKLY;BYDAY=MO' });
    expect(writes().map((w) => w.path)).toEqual(['/recurrences']);
    expect(lastWrite()?.body).toEqual({ list_id: 'L1', title_template: 'Bins out', rrule: 'FREQ=WEEKLY;BYDAY=MO', dtstart: '2026-11-16', timezone: 'America/Chicago' });
    expect(board.toastAction?.label).toBe('Undo');
    board.items.SP1 = item({ id: 'SP1', title: 'Bins out', recurrence_id: 'R1' });
    await board.undoLast();
    expect(writes().slice(-2)).toEqual([
      { method: 'PATCH', path: '/recurrences/R1', body: { ended: true } },
      { method: 'DELETE', path: '/items/SP1', body: undefined },
    ]);
    expect(board.items.SP1).toBeUndefined();
  });

  it('quickAdd resolves @me to the signed-in account handle', async () => {
    board.me = {
      account: { id: 'me1', handle: 'alex', display_name: 'Alex', kind: 'person', role: 'owner' },
      scopes: ['admin'],
      token_id: 't1',
      prefs: {},
    };
    routes.set('POST /items', () => item({ id: 'N2', title: 'Check inbox' }));
    await board.quickAdd('L1', {
      title: 'Check inbox',
      tags: [],
      assignees: ['me', 'alex', 'my-agent'],
      priority: null,
      due: null,
      start: null,
      list: null,
      rrule: null,
    });
    expect(lastWrite()?.body).toMatchObject({ assignees: ['alex', 'my-agent'] });
  });

  it('repeating quick add preserves shared body_md, column due_at and start date', async () => {
    routes.set('POST /recurrences', () => ({ id: 'R2' }));
    await board.quickAdd(
      'L1',
      { title: 'Weekly review', tags: [], assignees: [], priority: null, due: null, start: null, list: null, rrule: 'FREQ=WEEKLY;BYDAY=FR' },
      { due_at: '2026-11-20', body_md: 'https://example.com', priority: 'high' },
    );
    expect(lastWrite()?.body).toEqual({
      list_id: 'L1',
      title_template: 'Weekly review',
      rrule: 'FREQ=WEEKLY;BYDAY=FR',
      dtstart: '2026-11-20',
      timezone: 'America/Chicago',
      priority: 'high',
      body_template_md: 'https://example.com',
    });
  });

  it('archive closes only if the archived card is the open task window', async () => {
    routes.set('/items/I1', () => ({ ...item(), subtasks: [], comments: [], events: [], checklists: [], attachments: [], watchers: [] }));
    routes.set('POST /items/I2/archive', () => item({ id: 'I2', title: 'Other', archived_at: '2026-11-13T12:00:00Z' }));
    routes.set('POST /items/I1/archive', () => item({ id: 'I1', archived_at: '2026-11-13T12:00:00Z' }));
    await board.open('I1');
    expect(board.openId).toBe('I1');
    await board.archive('I2');
    expect(board.openId).toBe('I1');
    await board.archive('I1');
    expect(board.openId).toBeNull();
  });

  it('snooze and complete Undo target their own entry even after an intervening edit', async () => {
    routes.set('PATCH /items/I1', (body) => {
      const { status, due_at, ...rest } = body as Record<string, unknown>;
      const out = { ...JSON.parse(JSON.stringify(board.items.I1)), ...rest } as Item;
      if (typeof status === 'string') out.status = LIST.statuses.find((s) => s.id === status) ?? null;
      if (typeof due_at === 'string') out.due_at = due_at.includes('T') ? due_at : `${due_at}T17:00:00Z`;
      else if (due_at === null) out.due_at = null;
      return out;
    });
    acceptPatch('I2');
    acceptBulk();
    board.items.I1 = item({ id: 'I1', due_at: null });
    board.items.I2 = item({ id: 'I2', title: 'Other', priority: null });

    await board.snooze('I1');
    const snoozeUndo = board.toastAction!;
    expect(snoozeUndo.label).toBe('Undo');
    expect(board.items.I1.due_at).toBeTruthy();

    // Intervening edit on I2 must not be undone by I1's snooze Undo.
    await board.setPriority('I2', 'high');
    expect(board.items.I2.priority).toBe('high');

    snoozeUndo.run();
    await settle();
    expect(board.items.I1.due_at).toBeNull();
    expect(board.items.I2.priority).toBe('high');

    // Complete toast Undo removes its own stack entry instead of bypassing the undo stack.
    const depthBefore = board.undoDepth;
    await board.toggleComplete('I1');
    expect(board.undoDepth).toBe(depthBefore + 1);
    board.toastAction!.run();
    await settle();
    expect(board.items.I1.status?.id).toBe('st_open');
    expect(board.undoDepth).toBe(depthBefore);
  });
});

describe('favorites, prefs and drafts', () => {
  const fav = (id: string, position: number): Favorite =>
    ({ id, kind: 'list', target_id: `L_${id}`, position, created_at: '', name: null, scope_kind: null, scope_id: null }) as Favorite;

  it('a refused reorder of the favorites bar puts the old order back', async () => {
    board.favorites = [fav('F1', 0), fav('F2', 1)];
    const answer = deferred<unknown>();
    routes.set('PUT /favorites/order', () => answer.promise);
    const done = board.moveFavorite('F2', 'F1');
    expect(board.favorites.map((f) => f.id)).toEqual(['F2', 'F1']);
    answer.resolve(refuse('Nope'));
    await done;
    expect(board.favorites.map((f) => f.id)).toEqual(['F1', 'F2']);
  });

  it('a refused unpin brings the favorite back', async () => {
    board.favorites = [fav('F1', 0), fav('F2', 1)];
    routes.set('DELETE /favorites/F1', () => refuse('Nope'));
    await board.removeFavorite('F1');
    expect(board.favorites.map((f) => f.id)).toEqual(['F1', 'F2']);
  });

  it('prefs show at once and then take what the server saved', async () => {
    const answer = deferred<unknown>();
    routes.set('PATCH /me/prefs', () => answer.promise);
    const done = board.setPrefs({ theme: 'dark' });
    expect(board.prefs.theme).toBe('dark');
    answer.resolve({ theme: 'dark', collapsed: { v: { c: true } } });
    await done;
    expect(board.prefs).toEqual({ theme: 'dark', collapsed: { v: { c: true } } });
  });

  it('view changes are one draft write after the last change, and Revert clears it', async () => {
    routes.set('PATCH /me/prefs', (body) => ({ ...board.prefs, ...(body as object) }));
    board.setConfig({ show_closed: true });
    board.setConfig({ show_subtasks: true });
    expect(board.active.dirty).toBe(true);
    expect(writes().filter((w) => w.path === '/me/prefs')).toHaveLength(0);
    await settle();
    await vi.advanceTimersByTimeAsync(400);
    const sent = writes().filter((w) => w.path === '/me/prefs');
    expect(sent).toHaveLength(1);
    const drafts = (sent[0].body as { view_drafts: Record<string, unknown> }).view_drafts;
    expect(drafts['default:everything']).toEqual({ show_closed: true, show_subtasks: true });
    board.revert();
    expect(board.active.dirty).toBe(false);
    await vi.advanceTimersByTimeAsync(400);
    expect(writes().filter((w) => w.path === '/me/prefs')).toHaveLength(2);
  });
});

describe('selection', () => {
  it('shift-click selects the range from the last card toggled, in screen order', () => {
    board.order = ['I1', 'I2', 'I3', 'I4'];
    board.toggleSelect('I2');
    board.toggleSelect('I4', true);
    expect([...board.selected].sort()).toEqual(['I2', 'I3', 'I4']);
    board.toggleSelect('I3');
    expect(board.selected.has('I3')).toBe(false);
    board.clearSelection();
    expect(board.selected.size).toBe(0);
  });
});

describe('conflict-safe pending layer, reversed responses and partial reorder failure', () => {
  it('a failed drag never overwrites a concurrent committed edit from another tab', async () => {
    const dragPatch = deferred<unknown>();
    routes.set('PATCH /items/I1', () => dragPatch.promise);

    // Tab 1 drags I1 to Done optimistically.
    const moving = board.moveToStatus('I1', LIST.statuses[2]);
    expect(board.items.I1.status?.id).toBe('st_done');
    expect(plain('I1')?.status?.id).toBe('st_done');

    // Meanwhile Tab 2 commits moving I1 to Ready over SSE.
    FakeEventSource.last.emit(
      ev({ id: 'E10', type: 'item.status_changed', item_id: 'I1', field: 'status_id', before: 'st_open', after: 'st_ready' }),
    );
    await vi.advanceTimersByTimeAsync(1);
    // While Tab 1's drag is still pending, Tab 1 continues showing its optimistic target.
    expect(board.items.I1.status?.id).toBe('st_done');

    // Tab 1's drag is refused: I1 falls back to Tab 2's committed `st_ready`, NOT stale `st_open`!
    dragPatch.resolve(refuse('Blocked'));
    await moving;
    expect(board.items.I1.status?.id).toBe('st_ready');
    expect(plain('I1')?.status?.id).toBe('st_ready');
  });

  it('isolates concurrent optimistic edits per field on the same card', async () => {
    const patchPriority = deferred<unknown>();
    const patchStatus = deferred<unknown>();
    routes.set('PATCH /items/I1', (body) => {
      return 'priority' in (body as Record<string, unknown>) ? patchPriority.promise : patchStatus.promise;
    });

    const pDone = board.setPriority('I1', 'urgent');
    const sDone = board.moveToStatus('I1', LIST.statuses[1]);
    expect(board.items.I1.priority).toBe('urgent');
    expect(board.items.I1.status?.id).toBe('st_ready');

    // Status change fails while priority is still in flight: only status rolls back!
    patchStatus.resolve(refuse('Cannot move status'));
    await sDone;
    expect(board.items.I1.status?.id).toBe('st_open');
    expect(board.items.I1.priority).toBe('urgent');
    expect(plain('I1')?.status?.id).toBe('st_open');
    expect(plain('I1')?.priority).toBe('urgent');

    // Priority succeeds (even if server snapshot carried st_open): both fields stay truthful,
    // and Undo of priority restores only priority -> null.
    patchPriority.resolve(withCursor('E11', item({ id: 'I1', priority: 'urgent', status: LIST.statuses[0] })));
    await pDone;
    expect(board.items.I1.priority).toBe('urgent');
    expect(board.items.I1.status?.id).toBe('st_open');
    expect(board.undoDepth).toBe(1);
    acceptBulk();
    await board.undoLast();
    expect(lastWrite()?.body).toEqual({ ids: ['I1'], changes: { priority: null } });
  });

  it('never lets reversed PATCH responses overwrite newer same-field, cross-field or cross-tab edits', async () => {
    // 1. Same-field reversed responses with X-Slate-Cursor (E21 arrives before E20):
    const first = deferred<unknown>();
    const second = deferred<unknown>();
    const answers = [() => first.promise, () => second.promise];
    routes.set('PATCH /items/I1', () => (answers.shift() ?? (() => item()))());

    const w1 = board.setPriority('I1', 'low');
    const w2 = board.setPriority('I1', 'urgent');
    expect(board.items.I1.priority).toBe('urgent');

    second.resolve(withCursor('E21', item({ id: 'I1', priority: 'urgent' })));
    await w2;
    expect(board.items.I1.priority).toBe('urgent');

    first.resolve(withCursor('E20', item({ id: 'I1', priority: 'low' })));
    await w1;
    expect(board.items.I1.priority).toBe('urgent');
    expect(plain('I1')?.priority).toBe('urgent');

    // 2. Tab 1 PATCH response (at E22) delayed behind Tab 2's SSE rename (at E23):
    const delayed = deferred<unknown>();
    routes.set('PATCH /items/I1', () => delayed.promise);
    const w3 = board.setPriority('I1', 'high');
    FakeEventSource.last.emit(
      ev({ id: 'E23', item_id: 'I1', field: 'title', before: 'Fix gutter', after: 'Renamed by Tab 2' }),
    );
    await vi.advanceTimersByTimeAsync(1);
    expect(board.items.I1.title).toBe('Renamed by Tab 2');

    delayed.resolve(withCursor('E22', item({ id: 'I1', title: 'Fix gutter', priority: 'high' })));
    await w3;
    expect(board.items.I1.title).toBe('Renamed by Tab 2');
    expect(board.items.I1.priority).toBe('high');
    expect(plain('I1')?.title).toBe('Renamed by Tab 2');
    expect(plain('I1')?.priority).toBe('high');

    // 3. Headerless reversed cross-field responses (write 2 resolves before write 1):
    const h1 = deferred<unknown>();
    const h2 = deferred<unknown>();
    const hQueue = [() => h1.promise, () => h2.promise];
    routes.set('PATCH /items/I2', () => (hQueue.shift() ?? (() => item({ id: 'I2' })))());

    const hw1 = board.update('I2', { title: 'Fence repaired' });
    const hw2 = board.setPriority('I2', 'low');
    h2.resolve(item({ id: 'I2', title: 'Paint fence', priority: 'low' }));
    await hw2;
    h1.resolve(item({ id: 'I2', title: 'Fence repaired', priority: null }));
    await hw1;
    expect(board.items.I2.title).toBe('Fence repaired');
    expect(board.items.I2.priority).toBe('low');
  });

  it('refetches server truth and reports accurately when a multi-batch reorder partially fails', async () => {
    const many = Array.from({ length: 105 }, (_, idx) =>
      item({ id: `M_${idx}`, title: `Task ${idx}`, position: idx + 1 }),
    );
    routes.set('/items', () => many);
    const refreshing = board.refresh();
    FakeEventSource.last.open();
    await refreshing;
    await vi.waitFor(() => expect(board.items.M_104?.position).toBe(105));

    let batchCalls = 0;
    routes.set('POST /batch', () => {
      batchCalls++;
      if (batchCalls === 1) return { atomic: true, results: [] };
      return refuse('Permission changed');
    });
    // Server truth after batch 1 (first 100) committed and batch 2 (last 5) failed:
    routes.set('/items', () =>
      many.map((it, idx) => ({ ...it, position: idx < 100 ? (idx + 1) * 10 : idx + 1 })),
    );

    const moves = many.map((it, idx) => ({ id: it.id, position: (idx + 1) * 10 }));
    const ok = await board.reposition(moves);
    expect(ok).toBe(false);
    expect(batchCalls).toBe(2);
    expect(board.toast).toBe('Saved order for 100 of 105 tasks before an error: Permission changed');
    expect(board.items.M_0.position).toBe(10);
    expect(board.items.M_99.position).toBe(1000);
    expect(board.items.M_100.position).toBe(101);
    expect(board.items.M_104.position).toBe(105);
  });
});
