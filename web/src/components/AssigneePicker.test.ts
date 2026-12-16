// @vitest-environment happy-dom
import { flushSync, mount, unmount } from 'svelte';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { board } from '../lib/store.svelte';
import AssigneePicker from './AssigneePicker.svelte';

beforeEach(() => {
  board.me = {
    account: { id: 'me', handle: 'alex', display_name: 'Alex', kind: 'person', role: 'owner' },
    token_id: 'T1',
    scopes: ['admin'],
    prefs: {},
  };
  board.accounts = {
    me: { id: 'me', handle: 'alex', display_name: 'Alex', kind: 'person' },
    ag: { id: 'ag', handle: 'my-agent', display_name: 'My Agent', kind: 'agent' },
  };
});

describe('AssigneePicker', () => {
  it('portals .picker-pop to document.body, toggles assignees, and closes on Escape restoring trigger focus', () => {
    const onchange = vi.fn();
    const target = document.createElement('div');
    document.body.appendChild(target);
    const app = mount(AssigneePicker, {
      target,
      props: { assignees: [], onchange },
    });

    try {
      const trigger = target.querySelector<HTMLButtonElement>('.assignee-picker button')!;
      trigger.focus();
      trigger.click();
      flushSync();

      const pop = document.body.querySelector<HTMLElement>('.picker-pop.assignee-picker-pop.floating')!;
      expect(pop).not.toBeNull();
      expect(pop.parentElement).toBe(document.body);

      const agentInput = [...pop.querySelectorAll('label')]
        .find((l) => l.textContent?.includes('@my-agent'))!
        .querySelector<HTMLInputElement>('input[type="checkbox"]')!;
      agentInput.click();
      flushSync();
      expect(onchange).toHaveBeenCalledWith(['my-agent']);

      // Escape closes the portaled picker and restores focus to the trigger.
      pop.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true }));
      flushSync();
      expect(document.body.querySelector('.picker-pop')).toBeNull();
      expect(document.activeElement).toBe(trigger);
    } finally {
      unmount(app);
      target.remove();
      document.querySelectorAll('.picker-pop').forEach((el) => el.remove());
    }
  });
});
