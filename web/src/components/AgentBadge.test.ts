// @vitest-environment happy-dom
import { mount, unmount } from 'svelte';
import { describe, expect, it, vi } from 'vitest';
import { item } from '../lib/fixtures';

vi.mock('../lib/store.svelte', () => ({
  board: {
    accounts: { sc: { id: 'sc', handle: 'my-agent', display_name: 'My Agent', kind: 'agent', role: 'member' } },
    me: {
      account: { id: 'me', handle: 'alex', display_name: 'Alex', kind: 'person', role: 'owner' },
      scopes: ['write'],
      link_schemes: undefined,
    },
    now: new Date('2026-10-29T12:00:00Z'),
    canRun: () => true,
    runRequested: {},
    pickup: () => null,
    runMode: () => 'run',
    runLabel: () => 'Run now',
    runAction: vi.fn(),
    toggleComplete: vi.fn(),
    setRetriesPaused: vi.fn(async () => true),
  },
}));
vi.mock('../lib/agents.svelte', () => ({
  agents: { entry: () => undefined },
  STATE_LABEL: { working: 'Working', blocked: 'Agent blocked', review: 'Ready for review', failed: 'Could not run' },
}));
vi.mock('../lib/task.svelte', () => ({ task: { clearAgentFlag: vi.fn() } }));

import { board } from '../lib/store.svelte';
import { task } from '../lib/task.svelte';
import AgentBadge from './AgentBadge.svelte';

describe('AgentBadge finished', () => {
  it('reads Finished and its one button approves and closes the card', async () => {
    const target = document.createElement('div');
    const flag = { state: 'review' as const, by: 'sc', at: '2026-10-29T10:00:00Z', finished: true };
    const app = mount(AgentBadge, { target, props: { flag, item: item({ id: 'I1', agent: flag }), full: true } });
    const badge = target.querySelector('[data-agent-state="review"]');
    expect(badge?.getAttribute('data-agent-label')).toBe('Finished');
    expect(target.querySelector('[data-keep-open]')).toBeNull();
    target.querySelector<HTMLButtonElement>('[data-approve]')!.click();
    expect(board.toggleComplete).toHaveBeenCalledWith('I1');
    await unmount(app);
  });
});

describe('AgentBadge once a reply is with the agent', () => {
  const at = '2026-10-29T10:00:00Z';
  it.each([
    ['blocked', 'Answered', '3 questions: Which headline?'],
    ['review', 'Reply sent', 'Check the draft'],
  ] as const)('a %s badge turns calm, says %s and drops what it asked', async (state, label, note) => {
    const target = document.createElement('div');
    const flag = { state, by: 'sc', at, note };
    const app = mount(AgentBadge, { target, props: { flag, item: item({ agent: flag, open_asks: ['sc'] }), full: true } });
    const badge = target.querySelector('.agent-badge')!;
    expect(badge.getAttribute('data-agent-label')).toBe(label);
    expect(badge.classList.contains('with-agent')).toBe(true);
    expect(badge.textContent).not.toContain(note);
    expect(badge.querySelector('.note')?.textContent).toBe('My Agent has not picked up the reply yet.');
    expect(badge.querySelector('[data-replied-run]')).not.toBeNull();
    expect(badge.querySelector('[data-clear-blocked], [data-approve], [data-keep-open]')).toBeNull();
    await unmount(app);
  });
});

