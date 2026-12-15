// @vitest-environment happy-dom
import { afterEach, describe, expect, it, vi } from 'vitest';
import { AccountPickerPopover, filterPickableAccounts } from './accountpicker.svelte';
import type { Account } from './types';

const acct = (handle: string, display_name: string, kind: 'person' | 'agent' = 'person'): Account => ({
  id: `A_${handle}`,
  handle,
  display_name,
  kind,
});

const POOL: Account[] = [
  acct('other-agent', 'Other Agent', 'agent'),
  acct('member', 'Member Person', 'person'),
  acct('my-agent', 'My Agent', 'agent'),
  acct('alex', 'Alex', 'person'),
];

const flushMicrotasks = () => new Promise<void>((resolve) => queueMicrotask(resolve));

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('filterPickableAccounts', () => {
  it('sorts people before agents alphabetically without mutating the input pool', () => {
    const before = POOL.map((a) => a.handle);
    expect(filterPickableAccounts(POOL, '').map((a) => a.handle)).toEqual([
      'alex',
      'member',
      'my-agent',
      'other-agent',
    ]);
    expect(POOL.map((a) => a.handle)).toEqual(before);
  });

  it('trims and lowercases the query and matches display_name or handle', () => {
    expect(filterPickableAccounts(POOL, '  ALEX  ').map((a) => a.handle)).toEqual(['alex']);
    expect(filterPickableAccounts(POOL, 'my-ag').map((a) => a.handle)).toEqual(['my-agent']);
    expect(filterPickableAccounts(POOL, 'agent').map((a) => a.handle)).toEqual(['my-agent', 'other-agent']);
    expect(filterPickableAccounts(POOL, 'nobody')).toEqual([]);
  });
});

describe('AccountPickerPopover', () => {
  it('derives candidates reactively from pool and query', () => {
    let pool = POOL;
    const picker = new AccountPickerPopover(() => pool);

    expect(picker.candidates.map((a) => a.handle)).toEqual(['alex', 'member', 'my-agent', 'other-agent']);
    picker.q = 'agent';
    expect(picker.candidates.map((a) => a.handle)).toEqual(['my-agent', 'other-agent']);

    pool = POOL.filter((a) => a.handle !== 'my-agent');
    picker.q = 'agent ';
    expect(picker.candidates.map((a) => a.handle)).toEqual(['other-agent']);
  });

  it('focuses the search input in a microtask on fine pointers only', async () => {
    const search = document.createElement('input');
    const focus = vi.spyOn(search, 'focus');

    vi.stubGlobal('matchMedia', vi.fn((query: string) => ({ matches: query === '(pointer: fine)' })));
    const finePicker = new AccountPickerPopover(() => POOL);
    finePicker.search = search;
    finePicker.show();
    expect(finePicker.open).toBe(true);
    expect(focus).not.toHaveBeenCalled();
    await flushMicrotasks();
    expect(focus).toHaveBeenCalledOnce();

    focus.mockClear();
    vi.stubGlobal('matchMedia', vi.fn(() => ({ matches: false })));
    const coarsePicker = new AccountPickerPopover(() => POOL);
    coarsePicker.search = search;
    coarsePicker.show();
    expect(coarsePicker.open).toBe(true);
    await flushMicrotasks();
    expect(focus).not.toHaveBeenCalled();
  });

  it('resets the query on hide and toggles open state', () => {
    vi.stubGlobal('matchMedia', vi.fn(() => ({ matches: false })));
    const picker = new AccountPickerPopover(() => POOL);

    picker.toggle();
    expect(picker.open).toBe(true);
    picker.q = 'alex';

    picker.toggle();
    expect(picker.open).toBe(false);
    expect(picker.q).toBe('');
  });

  it('closes on outside pointerdown only when open and target is outside root', () => {
    vi.stubGlobal('matchMedia', vi.fn(() => ({ matches: false })));
    const root = document.createElement('div');
    const inside = document.createElement('button');
    root.appendChild(inside);
    const outsideEl = document.createElement('div');

    const picker = new AccountPickerPopover(() => POOL);
    picker.root = root;
    const onpointerdown = picker.outside;

    picker.show();
    picker.q = 'alex';

    onpointerdown({ target: inside } as unknown as PointerEvent);
    expect(picker.open).toBe(true);
    expect(picker.q).toBe('alex');

    onpointerdown({ target: outsideEl } as unknown as PointerEvent);
    expect(picker.open).toBe(false);
    expect(picker.q).toBe('');
  });

  it('handles Escape only when open, stopping propagation and refocusing trigger', () => {
    vi.stubGlobal('matchMedia', vi.fn(() => ({ matches: false })));
    const trigger = document.createElement('button');
    const focus = vi.spyOn(trigger, 'focus');

    const picker = new AccountPickerPopover(() => POOL);
    picker.trigger = trigger;
    const onkeydown = picker.onkey;

    const closedEsc = { key: 'Escape', stopPropagation: vi.fn() } as unknown as KeyboardEvent;
    onkeydown(closedEsc);
    expect(closedEsc.stopPropagation).not.toHaveBeenCalled();
    expect(focus).not.toHaveBeenCalled();

    picker.show();
    picker.q = 'alex';

    const otherKey = { key: 'Enter', stopPropagation: vi.fn() } as unknown as KeyboardEvent;
    onkeydown(otherKey);
    expect(picker.open).toBe(true);
    expect(otherKey.stopPropagation).not.toHaveBeenCalled();
    expect(focus).not.toHaveBeenCalled();

    const openEsc = { key: 'Escape', stopPropagation: vi.fn() } as unknown as KeyboardEvent;
    onkeydown(openEsc);
    expect(openEsc.stopPropagation).toHaveBeenCalledOnce();
    expect(picker.open).toBe(false);
    expect(picker.q).toBe('');
    expect(focus).toHaveBeenCalledOnce();
  });
});
