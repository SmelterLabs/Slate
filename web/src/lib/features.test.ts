// @vitest-environment happy-dom
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { LIST, item } from './fixtures';

vi.mock('./api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('./api')>();
  return {
    ...actual,
    patch: vi.fn(async (_path: string, body: Record<string, unknown>) => body),
  };
});

import { board } from './store.svelte';

beforeEach(() => {
  board.me = {
    account: { id: 'me', handle: 'alex', display_name: 'Alex', kind: 'person', role: 'owner' },
    token_id: 'T1',
    scopes: ['admin'],
    prefs: {},
  };
  board.favorites = [];
  board.lists = { L1: { ...LIST, id: 'L1', reference: false } };
  board.items = {};
  board.sections = [];
});

describe('progressive disclosure feature flags', () => {
  it('defaults to a calm workspace when no power features are in use', () => {
    expect(board.featureEnabled('decide')).toBe(false);
    expect(board.featureEnabled('later')).toBe(false);
    expect(board.featureEnabled('reference_lists')).toBe(false);
    expect(board.featureEnabled('also_show')).toBe(false);
    expect(board.featureEnabled('favorites')).toBe(false);
    expect(board.featureEnabled('kiosk')).toBe(false);
  });

  it('automatically preserves power features on existing workspaces that already use them', () => {
    board.favorites = [
      {
        id: 'F1',
        kind: 'list',
        target_id: 'L1',
        position: 0,
        created_at: '2026-10-20T00:00:00Z',
        name: 'Inbox',
        scope_kind: 'list',
        scope_id: 'L1',
        available: true,
      },
    ];
    board.me!.prefs = {
      also_show: { L1: { sections: ['S2'] } },
      lead_days: 14,
      sweep_weekday: 4,
    };
    board.lists = { L1: { ...LIST, id: 'L1', reference: true } };

    expect(board.featureEnabled('favorites')).toBe(true);
    expect(board.featureEnabled('also_show')).toBe(true);
    expect(board.featureEnabled('reference_lists')).toBe(true);
    expect(board.featureEnabled('later')).toBe(true);
    expect(board.featureEnabled('decide')).toBe(true);
  });

  it('auto-enables Later when any item is marked later, unless explicitly disabled', () => {
    board.items = { I1: item({ id: 'I1', later: true }) };
    expect(board.featureEnabled('later')).toBe(true);

    board.me!.prefs = { features: { later: false } };
    expect(board.featureEnabled('later')).toBe(false);
  });

  it('lets users toggle individual features and bulk-toggle all features', () => {
    board.setFeature('favorites', true);
    expect(board.featureEnabled('favorites')).toBe(true);

    board.setAllFeatures(true);
    expect(board.featureEnabled('decide')).toBe(true);
    expect(board.featureEnabled('kiosk')).toBe(true);

    board.setAllFeatures(false);
    expect(board.featureEnabled('decide')).toBe(false);
    expect(board.featureEnabled('favorites')).toBe(false);
  });
});
