import { afterEach, describe, expect, it, vi } from 'vitest';
import type { Component } from 'svelte';
import { LazyPage, pages, prefetchPages } from './lazy.svelte';

const Page = (() => {}) as unknown as Component;

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe('LazyPage', () => {
  it('loads once on demand and keeps the component', async () => {
    const loader = vi.fn(async () => ({ default: Page }));
    const page = new LazyPage(loader);
    expect(page.component).toBeNull();
    expect(loader).not.toHaveBeenCalled();
    await Promise.all([page.load(), page.load()]);
    expect(page.component).toBe(Page);
    await page.load();
    expect(loader).toHaveBeenCalledTimes(1);
  });

  it('a failed load says so, and trying again loads it', async () => {
    const loader = vi.fn().mockRejectedValueOnce(new TypeError('Failed to fetch')).mockResolvedValue({ default: Page });
    const page = new LazyPage(loader);
    await page.load();
    expect(page.failed).toBe(true);
    expect(page.component).toBeNull();
    await page.load();
    expect(page.failed).toBe(false);
    expect(page.component).toBe(Page);
  });

  it('a background fetch that fails stays quiet, so opening the page still tries', async () => {
    const loader = vi.fn().mockRejectedValueOnce(new TypeError('offline')).mockResolvedValue({ default: Page });
    const page = new LazyPage(loader);
    await page.prefetch();
    expect(page.failed).toBe(false);
    expect(page.component).toBeNull();
    await page.load();
    expect(page.component).toBe(Page);
    expect(loader).toHaveBeenCalledTimes(2);
  });
});

describe('pages registry and idle prefetch', () => {
  it('registers all on-demand pages and overlays as LazyPage instances', () => {
    const expected = [
      'agents',
      'docs',
      'drawer',
      'archive',
      'members',
      'audit',
      'health',
      'settings',
      'chat',
      'channel',
      'chatPanel',
      'taskModal',
      'mediaViewer',
      'commandPalette',
      'share',
      'tags',
      'notifications',
      'shortcuts',
    ] as const;
    for (const key of expected) {
      expect(pages[key], key).toBeInstanceOf(LazyPage);
    }
  });

  it('prefetchPages warms every registered entry once during browser idle time', () => {
    const spies = Object.values(pages).map((p) => vi.spyOn(p, 'prefetch').mockResolvedValue());
    let idleCb: (() => void) | null = null;
    const requestIdleCallback = vi.fn((cb: () => void) => {
      idleCb = cb;
      return 1;
    });
    vi.stubGlobal('window', { requestIdleCallback });

    prefetchPages();
    prefetchPages(); // idempotent: only schedules once
    expect(requestIdleCallback).toHaveBeenCalledTimes(1);
    for (const spy of spies) expect(spy).not.toHaveBeenCalled();

    idleCb!();
    for (const spy of spies) expect(spy).toHaveBeenCalledTimes(1);
  });
});
