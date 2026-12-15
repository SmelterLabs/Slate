// @vitest-environment happy-dom
import { flushSync, mount, unmount } from 'svelte';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { LIST, item } from '../../lib/fixtures';
import { board } from '../../lib/store.svelte';
import type { ItemDetail } from '../../lib/types';
import StatusPicker from './StatusPicker.svelte';

const statuses = [
  { id: 'S1', name: 'To Do', kind: 'open' as const, position: 0, color: '#888' },
  { id: 'S2', name: 'In Progress', kind: 'active' as const, position: 1, color: '#09f' },
  { id: 'S3', name: 'Done', kind: 'done' as const, position: 2, color: '#0a0' },
];

const detail: ItemDetail = {
  ...item({ id: 'I1', list_id: LIST.id, status: statuses[1] }),
  subtasks: [],
  comments: [],
  events: [],
};

describe('StatusPicker', () => {
  beforeEach(() => {
    board.lists = { [LIST.id]: { ...LIST, statuses } };
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('focuses the selected option on open, navigates with arrows/Home/End, and closes on Escape returning focus to trigger', async () => {
    const windowEsc = vi.fn();
    window.addEventListener('keydown', windowEsc);

    const target = document.createElement('div');
    document.body.appendChild(target);
    const app = mount(StatusPicker, { target, props: { item: detail } });
    flushSync();

    try {
      const trigger = target.querySelector<HTMLButtonElement>('button.name')!;
      trigger.focus();
      trigger.click();
      flushSync();
      await Promise.resolve();

      const options = [...target.querySelectorAll<HTMLButtonElement>('ul.menu button.option')];
      expect(options.map((b) => b.textContent?.trim())).toEqual(['To Do', 'In Progress', 'Done']);
      expect(document.activeElement).toBe(options[1]);

      const down = new KeyboardEvent('keydown', { key: 'ArrowDown', bubbles: true, cancelable: true });
      options[1].dispatchEvent(down);
      expect(down.defaultPrevented).toBe(true);
      expect(document.activeElement).toBe(options[2]);

      const wrap = new KeyboardEvent('keydown', { key: 'ArrowDown', bubbles: true, cancelable: true });
      options[2].dispatchEvent(wrap);
      expect(document.activeElement).toBe(options[0]);

      const up = new KeyboardEvent('keydown', { key: 'ArrowUp', bubbles: true, cancelable: true });
      options[0].dispatchEvent(up);
      expect(document.activeElement).toBe(options[2]);

      const home = new KeyboardEvent('keydown', { key: 'Home', bubbles: true, cancelable: true });
      options[2].dispatchEvent(home);
      expect(document.activeElement).toBe(options[0]);

      const end = new KeyboardEvent('keydown', { key: 'End', bubbles: true, cancelable: true });
      options[0].dispatchEvent(end);
      expect(document.activeElement).toBe(options[2]);

      const esc = new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true });
      options[2].dispatchEvent(esc);
      flushSync();

      expect(target.querySelector('ul.menu')).toBeNull();
      expect(document.activeElement).toBe(trigger);
      expect(windowEsc).not.toHaveBeenCalled();
    } finally {
      window.removeEventListener('keydown', windowEsc);
      unmount(app);
      target.remove();
    }
  });

  it('disables status controls and closes the menu while offline', async () => {
    const target = document.createElement('div');
    document.body.appendChild(target);
    const app = mount(StatusPicker, { target, props: { item: detail } });
    flushSync();

    try {
      const trigger = target.querySelector<HTMLButtonElement>('button.name')!;
      const step = target.querySelector<HTMLButtonElement>('button.step')!;
      const complete = target.querySelector<HTMLButtonElement>('button.complete')!;
      trigger.click();
      flushSync();
      expect(target.querySelector('ul.menu')).not.toBeNull();

      board.online = false;
      flushSync();

      expect(trigger.disabled).toBe(true);
      expect(step.disabled).toBe(true);
      expect(complete.disabled).toBe(true);
      expect(target.querySelector('ul.menu')).toBeNull();
    } finally {
      board.online = true;
      unmount(app);
      target.remove();
    }
  });
});
