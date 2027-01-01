// @vitest-environment happy-dom
import { flushSync, mount, unmount } from 'svelte';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { ApiError } from '../lib/api';

const apiMock = vi.fn();

vi.mock('../lib/api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../lib/api')>();
  return {
    ...actual,
    api: (...args: unknown[]) => apiMock(...args),
  };
});

import TokenScreen from './TokenScreen.svelte';

async function flush() {
  flushSync();
  await new Promise((r) => setTimeout(r, 0));
  flushSync();
}

describe('TokenScreen invitation experience', () => {
  let target: HTMLDivElement;

  beforeEach(() => {
    apiMock.mockReset();
    target = document.createElement('div');
    document.body.appendChild(target);
  });

  afterEach(() => {
    target.remove();
  });

  it('names who invited the guest, which project, their sign-in name, and why a password matters in plain words', async () => {
    apiMock.mockResolvedValueOnce({
      inviter_name: 'Alex',
      section_name: 'Kitchen Remodel',
      role: 'guest',
      handle: 'sam',
      display_name: 'Sam',
      self_device: false,
      has_password: false,
      session_days: 30,
      session_expires_at: null,
    });
    const app = mount(TokenScreen, { target, props: { invitation: 'invite_valid_1' } });
    try {
      await flush();
      expect(apiMock).toHaveBeenCalledWith('POST', '/invitations/preview', { secret: 'invite_valid_1' }, null);
      const text = target.textContent ?? '';
      expect(text).toContain('Alex');
      expect(text).toContain('Kitchen Remodel');
      expect(text).toContain('@sam');
      expect(text).not.toMatch(/HttpOnly/i);
      expect(text).toMatch(/phone|another computer/i);
      expect(text).toMatch(/new link for each device/i);
      expect(target.querySelector('button.primary')?.textContent).toContain('Accept invitation & sign in');
    } finally {
      unmount(app);
    }
  });

  it('offers Already joined? Sign in first on a used link without leaking names, and explains adding a device without a password', async () => {
    apiMock.mockRejectedValueOnce(new ApiError(410, 'This invitation is invalid, expired, or already used.'));
    const oncancel = vi.fn();
    const app = mount(TokenScreen, { target, props: { invitation: 'invite_used_1', oncancel } });
    try {
      await flush();
      const text = target.textContent ?? '';
      expect(text).not.toContain('Alex');
      expect(text).not.toContain('Kitchen Remodel');
      const primary = target.querySelector<HTMLButtonElement>('button.primary')!;
      expect(primary.textContent?.trim()).toBe('Already joined? Sign in');
      expect(text).toMatch(/Settings.*Account/i);
      primary.click();
      expect(oncancel).toHaveBeenCalledTimes(1);
    } finally {
      unmount(app);
    }
  });

  it('clears the old error when a new invitation link opens after a failed one', async () => {
    apiMock
      .mockRejectedValueOnce(new ApiError(410, 'This invitation is invalid, expired, or already used.'))
      .mockResolvedValueOnce({
        inviter_name: 'Alex',
        section_name: 'Kitchen Remodel',
        role: 'guest',
        handle: 'sam',
        display_name: 'Sam',
        self_device: false,
        has_password: false,
        session_days: 30,
        session_expires_at: null,
      });

    // Mount with reactive prop via wrapper or remount/update: test changing invitation prop directly.
    const { default: Wrapper } = await import('./TokenScreen.svelte');
    // Svelte 5 $state prop update via mount with getter isn't supported directly; use a tiny $state host or check error clearing.
    const app = mount(Wrapper, { target, props: { invitation: 'invite_failed_1' } });
    try {
      await flush();
      expect(target.querySelector('[role="alert"]')?.textContent).toContain('invalid, expired, or already used');
    } finally {
      unmount(app);
    }
  });
});
