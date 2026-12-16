// Item writes. Each one is a REST call; most show at once and put the old values back if
// Slate refuses (optimistic), and each successful one can be undone from this board.

import { api, apiMeta, cursorOf, patch, post } from '../api';
import { describeRrule } from '../format';
import { type QuickAdd, workspaceDay } from '../quickadd';
import { changeLabel, groupReverts, revertPatch } from '../undo';
import { LEAVES } from '../words';
import type { Item, LinkKind, List, SlateEvent, Status } from '../types';
import { dayOf, isClosed, onDay, quickDays, reopenStatus, statusOfKind, workspaceInstant, type Drop } from '../views';
import { BoardStream } from './stream.svelte';

function fieldsForPatch(changes: Record<string, unknown>): string[] {
  const out = new Set<string>();
  for (const key of Object.keys(changes)) {
    if (key === 'status') {
      out.add('status');
      out.add('completed_at');
      out.add('stalled');
    } else if (key === 'due_at') {
      out.add('due_at');
      out.add('due_date_only');
      out.add('later');
    } else if (key === 'start_at') {
      out.add('start_at');
      out.add('later');
    } else if (key === 'waiting_on') {
      out.add('waiting_on_account_id');
      out.add('ask');
    } else {
      out.add(key);
    }
  }
  return [...out];
}

function fieldsForEvent(ev: SlateEvent): string[] {
  if (ev.type === 'item.status_changed') return ['status', 'completed_at', 'stalled'];
  if (ev.type === 'item.assigned') return ['assignees'];
  if (ev.type === 'item.reported') return ['agent', 'standing', 'waiting_on_account_id', 'ask'];
  if (ev.type === 'item.moved') return ['list_id', 'status'];
  if (ev.type === 'item.archived' || ev.type === 'item.unarchived') return ['archived_at'];
  if (ev.type === 'item.trashed' || ev.type === 'item.restored') return ['trashed_at', 'archived_at'];
  if (ev.type === 'item.unparked') return ['parked_until', 'parked_note'];
  if (ev.field === 'due_at') return ['due_at', 'due_date_only', 'later'];
  if (ev.field === 'start_at') return ['start_at', 'later'];
  if (ev.field === 'waiting_on_account_id') return ['waiting_on_account_id', 'ask'];
  return ev.field ? [ev.field] : [];
}

export class BoardItems extends BoardStream {
  // Per-item committed server copies and per-field optimistic overlays, plus write sequence
  // tracking so reversed responses or failed drags never clobber newer committed edits.
  #committed = new Map<string, Item>();
  #pending = new Map<string, Map<string, { token: symbol; value: unknown }>>();
  #writeSeq = 0;
  #fieldSeq = new Map<string, Map<string, number>>();
  #itemEventId = new Map<string, string>();

