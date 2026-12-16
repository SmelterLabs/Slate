// Signing in and out, the board's lifecycle and the live stream. Data flow: open the SSE
// stream first, buffer what it sends, load everything over REST, then apply the buffer
// and go live. `lastEventId` is the cursor for every reconnect, so a dropped connection
// replays exactly what it missed (docs/live-stream.md). Each event goes through the pure
// reducer (lib/reducer.ts); what it cannot supply is fetched again here.

import { flushSync } from 'svelte';
import { setWorkspaceTimezone } from '../timezone';
import { ApiError, api, configure, get, post } from '../api';
import { agents } from '../agents.svelte';
import { affectsMyAccess } from '../permissions';
import { applyEvent } from '../reducer';
import { dotsChangedBy } from '../commentdots';
import { applyLook } from '../theme';
import { liveActivity } from '../liveactivity.svelte';
import { updates } from '../updates.svelte';
import { clearDrafts } from '../drafts';
import type { Me, Prefs, SlateEvent } from '../types';
import { COOKIE_SESSION, inviteSecretFrom } from '../collaboration';
import { workspaceDay } from '../quickadd';
import { DEFAULT_LEAD_DAYS, laterTimeCame } from '../format';
import { withStorage } from '../storage';
import { TOKEN_KEY } from './state.svelte';
import { BoardLoad } from './load.svelte';
import { EVENT_TYPES } from './events';

export class BoardStream extends BoardLoad {
  #dotsTimer: ReturnType<typeof setTimeout> | undefined;
  #source: EventSource | null = null;
  #buffer: SlateEvent[] | null = null;
  #backoff = 1000;
  #retryTimer: ReturnType<typeof setTimeout> | undefined;
  #stallMs = 45_000;
  #stallTimer: ReturnType<typeof setTimeout> | undefined;
  #watchdogArmed = false;
  #dbGeneration = '';
  #recentEvents: SlateEvent[] = [];
  #refetchQueue = new Set<string>();
  /** When each Later card was last asked about, so a clock ahead of the server's cannot ask
   * every tick. */
  #laterAsked = new Map<string, number>();
  #projectRefetch = new Set<string>();
  #refetchTimer: ReturnType<typeof setTimeout> | undefined;
  #clock: ReturnType<typeof setInterval> | undefined;
  #viewsTimer: ReturnType<typeof setTimeout> | undefined;
  #favoritesTimer: ReturnType<typeof setTimeout> | undefined;
  #tagsTimer: ReturnType<typeof setTimeout> | undefined;
  #ruleQueue = new Set<string>();
  #ruleTimer: ReturnType<typeof setTimeout> | undefined;

