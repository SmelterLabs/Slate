// @vitest-environment happy-dom
import { describe, expect, it } from 'vitest';
import { build } from './build.svelte';
import { stageLabel } from './updates.svelte';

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
