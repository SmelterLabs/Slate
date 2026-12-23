import { describe, expect, it, vi } from 'vitest';
import { authHeaders, post } from './api';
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
