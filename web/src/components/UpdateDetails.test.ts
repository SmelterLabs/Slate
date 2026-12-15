// @vitest-environment happy-dom
import { createRawSnippet, flushSync, mount, unmount } from 'svelte';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

vi.mock('../lib/clipboard', () => ({
  copyText: vi.fn(async () => true),
}));

import { copyText } from '../lib/clipboard';
import { board } from '../lib/store.svelte';
import type { UpdateStatus } from '../lib/updates.svelte';
import UpdateDetails from './UpdateDetails.svelte';

const baseStatus: UpdateStatus = {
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
  notes_md: '- Fixed a bug\n- Improved speed',
  release_url: 'https://example.com/releases/v0.3.0',
  published_at: '2026-12-01T00:00:00Z',
  checked_at: '2026-12-01T00:00:00Z',
  error: null,
  updater_configured: false,
  updater_status: null,
  target_ref: 'v0.3.0',
  manual_command: 'docker compose pull && docker compose up -d',
};

function makeSnippet(html: string) {
  return createRawSnippet(() => ({
    render: () => html,
  }));
}

function mountDetails(props: {
  status?: Partial<UpdateStatus>;
  running?: boolean;
  surface?: 'modal' | 'banner';
  actions?: ReturnType<typeof makeSnippet>;
  manualActions?: ReturnType<typeof makeSnippet>;
  manualFooter?: ReturnType<typeof makeSnippet>;
  upToDate?: ReturnType<typeof makeSnippet>;
}) {
  const target = document.createElement('div');
  document.body.appendChild(target);
  const app = mount(UpdateDetails, {
    target,
    props: {
      status: { ...baseStatus, ...props.status },
      running: props.running ?? false,
      surface: props.surface,
      actions: props.actions,
      manualActions: props.manualActions,
      manualFooter: props.manualFooter,
      upToDate: props.upToDate,
    },
  });
  flushSync();
  return {
    target,
    cleanup() {
      unmount(app);
      target.remove();
    },
  };
}

async function flushAsync() {
  await Promise.resolve();
  await Promise.resolve();
  flushSync();
}

