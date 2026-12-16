// Item writes. Each one is a REST call; most show at once and put the old values back if
// Slate refuses (optimistic), and each successful one can be undone from this board.

import { api, apiMeta, patch, post } from '../api';
import { describeRrule } from '../format';
import { type QuickAdd, workspaceDay } from '../quickadd';
import { changeLabel, groupReverts, revertPatch } from '../undo';
import { LEAVES } from '../words';
import type { Item, LinkKind, List, Status } from '../types';
import { dayOf, isClosed, onDay, quickDays, reopenStatus, statusOfKind, workspaceInstant, type Drop } from '../views';
import { BoardStream } from './stream.svelte';

export class BoardItems extends BoardStream {
  async update(id: string, changes: Record<string, unknown>): Promise<boolean> {
    const pre = this.#pre.get(id) ?? (this.items[id] ? ($state.snapshot(this.items[id]) as Item) : null);
    this.#pre.delete(id);
    try {
      const saved = await patch<Item>(`/items/${id}`, changes);
      this.storeItem(saved);
      const back = pre && revertPatch(pre, changes);
      if (back) this.#remember(changeLabel(changes), () => this.#revert([[id, back]]));
      if (this.openId === id) {
        if ('status' in changes && isClosed(saved)) this.close();
        else void this.refreshDetail();
      }
      return true;
    } catch (e) {
      this.flash(e instanceof Error ? e.message : String(e));
      return false;
    }
  }

  /** Drag to a column (or pick a status): show it moved at once, put it back if Slate refuses. */
  async moveToStatus(id: string, status: Status) {
    const item = this.items[id] ?? (this.detail?.id === id ? this.detail : undefined);
    if (!item || item.status?.id === status.id) return;
    const before = item.status;
    this.#stash(id);
    if (this.items[id]) {
      this.items[id].status = { ...status };
      this.sync(id);
    }
    const ok = await this.update(id, { status: status.id });
    if (!ok && this.items[id]) {
      this.items[id].status = before;
      this.sync(id);
    }
  }

