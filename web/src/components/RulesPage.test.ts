// @vitest-environment happy-dom
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { flushSync, mount, unmount } from 'svelte';
import RulesPage from './RulesPage.svelte';
import { board } from '../lib/store.svelte';
import { setWorkspaceSchedule, setWorkspaceTimezone } from '../lib/timezone';
import type { Recurrence } from '../lib/types';

function makeRule(id: string, title: string, extra: Partial<Recurrence> = {}): Recurrence {
  return {
    id,
    list_id: 'L1',
    title_template: title,
    rrule: 'FREQ=WEEKLY;BYDAY=MO',
    description: 'every week on Monday',
    timezone: 'UTC',
    next_run_at: '2026-12-21T09:00:00Z',
    next_occurrences: [],
    paused_at: null,
    ended_at: null,
    priority: 'normal',
    tags: ['ops'],
    assignee_ids: [],
    ...extra,
  };
}

describe('RulesPage', () => {
  let target: HTMLDivElement;

  beforeEach(() => {
    target = document.createElement('div');
    document.body.appendChild(target);
    board.lists = {
      L1: {
        id: 'L1',
        section_id: 'S1',
        name: 'Todo',
        slug: 'todo',
        position: 0,
        default_status_id: 's1',
        created_at: '2026-11-01T00:00:00Z',
        archived_at: null,
        statuses: [{ id: 's1', name: 'To do', kind: 'open', color: null }],
      },
    };
    board.me = {
      account: { id: 'u1', handle: 'alex', display_name: 'Alex', kind: 'person', role: 'owner' },
      scopes: ['read', 'write', 'admin'],
      token_id: 't1',
      prefs: {},
      access: { all: true, level: 'edit', manage: true, general: true, sections: {}, lists: { L1: 'edit' } },
    };
  });

  afterEach(() => {
    target.remove();
    vi.restoreAllMocks();
  });

  it('lists active/paused rules and triggers pause, resume and end actions', () => {
    vi.spyOn(board, 'loadRules').mockResolvedValue();
    const actionSpy = vi.spyOn(board, 'ruleAction').mockResolvedValue();
    board.recurrences = {
      R1: makeRule('R1', 'Weekly review'),
      R2: makeRule('R2', 'Paused backup', { paused_at: '2026-12-01T00:00:00Z' }),
    };

    const app = mount(RulesPage, { target });
    try {
      // Active tab by default shows R1 only.
      expect(target.querySelector('[data-rule="R1"]')).toBeTruthy();
      expect(target.querySelector('[data-rule="R2"]')).toBeNull();

      // Click Pause on R1.
      const pauseBtn = [...target.querySelectorAll<HTMLButtonElement>('[data-rule="R1"] button')].find(
        (b) => b.textContent?.trim() === 'Pause',
      );
      pauseBtn?.click();
      expect(actionSpy).toHaveBeenCalledWith('R1', 'pause');

      // Switch to Paused tab and click Resume on R2.
      const pausedTab = [...target.querySelectorAll<HTMLButtonElement>('[role="tab"]')].find((b) =>
        b.textContent?.includes('Paused'),
      );
      pausedTab?.click();
      flushSync();
      expect(target.querySelector('[data-rule="R2"]')).toBeTruthy();
      const resumeBtn = [...target.querySelectorAll<HTMLButtonElement>('[data-rule="R2"] button')].find(
        (b) => b.textContent?.trim() === 'Resume',
      );
      resumeBtn?.click();
      expect(actionSpy).toHaveBeenCalledWith('R2', 'resume');
    } finally {
      unmount(app);
    }
  });

  it('names the next run by the rule’s own timing: midnight can be a chosen time', () => {
    vi.spyOn(board, 'loadRules').mockResolvedValue();
    board.now = new Date('2026-10-26T12:00:00Z');
    setWorkspaceTimezone('Pacific/Honolulu');
    setWorkspaceSchedule({ workspace_timezone: 'America/Chicago', default_due_time: '17:00' });
    // Midnight starting Oct 28 in Chicago is still Oct 27 in Honolulu.
    const chicago = { timezone: 'America/Chicago', next_run_at: '2026-10-28T05:00:00Z' };
    board.recurrences = {
      DAY: makeRule('DAY', 'Water plants', { ...chicago, date_only: true }),
      MIDNIGHT: makeRule('MIDNIGHT', 'Rotate logs', { ...chicago, rrule: 'FREQ=DAILY;BYHOUR=0', date_only: false }),
    };
    const app = mount(RulesPage, { target });
    try {
      flushSync();
      expect(target.querySelector('[data-rule="DAY"]')!.textContent).toContain('Next: Oct 28');
      expect(target.querySelector('[data-rule="MIDNIGHT"]')!.textContent).toContain('Next: Oct 27');
    } finally {
      unmount(app);
      setWorkspaceTimezone('UTC');
      setWorkspaceSchedule();
    }
  });

  it('a rule ended elsewhere closes its open editor on the All tab, and nothing is saved', () => {
    vi.spyOn(board, 'loadRules').mockResolvedValue();
    const update = vi.spyOn(board, 'updateRule').mockResolvedValue(true);
    board.recurrences = { R1: makeRule('R1', 'Weekly review') };
    const app = mount(RulesPage, { target });
    const press = (within: string, text: string) => {
      [...target.querySelectorAll<HTMLButtonElement>(`${within} button`)].find((b) => b.textContent!.trim().startsWith(text))!.click();
      flushSync();
    };
    try {
      flushSync();
      press('[role="tablist"]', 'All');
      press('[data-rule="R1"]', 'Edit');
      const form = target.querySelector('form')!;
      board.recurrences.R1 = { ...board.recurrences.R1, ended_at: '2026-12-01T00:00:00Z' };
      form.requestSubmit(); // pressed before the screen caught up
      flushSync();
      expect(update).not.toHaveBeenCalled();
      const card = target.querySelector('[data-rule="R1"]')!;
      expect(card.querySelector('form')).toBeNull();
      expect(card.textContent).toContain('Ended');
      expect(card.querySelectorAll('button')).toHaveLength(0);
    } finally {
      unmount(app);
    }
  });

  it('keeps an ended rule under Ended, with nothing left to do to it', () => {
    vi.spyOn(board, 'loadRules').mockResolvedValue();
    board.recurrences = {
      R1: makeRule('R1', 'Weekly review'),
      R3: makeRule('R3', 'Old newsletter', { ended_at: '2026-12-01T00:00:00Z', next_occurrences: [] }),
    };
    const app = mount(RulesPage, { target });
    try {
      expect(target.querySelector('[data-rule="R3"]')).toBeNull();
      const tab = [...target.querySelectorAll<HTMLButtonElement>('[role="tab"]')].find((b) => b.textContent?.includes('Ended'))!;
      expect(tab.querySelector('.count')?.textContent).toBe('1');
      tab.click();
      flushSync();
      const card = target.querySelector('[data-rule="R3"]')!;
      expect(card.textContent).toContain('Ended');
      expect(card.textContent).not.toContain('Next:');
      expect(card.querySelectorAll('.rule-actions button')).toHaveLength(0);
      expect(target.querySelector('[data-rule="R1"]')).toBeNull();
    } finally {
      unmount(app);
    }
  });
});
