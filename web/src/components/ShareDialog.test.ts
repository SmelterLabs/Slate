// @vitest-environment happy-dom
import { flushSync, mount, unmount } from 'svelte';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const apiMocks = vi.hoisted(() => ({
  del: vi.fn(async () => ({})),
  get: vi.fn(async (_path: string): Promise<unknown> => []),
  patch: vi.fn(async () => ({})),
  put: vi.fn(async () => ({})),
  api: vi.fn(async () => undefined),
  post: vi.fn(async () => ({})),
}));

vi.mock('../lib/api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../lib/api')>();
  return { ...actual, ...apiMocks };
});

import { board } from '../lib/store.svelte';
import type { AccessRow, Member } from '../lib/types';
import ShareDialog from './ShareDialog.svelte';

const OWNER_ROW: AccessRow = {
  account_id: 'A_OWNER',
  handle: 'alex',
  display_name: 'Alex',
  kind: 'person',
  role: 'owner',
  level: 'edit',
  via: 'role',
  share_id: null,
};

const MEMBERS: Member[] = [
  {
    account: { id: 'A_OWNER', handle: 'alex', display_name: 'Alex', kind: 'person', role: 'owner' },
    role: 'owner',
    shares: 0,
    last_active_at: null,
    invited_by_partner: false,
    invited_by_name: null,
  },
  {
    account: { id: 'A_PARTNER_GUEST', handle: 'lee', display_name: 'Lee', kind: 'person', role: 'guest' },
    role: 'guest',
    shares: 1,
    last_active_at: null,
    invited_by_partner: true,
    invited_by_name: 'Sam Partner',
  },
  {
    account: { id: 'A_OWNER_GUEST', handle: 'pat', display_name: 'Pat', kind: 'person', role: 'guest' },
    role: 'guest',
    shares: 1,
    last_active_at: null,
    invited_by_partner: false,
    invited_by_name: null,
  },
];

async function settle() {
  await new Promise((r) => setTimeout(r, 0));
  flushSync();
}

let target: HTMLDivElement;
let instance: Record<string, unknown> | null = null;

beforeEach(() => {
  vi.clearAllMocks();
  apiMocks.get.mockImplementation(async (path: string) => {
    if (path === '/sections/SEC2/access') return [OWNER_ROW];
    if (path === '/members') return MEMBERS;
    return [];
  });
  board.me = {
    account: { id: 'A_OWNER', handle: 'alex', display_name: 'Alex', kind: 'person', role: 'owner' },
    scopes: ['admin'],
    token_id: 'T1',
    prefs: {},
    timezone: 'UTC',
    access: { all: true, level: 'edit', manage: true, limited: false, general: true, sections: {}, lists: {} },
  };
  board.sections = [
    { id: 'SEC2', name: 'Other Project', slug: 'other-project', private: true, audience: 'work', position: 1, archived_at: null } as never,
  ];
  target = document.createElement('div');
  document.body.appendChild(target);
});

afterEach(() => {
  if (instance) unmount(instance);
  instance = null;
  target.remove();
  board.me = null;
  board.sections = [];
});

function chooseOption(select: HTMLSelectElement, value: string) {
  for (const opt of select.options) {
    opt.selected = opt.value === value;
  }
  select.value = value;
  select.dispatchEvent(new Event('change', { bubbles: true }));
  flushSync();
}

describe('ShareDialog Partner-invited guest warning', () => {
  it('warns before sharing another project with a Partner-invited guest and respects Cancel / Share anyway', async () => {
    instance = mount(ShareDialog, { target, props: { kind: 'section', id: 'SEC2' } });
    await settle();

    const select = target.querySelector<HTMLSelectElement>('select[aria-label="Person or agent to share with"]')!;
    const form = select.closest('form')!;

    expect([...select.options].map((o) => o.value)).toContain('A_PARTNER_GUEST');
    chooseOption(select, 'A_PARTNER_GUEST');
    expect(select.value).toBe('A_PARTNER_GUEST');
    const shareBtn = form.querySelector<HTMLButtonElement>('button[type="submit"]')!;
    expect(shareBtn.disabled).toBe(false);

    form.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    await settle();

    // Must not call PUT /shares yet; confirmation warning is displayed naming the Partner.
    expect(apiMocks.put).not.toHaveBeenCalled();
    const dialog = target.querySelector('[role="alertdialog"][aria-label="Confirm sharing with Partner-invited guest"]');
    expect(dialog).not.toBeNull();
    expect(dialog!.textContent).toContain('Sam Partner');
    expect(dialog!.textContent).toContain('invite link');

    // Clicking Cancel closes the warning without calling PUT /shares.
    const cancelBtn = [...dialog!.querySelectorAll<HTMLButtonElement>('button')].find(
      (b) => b.textContent?.trim() === 'Cancel',
    )!;
    cancelBtn.click();
    await settle();
    expect(target.querySelector('[role="alertdialog"][aria-label="Confirm sharing with Partner-invited guest"]')).toBeNull();
    expect(apiMocks.put).not.toHaveBeenCalled();

    // Submitting again and clicking "Share anyway" calls PUT /shares.
    form.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    await settle();
    const dialog2 = target.querySelector('[role="alertdialog"][aria-label="Confirm sharing with Partner-invited guest"]')!;
    const confirmBtn = [...dialog2.querySelectorAll<HTMLButtonElement>('button')].find(
      (b) => b.textContent?.trim() === 'Share anyway',
    )!;
    confirmBtn.click();
    await settle();

    expect(apiMocks.put).toHaveBeenCalledWith('/shares', {
      account_id: 'A_PARTNER_GUEST',
      scope_kind: 'section',
      scope_id: 'SEC2',
      level: 'edit',
    });
  });

  it('shares immediately without warning for an owner-invited guest', async () => {
    instance = mount(ShareDialog, { target, props: { kind: 'section', id: 'SEC2' } });
    await settle();

    const select = target.querySelector<HTMLSelectElement>('select[aria-label="Person or agent to share with"]')!;
    const form = select.closest('form')!;

    chooseOption(select, 'A_OWNER_GUEST');

    form.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    await settle();

    expect(target.querySelector('[role="alertdialog"][aria-label="Confirm sharing with Partner-invited guest"]')).toBeNull();
    expect(apiMocks.put).toHaveBeenCalledWith('/shares', {
      account_id: 'A_OWNER_GUEST',
      scope_kind: 'section',
      scope_id: 'SEC2',
      level: 'edit',
    });
  });
});
