import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { ApiError, SILENCE_MS, authHeaders, get, post } from './api';
import { COOKIE_SESSION } from './collaboration';

describe('authHeaders', () => {
  it('marks every board request as the browser and as source ui', () => {
    for (const token of ['slate_x_y', COOKIE_SESSION, null]) {
      const h = authHeaders(token);
      expect(h['X-Slate-Client']).toBe('browser');
      expect(h['X-Slate-Source']).toBe('ui');
    }
    expect(authHeaders('slate_x_y').Authorization).toBe('Bearer slate_x_y');
    expect(authHeaders(COOKIE_SESSION).Authorization).toBeUndefined();
  });
});

describe('a path that climbs out of its endpoint', () => {
  it('is never sent', async () => {
    const sent = vi.fn(async (_url: string) => new Response('{}', { status: 200 }));
    vi.stubGlobal('fetch', sent);
    try {
      for (const id of ['../trash/empty?', '%2E%2e/trash/empty?', '..\\trash\\empty?']) {
        await expect(post(`/items/${id}/read`)).rejects.toThrow('not valid');
      }
      expect(sent).not.toHaveBeenCalled();
      await post('/items/I1/read?name=a/../b');
      expect(sent).toHaveBeenCalledOnce();
    } finally {
      vi.unstubAllGlobals();
    }
  });
});

describe('an answer cut off half way', () => {
  afterEach(() => vi.unstubAllGlobals());
  const answer = (body: string, status = 200) => vi.stubGlobal('fetch', async () => new Response(body, { status }));

  it('is no answer for a read, never null', async () => {
    answer('[{"id":"I1","ti');
    const read = get('/items');
    await expect(read).rejects.toBeInstanceOf(ApiError);
    await expect(read).rejects.toMatchObject({ status: 0 });
  });

  it('does not say a write was not saved: it was', async () => {
    answer('{"id":"I1"');
    await expect(post('/items')).rejects.toThrow('Slate took that change');
  });

  it('leaves null, an empty 204 and a refusal that is not JSON as they were', async () => {
    answer('null');
    expect(await get('/shares')).toBeNull();
    vi.stubGlobal('fetch', async () => new Response(null, { status: 204 }));
    expect(await post('/items/I1/read')).toBeUndefined();
    answer('<html>', 502);
    await expect(get('/items')).rejects.toMatchObject({ status: 502 });
  });
});

