// @vitest-environment happy-dom
import { mount, unmount } from 'svelte';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { LiveApproval } from '../../lib/liveactivity.svelte';

const state = vi.hoisted(() => ({
  role: 'owner' as string,
  decideApproval: vi.fn(async () => true),
}));

vi.mock('../../lib/store.svelte', () => ({
  board: {
    get me() {
      return { account: { id: 'me', handle: 'alex', role: state.role } };
    },
    decideApproval: state.decideApproval,
  },
}));

import InlineApprovalCard from './InlineApprovalCard.svelte';

const baseApproval: LiveApproval = {
  request_id: 'prm_1',
  tool: 'terminal',
  command: 'rm -rf /tmp/demo',
  description: 'Remove temporary test directory',
  choices: ['once', 'deny'],
  at: '2026-12-09T20:00:00.000Z',
  decided: null,
};

describe('InlineApprovalCard', () => {
  beforeEach(() => {
    state.role = 'owner';
    state.decideApproval.mockClear();
  });

  it('renders tool, command, description, and Approve Once / Deny buttons', async () => {
    const target = document.createElement('div');
    const app = mount(InlineApprovalCard, { target, props: { itemId: 'I1', approval: baseApproval } });
    expect(target.textContent).toContain('terminal');
    expect(target.querySelector('[data-approval-command]')?.textContent).toBe('rm -rf /tmp/demo');
    expect(target.querySelector('[data-approval-description]')?.textContent).toBe('Remove temporary test directory');
    expect(target.querySelector('[data-approval-choice="session"]')).toBeNull();

    target.querySelector<HTMLButtonElement>('[data-approval-choice="once"]')!.click();
    expect(state.decideApproval).toHaveBeenCalledWith('I1', 'prm_1', 'once');
    await unmount(app);
  });

  it('renders Allow Session only when included in choices', async () => {
    const target = document.createElement('div');
    const app = mount(InlineApprovalCard, {
      target,
      props: { itemId: 'I1', approval: { ...baseApproval, choices: ['once', 'session', 'deny'] } },
    });
    target.querySelector<HTMLButtonElement>('[data-approval-choice="session"]')!.click();
    expect(state.decideApproval).toHaveBeenCalledWith('I1', 'prm_1', 'session');
    await unmount(app);
  });

  it('hides action buttons for guests and when already decided', async () => {
    state.role = 'guest';
    const target = document.createElement('div');
    const guestApp = mount(InlineApprovalCard, { target, props: { itemId: 'I1', approval: baseApproval } });
    expect(target.querySelector('button')).toBeNull();
    await unmount(guestApp);

    state.role = 'owner';
    const target2 = document.createElement('div');
    const decidedApp = mount(InlineApprovalCard, {
      target: target2,
      props: {
        itemId: 'I1',
        approval: {
          ...baseApproval,
          decided: { choice: 'deny', by: 'alex', at: '2026-12-09T20:01:00.000Z' },
        },
      },
    });
    expect(target2.querySelector('button')).toBeNull();
    expect(target2.querySelector('[data-approval-decided="deny"]')?.textContent?.trim()).toBe('Denied by @alex');
    await unmount(decidedApp);
  });
});
