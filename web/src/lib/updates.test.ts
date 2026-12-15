// @vitest-environment happy-dom
import { afterEach, describe, expect, it, vi } from 'vitest';
import { build } from './build.svelte';
import { board } from './store.svelte';
import type { SlateEvent } from './types';
import { REFRESH_MIN_MS, stageLabel, updates, type UpdateStatus } from './updates.svelte';

const sampleStatus: UpdateStatus = {
  enabled: true,
  channel: 'main',
  current_version: '0.2.0',
  current_rev: '155',
  current_commit: '11112222',
  commits_ahead: 1,
  commits_behind: 2,
  display_version: 'v0.2.0+1 · 11112222',
  active_runs: 0,
  available: true,
  latest_version: 'aaaa3333',
  latest_title: 'New feature',
  notes_md: '- New feature',
  release_url: 'https://example.com/compare',
  published_at: '2026-12-15T00:00:00Z',
  checked_at: '2026-12-15T00:00:00Z',
  error: null,
  updater_configured: true,
  updater_status: null,
  target_ref: 'main',
  manual_command: 'SLATE_IMAGE_TAG=main docker compose pull && SLATE_IMAGE_TAG=main docker compose up -d',
};

afterEach(() => {
  updates.reset();
  board.me = null;
  vi.restoreAllMocks();
});

describe('updates stage labels', () => {
  it('maps updater stages to plain words', () => {
    expect(stageLabel('backing_up')).toBe('Backing up database…');
    expect(stageLabel('fetching')).toBe('Fetching new version…');
    expect(stageLabel('restarting')).toBe('Rebuilding and restarting Slate…');
    expect(stageLabel('verifying')).toBe('Waiting for Slate to come back…');
    expect(stageLabel('done')).toBe('Update complete — reloading…');
    expect(stageLabel(undefined)).toBe('Updating…');
  });
});

describe('build version display', () => {
  it('shows vX.Y.Z on a tagged release and vX.Y.Z+N · sha when ahead on main', () => {
    build.take({ version: '0.2.0', rev: '155', commit: '21fa792', commits_ahead: 0 });
    expect(build.label).toBe('v0.2.0');
    expect(build.fullLabel).toBe('v0.2.0');

    build.take({ version: '0.2.0', rev: '158', commit: '47fa165', commits_ahead: 3 });
    expect(build.label).toBe('v0.2.0+3');
    expect(build.fullLabel).toBe('v0.2.0+3 · 47fa165');
  });
});

describe('updates.apply guard', () => {
  it('refuses to start an update while a refresh check is still in flight', async () => {
    const fetchSpy = vi.spyOn(globalThis, 'fetch');
    board.me = {
      account: { id: 'P1', handle: 'alex', display_name: 'Alex', kind: 'person', role: 'owner' },
      token_id: 'T1',
      scopes: ['admin'],
      prefs: {},
    };
    updates.checking = true;
    await updates.apply();
    expect(updates.applying).toBe(false);
    expect(fetchSpy).not.toHaveBeenCalled();
  });
});

describe('updates live SSE and stale refresh', () => {
  it('applies updates.available SSE events for admins and preserves active updater status', () => {
    board.me = {
      account: { id: 'P1', handle: 'alex', display_name: 'Alex', kind: 'person', role: 'owner' },
      token_id: 'T1',
      scopes: ['admin'],
      prefs: {},
    };
    const ev: SlateEvent = {
      id: '',
      type: 'updates.available',
      item_id: null,
      subject_id: null,
      actor_id: '',
      source: 'system',
      field: null,
      before: null,
      after: sampleStatus,
      session_ref: null,
      at: '2026-12-15T12:00:00Z',
    };

    updates.takeEvent(ev);
    expect(updates.status?.available).toBe(true);
    expect(updates.status?.commits_behind).toBe(2);

    // While an update is running, an SSE payload without updater_status keeps the running job state.
    updates.applying = true;
    updates.status = {
      ...sampleStatus,
      updater_status: { state: 'running', stage: 'backing_up' },
    };
    updates.takeEvent({
      ...ev,
      after: { ...sampleStatus, commits_behind: 3, updater_status: null },
    });
    expect(updates.status?.commits_behind).toBe(3);
    expect(updates.status?.updater_status?.state).toBe('running');
  });

  it('ignores updates.available SSE events for non-managers', () => {
    board.me = {
      account: { id: 'P2', handle: 'sam', display_name: 'Sam', kind: 'person', role: 'member' },
      token_id: 'T2',
      scopes: ['read', 'write'],
      prefs: {},
      access: { all: false, level: 'edit', manage: false, general: true, sections: {}, lists: {} },
    };
    updates.takeEvent({
      id: '',
      type: 'updates.available',
      item_id: null,
      subject_id: null,
      actor_id: '',
      source: 'system',
      field: null,
      before: null,
      after: sampleStatus,
      session_ref: null,
      at: '2026-12-15T12:00:00Z',
    });
    expect(updates.status).toBeNull();
  });

  it('throttles refreshIfStale within REFRESH_MIN_MS and reloads once stale', async () => {
    board.me = {
      account: { id: 'P1', handle: 'alex', display_name: 'Alex', kind: 'person', role: 'owner' },
      token_id: 'T1',
      scopes: ['admin'],
      prefs: {},
    };
    const loadSpy = vi.spyOn(updates, 'load').mockResolvedValue();
    updates.takeEvent({
      id: '',
      type: 'updates.available',
      item_id: null,
      subject_id: null,
      actor_id: '',
      source: 'system',
      field: null,
      before: null,
      after: { ...sampleStatus, available: false },
      session_ref: null,
      at: '2026-12-15T12:00:00Z',
    });

    const now = Date.now();
    await updates.refreshIfStale(now + 1000);
    expect(loadSpy).not.toHaveBeenCalled();

    await updates.refreshIfStale(now + REFRESH_MIN_MS + 1000);
    expect(loadSpy).toHaveBeenCalledWith(true);
  });
});
