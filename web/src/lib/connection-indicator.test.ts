import { readFileSync } from 'node:fs';
import { describe, expect, it } from 'vitest';
import { connectionIndicator } from './board/state.svelte';

function hexLuminance(hex: string): number {
  const n = hex.replace('#', '');
  const [r, g, b] = [0, 2, 4].map((i) => {
    const s = parseInt(n.slice(i, i + 2), 16) / 255;
    return s <= 0.03928 ? s / 12.92 : Math.pow((s + 0.055) / 1.055, 2.4);
  });
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
}

function contrastRatio(a: string, b: string): number {
  const l1 = hexLuminance(a);
  const l2 = hexLuminance(b);
  return (Math.max(l1, l2) + 0.05) / (Math.min(l1, l2) + 0.05);
}

describe('connectionIndicator', () => {
  it('maps online connection states to accurate labels and classes', () => {
    expect(connectionIndicator('connecting', true)).toEqual({
      state: 'connecting',
      label: 'Connecting',
      className: 'conn-connecting',
    });
    expect(connectionIndicator('live', true)).toEqual({
      state: 'live',
      label: 'Live',
      className: 'conn-live',
    });
    expect(connectionIndicator('reconnecting', true)).toEqual({
      state: 'reconnecting',
      label: 'Reconnecting',
      className: 'conn-reconnecting',
    });
  });

  it('reports Offline whenever the browser is offline regardless of stream state', () => {
    for (const conn of ['connecting', 'live', 'reconnecting'] as const) {
      expect(connectionIndicator(conn, false)).toEqual({
        state: 'offline',
        label: 'Offline',
        className: 'conn-offline',
      });
    }
  });
});

describe('connection dot and offline banner tokens', () => {
  const appCss = readFileSync(new URL('../app.css', import.meta.url), 'utf8');
  const designCss = readFileSync(new URL('../design.css', import.meta.url), 'utf8');

  it('uses semantic inverse tokens on .banner.offline with >= 4.5:1 contrast in dark and light themes', () => {
    expect(appCss).not.toContain('#4b5160');
    expect(appCss).toMatch(/\.banner\.offline\s*\{[^}]*background:\s*var\(--inverse\);[^}]*color:\s*var\(--inverse-text\);/s);
    expect(appCss).toMatch(/\.banner\.offline\s+\.ic\s*\{[^}]*color:\s*var\(--inverse-text\);/s);

    const darkBg = designCss.match(/:root\s*\{[^}]*--inverse:\s*(#[0-9a-f]{6})/is)?.[1];
    const darkFg = designCss.match(/:root\s*\{[^}]*--inverse-text:\s*(#[0-9a-f]{6})/is)?.[1];
    const lightBg = designCss.match(/:root\[data-theme='light'\]\s*\{[^}]*--inverse:\s*(#[0-9a-f]{6})/is)?.[1];
    const lightFg = designCss.match(/:root\[data-theme='light'\]\s*\{[^}]*--inverse-text:\s*(#[0-9a-f]{6})/is)?.[1];

    expect(darkBg && darkFg).toBeTruthy();
    expect(lightBg && lightFg).toBeTruthy();
    expect(contrastRatio(darkBg!, darkFg!)).toBeGreaterThanOrEqual(4.5);
    expect(contrastRatio(lightBg!, lightFg!)).toBeGreaterThanOrEqual(4.5);
  });

  it('renders green only on .conn-live and amber on connecting/reconnecting', () => {
    expect(appCss).toMatch(/\.conn-dot\.conn-live\s*\{[^}]*background:\s*var\(--success\);/s);
    expect(appCss).toMatch(/\.conn-dot\.conn-connecting,\s*\.conn-dot\.conn-reconnecting\s*\{[^}]*background:\s*var\(--warning\);/s);
    expect(appCss).toMatch(/\.conn-dot\.conn-offline\s*\{[^}]*background:\s*var\(--muted\);/s);
    expect(appCss).toMatch(/\.conn\.conn-live\s*\{[^}]*background:\s*var\(--success\);/s);
    expect(appCss).toMatch(/\.conn\.conn-connecting,\s*\.conn\.conn-reconnecting\s*\{[^}]*background:\s*var\(--warning\);/s);
    expect(appCss).toMatch(/\.conn\.conn-offline\s*\{[^}]*background:\s*var\(--muted\);/s);
  });
});
