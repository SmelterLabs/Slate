// @vitest-environment happy-dom
import { describe, expect, it, vi } from 'vitest';
import { build } from './build.svelte';
import { board } from './store.svelte';
import { formatCommitsBehind, stageLabel, updates } from './updates.svelte';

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

describe('formatCommitsBehind', () => {
  it('pluralizes positive counts and returns null otherwise', () => {
    expect(formatCommitsBehind(1)).toBe('1 commit behind main');
    expect(formatCommitsBehind(4)).toBe('4 commits behind main');
    expect(formatCommitsBehind(0)).toBeNull();
    expect(formatCommitsBehind(-2)).toBeNull();
    expect(formatCommitsBehind(Number.NaN)).toBeNull();
    expect(formatCommitsBehind(null)).toBeNull();
    expect(formatCommitsBehind(undefined)).toBeNull();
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
    try {
      await updates.apply();
      expect(updates.applying).toBe(false);
      expect(fetchSpy).not.toHaveBeenCalled();
    } finally {
      updates.checking = false;
      board.me = null;
      fetchSpy.mockRestore();
    }
  });
});
