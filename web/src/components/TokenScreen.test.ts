// @vitest-environment happy-dom
import { flushSync, mount, unmount } from 'svelte';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { ApiError } from '../lib/api';
import { board } from '../lib/store.svelte';
import TokenScreen from './TokenScreen.svelte';

async function submitToken(target: HTMLElement, value = 'slate_test_token') {
  const input = target.querySelector<HTMLInputElement>('#token')!;
  input.value = value;
  input.dispatchEvent(new Event('input', { bubbles: true }));
  flushSync();
  const form = target.querySelector<HTMLFormElement>('form.token-card')!;
  form.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
  await Promise.resolve();
  await Promise.resolve();
  flushSync();
}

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
    vi.restoreAllMocks();
    target.remove();
  });

  it('renders a single main landmark, token guidance above #token, Show/Hide toggle, and collapsed guest disclosure below Sign in', () => {
    const app = mount(TokenScreen, { target });
    try {
      const mains = target.querySelectorAll('main');
      expect(mains).toHaveLength(1);

      const card = target.querySelector('form.token-card')!;
      const heading = card.querySelector('h1')!;
      const guidance = card.querySelector('p.muted')!;
      const input = card.querySelector<HTMLInputElement>('#token')!;
      const submitBtn = card.querySelector<HTMLButtonElement>('button[type="submit"]')!;
      const disclosure = card.querySelector<HTMLDetailsElement>('details.token-guest-help')!;

      expect(heading.textContent).toBe('Slate');
      expect(guidance.textContent).toContain('Paste your Slate token once');
      expect(heading.compareDocumentPosition(guidance) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
      expect(guidance.compareDocumentPosition(input) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
      expect(submitBtn.compareDocumentPosition(disclosure) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
      expect(disclosure.open).toBe(false);
      expect(disclosure.querySelector('summary')?.textContent).toContain('Signing in as a project guest?');

      const toggle = card.querySelector<HTMLButtonElement>('.token-toggle')!;
      expect(input.type).toBe('password');
      expect(toggle.getAttribute('aria-label')).toBe('Show token');
      expect(toggle.getAttribute('aria-pressed')).toBe('false');

      toggle.click();
      flushSync();
      expect(input.type).toBe('text');
      expect(toggle.getAttribute('aria-label')).toBe('Hide token');
      expect(toggle.getAttribute('aria-pressed')).toBe('true');

      toggle.click();
      flushSync();
      expect(input.type).toBe('password');
      expect(toggle.getAttribute('aria-pressed')).toBe('false');
    } finally {
      unmount(app);
    }
  });

  it('classifies HTTP 0, 502, 503, and 401 into distinct alert messages and binds aria-invalid and aria-describedby', async () => {
    const app = mount(TokenScreen, { target });
    try {
      const input = target.querySelector<HTMLInputElement>('#token')!;
      expect(input.getAttribute('aria-invalid')).toBeNull();
      expect(input.getAttribute('aria-describedby')).toBeNull();

      const cases: Array<{ status: number; detail: string }> = [
        { status: 0, detail: 'Could not reach Slate' },
        { status: 502, detail: 'Bad Gateway' },
        { status: 503, detail: 'Service Unavailable' },
        { status: 401, detail: 'Signed out: the token was refused' },
      ];

      const messages = new Map<number, string>();
      for (const c of cases) {
        vi.spyOn(board, 'signIn').mockRejectedValueOnce(new ApiError(c.status, c.detail));
        await submitToken(target, 'slate_example_token');
        const alert = target.querySelector<HTMLElement>('[role="alert"]')!;
        expect(alert).not.toBeNull();
        expect(alert.id).toBe('token-error');
        expect(input.getAttribute('aria-invalid')).toBe('true');
        expect(input.getAttribute('aria-describedby')).toBe('token-error');
        messages.set(c.status, alert.textContent ?? '');
      }

      expect(new Set(messages.values()).size).toBe(4);
      expect(messages.get(0)).toMatch(/connection|offline|reach Slate/i);
      expect(messages.get(502)).toContain('502');
      expect(messages.get(503)).toContain('503');
      expect(messages.get(401)).toContain('Slate did not accept that token');
    } finally {
      unmount(app);
    }
  });

  it('orders guest acceptance CTA and Cancel above caveats, styles signed-in callout, and cancels without reloading', () => {
    board.token = 'slate_existing_token';
    const oncancel = vi.fn();
    const app = mount(TokenScreen, { target, props: { invitation: 'invite_secret_123', oncancel } });
    try {
      expect(target.querySelectorAll('main')).toHaveLength(1);

      const callout = target.querySelector<HTMLElement>('.token-callout[role="alert"]')!;
      expect(callout).not.toBeNull();
      expect(callout.textContent).toContain('You are already signed in on this browser.');

      const actions = target.querySelector<HTMLElement>('.token-actions')!;
      const acceptBtn = actions.querySelector<HTMLButtonElement>('button.primary')!;
      const cancelBtn = actions.querySelector<HTMLButtonElement>('button.token-secondary')!;
      const caveats = [...target.querySelectorAll<HTMLElement>('p.muted.small')];

      expect(acceptBtn.textContent).toBe('Accept invitation & sign in');
      expect(cancelBtn.textContent).toBe('Cancel');
      expect(caveats.length).toBeGreaterThanOrEqual(2);
      for (const caveat of caveats) {
        expect(actions.compareDocumentPosition(caveat) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
      }

      cancelBtn.click();
      flushSync();
      expect(oncancel).toHaveBeenCalledTimes(1);
    } finally {
      unmount(app);
    }
  });
});
