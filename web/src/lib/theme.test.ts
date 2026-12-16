// @vitest-environment happy-dom
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { applyLook, applyStyle, applyTheme, asStyle, schemeOf } from './theme';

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

  it('draws Quiet glass only when picked, and remembers it for the first paint', () => {
    applyStyle('glass');
    expect(root().style).toBe('glass');
    expect(localStorage.getItem('slate.style')).toBe('glass');
    applyStyle('classic');
    expect(root().style).toBeUndefined();
    expect(localStorage.getItem('slate.style')).toBeNull();
  });

  it('takes theme and style from the account prefs; anything unknown is Classic', () => {
    applyLook({ theme: 'dark', style: 'glass' });
    expect([root().theme, root().style, root().scheme]).toEqual(['dark', 'glass', 'dark']);
    applyLook({});
    expect([root().theme, root().style]).toEqual([undefined, undefined]);
    expect(asStyle('neon')).toBe('classic');
  });

  it('syncs the theme-color meta tag across themes, styles, and system scheme changes', () => {
    document.head.innerHTML =
      '<meta name="theme-color" content="#1c1d22" media="(prefers-color-scheme: dark)">' +
      '<meta name="theme-color" content="#f8f9fb" media="(prefers-color-scheme: light)">';
    const meta = () => document.querySelectorAll<HTMLMetaElement>('meta[name="theme-color"]');

    applyLook({ theme: 'light', style: 'classic' });
    expect(meta().length).toBe(1);
    expect(meta()[0].getAttribute('media')).toBeNull();
    expect(meta()[0].content).toBe('#f8f9fb');

    applyStyle('glass');
    expect(meta()[0].content).toBe('#e9ebf3');

    applyTheme('dark');
    expect(meta()[0].content).toBe('#15141d');

    applyLook({ theme: 'auto', style: 'classic' });
    expect(meta()[0].content).toBe('#1c1d22');

    systemLight = true;
    for (const fn of listeners) fn();
    expect(meta()[0].content).toBe('#f8f9fb');
  });
});
