// @vitest-environment happy-dom
import { flushSync, mount, unmount } from 'svelte';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const apiMock = vi.fn();
const getMock = vi.fn();
const postMock = vi.fn();

vi.mock('../lib/api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../lib/api')>();
  return {
    ...actual,
    api: (...args: unknown[]) => apiMock(...args),
    get: (...args: unknown[]) => getMock(...args),
    post: (...args: unknown[]) => postMock(...args),
  };
});

import { board } from '../lib/store.svelte';
import InvitationPanel from './InvitationPanel.svelte';

const acceptedInvite = {
  id: 'inv-1',
  account_id: 'AccIdRaw1234',
  display_name: 'Sam Example',
  handle: 'sam',
  created_at: '2026-12-01T00:00:00Z',
  expires_at: '2027-01-01T00:00:00Z',
  accepted_at: '2026-12-01T00:00:00Z',
  revoked_at: null,
  session_expires_at: '2027-01-01T00:00:00Z',
  session_revoked_at: null,
  session_user_agent:
    'Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.0 Mobile/15E148 Safari/604.1',
};

const pendingInvite = {
  id: 'inv-2',
  account_id: 'PendingRaw99',
  display_name: 'Sam Example',
  handle: 'sam',
  created_at: '2026-12-15T00:00:00Z',
  expires_at: '2029-01-01T00:00:00Z',
  accepted_at: null,
  revoked_at: null,
  session_expires_at: null,
  session_revoked_at: null,
  session_user_agent: null,
};

async function flushMicrotasks() {
  await new Promise((resolve) => setTimeout(resolve, 0));
  flushSync();
}

