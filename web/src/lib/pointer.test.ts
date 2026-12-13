// @vitest-environment happy-dom
import { afterEach, describe, expect, it, vi } from 'vitest';
import { pointer } from './pointer.svelte';

type Listener = (e: MediaQueryListEvent) => void;

function stubMatchMedia(matches: boolean) {
  const listeners = new Set<Listener>();
  const mq = {
    matches,
    media: '(hover: none)',
    addEventListener: vi.fn((_type: string, fn: Listener) => listeners.add(fn)),
    removeEventListener: vi.fn((_type: string, fn: Listener) => listeners.delete(fn)),
  } as unknown as MediaQueryList;
  vi.stubGlobal('matchMedia', vi.fn(() => mq));
  return {
    mq,
    fire(next: boolean) {
      for (const fn of listeners) fn({ matches: next, media: '(hover: none)' } as MediaQueryListEvent);
    },
  };
}

afterEach(() => {
  vi.unstubAllGlobals();
  pointer.sync();
});

describe('pointer.noHover', () => {
  it('reads initial matchMedia("(hover: none)") state', () => {
    stubMatchMedia(true);
    pointer.sync();
    expect(pointer.noHover).toBe(true);

    stubMatchMedia(false);
    pointer.sync();
    expect(pointer.noHover).toBe(false);
  });

  it('reacts to media query change events', () => {
    const media = stubMatchMedia(false);
    pointer.sync();
    expect(pointer.noHover).toBe(false);

    media.fire(true);
    expect(pointer.noHover).toBe(true);

    media.fire(false);
    expect(pointer.noHover).toBe(false);
  });
});