  constructor() {
    super();
    configure({ token: () => this.token, onUnauthorized: () => this.signOut() });
    // A phone dropping Wi-Fi often leaves the socket looking open; trust the browser instead.
    window.addEventListener('offline', () => {
      this.online = false;
      if (this.#source) this.#drop(this.#source);
    });
    window.addEventListener('online', () => {
      this.online = true;
      if (this.conn !== 'reconnecting' || !this.token) return;
      clearTimeout(this.#retryTimer);
      this.#backoff = 1000;
      void this.#reconnect();
    });
  }

  // --- auth ---------------------------------------------------------------------------------

  async signIn(token: string): Promise<void> {
    const secret = inviteSecretFrom(token);
    if (secret !== null) {
      // An invitation link (or its secret) pasted into the token box: the installed app has no
      // address bar, so this is how a guest signs it in. Cookie session, like the invite screen.
      const result = await api<{ section_id: string }>('POST', '/invitations/accept', { secret }, null);
      withStorage((storage) => storage.setItem(TOKEN_KEY, COOKIE_SESSION)); // marker only; the credential is HttpOnly
      location.hash = `#/section/${result.section_id}`;
      location.reload();
      return;
    }
    const me = await api<Me>('GET', '/me', undefined, token);
    setWorkspaceTimezone(me.timezone);
    withStorage((storage) => storage.setItem(TOKEN_KEY, token));
    this.token = token;
    this.me = me; // App starts the board once it sees the token
  }

  async logout() {
    if (this.token === COOKIE_SESSION) {
      try { await post('/session/logout'); } catch (e) { this.flash(String(e)); return; }
    }
    this.signOut();
    location.reload(); // discard every scoped store and pending callback on account switch
  }

  #signOutListeners = new Set<() => void>();

  /** Invalidate scoped client caches synchronously, before identity is removed. No payload. */
  onSignOut(fn: () => void) {
    this.#signOutListeners.add(fn);
    return () => { this.#signOutListeners.delete(fn); };
  }

  signOut() {
    setWorkspaceTimezone();
    for (const fn of this.#signOutListeners) fn();
    withStorage((storage) => storage.removeItem(TOKEN_KEY));
    clearDrafts();
    this.token = null;
    this.me = null;
    this.authenticated = false;
    this.ready = false;
    this.#stop();
    this.runRequested = {};
    agents.resetRoster();
    liveActivity.reset();
    updates.reset();
  }

  // --- lifecycle ----------------------------------------------------------------------------

  // Each start() (first load, pull to refresh, a retry) takes a generation; #stop() bumps it,
  // so a start overtaken by a newer one, or by signOut, gives up at its next await.
  #startGen = 0;

  /** Stream first (buffering), then load, then apply the buffer: no gap, no reload loop.
   * The REST reads wait for the stream to be open, so an event committed between them and the
   * subscription cannot fall between the two. A failed start (any error but a 401, or the
   * stream dropping before the board is ready) retries with the reconnect backoff. */
  async start() {
    this.#stop();
    const gen = this.#startGen;
    this.#buffer = [];
    try {
      // Open first: once the stream is open the server holds its subscription, so everything
      // committed from here on reaches the buffer. A drop before that scheduled a retry.
      if (!(await this.#connect())) return;
      if (gen !== this.#startGen) return;
      const accountsGen = this.beginAccountsLoad();
      const loadMe = get<Me>('/me').then((me) => {
        if (gen !== this.#startGen) return;
        this.me = me;
        setWorkspaceTimezone(me.timezone);
        applyLook(me.prefs ?? {});
        void this.adoptLocalPrefs();
        if (this.viewId) this.rememberView(this.selection, this.viewId);
        if (!this.authenticated) {
          this.authenticated = true;
          flushSync();
        }
        if (me.scopes.includes('admin')) void this.loadAdminAccounts(accountsGen);
      });
      await Promise.all([loadMe, this.loadAll(accountsGen)]);
      if (gen !== this.#startGen) return;
      this.seedAccounts();
      const buffered = this.#buffer ?? [];
      this.#buffer = null;
      for (const ev of buffered) this.#apply(ev);
      this.ready = true;
      this.#backoff = 1000;
      this.#clock = setInterval(() => {
        const day = workspaceDay(this.now);
        this.now = new Date();
        // A Later card's time may have arrived: every one at the day's rollover, and through
        // the day each card whose own time has come. The server recomputes `later` on the
        // refetch; a card it still calls later is asked about again in five minutes.
        const rolled = workspaceDay(this.now) !== day;
        if (rolled) this.#laterAsked.clear();
        const at = this.now.getTime();
        const lead = this.prefs.lead_days ?? DEFAULT_LEAD_DAYS;
        const ids = Object.values(this.items)
          .filter((i) => i.later && (rolled || laterTimeCame(i, this.now, lead)))
          .filter((i) => rolled || at - (this.#laterAsked.get(i.id) ?? 0) >= 300_000)
          .map((i) => i.id);
        for (const id of ids) this.#laterAsked.set(id, at);
        if (ids.length) void this.refetchItems(ids);
      }, 30_000);
    } catch (e) {
      if (gen !== this.#startGen) return;
      if (e instanceof ApiError && e.status === 401) return; // signed out by the api layer
      this.loadFailed('load the board', e);
      this.#retryStart();
    }
  }

  /** A start that did not get the board ready: drop what it had and try again, backing off
   * like a reconnect (1 s, 2 s, 4 s… capped at 30 s). The retry goes through #reconnect, so it
   * checks `/me` first: a refused token signs out instead of retrying forever (a stream the
   * server refuses never opens, so nothing else would notice the 401). signOut cancels it. */
  #retryStart() {
    this.#startGen++; // a start still in flight gives up at its next await
    this.cancelLoads();
    if (!this.ready) this.authenticated = false;
    this.#buffer = null;
    // The buffer is gone but the cursor already moved past what it held (and a pull to refresh
    // closed the old stream before it): with no cursor, the retry is always a full start.
    this.lastEventId = '';
    this.#dbGeneration = '';
    this.#recentEvents = [];
    this.#clearStallTimer();
    this.#source?.close();
    this.#source = null;
    this.conn = 'reconnecting';
    this.#scheduleRetry();
  }

  /** Pull to refresh: load everything again behind the live stream (the board stays up). */
  async refresh() {
    if (!this.token) return;
    await this.start();
    window.dispatchEvent(new CustomEvent('slate:refresh'));
  }

  #stop() {
    this.#startGen++;
    this.cancelLoads();
    this.#clearStallTimer();
    this.#source?.close();
    this.#source = null;
    clearTimeout(this.#retryTimer);
    clearTimeout(this.#reloadTimer);
    this.#reloadAll = false;
    clearTimeout(this.#refetchTimer);
    this.#refetchQueue.clear();
    this.#projectRefetch.clear();
    this.cancelRefetchRetry();
    this.#laterAsked.clear();
    clearInterval(this.#clock);
    clearTimeout(this.#drainTimer);
    this.#drainTimer = undefined;
    this.#incoming = [];
    this.#recentEvents = [];
    this.#dbGeneration = '';
    this.lastEventId = '';
  }

  // Hooks overridden by BoardItems to isolate optimistic mutations from server snapshots/events.
  protected beforeItemEvent(_id: string) {}
  protected afterItemEvent(_id: string, _ev: SlateEvent) {}
  protected reapplyPendingAll() {}
  protected reapplyPendingFor(_ids: string[]) {}

  /** Replay newer item-level SSE events over a full snapshot load, then re-overlay pending writes. */
  protected override afterSnapshotLoad(snapshotCursor: string) {
    if (snapshotCursor && snapshotCursor > this.lastEventId) {
      this.lastEventId = snapshotCursor;
    }
    if (this.#buffer === null) {
      this.#replayRecentOverSnapshot(null, snapshotCursor);
    }
    this.reapplyPendingAll();
  }

  /** Replay newer item-level SSE events over a targeted item refetch, then re-overlay pending writes. */
  protected override afterItemsRefetch(ids: string[], snapshotCursor: string) {
    if (snapshotCursor && snapshotCursor > this.lastEventId) {
      this.lastEventId = snapshotCursor;
    }
    this.#replayRecentOverSnapshot(new Set(ids), snapshotCursor);
    this.reapplyPendingFor(ids);
  }

  #replayRecentOverSnapshot(onlyIds: Set<string> | null, snapshotCursor: string) {
    for (const ev of this.#recentEvents) {
      if (!ev.item_id || !ev.id) continue;
      if (snapshotCursor && ev.id <= snapshotCursor) continue;
      if (onlyIds && !onlyIds.has(ev.item_id)) continue;
      const before = this.items[ev.item_id];
      const parentBefore = before?.parent_id;
      this.beforeItemEvent(ev.item_id);
      applyEvent(this, ev);
      this.afterItemEvent(ev.item_id, ev);
      this.sync(ev.item_id);
      const snap = (ev.after ?? ev.before) as { parent_id?: string } | null;
      this.sync(parentBefore ?? this.items[ev.item_id]?.parent_id ?? snap?.parent_id);
    }
  }

  #scheduleRetry() {
    clearTimeout(this.#retryTimer);
    const delay = Math.min(30_000, this.#backoff + Math.floor(Math.random() * this.#backoff * 0.25));
    this.#retryTimer = setTimeout(() => void this.#reconnect(), delay);
    this.#backoff = Math.min(this.#backoff * 2, 30_000);
  }

  #clearStallTimer() {
    clearTimeout(this.#stallTimer);
    this.#stallTimer = undefined;
    this.#watchdogArmed = false;
  }

  #touchStream(source: EventSource, arm = false) {
    if (this.#source !== source) return;
    if (arm) this.#watchdogArmed = true;
    if (!this.#watchdogArmed) return;
    clearTimeout(this.#stallTimer);
    this.#stallTimer = setTimeout(() => {
      if (this.#source !== source) return;
      this.#drop(source);
    }, this.#stallMs);
  }

  #reloadTimer: ReturnType<typeof setTimeout> | undefined;
  #reloadAll = false;

  /** Coalesce structure and full reloads. A full reload also loads the structure. */
  #scheduleReload(all: boolean) {
    this.#reloadAll ||= all;
    clearTimeout(this.#reloadTimer);
    this.#reloadTimer = setTimeout(() => {
      this.#reloadTimer = undefined;
      const all = this.#reloadAll;
      this.#reloadAll = false;
      const load = all ? this.loadAll() : this.loadStructure();
      load.catch((e) => this.loadFailed(all ? 'refresh the board' : 'refresh board structure', e));
    }, 100);
  }

  // --- live stream --------------------------------------------------------------------------

  /** Opens the stream. Resolves true once open/ready (the server's response has started, so
   * its subscription is in place), false if it fails first: #drop has scheduled the retry. */
  #connect(): Promise<boolean> {
    if (!this.token) return Promise.resolve(false);
    const params = new URLSearchParams(this.token === COOKIE_SESSION ? {} : { token: this.token });
    if (this.lastEventId) params.set('since', this.lastEventId);
    // One stream at a time: a source left open here would keep delivering events twice.
    this.#clearStallTimer();
    this.#source?.close();
    const source = new EventSource(`/api/v1/events/stream?${params}`);
    this.#source = source;
    return new Promise<boolean>((resolve) => {
      let settled = false;
      const markOpen = () => {
        if (this.#source !== source) return;
        this.conn = 'live';
        this.#touchStream(source);
        // A reconnected board is back; a starting one has its REST load still to come, so its
        // backoff only resets once it is ready (a server that answers the stream but fails
        // the load must not be hit every second).
        if (!settled && this.ready) {
          this.#backoff = 1000;
          void agents.refreshRoster((what, e) => this.loadFailed(what, e));
          if (this.openId) void liveActivity.load(this.openId);
        }
        if (!settled) {
          settled = true;
          resolve(true);
        }
      };
      source.onopen = markOpen;
      source.addEventListener('ready', (m) => {
        markOpen();
        this.#onReady(source, m as MessageEvent);
      });
      source.addEventListener('heartbeat', (m) => {
        this.#onHeartbeat(source, m as MessageEvent);
      });
      source.onmessage = (m) => this.#receive(source, m);
      // Named SSE events (`event: item.updated`) do not reach onmessage; listen by type prefix
      // through a catch-all: EventSource has no wildcard, so the server's types are listed.
      for (const type of EVENT_TYPES) source.addEventListener(type, (m) => this.#receive(source, m as MessageEvent));
      // Take over from EventSource's own retry: back off with jitter, and check the token first.
      source.onerror = () => {
        this.#drop(source);
        if (!settled) {
          settled = true;
          resolve(false);
        }
      };
    });
  }

  #onReady(source: EventSource, m: MessageEvent) {
    if (this.#source !== source) return;
    this.#touchStream(source, true);
    let frame: {
      cursor?: string;
      head?: string;
      generation?: string;
      stale?: boolean;
      ping_seconds?: number;
    };
    try {
      frame = JSON.parse(m.data);
    } catch {
      return;
    }
    if (typeof frame.ping_seconds === 'number' && frame.ping_seconds > 0) {
      this.#stallMs = Math.max(Math.round(frame.ping_seconds * 2500), 10_000);
      this.#touchStream(source, true);
    }
    const stale =
      frame.stale === true ||
      (!!this.#dbGeneration && !!frame.generation && frame.generation !== this.#dbGeneration) ||
      (!!this.lastEventId && (frame.head === '' || (!!frame.head && frame.head < this.lastEventId)));
    if (stale) {
      // Stale cursor or restored DB generation: reset cursor and reload cleanly.
      this.lastEventId = '';
      this.#dbGeneration = frame.generation ?? '';
      this.#recentEvents = [];
      if (this.ready) void this.start();
      return;
    }
    if (frame.generation) this.#dbGeneration = frame.generation;
    if (!this.lastEventId && frame.cursor) this.lastEventId = frame.cursor;
  }

  #onHeartbeat(source: EventSource, m: MessageEvent) {
    if (this.#source !== source) return;
    this.#touchStream(source, true);
    try {
      const frame = JSON.parse(m.data) as { cursor?: string };
      if (this.lastEventId && frame.cursor !== undefined && frame.cursor < this.lastEventId) {
        this.lastEventId = '';
        this.#recentEvents = [];
        if (this.ready) void this.start();
      }
    } catch {
      /* malformed heartbeat body: frame receipt still proved liveness */
    }
  }

  #drop(source: EventSource) {
    source.close();
    if (this.#source !== source) return;
    this.#clearStallTimer();
    this.#source = null;
    this.conn = 'reconnecting';
    // Before the board is ready there is no cursor worth resuming from: the load that was
    // under way no longer knows what it missed, so it starts over instead of reconnecting.
    if (!this.ready) return this.#retryStart();
    this.#scheduleRetry();
  }

  /** The backoff timer and the browser's `online` event can both ask while an earlier call
   * still checks the token; each goes on to #connect (which closes the stream before it) or
   * to start() (which a newer start overtakes), so one stream is left open either way. */
  async #reconnect() {
    if (!this.token) return;
    try {
      const fresh = await get<Me>('/me'); // a 401 signs out instead of retrying forever
      setWorkspaceTimezone(fresh.timezone);
      if (this.token === COOKIE_SESSION && JSON.stringify(fresh.access) !== JSON.stringify(this.me?.access)) {
        location.reload(); // scopes changed while disconnected: discard every content/blob cache
        return;
      }
    } catch (e) {
      if (e instanceof ApiError && e.status === 401) return;
      this.loadFailed('check the board connection', e);
      this.#scheduleRetry();
      return;
    }
    if (!this.lastEventId || !this.ready) {
      // No cursor (nothing tells us what we missed), or the board never got ready (the
      // `online` event found a start waiting to retry): reload from scratch behind the stream.
      await this.start();
      return;
    }
    void this.#connect();
  }

  #receive(source: EventSource, m: MessageEvent) {
    if (this.#source !== source) return;
    this.#touchStream(source);
    let ev: SlateEvent;
    try {
      ev = JSON.parse(m.data);
    } catch {
      this.flash('Could not read a live board update.');
      return;
    }
    // Not an event: what an agent is doing now. No id, so no cursor, no reducer, no refetch.
    if (ev.type === 'item.activity') {
      liveActivity.take(ev);
      return;
    }
    // Not a stored event: the server's periodic update check found a newer build for admins.
    if (ev.type === 'updates.available') {
      updates.takeEvent(ev);
      return;
    }
    if (!ev.id || ev.id <= this.lastEventId) return;
    this.lastEventId = ev.id;
    this.#recentEvents.push(ev);
    if (this.#recentEvents.length > 500) this.#recentEvents.splice(0, this.#recentEvents.length - 500);
    if (this.#buffer) this.#buffer.push(ev);
    else {
      this.#incoming.push(ev);
      this.#scheduleDrain();
    }
  }

  // Live events are applied in batches. Every applied batch re-runs the views over every item
  // (about 100 ms at 20,000 items), so ten agents writing 40 changes a second would keep the
  // page busy forever if each event re-ran them. A lone event applies at once; while events
  // keep coming the board spends at most half its time catching up (docs/PERFORMANCE.md).
  #incoming: SlateEvent[] = [];
  #drainTimer: ReturnType<typeof setTimeout> | undefined;
  #drainCost = 0;
  #drainEnd = 0;

  #scheduleDrain() {
    if (this.#drainTimer !== undefined) return;
    const wait = Math.max(0, this.#drainEnd + this.#drainCost - performance.now());
    this.#drainTimer = setTimeout(() => this.#drain(), wait);
  }

  #drain() {
    this.#drainTimer = undefined;
    const batch = this.#incoming;
    this.#incoming = [];
    const start = performance.now();
    try {
      for (const ev of batch) this.#apply(ev);
      flushSync(); // render now, so the cost below includes the views and the DOM
    } finally {
      this.#drainEnd = performance.now();
      this.#drainCost = Math.min(500, this.#drainEnd - start);
      if (this.#incoming.length) this.#scheduleDrain();
    }
  }

  /** Other modules (the inbox) hear every event the board applies. Returns an unsubscribe. */
  #listeners = new Set<(ev: SlateEvent) => void>();
  onEvent(fn: (ev: SlateEvent) => void): () => void {
    this.#listeners.add(fn);
    return () => this.#listeners.delete(fn);
  }

  #apply(ev: SlateEvent) {
    for (const fn of this.#listeners) fn(ev);
    // This account's board prefs changed, here or on another device: show the same thing.
    if (ev.type === 'account.prefs_changed' && this.me && ev.subject_id === this.me.account.id) {
      const leadDays = this.prefs.lead_days;
      this.me.prefs = this.takePrefs((ev.after ?? {}) as Prefs);
      applyLook(this.me.prefs);
      if (this.prefs.lead_days !== leadDays) this.refreshLater();
      return;
    }
    if (ev.type === 'settings.changed' && ev.field === 'inbox_list_id' && this.me) {
      const next = typeof ev.after === 'string' ? ev.after : null;
      this.me.inbox_list_id = next && this.levelOn(next) === 'edit' ? next : null;
    }
    if (ev.type === 'settings.changed' && ev.field === 'ai.config' && this.me) {
      const next = (ev.after as { active?: boolean } | null)?.active;
      if (typeof next === 'boolean') this.me.ai_add = next;
    }
    if (ev.type === 'settings.changed' && ev.field === 'updates.channel' && this.canManage) {
      void updates.load(true);
    }
    // A share, role or privacy change about this account: what the board may show changed.
    if (affectsMyAccess(ev, this.me)) {
      if (this.token === COOKIE_SESSION && !ev.type.endsWith('.created')) {
        location.reload(); // discard docs, blobs, chat and details that may have lost access
        return;
      }
      clearTimeout(this.#accessTimer);
      this.#accessTimer = setTimeout(() => void this.#reloadAccess(), 100);
    }
    agents.onEvent(ev, (what, e) => this.loadFailed(what, e)); // the Agents page's roster and live feed
    if (dotsChangedBy(ev, this.me?.account.id)) {
      clearTimeout(this.#dotsTimer);
      this.#dotsTimer = setTimeout(() => void this.loadCommentDots(), 150);
    }
    if (ev.item_id && ev.type === 'item.run_requested') {
      const reason = (ev.after as { reason?: string } | null)?.reason;
      const item = this.items[ev.item_id];
      const blockedByState =
        reason === 'due' &&
        item != null &&
        (item.waiting_on_account_id != null ||
          item.blocked ||
          item.agent?.state === 'review' ||
          item.agent?.state === 'failed' ||
          item.agent?.state === 'working');
      if (!blockedByState) this.runRequested[ev.item_id] = Date.parse(ev.at);
    }
    if (ev.item_id && ev.type === 'item.reported' && ev.item_id in this.runRequested) {
      const state = (ev.after as { state?: string } | null)?.state;
      if (state && state !== 'idle') delete this.runRequested[ev.item_id];
    }
    if (ev.type === 'item.approval_decided') {
      const actorHandle =
        this.accounts[ev.actor_id]?.handle ??
        (ev.actor_id === this.me?.account.id ? this.me.account.handle : null);
      liveActivity.onApprovalDecided(ev, actorHandle);
    }
    const before = ev.item_id ? this.items[ev.item_id] : undefined;
    const parentBefore = before?.parent_id;
    const listBefore = before?.list_id;
    if (ev.item_id) this.beforeItemEvent(ev.item_id);
    const fx = applyEvent(this, ev);
    if (ev.item_id) {
      this.afterItemEvent(ev.item_id, ev);
      this.sync(ev.item_id);
      // Subtask counts live on the parent.
      const snap = (ev.after ?? ev.before) as { parent_id?: string } | null;
      this.sync(parentBefore ?? this.items[ev.item_id]?.parent_id ?? snap?.parent_id);
    }
    for (const id of fx.refetch) this.#refetchQueue.add(id);
    if (fx.refetch.length) {
      clearTimeout(this.#refetchTimer);
      this.#refetchTimer = setTimeout(() => void this.#flushRefetch(), 50);
    }
    if (fx.views) {
      clearTimeout(this.#viewsTimer);
      this.#viewsTimer = setTimeout(() => void this.loadViews(), 50);
    }
    // Tag colours paint every pill on the board, not only the tag manager: a tag created or
    // recoloured elsewhere must reach an open board, or its pills keep the name-hash colour.
    if (fx.tags) {
      clearTimeout(this.#tagsTimer);
      this.#tagsTimer = setTimeout(() => void this.loadTags(), 50);
    }
    // Favorites are per account: only this board's own changes reload the bar.
    if (fx.favorites && ev.actor_id === this.me?.account.id) {
      clearTimeout(this.#favoritesTimer);
      this.#favoritesTimer = setTimeout(() => void this.loadFavorites(), 50);
    }
    if (fx.reload || fx.structure) this.#scheduleReload(fx.reload);
    else if (ev.item_id && ev.type.startsWith('item.')) {
      // Check both sides of a move or removal. Next step belongs to the server.
      const listAfter = this.items[ev.item_id]?.list_id;
      const snapshot = (ev.after ?? ev.before) as { list_id?: string } | null;
      const source = ev.field === 'list_id' && typeof ev.before === 'string' ? ev.before : undefined;
      if (this.#inProject(listBefore, listAfter, snapshot?.list_id, source)) {
        this.#scheduleReload(false);
      } else if (!listBefore && !listAfter && fx.refetch.includes(ev.item_id)) {
        // Restoring an uncached card can omit its list from the event.
        this.#projectRefetch.add(ev.item_id);
      }
    }
    // Someone joined or left a project: its names and its agents (the Ask default) changed.
    if (ev.type === 'section.participants_changed') {
      clearTimeout(this.#participantsTimer);
      this.#participantsTimer = setTimeout(() => void this.loadAccounts(), 100);
    }
    if (ev.type.startsWith('recurrence.') && ev.subject_id) {
      this.#ruleQueue.add(ev.subject_id);
      clearTimeout(this.#ruleTimer);
      this.#ruleTimer = setTimeout(() => {
        const ids = [...this.#ruleQueue];
        this.#ruleQueue.clear();
        for (const id of ids) void this.loadRule(id);
      }, 100);
    }
    if (this.openId && ev.item_id) {
      const touched = this.items[ev.item_id];
      if (ev.item_id === this.openId || touched?.parent_id === this.openId) {
        void this.refreshDetail();
      }
    }
  }

  #accessTimer: ReturnType<typeof setTimeout> | undefined;
  #participantsTimer: ReturnType<typeof setTimeout> | undefined;

  async #reloadAccess() {
    const gen = this.#startGen;
    try {
      const me = await get<Me>('/me');
      if (gen !== this.#startGen) return;
      if (this.me) me.prefs = this.me.prefs;
      this.me = me;
      setWorkspaceTimezone(me.timezone);
      await this.loadAll();
    } catch (e) {
      if (gen !== this.#startGen) return;
      this.loadFailed('refresh board access', e);
    }
  }

  async #flushRefetch() {
    const gen = this.#startGen;
    const ids = [...this.#refetchQueue];
    const pendingProjects = [...this.#projectRefetch];
    this.#refetchQueue.clear();
    this.#projectRefetch.clear();
    await this.refetchItems(ids);
    if (gen === this.#startGen && this.#inProject(...pendingProjects.map((id) => this.items[id]?.list_id))) {
      this.#scheduleReload(false);
    }
  }

  #inProject(...listIds: (string | undefined)[]) {
    const sections = listIds.map((id) => id && this.lists[id]?.section_id);
    return this.sections.some((section) => section.project && sections.includes(section.id));
  }
}