describe('AgentBadge failed', () => {
  it('reads Could not run in a neutral tone with Run now', async () => {
    const target = document.createElement('div');
    const app = mount(AgentBadge, {
      target,
      props: {
        flag: { state: 'failed' as const, by: 'sc', at: '2026-10-29T10:00:00Z', note: 'Boom' },
        item: item({ agent: { state: 'failed', by: 'sc', at: '2026-10-29T10:00:00Z' } }),
        full: true,
      },
    });
    const badge = target.querySelector('[data-agent-state="failed"]');
    expect(badge?.getAttribute('data-agent-label')).toBe('Could not run');
    expect(badge?.classList.contains('state-failed')).toBe(true);
    expect(target.querySelector('[data-failed-run]')?.textContent).toContain('Run now');
    await unmount(app);
  });

  it('shows attempt count, last error, next retry time and Pause/Resume retries controls', async () => {
    const target = document.createElement('div');
    const flag = {
      state: 'failed' as const,
      by: 'sc',
      at: '2026-10-29T11:48:00Z',
      note: 'Upstream gateway timed out',
      attempts: 2,
      last_error: 'Upstream gateway timed out: 504 Gateway Timeout on /v1/turns',
      next_retry_at: '2026-10-29T12:18:00Z',
      retries_paused: false,
    };
    const app = mount(AgentBadge, {
      target,
      props: { flag, item: item({ id: 'I2', agent: flag }), full: true },
    });
    expect(target.querySelector('[data-retry-attempts]')?.textContent).toBe('Attempt 2');
    expect(target.querySelector('[data-next-retry]')?.textContent).toBe('Next retry in 18 min');
    expect(target.querySelector('[data-last-error]')?.textContent).toContain('504 Gateway Timeout');
    const pause = target.querySelector<HTMLButtonElement>('[data-pause-retries]')!;
    expect(pause.textContent?.trim()).toBe('Pause retries');
    pause.click();
    expect(board.setRetriesPaused).toHaveBeenCalledWith('I2', true);
    await unmount(app);

    const pausedTarget = document.createElement('div');
    const pausedFlag = { ...flag, next_retry_at: null, retries_paused: true };
    const pausedApp = mount(AgentBadge, {
      target: pausedTarget,
      props: { flag: pausedFlag, item: item({ id: 'I2', agent: pausedFlag }), full: true },
    });
    expect(pausedTarget.querySelector('[data-next-retry]')?.textContent).toBe('Retries paused');
    const resume = pausedTarget.querySelector<HTMLButtonElement>('[data-resume-retries]')!;
    expect(resume.textContent?.trim()).toBe('Resume retries');
    resume.click();
    expect(board.setRetriesPaused).toHaveBeenCalledWith('I2', false);
    await unmount(pausedApp);
  });
});

describe('AgentBadge reconciliation hold', () => {
  it('reads Connection lost with Confirm stopped and withholds Run now until confirmed', async () => {
    const target = document.createElement('div');
    const flag = {
      state: 'blocked' as const,
      by: 'sc',
      at: '2026-10-29T11:55:00Z',
      note: 'Connection lost — outcome unknown. Confirm stopped before running again.',
      reconciliation_required: true,
    };
    const app = mount(AgentBadge, {
      target,
      props: { flag, item: item({ id: 'I3', agent: flag }), full: true },
    });
    const badge = target.querySelector('[data-agent-state="blocked"]');
    expect(badge?.getAttribute('data-agent-label')).toBe('Connection lost');
    expect(target.querySelector('[data-blocked-run]')).toBeNull();
    const confirm = target.querySelector<HTMLButtonElement>('[data-confirm-stopped]')!;
    expect(confirm.textContent?.trim()).toBe('Confirm stopped');
    confirm.click();
    expect(task.clearAgentFlag).toHaveBeenCalledWith('I3');
    await unmount(app);
  });
});

describe('AgentBadge pulse', () => {
  it('rings the dot only in the task window, while the work is fresh', async () => {
    const rings = async (state: 'working' | 'blocked', at: string, full: boolean) => {
      const target = document.createElement('div');
      const app = mount(AgentBadge, { target, props: { flag: { state, by: 'sc', at }, item: null, full } });
      const ringed = target.querySelector('.dot')!.classList.contains('pulse-ring');
      await unmount(app);
      return ringed;
    };
    expect(await rings('working', '2026-10-29T11:55:00Z', true)).toBe(true);
    expect(await rings('working', '2026-10-29T11:55:00Z', false)).toBe(false);
    expect(await rings('working', '2026-10-28T12:00:00Z', true)).toBe(false);
    expect(await rings('blocked', '2026-10-29T11:55:00Z', true)).toBe(false);
  });
});
