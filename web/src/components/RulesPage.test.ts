// @vitest-environment happy-dom
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { flushSync, mount, unmount } from 'svelte';
import RulesPage from './RulesPage.svelte';
import { board } from '../lib/store.svelte';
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
