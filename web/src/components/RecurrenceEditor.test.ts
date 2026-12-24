// @vitest-environment happy-dom
import { flushSync, mount, unmount } from 'svelte';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { item } from '../lib/fixtures';
import { board } from '../lib/store.svelte';
import { setWorkspaceSchedule, setWorkspaceTimezone } from '../lib/timezone';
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
    vi.useRealTimers();
    board.recurrences = {};
    setWorkspaceTimezone('UTC');
    setWorkspaceSchedule();
  });

  /** The editor on the rule the board holds, so a live change to it reaches the editor. */
  function open(held: Recurrence) {
    board.recurrences = { R1: held };
    const target = document.createElement('div');
    document.body.appendChild(target);
    const app = mount(RecurrenceEditor, { target, props: { item: detail, get rule() { return board.recurrences.R1; } } });
    flushSync();
    const button = (text: string) => [...target.querySelectorAll('button')].find((b) => b.textContent!.trim() === text);
    const click = (text: string) => {
      button(text)!.click();
      flushSync();
    };
    return { target, button, click, close: () => (unmount(app), target.remove()) };
  }
  const endElsewhere = () => {
    board.recurrences.R1 = { ...board.recurrences.R1, ended_at: '2026-11-01T00:00:00Z', next_occurrences: [] };
    flushSync();
  };

  it('names the next date by the rule’s own timing, not by its clock time', () => {
    board.now = new Date('2026-10-26T12:00:00Z');
    setWorkspaceTimezone('Asia/Tokyo');
    setWorkspaceSchedule({ workspace_timezone: 'America/Chicago', default_due_time: '17:00' });
    // 22:00 UTC is 17:00 on Oct 27 in Chicago, the default due time, and 07:00 on Oct 28 in Tokyo.
    const at = { local: '', utc: '2026-10-27T22:00:00Z', due_at: '2026-10-27T22:00:00Z' };
    for (const [date_only, day] of [[false, 'Oct 28'], [true, 'Oct 27']] as const) {
      const { target, close } = open({ ...rule, date_only, next_occurrences: [at] });
      expect(target.querySelector('[data-rule-line]')!.textContent).toContain(`next ${day}`);
      close();
    }
  });

  it('a rule ended elsewhere closes the open editor, and nothing is saved', async () => {
    vi.useFakeTimers();
    vi.spyOn(board, 'previewRule').mockResolvedValue({
      rrule: rule.rrule, description: 'every week', timezone: 'UTC', dtstart: '2026-11-02T00:00:00Z', default_lead_days: 7, occurrences: [],
    });
    const update = vi.spyOn(board, 'updateRule').mockResolvedValue(true);
    const { target, button, click, close } = open(rule);
    try {
      click('Edit');
      await vi.advanceTimersByTimeAsync(300);
      flushSync();
      const save = button('Save rule')!;
      expect(save.disabled).toBe(false);
      board.recurrences.R1 = { ...rule, title_template: 'Changed', ended_at: '2026-11-01T00:00:00Z' };
      save.click(); // pressed before the screen caught up
      flushSync();
      expect(update).not.toHaveBeenCalled();
      expect(target.querySelector('.rule-editor')).toBeNull();
      expect(target.querySelector('[data-rule-line]')!.textContent).toContain('ended');
      expect(target.querySelectorAll('button')).toHaveLength(0);
    } finally {
      close();
    }
  });

  it('a rule ended elsewhere takes away the question whether to end it', () => {
    const { target, click, close } = open(rule);
    try {
      click('End');
      expect(target.querySelector('[role="alertdialog"]')).not.toBeNull();
      endElsewhere();
      expect(target.querySelector('[role="alertdialog"]')).toBeNull();
      expect(target.querySelectorAll('button')).toHaveLength(0);
    } finally {
      close();
    }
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
