// @vitest-environment happy-dom
import { flushSync, mount, tick, unmount } from 'svelte';
import { SvelteMap } from 'svelte/reactivity';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { LiveApproval } from '../../lib/liveactivity.svelte';

const state = vi.hoisted(() => ({
  role: 'owner' as string,
  decideApproval: vi.fn<(itemId: string, requestId: string, choice: string) => Promise<boolean>>(async () => true),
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

function mountReactive(itemId: string, approval: LiveApproval) {
  const target = document.createElement('div');
  const box = new SvelteMap<'itemId' | 'approval', unknown>([
    ['itemId', itemId],
    ['approval', approval],
  ]);
  const app = mount(InlineApprovalCard, {
    target,
    props: {
      get itemId() {
        return box.get('itemId') as string;
      },
      get approval() {
        return box.get('approval') as LiveApproval;
      },
    },
  });
  return {
    target,
    setApproval(next: LiveApproval) {
      flushSync(() => box.set('approval', next));
    },
    setItemId(next: string) {
      flushSync(() => box.set('itemId', next));
    },
    unmount: () => unmount(app),
  };
}

describe('InlineApprovalCard', () => {
  beforeEach(() => {
    state.role = 'owner';
    state.decideApproval.mockReset();
    state.decideApproval.mockResolvedValue(true);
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

  it('resets submitting state when a new request_id replaces an approved prompt', async () => {
    const view = mountReactive('I1', baseApproval);
    try {
      const onceBtn = () => view.target.querySelector<HTMLButtonElement>('[data-approval-choice="once"]')!;
      const denyBtn = () => view.target.querySelector<HTMLButtonElement>('[data-approval-choice="deny"]')!;

      flushSync(() => onceBtn().click());
      expect(onceBtn().disabled).toBe(true);
      expect(denyBtn().disabled).toBe(true);
      expect(onceBtn().textContent?.trim()).toBe('Approving…');

      // Wait for decideApproval (resolves true) to settle; buttons stay disabled for prm_1
      await Promise.resolve();
      await tick();
      expect(onceBtn().disabled).toBe(true);

      // A new approval prompt arrives directly without a null clear
      view.setApproval({
        ...baseApproval,
        request_id: 'prm_2',
        command: 'git push',
        description: 'Push branch',
      });

      expect(onceBtn().disabled).toBe(false);
      expect(denyBtn().disabled).toBe(false);
      expect(onceBtn().textContent?.trim()).toBe('Approve Once');
      expect(denyBtn().textContent?.trim()).toBe('Deny');

      flushSync(() => denyBtn().click());
      expect(state.decideApproval).toHaveBeenLastCalledWith('I1', 'prm_2', 'deny');
      expect(denyBtn().disabled).toBe(true);
      expect(denyBtn().textContent?.trim()).toBe('Denying…');
    } finally {
      await view.unmount();
    }
  });

  it('re-enables buttons when decideApproval returns false on the active prompt', async () => {
    let resolveFirst!: (ok: boolean) => void;
    state.decideApproval.mockImplementationOnce(
      () => new Promise<boolean>((resolve) => { resolveFirst = resolve; }),
    );

    const view = mountReactive('I1', baseApproval);
    try {
      const onceBtn = () => view.target.querySelector<HTMLButtonElement>('[data-approval-choice="once"]')!;
      const denyBtn = () => view.target.querySelector<HTMLButtonElement>('[data-approval-choice="deny"]')!;

      flushSync(() => onceBtn().click());
      expect(onceBtn().disabled).toBe(true);
      expect(onceBtn().textContent?.trim()).toBe('Approving…');

      // Double-click while in flight is ignored
      flushSync(() => onceBtn().click());
      expect(state.decideApproval).toHaveBeenCalledTimes(1);

      resolveFirst(false);
      await Promise.resolve();
      await tick();

      expect(onceBtn().disabled).toBe(false);
      expect(denyBtn().disabled).toBe(false);
      expect(onceBtn().textContent?.trim()).toBe('Approve Once');
    } finally {
      await view.unmount();
    }
  });

  it('does not clear a newer prompt submitting state when an earlier request fails late', async () => {
    let resolveFirst!: (ok: boolean) => void;
    let resolveSecond!: (ok: boolean) => void;
    state.decideApproval
      .mockImplementationOnce(() => new Promise<boolean>((resolve) => { resolveFirst = resolve; }))
      .mockImplementationOnce(() => new Promise<boolean>((resolve) => { resolveSecond = resolve; }));

    const view = mountReactive('I1', baseApproval);
    try {
      const onceBtn = () => view.target.querySelector<HTMLButtonElement>('[data-approval-choice="once"]')!;
      const denyBtn = () => view.target.querySelector<HTMLButtonElement>('[data-approval-choice="deny"]')!;

      // Start submitting prm_1
      flushSync(() => onceBtn().click());
      expect(onceBtn().disabled).toBe(true);
      expect(onceBtn().textContent?.trim()).toBe('Approving…');

      // prm_2 arrives while prm_1 is still in flight
      view.setApproval({
        ...baseApproval,
        request_id: 'prm_2',
        command: 'npm publish',
      });
      expect(onceBtn().disabled).toBe(false);
      expect(denyBtn().disabled).toBe(false);

      // User denies prm_2
      flushSync(() => denyBtn().click());
      expect(denyBtn().disabled).toBe(true);
      expect(denyBtn().textContent?.trim()).toBe('Denying…');

      // Now prm_1 fails late; prm_2 must stay submitting
      resolveFirst(false);
      await Promise.resolve();
      await tick();

      expect(onceBtn().disabled).toBe(true);
      expect(denyBtn().disabled).toBe(true);
      expect(denyBtn().textContent?.trim()).toBe('Denying…');

      // Clean up prm_2 promise
      resolveSecond(true);
      await Promise.resolve();
    } finally {
      await view.unmount();
    }
  });

  it('hides action buttons when the same request_id is updated with decided', async () => {
    const view = mountReactive('I1', baseApproval);
    try {
      const onceBtn = view.target.querySelector<HTMLButtonElement>('[data-approval-choice="once"]')!;
      flushSync(() => onceBtn.click());
      await Promise.resolve();
      await tick();

      view.setApproval({
        ...baseApproval,
        decided: { choice: 'once', by: 'alex', at: '2026-12-09T20:01:00.000Z' },
      });

      expect(view.target.querySelector('button')).toBeNull();
      expect(view.target.querySelector('[data-approval-decided="once"]')?.textContent?.trim()).toBe('Approved once by @alex');
    } finally {
      await view.unmount();
    }
  });
});
