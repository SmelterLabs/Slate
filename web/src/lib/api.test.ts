import { afterEach, describe, expect, it, vi } from 'vitest';
import { ApiError, authHeaders, get, post } from './api';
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
