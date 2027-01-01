// @vitest-environment happy-dom
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { flushSync, mount, unmount } from 'svelte';
import { SvelteMap } from 'svelte/reactivity';
import { board } from '../lib/store.svelte';
import TokenScreen from './TokenScreen.svelte';

async function settle() {
  for (let i = 0; i < 6; i++) await Promise.resolve();
  await new Promise((r) => setTimeout(r, 10));
  flushSync();
}

const VALID_PREVIEW = {
  inviter_name: 'Alex',
  section_name: 'Kitchen Remodel',
  role: 'guest',
  handle: 'sam',
  display_name: 'Sam',
  self_device: false,
  has_password: false,
  session_days: 30,
  session_expires_at: null,
};

describe('TokenScreen', () => {
  let target: HTMLDivElement;
  let originalToken: string | null;

  beforeEach(() => {
    originalToken = board.token;
    board.token = null;
    target = document.createElement('div');
    document.body.appendChild(target);
  });

  afterEach(() => {
    board.token = originalToken;
    target.remove();
    vi.restoreAllMocks();
  });

  it('renders the guided /setup wizard when the server is not bootstrapped', async () => {
    vi.spyOn(globalThis, 'fetch').mockResolvedValue(
      new Response(
        JSON.stringify({
          bootstrapped: false,
          password: true,
          magic_link: false,
          oidc: false,
          oidc_provider_name: null,
          setup_secret_required: true,
        }),
        { status: 200, headers: { 'Content-Type': 'application/json' } },
      ),
    );

    const app = mount(TokenScreen, { target });
    try {
      await settle();
      expect(target.querySelector('[data-testid="setup-wizard"]')).toBeTruthy();
      expect(target.querySelector('#setup-secret')).toBeTruthy();
      expect(target.querySelector('#setup-password')).toBeTruthy();
      expect(target.textContent).toContain('Create starter workspace');
    } finally {
      unmount(app);
    }
  });

  it('renders email/password, magic link, OIDC, and collapsible token fallback when bootstrapped', async () => {
    vi.spyOn(globalThis, 'fetch').mockImplementation(async (input) => {
      const url = String(input);
      if (url.endsWith('/auth/methods')) {
        return new Response(
          JSON.stringify({
            bootstrapped: true,
            password: true,
            magic_link: true,
            oidc: true,
            oidc_provider_name: 'Example SSO',
            setup_secret_required: false,
          }),
          { status: 200, headers: { 'Content-Type': 'application/json' } },
        );
      }
      return new Response(JSON.stringify({ detail: 'unauthorized' }), { status: 401 });
    });

    const app = mount(TokenScreen, { target });
    try {
      await settle();
      expect(target.querySelector('[data-testid="signin-card"]')).toBeTruthy();
      expect(target.querySelector('#login-ident')).toBeTruthy();
      expect(target.querySelector('#login-password')).toBeTruthy();
      expect(target.textContent).toContain('Sign in with Example SSO');
      expect(target.textContent).toContain('Email me a sign-in link');
      expect(target.querySelector('details.token-guest-help')).toBeTruthy();
    } finally {
      unmount(app);
    }
  });

  it('uses an emailed link only when the person says so', async () => {
    const calls: string[] = [];
    vi.spyOn(globalThis, 'fetch').mockImplementation(async (input) => {
      const url = String(input);
      calls.push(url);
      if (url.endsWith('/auth/methods')) {
        return new Response(
          JSON.stringify({
            bootstrapped: true,
            password: true,
            magic_link: true,
            oidc: false,
            oidc_provider_name: null,
            setup_secret_required: false,
          }),
          { status: 200, headers: { 'Content-Type': 'application/json' } },
        );
      }
      if (url.endsWith('/auth/magic-link/verify')) {
        return new Response(
          JSON.stringify({ detail: 'This sign-in link is invalid, expired, or already used.' }),
          { status: 410, headers: { 'Content-Type': 'application/json' } },
        );
      }
      return new Response(JSON.stringify({ detail: 'unauthorized' }), { status: 401 });
    });
    location.hash = '#/magic/magic_secret';
    const app = mount(TokenScreen, { target });
    try {
      await settle();
      expect(location.hash).toBe('');
      expect(target.textContent).toContain('Continue only if you asked for it');
      expect(calls.some((url) => url.endsWith('/verify'))).toBe(false);
      target.querySelector<HTMLButtonElement>('button.primary')!.click();
      await settle();
      expect(calls.some((url) => url.endsWith('/verify'))).toBe(true);
      expect(target.querySelector('[data-testid="signin-card"]')).toBeTruthy();
      expect(target.textContent).toContain('invalid, expired, or already used');
    } finally {
      unmount(app);
    }
  });

  it('orders invitation CTA and Cancel, shows signed-in callout, and cancels without reloading', async () => {
    vi.spyOn(globalThis, 'fetch').mockResolvedValue(
      new Response(JSON.stringify(VALID_PREVIEW), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      }),
    );
    board.token = 'slate_existing_token';
    const oncancel = vi.fn();
    const app = mount(TokenScreen, { target, props: { invitation: 'invite_secret_123', oncancel } });
    try {
      await settle();
      expect(target.querySelectorAll('main')).toHaveLength(1);
      const callout = target.querySelector<HTMLElement>('.token-callout[role="alert"]')!;
      expect(callout.textContent).toContain('You are already signed in on this browser.');
      const cancelBtn = target.querySelector<HTMLButtonElement>('.token-actions button.token-secondary')!;
      cancelBtn.click();
      flushSync();
      expect(oncancel).toHaveBeenCalledTimes(1);
    } finally {
      unmount(app);
    }
  });

  it('names who invited the guest, which project, their sign-in name, and why a password matters in plain words', async () => {
    const fetchSpy = vi.spyOn(globalThis, 'fetch').mockResolvedValueOnce(
      new Response(JSON.stringify(VALID_PREVIEW), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      }),
    );
    const app = mount(TokenScreen, { target, props: { invitation: 'invite_valid_1' } });
    try {
      await settle();
      expect(fetchSpy).toHaveBeenCalledWith(
        '/api/v1/invitations/preview',
        expect.objectContaining({
          method: 'POST',
          body: JSON.stringify({ secret: 'invite_valid_1' }),
        }),
      );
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
    vi.spyOn(globalThis, 'fetch').mockResolvedValueOnce(
      new Response(
        JSON.stringify({ detail: 'This invitation is invalid, expired, or already used.' }),
        { status: 410, headers: { 'Content-Type': 'application/json' } },
      ),
    );
    const oncancel = vi.fn();
    const app = mount(TokenScreen, { target, props: { invitation: 'invite_used_1', oncancel } });
    try {
      await settle();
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
    vi.spyOn(globalThis, 'fetch')
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({ detail: 'This invitation is invalid, expired, or already used.' }),
          { status: 410, headers: { 'Content-Type': 'application/json' } },
        ),
      )
      .mockResolvedValueOnce(
        new Response(JSON.stringify(VALID_PREVIEW), {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        }),
      );

    const state = new SvelteMap<string, string | null>([['invitation', 'invite_failed_1']]);
    const app = mount(TokenScreen, {
      target,
      props: {
        get invitation() {
          return state.get('invitation') ?? null;
        },
      },
    });
    try {
      await settle();
      expect(target.querySelector('[role="alert"]')?.textContent).toContain(
        'invalid, expired, or already used',
      );

      // Opening a second, valid invitation link in the same screen clears the old error and loads the preview.
      state.set('invitation', 'invite_valid_2');
      await settle();
      expect(target.querySelector('[role="alert"]')).toBeNull();
      const text = target.textContent ?? '';
      expect(text).toContain('Alex');
      expect(text).toContain('Kitchen Remodel');
      expect(text).toContain('@sam');
      expect(target.querySelector('button.primary')?.textContent).toContain('Accept invitation & sign in');
    } finally {
      unmount(app);
    }
  });
});
