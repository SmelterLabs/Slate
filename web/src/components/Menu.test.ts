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

it('expands and collapses children submenus by click and keyboard, runs child handler, and resets on close', async () => {
  const rename = vi.fn();
  const toWork = vi.fn();
  const toHome = vi.fn();
  const archive = vi.fn();
  const target = document.createElement('div');
  document.body.appendChild(target);
  const app = mount(Menu, {
    target,
    props: {
      label: 'List options',
      entries: [
        { label: 'Rename', onselect: rename },
        {
          label: 'Move to',
          children: [
            { label: 'Work', onselect: toWork },
            { label: 'Disabled', onselect: vi.fn(), disabled: true },
            { label: 'Home', onselect: toHome },
          ],
        },
        { label: 'Archive…', onselect: archive, danger: true },
      ],
    },
  });
  try {
    const trigger = target.querySelector<HTMLButtonElement>('.menu-button')!;
    const key = (k: string) => {
      document.activeElement!.dispatchEvent(new KeyboardEvent('keydown', { key: k, bubbles: true, cancelable: true }));
      flushSync();
    };

    trigger.focus();
    trigger.click();
    flushSync();
    await Promise.resolve();

    const pop = document.body.querySelector<HTMLElement>('.menu-pop.floating')!;
    const moveParent = pop.querySelector<HTMLButtonElement>('.menu-parent')!;
    expect(moveParent.textContent).toContain('Move to');
    expect(moveParent.getAttribute('aria-expanded')).toBe('false');
    expect(pop.querySelector('.menu-sub')).toBeNull();

    // Clicking the parent toggles the submenu open without closing the menu.
    moveParent.click();
    flushSync();
    expect(moveParent.getAttribute('aria-expanded')).toBe('true');
    expect(document.body.querySelector('.menu-pop')).toBe(pop);
    const subItems = [...pop.querySelectorAll<HTMLButtonElement>('.menu-sub [role="menuitem"]')];
    expect(subItems.map((b) => b.textContent)).toEqual(['Work', 'Disabled', 'Home']);

    // Clicking the parent again collapses it while keeping the menu open.
    moveParent.click();
    flushSync();
    expect(moveParent.getAttribute('aria-expanded')).toBe('false');
    expect(pop.querySelector('.menu-sub')).toBeNull();
    expect(document.body.querySelector('.menu-pop')).toBe(pop);

    // Keyboard: ArrowDown to Move to, ArrowRight expands, ArrowDown walks enabled children, ArrowLeft collapses back to parent.
    const topItems = [...pop.querySelectorAll<HTMLButtonElement>('[role="menuitem"]')];
    expect(document.activeElement).toBe(topItems[0]);
    key('ArrowDown');
    expect(document.activeElement).toBe(moveParent);

    key('ArrowRight');
    expect(moveParent.getAttribute('aria-expanded')).toBe('true');

    key('ArrowDown');
    expect(document.activeElement?.textContent).toBe('Work');

    key('ArrowDown');
    expect(document.activeElement?.textContent).toBe('Home'); // skipped disabled child

    key('ArrowDown');
    expect(document.activeElement?.textContent).toBe('Archive…');

    key('ArrowUp');
    expect(document.activeElement?.textContent).toBe('Home');

    key('ArrowLeft');
    expect(moveParent.getAttribute('aria-expanded')).toBe('false');
    expect(pop.querySelector('.menu-sub')).toBeNull();
    expect(document.activeElement).toBe(moveParent);

    // Enter and Space toggle the submenu; ArrowLeft on the parent collapses it.
    key('Enter');
    expect(moveParent.getAttribute('aria-expanded')).toBe('true');
    key(' ');
    expect(moveParent.getAttribute('aria-expanded')).toBe('false');
    key(' ');
    expect(moveParent.getAttribute('aria-expanded')).toBe('true');
    key('ArrowLeft');
    expect(moveParent.getAttribute('aria-expanded')).toBe('false');

    // Re-expand, close menu with Escape, reopen: submenu is reset to collapsed.
    key('ArrowRight');
    expect(moveParent.getAttribute('aria-expanded')).toBe('true');
    key('Escape');
    expect(document.body.querySelector('.menu-pop')).toBeNull();

    trigger.click();
    flushSync();
    await Promise.resolve();
    const reopenedPop = document.body.querySelector<HTMLElement>('.menu-pop.floating')!;
    const reopenedParent = reopenedPop.querySelector<HTMLButtonElement>('.menu-parent')!;
    expect(reopenedParent.getAttribute('aria-expanded')).toBe('false');
    expect(reopenedPop.querySelector('.menu-sub')).toBeNull();

    // Picking a child invokes its handler, closes the menu, and resets expanded state on next open.
    reopenedParent.click();
    flushSync();
    const homeBtn = [...reopenedPop.querySelectorAll<HTMLButtonElement>('.menu-sub [role="menuitem"]')].find(
      (b) => b.textContent === 'Home',
    )!;
    homeBtn.click();
    flushSync();
    expect(toHome).toHaveBeenCalledTimes(1);
    expect(toWork).not.toHaveBeenCalled();
    expect(document.body.querySelector('.menu-pop')).toBeNull();
    expect(document.activeElement).toBe(trigger);

    trigger.click();
    flushSync();
    await Promise.resolve();
    expect(document.body.querySelector<HTMLButtonElement>('.menu-pop .menu-parent')!.getAttribute('aria-expanded')).toBe(
      'false',
    );
  } finally {
    unmount(app);
    target.remove();
  }
});
