// @vitest-environment happy-dom
import { flushSync, mount, unmount } from 'svelte';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { board } from '../lib/store.svelte';
import type { Assignee } from '../lib/types';
import AssigneePicker from './AssigneePicker.svelte';

const ALEX: Assignee = { id: 'U1', handle: 'alex', display_name: 'Alex', kind: 'person' };
const AGENT: Assignee = { id: 'U2', handle: 'agent', display_name: 'Agent', kind: 'agent' };

beforeEach(() => {
  board.accounts = { U1: ALEX, U2: AGENT };
  board.me = {
    account: { ...ALEX, role: 'owner' },
    token_id: 'T1',
    scopes: ['admin'],
    prefs: {},
  };
});

describe('AssigneePicker', () => {
  it('preserves prior ticks when a second checkbox is toggled before the async save updates props', () => {
    const target = document.createElement('div');
    document.body.appendChild(target);
    const onchange = vi.fn();
    const app = mount(AssigneePicker, {
      target,
      props: { assignees: [], onchange },
    });

    try {
      const trigger = target.querySelector<HTMLButtonElement>('button.link.small')!;
      flushSync(() => trigger.click());

      const labels = [...target.querySelectorAll<HTMLLabelElement>('.picker-list label')];
      const agentBox = labels.find((l) => l.textContent?.includes('@agent'))!.querySelector<HTMLInputElement>('input')!;
      const alexBox = labels.find((l) => l.textContent?.includes('@alex'))!.querySelector<HTMLInputElement>('input')!;

      // First tick: @agent (parent prop has not updated yet while PATCH/refreshDetail is in flight).
      flushSync(() => {
        agentBox.checked = true;
        agentBox.dispatchEvent(new Event('change', { bubbles: true }));
      });
      expect(onchange).toHaveBeenNthCalledWith(1, ['agent']);
      expect(agentBox.checked).toBe(true);

      // Second tick before props update: Alex must be added to ['agent'], not overwrite it.
      flushSync(() => {
        alexBox.checked = true;
        alexBox.dispatchEvent(new Event('change', { bubbles: true }));
      });
      expect(onchange).toHaveBeenNthCalledWith(2, ['agent', 'alex']);
      expect(alexBox.checked).toBe(true);
    } finally {
      unmount(app);
      target.remove();
    }
  });
});
