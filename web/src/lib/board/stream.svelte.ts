// Signing in and out, the board's lifecycle and the live stream. Data flow: open the SSE
// stream first, buffer what it sends, load everything over REST, then apply the buffer
// and go live. `lastEventId` is the cursor for every reconnect, so a dropped connection
// loses nothing: the server names the cards that changed meanwhile and replays every other event
// (docs/live-stream.md). Each event goes through the pure reducer (lib/reducer.ts); what it
// cannot supply is fetched again here.

import { flushSync } from 'svelte';
import { applyDateTimePrefs, setWorkspaceSchedule, setWorkspaceTimezone } from '../timezone';
import { ApiError, SILENCE_MS, api, configure, get, noAnswer, post } from '../api';
import { cursorOf } from '../cursor';
import { agents } from '../agents.svelte';
import { affectsMyAccess } from '../permissions';
import { applyEvent } from '../reducer';
import { dotsChangedBy } from '../commentdots';
import { applyLook } from '../theme';
import { liveActivity } from '../liveactivity.svelte';
import { updates } from '../updates.svelte';
import { clearDrafts, clearPageDrafts, hasPageDrafts } from '../drafts';
import { disablePush } from '../push';
import type { Me, Prefs, SlateEvent } from '../types';
import { COOKIE_SESSION, inviteSecretFrom } from '../collaboration';
import { workspaceDay } from '../quickadd';
import { DEFAULT_LEAD_DAYS, laterTimeCame } from '../format';
import { withStorage } from '../storage';
import { TOKEN_KEY } from './state.svelte';
import { BoardLoad, REFETCH_CHUNK, REFETCH_RETRY_MS } from './load.svelte';
import { EVENT_TYPES, LOAD_SILENCE_MS, LOAD_STALL_MS, STREAM_READY_TIMEOUT_MS, STREAM_STALL_MS } from './events';

export { STREAM_READY_TIMEOUT_MS, STREAM_STALL_MS };

interface StreamControlPayload {
  cursor?: string;
  generation?: string;
  reset?: boolean;
}

export class BoardStream extends BoardLoad {
  #dotsTimer: ReturnType<typeof setTimeout> | undefined;
  #source: EventSource | null = null;
  #watchdogTimer: ReturnType<typeof setTimeout> | undefined;
  #buffer: SlateEvent[] | null = null;
  #backoff = 1000;
  #retryTimer: ReturnType<typeof setTimeout> | undefined;
  #refetchQueue = new Set<string>();
  /** When each Later card was last asked about, so a clock ahead of the server's cannot ask
   * every tick. */
  #laterAsked = new Map<string, number>();
  #projectRefetch = new Set<string>();
  #refetchTimer: ReturnType<typeof setTimeout> | undefined;
  /** The cards in the one refetch under way, and the open card's. */
  #refetching: string[] | null = null;
  #detailFlight: { id: string; again: boolean } | null = null;
  /** What the board must read again if the link drops before it is known to have arrived: `cards`
   * is what it shows beside the cards (known once the link has held for a heartbeat), `all` is
   * everything (known once a full load finished). */
  #unsettled: 'cards' | 'all' | null = null;
  #settleDue = false; // on this connection, once `ready` and the named cards are in
  #refetchSize = REFETCH_CHUNK;
  #clock: ReturnType<typeof setInterval> | undefined;
  #viewsTimer: ReturnType<typeof setTimeout> | undefined;
  #favoritesTimer: ReturnType<typeof setTimeout> | undefined;
  #tagsTimer: ReturnType<typeof setTimeout> | undefined;
  #ruleQueue = new Set<string>();
  #ruleTimer: ReturnType<typeof setTimeout> | undefined;