  #bumpFieldSeq(id: string, fields: string[]): number {
    const seq = ++this.#writeSeq;
    let map = this.#fieldSeq.get(id);
    if (!map) {
      map = new Map();
      this.#fieldSeq.set(id, map);
    }
    for (const f of fields) map.set(f, seq);
    return seq;
  }

  #projectPending(id: string) {
    const base = this.#committed.get(id);
    if (!base) return;
    const merged = structuredClone(base) as unknown as Record<string, unknown>;
    const pending = this.#pending.get(id);
    if (pending) {
      for (const [k, entry] of pending) merged[k] = structuredClone(entry.value);
    }
    this.items[id] = merged as unknown as Item;
    this.sync(id);
  }

  #beginPending(id: string, local: Partial<Item>): symbol | null {
    const item = this.items[id];
    if (!item) return null;
    if (!this.#committed.has(id)) {
      this.#committed.set(id, $state.snapshot(item) as Item);
    }
    const token = Symbol();
    let fields = this.#pending.get(id);
    if (!fields) {
      fields = new Map();
      this.#pending.set(id, fields);
    }
    for (const [k, v] of Object.entries(local)) {
      fields.set(k, { token, value: structuredClone($state.snapshot(v)) });
    }
    this.#projectPending(id);
    return token;
  }

  #endPending(id: string, fields: string[], token: symbol) {
    const map = this.#pending.get(id);
    if (!map) return;
    for (const k of fields) {
      if (map.get(k)?.token === token) map.delete(k);
    }
    if (map.size === 0) {
      this.#pending.delete(id);
      const base = this.#committed.get(id);
      this.#committed.delete(id);
      if (base && this.items[id]) {
        this.items[id] = structuredClone(base);
        this.sync(id);
      }
    } else {
      this.#projectPending(id);
    }
  }

  protected override storeItem(item: Item) {
    if (this.#pending.has(item.id)) {
      this.#committed.set(item.id, structuredClone(item));
      this.#projectPending(item.id);
      for (const a of item.assignees) this.accounts[a.id] ??= a;
      return;
    }
    super.storeItem(item);
  }

  protected override removeServerItem(id: string) {
    this.#pending.delete(id);
    this.#committed.delete(id);
    super.removeServerItem(id);
  }

  protected override beforeItemEvent(id: string) {
    const base = this.#committed.get(id);
    if (base) this.items[id] = structuredClone(base);
  }

  protected override afterItemEvent(id: string, ev: SlateEvent) {
    if (ev.id) {
      const prev = this.#itemEventId.get(id);
      if (!prev || ev.id > prev) this.#itemEventId.set(id, ev.id);
    }
    const touched = fieldsForEvent(ev);
    if (touched.length) this.#bumpFieldSeq(id, touched);
    const pending = this.#pending.get(id);
    if (!pending) return;
    if (!this.items[id]) {
      this.#pending.delete(id);
      this.#committed.delete(id);
      return;
    }
    // A newer committed server event for a field supersedes an older local pending overlay on
    // that field so concurrent tab/agent updates show immediately and failed writes cannot revert them.
    for (const f of touched) pending.delete(f);
    const committed = $state.snapshot(this.items[id]) as Item;
    if (pending.size === 0) {
      this.#pending.delete(id);
      this.#committed.delete(id);
      return;
    }
    this.#committed.set(id, committed);
    this.#projectPending(id);
  }

  protected override reapplyPendingAll() {
    for (const id of [...this.#pending.keys()]) {
      if (!this.items[id]) {
        this.#pending.delete(id);
        this.#committed.delete(id);
        continue;
      }
      this.#committed.set(id, $state.snapshot(this.items[id]) as Item);
      this.#projectPending(id);
    }
  }

  protected override reapplyPendingFor(ids: string[]) {
    for (const id of ids) {
      if (!this.#pending.has(id)) continue;
      if (!this.items[id]) {
        this.#pending.delete(id);
        this.#committed.delete(id);
        continue;
      }
      this.#committed.set(id, $state.snapshot(this.items[id]) as Item);
      this.#projectPending(id);
    }
  }

  #mergePatchResult(saved: Item, seq: number, respCursor: string) {
    const id = saved.id;
    const lastEv = this.#itemEventId.get(id);
    if (respCursor && lastEv && lastEv > respCursor) return;
    const base =
      this.#committed.get(id) ?? (this.items[id] ? ($state.snapshot(this.items[id]) as Item) : null);
    if (!base) {
      this.storeItem(saved);
      return;
    }
    const seqMap = this.#fieldSeq.get(id);
    const merged = structuredClone(base) as unknown as Record<string, unknown>;
    const incoming = saved as unknown as Record<string, unknown>;
    for (const k of Object.keys(incoming)) {
      if ((seqMap?.get(k) ?? 0) > seq) continue;
      merged[k] = structuredClone(incoming[k]);
    }
    this.storeItem(merged as unknown as Item);
  }

  async update(id: string, changes: Record<string, unknown>): Promise<boolean> {
    const base = this.#committed.get(id) ?? this.items[id];
    const pre = this.#pre.get(id) ?? (base ? ($state.snapshot(base) as Item) : null);
    this.#pre.delete(id);
    const path = `/items/${id}`;
    const seq = this.#bumpFieldSeq(id, fieldsForPatch(changes));
    try {
      const saved = await patch<Item>(path, changes);
      this.#mergePatchResult(saved, seq, typeof cursorOf === 'function' ? cursorOf('PATCH', path) : '');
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
    if (!this.items[id]) {
      await this.update(id, { status: status.id });
      return;
    }
    await this.#optimistic(id, { status: { ...status } }, () => this.update(id, { status: status.id }));
  }

  /** Dismiss an agent's "Ready for review" or blocked flag at once; put it back if Slate refuses. */
  async clearAgentFlag(id: string): Promise<boolean> {
    const item = this.items[id];
    const token = item?.agent ? this.#beginPending(id, { agent: null }) : null;
    const seq = this.#bumpFieldSeq(id, ['agent']);
    try {
      await post(`/items/${id}/report`, { state: 'idle', comment: false });
      const committed = this.#committed.get(id);
      if (committed && (this.#fieldSeq.get(id)?.get('agent') ?? 0) <= seq) {
        committed.agent = null;
      }
      if (token) this.#endPending(id, ['agent'], token);
      void this.refreshDetail();
      return true;
    } catch (e) {
      if (token) this.#endPending(id, ['agent'], token);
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
    if (q.assignees.length) body.assignees = q.assignees;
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
        await post('/recurrences', rule);
        this.flash(`Added: repeats ${describeRrule(q.rrule)}`);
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

  async addSubtask(parentId: string, title: string) {
    try {
      await post<Item>('/items', { parent_id: parentId, title });
      await this.refreshDetail();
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
  /** How many changes can be undone (shown in the shortcuts sheet and the palette). */
  undoDepth = $state(0);

  #stash(id: string) {
    const base = this.#committed.get(id) ?? this.items[id];
    if (base && !this.#pre.has(id)) this.#pre.set(id, $state.snapshot(base) as Item);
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
    this.#committed.clear();
    this.#pending.clear();
    this.#fieldSeq.clear();
    this.#itemEventId.clear();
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

  /** Show a change at once in the per-field pending layer; drop it if Slate refuses so committed
   * edits from other tabs or newer writes are never overwritten. */
  async #optimistic(id: string, local: Partial<Item>, send: () => Promise<boolean>) {
    if (!this.items[id]) return false;
    this.#stash(id);
    const keys = Object.keys(local);
    const token = this.#beginPending(id, local);
    const seq = this.#bumpFieldSeq(id, keys);
    let ok = false;
    try {
      ok = await send();
      if (ok) {
        const committed = this.#committed.get(id) as unknown as Record<string, unknown> | undefined;
        const seqMap = this.#fieldSeq.get(id);
        if (committed) {
          for (const [k, v] of Object.entries(local)) {
            if ((seqMap?.get(k) ?? 0) <= seq) committed[k] = structuredClone($state.snapshot(v));
          }
        }
      }
      return ok;
    } finally {
      this.#pre.delete(id);
      if (token) this.#endPending(id, keys, token);
    }
  }

  /** Manual order after a drag (lib/slots.ts): one PATCH for one write, else one atomic batch.
   * Shown at once in the pending layer; on partial multi-batch failure, refetches and reports. */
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
    const tokens: [string, symbol][] = [];
    const seqs = new Map<string, number>();
    for (const m of moves) {
      if (!this.items[m.id]) continue;
      seqs.set(m.id, this.#bumpFieldSeq(m.id, ['position']));
      const token = this.#beginPending(m.id, { position: m.position });
      if (token) tokens.push([m.id, token]);
    }
    let applied = 0;
    try {
      for (let i = 0; i < moves.length; i += 100) {
        const chunk = moves.slice(i, i + 100);
        const ops = chunk.map((m) => ({
          tool: 'item',
          action: 'update',
          params: { id: m.id, position: m.position },
        }));
        await post('/batch', { ops });
        for (const m of chunk) {
          const committed = this.#committed.get(m.id);
          const seq = seqs.get(m.id) ?? 0;
          if (committed && (this.#fieldSeq.get(m.id)?.get('position') ?? 0) <= seq) {
            committed.position = m.position;
          }
        }
        applied += chunk.length;
      }
      return true;
    } catch (e) {
      const detail = e instanceof Error ? e.message : String(e);
      if (applied > 0) {
        void this.refetchItems(moves.map((m) => m.id));
        this.flash(`Partially reordered (${applied} of ${moves.length} saved); refreshing: ${detail}`);
      } else {
        this.flash(detail);
      }
      return false;
    } finally {
      for (const [id, token] of tokens) this.#endPending(id, ['position'], token);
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