describe('UpdateDetails', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(copyText).mockResolvedValue(true);
  });

  afterEach(() => {
    vi.useRealTimers();
    vi.restoreAllMocks();
  });

  it('renders release notes and switches surface class between modal and banner', () => {
    const modal = mountDetails({ surface: 'modal' });
    try {
      const notes = modal.target.querySelector<HTMLElement>('.upd-notes');
      expect(notes?.textContent).toBe('- Fixed a bug\n- Improved speed');
      expect(notes?.classList.contains('upd-banner-surface')).toBe(false);
      expect(modal.target.querySelector('.upd-cmd-box')?.classList.contains('upd-banner-surface')).toBe(false);
    } finally {
      modal.cleanup();
    }

    const banner = mountDetails({ surface: 'banner' });
    try {
      const notes = banner.target.querySelector<HTMLElement>('.upd-notes');
      expect(notes?.classList.contains('upd-banner-surface')).toBe(true);
      expect(banner.target.querySelector('.upd-cmd-box')?.classList.contains('upd-banner-surface')).toBe(true);
    } finally {
      banner.cleanup();
    }
  });

  it('omits release notes when notes_md is null and renders progress status while running', () => {
    const mounted = mountDetails({
      status: {
        notes_md: null,
        updater_status: { state: 'running', stage: 'backing_up' },
      },
      running: true,
      surface: 'banner',
    });
    try {
      expect(mounted.target.querySelector('.upd-notes')).toBeNull();
      const progress = mounted.target.querySelector<HTMLElement>('.upd-progress[role="status"]');
      expect(progress).not.toBeNull();
      expect(progress?.textContent).toContain('Backing up database…');
      expect(progress?.classList.contains('upd-banner-surface')).toBe(true);
      expect(mounted.target.querySelector('.upd-cmd-box')).toBeNull();
      expect(mounted.target.querySelector('.upd-actions')).toBeNull();
    } finally {
      mounted.cleanup();
    }
  });

  it('renders upToDate and actions snippets for non-manual states', () => {
    const upToDateView = mountDetails({
      status: { available: false },
      upToDate: makeSnippet('<p class="test-uptodate">Already up to date</p>'),
    });
    try {
      expect(upToDateView.target.querySelector('.test-uptodate')?.textContent).toBe('Already up to date');
      expect(upToDateView.target.querySelector('.upd-cmd-box')).toBeNull();
    } finally {
      upToDateView.cleanup();
    }

    const configuredView = mountDetails({
      status: { updater_configured: true },
      actions: makeSnippet('<button type="button" class="test-apply">Update now</button>'),
    });
    try {
      const actionsWrap = configuredView.target.querySelector('.upd-actions');
      expect(actionsWrap?.querySelector('.test-apply')?.textContent).toBe('Update now');
      expect(configuredView.target.querySelector('.upd-cmd-box')).toBeNull();
    } finally {
      configuredView.cleanup();
    }
  });

  it('copies the manual command, resets the label after 2000ms, and resets the timer on repeated clicks', async () => {
    vi.useFakeTimers();
    const mounted = mountDetails({
      manualActions: makeSnippet('<button type="button" class="test-close">Close</button>'),
      manualFooter: makeSnippet('<p class="test-footer">Manual footer</p>'),
    });
    try {
      expect(mounted.target.querySelector('.upd-cmd-box code')?.textContent).toBe(baseStatus.manual_command);
      expect(mounted.target.querySelector('.upd-actions .test-close')).not.toBeNull();
      expect(mounted.target.querySelector('.test-footer')?.textContent).toBe('Manual footer');

      const copyBtn = mounted.target.querySelector<HTMLButtonElement>('.upd-cmd-box button')!;
      expect(copyBtn.textContent).toContain('Copy');

      copyBtn.click();
      await flushAsync();
      expect(copyText).toHaveBeenCalledTimes(1);
      expect(copyText).toHaveBeenCalledWith(baseStatus.manual_command);
      expect(copyBtn.textContent).toContain('Copied');

      // Advance partway, click again, and verify the previous timer was cleared.
      vi.advanceTimersByTime(1500);
      flushSync();
      expect(copyBtn.textContent).toContain('Copied');

      copyBtn.click();
      await flushAsync();
      expect(copyText).toHaveBeenCalledTimes(2);

      vi.advanceTimersByTime(1000);
      flushSync();
      expect(copyBtn.textContent).toContain('Copied');

      vi.advanceTimersByTime(1000);
      flushSync();
      expect(copyBtn.textContent).toContain('Copy');
    } finally {
      mounted.cleanup();
    }
  });

  it('flashes an error when clipboard copy fails', async () => {
    vi.mocked(copyText).mockResolvedValue(false);
    const flashSpy = vi.spyOn(board, 'flash').mockImplementation(() => {});
    const mounted = mountDetails({});
    try {
      const copyBtn = mounted.target.querySelector<HTMLButtonElement>('.upd-cmd-box button')!;
      copyBtn.click();
      await flushAsync();

      expect(flashSpy).toHaveBeenCalledWith('Could not copy command.');
      expect(copyBtn.textContent).toContain('Copy');
    } finally {
      mounted.cleanup();
    }
  });

  it('does nothing when manual_command is empty', async () => {
    const flashSpy = vi.spyOn(board, 'flash').mockImplementation(() => {});
    const mounted = mountDetails({ status: { manual_command: '' } });
    try {
      const copyBtn = mounted.target.querySelector<HTMLButtonElement>('.upd-cmd-box button')!;
      copyBtn.click();
      await flushAsync();

      expect(copyText).not.toHaveBeenCalled();
      expect(flashSpy).not.toHaveBeenCalled();
      expect(copyBtn.textContent).toContain('Copy');
    } finally {
      mounted.cleanup();
    }
  });

  it('clears any pending copy reset timer on component unmount', async () => {
    vi.useFakeTimers();
    const clearSpy = vi.spyOn(globalThis, 'clearTimeout');
    const mounted = mountDetails({});
    const copyBtn = mounted.target.querySelector<HTMLButtonElement>('.upd-cmd-box button')!;

    copyBtn.click();
    await flushAsync();
    expect(vi.getTimerCount()).toBe(1);

    mounted.cleanup();
    expect(clearSpy).toHaveBeenCalled();
    expect(vi.getTimerCount()).toBe(0);
  });
});