describe('InvitationPanel', () => {
  let target: HTMLDivElement;

  beforeEach(() => {
    apiMock.mockReset();
    getMock.mockReset();
    postMock.mockReset();
    getMock.mockResolvedValue([acceptedInvite]);
    // Deliberately leave board.accounts empty to prove account_id is never shown.
    board.accounts = {};
    target = document.createElement('div');
    document.body.appendChild(target);
  });

  afterEach(() => {
    vi.restoreAllMocks();
    target.remove();
  });

  it('shows guest display name and device/date, never an account id', async () => {
    getMock.mockResolvedValueOnce([acceptedInvite, pendingInvite]);
    const app = mount(InvitationPanel, {
      target,
      props: { sectionId: 'sec-1', sectionName: 'Client Project', isPrivate: true },
    });
    try {
      await flushMicrotasks();
      const rows = [...target.querySelectorAll<HTMLElement>('[data-testid="invite-row"]')];
      expect(rows).toHaveLength(2);
      expect(rows[0].textContent).toContain('Sam Example');
      expect(rows[0].textContent).toContain('Safari on iPhone');
      expect(rows[0].textContent).not.toContain('AccIdRaw1234');
      expect(rows[1].textContent).toContain('Sam Example');
      expect(rows[1].textContent).toContain('Sent');
      expect(rows[1].textContent).toContain('Pending');
      expect(rows[1].textContent).not.toContain('PendingRaw99');
    } finally {
      unmount(app);
    }
  });

  it('shows lowercase handle format hint and title attribute on Guest handle input', async () => {
    const app = mount(InvitationPanel, {
      target,
      props: { sectionId: 'sec-1', sectionName: 'Client Project', isPrivate: true },
    });
    try {
      await flushMicrotasks();
      const handleInput = target.querySelector<HTMLInputElement>('input[aria-label="Guest handle"]')!;
      expect(handleInput.title).toMatch(/lowercase/i);
      const hintId = handleInput.getAttribute('aria-describedby');
      expect(hintId).toBeTruthy();
      const hint = target.querySelector<HTMLElement>(`#${hintId}`)!;
      expect(hint.textContent).toMatch(/lowercase/i);
    } finally {
      unmount(app);
    }
  });

  it('reissue copies link to clipboard and focuses link input, or shows fallback hint if clipboard fails', async () => {
    postMock.mockResolvedValueOnce({ secret: 'invite_secret_reissued_1' });
    const writeText = vi.fn().mockResolvedValueOnce(undefined);
    Object.defineProperty(navigator, 'clipboard', {
      configurable: true,
      value: { writeText },
    });

    const app = mount(InvitationPanel, {
      target,
      props: { sectionId: 'sec-1', sectionName: 'Client Project', isPrivate: true },
    });
    try {
      await flushMicrotasks();
      const reissueBtn = [...target.querySelectorAll<HTMLButtonElement>('button')].find(
        (b) => b.textContent === 'Copy a link for another device',
      )!;
      reissueBtn.click();
      await flushMicrotasks();

      const linkInput = target.querySelector<HTMLInputElement>('input[aria-label="Invitation link"]')!;
      expect(linkInput.value).toContain('#/invite?secret=invite_secret_reissued_1');
      expect(writeText).toHaveBeenCalledWith(linkInput.value);
      expect(document.activeElement).toBe(linkInput);

      // Now test clipboard failure fallback
      postMock.mockResolvedValueOnce({ secret: 'invite_secret_reissued_2' });
      writeText.mockRejectedValueOnce(new Error('denied'));
      reissueBtn.click();
      await flushMicrotasks();

      expect(target.textContent).toContain('Could not copy automatically');
      expect(document.activeElement).toBe(target.querySelector('input[aria-label="Invitation link"]'));
    } finally {
      unmount(app);
    }
  });

  it('names per-device sign out clearly on accepted sessions and cancels pending invitations by themselves', async () => {
    apiMock.mockResolvedValue(undefined);
    getMock.mockResolvedValue([acceptedInvite, pendingInvite]);
    const app = mount(InvitationPanel, {
      target,
      props: { sectionId: 'sec-1', sectionName: 'Client Project', isPrivate: true },
    });
    try {
      await flushMicrotasks();
      const signOutBtn = [...target.querySelectorAll<HTMLButtonElement>('button')].find(
        (b) => b.textContent === 'Sign out this device',
      )!;
      expect(signOutBtn).toBeDefined();
      signOutBtn.click();
      flushSync();

      expect(apiMock).not.toHaveBeenCalled();
      const keepBtn = [...target.querySelectorAll<HTMLButtonElement>('button')].find(
        (b) => b.textContent === 'Keep',
      )!;
      keepBtn.click();
      flushSync();
      expect(apiMock).not.toHaveBeenCalled();

      // Pending invitation can be cancelled by itself.
      const cancelPendingBtn = [...target.querySelectorAll<HTMLButtonElement>('button')].find(
        (b) => b.textContent === 'Cancel invitation',
      )!;
      expect(cancelPendingBtn).toBeDefined();
      cancelPendingBtn.click();
      flushSync();
      const confirmCancel = [...target.querySelectorAll<HTMLButtonElement>('button')].find(
        (b) => b.textContent === 'Confirm cancel',
      )!;
      confirmCancel.click();
      await flushMicrotasks();
      expect(apiMock).toHaveBeenCalledWith('DELETE', '/invitations/inv-2');
    } finally {
      unmount(app);
    }
  });

  it('auto-fills Guest handle from Guest name while remaining editable, and summarizes guest access in one line', async () => {
    const app = mount(InvitationPanel, {
      target,
      props: { sectionId: 'sec-1', sectionName: 'Client Project', isPrivate: true },
    });
    try {
      await flushMicrotasks();
      const nameInput = target.querySelector<HTMLInputElement>('input[aria-label="Guest name"]')!;
      const handleInput = target.querySelector<HTMLInputElement>('input[aria-label="Guest handle"]')!;

      nameInput.value = 'Sam Example';
      nameInput.dispatchEvent(new Event('input', { bubbles: true }));
      flushSync();
      expect(handleInput.value).toBe('sam-example');

      // Manual edit sticks when name changes further.
      handleInput.value = 'sam-e';
      handleInput.dispatchEvent(new Event('input', { bubbles: true }));
      flushSync();
      nameInput.value = 'Sam Example Jr';
      nameInput.dispatchEvent(new Event('input', { bubbles: true }));
      flushSync();
      expect(handleInput.value).toBe('sam-e');

      // One-line summary names what a guest can see and when access ends.
      const summary = target.querySelector<HTMLElement>('[data-invite-summary]')!;
      expect(summary).not.toBeNull();
      expect(summary.textContent).toContain('Client Project');
      expect(summary.textContent).toMatch(/30 days/i);
    } finally {
      unmount(app);
    }
  });
});
