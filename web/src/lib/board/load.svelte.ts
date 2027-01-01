// Loading and the caches: the full REST load behind the stream, the nav, the archived
// panel, tags, rules and favorites, refetching single items, and the open
// task's detail (the drawer) with its comment dots.

import { ApiError, OFFLINE_DETAIL, SILENCE_MS, get, noAnswer, post } from '../api';
import { cursorOf } from '../cursor';
import { agents } from '../agents.svelte';
import { applyEvent } from '../reducer';
import type { CommentDot } from '../commentdots';
import { setWorkspaceTimezone, workspaceTimezone } from '../timezone';
import type {
  Account,
  Favorite,
  Item,
  ItemDetail,
  List,
  Prefs,
  Recurrence,
  SavedView,
  Section,
  Tag,
} from '../types';
import { LOAD_SILENCE_MS } from './events';
import { BoardViews } from './views.svelte';

export const REFETCH_RETRY_MS = 2000;
export const REFETCH_CHUNK = 200; // ids in one `GET /items?ids=`

/** What the first load asks of each task: all but its description, most of what a task weighs.
 * A field of `Item` left out here does not compile (docs/board.md "Open tasks first"). */
const FIRST_FIELDS: Record<
  Exclude<keyof Item, 'body_md' | 'has_body' | 'latest_comment' | 'source'>,
  true
> = {
  id: true,
  list_id: true,
  parent_id: true,
  kind: true,
  title: true,
  source_chat: true,
  status: true,
  priority: true,
  start_at: true,
  due_at: true,
  due_date_only: true,
  completed_at: true,
  waiting_on_account_id: true,
  acceptance_md: true,
  recurrence_id: true,
  occurrence_at: true,
  external_ref: true,
  position: true,
  created_by: true,
  created_at: true,
  updated_at: true,
  archived_at: true,
  assignees: true,
  assigned_hidden: true,
  tags: true,
  custom_fields: true,
  subtask_count: true,
  comment_count: true,
  open_asks: true,
  checklist_done: true,
  checklist_total: true,
  attachment_count: true,
  blocked_by: true,
  blocking: true,
  related: true,
  duplicate_of: true,
  duplicated_by: true,
  blocked: true,
  agent: true,
  ask: true,
  standing: true,
  stalled: true,
  agent_threads: true,
  run_requested_at: true,
  trashed_at: true,
  purge_at: true,
  later: true,
  parked_until: true,
  parked_note: true,
};
const OPEN_ITEMS = `/items?closed=false&fields=${Object.keys(FIRST_FIELDS)}`;

/** The open tasks, each with whether it has a description, so its card is drawn at its height. */
async function openItems(): Promise<Item[]> {
  const opts = { giveUpAfter: LOAD_SILENCE_MS };
  try {
    return await get<Item[]>(`${OPEN_ITEMS},has_body`, opts);
  } catch (e) {
    // An older server refuses the name: its cards keep a space for the mark instead.
    if (e instanceof ApiError && e.status === 422) return get<Item[]>(OPEN_ITEMS, opts);
    throw e;
  }
}

export class BoardLoad extends BoardViews {
  override async setPrefs(changes: Partial<Record<keyof Prefs, unknown>>) {
    const token = this.token;
    const saved = await super.setPrefs(changes);
    if (saved && token && this.token === token && 'lead_days' in changes) this.refreshLater();
    return saved;
  }

  /** Read and show times in the person's own zone, or with none (null) in the workspace's. */
  useTimezone(own: string | null) {
    if (!this.me) return;
    const before = workspaceTimezone();
    this.me.account.timezone = own;
    this.me.timezone = own ?? this.me.workspace_timezone ?? this.me.timezone;
    setWorkspaceTimezone(this.me.timezone);
    if (workspaceTimezone() !== before) this.refreshLater();
  }

  /** `later` on every held item came from the server for the old lead_days or the old zone's day:
   * fetch them again. */
  protected refreshLater() {
    void this.refetchItems(Object.keys(this.items));
  }

