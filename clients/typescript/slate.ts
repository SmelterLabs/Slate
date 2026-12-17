// A one-file TypeScript client for Slate. Copy it next to your agent; it needs only `fetch`
// (Node 18+, Deno, Bun, browsers).
//
//   import { Slate, SlateError } from './slate';
//
//   const slate = new Slate('https://slate.example.com', token, { sessionRef: 'nightly-42' });
//   let task = await slate.next({ wait: 30, kinds: ['task'] });
//   while (task?.item && task.lease?.run_id) {
//     // ... do the work; slate.heartbeat(task.item.id) if it takes long
//     await slate.finish(task.item.id, 'done', 'Shipped: https://...', { run_id: task.lease.run_id });
//     task = await slate.next({ wait: 30, kinds: ['task'] });
//   }
//
// Or let it run the loop: `await slate.workForever(handle)`. React instead of polling with
// `slate.agentStream()`: news that concerns you and hints that work is free.
//
// Like the Python client: ETag cache (a `304` returns the remembered body), the check-in
// cursor kept for you (`since`), `429` retried after `Retry-After`, errors thrown as
// `SlateError` with `status` and `detail`. Docs: docs/agents/quickstart.md in the Slate repo.

export type Json = null | boolean | number | string | Json[] | { [key: string]: Json };
export type Item = { id: string; title: string; [key: string]: unknown };
export type SlateEvent = {
  id: string;
  type: string;
  item_id: string | null;
  actor_id: string;
  source: 'ui' | 'api' | 'mcp' | 'system';
  field: string | null;
  before: unknown;
  after: unknown;
  session_ref: string | null;
  at: string;
};
export type News = SlateEvent & { why: string; item_title: string | null };
export type Checkin = { queue: Item[]; news: News[]; next_since: string | null };
export type ReportState = 'working' | 'blocked' | 'review' | 'done' | 'idle';
export type AskQuestion = { question: string; options?: string[] };
type AskOptions = { questions?: AskQuestion[]; question?: string; options?: string[] };
export type ReportOptions = AskOptions & {
  run_id?: string;
  progress?: number;
  comment?: boolean;
  complete?: boolean;
  waiting_on?: string;
  assign_me?: boolean;
  claim?: boolean;
  /** One line of where the card stands, 1 to 140 characters. A working report leaves it. */
  status?: string;
};
export type WorkKind = 'task' | 'chat' | 'doc';
export type Lease = {
  run_id: string | null;
  item_id: string;
  account_id: string;
  claimed_at: string;
  until: string;
  state?: 'working' | 'expired';
};
export type ChatLease = {
  run_id: string | null;
  account_id: string;
  claimed_at: string | null;
  until: string | null;
};
export type ChatTurn = {
  channel: string;
  channel_name: string;
  thread_id: string | null;
  message_id: string;
  since_id: string;
  message: Record<string, unknown>;
  messages: Record<string, unknown>[];
  lease: ChatLease;
};
export type DocMention = {
  excerpt: string;
  by_id: string;
  by_handle: string | null;
  by_kind: 'person' | 'agent' | null;
  comment: Record<string, unknown> | null;
};
export type DocTurn = {
  doc_id: string;
  title: string;
  kind: 'page' | 'file' | string;
  path: Record<string, unknown>[];
  thread_id: string | null;
  comment_id: string | null;
  mention: DocMention;
  section_md: string;
  body_chars: number;
  comments: Record<string, unknown>[];
  may: { reply: boolean; edit: boolean };
  lease: ChatLease;
};
export type NextWhy = 'assigned' | 'waiting_on_you' | 'asked' | 'pool' | 'mentioned';
export type Attempt = {
  kind: WorkKind;
  key: string;
  state: 'working' | 'expired';
  run_digest: string | null;
  item_id: string | null;
  channel: string | null;
  doc_id: string | null;
  thread_id: string | null;
  claimed_at: string | null;
  until: string | null;
  reconciliation_required: boolean;
};
export type StopSignal = { by: string | null; by_id?: string; at: string };
export type SteeringMessage = { id: string; body_md?: string; [key: string]: unknown };
export type NextOptions = {
  kinds?: WorkKind[];
  run_id?: string;
  claim_id?: string;
  item_id?: string;
  channel?: string;
  doc_id?: string;
  thread_id?: string;
  wait?: number;
  lease_seconds?: number;
  pool?: boolean;
  list_id?: string;
  section_id?: string;
  tag?: string;
  resume?: boolean;
  note?: string;
  context?: boolean;
};
type WorkBase = {
  resumed: boolean;
  why: NextWhy | null;
  context: unknown[];
  asks?: Record<string, unknown>[];
  reply?: Record<string, unknown> | null;
  thread?: { account_id: string; ref: string; url?: string | null } | null;
  remaining: number;
};
export type TaskWork = WorkBase & {
  kind: 'task';
  item: Item;
  lease: Lease;
  brief?: string | null;
  chat: null;
  doc: null;
};
export type ChatWork = WorkBase & {
  kind: 'chat';
  item: null;
  lease: null;
  brief?: null;
  chat: ChatTurn;
  doc: null;
};
export type DocWork = WorkBase & {
  kind: 'doc';
  item: null;
  lease: null;
  brief?: null;
  chat: null;
  doc: DocTurn;
};
export type EmptyWork = WorkBase & {
  kind: null;
  item: null;
  lease: null;
  brief?: null;
  chat: null;
  doc: null;
};
export type WorkPayload = TaskWork | ChatWork | DocWork | EmptyWork;
export type Task = WorkPayload;
export type Outcome = 'done' | 'review' | 'later' | 'ask' | 'answered' | 'failed' | 'blocked' | 'release';
export type FinishOptions = AskOptions & {
  run_id?: string;
  /** One line of where the card stands, 1 to 140 characters. Review needs it; ask does not. */
  status?: string;
  hand_to?: string;
  waiting_on?: string;
  progress?: number;
  comment?: boolean;
  /** With review or blocked: a link to where the work is. */
  url?: string;
  /** What you say back to whoever asked; answered needs it. */
  reply?: string;
  /** The session this work ran in, in your runtime: `{ ref, url? }`. */
  thread?: { ref: string; url?: string };
  /** Mid-run steering message ids read before finishing. */
  seen?: string[];
};
export type StreamMessage = { event: 'news' | 'work' | 'control'; id: string | null; data: Record<string, unknown> };
export type BatchOp = { tool: string; action?: string; params?: Record<string, unknown>; ref?: string };
type Params = Record<string, string | number | boolean | string[] | null | undefined>;

