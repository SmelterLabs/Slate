// @vitest-environment happy-dom
import { flushSync, mount, unmount } from 'svelte';
import { expect, it, vi } from 'vitest';
import Menu from './Menu.svelte';

it('moves focus in, navigates enabled items with arrows/Home/End, and restores focus on Escape and pick', async () => {
  const first = vi.fn();
  const third = vi.fn();
  const behind = vi.fn();
  window.addEventListener('keydown', behind);
  const target = document.createElement('div');
  document.body.appendChild(target);
  const app = mount(Menu, {
    target,
    props: {
      label: 'Task actions',
      entries: [
        { label: 'Duplicate', onselect: first },
        { label: 'Disabled', onselect: vi.fn(), disabled: true },
        { label: 'Delete', onselect: third, danger: true },
      ],
    },
  });
  try {
    const trigger = target.querySelector<HTMLButtonElement>('.menu-button')!;
    trigger.focus();
    trigger.click();
    flushSync();
    await Promise.resolve();

    const pop = document.body.querySelector<HTMLElement>('.menu-pop.floating')!;
    expect(pop).not.toBeNull();
    expect(pop.parentElement).toBe(document.body);
    const items = [...pop.querySelectorAll<HTMLButtonElement>('[role="menuitem"]')];
    expect(document.activeElement).toBe(items[0]);

    document.activeElement!.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowDown', bubbles: true, cancelable: true }));
    expect(document.activeElement).toBe(items[2]); // skipped disabled items[1]

    document.activeElement!.dispatchEvent(new KeyboardEvent('keydown', { key: 'Home', bubbles: true, cancelable: true }));
    expect(document.activeElement).toBe(items[0]);

    document.activeElement!.dispatchEvent(new KeyboardEvent('keydown', { key: 'End', bubbles: true, cancelable: true }));
    expect(document.activeElement).toBe(items[2]);

    document.activeElement!.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true }));
    flushSync();
    expect(document.body.querySelector('.menu-pop')).toBeNull();
    expect(document.activeElement).toBe(trigger);
    expect(behind).not.toHaveBeenCalled();

    // Picking an item closes the menu and restores focus to trigger when no dialog/editor takes focus.
    trigger.click();
    flushSync();
    await Promise.resolve();
    document.body.querySelector<HTMLButtonElement>('.menu-pop [role="menuitem"]')!.click();
    flushSync();
    expect(first).toHaveBeenCalledTimes(1);
    expect(document.body.querySelector('.menu-pop')).toBeNull();
    expect(document.activeElement).toBe(trigger);
  } finally {
    window.removeEventListener('keydown', behind);
    unmount(app);
    target.remove();
  }
});