  /** Dismiss an agent's "Ready for review" or blocked flag at once; put it back if Slate refuses. */
  async clearAgentFlag(id: string): Promise<boolean> {
    const item = this.items[id];
    const before = item?.agent ? ($state.snapshot(item.agent) as Item['agent']) : null;
    const token = before ? Symbol() : null;
    if (item && token) {
      this.#clearingAgent.set(id, token);
      item.agent = null;
      this.sync(id);
    }
    try {
      await post(`/items/${id}/report`, { state: 'idle', comment: false });
      if (token && this.#clearingAgent.get(id) === token) this.#clearingAgent.delete(id);
      void this.refreshDetail();
      return true;
    } catch (e) {
      if (token && this.#clearingAgent.get(id) === token) {
        this.#clearingAgent.delete(id);
        if (this.items[id] === item && this.items[id].agent === null) {
          this.items[id].agent = before;
          this.sync(id);
        }
      }
      this.flash(e instanceof Error ? e.message : String(e));
      return false;
    }
  }

  /**
   * Quick add: exactly one POST /items; the card itself arrives via the stream. `extra` carries
   * what the column it was typed into implies (its due day, status, priority…); what the text
   * says wins over it.
   */
  async quickAdd(listId: string, q: QuickAdd, extra: Record<string, unknown> = {}): Promise<boolean> {
    const body: Record<string, unknown> = { ...extra, list_id: listId, title: q.title };
    if (q.tags.length) body.tags = q.tags;
    if (q.assignees.length) {
      const meHandle = this.me?.account.handle?.toLowerCase();
      const seen = new Set<string>();
      const resolved: string[] = [];
      for (const a of q.assignees) {
        const handle = a.toLowerCase() === 'me' && meHandle ? meHandle : a;
        if (!seen.has(handle.toLowerCase())) {
          seen.add(handle.toLowerCase());
          resolved.push(handle);
        }
      }
      body.assignees = resolved;
    }
    if (q.priority) body.priority = q.priority;
    if (q.due) body.due_at = q.due;
    if (q.start) body.start_at = q.start;
    try {
      if (q.rrule) {
        // "every monday": a recurring rule, whose first instance arrives via the stream.
        const rule: Record<string, unknown> = {
          list_id: listId,
          title_template: q.title,
          rrule: q.rrule,
          dtstart:
            q.due ??
            q.start ??
            (typeof body.due_at === 'string' ? body.due_at : undefined) ??
            workspaceDay(new Date()),
        };
        for (const k of ['tags', 'assignees', 'priority']) if (body[k]) rule[k] = body[k];
        if (typeof body.body_md === 'string' && body.body_md) rule.body_template_md = body.body_md;
        const made = await post<{ id: string }>('/recurrences', rule);
        this.#remember(
          `Added: repeats ${describeRrule(q.rrule)}`,
          async () => {
            await patch(`/recurrences/${made.id}`, { ended: true });
            const spawned = Object.values(this.items).filter((it) => it.recurrence_id === made.id);
            for (const it of spawned) {
              await api('DELETE', `/items/${it.id}`);
              delete this.items[it.id];
              this.sync(it.id);
            }
          },
          true,
        );
        return true;
      }
      const made = await post<Item>('/items', body);
      // A card filed here must be seen here: if this list's own cards are hidden, show them again.
      const also = this.alsoShowFor(listId);
      if (also.hide_own) void this.setAlsoShow(listId, { sections: also.sections, everyone: also.everyone });
      this.#remember(`Added “${made.title}”`, async () => {
        await api('DELETE', `/items/${made.id}`);
        delete this.items[made.id];
        this.sync(made.id);
      });
      return true;
    } catch (e) {
      this.flash(e instanceof Error ? e.message : String(e));
      return false;
    }
  }

  /**
   * AI add (src/slate/service/aiadd.py): parse plain words with the configured model (Claude or
   * Ollama), route to the right list when `route` is on, create the item (and recurrence if
   * repeating), and float a confirmation bubble showing where it landed.
   */
  async aiAdd(
    listId: string | null,
    text: string,
    extra: Record<string, unknown> = {},
    opts: { route?: boolean } = {},
  ): Promise<boolean> {
    if (!this.aiReady || !text.trim()) return false;
    const payload: Record<string, unknown> = { text: text.trim(), defaults: extra };
    if (listId) payload.list_id = listId;
    if (opts.route !== undefined) payload.route = opts.route;
    this.aiWorking += 1;
    try {
      const { data: made, headers } = await apiMeta<Item>('POST', '/items/ai', payload);
      this.storeItem(made);
      if (made.recurrence_id) void this.loadRule(made.recurrence_id);
      const fallback = headers.get('x-slate-ai-fallback') === '1';
      const entry = this.#remember(`Added “${made.title}”`, async () => {
        await api('DELETE', `/items/${made.id}`);
        delete this.items[made.id];
        this.sync(made.id);
        if (this.aiReceipt?.itemId === made.id) this.dismissAiReceipt();
      });
      this.#aiReceiptUndo = entry ? { itemId: made.id, entry } : null;
      this.showAiReceipt({
        itemId: made.id,
        title: made.title,
        listId: made.list_id,
        fallback,
      });
      return true;
    } catch (e) {
      this.flash(e instanceof Error ? e.message : String(e));
      return false;
    } finally {
      this.aiWorking -= 1;
    }
  }

  /** Move one item to another list (used by the AI routing bubble's inline list picker). */
  async moveItemToList(itemId: string, listId: string): Promise<boolean> {
    const item = this.items[itemId];
    if (!item || item.list_id === listId) return true;
    try {
      const out = await post<Item[]>('/items/bulk', { ids: [itemId], changes: { list_id: listId } });
      for (const updated of out) this.storeItem(updated);
      if (this.aiReceipt?.itemId === itemId) {
        this.showAiReceipt({ ...this.aiReceipt, listId }, 5000);
      }
      if (this.openId === itemId) void this.refreshDetail();
      return true;
    } catch (e) {
      this.flash(e instanceof Error ? e.message : String(e));
      return false;
    }
  }

  async addSubtask(parentId: string, input: string | QuickAdd, opts: { refresh?: boolean } = {}) {
    const body: Record<string, unknown> =
      typeof input === 'string'
        ? { parent_id: parentId, title: input }
        : {
            parent_id: parentId,
            title: input.title,
            ...(input.tags.length ? { tags: input.tags } : {}),
            ...(input.assignees.length ? { assignees: input.assignees } : {}),
            ...(input.priority ? { priority: input.priority } : {}),
            ...(input.due ? { due_at: input.due } : {}),
            ...(input.start ? { start_at: input.start } : {}),
          };
    try {
      await post<Item>('/items', body);
      if (opts.refresh !== false) await this.refreshDetail();
    } catch (e) {
      this.flash(e instanceof Error ? e.message : String(e));
    }
  }

  async comment(itemId: string, body: string): Promise<boolean> {
    try {
      await post(`/items/${itemId}/comments`, { body_md: body });
      await this.refreshDetail();
      return true;
    } catch (e) {
      this.flash(e instanceof Error ? e.message : String(e));
      return false;
    }
  }

  async archive(itemId: string) {
    try {
      const item = await post<Item>(`/items/${itemId}/archive`);
      this.storeItem(item);
      if (this.openId === itemId) this.close();
      this.#remember(
        `Put away “${item.title}”`,
        async () => {
          this.storeItem(await post<Item>(`/items/${itemId}/unarchive`));
        },
        true,
        LEAVES.putAway,
      );
    } catch (e) {
      this.flash(e instanceof Error ? e.message : String(e));
    }
  }

  /** Move to the trash (with its subtasks); the toast's Undo restores it. */
  async trash(itemId: string) {
    try {
      const item = await post<Item>(`/items/${itemId}/trash`);
      this.storeItem(item);
      if (this.openId === itemId) this.close();
      this.#remember(
        `Moved “${item.title}” to the trash`,
        async () => {
          this.storeItem(await post<Item>(`/items/${itemId}/restore`));
        },
        true,
        LEAVES.trash,
      );
    } catch (e) {
      this.flash(e instanceof Error ? e.message : String(e));
    }
  }

  /** Move many to the trash in one call (bulk `trash`); the toast's Undo restores them all. */
  async trashMany(ids: string[]): Promise<boolean> {
    const send = async (trash: boolean) => {
      for (let i = 0; i < ids.length; i += 500) {
        const out = await post<Item[]>('/items/bulk', { ids: ids.slice(i, i + 500), changes: { trash } });
        for (const item of out) this.storeItem(item);
      }
    };
    try {
      await send(true);
      if (this.openId && ids.includes(this.openId)) this.close();
      const n = ids.length;
      this.#remember(`Moved ${n} task${n === 1 ? '' : 's'} to the trash`, () => send(false), true, LEAVES.trash);
      return true;
    } catch (e) {
      this.flash(e instanceof Error ? e.message : String(e));
      return false;
    }
  }

  /** Take an item out of the trash. Returns it (null when refused, with a toast). */
  async restore(itemId: string): Promise<Item | null> {
    const item = await this.attempt(() => post<Item>(`/items/${itemId}/restore`));
    if (item) {
      this.storeItem(item);
      if (this.openId === itemId) await this.refreshDetail();
    }
    return item ?? null;
  }

  // --- undo -----------------------------------------------------------------------------------
  // Each successful change the board makes pushes how to put it back. Ctrl/Cmd+Z pops the last;
  // a toast's Undo button runs (and removes) its own entry. A revert is not itself remembered.

  #undo: { label: string; run: () => Promise<unknown> }[] = [];
  #undoing = false;
  #aiReceiptUndo: { itemId: string; entry: { label: string; run: () => Promise<unknown> } } | null = null;
  /** The item as it was before an optimistic local edit, so the revert sees the old values. */
  #pre = new Map<string, Item>();
  /** In-flight optimistic agent-flag clears, keyed by item id so stale failures cannot clobber newer state. */
  #clearingAgent = new Map<string, symbol>();
  /** How many changes can be undone (shown in the shortcuts sheet and the palette). */
  undoDepth = $state(0);

  #stash(id: string) {
    const item = this.items[id];
    if (item && !this.#pre.has(id)) this.#pre.set(id, $state.snapshot(item) as Item);
  }

  #undoEntry(entry: { label: string; run: () => Promise<unknown> }) {
    const i = this.#undo.indexOf(entry);
    if (i >= 0) {
      this.#undo.splice(i, 1);
      this.undoDepth = this.#undo.length;
      void this.#run(entry);
    }
  }

  /** `say`: what the change does, one sentence after the label in the toast (lib/words.ts
   * LEAVES); the undo history keeps the bare label. */
  #remember(label: string, run: () => Promise<unknown>, toast = false, say = '') {
    if (this.#undoing) return null;
    const entry = { label, run };
    this.#undo.push(entry);
    if (this.#undo.length > 50) this.#undo.shift();
    this.undoDepth = this.#undo.length;
    if (toast) {
      this.flash(say ? `${label}. ${say}` : label, {
        label: 'Undo',
        run: () => this.#undoEntry(entry),
      });
    }
    return entry;
  }

  /** Undo the specific item created by the currently visible AI receipt, even after later edits. */
  undoAiReceipt() {
    const cur = this.aiReceipt;
    this.dismissAiReceipt();
    if (cur && this.#aiReceiptUndo?.itemId === cur.itemId) {
      const { entry } = this.#aiReceiptUndo;
      this.#aiReceiptUndo = null;
      this.#undoEntry(entry);
    }
  }

  async #run(entry: { label: string; run: () => Promise<unknown> }) {
    this.#undoing = true;
    try {
      await entry.run();
      this.flash(`Undone: ${entry.label}`);
    } catch (e) {
      this.flash(`Could not undo: ${e instanceof Error ? e.message : String(e)}`);
    } finally {
      this.#undoing = false;
    }
  }

  async #revert(backs: [string, Record<string, unknown>][]) {
    for (const g of groupReverts(backs)) {
      const out = await post<Item[]>('/items/bulk', { ids: g.ids, changes: g.changes });
      for (const item of out) this.storeItem(item);
    }
    if (this.openId && backs.some(([id]) => id === this.openId)) await this.refreshDetail();
  }

  /** The history belongs to the account that made the changes: signing out drops it, so the
   * next sign-in on this page can never replay another account's revert. */
  override signOut() {
    this.#undo = [];
    this.#aiReceiptUndo = null;
    this.#pre.clear();
    this.#clearingAgent.clear();
    this.undoDepth = 0;
    super.signOut();
  }

  /** Ctrl/Cmd+Z: put back the last change made from this board. */
  async undoLast() {
    const entry = this.#undo.pop();
    this.undoDepth = this.#undo.length;
    if (!entry) return this.flash('Nothing to undo');
    await this.#run(entry);
  }

  // --- optimistic edits, drops and bulk ---------------------------------------------------

  /** Show a change at once; put the old values back if Slate refuses it. */
  async #optimistic(id: string, local: Partial<Item>, send: () => Promise<boolean>) {
    const item = this.items[id];
    if (!item) return false;
    const before = Object.fromEntries(
      Object.keys(local).map((k) => [k, $state.snapshot((item as unknown as Record<string, unknown>)[k])]),
    ) as Partial<Item>;
    this.#stash(id);
    Object.assign(item, local);
    this.sync(id);
    const ok = await send();
    this.#pre.delete(id);
    if (!ok && this.items[id]) {
      Object.assign(this.items[id], before);
      this.sync(id);
    }
    return ok;
  }

  /** Manual order after a drag (lib/slots.ts): one PATCH for one write, else one atomic batch.
   * Shown at once; put back if Slate refuses. */
  async reposition(moves: { id: string; position: number }[]) {
    if (this.selection.kind === 'list') {
      const listId = this.selection.id;
      // A batch that names a card brought in from another list was worked out across two lists'
      // orders: write none of it.
      if (moves.some(({ id }) => this.items[id]?.list_id !== listId)) return true;
    }
    if (!moves.length) return true;
    if (moves.length === 1) {
      const [m] = moves;
      return this.#optimistic(m.id, { position: m.position }, () => this.update(m.id, { position: m.position }));
    }
    const before = moves.map((m) => [m.id, this.items[m.id]?.position] as const);
    for (const m of moves) {
      if (!this.items[m.id]) continue;
      this.items[m.id].position = m.position;
      this.sync(m.id);
    }
    try {
      for (let i = 0; i < moves.length; i += 100) {
        const ops = moves.slice(i, i + 100).map((m) => ({
          tool: 'item',
          action: 'update',
          params: { id: m.id, position: m.position },
        }));
        await post('/batch', { ops });
      }
      return true;
    } catch (e) {
      for (const [id, pos] of before) {
        if (!this.items[id] || pos === undefined) continue;
        this.items[id].position = pos;
        this.sync(id);
      }
      this.flash(e instanceof Error ? e.message : String(e));
      return false;
    }
  }

  /** Drop a card on a group: what that means depends on what the view groups by. */
  /** `from` is the key of the group the card was dragged out of (a tag column swaps that tag). */
  async applyDrop(id: string, drop: Drop, from?: string): Promise<unknown> {
    const item = this.items[id];
    if (!item || !drop) return;
    switch (drop.kind) {
      case 'status':
        if (this.selection.kind === 'list' && item.list_id !== this.selection.id) {
          if ((item.status?.kind ?? 'open') === drop.status.kind) return;
          return this.applyDrop(id, { kind: 'status_kind', value: drop.status.kind });
        }
        return this.moveToStatus(id, drop.status);
      case 'status_kind': {
        if (item.status?.kind === drop.value) return;
        const status = statusOfKind(this.lists[item.list_id], drop.value);
        if (!status) {
          return this.flash(`${this.lists[item.list_id]?.name ?? 'That list'} has no ${drop.value} status`);
        }
        return this.moveToStatus(id, status);
      }
      case 'due':
        return this.reschedule(id, drop.day);
      case 'priority':
        if (item.priority === drop.value) return;
        await this.#optimistic(id, { priority: drop.value }, () => this.update(id, { priority: drop.value }));
        return;
      case 'assignee': {
        const handles = drop.handle ? [drop.handle] : [];
        if (item.assignees.map((a) => a.handle).join() === handles.join()) return;
        const who = Object.values(this.accounts).filter((a) => handles.includes(a.handle));
        await this.#optimistic(id, { assignees: who }, () => this.update(id, { assignees: handles }));
        return;
      }
      case 'list': {
        if (item.list_id === drop.listId) return;
        await this.#optimistic(id, { list_id: drop.listId }, () => this.bulk([id], { list_id: drop.listId }));
        return;
      }
      case 'tag': {
        const tags = item.tags.filter((t) => t !== from && t !== drop.tag);
        if (drop.tag) tags.push(drop.tag);
        if (tags.join() === item.tags.join()) return;
        await this.#optimistic(id, { tags }, () => this.update(id, { tags }));
        return;
      }
      case 'section': {
        if (this.lists[item.list_id]?.section_id === drop.sectionId) return;
        const lists = this.listsOf(drop.sectionId);
        const name = this.sections.find((s) => s.id === drop.sectionId)?.name ?? 'That section';
        if (lists.length !== 1) {
          return this.flash(
            lists.length
              ? `${name} has ${lists.length} lists. Group by List to pick which one.`
              : `${name} has no list to move it into.`,
          );
        }
        return this.applyDrop(id, { kind: 'list', listId: lists[0].id });
      }
      case 'done':
        if (item.status?.kind !== 'done' && item.status?.kind !== 'cancelled') await this.toggleComplete(id);
        return;
    }
  }

  /** What a new card typed into a column gets from that column (ClickUp's "+ Add Task"). */
  columnDefaults(drop: Drop, listId: string): Record<string, unknown> {
    if (!drop) return {};
    switch (drop.kind) {
      case 'status':
        return this.lists[listId]?.statuses.some((s) => s.id === drop.status.id) ? { status: drop.status.id } : {};
      case 'status_kind': {
        const status = statusOfKind(this.lists[listId], drop.value);
        return status ? { status: status.id } : {};
      }
      case 'due':
        return drop.day ? { due_at: drop.day } : {}; // a bare date: date-only
      case 'priority':
        return drop.value ? { priority: drop.value } : {};
      case 'assignee':
        return drop.handle ? { assignees: [drop.handle] } : {};
      case 'tag':
        return drop.tag ? { tags: [drop.tag] } : {};
      default:
        return {};
    }
  }

  /** Move to a workspace day keeping the time of day, or keeping it date-only; null clears. */
  async reschedule(id: string, day: string | null) {
    const item = this.items[id];
    if (!item) return;
    const dateOnly = !item.due_at || !!item.due_date_only;
    const due = day ? onDay(day, dateOnly ? null : item.due_at) : null;
    if (due === item.due_at) return;
    const wire = day && dateOnly ? day : due; // a bare date stays date-only on the server
    await this.#optimistic(id, { due_at: due, due_date_only: !!day && dateOnly }, () =>
      this.update(id, { due_at: wire }),
    );
  }

  /** Set or clear a card's due date + optional time ("YYYY-MM-DD", "YYYY-MM-DDTHH:MM", or null). */
  async setDue(id: string, when: string | null) {
    const item = this.items[id];
    if (!item) return;
    if (!when) return this.reschedule(id, null);
    const match = /^(\d{4}-\d{2}-\d{2})(?:T(\d{2}):(\d{2}))?$/.exec(when);
    if (!match) return;
    const [, day, hh, mm] = match;
    const dateOnly = hh === undefined;
    const due = dateOnly
      ? workspaceInstant(day).toISOString()
      : workspaceInstant(day, Number(hh), Number(mm)).toISOString();
    if (due === item.due_at && dateOnly === !!item.due_date_only) return;
    await this.#optimistic(id, { due_at: due, due_date_only: dateOnly }, () =>
      this.update(id, { due_at: when }),
    );
  }

  /** Swipe left on a row: due tomorrow (keeping its time of day), with Undo. */
  async snooze(id: string) {
    const item = this.items[id];
    if (!item) return;
    const day = quickDays(this.now).tomorrow;
    if (item.due_at && dayOf(item.due_at) === day) return this.flash(`“${item.title}” is already due tomorrow`);
    const prev = this.#undo.at(-1);
    await this.reschedule(id, day);
    const entry = this.#undo.at(-1) !== prev ? this.#undo.at(-1) : undefined;
    const now = this.items[id]?.due_at;
    if (now && dayOf(now) === day) {
      this.flash(`Snoozed “${item.title}” to tomorrow`, {
        label: 'Undo',
        run: () => {
          if (entry) this.#undoEntry(entry);
        },
      });
    }
  }

  async setPriority(id: string, priority: Item['priority']) {
    await this.#optimistic(id, { priority }, () => this.update(id, { priority }));
  }

  /** The circle on a card: to the list's first done status, or back again. */
  async toggleComplete(id: string) {
    const item = this.items[id] ?? (this.detail?.id === id ? this.detail : undefined);
    const list = item && this.lists[item.list_id];
    if (!item || !list) return;
    const closed = isClosed(item);
    const target = closed ? reopenStatus(list) : statusOfKind(list, 'done');
    if (!target) return this.flash(`${list.name} has no ${closed ? 'open' : 'done'} status`);
    const before = item.status;
    const prev = this.#undo.at(-1);
    await this.moveToStatus(id, target);
    const entry = this.#undo.at(-1) !== prev ? this.#undo.at(-1) : undefined;
    if (!closed && before && this.items[id]?.status?.id === target.id) {
      this.flash(`Completed “${item.title}”. ${LEAVES.complete}`, {
        label: 'Undo',
        run: () => {
          if (entry) this.#undoEntry(entry);
          else void this.moveToStatus(id, before);
        },
      });
    }
  }

  /** POST /items/bulk in chunks of 500 (the server's cap). */
  async bulk(ids: string[], changes: Record<string, unknown>): Promise<boolean> {
    const backs: [string, Record<string, unknown>][] = [];
    for (const id of ids) {
      const pre = this.#pre.get(id) ?? (this.items[id] ? ($state.snapshot(this.items[id]) as Item) : null);
      const back = pre && revertPatch(pre, changes);
      if (back) backs.push([id, back]);
    }
    try {
      for (let i = 0; i < ids.length; i += 500) {
        const out = await post<Item[]>('/items/bulk', { ids: ids.slice(i, i + 500), changes });
        for (const item of out) this.storeItem(item);
      }
      if (
        this.openId &&
        ids.includes(this.openId) &&
        ('status' in changes || 'status_kind' in changes) &&
        this.items[this.openId] &&
        isClosed(this.items[this.openId])
      ) {
        this.close();
      }
      if (backs.length === ids.length) {
        const label = changeLabel(changes, ids.length);
        const say = changes.archive === true ? LEAVES.putAway : '';
        this.#remember(label, () => this.#revert(backs), ids.length > 1 || 'list_id' in changes || !!say, say);
      }
      return true;
    } catch (e) {
      this.flash(e instanceof Error ? e.message : String(e));
      return false;
    }
  }

  /** List columns name an exact status for local cards and a kind for cards from other lists. */
  async bulkStatus(ids: string[], status: Status) {
    const scope = this.selection;
    if (scope.kind !== 'list') return;
    const own: string[] = [];
    const other: string[] = [];
    for (const id of ids) {
      const item = this.items[id];
      if (item) (item.list_id === scope.id ? own : other).push(id);
    }
    if (own.length && !(await this.bulk(own, { status: status.id }))) return;
    if (other.length) await this.bulkKind(other, status.kind);
  }

  /** Status kind across lists: one bulk call; the server gives each item its own list's status
   *  of that kind, all or nothing. Lists without that kind are left out up front. */
  async bulkKind(ids: string[], kind: Status['kind']) {
    const send: string[] = [];
    const missing = new Set<string>();
    for (const id of ids) {
      const it = this.items[id];
      if (!it) continue;
      if (statusOfKind(this.lists[it.list_id], kind)) send.push(id);
      else missing.add(this.lists[it.list_id]?.name ?? it.list_id);
    }
    if (send.length) await this.bulk(send, { status_kind: kind });
    if (missing.size) this.flash(`No ${kind} status in ${[...missing].join(', ')}; those were left alone`);
  }

  /** Move to another list (keeps a status of the same kind there). */
  async moveItem(id: string, listId: string) {
    const pre = this.items[id] ? ($state.snapshot(this.items[id]) as Item) : null;
    const moved = await this.attempt(() =>
      post<Item[]>('/items/bulk', { ids: [id], changes: { list_id: listId } }),
    );
    if (moved) {
      for (const i of moved) this.storeItem(i);
      if (this.openId === id) await this.refreshDetail();
      if (pre) {
        const back: Record<string, unknown> = { list_id: pre.list_id };
        if (pre.status) back.status = pre.status.id;
        this.#remember(`Moved “${pre.title}” to ${this.lists[listId]?.name ?? 'another list'}`, () => this.#revert([[id, back]]), true);
      }
    }
  }

  async unarchive(id: string) {
    const item = await this.attempt(() => post<Item>(`/items/${id}/unarchive`));
    if (item) {
      this.storeItem(item);
      if (this.openId === id) await this.refreshDetail();
    }
  }

  /** Add or remove a dependency, from `itemId`'s side. Both items are refreshed. */
  async link(itemId: string, kind: LinkKind, otherId: string, add = true) {
    const path = `/items/${itemId}/links`;
    const ok = await this.attempt(() =>
      add
        ? post(path, { kind, item_id: otherId })
        : api('DELETE', `${path}?${new URLSearchParams({ kind, other: otherId })}`),
    );
    if (ok === null) return;
    await this.refetchItems([itemId, otherId]);
    if (this.openId === itemId || this.openId === otherId) await this.refreshDetail();
  }
}
