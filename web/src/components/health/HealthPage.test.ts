// @vitest-environment happy-dom
import { mount, unmount } from 'svelte';
import { expect, it, vi } from 'vitest';

const { get } = vi.hoisted(() => ({ get: vi.fn() }));
vi.mock('../../lib/api', () => ({ get }));
vi.mock('../../lib/store.svelte', () => ({
  board: { canManage: true, now: new Date('2026-11-21T14:00:00Z'), onEvent: () => () => {} },
}));

import payloads from '../../lib/server-payloads.json';
import HealthPage from './HealthPage.svelte';

// The viewer's own counts come as three checks (tests/test_board_payloads.py keeps them real).
const mine = payloads['GET /health viewer checks'];

it('shows each of your counts once, among the checks, zero included', async () => {
  const checks = mine.map((c) => (c.key === 'questions_open_24h' ? { ...c, detail: '5', status: 'warn' } : c));
  get.mockResolvedValueOnce({
    status: 'warn', at: '2026-11-21T14:00:00Z', uptime_s: 0,
    checks, pollers: [], engines: [], scheduler: { enabled: false },
    agents: { tokens: [], recent_errors: [], slow_calls: [] },
    latency: { samples: 0, slowest: [] }, automations: { recent: [] },
    queues: { engine_lag: {} }, db: { items: 0, events: 0 },
  });
  const target = document.createElement('div');
  const app = mount(HealthPage, { target });
  try {
    await vi.waitFor(() => expect(target.querySelector('[data-key="push_failed_24h"]')).not.toBeNull());
    expect(target.querySelector('[data-key="push_failed_24h"] .health-detail')?.textContent).toBe('0');
    expect(target.querySelector('[data-key="questions_open_24h"] .health-detail')?.textContent).toBe('5');
    for (const c of mine) expect(target.textContent?.split(c.label)).toHaveLength(2); // once each
    expect(target.querySelector('[aria-label="Your notifications"]')).toBeNull();
  } finally {
    await unmount(app);
  }
});