describe('a read that is given up once it goes silent', () => {
  let signals: (AbortSignal | null | undefined)[];
  let pieces: ReadableStreamDefaultController<Uint8Array>;
  const send = (text: string) => pieces.enqueue(new TextEncoder().encode(text));
  /** Like the browser's fetch: aborting rejects it, or breaks off the body that is coming down. */
  const never = (_: string, { signal }: RequestInit) =>
    new Promise<Response>((_, reject) => {
      signals.push(signal);
      signal?.addEventListener('abort', () => reject(signal.reason));
    });
  const inPieces = async (_: string, { signal }: RequestInit) => {
    const body = new ReadableStream<Uint8Array>({ start: (c) => void (pieces = c) });
    signal?.addEventListener('abort', () => pieces.error(signal.reason));
    return new Response(body);
  };
  /** What became of a request so far. */
  const watch = (request: Promise<unknown>) => {
    const out: { data?: unknown; error?: unknown } = {};
    request.then((data) => (out.data = data), (error) => (out.error = error));
    return out;
  };

  beforeEach(() => {
    signals = [];
    vi.useFakeTimers();
    vi.stubGlobal('fetch', never);
  });
  afterEach(async () => {
    vi.stubGlobal('fetch', async () => new Response('[]'));
    await get('/items', { giveUpAfter: SILENCE_MS }); // an answer: the next test starts with the usual wait
    vi.useRealTimers();
    vi.unstubAllGlobals();
  });

  it('is given up, its connection with it, and counts as no answer', async () => {
    const read = watch(get('/items', { giveUpAfter: SILENCE_MS }));
    await vi.advanceTimersByTimeAsync(SILENCE_MS - 1);
    expect(read).toEqual({});
    await vi.advanceTimersByTimeAsync(1);
    expect(read.error).toMatchObject({ status: 0 });
    expect(signals[0]?.aborted).toBe(true);
  });

  it('is left alone while its answer keeps coming, however long that takes', async () => {
    vi.stubGlobal('fetch', inPieces);
    const read = watch(get('/items', { giveUpAfter: SILENCE_MS }));
    await vi.advanceTimersByTimeAsync(0);
    send('[1');
    for (let n = 0; n < 10; n++) {
      await vi.advanceTimersByTimeAsync(SILENCE_MS - 1000);
      send(',1');
    }
    await vi.advanceTimersByTimeAsync(SILENCE_MS - 1000);
    expect(read).toEqual({});
    send(']');
    pieces.close();
    await vi.advanceTimersByTimeAsync(0);
    expect(read.data).toHaveLength(11);
  });

  it('is given up when its answer stops half way', async () => {
    vi.stubGlobal('fetch', inPieces);
    const read = watch(get('/items', { giveUpAfter: SILENCE_MS }));
    await vi.advanceTimersByTimeAsync(0);
    send('[1,');
    await vi.advanceTimersByTimeAsync(SILENCE_MS - 1);
    expect(read).toEqual({});
    await vi.advanceTimersByTimeAsync(1);
    expect(read.error).toMatchObject({ status: 0 });
  });

  it('may be silent twice as long the next time, so a slow server is heard in the end', async () => {
    for (const wait of [SILENCE_MS, SILENCE_MS * 2, SILENCE_MS * 4, 120_000, 120_000]) {
      const read = watch(get('/items?ids=I1', { giveUpAfter: SILENCE_MS }));
      await vi.advanceTimersByTimeAsync(wait - 1);
      expect(read).toEqual({});
      await vi.advanceTimersByTimeAsync(1);
      expect(read.error).toMatchObject({ status: 0 });
    }
    const other = watch(get('/lists', { giveUpAfter: SILENCE_MS }));
    await vi.advanceTimersByTimeAsync(SILENCE_MS);
    expect(other.error).toMatchObject({ status: 0 });
    vi.stubGlobal('fetch', async () => new Response('[]'));
    await get('/items', { giveUpAfter: SILENCE_MS });
    vi.stubGlobal('fetch', never);
    const after = watch(get('/items', { giveUpAfter: SILENCE_MS }));
    await vi.advanceTimersByTimeAsync(SILENCE_MS);
    expect(after.error).toMatchObject({ status: 0 });
  });

  it('waits longer where its caller allows it, whatever became of a shorter read of the same path', async () => {
    const short = watch(get('/items?ids=I1', { giveUpAfter: SILENCE_MS }));
    await vi.advanceTimersByTimeAsync(SILENCE_MS);
    expect(short.error).toMatchObject({ status: 0 });
    const whole = watch(get('/items', { giveUpAfter: 60_000 }));
    await vi.advanceTimersByTimeAsync(59_999);
    expect(whole).toEqual({});
    await vi.advanceTimersByTimeAsync(1);
    expect(whole.error).toMatchObject({ status: 0 });
  });

  it('leaves no timer behind once it is answered or refused', async () => {
    for (const status of [200, 204, 404, 500]) {
      vi.stubGlobal('fetch', async () => new Response(status === 204 ? null : '{}', { status }));
      await get('/items', { giveUpAfter: SILENCE_MS }).catch(() => {});
      expect(vi.getTimerCount()).toBe(0);
    }
  });

  it('is only one whose caller asked for it: not another read, and never a write, which may have been made', async () => {
    const [write, other] = [watch(post('/items', {})), watch(get('/export?format=json'))];
    await vi.advanceTimersByTimeAsync(600_000);
    expect([write, other]).toEqual([{}, {}]);
  });
});
