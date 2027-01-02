// @vitest-environment happy-dom
// Update now for each way of being signed in: a browser session is one click; a token needs the
// person's password when they have one, because a copied token must not be able to restart the server.
import { flushSync, mount, unmount } from 'svelte';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

vi.mock('../lib/api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../lib/api')>()),
  get: vi.fn(async () => ({})),
  post: vi.fn(async () => ({ state: 'running', stage: 'starting' })),
}));

import { ApiError, post } from '../lib/api';
import { COOKIE_SESSION } from '../lib/collaboration';
import { board } from '../lib/store.svelte';
import { updates, type UpdateStatus } from '../lib/updates.svelte';
import UpdateDialog from './UpdateDialog.svelte';

const status = {
  enabled: true, channel: 'stable', current_version: '0.2.0', current_rev: '1', current_commit: 'abc1234',
  commits_ahead: 0, commits_behind: 0, display_version: 'v0.2.0', active_runs: 0, available: true,
  latest_version: 'v0.3.0', latest_title: null, notes_md: null, release_url: null, published_at: null,
  checked_at: null, error: null, updater_configured: true, updater_status: null, target_ref: 'v0.3.0',
  manual_command: 'docker compose pull',
} satisfies UpdateStatus;
const SECRET = 'correct horse battery';
let target: HTMLDivElement;
let app: ReturnType<typeof mount>;

function open(token: string, has_password?: boolean, session_exchanged = false) {
  board.token = token;
  board.me = {
    account: { id: 'me', handle: 'alex', display_name: 'Alex', kind: 'person', role: 'owner' },
    token_id: 'T1', scopes: ['admin'], prefs: {}, has_password, session_exchanged,
  };
  target = document.createElement('div');
  document.body.appendChild(target);
  app = mount(UpdateDialog, { target });
  flushSync();
}
const field = () => target.querySelector<HTMLInputElement>('input[type="password"]');
const update = () => [...target.querySelectorAll<HTMLButtonElement>('button')].find((b) => b.textContent?.trim() === 'Update now')!;
function type(text: string) {
  field()!.value = text;
  field()!.dispatchEvent(new Event('input', { bubbles: true }));
  flushSync();
}
const alert = () => target.querySelector('[role="alert"]')?.textContent?.trim();

beforeEach(() => {
  vi.mocked(post).mockClear();
  vi.mocked(post).mockResolvedValue({ state: 'running', stage: 'starting' });
  updates.status = { ...status };
});
afterEach(() => {
  unmount(app);
  target.remove();
  updates.reset();
  board.token = null;
  board.me = null;
  board.toast = null;
});

it('a browser session updates in one click, with nothing to type', async () => {
  open(COOKIE_SESSION, true);
  expect(field()).toBeNull();
  update().click();
  await vi.waitFor(() => expect(updates.isRunning).toBe(true));
  expect(vi.mocked(post).mock.calls).toEqual([['/settings/updates/apply', { ref: 'v0.3.0' }]]);
});

it('a browser session exchanged from an API token still asks for the password', async () => {
  open(COOKIE_SESSION, true, true);
  expect(field()).not.toBeNull();
  expect(update().disabled).toBe(true);
  type(SECRET);
  update().click();
  await vi.waitFor(() => expect(updates.isRunning).toBe(true));
  expect(vi.mocked(post).mock.calls).toEqual([
    ['/settings/updates/apply', { ref: 'v0.3.0', confirm_password: SECRET }],
  ]);
});

it('without the one-click helper it says where to run the command, and shows it', () => {
  updates.status = { ...status, updater_configured: false };
  open(COOKIE_SESSION, true);
  expect(update()).toBeUndefined();
  expect(target.querySelector('.upd-checklist')!.textContent).toContain('in the folder with Slate’s compose.yaml');
  expect(target.querySelector('.upd-cmd-box code')!.textContent).toBe('docker compose pull');
});

