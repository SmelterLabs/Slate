// @vitest-environment happy-dom
import { flushSync, mount, unmount } from 'svelte';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { AuditPage as AuditPageData, RunRevertPreview } from '../../lib/types';

const mocks = vi.hoisted(() => ({
  get: vi.fn(),
  post: vi.fn(),
  flash: vi.fn(),
  fail: vi.fn(),
  refetchItems: vi.fn(),
}));

vi.mock('../../lib/api', () => ({
  ApiError: class ApiError extends Error {
    status: number;
    constructor(status: number, message: string) {
      super(message);
      this.status = status;
    }
  },
  get: mocks.get,
  post: mocks.post,
}));

vi.mock('../../lib/store.svelte', () => ({
  board: {
    me: {
      account: { id: 'alex', handle: 'alex', display_name: 'Alex', kind: 'person', role: 'owner' },
      scopes: ['write'],
      token_id: 't1',
      prefs: {},
      access: { all: true, level: 'edit', manage: true, general: true, sections: {}, lists: {} },
    },
    token: 'tok',
    now: new Date('2026-10-29T15:00:00Z'),
    sections: [],
    listsOf: () => [],
    onEvent: () => () => {},
    flash: mocks.flash,
    fail: mocks.fail,
    loadFailed: vi.fn(),
    open: vi.fn(),
    refetchItems: mocks.refetchItems,
  },
}));

import AuditPage from './AuditPage.svelte';

const samplePage: AuditPageData = {
  has_more: false,
  next_before: null,
  entries: [
    {
      id: 'E2',
      at: '2026-10-29T14:10:00Z',
      type: 'item.status_changed',
      field: 'status_id',
      before: 'st-open',
      after: 'st-done',
      source: 'api',
      session_ref: 'run-alpha-1',
      run_key: 'session:ag1:run-alpha-1',
      run_label: 'run-alpha-1',
      reversibility: 'external_irreversible',
      external_effects: ['webhook'],
      actor: { id: 'ag1', handle: 'my-agent', display_name: 'My Agent', kind: 'agent' },
      item_id: 'I1',
      subject_id: 'I1',
      item: { id: 'I1', title: 'Ship release notes', list_id: 'L1', list_name: 'Todo' },
      summary: 'changed the status of “Ship release notes”',
    },
    {
      id: 'E1',
      at: '2026-10-29T14:09:30Z',
      type: 'item.updated',
      field: 'title',
      before: 'Draft release notes',
      after: 'Ship release notes',
      source: 'api',
      session_ref: 'run-alpha-1',
      run_key: 'session:ag1:run-alpha-1',
      run_label: 'run-alpha-1',
      reversibility: 'reversible',
      external_effects: [],
      actor: { id: 'ag1', handle: 'my-agent', display_name: 'My Agent', kind: 'agent' },
      item_id: 'I1',
      subject_id: 'I1',
      item: { id: 'I1', title: 'Ship release notes', list_id: 'L1', list_name: 'Todo' },
      summary: 'changed title on “Ship release notes”',
    },
  ],
};

const samplePreview: RunRevertPreview = {
  run_key: 'session:ag1:run-alpha-1',
  reversible_count: 2,
  conflict_count: 0,
  external_irreversible_count: 1,
  not_reversible_count: 0,
  can_revert: true,
  can_revert_partial: false,
  steps: [
    {
      event_id: 'E2',
      at: '2026-10-29T14:10:00Z',
      type: 'item.status_changed',
      field: 'status_id',
      item_id: 'I1',
      item_title: 'Ship release notes',
      summary: 'changed the status of “Ship release notes”',
      status: 'ready',
      board_reversible: true,
      before: 'st-open',
      after: 'st-done',
      current: 'st-done',
      external_effects: ['webhook'],
      reason: 'Board value can be restored; external webhook delivery already sent cannot be undone',
    },
    {
      event_id: 'E1',
      at: '2026-10-29T14:09:30Z',
      type: 'item.updated',
      field: 'title',
      item_id: 'I1',
      item_title: 'Ship release notes',
      summary: 'changed title on “Ship release notes”',
      status: 'ready',
      board_reversible: true,
      before: 'Draft release notes',
      after: 'Ship release notes',
      current: 'Ship release notes',
      external_effects: [],
      reason: null,
    },
  ],
};

describe('AuditPage run grouping and revert preview', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mocks.get.mockImplementation(async (path: string) => {
      if (path.startsWith('/audit/facets')) return { types: [], actors: [], sections: [] };
      return samplePage;
    });
    mocks.post.mockImplementation(async (path: string) => {
      if (path === '/audit/revert-preview') return samplePreview;
      if (path === '/audit/revert-run') {
        return { reverted: 2, skipped_conflicts: 0, external_irreversible_count: 1, item_ids: ['I1'] };
      }
      return {};
    });
  });

  it('groups entries by run, displays reversible vs external-irreversible chips, previews and reverts the run', async () => {
    const target = document.createElement('div');
    const app = mount(AuditPage, { target });
    try {
      await vi.waitFor(() => expect(target.querySelector('[data-audit-run="session:ag1:run-alpha-1"]')).not.toBeNull());
      const group = target.querySelector('[data-audit-run="session:ag1:run-alpha-1"]')!;
      expect(group.querySelector('[data-run-reversible-count="1"]')?.textContent).toBe('1 reversible');
      expect(group.querySelector('[data-run-external-count="1"]')?.textContent).toBe('1 external · irreversible');
      expect(target.querySelector('[data-reversibility="reversible"]')?.textContent).toBe('Reversible');
      expect(target.querySelector('[data-reversibility="external_irreversible"]')?.textContent).toContain(
        'External · irreversible (webhook)',
      );

      const previewBtn = group.querySelector<HTMLButtonElement>('[data-preview-run-revert="session:ag1:run-alpha-1"]')!;
      flushSync(() => previewBtn.click());
      await vi.waitFor(() =>
        expect(target.querySelector('[data-confirm-run-revert="session:ag1:run-alpha-1"]')).not.toBeNull(),
      );
      expect(mocks.post).toHaveBeenCalledWith('/audit/revert-preview', { run_key: 'session:ag1:run-alpha-1' });

      const previewPanel = target.querySelector('[data-run-revert-preview="session:ag1:run-alpha-1"]')!;
      expect(previewPanel.textContent).toContain('2 ready to revert');
      expect(previewPanel.textContent).toContain('1 external · irreversible');
      expect(previewPanel.textContent).toContain('cannot be unsent');

      const confirmBtn = previewPanel.querySelector<HTMLButtonElement>(
        '[data-confirm-run-revert="session:ag1:run-alpha-1"]',
      )!;
      expect(confirmBtn.textContent?.trim()).toBe('Revert 2 changes');
      flushSync(() => confirmBtn.click());
      await vi.waitFor(() =>
        expect(mocks.post).toHaveBeenCalledWith('/audit/revert-run', {
          run_key: 'session:ag1:run-alpha-1',
          skip_conflicts: false,
        }),
      );
      await vi.waitFor(() => expect(mocks.refetchItems).toHaveBeenCalledWith(['I1']));
    } finally {
      await unmount(app);
    }
  });
});