export class SlateError extends Error {
  constructor(
    readonly status: number,
    readonly detail: unknown,
    readonly failedOp?: number,
  ) {
    super(`${status}: ${typeof detail === 'string' ? detail : JSON.stringify(detail)}`);
    this.name = 'SlateError';
  }
}

export type SlateOptions = {
  /** Recorded on every event your calls write (X-Slate-Session-Ref). */
  sessionRef?: string;
  /** Resume the check-in cursor from a previous run. */
  since?: string;
  maxRetries?: number;
  fetch?: typeof fetch;
  sleep?: (ms: number) => Promise<void>;
};

export class Slate {
  readonly api: string;
  since: string | null;
  maxRetries: number;
  lastStatus = 0;
  #headers: Record<string, string>;
  #fetch: typeof fetch;
  #sleep: (ms: number) => Promise<void>;
  #etags = new Map<string, { etag: string; body: unknown }>();

  /** `baseUrl` is the board's address (`https://host:port`), without `/api/v1`. */
  constructor(baseUrl: string, token: string, opts: SlateOptions = {}) {
    this.api = baseUrl.replace(/\/+$/, '') + '/api/v1';
    this.#headers = { Authorization: `Bearer ${token}` };
    if (opts.sessionRef) this.#headers['X-Slate-Session-Ref'] = opts.sessionRef;
    this.since = opts.since ?? null;
    this.maxRetries = opts.maxRetries ?? 3;
    this.#fetch = opts.fetch ?? globalThis.fetch.bind(globalThis);
    this.#sleep = opts.sleep ?? ((ms) => new Promise((r) => setTimeout(r, ms)));
  }

