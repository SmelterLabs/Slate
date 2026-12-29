// Test harness for the board store's unit tests: a fake EventSource and a `fetch` stub that
// answers per route. Only `fetch` and `EventSource` are faked; the api layer, the store and the
// reducer are the real ones. Not a test file itself (vitest runs `*.test.ts` only).
import { vi } from 'vitest';
import { LIST, item } from '../fixtures';
import type { Me, SlateEvent } from '../types';

export class FakeEventSource {
  static all: FakeEventSource[] = [];
  static get last() {
    return FakeEventSource.all.at(-1)!;
  }
  onopen: ((e: Event) => void) | null = null;
  onmessage: ((m: MessageEvent) => void) | null = null;
  onerror: ((e: Event) => void) | null = null;
  closed = false;
  #listeners = new Map<string, Set<(m: MessageEvent) => void>>();
  #heartbeatTimer: ReturnType<typeof setInterval> | undefined;
  #cursor = '';
  #generation = 'G1';
  constructor(public url: string) {
    FakeEventSource.all.push(this);
  }
  addEventListener(type: string, fn: (m: MessageEvent) => void) {
    (this.#listeners.get(type) ?? this.#listeners.set(type, new Set()).get(type)!).add(fn);
  }
  close() {
    this.closed = true;
    clearInterval(this.#heartbeatTimer);
    this.#heartbeatTimer = undefined;
  }
  /** Simulate a half-open stalled TCP socket: stops heartbeats without firing `onerror`. */
  stall() {
    clearInterval(this.#heartbeatTimer);
    this.#heartbeatTimer = undefined;
  }
  open(ready: { cursor?: string; generation?: string; reset?: boolean } | false = {}) {
    this.onopen?.(new Event('open'));
    if (ready !== false) {
      this.#cursor = ready.cursor ?? '';
      this.#generation = ready.generation ?? 'G1';
      this.emitControl('ready', {
        cursor: this.#cursor,
        generation: this.#generation,
        reset: false,
        ...ready,
      });
      if (!this.closed && !ready.reset) {
        clearInterval(this.#heartbeatTimer);
        this.#heartbeatTimer = setInterval(() => {
          if (!this.closed) {
            this.emitControl('heartbeat', { cursor: this.#cursor, generation: this.#generation });
          }
        }, 15_000);
      }
    }
  }
  emitControl(type: 'ready' | 'heartbeat', data: Record<string, unknown> = {}) {
    for (const fn of this.#listeners.get(type) ?? []) {
      fn({ data: JSON.stringify(data) } as MessageEvent);
    }
  }
  fail() {
    clearInterval(this.#heartbeatTimer);
    this.#heartbeatTimer = undefined;
    this.onerror?.(new Event('error'));
  }
  emit(e: SlateEvent) {
    if (e.id && e.id > this.#cursor) this.#cursor = e.id;
    for (const fn of this.#listeners.get(e.type) ?? []) fn({ data: JSON.stringify(e) } as MessageEvent);
  }
}

export const ME: Me = {
  account: { id: 'A_alex', handle: 'alex', display_name: 'Alex', kind: 'person' },
  scopes: ['read', 'write'],
  token_id: 'T1',
  prefs: {},
  timezone: 'America/Chicago',
};

/** A route's answer: the JSON body (or a promise of it), `{status, body, headers?}` for a
 * custom status/header envelope, or `withHeaders(body, headers)` for a 200 with headers. */
export type Answer = unknown;
export type Failure = { status: number; body?: unknown; headers?: Record<string, string> };
export type HeaderAnswer = { __withHeaders: true; status?: number; headers: Record<string, string>; body: unknown };
const failed = (a: Answer): a is Failure =>
  !!a && typeof a === 'object' && typeof (a as Failure).status === 'number' && !(a as HeaderAnswer).__withHeaders;
const isHeaderAnswer = (a: Answer): a is HeaderAnswer =>
  !!a && typeof a === 'object' && (a as HeaderAnswer).__withHeaders === true;

export function withCursor(cursor: string, body: unknown, extraHeaders: Record<string, string> = {}): HeaderAnswer {
  return { __withHeaders: true, headers: { 'X-Slate-Cursor': cursor, ...extraHeaders }, body };
}

/** Answers per `/api/v1` path, or per `METHOD path` (which wins); anything else is an empty
 * list. The handler gets the request's JSON body and its query. */
export const routes = new Map<string, (body: unknown, query: URLSearchParams) => Answer>();
/** Every path asked for, in order. */
export const calls: string[] = [];
/** Every URL asked for with its query, in order. */
export const urls: string[] = [];
/** Every request with its method and body, in order. */
export const requests: { method: string; path: string; body: unknown }[] = [];

/** The answer, or the browser's error if the request is given up first. */
function unlessAborted(answer: Answer, signal?: AbortSignal | null): Promise<Answer> {
  return new Promise((resolve, reject) => {
    signal?.addEventListener('abort', () => reject(signal.reason));
    Promise.resolve(answer).then(resolve, reject);
  });
}

async function fetchStub(url: string, init: RequestInit = {}): Promise<Response> {
  const [path, query] = url.replace(/^\/api\/v1/, '').split('?');
  const method = init.method ?? 'GET';
  const body = typeof init.body === 'string' ? JSON.parse(init.body) : init.body;
  calls.push(path);
  urls.push(url);
  requests.push({ method, path, body });
  const route = routes.get(`${method} ${path}`) ?? routes.get(path);
  const answer = await unlessAborted(route?.(body, new URLSearchParams(query)) ?? [], init.signal);
  // A body that arrives in pieces: giving the request up cuts it off, as the browser does.
  if (answer instanceof Response) return new Response(answer.body!.pipeThrough(new TransformStream(), { signal: init.signal ?? undefined }), answer);
  const status = isHeaderAnswer(answer) ? (answer.status ?? 200) : failed(answer) ? answer.status : 200;
  const data = isHeaderAnswer(answer) ? answer.body : failed(answer) ? answer.body : answer;
  const rawHeaders = isHeaderAnswer(answer) ? answer.headers : failed(answer) ? (answer.headers ?? {}) : {};
  return {
    ok: status < 300,
    status,
    statusText: '',
    headers: new Headers(rawHeaders),
    json: async () => data,
    blob: async () => (data instanceof Blob ? data : new Blob([JSON.stringify(data)])),
  } as unknown as Response;
}

export function deferred<T>() {
  let resolve!: (v: T) => void;
  const promise = new Promise<T>((yes) => (resolve = yes));
  return { promise, resolve };
}

/** Enough microtask turns for a chain of fetches to settle; no real time passes. */
export async function settle() {
  for (let i = 0; i < 80; i++) await Promise.resolve();
}

export type Board = typeof import('../store.svelte').board;

/** A fresh store module with fake timers and the default routes (one list, one item). */
export async function freshBoard(): Promise<Board> {
  vi.resetModules();
  vi.useFakeTimers();
  vi.spyOn(Math, 'random').mockReturnValue(0.5);
  FakeEventSource.all = [];
  routes.clear();
  calls.length = 0;
  urls.length = 0;
  requests.length = 0;
  routes.set('/me', () => ME);
  routes.set('/lists', () => [LIST]);
  routes.set('/items', () => [item()]);
  localStorage.setItem('slate.token', 'tok');
  vi.stubGlobal('EventSource', FakeEventSource);
  vi.stubGlobal('fetch', fetchStub);
  return (await import('../store.svelte')).board;
}

export function tearDown(board: Board) {
  board.signOut();
  vi.restoreAllMocks();
  vi.useRealTimers();
  vi.unstubAllGlobals();
  localStorage.clear();
}

/** start(), with the stream opening at once, as the server does, and the finished tasks and
 * descriptions that come behind the open ones. */
export async function startLive(board: Board) {
  const started = board.start();
  FakeEventSource.last.open();
  await started;
  await settle();
}

/** Requests other than reads: what a write sent. */
export const writes = () => requests.filter((r) => r.method !== 'GET');
