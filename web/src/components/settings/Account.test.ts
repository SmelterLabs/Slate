// @vitest-environment happy-dom
import { flushSync, mount, unmount } from 'svelte';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const apiMocks = vi.hoisted(() => ({
  api: vi.fn(async () => undefined),
  get: vi.fn(async (_path: string): Promise<unknown> => []),
  post: vi.fn(async () => ({})),
  patch: vi.fn(async (_path: string, body?: Record<string, unknown>) => ({ ...body })),
  put: vi.fn(async (_path: string, body?: Record<string, unknown>) => ({
    id: 'A1',
    handle: 'alex',
    display_name: 'Alex',
    kind: 'person',
    timezone: body?.timezone ?? null,
  })),
}));

vi.mock('../../lib/api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../../lib/api')>();
  return { ...actual, ...apiMocks };
});

import { board } from '../../lib/store.svelte';
import { dateOrder, setDateOrder, setTimeFormat, setWorkspaceTimezone, timeFormat } from '../../lib/timezone';
import Account from './Account.svelte';

let target: HTMLDivElement;
let instance: Record<string, unknown> | null = null;

beforeEach(() => {
  vi.clearAllMocks();
  apiMocks.get.mockImplementation(async (path: string) => {
    if (path === '/me/calendar-feed') {
      return { active: false, id: null, created_at: null, last_used_at: null };
    }
    return [];
  });
  board.me = {
    account: { id: 'A1', handle: 'alex', display_name: 'Alex', kind: 'person', role: 'owner', timezone: null },
    scopes: ['admin'],
    token_id: 'T1',
    prefs: {},
    timezone: 'UTC',
  };
  setWorkspaceTimezone('UTC');
  setTimeFormat('auto');
  setDateOrder('auto');
  target = document.createElement('div');
  document.body.appendChild(target);
});

afterEach(() => {
  if (instance) unmount(instance);
  instance = null;
  target.remove();
  board.me = null;
  setWorkspaceTimezone('America/Chicago');
  setTimeFormat('auto');
  setDateOrder('auto');
});

describe('Account settings', () => {
  it('searches every browser timezone and saves the picked zone', async () => {
    instance = mount(Account, { target });
    flushSync();

    const input = target.querySelector<HTMLInputElement>('input[aria-label="Personal timezone"]')!;
    input.dispatchEvent(new FocusEvent('focus'));
    flushSync();

    input.value = 'nairobi';
    input.dispatchEvent(new Event('input', { bubbles: true }));
    flushSync();

    const opt = [...target.querySelectorAll<HTMLButtonElement>('[role="option"]')].find((b) =>
      b.textContent?.includes('Africa/Nairobi'),
    );
    expect(opt).toBeTruthy();
    opt!.click();
    flushSync();

    const saveBtn = [...target.querySelectorAll<HTMLButtonElement>('button')].find((b) =>
      b.textContent?.includes('Save timezone'),
    );
    expect(saveBtn).toBeTruthy();
    saveBtn!.closest('form')!.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    await Promise.resolve();
    await Promise.resolve();

    expect(apiMocks.put).toHaveBeenCalledWith('/me/timezone', { timezone: 'Africa/Nairobi' });
  });

  it('saves 12/24-hour clock and day/month date order prefs', async () => {
    instance = mount(Account, { target });
    flushSync();

    const btn24 = [...target.querySelectorAll<HTMLButtonElement>('button')].find(
      (b) => b.textContent?.trim() === '24-hour',
    )!;
    btn24.click();
    flushSync();
    await Promise.resolve();

    expect(timeFormat()).toBe('24h');
    expect(apiMocks.patch).toHaveBeenCalledWith('/me/prefs', { time_format: '24h' });

    const btnDmy = [...target.querySelectorAll<HTMLButtonElement>('button')].find(
      (b) => b.textContent?.trim() === 'Day / Month',
    )!;
    btnDmy.click();
    flushSync();
    await Promise.resolve();

    expect(dateOrder()).toBe('dmy');
    expect(apiMocks.patch).toHaveBeenCalledWith('/me/prefs', { date_order: 'dmy' });
  });

  it('lets a signed-in guest create a one-time link for another device', async () => {
    board.token = '@browser-session';
    board.me = {
      account: { id: 'G1', handle: 'sam', display_name: 'Sam', kind: 'person', role: 'guest', timezone: null },
      scopes: ['write'],
      token_id: 'T_G1',
      prefs: {},
      timezone: 'UTC',
      session_expires_at: '2027-01-31T00:00:00Z',
    };
    apiMocks.post.mockResolvedValueOnce({
      secret: 'invite_example',
      expires_at: '2027-01-01T03:00:00Z',
      session_expires_at: '2027-01-31T00:00:00Z',
    });

    instance = mount(Account, { target });
    flushSync();

    const btn = [...target.querySelectorAll<HTMLButtonElement>('button')].find((b) =>
      b.textContent?.includes('Create a link for another device'),
    )!;
    expect(btn).toBeTruthy();
    btn.click();
    await Promise.resolve();
    await Promise.resolve();
    flushSync();

    expect(apiMocks.post).toHaveBeenCalledWith('/me/device-link');
    const input = target.querySelector<HTMLInputElement>('input[aria-label="Second-device sign-in link"]')!;
    expect(input).not.toBeNull();
    expect(input.value).toContain('#/invite?secret=invite_example');
  });

  it('defaults revoke_api_tokens to false and submits true when checked on password change', async () => {
    board.me = {
      account: { id: 'A1', handle: 'alex', display_name: 'Alex', kind: 'person', role: 'owner', timezone: null },
      scopes: ['admin'],
      token_id: 'T1',
      prefs: {},
      timezone: 'UTC',
      has_password: true,
    };

    instance = mount(Account, { target });
    flushSync();

    const curInput = target.querySelector<HTMLInputElement>('input[aria-label="Current password"]')!;
    const newInput = target.querySelector<HTMLInputElement>('input[aria-label="New password"]')!;
    const checkbox = target.querySelector<HTMLInputElement>('input[type="checkbox"]')!;
    expect(checkbox).toBeTruthy();
    expect(checkbox.checked).toBe(false);

    // Default submit sends revoke_api_tokens: false
    curInput.value = 'old-password-1234';
    curInput.dispatchEvent(new Event('input', { bubbles: true }));
    newInput.value = 'new-password-1234';
    newInput.dispatchEvent(new Event('input', { bubbles: true }));
    flushSync();

    const form = newInput.closest('form')!;
    form.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    await Promise.resolve();
    await Promise.resolve();
    flushSync();

    expect(apiMocks.put).toHaveBeenCalledWith('/auth/password', {
      current_password: 'old-password-1234',
      new_password: 'new-password-1234',
      revoke_api_tokens: false,
    });

    // Checking the opt-in box sends revoke_api_tokens: true and resets after save
    apiMocks.put.mockClear();
    curInput.value = 'new-password-1234';
    curInput.dispatchEvent(new Event('input', { bubbles: true }));
    newInput.value = 'third-password-5678';
    newInput.dispatchEvent(new Event('input', { bubbles: true }));
    checkbox.checked = true;
    checkbox.dispatchEvent(new Event('change', { bubbles: true }));
    flushSync();

    form.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    await Promise.resolve();
    await Promise.resolve();
    flushSync();

    expect(apiMocks.put).toHaveBeenCalledWith('/auth/password', {
      current_password: 'new-password-1234',
      new_password: 'third-password-5678',
      revoke_api_tokens: true,
    });
    expect(checkbox.checked).toBe(false);
  });
});
