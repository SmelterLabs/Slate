// @vitest-environment happy-dom
import { describe, expect, it } from 'vitest';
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
