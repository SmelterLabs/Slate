// Thin fetch wrapper for /api/v1. Every call sends the bearer token; a 401 anywhere calls
// `onUnauthorized` (the store signs out, which shows the token screen).

import { COOKIE_SESSION } from './collaboration';
import { recordResponseHeaders } from './cursor';
export function authHeaders(token: string | null): Record<string, string> {
  return { 'X-Slate-Client': 'browser', 'X-Slate-Source': 'ui', ...(token && token !== COOKIE_SESSION ? { Authorization: `Bearer ${token}` } : {}) };
}

export class ApiError extends Error {
  constructor(
    public status: number,
    public detail: string,
  ) {
    super(detail);
  }
}

export interface ApiConfig {
  token: () => string | null;
  onUnauthorized: () => void;
  /** Called for each piece of a good answer as it comes down, with the path it answers. */
  onArrival?: (path: string) => void;
}

let config: ApiConfig = { token: () => null, onUnauthorized: () => {} };

export function configure(c: ApiConfig) {
  config = c;
}

// The browser's offline/online events (navigator.onLine alone lags behind them in some browsers).
let offline = typeof navigator !== 'undefined' && navigator.onLine === false;
if (typeof window !== 'undefined') {
  window.addEventListener('offline', () => (offline = true));
  window.addEventListener('online', () => (offline = false));
}

/** What a call that never reached Slate says. Status 0 marks it (ApiError.status). */
export const OFFLINE_DETAIL = (method = 'GET') =>
  offline || (typeof navigator !== 'undefined' && navigator.onLine === false)
    ? method === 'GET'
      ? 'You are offline: showing what was already loaded'
      : 'You are offline: that change was not saved. Try again once you are back online.'
    : method === 'GET'
      ? 'Could not reach Slate (weak connection?)'
      : 'Could not reach Slate, so that change was not saved (weak connection?). Try again.';

/** A good answer whose body never finished arriving, or is not what Slate sends. It is no answer
 * for a read; for a write the change was made, and only its result is unknown. */
const CUT_OFF_DETAIL = (method: string) =>
  method === 'GET'
    ? OFFLINE_DETAIL()
    : 'Slate took that change, but its answer was cut off (weak connection?). Check it before trying again.';

/** Did this call get no answer: no signal, a connection cut off, a read given up? */
export const noAnswer = (e: unknown) => e instanceof ApiError && e.status === 0;

function detailOf(body: unknown, fallback: string): string {
  const d = (body as { detail?: unknown } | null)?.detail;
  if (typeof d === 'string') return d;
  if (Array.isArray(d)) {
    return d
      .map((e: { loc?: unknown[]; msg?: string }) => `${(e.loc ?? []).slice(1).join('.')}: ${e.msg}`)
      .join('; ');
  }
  return fallback;
}

/** How long a read made with `giveUpAfter` may usually bring nothing, not one byte. It says nothing about
 * how long the whole answer may take: over a slow link a large one keeps coming for minutes. */
export const SILENCE_MS = 20_000;
const MAX_SILENCE_MS = 120_000;
/** How long the next such read of a path may be silent, where the last one was given up: twice as long
 * each time until one is answered, so a server that needs longer is heard in the end. */
const patience = new Map<string, number>();

/** Gives a read up once it goes silent (docs/board.md "A read that goes silent"). Aborting it means
 * no late answer can land on newer data, and the browser gets its connection back. */
class Silence {
  #stop = new AbortController();
  #timer: ReturnType<typeof setTimeout> | undefined;
  #path: string;
  #after: number;
  signal = this.#stop.signal;

  constructor(path: string, after: number) {
    this.#path = path.split('?')[0];
    this.#after = after;
    this.heard();
  }

  /** Something arrived: the wait starts again. */
  heard() {
    clearTimeout(this.#timer);
    const wait = Math.max(this.#after, patience.get(this.#path) ?? 0);
    this.#timer = setTimeout(() => {
      patience.set(this.#path, Math.min(wait * 2, MAX_SILENCE_MS));
      this.#stop.abort();
    }, wait);
  }

  answered() {
    patience.delete(this.#path);
  }

  end() {
    clearTimeout(this.#timer);
  }
}

/** The same answer, telling `silence` and `onArrival` about each piece of its body on the way through. */
function noteArrival(res: Response, path: string, silence?: Silence): Response {
  if (!res.body || !(silence || config.onArrival)) return res;
  const pass = new TransformStream<Uint8Array<ArrayBuffer>, Uint8Array<ArrayBuffer>>({
    transform(piece, out) {
      silence?.heard();
      config.onArrival?.(path);
      out.enqueue(piece);
    },
  });
  return new Response(res.body.pipeThrough(pass));
}

export async function apiMeta<T>(
  method: string,
  path: string,
  body?: unknown,
  token: string | null = config.token(),
  silence?: Silence,
): Promise<{ data: T; headers: Headers }> {
  // `..` in a path means an id was not an id: the browser would resolve it to another endpoint.
  if (/(^|[\\/])(\.|%2e){1,2}([\\/?#]|$)/i.test(path.split('?')[0])) throw new ApiError(400, 'That link is not valid');
  const headers: Record<string, string> = { Accept: 'application/json', ...authHeaders(token) };
  if (body !== undefined) headers['Content-Type'] = 'application/json';
  let res: Response;
  try {
    res = await fetch(`/api/v1${path}`, {
      method,
      headers,
      body: body === undefined ? undefined : JSON.stringify(body),
      // Asked to learn whether Slate is there and how far it has got. Offline, Firefox answers from
      // its cache, and an old cursor would read as a restored server.
      cache: path === '/me' ? 'no-store' : undefined,
      signal: silence?.signal,
    });
  } catch {
    // No answer at all: no signal, a dropped tunnel, the server restarting, a read given up.
    throw new ApiError(0, OFFLINE_DETAIL(method));
  }
  silence?.heard();
  if (res.status === 401) {
    config.onUnauthorized();
    throw new ApiError(401, 'Signed out: the token was refused');
  }
  const resHeaders = res.headers ?? new Headers();
  if (res.status === 204) return { data: undefined as T, headers: resHeaders };
  if (!res.ok) {
    const problem = await res.json().catch(() => null);
    throw new ApiError(res.status, detailOf(problem, `${res.status} ${res.statusText}`));
  }
  const data = await noteArrival(res, path, silence)
    .json()
    .catch(() => {
      throw new ApiError(0, CUT_OFF_DETAIL(method));
    });
  silence?.answered();
  recordResponseHeaders(data, resHeaders);
  return { data: data as T, headers: resHeaders };
}

export async function api<T>(
  method: string,
  path: string,
  body?: unknown,
  token: string | null = config.token(),
): Promise<T> {
  return (await apiMeta<T>(method, path, body, token)).data;
}

/** `giveUpAfter`: for a read that something waits behind. Silent for so many milliseconds, it is given up
 * as a call that got no answer, and the caller asks again. Never for a write, which may have been made. */
export async function get<T>(path: string, { giveUpAfter = 0 } = {}): Promise<T> {
  if (!giveUpAfter) return api<T>('GET', path);
  const silence = new Silence(path, giveUpAfter);
  try {
    return (await apiMeta<T>('GET', path, undefined, config.token(), silence)).data;
  } finally {
    silence.end();
  }
}
export const post = <T>(path: string, body?: unknown) => api<T>('POST', path, body ?? {});
export const patch = <T>(path: string, body: unknown) => api<T>('PATCH', path, body);
export const put = <T>(path: string, body: unknown) => api<T>('PUT', path, body);
export const del = <T = void>(path: string) => api<T>('DELETE', path);
