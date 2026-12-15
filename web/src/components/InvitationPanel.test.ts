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

const sampleInvite = {
  id: 'inv-1',
  account_id: 'acc-guest',
  expires_at: '2027-01-01T00:00:00Z',
  accepted_at: '2026-12-01T00:00:00Z',
  revoked_at: null,
  session_expires_at: '2027-01-01T00:00:00Z',
  session_revoked_at: null,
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
    getMock.mockResolvedValue([sampleInvite]);
    board.accounts = {
      'acc-guest': { id: 'acc-guest', handle: 'guest-one', display_name: 'Guest One', kind: 'person', role: 'guest' },
    };
    target = document.createElement('div');
    document.body.appendChild(target);
  });

  afterEach(() => {
    vi.restoreAllMocks();
    target.remove();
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

  it('requires inline Confirm cancel / Keep confirmation before calling DELETE /invitations/{id}', async () => {
    apiMock.mockResolvedValue(undefined);
    const app = mount(InvitationPanel, {
      target,
      props: { sectionId: 'sec-1', sectionName: 'Client Project', isPrivate: true },
    });
    try {
      await flushMicrotasks();
      const cancelBtn = [...target.querySelectorAll<HTMLButtonElement>('button')].find(
        (b) => b.textContent === 'Cancel invitation / session',
      )!;
      cancelBtn.click();
      flushSync();

      expect(apiMock).not.toHaveBeenCalled();
      const confirmBtn = [...target.querySelectorAll<HTMLButtonElement>('button')].find(
        (b) => b.textContent === 'Confirm cancel',
      )!;
      const keepBtn = [...target.querySelectorAll<HTMLButtonElement>('button')].find(
        (b) => b.textContent === 'Keep',
      )!;
      expect(confirmBtn).toBeDefined();
      expect(keepBtn).toBeDefined();

      // Clicking Keep aborts without calling DELETE
      keepBtn.click();
      flushSync();
      expect(apiMock).not.toHaveBeenCalled();
      expect(
        [...target.querySelectorAll<HTMLButtonElement>('button')].some(
          (b) => b.textContent === 'Cancel invitation / session',
        ),
      ).toBe(true);

      // Clicking again and confirming calls DELETE /invitations/inv-1
      const cancelBtnAgain = [...target.querySelectorAll<HTMLButtonElement>('button')].find(
        (b) => b.textContent === 'Cancel invitation / session',
      )!;
      cancelBtnAgain.click();
      flushSync();
      const confirmBtnAgain = [...target.querySelectorAll<HTMLButtonElement>('button')].find(
        (b) => b.textContent === 'Confirm cancel',
      )!;
      confirmBtnAgain.click();
      await flushMicrotasks();

      expect(apiMock).toHaveBeenCalledWith('DELETE', '/invitations/inv-1');
    } finally {
      unmount(app);
    }
  });
});
