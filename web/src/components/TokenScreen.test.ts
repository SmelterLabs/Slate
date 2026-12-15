// @vitest-environment happy-dom
import { flushSync, mount, unmount } from 'svelte';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const apiMock = vi.fn();

vi.mock('../lib/api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../lib/api')>();
  return {
    ...actual,
    api: (...args: unknown[]) => apiMock(...args),
  };
});

import { ApiError } from '../lib/api';
import { board } from '../lib/store.svelte';
import TokenScreen from './TokenScreen.svelte';

async function settle() {
  await new Promise((r) => setTimeout(r, 0));
  flushSync();
}

describe('TokenScreen', () => {
  let target: HTMLDivElement;

  beforeEach(() => {
    target = document.createElement('div');
    document.body.appendChild(target);
    board.token = null;
    apiMock.mockReset();
  });

  afterEach(() => {
    target.remove();
    vi.restoreAllMocks();
  });

  it('shows first-run setup when unclaimed, auto-derives handle, backs up token, and signs in', async () => {
    apiMock
      .mockResolvedValueOnce({ bootstrapped: false })
      .mockResolvedValueOnce({
        account: { id: 'A1', handle: 'alex-smith', display_name: 'Alex Smith' },
        token_id: 'T1',
        scopes: ['admin'],
        token: 'slate_T1_secretvalue',
      });
    const signInSpy = vi.spyOn(board, 'signIn').mockResolvedValue();

    const app = mount(TokenScreen, { target, props: { invitation: null } });
    try {
      await settle();

      expect(apiMock).toHaveBeenCalledWith('GET', '/bootstrap/status', undefined, null);
      expect(target.querySelector('h1')?.textContent).toBe('Set up your Slate workspace');

      const nameInput = target.querySelector<HTMLInputElement>('#owner-name')!;
      const handleInput = target.querySelector<HTMLInputElement>('#owner-handle')!;
      nameInput.value = 'Alex Smith';
      nameInput.dispatchEvent(new Event('input', { bubbles: true }));
      flushSync();
      expect(handleInput.value).toBe('alex-smith');

      const form = target.querySelector('form')!;
      form.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
      await settle();

      expect(apiMock).toHaveBeenCalledWith(
        'POST',
        '/bootstrap',
        { handle: 'alex-smith', display_name: 'Alex Smith' },
        null,
      );
      expect(target.querySelector('h1')?.textContent).toBe('Save your admin token');
      const backupInput = target.querySelector<HTMLInputElement>('#admin-token-backup')!;
      expect(backupInput.value).toBe('slate_T1_secretvalue');

      const continueBtn = Array.from(target.querySelectorAll('button')).find((b) =>
        b.textContent?.includes('Continue to workspace'),
      )!;
      continueBtn.click();
      await settle();
      expect(signInSpy).toHaveBeenCalledWith('slate_T1_secretvalue');
    } finally {
      unmount(app);
    }
  });

  it('handles 410 Gone on POST /bootstrap by switching to sign-in with an explanation', async () => {
    apiMock
      .mockResolvedValueOnce({ bootstrapped: false })
      .mockRejectedValueOnce(new ApiError(410, 'already bootstrapped'));

    const app = mount(TokenScreen, { target, props: { invitation: null } });
    try {
      await settle();
      const nameInput = target.querySelector<HTMLInputElement>('#owner-name')!;
      nameInput.value = 'Alex';
      nameInput.dispatchEvent(new Event('input', { bubbles: true }));
      flushSync();

      target.querySelector('form')!.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
      await settle();

      expect(target.querySelector('#token')).not.toBeNull();
      expect(target.querySelector('[role="alert"]')?.textContent).toContain('already claimed');
    } finally {
      unmount(app);
    }
  });

  it('falls back safely to sign-in when /bootstrap/status fails and supports token reveal + invite hint', async () => {
    apiMock.mockRejectedValueOnce(new ApiError(0, 'offline'));

    const app = mount(TokenScreen, { target, props: { invitation: null } });
    try {
      await settle();

      const input = target.querySelector<HTMLInputElement>('#token')!;
      expect(input).not.toBeNull();
      expect(input.type).toBe('password');

      const toggle = target.querySelector<HTMLButtonElement>('.token-toggle')!;
      expect(toggle.getAttribute('aria-label')).toBe('Show value');
      toggle.click();
      flushSync();
      expect(input.type).toBe('text');
      expect(toggle.getAttribute('aria-label')).toBe('Hide value');

      const secret = `invite_Ab12Cd34Ef56_${'x'.repeat(43)}`;
      input.value = `https://example.com/#/invite?secret=${secret}`;
      input.dispatchEvent(new Event('input', { bubbles: true }));
      flushSync();
      expect(target.querySelector('.invite-detected')?.textContent).toContain('Invitation link detected');
    } finally {
      unmount(app);
    }
  });

  it('places the invitation accept button above a collapsed details disclosure while keeping active-session warning above', async () => {
    board.token = 'slate_existing_token';
    const app = mount(TokenScreen, { target, props: { invitation: 'invite_secret' } });
    try {
      await settle();
      expect(apiMock).not.toHaveBeenCalled();

      const alert = target.querySelector('[role="alert"]')!;
      const acceptBtn = Array.from(target.querySelectorAll('button')).find((b) =>
        b.textContent?.includes('Accept invitation & sign in'),
      )!;
      const details = target.querySelector<HTMLDetailsElement>('details.token-details')!;

      expect(alert.textContent).toContain('already signed in');
      expect(details.open).toBe(false);
      // DOM order: active-session warning -> Accept button -> collapsed details
      expect(alert.compareDocumentPosition(acceptBtn) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
      expect(acceptBtn.compareDocumentPosition(details) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    } finally {
      unmount(app);
    }
  });
});
