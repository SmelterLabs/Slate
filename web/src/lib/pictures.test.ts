// @vitest-environment happy-dom
// What a store of pictures keeps and gives back. How the task window and chat use it is tested
// through their components (components/pictures.test.ts).
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { Pictures } from './pictures.svelte';

let held: Set<string>;
beforeEach(() => {
  held = new Set();
  let n = 0;
  vi.spyOn(URL, 'createObjectURL').mockImplementation(() => {
    const url = `blob:${++n}`;
    held.add(url);
    return url;
  });
  vi.spyOn(URL, 'revokeObjectURL').mockImplementation((url) => void held.delete(url));
});
afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

it('past its limit the one kept longest goes; keeping one again frees its first copy', () => {
  const pictures = new Pictures('/files', 3);
  for (const id of ['a', 'b', 'c', 'a', 'd']) pictures.keep(id, new Blob());
  expect(Object.keys(pictures.urls).sort()).toEqual(['a', 'c', 'd']);
  expect([...held].sort()).toEqual(Object.values(pictures.urls).sort());
  pictures.clear();
  expect(pictures.urls).toEqual({});
  expect(held.size).toBe(0);
});

it('a picture put in by hand while its download runs wins, and is not replaced', async () => {
  vi.stubGlobal('fetch', async () => new Response('late'));
  const pictures = new Pictures('/files');
  const loading = pictures.load({ id: 'a', content_type: 'image/png' });
  pictures.keep('a', new Blob());
  const url = pictures.urls.a;
  await loading;
  expect(pictures.urls.a).toBe(url);
  expect(held.size).toBe(1);
});

it('a file that is no image is never fetched', async () => {
  const fetched = vi.fn();
  vi.stubGlobal('fetch', fetched);
  await new Pictures('/files').load({ id: 'a', content_type: 'application/pdf' });
  expect(fetched).not.toHaveBeenCalled();
});
