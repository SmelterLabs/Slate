// @vitest-environment happy-dom
import { flushSync, mount, unmount } from 'svelte';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import ConfirmDialog from '../components/ConfirmDialog.svelte';
import { confirmAction, confirmDialog } from './confirm.svelte';
import { trapFocus } from './focustrap';

let mounted: Record<string, unknown> | null = null;
let host: HTMLDivElement;

beforeEach(() => {
  document.body.innerHTML = '';
  host = document.createElement('div');
  document.body.append(host);
  vi.spyOn(HTMLElement.prototype, 'getClientRects').mockReturnValue([{}] as unknown as DOMRectList);
  mounted = mount(ConfirmDialog, { target: host });
});

afterEach(() => {
  confirmDialog.resolve(false);
  flushSync();
  if (mounted) {
    void unmount(mounted);
    mounted = null;
  }
  vi.restoreAllMocks();
});

function pressEscape() {
  const e = new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true });
  (document.activeElement ?? document.body).dispatchEvent(e);
  return e;
}

describe('confirm.svelte.ts & ConfirmDialog', () => {
  it('resolves true when clicking the confirm button and closes the dialog', async () => {
    const p = confirmAction({
      title: 'Delete task?',
      message: 'This cannot be undone.',
      confirmLabel: 'Delete',
    });
    flushSync();

    const dlg = host.querySelector('[role="alertdialog"]');
    expect(dlg).not.toBeNull();
    expect(dlg?.getAttribute('aria-modal')).toBe('true');

    const cancelBtn = host.querySelector<HTMLButtonElement>('.confirm-cancel');
    expect(document.activeElement).toBe(cancelBtn);

    const confirmBtn = host.querySelector<HTMLButtonElement>('.confirm-danger');
    expect(confirmBtn?.textContent?.trim()).toBe('Delete');
    confirmBtn?.click();
    flushSync();

    await expect(p).resolves.toBe(true);
    expect(confirmDialog.current).toBeNull();
    expect(host.querySelector('[role="alertdialog"]')).toBeNull();
  });

  it('resolves false when clicking Cancel', async () => {
    const p = confirmAction({
      title: 'Clear all inbox entries?',
      message: 'This removes all 4 entries.',
      confirmLabel: 'Clear all',
    });
    flushSync();

    host.querySelector<HTMLButtonElement>('.confirm-cancel')?.click();
    flushSync();

    await expect(p).resolves.toBe(false);
    expect(confirmDialog.current).toBeNull();
  });

  it('resolves false on Escape and backdrop click', async () => {
    const p1 = confirmAction({ title: 'Remove attachment?', message: 'Remove file.png?' });
    flushSync();

    pressEscape();
    flushSync();
    await expect(p1).resolves.toBe(false);
    expect(confirmDialog.current).toBeNull();

    const p2 = confirmAction({ title: 'Remove attachment?', message: 'Remove file.png?' });
    flushSync();

    host.querySelector<HTMLButtonElement>('.confirm-scrim')?.click();
    flushSync();
    await expect(p2).resolves.toBe(false);
    expect(confirmDialog.current).toBeNull();
  });

  it('resolves a pending request as false when a new confirmation opens', async () => {
    const first = confirmAction({ title: 'First?', message: 'First message' });
    flushSync();
    expect(host.querySelector('h2')?.textContent).toBe('First?');

    const second = confirmAction({ title: 'Second?', message: 'Second message', confirmLabel: 'Yes' });
    flushSync();

    await expect(first).resolves.toBe(false);
    expect(host.querySelector('h2')?.textContent).toBe('Second?');
    expect(document.activeElement).toBe(host.querySelector('.confirm-cancel'));

    host.querySelector<HTMLButtonElement>('.confirm-danger')?.click();
    flushSync();
    await expect(second).resolves.toBe(true);
  });

  it('stacks above another trapFocus dialog so Escape closes only ConfirmDialog', async () => {
    const outerClose = vi.fn();
    const outer = document.createElement('div');
    outer.setAttribute('role', 'dialog');
    outer.innerHTML = '<button id="inner-trigger">Delete</button>';
    document.body.append(outer);
    const outerTrap = trapFocus(outer, { onescape: outerClose });
    const trigger = outer.querySelector<HTMLButtonElement>('#inner-trigger')!;
    trigger.focus();

    const p = confirmAction({ title: 'Delete task?', message: 'Confirm delete' });
    flushSync();

    pressEscape();
    flushSync();

    await expect(p).resolves.toBe(false);
    expect(outerClose).not.toHaveBeenCalled();
    expect(document.activeElement).toBe(trigger);

    outerTrap.destroy();
  });

  it('restores focus to the menu trigger button when opened from a menu popover that unmounts', async () => {
    const menuBtn = document.createElement('button');
    menuBtn.textContent = 'Actions';
    document.body.append(menuBtn);
    menuBtn.focus();

    const menuPop = document.createElement('div');
    menuPop.setAttribute('role', 'menu');
    menuPop.innerHTML = '<button role="menuitem">Delete</button>';
    document.body.append(menuPop);
    const menuItem = menuPop.querySelector<HTMLButtonElement>('[role="menuitem"]')!;
    menuItem.focus();

    const p = confirmAction({ title: 'Delete checklist?', message: 'Delete checklist?' });
    menuPop.remove();
    flushSync();

    host.querySelector<HTMLButtonElement>('.confirm-cancel')?.click();
    flushSync();

    await expect(p).resolves.toBe(false);
    expect(document.activeElement).toBe(menuBtn);
  });
});
