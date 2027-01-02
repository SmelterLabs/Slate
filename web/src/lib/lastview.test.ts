import { describe, expect, it } from 'vitest';
import { MAX_VIEW_DRAFTS, applyDiff, draftDiff, withEntry } from './lastview';
import { defaultConfig, sameConfig, setColumnWidth, type Scope, type ViewConfig } from './views';

const scope: Scope = { kind: 'list', id: 'l1' };

describe('remembered views', () => {
  it('stores only what differs from the saved view and lays it back over it', () => {
    const base = defaultConfig(scope);
    const draft = { ...base, layout: 'table' as const, sort: [{ field: 'due' as const, dir: 'desc' as const }] };
    const diff = draftDiff(draft, base);
    expect(Object.keys(diff).sort()).toEqual(['layout', 'sort']);
    expect(applyDiff(base, diff)).toEqual(draft);
    expect(draftDiff(base, base)).toEqual({});
  });

  it('a newer change to the saved view still shows under the unsaved one', () => {
    const base = defaultConfig(scope);
    const diff = draftDiff({ ...base, layout: 'table' }, base);
    const savedLater = { ...base, density: 'compact' as const };
    expect(applyDiff(savedLater, diff)).toMatchObject({ layout: 'table', density: 'compact' });
  });

  it('an unsaved switch to a removed layout shows the list, and drops its old settings', () => {
    const base = defaultConfig(scope);
    const stored = { layout: 'calendar', calendar_span: 'week' } as unknown as Partial<ViewConfig>;
    const shown = applyDiff(base, stored);
    expect(shown.layout).toBe('list');
    expect('calendar_span' in shown).toBe(false);
  });

  it('keeps the newest entries, moves a touched one to the end, and drops an empty map', () => {
    let map: Record<string, number> | null = null;
    for (let i = 0; i < MAX_VIEW_DRAFTS + 5; i++) map = withEntry(map, `v${i}`, i, MAX_VIEW_DRAFTS);
    expect(Object.keys(map!)).toHaveLength(MAX_VIEW_DRAFTS);
    expect(map!.v0).toBeUndefined();
    map = withEntry(map, 'v5', 99, MAX_VIEW_DRAFTS);
    expect(Object.keys(map!).at(-1)).toBe('v5');
    expect(withEntry({ a: 1 }, 'a', null, 10)).toBeNull();
  });

  it('diffs and applies adding, updating, and clearing individual column_widths across JSON round-trips', () => {
    const roundTrip = <T>(v: T): T => JSON.parse(JSON.stringify(v));

    // 1. Adding widths to a base with no custom widths, then resetting back to none.
    const plainBase = defaultConfig(scope);
    const added = { ...plainBase, column_widths: setColumnWidth(undefined, 'due', 210) };
    const addDiff = roundTrip(draftDiff(added, plainBase));
    expect(addDiff).toEqual({ column_widths: { due: 210 } });
    expect(applyDiff(plainBase, addDiff).column_widths).toEqual({ due: 210 });

    const resetAll = { ...added, column_widths: setColumnWidth(added.column_widths, 'due', null) };
    expect(draftDiff(resetAll, plainBase)).toEqual({});
    expect(sameConfig(resetAll, plainBase)).toBe(true);

    // 2. Updating, partially resetting, and clearing all custom widths on a saved view that has them.
    const savedBase: ViewConfig = { ...plainBase, column_widths: { due: 200, status: 140 } };
    const sameOrderDiff = draftDiff({ ...savedBase, column_widths: { status: 140, due: 200 } }, savedBase);
    expect(sameOrderDiff).toEqual({});

    const updated = {
      ...savedBase,
      column_widths: setColumnWidth(savedBase.column_widths, 'title', 320),
    };
    const updateDiff = roundTrip(draftDiff(updated, savedBase));
    expect(updateDiff).toEqual({ column_widths: { due: 200, status: 140, title: 320 } });
    expect(applyDiff(savedBase, updateDiff).column_widths).toEqual({ due: 200, status: 140, title: 320 });

    const partialReset = {
      ...savedBase,
      column_widths: setColumnWidth(savedBase.column_widths, 'due', null),
    };
    const partialDiff = roundTrip(draftDiff(partialReset, savedBase));
    expect(partialDiff).toEqual({ column_widths: { status: 140 } });
    expect(applyDiff(savedBase, partialDiff).column_widths).toEqual({ status: 140 });

    const cleared = { ...savedBase };
    delete cleared.column_widths;
    const clearDiff = roundTrip(draftDiff(cleared, savedBase));
    expect(clearDiff).toEqual({ column_widths: {} });
    const appliedClear = applyDiff(savedBase, clearDiff);
    expect('column_widths' in appliedClear).toBe(false);
    expect(sameConfig(appliedClear, cleared)).toBe(true);
    expect(sameConfig(appliedClear, savedBase)).toBe(false);
  });
});