it('an update that failed partway says so in the dialog until the next try, which starts afresh', async () => {
  updates.status = { ...status, updater_status: { state: 'failed', stage: 'failed', error: 'The backup did not finish.' } };
  let answer!: (v: unknown) => void;
  vi.mocked(post).mockReturnValueOnce(new Promise((yes) => (answer = yes)));
  open(COOKIE_SESSION, true);
  expect(alert()).toBe('The last update did not finish: The backup did not finish.');
  update().click();
  flushSync();
  expect(target.querySelector('.upd-progress')?.textContent).toContain('Starting update');
  expect(alert()).toBeUndefined();
  answer({ state: 'running', stage: 'fetching' });
  await vi.waitFor(() => expect(updates.status?.updater_status?.stage).toBe('fetching'));
});

it('a try the server refuses leaves what was known about the last one', async () => {
  const last = { state: 'failed', stage: 'failed', error: 'The backup did not finish.' } as const;
  updates.status = { ...status, updater_status: last };
  vi.mocked(post).mockRejectedValueOnce(new ApiError(503, 'Could not reach updater helper'));
  open(COOKIE_SESSION, true);
  update().click();
  await vi.waitFor(() => expect(board.toast).toBe('Could not reach updater helper'));
  expect(updates.status?.updater_status).toEqual(last);
});

describe('signed in with a token', () => {
  it('asks for the password, sends it once and keeps it nowhere', async () => {
    const stored = vi.spyOn(Storage.prototype, 'setItem');
    const logged = [vi.spyOn(console, 'log'), vi.spyOn(console, 'error'), vi.spyOn(console, 'warn')];
    open('slate_x', true);
    expect(field()!.autocomplete).toBe('current-password');
    expect(update().disabled).toBe(true);
    type(SECRET);
    update().click();
    await vi.waitFor(() => expect(updates.isRunning).toBe(true));
    flushSync();
    expect(vi.mocked(post).mock.calls).toEqual([['/settings/updates/apply', { ref: 'v0.3.0', confirm_password: SECRET }]]);
    expect(target.innerHTML).not.toContain(SECRET);
    expect(JSON.stringify([updates.status, updates.error, board.toast])).not.toContain(SECRET);
    for (const spy of [stored, ...logged]) expect(JSON.stringify(spy.mock.calls)).not.toContain(SECRET);
  });

  it.each([
    [403, 'That password is not right. Slate was not updated.', 'That password is not right. Slate was not updated.'],
    [429, 'Too many attempts. Try again in a minute.', 'Too many attempts. Try again in a minute.'],
    [503, 'Could not reach updater helper', 'Could not reach updater helper'],
  ])('a refusal (%s) is said in the dialog, with an empty field to try again', async (code, detail, says) => {
    vi.mocked(post).mockRejectedValueOnce(new ApiError(code, detail));
    updates.status = { ...status, updater_status: { state: 'failed', error: 'An older failure.' } };
    open('slate_x', true);
    type('wrong one');
    update().click();
    await vi.waitFor(() => expect(alert()).toBe(says));
    expect(target.querySelectorAll('[role="alert"]')).toHaveLength(1); // not the older failure too
    expect(updates.isRunning).toBe(false);
    expect(field()!.value).toBe('');
    await vi.waitFor(() => expect(document.activeElement).toBe(field()));
    expect(board.toast).toBeNull(); // said once
    type(SECRET);
    update().click();
    await vi.waitFor(() => expect(updates.isRunning).toBe(true));
    expect(vi.mocked(post)).toHaveBeenLastCalledWith('/settings/updates/apply', { ref: 'v0.3.0', confirm_password: SECRET });
  });

  it('an owner with no password set updates in one click: there is none to ask for', async () => {
    open('slate_x', false);
    expect(field()).toBeNull();
    update().click();
    await vi.waitFor(() => expect(updates.isRunning).toBe(true));
    expect(vi.mocked(post).mock.calls).toEqual([['/settings/updates/apply', { ref: 'v0.3.0' }]]);
  });

  it('asks nothing when there is nothing to start from here', () => {
    updates.status = { ...status, updater_configured: false };
    open('slate_x', true);
    expect(field()).toBeNull();
  });
});
