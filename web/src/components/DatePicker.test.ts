// @vitest-environment happy-dom
import { flushSync, mount, unmount } from 'svelte';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { LIST, item } from '../lib/fixtures';

vi.mock('../lib/api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../lib/api')>();
  return {
    ...actual,
    api: vi.fn(async () => undefined),
    get: vi.fn(async () => []),
    post: vi.fn(async () => ({})),
    patch: vi.fn(async () => ({})),
    put: vi.fn(async () => ({})),
  };
});

import { board } from '../lib/store.svelte';
import DatePicker from './DatePicker.svelte';

beforeEach(() => {
  board.lists = { L1: LIST };
  // Mon 2026-11-23 10:00 CST (16:00 UTC).
  board.now = new Date('2026-11-23T16:00:00Z');
});

describe('DatePicker and TimePicker', () => {
  it('sets a time in one click with a quick preset and defaults undated cards to today', async () => {
    const onchange = vi.fn();
    const target = document.createElement('div');
    const app = mount(DatePicker, {
      target,
      props: { label: 'Due', value: null, dateOnly: true, onchange },
    });
    try {
      target.querySelector<HTMLButtonElement>('.datepick-value')!.click();
      flushSync();
      const nineAm = [...target.querySelectorAll<HTMLButtonElement>('.time-chip')].find(
        (b) => b.textContent?.trim() === '9 AM',
      );
      expect(nineAm).toBeDefined();
      nineAm!.click();
      flushSync();
      expect(onchange).toHaveBeenCalledWith('2026-11-23T15:00:00.000Z');
    } finally {
      await unmount(app);
    }
  });

  it('lets the user type natural times and pick from the filtered clickable list', async () => {
    const onchange = vi.fn();
    const target = document.createElement('div');
    const app = mount(DatePicker, {
      target,
      props: { label: 'Due', value: '2026-11-23T23:00:00Z', dateOnly: true, onchange },
    });
    try {
      target.querySelector<HTMLButtonElement>('.datepick-value')!.click();
      flushSync();
      const input = target.querySelector<HTMLInputElement>('[aria-label="Due time"]')!;
      input.focus();
      input.value = '2:30p';
      input.dispatchEvent(new Event('input', { bubbles: true }));
      flushSync();

      const opts = [...target.querySelectorAll<HTMLButtonElement>('[role="option"]')];
      expect(opts.map((o) => o.textContent?.trim())).toEqual(['2:30 PM']);
      opts[0].click();
      flushSync();
      expect(onchange).toHaveBeenCalledWith('2026-11-23T20:30:00.000Z');
    } finally {
      await unmount(app);
    }
  });

  it('clears the time back to a bare date-only value with Clear time', async () => {
    const onchange = vi.fn();
    const target = document.createElement('div');
    const app = mount(DatePicker, {
      target,
      props: { label: 'Due', value: '2026-11-23T15:30:00Z', dateOnly: false, onchange },
    });
    try {
      target.querySelector<HTMLButtonElement>('.datepick-value')!.click();
      flushSync();
      const clear = target.querySelector<HTMLButtonElement>('[aria-label="Clear time"]');
      expect(clear).not.toBeNull();
      clear!.click();
      flushSync();
      expect(onchange).toHaveBeenCalledWith('2026-11-23');
    } finally {
      await unmount(app);
    }
  });

  it('board.setDue updates due_at and due_date_only optimistically', async () => {
    const patchMock = vi.spyOn(board, 'update').mockResolvedValue(true);
    board.items = { I1: item({ id: 'I1', due_at: '2026-11-23T23:00:00Z', due_date_only: true }) };
    await board.setDue('I1', '2026-11-23T15:00:00.000Z');
    expect(board.items.I1.due_date_only).toBe(false);
    expect(board.items.I1.due_at).toBe('2026-11-23T15:00:00.000Z');
    expect(patchMock).toHaveBeenCalledWith('I1', { due_at: '2026-11-23T15:00:00.000Z' });

    await board.setDue('I1', '2026-11-23');
    expect(board.items.I1.due_date_only).toBe(true);
    expect(patchMock).toHaveBeenCalledWith('I1', { due_at: '2026-11-23' });
    patchMock.mockRestore();
  });

  it('closes TimePicker list on first Escape, DatePicker on second Escape, and restores focus without bubbling', async () => {
    const onchange = vi.fn();
    const behind = vi.fn();
    window.addEventListener('keydown', behind);
    const target = document.createElement('div');
    document.body.appendChild(target);
    const app = mount(DatePicker, {
      target,
      props: { label: 'Due', value: '2026-11-23T23:00:00Z', dateOnly: true, onchange },
    });
    try {
      const trigger = target.querySelector<HTMLButtonElement>('.datepick-value')!;
      trigger.focus();
      trigger.click();
      flushSync();
      await Promise.resolve();

      const input = target.querySelector<HTMLInputElement>('[aria-label="Due time"]')!;
      input.focus();
      flushSync();
      expect(target.querySelector('[role="listbox"]')).not.toBeNull();

      // First Escape closes only TimePicker's list.
      input.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true }));
      flushSync();
      expect(target.querySelector('[role="listbox"]')).toBeNull();
      expect(target.querySelector('.datepick-pop')).not.toBeNull();
      expect(behind).not.toHaveBeenCalled();

      // Second Escape closes DatePicker and restores focus to trigger.
      input.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true }));
      flushSync();
      expect(target.querySelector('.datepick-pop')).toBeNull();
      expect(document.activeElement).toBe(trigger);
      expect(behind).not.toHaveBeenCalled();
    } finally {
      window.removeEventListener('keydown', behind);
      await unmount(app);
      target.remove();
    }
  });

  it('preserves bubble-click outside dismissal', async () => {
    const onchange = vi.fn();
    const target = document.createElement('div');
    const outside = document.createElement('button');
    document.body.append(target, outside);
    const app = mount(DatePicker, {
      target,
      props: { label: 'Due', value: null, dateOnly: true, onchange },
    });
    try {
      target.querySelector<HTMLButtonElement>('.datepick-value')!.click();
      flushSync();
      expect(target.querySelector('.datepick-pop')).not.toBeNull();

      // mousedown outside does NOT close DatePicker (prevents shifting controls mid-click).
      outside.dispatchEvent(new MouseEvent('mousedown', { bubbles: true }));
      flushSync();
      expect(target.querySelector('.datepick-pop')).not.toBeNull();

      // bubble click outside closes DatePicker.
      outside.click();
      flushSync();
      expect(target.querySelector('.datepick-pop')).toBeNull();
    } finally {
      await unmount(app);
      target.remove();
      outside.remove();
    }
  });

  it('ignores half-typed years while typing into the date input and saves only a complete date', async () => {
    const onchange = vi.fn();
    const target = document.createElement('div');
    document.body.appendChild(target);
    const app = mount(DatePicker, {
      target,
      props: { label: 'Due', value: '2026-01-10T23:00:00Z', dateOnly: true, onchange },
    });
    try {
      target.querySelector<HTMLButtonElement>('.datepick-value')!.click();
      flushSync();
      const input = target.querySelector<HTMLInputElement>('input[type="date"]')!;
      for (const partial of ['0002-01-10', '0020-01-10', '0202-01-10']) {
        input.value = partial;
        input.dispatchEvent(new Event('change', { bubbles: true }));
        flushSync();
      }
      expect(onchange).not.toHaveBeenCalled();

      // Completing the four-digit year saves once.
      input.value = '2027-01-10';
      input.dispatchEvent(new Event('change', { bubbles: true }));
      flushSync();
      expect(onchange).toHaveBeenCalledTimes(1);
      expect(onchange).toHaveBeenCalledWith('2027-01-10');
    } finally {
      await unmount(app);
      target.remove();
    }
  });
});