  // --- transport ------------------------------------------------------------------------

  /** One call. Resolves to the decoded JSON (null for 204). GETs use the ETag cache. */
  async request<T = any>(method: string, path: string, opts: { params?: Params; body?: unknown } = {}): Promise<T> {
    const url = this.api + path + query(opts.params);
    const headers: Record<string, string> = { ...this.#headers };
    if (opts.body !== undefined) headers['Content-Type'] = 'application/json';
    const cached = method === 'GET' ? this.#etags.get(url) : undefined;
    if (cached) headers['If-None-Match'] = cached.etag;
    let res!: Response;
    for (let attempt = 0; ; attempt++) {
      res = await this.#fetch(url, {
        method,
        headers,
        body: opts.body === undefined ? undefined : JSON.stringify(opts.body),
      });
      this.lastStatus = res.status;
      if (res.status !== 429) break;
      if (attempt >= this.maxRetries) throw new SlateError(429, await detail(res));
      await this.#sleep(Number(res.headers.get('retry-after') ?? '1') * 1000);
    }
    if (res.status === 304 && cached) return cached.body as T;
    if (res.status >= 400) {
      const body = await res.json().catch(() => null);
      throw new SlateError(res.status, body?.detail ?? res.statusText, body?.failed_op);
    }
    if (res.status === 204) return null as T;
    const text = await res.text();
    const data = text ? JSON.parse(text) : null;
    const etag = res.headers.get('etag');
    if (method === 'GET' && etag) this.#etags.set(url, { etag, body: data });
    return data as T;
  }

  get<T = any>(path: string, params?: Params) {
    return this.request<T>('GET', path, { params });
  }
  post<T = any>(path: string, body?: unknown) {
    return this.request<T>('POST', path, { body: body ?? {} });
  }
  patch<T = any>(path: string, body: unknown) {
    return this.request<T>('PATCH', path, { body });
  }
  delete(path: string) {
    return this.request<null>('DELETE', path);
  }

  // --- who and what ---------------------------------------------------------------------

  me() {
    return this.get<{ account: { id: string; handle: string; kind: string }; scopes: string[]; token_id: string }>('/me');
  }

  /** Your queue and all news since the last check-in; advances `since`. */
  async checkin(limit = 50): Promise<Checkin> {
    const out: Checkin = { queue: [], news: [], next_since: this.since };
    for (;;) {
      const page = await this.get<Checkin & { has_more: boolean }>('/checkin', { since: this.since, limit });
      out.queue = page.queue;
      out.news.push(...page.news);
      if (page.next_since) this.since = page.next_since;
      out.next_since = this.since;
      if (!page.has_more) return out;
    }
  }

  agents() {
    return this.get<unknown[]>('/agents');
  }

  // --- items ----------------------------------------------------------------------------

  /** `GET /items` with filters: list_id, assignee, tag, status, q, fields: [...] */
  items(filters: Params = {}) {
    return this.get<Item[]>('/items', filters);
  }
  item(id: string) {
    return this.get<Item>(`/items/${encodeURIComponent(id)}`);
  }
  /** File ONE item (never children; pass parent_id for one subtask). */
  create(listId: string, title: string, fields: Record<string, unknown> = {}) {
    return this.post<Item>('/items', { list_id: listId, title, ...fields });
  }
  /** Change only these fields; null clears one. */
  update(id: string, changes: Record<string, unknown>) {
    return this.patch<Item>(`/items/${encodeURIComponent(id)}`, changes);
  }
  comment(id: string, bodyMd: string) {
    return this.post(`/items/${encodeURIComponent(id)}/comments`, { body_md: bodyMd });
  }

  // --- reports: the agent loop ----------------------------------------------------------

  report(id: string, state: ReportState, note?: string, opts: ReportOptions = {}) {
    return this.post<Item>(`/items/${encodeURIComponent(id)}/report`, {
      state,
      ...(note === undefined ? {} : { note }),
      ...opts,
    });
  }
  /** Take the item (and its assignment) unless another account holds it: SlateError 409. */
  claim(id: string, note?: string, opts: ReportOptions = {}) {
    return this.report(id, 'working', note, { ...opts, claim: true });
  }
  progress(id: string, note: string, percent?: number) {
    return this.report(id, 'working', note, percent === undefined ? {} : { progress: percent });
  }
  /** Blocked on an agent (`waitingOn`, its handle) or on nobody. A person is asked, not
   * waited on: use `ask`. */
  block(id: string, note: string, waitingOn?: string) {
    return this.report(id, 'blocked', note, waitingOn ? { waiting_on: waitingOn } : {});
  }
  /** Ask a person one question (one line, with 2 to 4 `options` to pick from if you like):
   * the card waits on them. `waitingOn` is their handle; left out, it is whoever asked you,
   * else the owner. Several questions: `report(id, 'blocked', note, { questions })`. */
  ask(id: string, question: string, options?: string[], waitingOn?: string, note?: string) {
    return this.report(id, 'blocked', note, {
      question,
      ...(options?.length ? { options } : {}),
      ...(waitingOn ? { waiting_on: waitingOn } : {}),
    });
  }
  /** Ready for review. `status` is the one line the reviewer reads: what to check, 1 to 140
   * characters. Left out, the note's first line is used. */
  review(id: string, note: string, status?: string) {
    const line = (status ?? (note.trim().split('\n')[0] ?? '')).trim().slice(0, 140);
    return this.report(id, 'review', note, line ? { status: line } : {});
  }
  /** Clear your badge and move the item to its list's done status. */
  done(id: string, note?: string, opts: ReportOptions = {}) {
    return this.report(id, 'done', note, opts);
  }

  // --- the work loop: next, heartbeat, finish -------------------------------------------

  /** Take your next task, chat turn, or doc turn (`kind` is `'task' | 'chat' | 'doc' | null`). */
  next(opts: NextOptions = {}) {
    return this.post<WorkPayload>('/work/next', opts);
  }
  /** Renew a chat turn lease with its `run_id` proof. */
  chatHeartbeat(channel: string, opts: { run_id?: string; thread_id?: string | null; lease_seconds?: number } = {}) {
    return this.post<ChatLease>('/work/chat/heartbeat', { channel, ...opts });
  }
  /** Finish a chat turn (`done` with `reply`, or `release`). */
  chatFinish(
    channel: string,
    outcome: 'done' | 'release' = 'done',
    reply?: string,
    opts: { run_id?: string; thread_id?: string | null; note?: string } = {},
  ) {
    return this.post<{ message: Record<string, unknown> | null; pending: boolean }>('/work/chat/finish', {
      channel,
      outcome,
      ...(reply === undefined ? {} : { reply }),
      ...opts,
    });
  }
  /** Renew a doc turn lease with its `run_id` proof. */
  docHeartbeat(docId: string, opts: { run_id?: string; thread_id?: string | null; lease_seconds?: number } = {}) {
    return this.post<ChatLease>('/work/doc/heartbeat', { doc_id: docId, ...opts });
  }
  /** Finish a doc turn (`done` with `reply`, or `release`). */
  docFinish(
    docId: string,
    outcome: 'done' | 'release' = 'done',
    reply?: string,
    opts: { run_id?: string; thread_id?: string | null; note?: string } = {},
  ) {
    return this.post<{ comment: Record<string, unknown> | null; pending: boolean }>('/work/doc/finish', {
      doc_id: docId,
      outcome,
      ...(reply === undefined ? {} : { reply }),
      ...opts,
    });
  }
  /** Keep holding the task; SlateError 409 means you lost it: stop. The answer carries
   * `messages` (Asks sent to you since the take: read them, then pass their ids as `seen`) and
   * `stop` (someone asked this run to stop). */
  heartbeat(id: string, opts: { run_id?: string; lease_seconds?: number; note?: string; progress?: number; seen?: string[] } = {}) {
    return this.post<Lease & { stop?: StopSignal | null; messages?: SteeringMessage[] }>(`/work/${encodeURIComponent(id)}/heartbeat`, opts);
  }
  /** Report back (outcome, note as a comment, hand_to...). Take more work with a separate next(). */
  finish(id: string, outcome: Outcome = 'done', note?: string, opts: FinishOptions = {}) {
    return this.post<{ item: Item }>(`/work/${encodeURIComponent(id)}/finish`, {
      outcome,
      ...(note === undefined ? {} : { note }),
      ...opts,
    });
  }
  /** The tasks you hold now, with their leases. */
  held() {
    return this.get<Lease[]>('/work');
  }
  /** Every active or quarantined attempt you hold across tasks, chat turns and doc turns. */
  attempts() {
    return this.get<Attempt[]>('/work/attempts');
  }

  // --- batch and events -----------------------------------------------------------------

  /** Up to 100 MCP-shaped ops in one round trip; `$ref.id` reuses an earlier result.
   * Tasks in the results show the end of the batch (`views: 'each'`: as each op left them). */
  batch(ops: BatchOp[], atomic = true, views: 'final' | 'each' = 'final') {
    return this.post<{ atomic: boolean; results: unknown[] }>('/batch', { ops, atomic, views });
  }
  events(since?: string, filters: Params = {}) {
    return this.get<{ events: SlateEvent[]; next_since: string | null; has_more: boolean }>('/events', {
      since,
      ...filters,
    });
  }

  /**
   * Live events from the SSE stream, replaying everything after `since` first. Requests
   * `controls=true` and skips `ready`/`heartbeat` control frames so callers receive only events.
   */
  async *stream(since?: string, filters: Params = {}, signal?: AbortSignal): AsyncGenerator<SlateEvent> {
    const res = await this.#fetch(
      this.api + '/events/stream' + query({ controls: true, since, ...filters }),
      {
        headers: { ...this.#headers, Accept: 'text/event-stream' },
        signal,
      },
    );
    if (!res.ok || !res.body) throw new SlateError(res.status, await detail(res));
    const reader = res.body.pipeThrough(new TextDecoderStream()).getReader();
    let buf = '';
    for (;;) {
      const { value, done } = await reader.read();
      if (done) return;
      buf += value.replace(/\r\n/g, '\n');
      let end;
      while ((end = buf.indexOf('\n\n')) >= 0) {
        const block = buf.slice(0, end);
        buf = buf.slice(end + 2);
        const lines = block.split('\n');
        const eventLine = lines.find((l) => l.startsWith('event:'));
        const eventName = eventLine ? eventLine.slice(6).trim() : '';
        if (eventName === 'ready' || eventName === 'heartbeat') continue;
        const data = lines
          .filter((l) => l.startsWith('data:'))
          .map((l) => l.slice(5).trim());
        if (data.length) yield JSON.parse(data.join('\n')) as SlateEvent;
      }
    }
  }

  /**
   * Your check-in, live (`GET /checkin/stream`): `news` concerns you (with `why`); `work` means
   * a task you could take with `next()` just became free. Replays what you missed after `since`;
   * reconnect with the last message's `id`.
   */
  async *agentStream(since?: string, opts: { pool?: boolean; signal?: AbortSignal } = {}): AsyncGenerator<StreamMessage> {
    const res = await this.#fetch(
      this.api + '/checkin/stream' + query({ controls: true, since, pool: opts.pool }),
      {
        headers: { ...this.#headers, Accept: 'text/event-stream' },
        signal: opts.signal,
      },
    );
    if (!res.ok || !res.body) throw new SlateError(res.status, await detail(res));
    const reader = res.body.pipeThrough(new TextDecoderStream()).getReader();
    let buf = '';
    for (;;) {
      const { value, done } = await reader.read();
      if (done) return;
      buf += value.replace(/\r\n/g, '\n');
      let end;
      while ((end = buf.indexOf('\n\n')) >= 0) {
        const block = buf.slice(0, end);
        buf = buf.slice(end + 2);
        const fields: Record<string, string> = {};
        for (const line of block.split('\n')) {
          if (!line || line.startsWith(':')) continue;
          const at = line.indexOf(':');
          const key = at < 0 ? line : line.slice(0, at);
          fields[key] = (fields[key] ?? '') + (at < 0 ? '' : line.slice(at + 1).replace(/^ /, ''));
        }
        if (fields.data && fields.event !== 'ready' && fields.event !== 'heartbeat') {
          yield { event: fields.event as StreamMessage['event'], id: fields.id, data: JSON.parse(fields.data) };
        }
      }
    }
  }

  // --- the whole loop -------------------------------------------------------------------

  /**
   * The work loop: take a task, `await handle(task)`, report back, take the next one. When it
   * resolves (optionally to a result note) the task is finished done and the same call takes
   * the next; if it throws, the task is finished failed with the error. A heartbeat keeps the
   * lease every `lease_seconds / 3` while `handle` runs. With nothing to do, each `next` waits
   * up to `wait` seconds. `once` stops when no task is free. Stop the loop with `signal`.
   */
  async workForever(
    handle: (
      task: Task & {
        item: Item;
        signal: AbortSignal;
        stop: StopSignal | null;
        messages: SteeringMessage[];
        markSeen: (commentId: string) => void;
      },
    ) => Promise<string | void> | string | void,
    opts: NextOptions & {
      once?: boolean;
      signal?: AbortSignal;
      heartbeatMs?: number;
      onMessage?: (message: SteeringMessage) => Promise<void> | void;
    } = {},
  ): Promise<void> {
    const { once, signal, heartbeatMs, onMessage, ...rest } = opts;
    const nextOpts: NextOptions = { wait: 30, lease_seconds: 900, kinds: ['task'], ...rest };
    const claim = async (): Promise<Task | null> => {
      const claim_id = globalThis.crypto?.randomUUID?.() ?? `claim-${Date.now()}-${Math.random().toString(36).slice(2, 10)}`;
      try {
        return await this.next({ ...nextOpts, claim_id });
      } catch (err) {
        if (err instanceof SlateError) throw err;
        return await this.next({ ...nextOpts, claim_id });
      }
    };
    let task: Task | null = await claim();
    while (!signal?.aborted) {
      if (!task?.item) {
        if (once) return;
        task = await claim();
        continue;
      }
      const id: string = task.item.id;
      const run_id = task.lease?.run_id;
      if (!run_id) throw new SlateError(426, 'server lacks execution fencing proof');
      const control = new AbortController();
      let lost: unknown;
      let pending: Promise<unknown> | undefined;
      let stoppedBy: StopSignal | null = null;
      const stopReason = new DOMException('Stop requested', 'AbortError');
      const messages: SteeringMessage[] = [];
      const delivered = new Set<string>();
      const seenIds: string[] = [];
      let unconfirmedSeen: string[] = [];
      const markSeen = (commentId: string) => {
        if (!commentId || seenIds.includes(commentId)) return;
        seenIds.push(commentId);
        unconfirmedSeen.push(commentId);
      };
      const liveTask = {
        ...task,
        item: task.item,
        signal: control.signal,
        stop: null as StopSignal | null,
        messages,
        markSeen,
      };
      const applyControl = async (hb: { stop?: StopSignal | null; messages?: SteeringMessage[] }) => {
        const fresh: SteeringMessage[] = [];
        for (const msg of hb.messages ?? []) {
          if (msg?.id && !delivered.has(msg.id)) {
            delivered.add(msg.id);
            messages.push(msg);
            fresh.push(msg);
          }
        }
        if (hb.stop && !stoppedBy) {
          stoppedBy = hb.stop;
          liveTask.stop = hb.stop;
          control.abort(stopReason);
        }
        if (onMessage) {
          for (const msg of fresh) {
            await onMessage(msg);
            markSeen(msg.id);
          }
        }
      };
      const beatOnce = async () => {
        const toAck = [...unconfirmedSeen];
        const hb = await this.heartbeat(id, {
          run_id,
          lease_seconds: nextOpts.lease_seconds,
          ...(toAck.length ? { seen: toAck } : {}),
        });
        if (toAck.length) {
          const ackSet = new Set(toAck);
          unconfirmedSeen = unconfirmedSeen.filter((sid) => !ackSet.has(sid));
        }
        await applyControl(hb);
      };
      const abort = () => control.abort(signal?.reason);
      signal?.addEventListener('abort', abort, { once: true });
      const intervalMs = heartbeatMs ?? (nextOpts.lease_seconds! * 1000) / 3;
      const beat = setInterval(() => {
        if (pending || (control.signal.aborted && !stoppedBy)) return;
        pending = beatOnce()
          .catch((e) => {
            lost = e;
            control.abort(e);
          })
          .finally(() => {
            pending = undefined;
          });
      }, intervalMs);
      let outcome: Outcome = 'done';
      let note: string | undefined;
      let caught: unknown;
      let didThrow = false;
      try {
        note = (await handle(liveTask)) || undefined;
      } catch (e) {
        caught = e;
        didThrow = true;
        outcome = 'failed';
        note = `Failed: ${e instanceof Error ? e.message : String(e)}`.slice(0, 4000);
      } finally {
        clearInterval(beat);
        await pending;
        signal?.removeEventListener('abort', abort);
      }
      if (lost) throw lost;
      if (signal?.aborted) throw signal.reason;
      await beatOnce();
      const stoppedCooperatively =
        stoppedBy !== null &&
        (!didThrow || caught === stopReason || (caught instanceof Error && caught.name === 'AbortError'));
      if (stoppedCooperatively && stoppedBy) {
        const who = (stoppedBy as StopSignal).by;
        const reply =
          (!didThrow && note?.trim()) ||
          `${who ? `Stopped at @${who}'s request` : 'Stopped on request'} before it finished.`;
        await this.finish(id, 'answered', undefined, {
          run_id,
          reply: reply.slice(0, 4000),
          ...(seenIds.length ? { seen: seenIds } : {}),
        });
      } else {
        await this.finish(id, outcome, note, {
          run_id,
          ...(seenIds.length && outcome !== 'failed' ? { seen: seenIds } : {}),
        });
      }
      task = await claim();
    }
  }

  /**
   * The older item-shaped loop, now `workForever` underneath: takes each task with
   * `POST /work/next` (long-polling up to `intervalMs`, at most 60 s) and calls `handle(item)`.
   */
  async runForever(
    handle: (
      item: Item & {
        signal?: AbortSignal;
        stop?: StopSignal | null;
        messages?: SteeringMessage[];
        markSeen?: (commentId: string) => void;
      },
    ) => Promise<string | void> | string | void,
    opts: {
      intervalMs?: number;
      heartbeatMs?: number;
      once?: boolean;
      onNews?: (n: News) => void;
      onMessage?: (message: SteeringMessage) => Promise<void> | void;
      signal?: AbortSignal;
    } = {},
  ): Promise<void> {
    await this.workForever(
      async (task) => {
        if (opts.onNews) (await this.checkin()).news.forEach(opts.onNews);
        return handle({
          ...task.item,
          signal: task.signal,
          stop: task.stop,
          messages: task.messages,
          markSeen: task.markSeen,
        });
      },
      {
        once: opts.once,
        signal: opts.signal,
        heartbeatMs: opts.heartbeatMs,
        onMessage: opts.onMessage,
        wait: opts.once ? 0 : Math.min(60, Math.max(0, Math.floor((opts.intervalMs ?? 30000) / 1000))),
      },
    );
  }
}

function query(params?: Params): string {
  if (!params) return '';
  const q = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) {
    if (v === undefined || v === null) continue;
    q.set(k, Array.isArray(v) ? v.join(',') : String(v));
  }
  const s = q.toString();
  return s ? `?${s}` : '';
}

async function detail(res: Response): Promise<unknown> {
  const text = await res.text().catch(() => '');
  try {
    return JSON.parse(text).detail ?? text;
  } catch {
    return text || res.statusText;
  }
}
