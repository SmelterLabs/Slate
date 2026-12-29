// @vitest-environment happy-dom
import { expect, it, vi } from 'vitest';
import { savedSet } from './savedset.svelte';

it.each([
  ['throws', () => { throw new Error('broken'); }, 2],
  // The second edit is made while the first is on its way, and goes with it.
  ['rejects', () => Promise.reject(new Error('broken')), 1],
])('a save that %s does not stop later edits from being sent', async (_how, broken, sent) => {
  const save = vi.fn((_next: string[]): unknown => false).mockImplementationOnce(broken);
  let edited!: ReturnType<typeof savedSet>;
  const stop = $effect.root(() => { edited = savedSet(() => ['a'], save); });
  try {
    const first = edited.set(['a', 'b']);
    const second = edited.set(['a', 'b', 'c']);
    await expect(first).rejects.toThrow('broken');
    await second;
    expect(save).toHaveBeenCalledTimes(sent);
    expect(edited.now).toEqual(['a']); // what is saved

    void edited.set(['a', 'd']);
    expect(save).toHaveBeenLastCalledWith(['a', 'd']);
  } finally {
    stop();
  }
});
