// The board's data: every `$state` field the components read, the plain mirror of the
// items, and the reads derived from them (counts, "needs you", who can be picked, what
// this token may do). The other layers in this folder add behaviour on top; `board` in
// lib/store.svelte.ts is the one instance of the whole chain.
//
// Lists of many items (the views engine, counts) read `plainItems` instead of `items`:
// plain copies kept in step by `sync`, which every write to `items` must call (proxy
// reads cost ~10x at 3,000 items).

import { agents } from '../agents.svelte';
import { ApiError } from '../api';
import { withStorage } from '../storage';
import { scheduleTimezone, whenDay, workspaceTimezone } from '../timezone';
import { SvelteSet } from 'svelte/reactivity';
import { hiddenAsFinished, isOpen, isParked } from '../format';
import { attention, byList, needOf, projectAttention, type Attention, type Need, type ProjectNeed } from '../attention';
import { workspaceDay } from '../quickadd';
import { workingItems } from '../pickup';
import { listLevel, mayDirect } from '../permissions';
import { applyEvent } from '../reducer';
import { safeColor } from '../mdcore';
import type { CommentDot } from '../commentdots';
import type {
  Level,
  Account,
  Favorite,
  Item,
  ItemDetail,
  List,
  Me,
  Recurrence,
  SavedView,
  Section,
  SlateEvent,
  Tag,
} from '../types';
import { repeats, type Scope, type ViewConfig } from '../views';

export const TOKEN_KEY = 'slate.token';
const MAX_APPLIED_EVENTS = 4000;

/** Deep-clone plain values and unwrap any Svelte 5 `$state` proxies safely. */
function cloneVal<T>(value: T): T {
  const snap = $state.snapshot(value);
  return (snap === undefined || typeof snap !== 'object' || snap === null
    ? snap
    : structuredClone(snap)) as T;
}

export interface StoreItemOptions {
  cursor?: string | null;
  sentAtSeq?: number;
  writeSeq?: number;
  writtenFields?: string[];
}

/** Where the board is looking: everything, one section or one list (a view's scope). */
export type Selection = Scope;
export type Conn = 'connecting' | 'live' | 'reconnecting';

/** The view in use: a saved one, or the scope's built-in default before anything is saved. */
export interface ActiveView {
  /** Saved view id, or `default:<scope>`. Drafts are kept under this key. */
  key: string;
  saved: SavedView | null;
  name: string;
  config: ViewConfig;
  dirty: boolean;
}

export function scopeKey(s: Scope): string {
  return s.kind === 'everything' ? 'everything' : `${s.kind}:${s.id}`;
}

export interface AiReceipt {
  itemId: string;
  title: string;
  listId: string;
  fallback: boolean;
}

export class BoardState {
  token = $state<string | null>(withStorage((storage) => storage.getItem(TOKEN_KEY)));
  me = $state<Me | null>(null);
  /** True once the SSE stream is open and GET /me has resolved for the active session. */
  authenticated = $state(false);
  ready = $state(false);
  /** Only the open tasks are here yet, without descriptions: no count, search or empty page that
   * reads the rest is final (docs/board.md "Open tasks first"). */
  partial = $state(false);
  /** The last try for the rest failed; another follows. */
  restLate = $state(false);
  /** The first load is not done and nothing has arrived for a while: "Can't reach Slate". */
  stalled = $state(false);
  sections = $state<Section[]>([]);
  lists = $state<Record<string, List>>({});
  items = $state<Record<string, Item>>({});
  accounts = $state<Record<string, Account>>({});
  recurrences = $state<Record<string, Recurrence>>({});
  detail = $state<ItemDetail | null>(null);
  openId = $state<string | null>(null);
  conn = $state<Conn>('connecting');
  /** The browser's own idea of the network (navigator.onLine), for the offline banner. */
  online = $state(typeof navigator === 'undefined' ? true : navigator.onLine !== false);
  lastEventId = $state('');
  now = $state(new Date());
  selection = $state<Selection>({ kind: 'everything' });
  /** The view picked in the URL; null means the scope's first view. */
  viewId = $state<string | null>(null);
  views = $state<Record<string, SavedView>>({});
  /** Your pinned lists, sections, views and items, in bar order. */
  favorites = $state<Favorite[]>([]);
  /** Toolbar search: narrows whatever view is showing, never saved. */
  q = $state('');
  selected = new SvelteSet<string>();
  /** The card under the pointer or keyboard focus: `x` selects it. */
  focusId = $state<string | null>(null);
  /** Bumped whenever an item changes: what readers of `plainItems` depend on. */
  rev = $state(0);
  /** Run requests observed in this tab. Due tasks can also show waiting on a fresh load;
   * neither is proof of runner receipt. Reports supersede requests. */
  runRequested = $state<Record<string, number>>({});
  /** Comment dots for this account: item id -> agent | human | mention (lib/commentdots.ts). */
  commentDots = $state<Record<string, CommentDot>>({});
  workingByAgent = $derived(workingItems(this.plainItems, this.now));
  toast = $state<string | null>(null);
  toastAction = $state<{ label: string; run: () => void } | null>(null);
  /** The toast on screen reports a failure or a refusal: red, with the warning icon. */
  toastFailed = $state(false);
  aiReceipt = $state<AiReceipt | null>(null);
  /** AI adds sent and not yet answered: the AI button says it is working while this is above 0. */
  aiWorking = $state(0);