  // Full reloads overlap (a burst of list.statuses_changed, a share change during a refresh):
  // only the newest one may write, so an older answer never overwrites a newer one.
  #loadGen = 0;
  #structureGen = 0;
  #accountsGen = 0;
  #adminAccounts: Account[] = [];
  #projectParticipants = new Map<string, Account[]>();

  /** Invalidate any in-flight board, structure, admin account, or project participant loads. */
  protected cancelLoads() {
    this.#loadGen++;
    this.#structureGen++;
    this.#accountsGen++;
    this.cancelRest();
    this.#adminAccounts = [];
    this.#projectParticipants.clear();
  }

  /** Start a new accounts/participants generation, discarding older background responses. */
  protected beginAccountsLoad(): number {
    this.#adminAccounts = [];
    this.#projectParticipants.clear();
    return ++this.#accountsGen;
  }

  protected async loadAll(existingAccountsGen?: number) {
    const gen = ++this.#loadGen;
    const structureGen = ++this.#structureGen;
    const accountsGen = existingAccountsGen ?? this.beginAccountsLoad();
    const sentAtSeq = this.appliedEventSeq;
    const whole = this.ready; // nothing is up yet: the open tasks first, loadRest() behind them
    if (existingAccountsGen === undefined && this.me?.scopes.includes('admin')) {
      void this.loadAdminAccounts(accountsGen);
    }
    const sectionsPromise = get<Section[]>('/sections', { giveUpAfter: LOAD_SILENCE_MS }).then((sections) => {
      if (gen === this.#loadGen && accountsGen === this.#accountsGen) {
        void this.loadProjectParticipants(sections, accountsGen);
      }
      return sections;
    });
    // Slow to answer, and nothing on a card waits for it (docs/board.md "Before the agents list").
    const roster = agents.refreshRoster((what, e) => this.loadFailed(what, e));
    const [sections, lists, items, views, favorites] = await Promise.all([
      sectionsPromise,
      get<List[]>('/lists', { giveUpAfter: LOAD_SILENCE_MS }),
      whole ? get<Item[]>('/items', { giveUpAfter: LOAD_SILENCE_MS }) : openItems(),
      get<SavedView[]>('/views', { giveUpAfter: LOAD_SILENCE_MS }),
      get<Favorite[]>('/favorites', { giveUpAfter: LOAD_SILENCE_MS }),
      this.loadRules(), // a card's repeat label, which can take a line of it; failing holds nothing up
    ]);
    if (gen !== this.#loadGen) return; // a newer load is answering instead
    this.views = Object.fromEntries(views.map((v) => [v.id, v]));
    this.favorites = favorites;
    const listsCursor = cursorOf(lists);
    const nextLists = Object.fromEntries(lists.map((l) => [l.id, l]));
    for (const ev of this.eventsAfter(listsCursor, sentAtSeq)) {
      if (ev.type.startsWith('list.')) applyEvent({ items: {}, lists: nextLists }, ev);
    }
    if (structureGen === this.#structureGen) {
      this.sections = sections.sort((a, b) => a.position - b.position);
      this.lists = nextLists;
    }
    this.#takeItems(items, sentAtSeq, whole);
    void this.loadTags(); // tag colours on chips
    void this.loadCommentDots(); // the dot in a card's corner
    void roster.then(() => {
      if (gen === this.#loadGen) this.seedAccounts();
    });
  }

  /** Put a loaded answer on the board, keeping what is newer here. `whole`: every task with its
   * description, not only the open ones without. */
  #takeItems(items: Item[], sentAtSeq: number, whole: boolean) {
    const itemsCursor = cursorOf(items);
    const baseMap: Record<string, Item> = Object.fromEntries(items.map((it) => [it.id, it]));
    const postSnapshotEvents = this.eventsAfter(itemsCursor, sentAtSeq);
    const replayedRefetches = new Set<string>();
    for (const ev of postSnapshotEvents) {
      const fx = applyEvent({ items: baseMap, lists: this.lists }, ev);
      for (const rid of fx.refetch) replayedRefetches.add(rid);
    }
    // A copy read since the answer was made has all of that in it already. It goes on last: put on
    // before the replay, a new subtask would look counted and its parent stay one short.
    if (itemsCursor) {
      for (const [id, cur] of this.itemCursors) {
        const newer = cur > itemsCursor && this.committedItem(id);
        if (newer) baseMap[id] = newer;
      }
    }
    if (itemsCursor) {
      const newestApplied = postSnapshotEvents.at(-1)?.id ?? itemsCursor;
      const effective = newestApplied > itemsCursor ? newestApplied : itemsCursor;
      for (const id of Object.keys(baseMap)) {
        const prev = this.itemCursors.get(id);
        if (!prev || effective >= prev) this.itemCursors.set(id, effective);
      }
    }
    this.installLoadedItems(Object.values(baseMap));
    this.partial = !whole;
    this.restLate = false;
    if (whole) this.cancelRest(); // a full reload that lands first is the rest
    if (replayedRefetches.size) void this.refetchItems([...replayedRefetches]);
    this.seedAccounts();
  }

  #restGen = 0;
  #restTimer: ReturnType<typeof setTimeout> | undefined;
  #colFetchInFlight = new Set<string>();

  /** An answer still on its way is dropped; `partial` stays, so whoever cancels asks again. */
  protected cancelRest() {
    this.#restGen++;
    clearTimeout(this.#restTimer);
    this.#colFetchInFlight.clear();
  }

  /** On-demand column fetch for opt-in Table/List columns (`body_md`, `latest_comment`) without
   * slowing down the default initial board load. Skips items that already hold the data or have
   * no description / no comments to load. */
  async ensureColumnData(
    ids: string[],
    opts: { description?: boolean; latestComment?: boolean },
  ): Promise<void> {
    if (!this.token || !ids.length) return;
    const wantDesc = !!opts.description;
    const wantLatest = !!opts.latestComment;
    if (!wantDesc && !wantLatest) return;

    const descIds: string[] = [];
    const latestIds: string[] = [];
    const seen = new Set<string>();
    for (const id of ids) {
      if (seen.has(id)) continue;
      seen.add(id);
      const it = this.items[id];
      if (!it) continue;
      if (wantDesc && it.body_md === undefined && it.has_body !== false && !this.#colFetchInFlight.has(`d:${id}`)) {
        descIds.push(id);
      }
      if (
        wantLatest &&
        it.latest_comment === undefined &&
        it.comment_count > 0 &&
        !this.#colFetchInFlight.has(`c:${id}`)
      ) {
        latestIds.push(id);
      }
    }
    const union = [...new Set([...descIds, ...latestIds])];
    if (!union.length) return;

    const fields = ['id'];
    if (descIds.length) fields.push('body_md');
    if (latestIds.length) fields.push('latest_comment');
    const tokens: string[] = [];
    for (const id of descIds) {
      const k = `d:${id}`;
      this.#colFetchInFlight.add(k);
      tokens.push(k);
    }
    const sentLatestGen = new Map<string, number>();
    for (const id of latestIds) {
      const k = `c:${id}`;
      this.#colFetchInFlight.add(k);
      tokens.push(k);
      sentLatestGen.set(id, this.latestCommentGen.get(id) ?? 0);
    }
    const gen = this.#loadGen;
    const retryLatest: string[] = [];
    try {
      for (let i = 0; i < union.length; i += REFETCH_CHUNK) {
        const chunk = union.slice(i, i + REFETCH_CHUNK);
        const q = new URLSearchParams({
          ids: chunk.join(','),
          include_archived: 'true',
          fields: fields.join(','),
        });
        const rows = await get<Pick<Item, 'id' | 'body_md' | 'latest_comment'>[]>(`/items?${q}`, {
          giveUpAfter: SILENCE_MS,
        });
        if (gen !== this.#loadGen) return;
        for (const row of rows) {
          const cur = this.items[row.id];
          if (!cur) continue;
          let changed = false;
          if ('body_md' in row && row.body_md !== undefined && cur.body_md === undefined) {
            cur.body_md = row.body_md;
            changed = true;
          }
          if ('latest_comment' in row && row.latest_comment !== undefined) {
            const before = sentLatestGen.get(row.id);
            const now = this.latestCommentGen.get(row.id) ?? 0;
            if (before !== undefined && now !== before) {
              // A comment arrived/changed while this chunk was in flight: discard the stale
              // snippet and re-fetch once this request releases its in-flight guard.
              if (!retryLatest.includes(row.id)) retryLatest.push(row.id);
            } else {
              cur.latest_comment = row.latest_comment;
              changed = true;
            }
          }
          if (changed) this.sync(row.id);
        }
      }
      // Also re-fetch any requested id that was invalidated during the fetch even if absent from rows.
      for (const [id, before] of sentLatestGen) {
        if ((this.latestCommentGen.get(id) ?? 0) !== before && !retryLatest.includes(id)) {
          retryLatest.push(id);
        }
      }
    } catch (e) {
      if (gen === this.#loadGen) this.loadFailed('load column details', e);
    } finally {
      for (const k of tokens) this.#colFetchInFlight.delete(k);
    }
    if (retryLatest.length && gen === this.#loadGen) {
      void this.ensureColumnData(retryLatest, { latestComment: true });
    }
  }

  /** Behind a first load of open tasks: every task, with its description. The board stays up
   * without them, so a failure is said once and tried again, waiting twice as long up to 30 s. */
  protected async loadRest(retryIn = REFETCH_RETRY_MS) {
    const gen = ++this.#restGen;
    const sentAtSeq = this.appliedEventSeq;
    try {
      const items = await get<Item[] | null>('/items', { giveUpAfter: LOAD_SILENCE_MS });
      if (gen !== this.#restGen) return;
      if (!items) throw new ApiError(0, OFFLINE_DETAIL()); // cut off mid-way
      this.#takeItems(items, sentAtSeq, true);
    } catch (e) {
      if (gen !== this.#restGen) return;
      if (!this.restLate) this.loadFailed('load finished tasks and descriptions', e);
      this.restLate = true;
      this.#restTimer = setTimeout(() => void this.loadRest(Math.min(retryIn * 2, 30_000)), retryIn);
    }
  }

  /** Name everyone the loaded data names: before `ready` turns true, and again with the roster. */
  protected seedAccounts() {
    const known: Record<string, Account> = {};
    if (this.me) known[this.me.account.id] = this.me.account;
    for (const a of this.#adminAccounts) known[a.id] = a;
    // Guests cannot call /accounts; shared agents still need names/handles for @picking and the
    // chat turn indicator even in a brand-new project with no assigned tasks or previous messages.
    for (const { account } of agents.roster) known[account.id] ??= account;
    for (const participants of this.#projectParticipants.values()) {
      for (const a of participants) {
        known[a.id] = known[a.id] ? { ...known[a.id], ...(a.role ? { role: a.role } : {}) } : { ...a };
      }
    }
    for (const previous of Object.values(this.sectionAgents)) {
      for (const a of previous) {
        known[a.id] = known[a.id] ? { ...known[a.id], ...(a.role ? { role: a.role } : {}) } : { ...a };
      }
    }
    for (const i of this.plainItems) for (const a of i.assignees) known[a.id] ??= a;
    this.accounts = known;
  }

  /** Fetch the full workspace account directory for admins without blocking `board.ready`. */
  protected async loadAdminAccounts(gen: number) {
    try {
      const list = await get<Account[]>('/accounts');
      if (gen !== this.#accountsGen) return;
      this.#adminAccounts = list;
      for (const a of list) this.accounts[a.id] = a;
    } catch (e) {
      if (gen !== this.#accountsGen) return;
      this.loadFailed('load accounts', e);
    }
  }

  /** Load private project participants in bounded parallel batches of 4 without blocking `ready`. */
  protected async loadProjectParticipants(sections: Section[], gen: number) {
    const activePrivate = sections.filter((s) => s.private && !s.archived_at);
    const activeIds = new Set(activePrivate.map((s) => s.id));
    for (const id of Object.keys(this.sectionAgents)) {
      if (!activeIds.has(id)) delete this.sectionAgents[id];
    }
    for (const id of Object.keys(this.sectionGuests)) {
      if (!activeIds.has(id)) delete this.sectionGuests[id];
    }
    if (!activePrivate.length) return;
    let next = 0;
    const worker = async () => {
      while (next < activePrivate.length) {
        if (gen !== this.#accountsGen) return;
        const s = activePrivate[next++];
        try {
          const p = await get<{ participants: Account[] }>(`/sections/${s.id}/project`);
          if (gen !== this.#accountsGen) return;
          this.#projectParticipants.set(s.id, p.participants);
          for (const a of p.participants) {
            this.accounts[a.id] = this.accounts[a.id]
              ? { ...this.accounts[a.id], ...(a.role ? { role: a.role } : {}) }
              : { ...a };
          }
          this.sectionAgents[s.id] = p.participants.filter((a) => a.kind === 'agent');
          this.sectionGuests[s.id] = p.participants.filter((a) => a.kind === 'person' && a.role === 'guest');
        } catch (e) {
          if (gen !== this.#accountsGen) return;
          // Access can change between loading the sections and loading a project: a project
          // gone or no longer shared names no one.
          if (e instanceof ApiError && [403, 404].includes(e.status)) {
            delete this.sectionAgents[s.id];
            delete this.sectionGuests[s.id];
            continue;
          }
          const previous = this.sectionAgents[s.id] ?? [];
          this.sectionAgents[s.id] = previous;
          for (const a of previous) this.accounts[a.id] ??= a;
          this.loadFailed('load project participants', e);
        }
      }
    };
    await Promise.all(Array.from({ length: Math.min(4, activePrivate.length) }, worker));
  }

  protected async loadAccounts() {
    const gen = this.beginAccountsLoad();
    this.seedAccounts();
    const tasks: Promise<void>[] = [this.loadProjectParticipants(this.sections, gen)];
    if (this.me?.scopes.includes('admin')) tasks.push(this.loadAdminAccounts(gen));
    await Promise.all(tasks);
  }

  protected async loadStructure() {
    const gen = ++this.#structureGen;
    const token = this.token;
    const sentAtSeq = this.appliedEventSeq;
    const [sections, lists] = await Promise.all([
      get<Section[]>('/sections', { giveUpAfter: SILENCE_MS }),
      get<List[]>('/lists', { giveUpAfter: SILENCE_MS }),
    ]);
    if (gen !== this.#structureGen || token !== this.token) return;
    const listsCursor = cursorOf(lists);
    const nextLists = Object.fromEntries(lists.map((l) => [l.id, l]));
    for (const ev of this.eventsAfter(listsCursor, sentAtSeq)) {
      if (ev.type.startsWith('list.')) applyEvent({ items: {}, lists: nextLists }, ev);
    }
    this.sections = sections.sort((a, b) => a.position - b.position);
    this.lists = nextLists;
  }

  async reloadStructure() {
    await this.loadStructure();
    if (this.archivedSections.length || this.archivedLists.length) await this.loadArchived();
  }

  protected async reloadEverything() {
    await this.loadAll();
    await this.loadArchived();
  }

  /** Archived sections, and archived lists whose section is not archived (Archived panel). */
  async loadArchived() {
    const [sections, lists] = await Promise.all([
      get<Section[]>('/sections?include_archived=true'),
      get<List[]>('/lists?include_archived=true'),
    ]);
    this.archivedSections = sections.filter((s) => s.archived_at);
    const gone = new Set(this.archivedSections.map((s) => s.id));
    this.archivedLists = lists.filter((l) => l.archived_at && !gone.has(l.section_id));
  }

  /** Several items in one `GET /items?ids=` per REFETCH_CHUNK (the item cache answers it); an id that
   * comes back missing was deleted or trashed, as a fresh load would leave it out. */
  async refetchItems(ids: string[], retrying = false) {
    for (let i = 0; i < ids.length; i += REFETCH_CHUNK) {
      const chunk = ids.slice(i, i + REFETCH_CHUNK);
      const q = new URLSearchParams({ ids: chunk.join(','), include_archived: 'true' });
      const sentAtSeq = this.appliedEventSeq;
      try {
        const got = await get<Item[]>(`/items?${q}`, { giveUpAfter: SILENCE_MS });
        const cursor = cursorOf(got);
        const seen = new Set(got.map((it) => it.id));
        for (const it of got) this.storeItem(it, { cursor, sentAtSeq });
        const after = this.eventsAfter(cursor, sentAtSeq);
        for (const id of chunk) {
          if (seen.has(id) || !this.items[id]) continue;
          const heldCursor = this.itemCursors.get(id);
          if (cursor && heldCursor && heldCursor > cursor) continue;
          if (after.some((ev) => ev.item_id === id && (ev.type === 'item.created' || ev.type === 'item.restored'))) {
            continue;
          }
          this.dropItemLocally(id);
        }
        this.#refetchRetryDelay = REFETCH_RETRY_MS;
      } catch (e) {
        if (!retrying) this.loadFailed('refresh tasks', e);
        // The event that called for this refetch is gone, so nothing else would correct these
        // cards: ask again unless the server refused the request itself.
        const refused = e instanceof ApiError && e.status >= 400 && e.status < 500 && e.status !== 429;
        if (!refused) this.#retryRefetch(chunk);
      }
    }
  }

  #refetchRetry = new Set<string>();
  #refetchRetryTimer: ReturnType<typeof setTimeout> | undefined;
  #refetchRetryDelay = REFETCH_RETRY_MS;

  /** Ask for these items again after a pause that doubles up to 30 s while it keeps failing. */
  #retryRefetch(ids: string[]) {
    for (const id of ids) this.#refetchRetry.add(id);
    if (this.#refetchRetryTimer !== undefined) return;
    this.#refetchRetryTimer = setTimeout(() => {
      this.#refetchRetryTimer = undefined;
      const again = [...this.#refetchRetry];
      this.#refetchRetry.clear();
      void this.refetchItems(again, true);
    }, this.#refetchRetryDelay);
    this.#refetchRetryDelay = Math.min(this.#refetchRetryDelay * 2, 30_000);
  }

  /** The link is back: the cards waiting to be asked about again need not wait any longer. */
  protected takeRefetchRetry(): string[] {
    const ids = [...this.#refetchRetry];
    this.cancelRefetchRetry();
    return ids;
  }

  /** The stream stopped (sign-out, a restart): a full load follows, or nothing is shown. */
  protected cancelRefetchRetry() {
    clearTimeout(this.#refetchRetryTimer);
    this.#refetchRetryTimer = undefined;
    this.#refetchRetry.clear();
    this.#refetchRetryDelay = REFETCH_RETRY_MS;
  }

  async refetchItem(id: string) {
    const sentAtSeq = this.appliedEventSeq;
    try {
      const d = await get<ItemDetail>(`/items/${id}`);
      const { subtasks: _s, comments: _c, events: _e, checklists: _k, attachments: _a, watchers: _w, ...item } =
        d;
      this.storeItem(item, { cursor: cursorOf(d), sentAtSeq });
    } catch (e) {
      if (e instanceof ApiError && e.status === 404) {
        this.dropItemLocally(id);
      } else {
        this.loadFailed('refresh task', e);
      }
    }
  }

  async loadTags() {
    try {
      this.tags = await get<Tag[]>('/tags');
    } catch (e) {
      this.loadFailed('load tags', e);
    }
  }

  async loadRules() {
    try {
      // Ended rules too: the Repeating page lists them, and their cards no longer say they repeat.
      const rules = await get<Recurrence[]>('/recurrences?include_ended=true', { giveUpAfter: SILENCE_MS });
      this.recurrences = Object.fromEntries(rules.map((r) => [r.id, r]));
    } catch (e) {
      this.loadFailed('load repeat rules', e);
    }
  }

  async loadRule(id: string): Promise<Recurrence | null> {
    try {
      const r = await get<Recurrence>(`/recurrences/${id}`, { giveUpAfter: SILENCE_MS });
      this.recurrences[id] = r;
      return r;
    } catch (e) {
      // A rule can be deleted before an item refresh drops its reference.
      if (!(e instanceof ApiError && e.status === 404)) this.loadFailed('load repeat rule', e);
      return null;
    }
  }

  protected async loadFavorites() {
    try {
      this.favorites = await get<Favorite[]>('/favorites');
    } catch (e) {
      this.loadFailed('load favorites', e);
    }
  }

  // --- drawer -------------------------------------------------------------------------------
  async open(id: string) {
    this.openId = id;
    this.detail = null;
    this.#markRead(id);
    await this.refreshDetail();
  }

  /** Which items have comments new to this account since it last opened them. A dot on the
   * card that is open right now is read at once: you are looking at the comment. */
  async loadCommentDots() {
    try {
      const dots = await get<Record<string, CommentDot>>('/me/comment-dots');
      const open = this.openId;
      if (open && dots[open]) {
        delete dots[open];
        this.#markRead(open);
      }
      this.commentDots = dots;
    } catch (e) {
      this.loadFailed('refresh unread comments', e);
    }
  }

  /** Mark a card's comments read (`POST /items/{id}/read`), clearing its comment dot locally. */
  markItemRead(id: string) {
    this.#markRead(id);
  }

  /** Opening a card clears its dot (`POST /items/{id}/read`; a no-op when nothing is new). */
  #markRead(id: string) {
    if (id in this.commentDots) delete this.commentDots[id];
    post(`/items/${id}/read`).catch(() => {
      /* the dot comes back on the next load: harmless */
    });
  }

  close() {
    this.openId = null;
    this.detail = null;
  }

  #detailAsked = 0;
  #detailShown = 0; // the read whose answer is on screen: an older one that arrives after it is dropped
  #detailRetry: ReturnType<typeof setTimeout> | undefined;

  async refreshDetail(retryIn = REFETCH_RETRY_MS) {
    clearTimeout(this.#detailRetry);
    const id = this.openId;
    if (!id) return;
    const asked = ++this.#detailAsked;
    try {
      const d = await get<ItemDetail>(`/items/${id}`, { giveUpAfter: SILENCE_MS });
      if (this.openId !== id || asked < this.#detailShown) return;
      this.#detailShown = asked;
      // The detail's `events` are only the last 20; the History tab loads the full log.
      this.detail = d;
      if (d.recurrence_id && !this.recurrences[d.recurrence_id]) {
        await this.loadRule(d.recurrence_id);
      }
    } catch (e) {
      if (this.openId !== id) return; // the request belonged to a task that was closed
      if (e instanceof ApiError && e.status === 404) this.close();
      else this.loadFailed('load task details', e);
      // The event that called for this read is gone, so nothing else would ask again.
      if (noAnswer(e) && asked === this.#detailAsked) {
        this.#detailRetry = setTimeout(() => void this.refreshDetail(Math.min(retryIn * 2, 30_000)), retryIn);
      }
    }
  }
}
