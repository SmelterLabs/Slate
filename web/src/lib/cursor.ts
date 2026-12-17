// Associates parsed JSON response bodies with their HTTP response headers without changing
// `get`/`post`/`patch` return shapes or breaking module mocks of `./api`.

const responseHeaders = new WeakMap<object, Headers>();

export function recordResponseHeaders(data: unknown, headers: Headers): void {
  if (data && typeof data === 'object') responseHeaders.set(data, headers);
}

export function cursorOf(data: unknown): string | null {
  return data && typeof data === 'object'
    ? (responseHeaders.get(data)?.get('x-slate-cursor') ?? null)
    : null;
}
