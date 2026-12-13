// @vitest-environment happy-dom
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { applyLook, applyStyle, applyTheme, asStyle, loadGlass, schemeOf } from './theme';

vi.mock('../themes/glass', () => ({}));

const root = () => document.documentElement.dataset;
let systemLight = false;
const listeners: (() => void)[] = [];

beforeEach(() => {
  systemLight = false;
  localStorage.clear();
  vi.stubGlobal('matchMedia', () => ({
    get matches() {
      return systemLight;
    },
    addEventListener: (_: string, fn: () => void) => listeners.push(fn),
  }));
});

describe('the board look', () => {
  it('draws the picked theme and, for auto, the scheme the system is in', () => {
    applyTheme('light');
    expect([root().theme, root().scheme]).toEqual(['light', 'light']);
    applyTheme('auto');
    expect([root().theme, root().scheme]).toEqual([undefined, 'dark']);
    systemLight = true;
    for (const fn of listeners) fn();
    expect(root().scheme).toBe('light');
    expect(schemeOf('dark')).toBe('dark');
  });

  it('draws Quiet glass only when picked, and remembers it for the first paint', async () => {
    await applyStyle('glass');
    expect(root().style).toBe('glass');
    expect(localStorage.getItem('slate.style')).toBe('glass');
    applyStyle('classic');
    expect(root().style).toBeUndefined();
    expect(localStorage.getItem('slate.style')).toBeNull();
  });

  it('takes theme and style from the account prefs; anything unknown is Classic', async () => {
    applyLook({ theme: 'dark', style: 'glass' });
    await loadGlass();
    expect([root().theme, root().style, root().scheme]).toEqual(['dark', 'glass', 'dark']);
    applyLook({});
    expect([root().theme, root().style]).toEqual([undefined, undefined]);
    expect(asStyle('neon')).toBe('classic');
  });

  it('loads Quiet glass assets on demand, memoizes the load, and skips them for Classic', async () => {
    vi.resetModules();
    const factory = vi.fn(() => ({}));
    vi.doMock('../themes/glass', factory);
    const mod = await import('./theme');

    expect(mod.applyStyle('classic')).toBeNull();
    expect(factory).not.toHaveBeenCalled();

    const first = mod.applyStyle('glass');
    expect(first).toBeInstanceOf(Promise);
    const second = mod.applyStyle('glass');
    expect(second).toBe(first);
    await first;
    expect(factory).toHaveBeenCalledTimes(1);

    vi.doMock('../themes/glass', () => ({}));
  });
});
