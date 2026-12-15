// @vitest-environment happy-dom
import { flushSync, mount, unmount } from 'svelte';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

vi.mock('../lib/api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../lib/api')>();
  return {
    ...actual,
    get: vi.fn(async () => ({})),
    post: vi.fn(async () => ({})),
    put: vi.fn(async () => ({})),
  };
});

import { board } from '../lib/store.svelte';
import { updates, type UpdateStatus } from '../lib/updates.svelte';
import UpdateButton from './UpdateButton.svelte';
import UpdateDialog from './UpdateDialog.svelte';

const status: UpdateStatus = {
  enabled: true,
  channel: 'stable',
  current_version: '0.2.0',
  current_rev: 'abc1234',
  current_commit: 'abc1234',
  commits_ahead: 0,
  commits_behind: 0,
  display_version: 'v0.2.0',
  active_runs: 0,
  available: true,
  latest_version: 'v0.3.0',
  latest_title: 'v0.3.0',
  notes_md: 'Bug fixes',
  release_url: 'https://example.com/releases/v0.3.0',
  published_at: '2026-12-01T00:00:00Z',
  checked_at: '2026-12-01T00:00:00Z',
  error: null,
  updater_configured: true,
  updater_status: null,
  target_ref: 'v0.3.0',
  manual_command: 'docker compose pull && docker compose up -d',
};

describe('UpdateButton', () => {
  beforeEach(() => {
    board.me = {
      account: { id: 'me', handle: 'alex', display_name: 'Alex', kind: 'person', role: 'owner' },
      token_id: 'T1',
      scopes: ['admin'],
      prefs: {},
    };
    updates.status = status;
    updates.dialogOpen = false;
    updates.checking = false;
    updates.applying = false;
  });

  afterEach(() => {
    updates.dialogOpen = false;
    vi.restoreAllMocks();
  });

  for (const mode of ['desktop', 'mobile'] as const) {
    it(`${mode}: opens the root update dialog, traps Tab, dismisses on Escape without leaking, and returns focus to the trigger`, () => {
      vi.spyOn(HTMLElement.prototype, 'getClientRects').mockReturnValue([{}] as unknown as DOMRectList);
      vi.spyOn(updates, 'checkNow').mockResolvedValue();
      const windowEsc = vi.fn();
      const onWindowKey = (e: KeyboardEvent) => {
        if (e.key === 'Escape') windowEsc(e);
      };
      window.addEventListener('keydown', onWindowKey);

      const target = document.createElement('div');
      document.body.appendChild(target);
      const triggerHost = document.createElement('div');
      const dialogHost = document.createElement('div');
      target.append(triggerHost, dialogHost);
      const btn = mount(UpdateButton, { target: triggerHost, props: { mode } });
      let dialog: ReturnType<typeof mount> | null = null;

      try {
        const trigger = triggerHost.querySelector<HTMLButtonElement>(
          mode === 'desktop' ? '.upd-pill' : '.upd-trigger-icon',
        )!;
        expect(trigger).not.toBeNull();
        expect(trigger.querySelector('.upd-dot')).not.toBeNull();
        expect(trigger.textContent?.trim()).toBe(mode === 'desktop' ? 'Update v0.3.0' : 'Update');
        trigger.focus();
        trigger.click();
        flushSync();

        expect(updates.dialogOpen).toBe(true);
        // UpdateButton itself no longer renders the dialog; App.svelte mounts UpdateDialog once at root.
        expect(triggerHost.querySelector('.upd-modal')).toBeNull();

        dialog = mount(UpdateDialog, { target: dialogHost });
        flushSync();

        const modal = dialogHost.querySelector<HTMLElement>('.upd-modal[role="dialog"]')!;
        expect(modal).not.toBeNull();
        expect(document.activeElement).toBe(modal);

        const controls = [...modal.querySelectorAll<HTMLElement>('button:not(:disabled), a[href]')];
        expect(controls.length).toBeGreaterThanOrEqual(3);
        controls.at(-1)!.focus();

        const tab = new KeyboardEvent('keydown', { key: 'Tab', bubbles: true, cancelable: true });
        controls.at(-1)!.dispatchEvent(tab);
        expect(tab.defaultPrevented).toBe(true);
        expect(document.activeElement).toBe(controls[0]);

        const esc = new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true });
        controls[0].dispatchEvent(esc);
        flushSync();

        expect(updates.dialogOpen).toBe(false);
        unmount(dialog);
        dialog = null;
        flushSync();

        expect(dialogHost.querySelector('.upd-modal')).toBeNull();
        expect(document.activeElement).toBe(trigger);
        expect(windowEsc).not.toHaveBeenCalled();
      } finally {
        window.removeEventListener('keydown', onWindowKey);
        if (dialog) unmount(dialog);
        unmount(btn);
        target.remove();
      }
    });
  }

  it('stays hidden when up to date or when the signed-in user is not an admin', () => {
    const host = document.createElement('div');
    document.body.appendChild(host);
    updates.status = { ...status, available: false };
    const btn = mount(UpdateButton, { target: host, props: { mode: 'desktop' } });
    try {
      flushSync();
      expect(host.querySelector('button')).toBeNull();

      updates.status = status;
      board.me = {
        account: { id: 'm1', handle: 'sam', display_name: 'Sam', kind: 'person', role: 'member' },
        token_id: 'T2',
        scopes: ['read', 'write'],
        prefs: {},
        access: { all: false, level: 'edit', manage: false, general: true, sections: {}, lists: {} },
      };
      flushSync();
      expect(host.querySelector('button')).toBeNull();
    } finally {
      unmount(btn);
      host.remove();
    }
  });
});