  // A plain (non-proxy) copy of every item, kept in step with `items` by #sync. The views engine
  // and the cards read these: reading 3,000 items through Svelte proxies costs ~10x more.
  #plain = new Map<string, Item>();
  #toastTimer: ReturnType<typeof setTimeout> | undefined;
  #receiptTimer: ReturnType<typeof setTimeout> | undefined;

  // Convergence state: server DB generation, recent applied SSE log for post-snapshot replay,
  // per-item highest snapshot cursor, and isolated per-field pending optimistic mutations.
  protected dbGeneration = '';
  protected appliedEventSeq = 0;
  protected appliedEvents: { seq: number; ev: SlateEvent }[] = [];
  protected itemCursors = new Map<string, string>();
  protected nextWriteSeq = 0;
  protected fieldWriteSeq = new Map<string, Map<string, number>>();
  protected latestCommentGen = new Map<string, number>();
  #pending = new Map<string, Map<string, { token: symbol; value: unknown }>>();
  #committed = new Map<string, Map<string, { value: unknown; updated: boolean }>>();

  showAiReceipt(receipt: AiReceipt, ms = 7500) {
    this.aiReceipt = receipt;
    clearTimeout(this.#receiptTimer);
    this.#receiptTimer = setTimeout(() => {
      if (this.aiReceipt?.itemId === receipt.itemId) this.aiReceipt = null;
    }, ms);
  }

  holdAiReceipt() {
    clearTimeout(this.#receiptTimer);
  }

  releaseAiReceipt(ms = 3500) {
    const id = this.aiReceipt?.itemId;
    if (!id) return;
    clearTimeout(this.#receiptTimer);
    this.#receiptTimer = setTimeout(() => {
      if (this.aiReceipt?.itemId === id) this.aiReceipt = null;
    }, ms);
  }

  dismissAiReceipt() {
    clearTimeout(this.#receiptTimer);
    this.aiReceipt = null;
  }

  // --- derived views ------------------------------------------------------------------------

  get sortedLists(): List[] {
    return Object.values(this.lists).sort((a, b) => a.position - b.position);
  }

  listsOf(sectionId: string): List[] {
    return this.sortedLists.filter((l) => l.section_id === sectionId);
  }

  /** Every item as a plain object; reactive through `rev`. Never mutate these. */
  get plainItems(): Item[] {
    void this.rev;
    return [...this.#plain.values()];
  }

  /** Is this list on the board? `lists` holds those not archived, in sections not archived, so a
   * card whose list is missing here was put away with it. The card itself does not say so. */
  isLiveList(listId: string): boolean {
    const list = this.lists[listId];
    return !!list && !list.archived_at;
  }

  /** The cards on the board: put away neither by themselves nor with their list or section. Any
   * page, picker or search that crosses lists starts from these, not from `plainItems`. */
  get liveItems(): Item[] {
    return this.plainItems.filter((i) => !i.archived_at && this.isLiveList(i.list_id));
  }

  /** A live list whose cards count as work: not archived, not reference. */
  #isWork = (l: List | undefined) => !!l && !l.archived_at && !l.reference;

  /** The live lists that hold work; a reference list holds material, counted nowhere as work. */
  #workLists(): Set<string> {
    return new Set(Object.values(this.lists).filter(this.#isWork).map((l) => l.id));
  }

  /** The live cards that count as work: what My Work, Needs you and every count read. */
  get workItems(): Item[] {
    const lists = this.#workLists();
    return this.plainItems.filter((i) => !i.archived_at && lists.has(i.list_id));
  }

  /** Does this card still repeat? See `repeats` in views.ts. */
  repeats(item: Pick<Item, 'recurrence_id'>): boolean {
    return repeats(item, this.recurrences);
  }

  /** Re-copy one item (or drop it) after any change to `items`. */
  protected sync(id: string | null | undefined) {
    if (!id) return;
    const it = this.items[id];
    if (it) this.#plain.set(id, $state.snapshot(it) as Item);
    else this.#plain.delete(id);
    this.rev++;
  }

  /** After a full load: `fresh` are the loaded items, never handed to `$state` (the store got
   * its own copy), so they are the plain mirror as they are. Snapshotting 20,000 proxies one by
   * one took about two seconds. */
  protected syncAll(fresh: Item[]) {
    this.#plain = new Map(fresh.map((i) => [i.id, i]));
    this.rev++;
  }

  /** Drop everything one account could see. A session that ended by itself does not reload the
   * page, and the next account to sign in on it must find none of it, an open task included. */
  protected forget() {
    this.openId = null;
    this.detail = null;
    this.items = {};
    this.partial = false;
    this.restLate = false;
    this.syncAll([]);
    this.lists = {};
    this.sections = [];
    this.accounts = {};
    this.recurrences = {};
    this.views = {};
    this.viewId = null;
    this.favorites = [];
    this.tags = [];
    this.sectionAgents = {};
    this.commentDots = {};
    this.runRequested = {};
    this.archivedSections = [];
    this.archivedLists = [];
    this.listSettingsId = null;
    this.shareTarget = null;
    this.aiReceipt = null;
    this.q = '';
  }

  /** Top-level items on a list's board: not archived, not finished before today. */
  boardItems(listId: string): Item[] {
    return this.plainItems
      .filter(
        (i) =>
          i.list_id === listId && !i.parent_id && !i.archived_at && !hiddenAsFinished(i, this.now),
      )
      .sort((a, b) => a.position - b.position || a.created_at.localeCompare(b.created_at));
  }

  // The sidebar's counts, from one pass over the items per change (not one per list per
  // render: 50 lists x 20,000 items on every live event).
  everythingScope = $state<'mine' | 'all'>('mine');
  #tallyKey = '';
  #open = new Map<string, number>();
  #overdue = 0;
  #today = 0;

  #tally() {
    void this.rev;
    const now = this.now;
    const meId = this.me?.account.id ?? '';
    const work = this.#workLists();
    const key = `${this.rev}|${now.getTime()}|${workspaceTimezone()}|${scheduleTimezone()}|${[...work].join(',')}|${this.everythingScope}|${meId}`;
    if (key === this.#tallyKey) return;
    this.#tallyKey = key;
    const today = workspaceDay(now);
    const nowIso = now.toISOString(); // stored instants are UTC ISO text: compare as text
    const open = new Map<string, number>();
    let overdue = 0;
    let due = 0;
    const personal = this.everythingScope === 'mine' && !!meId;
    for (const i of this.#plain.values()) {
      if (i.archived_at || !isOpen(i)) continue;
      if (!work.has(i.list_id) || i.later) continue;
      if (!i.parent_id) open.set(i.list_id, (open.get(i.list_id) ?? 0) + 1);
      if (isParked(i)) continue;
      if (
        personal &&
        !i.assignees.some((a) => a.id === meId) &&
        !(i.assignees.length === 0 && i.created_by === meId) &&
        i.waiting_on_account_id !== meId
      ) {
        continue;
      }
      if (i.due_at && (i.due_date_only ? whenDay(i.due_at, true) < today : i.due_at < nowIso)) overdue++;
      // Everything's badge: open, due by the end of today (workspace time),
      // scoped to the viewer's own work by default (or all workspace tasks when toggled to All).
      if (i.due_at && whenDay(i.due_at, !!i.due_date_only) <= today) due++;
    }
    this.#open = open;
    this.#overdue = overdue;
    this.#today = due;
  }

  openCount(listId: string): number {
    this.#tally();
    return this.#open.get(listId) ?? 0;
  }

  get overdueCount(): number {
    this.#tally();
    return this.#overdue;
  }

  /** Overdue and due today, for Everything's badge in the sidebar. */
  get todayCount(): number {
    this.#tally();
    return this.#today;
  }

  #attnKey = '';
  #attn: Attention[] = [];
  #attnByList = new Map<string, { n: number; top: Need }>();

  /** Open cards that wait on the viewer (lib/attention.ts): the "Needs you" badge and panels. */
  get needsMe(): Attention[] {
    void this.rev;
    const me = this.me?.account.id ?? '';
    const key = `${this.rev}|${me}|${Object.keys(this.accounts).length}|${agents.rosterPending}|${[...this.#workLists()].join(',')}`;
    if (key !== this.#attnKey) {
      this.#attnKey = key;
      this.#attn = attention(this.workItems, me, this.accounts, agents.rosterPending);
      this.#attnByList = byList(this.#attn);
    }
    return this.#attn;
  }

  /** Why this one card needs the viewer, or null: `needsMe` for a single card, so a reference or
   * archived list's card is never marked while the counts leave it out. */
  needFor(item: Item): Need | null {
    if (!this.#isWork(this.lists[item.list_id])) return null;
    return needOf(item, this.me?.account.id ?? '', this.accounts, agents.rosterPending);
  }

  /** Every surface's one Needs-you total: item needs plus project needs. */
  get needsTotal(): number {
    return this.needsMe.length + this.projectNeeds.length;
  }

  /** The sidebar's per-list "needs you" marker, or undefined. */
  needsIn(listId: string): { n: number; top: Need } | undefined {
    void this.needsMe;
    return this.#attnByList.get(listId);
  }

  /** Project sections with no computed next step that this viewer may manage. */
  get projectNeeds(): ProjectNeed[] {
    return projectAttention(this.sections, this.me?.access);
  }

  /** Accounts in use: not disabled, and not `slate`, the account Slate's own scheduler acts as. */
  get enabled(): Account[] {
    return Object.values(this.accounts).filter((a) => !a.disabled_at && a.handle !== 'slate');
  }

  /** Accounts this person can assign, mention or hand work to. The server refuses the rest. */
  get pickable(): Account[] {
    return this.enabled.filter((a) => mayDirect(this.me, a));
  }

  accountName(id: string): string | undefined {
    if (this.me?.system_account_id && id === this.me.system_account_id) return 'Slate';
    return this.accounts[id]?.display_name;
  }

  /** Agents shared on each private section (a project), from its participants. */
  sectionAgents = $state<Record<string, Account[]>>({});
  /** Person guests shared on each private section (a project), from its participants. */
  sectionGuests = $state<Record<string, Account[]>>({});

  /** Enabled person guests shared on the card's private project, sorted by name. */
  projectGuests(listId: string | undefined): Account[] {
    const sid = listId ? this.lists[listId]?.section_id : undefined;
    const shared = (sid && this.sectionGuests[sid]) || [];
    return [...shared]
      .filter((a) => !this.accounts[a.id]?.disabled_at)
      .sort((a, b) => a.display_name.localeCompare(b.display_name));
  }

  /** Handles of a card's project agents, the project's own (guest) agents first. Empty off a
   * private section. The Ask picker starts on the first one (conversation.defaultAsk). */
  projectAgents(listId: string | undefined): string[] {
    const sid = listId ? this.lists[listId]?.section_id : undefined;
    const shared = (sid && this.sectionAgents[sid]) || [];
    return [...shared]
      .filter((a) => !this.accounts[a.id]?.disabled_at)
      .sort((a, b) => Number(a.role !== 'guest') - Number(b.role !== 'guest'))
      .map((a) => a.handle);
  }

  /** This token's level on a list (null: cannot see it). The server enforces it regardless. */
  levelOn(listId: string | null | undefined): Level | null {
    return listLevel(this.me?.access, listId);
  }

  /** Integrations are for the whole workspace: guests and list-limited tokens
   * have none of them (the server's `Access.general`). */
  get canWorkspace(): boolean {
    return this.me?.access?.general ?? true;
  }

  /** Owner or admin with an unlimited token: Members page, sharing, private lists. */
  get canManage(): boolean {
    return !this.me?.access || this.me.access.manage;
  }

  /** Keep an item from the server (and name its assignees), dropping stale out-of-order snapshots,
   * replaying newer SSE events, and preserving active per-field optimistic edits. */
  protected storeItem(item: Item, opts: StoreItemOptions = {}): string[] {
    const cursor = opts.cursor || null;
    if (cursor) {
      const prev = this.itemCursors.get(item.id);
      if (prev && cursor < prev) return [];
    }

    let next = cloneVal(item);
    const existing = this.committedItem(item.id);
    if (next.latest_comment === undefined && existing?.latest_comment !== undefined) {
      next.latest_comment = cloneVal(existing.latest_comment);
    }
    if (!cursor && opts.writeSeq !== undefined) {
      let fMap = this.fieldWriteSeq.get(item.id);
      if (!fMap) {
        fMap = new Map();
        this.fieldWriteSeq.set(item.id, fMap);
      }
      const current = this.committedItem(item.id);
      if (current) {
        const nextRec = next as unknown as Record<string, unknown>;
        const curRec = current as unknown as Record<string, unknown>;
        for (const [field, appliedSeq] of fMap) {
          if (appliedSeq > opts.writeSeq) nextRec[field] = cloneVal(curRec[field]);
        }
      }
      for (const field of opts.writtenFields ?? []) {
        if ((fMap.get(field) ?? 0) < opts.writeSeq) fMap.set(field, opts.writeSeq);
      }
    }

    const after = this.eventsAfter(cursor, opts.sentAtSeq);
    const refetch: string[] = [];
    if (after.length) {
      const tempItems: Record<string, Item> = { [item.id]: next };
      for (const ev of after) {
        const snap = (ev.after ?? ev.before) as { parent_id?: string } | null;
        if (ev.item_id !== item.id && snap?.parent_id !== item.id) continue;
        const fx = applyEvent({ items: tempItems, lists: this.lists }, ev);
        for (const rid of fx.refetch) {
          if (rid === item.id && !refetch.includes(rid)) refetch.push(rid);
        }
      }
      if (!tempItems[item.id]) {
        delete this.items[item.id];
        this.#pending.delete(item.id);
        this.#committed.delete(item.id);
        if (cursor) {
          const lastId = after.at(-1)?.id ?? cursor;
          this.itemCursors.set(item.id, lastId > cursor ? lastId : cursor);
        }
        this.sync(item.id);
        return refetch;
      }
      next = tempItems[item.id];
    }

    if (cursor) {
      const lastApplied = this.appliedEvents.at(-1)?.ev.id;
      const effective = lastApplied && lastApplied > cursor ? lastApplied : cursor;
      const prev = this.itemCursors.get(item.id);
      if (!prev || effective >= prev) this.itemCursors.set(item.id, effective);
    }

    const pMap = this.#pending.get(item.id);
    if (pMap?.size) {
      const cMap = this.#committed.get(item.id)!;
      const rec = next as unknown as Record<string, unknown>;
      for (const [k, entry] of pMap) {
        cMap.set(k, { value: cloneVal(rec[k]), updated: true });
        rec[k] = cloneVal(entry.value);
      }
    }
    this.items[item.id] = next;
    this.sync(item.id);
    for (const a of next.assignees) this.accounts[a.id] ??= a;
    return refetch;
  }

  protected recordAppliedEvent(ev: SlateEvent) {
    const seq = ++this.appliedEventSeq;
    this.appliedEvents.push({ seq, ev });
    if (this.appliedEvents.length > MAX_APPLIED_EVENTS + 500) {
      this.appliedEvents.splice(0, this.appliedEvents.length - MAX_APPLIED_EVENTS);
    }
    if (ev.item_id) {
      if (ev.type === 'item.custom_field_updated') this.fieldWriteSeq.get(ev.item_id)?.delete('custom_fields');
      else if (ev.field) this.fieldWriteSeq.get(ev.item_id)?.delete(ev.field);
      else this.fieldWriteSeq.delete(ev.item_id);
    }
  }

  protected eventsAfter(cursor: string | null | undefined, sentAtSeq?: number): SlateEvent[] {
    if (cursor) {
      return this.appliedEvents.filter(({ ev }) => Boolean(ev.id && ev.id > cursor)).map(({ ev }) => ev);
    }
    if (sentAtSeq !== undefined) {
      return this.appliedEvents.filter(({ seq }) => seq > sentAtSeq).map(({ ev }) => ev);
    }
    return [];
  }

  protected hasPending(id: string | null | undefined): boolean {
    return Boolean(id && this.#pending.get(id)?.size);
  }

  protected hasPendingToken(id: string, token: symbol | null): boolean {
    if (!token) return false;
    const pMap = this.#pending.get(id);
    if (!pMap) return false;
    for (const entry of pMap.values()) {
      if (entry.token === token) return true;
    }
    return false;
  }

  /** Committed snapshot of `id` without any in-flight optimistic field overrides. */
  protected committedItem(id: string): Item | null {
    const cur = this.items[id];
    if (!cur) return null;
    const snap = $state.snapshot(cur) as Item;
    const pMap = this.#pending.get(id);
    const cMap = this.#committed.get(id);
    if (!pMap?.size || !cMap) return snap;
    const rec = snap as unknown as Record<string, unknown>;
    for (const k of pMap.keys()) rec[k] = cloneVal(cMap.get(k)?.value);
    return snap;
  }

  protected beginPending(id: string, local: Partial<Item>): symbol | null {
    const cur = this.items[id];
    if (!cur) return null;
    const token = Symbol();
    let pMap = this.#pending.get(id);
    if (!pMap) {
      pMap = new Map();
      this.#pending.set(id, pMap);
    }
    let cMap = this.#committed.get(id);
    if (!cMap) {
      cMap = new Map();
      this.#committed.set(id, cMap);
    }
    const rec = cur as unknown as Record<string, unknown>;
    for (const [k, v] of Object.entries(local)) {
      if (!pMap.has(k)) cMap.set(k, { value: $state.snapshot(rec[k]), updated: false });
      pMap.set(k, { token, value: cloneVal(v) });
      rec[k] = cloneVal(v);
    }
    this.sync(id);
    return token;
  }

  protected endPending(id: string, token: symbol | null, succeeded = false) {
    if (!token) return;
    const pMap = this.#pending.get(id);
    const cMap = this.#committed.get(id);
    if (!pMap || !cMap) return;
    const cur = this.items[id];
    const rec = cur as unknown as Record<string, unknown> | undefined;
    let changed = false;
    for (const [k, entry] of [...pMap.entries()]) {
      if (entry.token !== token) continue;
      pMap.delete(k);
      const cEntry = cMap.get(k);
      cMap.delete(k);
      if (rec && !(succeeded && !cEntry?.updated)) {
        rec[k] = cloneVal(cEntry?.value);
        changed = true;
      }
    }
    if (!pMap.size) {
      this.#pending.delete(id);
      this.#committed.delete(id);
    }
    if (changed) this.sync(id);
  }

  protected supersedePendingField(id: string | null | undefined, field: string) {
    if (!id) return;
    const pMap = this.#pending.get(id);
    const cMap = this.#committed.get(id);
    if (!pMap?.has(field) || !cMap) return;
    const cur = this.items[id];
    if (cur) {
      const rec = cur as unknown as Record<string, unknown>;
      rec[field] = cloneVal(cMap.get(field)?.value);
    }
    pMap.delete(field);
    cMap.delete(field);
    if (!pMap.size) {
      this.#pending.delete(id);
      this.#committed.delete(id);
    }
  }

  protected swapToCommitted(id: string | null | undefined) {
    if (!id) return;
    const cur = this.items[id];
    const pMap = this.#pending.get(id);
    const cMap = this.#committed.get(id);
    if (!cur || !pMap?.size || !cMap) return;
    const rec = cur as unknown as Record<string, unknown>;
    for (const k of pMap.keys()) rec[k] = cloneVal(cMap.get(k)?.value);
  }

  protected reapplyPending(id: string | null | undefined) {
    if (!id) return;
    const pMap = this.#pending.get(id);
    const cMap = this.#committed.get(id);
    if (!pMap?.size || !cMap) return;
    const cur = this.items[id];
    if (!cur) {
      this.#pending.delete(id);
      this.#committed.delete(id);
      return;
    }
    const rec = cur as unknown as Record<string, unknown>;
    for (const [k, entry] of pMap) {
      cMap.set(k, { value: $state.snapshot(rec[k]), updated: true });
      rec[k] = cloneVal(entry.value);
    }
  }

  protected installLoadedItems(fresh: Item[]) {
    const freshIds = new Set(fresh.map((i) => i.id));
    for (const id of [...this.#pending.keys()]) {
      if (!freshIds.has(id)) {
        this.#pending.delete(id);
        this.#committed.delete(id);
      }
    }
    // `fresh` becomes the plain mirror as it is (syncAll), so `$state` gets the one copy.
    const live = Object.fromEntries(structuredClone(fresh).map((i) => [i.id, i]));
    for (const it of fresh) {
      const pMap = this.#pending.get(it.id);
      if (!pMap?.size) continue;
      // Edits still being saved stay on top; what the server sent waits underneath.
      const cMap = this.#committed.get(it.id)!;
      const plainRec = it as unknown as Record<string, unknown>;
      const liveRec = live[it.id] as unknown as Record<string, unknown>;
      for (const [k, entry] of pMap) {
        cMap.set(k, { value: plainRec[k], updated: true });
        plainRec[k] = cloneVal(entry.value);
        liveRec[k] = cloneVal(entry.value);
      }
    }
    this.items = live;
    this.syncAll(fresh);
  }

  protected dropItemLocally(id: string) {
    delete this.items[id];
    this.#pending.delete(id);
    this.#committed.delete(id);
    this.sync(id);
  }

  protected resetConvergenceState() {
    this.#pending.clear();
    this.#committed.clear();
    this.itemCursors.clear();
    this.fieldWriteSeq.clear();
    this.latestCommentGen.clear();
    this.appliedEvents = [];
  }

  // --- toast and refused writes ---------------------------------------------------------

  /** Say what happened, calmly. Something that went wrong or was refused goes to `fail`. */
  flash(message: string, action: { label: string; run: () => void } | null = null) {
    this.toast = message;
    this.toastAction = action;
    this.toastFailed = false;
    clearTimeout(this.#toastTimer);
    this.#toastTimer = setTimeout(() => {
      this.toast = null;
      this.toastAction = null;
    }, action ? 8000 : 5000);
  }

  /** Say what went wrong, in the red style: a caught error, or a sentence. */
  fail(e: unknown) {
    this.flash(e instanceof Error ? e.message : String(e));
    this.toastFailed = true;
  }

  /** A read that failed: say what could not load, unless something else already says it.
   * No answer at all (status 0) is the offline or reconnecting bar's to show, a 401 signs out,
   * and a 403 is this viewer's role, not an error. */
  loadFailed(what: string, e: unknown) {
    if (e instanceof ApiError && [0, 401, 403].includes(e.status)) return;
    this.fail(`Could not ${what}: ${e instanceof Error ? e.message : String(e)}`);
  }

  /** Run a write; on refusal show Slate's reason and return null. */
  protected async attempt<T>(write: () => Promise<T>): Promise<T | null> {
    try {
      return await write();
    } catch (e) {
      this.fail(e);
      return null;
    }
  }

  // --- editor and panel state -----------------------------------------------------------

  tags = $state<Tag[]>([]);
  /** Tags by name, for pill colours. */
  tagMap: Record<string, Tag> = $derived(Object.fromEntries(this.tags.map((t) => [t.name, t])));

  /** Each coloured section's checked colour, by section id. A card wears it on every page. */
  sectionColours: Record<string, string> = $derived.by(() =>
    Object.fromEntries(this.sections.flatMap((s) => (safeColor(s.color) ? [[s.id, safeColor(s.color)]] : []))),
  );
  /** On a page that mixes sections (Everything, or a list page with another section the store
   * holds switched on in prefs `also_show`): each section's name, checked colour ('' for none)
   * and whether its cards are brought in from outside the list page's own section. Null on any
   * other page. Worked out once per page for every card on it. */
  sectionMix: Record<string, { name: string; color: string; brought: boolean }> | null = $derived.by(() => {
    const page = this.selection;
    if (page.kind === 'section') return null;
    const own = page.kind === 'list' ? this.lists[page.id]?.section_id : undefined;
    if (page.kind === 'list') {
      const on = this.me?.prefs.also_show?.[page.id]?.sections ?? [];
      if (!on.some((id) => id !== own && this.sections.some((s) => s.id === id))) return null;
    }
    return Object.fromEntries(
      this.sections.map((s) => [s.id, { name: s.name, color: safeColor(s.color), brought: page.kind === 'list' && s.id !== own }]),
    );
  });
  archivedSections = $state<Section[]>([]);
  archivedLists = $state<List[]>([]);
  listSettingsId = $state<string | null>(null);
  /** The sharing dialog's target (owners and admins). */
  shareTarget = $state<{ kind: 'section' | 'list'; id: string } | null>(null);
}