  constructor() {
    super();
    configure({
      token: () => this.token,
      onUnauthorized: () => this.signOut(),
      onArrival: (path) => this.#arrived(path),
    });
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

  /** True once this tab has signed out (401 or explicit sign-out), so TokenScreen does not
   * silently re-adopt an existing cookie on the same page before the user signs back in. */
  signedOut = false;

  async signIn(token: string): Promise<void> {
    this.signedOut = false;
    const secret = inviteSecretFrom(token);
    if (secret !== null) {
      // An invitation link (or its secret) pasted into the token box: the installed app has no
      // address bar, so this is how a guest signs it in. Cookie session, like the invite screen.
      const result = await api<{ section_id?: string | null }>('POST', '/invitations/accept', { secret }, null);
      withStorage((storage) => storage.setItem(TOKEN_KEY, COOKIE_SESSION)); // marker only; the credential is HttpOnly
      location.hash = result.section_id ? `#/section/${result.section_id}` : '#/home';
      location.reload();
      return;
    }
    await api('POST', '/session/exchange', { token }, null);
    const me = await api<Me>('GET', '/me', undefined, COOKIE_SESSION);
    setWorkspaceTimezone(me.timezone);
    setWorkspaceSchedule(me);
    applyDateTimePrefs(me.prefs);
    withStorage((storage) => storage.setItem(TOKEN_KEY, COOKIE_SESSION));
    this.token = COOKIE_SESSION;
    this.me = me; // App starts the board once it sees the session marker
  }

  /** Enter the board using the HttpOnly `slate_session` cookie (no secret in localStorage). */
  async adoptCookieSession(me?: Me): Promise<void> {
    this.signedOut = false;
    const resolved = me ?? (await api<Me>('GET', '/me', undefined, COOKIE_SESSION));
    setWorkspaceTimezone(resolved.timezone);
    setWorkspaceSchedule(resolved);
    applyDateTimePrefs(resolved.prefs);
    withStorage((storage) => storage.setItem(TOKEN_KEY, COOKIE_SESSION));
    this.token = COOKIE_SESSION;
    this.me = resolved;
  }

  async logout() {
    // Signing out is what people do on a computer others use, so nothing they wrote stays in it.
    const unsaved = !!this.me && hasPageDrafts(this.me.account.id);
    if (unsaved && !confirm('A page has text that was not saved. Sign out and delete it from this browser?')) return;
    if (this.token === COOKIE_SESSION) {
      try { await post('/session/logout'); } catch (e) { this.fail(e); return; }
    }
    // This browser stops showing the account's notifications along with the sign-in that added
    // it. Best effort: the server drops the device too, once that sign-in is revoked.
    await disablePush().catch(() => {});
    this.signOut();
    clearPageDrafts();
    location.reload(); // discard every scoped store and pending callback on account switch
  }

  #signOutListeners = new Set<() => void>();

  /** Invalidate scoped client caches synchronously, before identity is removed. No payload. */
  onSignOut(fn: () => void) {
    this.#signOutListeners.add(fn);
    return () => { this.#signOutListeners.delete(fn); };
  }

  signOut() {
    this.signedOut = true;
    setWorkspaceTimezone();
    setWorkspaceSchedule();
    applyDateTimePrefs();
    for (const fn of this.#signOutListeners) fn();
    withStorage((storage) => storage.removeItem(TOKEN_KEY));
    clearDrafts();
    this.token = null;
    this.me = null;
    this.authenticated = false;
    this.ready = false;
    this.#endWait();
    this.dbGeneration = '';
    this.#stop();
    this.forget();
    agents.resetRoster();
    liveActivity.reset();
    updates.reset();
  }

  // --- lifecycle ----------------------------------------------------------------------------

  // Each start() (first load, pull to refresh, a retry) takes a generation; #stop() bumps it,
  // so a start overtaken by a newer one, or by signOut, gives up at its next await.
  #startGen = 0;

  #stallTimer: ReturnType<typeof setTimeout> | undefined;
  #startFailed = false;

  /** Give the first load LOAD_STALL_MS from now to bring something. */
  #waitForData() {
    clearTimeout(this.#stallTimer);
    this.stalled = false;
    this.#stallTimer = setTimeout(() => (this.stalled = true), LOAD_STALL_MS);
  }

  /** Part of an answer came down. After a failed start only the tasks count: a server that answers
   * `/me` and refuses the rest on every retry is not reached. */
  #arrived(path: string) {
    if (this.ready || !this.token || (this.#startFailed && path.split('?')[0] !== '/items')) return;
    this.#waitForData();
  }

  #endWait() {
    clearTimeout(this.#stallTimer);
    this.stalled = false;
    this.#startFailed = false;
  }

  /** Stream first (buffering), then load, then apply the buffer: no gap, no reload loop. A board
   * with nothing up yet loads its open tasks first and the rest once they show.
   * The REST reads wait for the stream to be open, so an event committed between them and the
   * subscription cannot fall between the two. A failed start (any error but a 401, or the
   * stream dropping before the board is ready) retries with the reconnect backoff. */
  async start() {
    this.#stop();
    if (!this.ready && !this.#startFailed) this.#waitForData();
    const gen = this.#startGen;
    this.#buffer = [];
    try {
      // Migrate a legacy raw token stored in localStorage (or injected by an E2E harness) into an
      // HttpOnly cookie session once before opening SSE so no secret stays in localStorage or URLs.
      if (this.token && this.token !== COOKIE_SESSION && this.token.startsWith('slate_')) {
        await api('POST', '/session/exchange', { token: this.token }, null);
        if (gen !== this.#startGen) return;
        withStorage((storage) => storage.setItem(TOKEN_KEY, COOKIE_SESSION));
        this.token = COOKIE_SESSION;
      }
      // Open first: once the stream is open the server holds its subscription, so everything
      // committed from here on reaches the buffer. A drop before that scheduled a retry.
      if (!(await this.#connect())) return;
      if (gen !== this.#startGen) return;
      const accountsGen = this.beginAccountsLoad();
      const loadMe = get<Me>('/me', { giveUpAfter: LOAD_SILENCE_MS }).then((me) => {
        if (gen !== this.#startGen) return;
        this.me = me;
        setWorkspaceTimezone(me.timezone);
        setWorkspaceSchedule(me);
        applyDateTimePrefs(me.prefs);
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
      if (this.partial) void this.loadRest();
      this.#endWait();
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
    if (!this.ready) {
      this.authenticated = false;
      this.#startFailed = true;
    }
    this.#buffer = null;
    // The buffer is gone but the cursor already moved past what it held (and a pull to refresh
    // closed the old stream before it): with no cursor, the retry is always a full start.
    this.lastEventId = '';
    this.resetConvergenceState();
    this.#clearWatchdog();
    this.#source?.close();
    this.#source = null;
    this.conn = 'reconnecting';
    clearTimeout(this.#retryTimer);
    this.#retryTimer = setTimeout(() => void this.#reconnect(), this.#nextRetryDelay());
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
    this.#clearWatchdog();
    this.#source?.close();
    this.#source = null;
    clearTimeout(this.#retryTimer);
    clearTimeout(this.#reloadTimer);
    this.#reloadAll = false;
    clearTimeout(this.#accessTimer);
    clearTimeout(this.#refetchTimer);
    this.#refetchQueue.clear();
    this.#projectRefetch.clear();
    this.#refetching = null;
    this.#detailFlight = null;
    this.#unsettled = null;
    this.#settleDue = false;
    this.#refetchSize = REFETCH_CHUNK;
    this.cancelRefetchRetry();
    this.#laterAsked.clear();
    clearInterval(this.#clock);
    clearTimeout(this.#drainTimer);
    this.#drainTimer = undefined;
    this.#incoming = [];
    this.lastEventId = '';
    this.resetConvergenceState();
  }

  #reloadTimer: ReturnType<typeof setTimeout> | undefined;
  #reloadAll = false;

  /** The wait before a reload that got no answer is asked for again: 2 s, then twice the last. */
  #nextTry = (wait: number) => Math.min(30_000, Math.max(REFETCH_RETRY_MS, wait * 2));

  /** Coalesce structure and full reloads. A full reload also loads the structure. */
  #scheduleReload(all: boolean, wait = 100) {
    if (!all && this.#settleDue) return; // read once, when the cards are in
    this.#reloadAll ||= all;
    clearTimeout(this.#reloadTimer);
    this.#reloadTimer = setTimeout(() => {
      this.#reloadTimer = undefined;
      const all = this.#reloadAll;
      this.#reloadAll = false;
      if (all) this.#unsettled = 'all';
      const load = all ? this.loadAll().then(() => this.#loadedAll()) : this.loadStructure();
      const gen = this.#startGen;
      load.catch((e) => {
        this.loadFailed(all ? 'refresh the board' : 'refresh board structure', e);
        if (noAnswer(e) && gen === this.#startGen) this.#scheduleReload(all, this.#nextTry(wait));
      });
    }, wait);
  }

  // --- live stream --------------------------------------------------------------------------

  #nextRetryDelay(): number {
    const base = this.#backoff;
    this.#backoff = Math.min(this.#backoff * 2, 30_000);
    // Symmetric ±20% jitter so reconnecting tabs do not stampede together after a restart.
    const factor = 0.8 + Math.random() * 0.4;
    return Math.min(30_000, Math.max(200, Math.round(base * factor)));
  }

  #clearWatchdog() {
    clearTimeout(this.#watchdogTimer);
    this.#watchdogTimer = undefined;
  }

  #armWatchdog(source: EventSource, ms: number, onStall?: () => void) {
    this.#clearWatchdog();
    this.#watchdogTimer = setTimeout(() => {
      this.#watchdogTimer = undefined;
      if (this.#source !== source) return;
      this.#drop(source);
      onStall?.();
    }, ms);
  }

  #resetForStaleTimeline(nextGeneration: string) {
    this.dbGeneration = nextGeneration;
    this.lastEventId = '';
    this.ready = false;
    this.items = {};
    this.syncAll([]);
    this.resetConvergenceState();
    this.#clearWatchdog();
    this.#source?.close();
    this.#source = null;
    void this.start();
  }

  /** Opens the stream. Resolves true once the server's `ready` control event arrives (confirming
   * the durable log replay and bus subscription are in place), false if it fails or stalls first. */
  #connect(): Promise<boolean> {
    if (!this.token) return Promise.resolve(false);
    const params = new URLSearchParams();
    params.set('controls', '1');
    if (this.lastEventId) {
      params.set('since', this.lastEventId);
      params.set('coalesce', '1');
      if (this.dbGeneration) params.set('generation', this.dbGeneration);
    }
    // One stream at a time: a source left open here would keep delivering events twice.
    this.#clearWatchdog();
    this.#source?.close();
    const qs = params.toString();
    const source = new EventSource(qs ? `/api/v1/events/stream?${qs}` : '/api/v1/events/stream');
    this.#source = source;
    return new Promise<boolean>((resolve) => {
      let settled = false;
      const finish = (ok: boolean) => {
        if (settled) return;
        settled = true;
        resolve(ok);
      };
      this.#armWatchdog(source, STREAM_READY_TIMEOUT_MS, () => finish(false));
      source.onopen = () => {
        if (this.#source !== source) return;
        // Headers arrived; keep the ready-timeout watchdog armed until `ready` confirms the
        // server's durable log subscription, while allowing initial parallel REST reads to proceed.
        this.#armWatchdog(source, STREAM_READY_TIMEOUT_MS);
        this.#linkIsBack();
        finish(true);
      };
      source.addEventListener('ready', (m) => {
        if (this.#source !== source) return;
        let ctrl: StreamControlPayload = {};
        try {
          ctrl = JSON.parse((m as MessageEvent).data || '{}') as StreamControlPayload;
        } catch {
          ctrl = {};
        }
        const genChanged = Boolean(
          this.dbGeneration &&
            typeof ctrl.generation === 'string' &&
            ctrl.generation !== this.dbGeneration,
        );
        const cursorRegressed = Boolean(
          this.lastEventId &&
            typeof ctrl.cursor === 'string' &&
            ctrl.cursor !== '' &&
            ctrl.cursor < this.lastEventId,
        );
        if (ctrl.reset || genChanged || cursorRegressed) {
          finish(false);
          this.#resetForStaleTimeline(typeof ctrl.generation === 'string' ? ctrl.generation : '');
          return;
        }
        if (typeof ctrl.generation === 'string' && ctrl.generation) {
          this.dbGeneration = ctrl.generation;
        }
        // Everything up to here has arrived, the changes that came as `items.changed` too.
        if (typeof ctrl.cursor === 'string' && ctrl.cursor > this.lastEventId) {
          this.lastEventId = ctrl.cursor;
        }
        this.conn = 'live';
        this.#armWatchdog(source, STREAM_STALL_MS);
        // A reconnected board is back; a starting one has its REST load still to come, so its
        // backoff only resets once it is ready (a server that answers the stream but fails
        // the load must not be hit every second).
        if (this.ready) {
          this.#backoff = 1000;
          void agents.refreshRoster((what, e) => this.loadFailed(what, e));
          if (this.openId) void liveActivity.load(this.openId);
          this.#refreshOpen();
          this.#settleDue = this.#unsettled !== null || this.partial;
          this.#settle();
        }
        finish(true);
      });
      source.addEventListener('heartbeat', (m) => {
        if (this.#source !== source) return;
        this.#armWatchdog(source, STREAM_STALL_MS);
        let ctrl: StreamControlPayload = {};
        try {
          ctrl = JSON.parse((m as MessageEvent).data || '{}') as StreamControlPayload;
        } catch {
          return;
        }
        const genChanged = Boolean(
          this.dbGeneration &&
            typeof ctrl.generation === 'string' &&
            ctrl.generation !== this.dbGeneration,
        );
        const cursorRegressed = Boolean(
          this.lastEventId &&
            typeof ctrl.cursor === 'string' &&
            (ctrl.cursor === '' || ctrl.cursor < this.lastEventId),
        );
        if (genChanged || cursorRegressed) {
          this.#resetForStaleTimeline(typeof ctrl.generation === 'string' ? ctrl.generation : '');
          return;
        }
        if (typeof ctrl.generation === 'string' && ctrl.generation) {
          this.dbGeneration = ctrl.generation;
        }
        if (this.#unsettled === 'cards' && !this.#settleDue) this.#unsettled = null;
        this.#refetchSize = REFETCH_CHUNK;
      });
      source.onmessage = (m) => this.#receive(source, m);
      // Named SSE events (`event: item.updated`) do not reach onmessage; listen by type prefix
      // through a catch-all: EventSource has no wildcard, so the server's types are listed.
      for (const type of EVENT_TYPES) source.addEventListener(type, (m) => this.#receive(source, m));
      // Take over from EventSource's own retry: back off, and check the token first.
      source.onerror = () => {
        this.#drop(source);
        finish(false);
      };
    });
  }

  #drop(source: EventSource) {
    source.close();
    if (this.#source !== source) return;
    this.#clearWatchdog();
    this.#source = null;
    this.conn = 'reconnecting';
    // Before the board is ready there is no cursor worth resuming from: the load that was
    // under way no longer knows what it missed, so it starts over instead of reconnecting.
    if (!this.ready) return this.#retryStart();
    clearTimeout(this.#retryTimer);
    this.#retryTimer = setTimeout(() => void this.#reconnect(), this.#nextRetryDelay());
  }

  /** The backoff timer and the browser's `online` event can both ask while an earlier call
   * still checks the token; each goes on to #connect (which closes the stream before it) or
   * to start() (which a newer start overtakes), so one stream is left open either way. */
  async #reconnect() {
    if (!this.token) return;
    let meCursor: string | null = null;
    try {
      const fresh = await get<Me>('/me', { giveUpAfter: SILENCE_MS }); // a 401 signs out instead of retrying forever
      meCursor = cursorOf(fresh);
      setWorkspaceTimezone(fresh.timezone);
      setWorkspaceSchedule(fresh);
      if (this.token === COOKIE_SESSION && JSON.stringify(fresh.access) !== JSON.stringify(this.me?.access)) {
        location.reload(); // scopes changed while disconnected: discard every content/blob cache
        return;
      }
    } catch (e) {
      if (e instanceof ApiError && e.status === 401) return;
      this.loadFailed('check the board connection', e);
      clearTimeout(this.#retryTimer);
      this.#retryTimer = setTimeout(() => void this.#reconnect(), this.#nextRetryDelay());
      return;
    }
    if (this.lastEventId && meCursor && (meCursor === '0' || meCursor < this.lastEventId)) {
      // Server cursor regressed (e.g. restored backup or fresh database): reload from scratch.
      this.#resetForStaleTimeline('');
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
    if (this.#source === source) {
      this.#armWatchdog(source, STREAM_STALL_MS);
    }
    let ev: SlateEvent;
    try {
      ev = JSON.parse(m.data);
    } catch {
      this.fail('Could not read a live board update.');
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
    if (ev.type === 'items.changed') {
      if (this.#source === source) this.#catchUp((ev as unknown as { ids: string[] | null }).ids);
      return;
    }
    if (!ev.id || ev.id <= this.lastEventId) return;
    this.lastEventId = ev.id;
    // A long replay over a link that keeps dropping gets a little further each time: try again
    // soon, not later and later.
    if (this.ready) this.#backoff = 1000;
    if (this.#buffer) this.#buffer.push(ev);
    else {
      this.#incoming.push(ev);
      this.#scheduleDrain();
    }
  }

  // --- catching up --------------------------------------------------------------------------

  /** What changed while the board was away: the cards to fetch again, or null when its own access
   * did and everything may differ. It comes before the replay and moves no cursor, so a link that
   * drops before `ready` brings it again. */
  #catchUp(ids: string[] | null) {
    this.#unsettled = ids && this.#unsettled !== 'all' ? 'cards' : 'all';
    this.#settleDue = true;
    // Asked for while away, or answered: a fresh load would know only what the card says.
    if (!ids) this.runRequested = {};
    for (const id of ids ?? []) {
      delete this.runRequested[id];
      this.#refetchQueue.add(id);
    }
    void this.#flushRefetch();
  }

  /** Once per catch-up, what each missed event would have asked for: the nav, the dots and
   * whatever else is on screen. The cards go first: on a slow link the rest would only delay
   * them. A link that drops again may cut any of these off, so they are asked for on each
   * reconnect until it holds. */
  #settle() {
    if (!this.#settleDue || this.conn !== 'live' || this.#refetching || this.#refetchQueue.size) return;
    this.#settleDue = false;
    if (this.#unsettled === 'all') this.#scheduleAccessReload();
    else {
      this.#scheduleReload(false);
      this.#scheduleDots();
      if (this.partial) void this.loadRest();
    }
    void agents.caughtUp((what, e) => this.loadFailed(what, e));
    for (const fn of this.#listeners) fn({ type: 'items.changed' } as SlateEvent);
  }

  /** A full load finished; what it starts and does not wait for (the dots) may still be on its way. */
  #loadedAll() {
    if (this.#unsettled === 'all') this.#unsettled = 'cards';
  }

  /** A request from before a drop may never be answered: what it asked for goes out again, fewer
   * cards at a time, as an answer that did not fit between two drops would not fit the next time. */
  #linkIsBack() {
    const cut = [...(this.#refetching ?? []), ...this.takeRefetchRetry()];
    if (cut.length) this.#refetchSize = Math.max(25, this.#refetchSize / 2);
    for (const id of cut) this.#refetchQueue.add(id);
    this.#refetching = null;
    this.#detailFlight = null;
    // The finished tasks a first load still waits for: that answer is from before the drop, and no
    // replayed event would correct it. #settle asks again.
    this.cancelRest();
    void this.#flushRefetch();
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
    this.recordAppliedEvent(ev);
    for (const fn of this.#listeners) fn(ev);
    // This account's board prefs changed, here or on another device: show the same thing.
    if (ev.type === 'account.prefs_changed' && this.me && ev.subject_id === this.me.account.id) {
      const leadDays = this.prefs.lead_days;
      this.me.prefs = this.takePrefs((ev.after ?? {}) as Prefs);
      applyLook(this.me.prefs);
      applyDateTimePrefs(this.me.prefs);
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
    if (ev.type === 'settings.changed' && ev.field === 'workspace.schedule' && this.me) {
      const next = ev.after as {
        timezone?: string;
        default_due_time?: string;
        agent_start_time?: string;
      } | null;
      if (next) {
        setWorkspaceSchedule({ ...next, workspace_timezone: next.timezone ?? this.me.workspace_timezone });
        this.me.workspace_timezone = next.timezone ?? this.me.workspace_timezone;
        this.me.default_due_time = next.default_due_time ?? this.me.default_due_time;
        this.me.agent_start_time = next.agent_start_time ?? this.me.agent_start_time;
        if (next.timezone && !this.me.account.timezone) this.useTimezone(null);
      }
    }
    // A share, role or privacy change about this account: what the board may show changed.
    if (affectsMyAccess(ev, this.me)) {
      if (this.token === COOKIE_SESSION && !ev.type.endsWith('.created')) {
        location.reload(); // discard docs, blobs, chat and details that may have lost access
        return;
      }
      this.#scheduleAccessReload();
    }
    agents.onEvent(ev, (what, e) => this.loadFailed(what, e)); // the Agents page's roster and live feed
    if (dotsChangedBy(ev, this.me?.account.id)) this.#scheduleDots();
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
    if (ev.item_id && ev.type === 'item.reported') {
      this.supersedePendingField(ev.item_id, 'agent');
    }
    if (
      ev.item_id &&
      (ev.type === 'item.commented' ||
        ev.type === 'comment.edited' ||
        ev.type === 'comment.deleted' ||
        ev.type === 'comment.shared' ||
        ev.type === 'comment.unshared')
    ) {
      this.latestCommentGen.set(ev.item_id, (this.latestCommentGen.get(ev.item_id) ?? 0) + 1);
    }
    const before = ev.item_id ? (this.committedItem(ev.item_id) ?? this.items[ev.item_id]) : undefined;
    const parentBefore = before?.parent_id;
    const listBefore = before?.list_id;
    this.swapToCommitted(ev.item_id);
    const fx = applyEvent(this, ev);
    this.reapplyPending(ev.item_id);
    if (ev.item_id) {
      this.sync(ev.item_id);
      // Subtask counts live on the parent.
      const snap = (ev.after ?? ev.before) as { parent_id?: string } | null;
      this.sync(parentBefore ?? this.items[ev.item_id]?.parent_id ?? snap?.parent_id);
    } else if (ev.type === 'list.custom_field_deleted' && ev.subject_id) {
      for (const it of Object.values(this.items)) {
        if (it.list_id === ev.subject_id) this.sync(it.id);
      }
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
        this.#refreshOpen();
      }
    }
  }

  #scheduleDots() {
    clearTimeout(this.#dotsTimer);
    this.#dotsTimer = setTimeout(() => void this.loadCommentDots(), 150);
  }

  #scheduleAccessReload(wait = 100) {
    this.#unsettled = 'all';
    clearTimeout(this.#accessTimer);
    this.#accessTimer = setTimeout(() => void this.#reloadAccess(wait), wait);
  }

  /** The open card changed. One fetch at a time: changes that come meanwhile share the next. */
  #refreshOpen() {
    const id = this.openId;
    if (!id) return;
    if (this.#detailFlight?.id === id) {
      this.#detailFlight.again = true;
      return;
    }
    const flight = (this.#detailFlight = { id, again: false });
    void this.refreshDetail().then(() => {
      if (this.#detailFlight !== flight) return;
      this.#detailFlight = null;
      if (flight.again) this.#refreshOpen();
    });
  }

  #accessTimer: ReturnType<typeof setTimeout> | undefined;
  #participantsTimer: ReturnType<typeof setTimeout> | undefined;

  async #reloadAccess(wait: number) {
    const gen = this.#startGen;
    try {
      const me = await get<Me>('/me', { giveUpAfter: SILENCE_MS });
      if (this.me) me.prefs = this.me.prefs;
      this.me = me;
      setWorkspaceTimezone(me.timezone);
      setWorkspaceSchedule(me);
      await this.loadAll();
      this.#loadedAll();
    } catch (e) {
      this.loadFailed('refresh board access', e);
      if (noAnswer(e) && gen === this.#startGen) this.#scheduleAccessReload(this.#nextTry(wait));
    }
  }

  /** Fetch the queued cards, one request at a time: on a slow link the changes that arrive
   * meanwhile share the next one instead of each starting their own. */
  async #flushRefetch() {
    while (this.#refetchQueue.size && !this.#refetching) {
      const ids = [...this.#refetchQueue].slice(0, this.#refetchSize);
      for (const id of ids) this.#refetchQueue.delete(id);
      this.#refetching = ids;
      await this.refetchItems(ids);
      if (this.#refetching !== ids) return; // a restart or a reconnect took over
      this.#refetching = null;
      const projects = ids.filter((id) => this.#projectRefetch.delete(id));
      if (this.#inProject(...projects.map((id) => this.items[id]?.list_id))) this.#scheduleReload(false);
    }
    this.#settle();
  }

  #inProject(...listIds: (string | undefined)[]) {
    const sections = listIds.map((id) => id && this.lists[id]?.section_id);
    return this.sections.some((section) => section.project && sections.includes(section.id));
  }
}
