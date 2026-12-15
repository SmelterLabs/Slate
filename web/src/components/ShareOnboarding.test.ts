// @vitest-environment happy-dom
import { flushSync, mount, unmount } from 'svelte';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const getMock = vi.fn();
const postMock = vi.fn();

vi.mock('../lib/api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../lib/api')>();
  return {
    ...actual,
    get: (...args: unknown[]) => getMock(...args),
    post: (...args: unknown[]) => postMock(...args),
    put: vi.fn(async () => ({})),
    patch: vi.fn(async () => ({})),
  };
});

import { board } from '../lib/store.svelte';
import InvitationPanel from './InvitationPanel.svelte';
import ShareDialog from './ShareDialog.svelte';

async function settle() {
  await Promise.resolve();
  await Promise.resolve();
  flushSync();
}

describe('InvitationPanel and ShareDialog onboarding', () => {
  let target: HTMLDivElement;

  beforeEach(() => {
    target = document.createElement('div');
    document.body.appendChild(target);
    getMock.mockReset();
    postMock.mockReset();
    board.me = {
      account: { id: 'A1', handle: 'alex', display_name: 'Alex', kind: 'person', role: 'owner' },
      token_id: 'T1',
      scopes: ['admin'],
      prefs: {},
    };
    board.sections = [
      {
        id: 'S1',
        name: 'Client Project',
        slug: 'client-project',
        position: 0,
        audience: 'work',
        created_at: '2026-01-01T00:00:00Z',
        archived_at: null,
        color: 'blue',
        private: true,
      },
    ];
  });

  afterEach(() => {
    target.remove();
    vi.restoreAllMocks();
  });

  it('auto-derives guest handle from guest name until manually edited', async () => {
    getMock.mockResolvedValue([]);
    postMock.mockResolvedValue({ secret: 'invite_abc' });

    const app = mount(InvitationPanel, {
      target,
      props: { sectionId: 'S1', sectionName: 'Client Project', isPrivate: true },
    });
    try {
      await settle();
      const nameInput = target.querySelector<HTMLInputElement>('input[aria-label="Guest name"]')!;
      const handleInput = target.querySelector<HTMLInputElement>('input[aria-label="Guest handle"]')!;

      nameInput.value = 'Project Guest';
      nameInput.dispatchEvent(new Event('input', { bubbles: true }));
      flushSync();
      expect(handleInput.value).toBe('project-guest');

      // Manual edit stops further auto-derivation.
      handleInput.value = 'custom-guest';
      handleInput.dispatchEvent(new Event('input', { bubbles: true }));
      flushSync();

      nameInput.value = 'Another Name';
      nameInput.dispatchEvent(new Event('input', { bubbles: true }));
      flushSync();
      expect(handleInput.value).toBe('custom-guest');
    } finally {
      unmount(app);
    }
  });

  it('renders .share-who access list above InvitationPanel in ShareDialog', async () => {
    getMock.mockImplementation(async (path: string) => {
      if (path.endsWith('/access')) return [{ account_id: 'A1', level: 'edit', via: 'role' }];
      if (path === '/members') return [{ account: board.me!.account, role: 'owner' }];
      return [];
    });

    const app = mount(ShareDialog, { target, props: { kind: 'section', id: 'S1' } });
    try {
      await settle();
      const who = target.querySelector('.share-who')!;
      const invite = target.querySelector('.invite-panel')!;
      expect(who).not.toBeNull();
      expect(invite).not.toBeNull();
      expect(who.compareDocumentPosition(invite) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    } finally {
      unmount(app);
    }
  });
});
