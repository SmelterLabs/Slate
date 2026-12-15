// @vitest-environment happy-dom
import { flushSync, mount, unmount } from 'svelte';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { InboxEntry } from '../../lib/inbox.svelte';

const { boardState, inboxState } = vi.hoisted(() => {
  const entry = (overrides: Partial<InboxEntry> & { id: string; itemId: string; title?: string }): InboxEntry => ({
    event: {
      id: overrides.id,
      item_id: overrides.itemId,
      subject_id: null,
      actor_id: 'agent1',
      source: 'api',
      type: 'comment.added',
      field: null,
      before: null,
      after: { body_md: 'Hello @alex' },
      session_ref: null,
      at: '2026-10-29T10:00:00Z',
    },
    reason: overrides.reason ?? 'mention',
    read: overrides.read ?? false,
    item_title: overrides.title ?? 'Fix gutter',
    list_id: 'L1',
    doc_id: null,
    channel: null,
  });

  const entries: InboxEntry[] = [
    entry({ id: 'E1', itemId: 'I1', title: 'Fix gutter', reason: 'mention', read: false }),
    entry({ id: 'E2', itemId: 'I1', title: 'Fix gutter', reason: 'reply', read: false }),
    entry({ id: 'E3', itemId: 'I2', title: 'Ship release', reason: 'assigned', read: true }),
  ];

  return {
    boardState: {
      needsMe: [],
      projectNeeds: [],
      me: { account: { id: 'me', display_name: 'Alex', handle: 'alex' } },
      now: new Date('2026-10-29T12:00:00Z'),
      lists: { L1: { id: 'L1', name: 'Home', statuses: [] } },
      items: {
        I1: { id: 'I1', title: 'Fix gutter', list_id: 'L1' },
        I2: { id: 'I2', title: 'Ship release', list_id: 'L1' },
      },
      accounts: {
        me: { id: 'me', handle: 'alex', display_name: 'Alex', kind: 'person' },
        agent1: { id: 'agent1', handle: 'my-agent', display_name: 'My Agent', kind: 'agent' },
      },
      accountName: (id: string) => (id === 'agent1' ? 'My Agent' : 'Alex'),
      open: vi.fn(),
      canRun: () => false,
      runLabel: () => 'Run now',
      runAction: vi.fn(),
    },
    inboxState: {
      loaded: true,
      entries,
      unread: 2,
      readAll: vi.fn(async () => {}),
      clearAll: vi.fn(async () => {}),
      clearGroup: vi.fn(async () => {}),
      open: vi.fn(),
    },
  };
});

vi.mock('../../lib/store.svelte', () => ({ board: boardState }));
vi.mock('../../lib/inbox.svelte', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../../lib/inbox.svelte')>();
  return { ...actual, inbox: inboxState };
});

import InboxPage from './InboxPage.svelte';

let target: HTMLDivElement;
let app: ReturnType<typeof mount>;

beforeEach(() => {
  inboxState.clearAll.mockClear();
  inboxState.clearGroup.mockClear();
  inboxState.readAll.mockClear();
  target = document.createElement('div');
  document.body.appendChild(target);
  app = mount(InboxPage, { target });
  flushSync();
});

afterEach(async () => {
  await unmount(app);
  target.remove();
});

