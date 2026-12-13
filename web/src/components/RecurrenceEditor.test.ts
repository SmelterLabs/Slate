// @vitest-environment happy-dom
import { flushSync, mount, unmount } from 'svelte';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { item } from '../lib/fixtures';
import type { ItemDetail, Recurrence } from '../lib/types';
import RecurrenceEditor from './RecurrenceEditor.svelte';

const detail: ItemDetail = {
  ...item({ id: 'I1', title: 'Weekly review', recurrence_id: 'R1' }),
  subtasks: [],
  comments: [],
  events: [],
};

const rule: Recurrence = {
  id: 'R1',
  list_id: detail.list_id,
  title_template: 'Weekly review',
  rrule: 'FREQ=WEEKLY;BYDAY=MO',
  timezone: 'UTC',
  paused_at: null,
  ended_at: null,
  next_occurrences: [{ local: '2026-11-02T09:00:00', utc: '2026-11-02T09:00:00Z', due_at: '2026-11-02T09:00:00Z' }],
  description: 'Every week on Mon',
};

describe('RecurrenceEditor', () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('traps Tab in the end-rule alertdialog, dismisses on Escape without leaking, and returns focus to End', () => {
    vi.spyOn(HTMLElement.prototype, 'getClientRects').mockReturnValue([{}] as unknown as DOMRectList);
    const windowEsc = vi.fn();
    const onWindowKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') windowEsc(e);
    };
    window.addEventListener('keydown', onWindowKey);

    const target = document.createElement('div');
    document.body.appendChild(target);
    const app = mount(RecurrenceEditor, { target, props: { item: detail, rule } });
    flushSync();

    try {
      const endBtn = [...target.querySelectorAll<HTMLButtonElement>('button')].find((b) => b.textContent === 'End')!;
      endBtn.focus();
      endBtn.click();
      flushSync();

      const dialog = target.querySelector<HTMLElement>('[role="alertdialog"][aria-label="Confirm end"]')!;
      expect(dialog).not.toBeNull();
      expect(document.activeElement).toBe(dialog);

      const buttons = [...dialog.querySelectorAll<HTMLButtonElement>('button')];
      expect(buttons.map((b) => b.textContent)).toEqual(['End rule', 'Cancel']);
      buttons[1].focus();

      const tab = new KeyboardEvent('keydown', { key: 'Tab', bubbles: true, cancelable: true });
      buttons[1].dispatchEvent(tab);
      expect(tab.defaultPrevented).toBe(true);
      expect(document.activeElement).toBe(buttons[0]);

      const esc = new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true });
      buttons[0].dispatchEvent(esc);
      flushSync();

      expect(target.querySelector('[role="alertdialog"][aria-label="Confirm end"]')).toBeNull();
      expect(document.activeElement).toBe(endBtn);
      expect(windowEsc).not.toHaveBeenCalled();
    } finally {
      window.removeEventListener('keydown', onWindowKey);
      unmount(app);
      target.remove();
    }
  });
});
