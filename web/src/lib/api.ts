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

/** The same answer, telling `onArrival` about each piece of its body on the way through. */
function noteArrival(res: Response, path: string): Response {
  if (!config.onArrival || !res.body) return res;
  const pass = new TransformStream<Uint8Array<ArrayBuffer>, Uint8Array<ArrayBuffer>>({
    transform(piece, out) {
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
    });
  } catch {
    // No answer at all: no signal, a dropped tunnel, the server restarting.
    throw new ApiError(0, OFFLINE_DETAIL(method));
  }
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
  const data = await noteArrival(res, path)
    .json()
    .catch(() => {
      throw new ApiError(0, CUT_OFF_DETAIL(method));
    });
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

export const get = <T>(path: string) => api<T>('GET', path);
export const post = <T>(path: string, body?: unknown) => api<T>('POST', path, body ?? {});
export const patch = <T>(path: string, body: unknown) => api<T>('PATCH', path, body);
export const put = <T>(path: string, body: unknown) => api<T>('PUT', path, body);