describe('InboxPage triage hardening', () => {
  it('requires inline confirmation before calling inbox.clearAll() and cancels on Cancel or Escape', async () => {
    const clearAllBtn = [...target.querySelectorAll('button')].find((b) => b.textContent?.trim() === 'Clear all')!;
    clearAllBtn.click();
    flushSync();

    expect(inboxState.clearAll).not.toHaveBeenCalled();
    const confirmBtn = [...target.querySelectorAll('button')].find((b) => b.textContent?.trim() === 'Confirm clear all');
    const cancelBtn = [...target.querySelectorAll('button')].find((b) => b.textContent?.trim() === 'Cancel');
    expect(confirmBtn).toBeTruthy();
    expect(cancelBtn).toBeTruthy();

    // Cancel closes confirmation without clearing.
    cancelBtn!.click();
    flushSync();
    expect(inboxState.clearAll).not.toHaveBeenCalled();
    expect([...target.querySelectorAll('button')].some((b) => b.textContent?.trim() === 'Confirm clear all')).toBe(false);

    // Escape also cancels without clearing.
    const clearAllAgain = [...target.querySelectorAll('button')].find((b) => b.textContent?.trim() === 'Clear all')!;
    clearAllAgain.click();
    flushSync();
    window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
    flushSync();
    expect(inboxState.clearAll).not.toHaveBeenCalled();
    expect([...target.querySelectorAll('button')].some((b) => b.textContent?.trim() === 'Confirm clear all')).toBe(false);

    // Confirming calls clearAll().
    const clearAllThird = [...target.querySelectorAll('button')].find((b) => b.textContent?.trim() === 'Clear all')!;
    clearAllThird.click();
    flushSync();
    const confirmBtn2 = [...target.querySelectorAll('button')].find((b) => b.textContent?.trim() === 'Confirm clear all')!;
    confirmBtn2.click();
    flushSync();
    expect(inboxState.clearAll).toHaveBeenCalledTimes(1);
  });

  it('wires accessible tablist keyboard navigation, roving tabindex, and tabpanel attributes', () => {
    const tablist = target.querySelector('[role="tablist"]');
    expect(tablist?.getAttribute('aria-label')).toBe('Filter inbox');

    const tabs = [...target.querySelectorAll<HTMLButtonElement>('[role="tab"]')];
    expect(tabs).toHaveLength(5);
    expect(tabs[0].getAttribute('aria-selected')).toBe('true');
    expect(tabs[0].tabIndex).toBe(0);
    expect(tabs.slice(1).every((t) => t.tabIndex === -1)).toBe(true);
    expect(tabs.every((t) => t.getAttribute('aria-controls') === 'inbox-panel')).toBe(true);

    const panel = target.querySelector('[role="tabpanel"]');
    expect(panel?.id).toBe('inbox-panel');
    expect(panel?.getAttribute('aria-labelledby')).toBe('inbox-tab-all');

    // ArrowRight moves to Unread
    tabs[0].focus();
    tabs[0].dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowRight', bubbles: true }));
    flushSync();
    expect(tabs[1].getAttribute('aria-selected')).toBe('true');
    expect(tabs[1].tabIndex).toBe(0);
    expect(document.activeElement).toBe(tabs[1]);
    expect(panel?.getAttribute('aria-labelledby')).toBe('inbox-tab-unread');

    // End moves to Agent activity
    tabs[1].dispatchEvent(new KeyboardEvent('keydown', { key: 'End', bubbles: true }));
    flushSync();
    expect(tabs[4].getAttribute('aria-selected')).toBe('true');
    expect(document.activeElement).toBe(tabs[4]);

    // ArrowLeft moves to Assigned to me
    tabs[4].dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowLeft', bubbles: true }));
    flushSync();
    expect(tabs[3].getAttribute('aria-selected')).toBe('true');
    expect(document.activeElement).toBe(tabs[3]);

    // Home returns to All
    tabs[3].dispatchEvent(new KeyboardEvent('keydown', { key: 'Home', bubbles: true }));
    flushSync();
    expect(tabs[0].getAttribute('aria-selected')).toBe('true');
    expect(document.activeElement).toBe(tabs[0]);
  });

  it('marks inbox-dot decorative, exposes unread count in row button, and labels row Clear buttons per item', () => {
    const row1 = target.querySelector('.inbox-row[data-item="I1"]')!;
    const dot = row1.querySelector('.inbox-dot')!;
    expect(dot.getAttribute('aria-hidden')).toBe('true');
    expect(dot.hasAttribute('aria-label')).toBe(false);

    const mainBtn = row1.querySelector<HTMLButtonElement>('.inbox-main')!;
    expect(mainBtn.textContent).toContain('2 unread');

    const clearBtn = row1.querySelector<HTMLButtonElement>('.inbox-side button')!;
    expect(clearBtn.getAttribute('aria-label')).toBe('Clear Fix gutter');

    const row2 = target.querySelector('.inbox-row[data-item="I2"]')!;
    expect(row2.querySelector<HTMLButtonElement>('.inbox-side button')?.getAttribute('aria-label')).toBe('Clear Ship release');
  });
});
