// @vitest-environment happy-dom
import { flushSync, mount, unmount } from 'svelte';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import PairingSetup from './PairingSetup.svelte';
import type { Pairing } from '../../lib/connections';

vi.mock('../../lib/connection-data.svelte', () => ({
  connections: {
    byAccount: {},
    watch: vi.fn(() => () => {}),
  },
}));

const samplePairing: Pairing = {
  code: 'pairing-code-1234',
  expires_at: new Date(Date.now() + 600_000).toISOString(),
  connection: {
    id: 'C1',
    account_id: 'A1',
    label: 'My computer',
    state: 'waiting',
    capabilities: [],
    last_seen_at: null,
    verified_at: null,
    detail: 'Run the connection command on your computer.',
    expires_at: new Date(Date.now() + 600_000).toISOString(),
  },
};

let target: HTMLDivElement;

beforeEach(() => {
  vi.useFakeTimers();
  target = document.createElement('div');
  document.body.appendChild(target);
});

afterEach(() => {
  vi.useRealTimers();
  target.remove();
});

it('updates only the clicked copy button for 1.6s, announces via live region, and hides raw repo paths', async () => {
  const write = vi.spyOn(navigator.clipboard, 'writeText').mockResolvedValue();
  const app = mount(PairingSetup, {
    target,
    props: { initial: samplePairing, onnew: vi.fn(async () => samplePairing) },
  });
  try {
    expect(target.textContent).not.toContain('clients/python/README.md');

    const buttons = () => Array.from(target.querySelectorAll('button'));
    const copyCmd = () => buttons().find((b) => /Copy command|Copied/.test(b.textContent ?? '') && b.closest('li')?.textContent?.includes('Open a terminal'))!;
    const copyCode = () => buttons().find((b) => /Copy code|Copied/.test(b.textContent ?? '') && b.closest('li')?.textContent?.includes('Enter this code'))!;

    expect(copyCmd().textContent?.trim()).toBe('Copy command');
    expect(copyCode().textContent?.trim()).toBe('Copy code');

    copyCmd().click();
    await vi.waitFor(() => expect(copyCmd().textContent?.trim()).toBe('Copied'));

    expect(write).toHaveBeenCalledTimes(1);
    expect(copyCode().textContent?.trim()).toBe('Copy code');
    expect(target.querySelector('.sr-only[role="status"]')?.textContent?.trim()).toBe('Command copied');

    vi.advanceTimersByTime(1600);
    flushSync();

    expect(copyCmd().textContent?.trim()).toBe('Copy command');
    expect(copyCode().textContent?.trim()).toBe('Copy code');
    expect(target.querySelector('.sr-only[role="status"]')?.textContent?.trim()).toBe('');
  } finally {
    write.mockRestore();
    await unmount(app);
  }
});
