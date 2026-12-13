// @vitest-environment happy-dom
import { createRawSnippet, flushSync, mount, unmount } from 'svelte';
import { afterEach, describe, expect, it, vi } from 'vitest';
import Dropdown from './Dropdown.svelte';

const labelSnippet = createRawSnippet(() => ({ render: () => '<span>Actions</span>' }));

function cleanup(target: HTMLElement) {
  target.remove();
  document.querySelectorAll('.dd-panel').forEach((el) => el.remove());
}

describe('Dropdown', () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('moves focus into a floating portal panel on open and restores focus to trigger on Escape without leaking', () => {
    const windowEsc = vi.fn();
    window.addEventListener('keydown', windowEsc);
    const target = document.createElement('div');
    document.body.appendChild(target);
    const children = createRawSnippet(() => ({
      render: () => '<div class="menu"><button id="item-a">First</button></div>',
    }));
    const app = mount(Dropdown, { target, props: { label: labelSnippet, children, float: true, title: 'Actions' } });

    try {
      const btn = target.querySelector<HTMLButtonElement>('.dd-btn')!;
      btn.focus();
      btn.click();
      flushSync();

      const panel = document.body.querySelector<HTMLElement>('.dd-panel.floating')!;
      expect(panel).not.toBeNull();
      expect(panel.parentElement).toBe(document.body);
      expect(panel.tabIndex).toBe(-1);
      expect(document.activeElement).toBe(panel);

      const item = panel.querySelector<HTMLButtonElement>('#item-a')!;
      item.focus();
      const esc = new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true });
      item.dispatchEvent(esc);
      flushSync();

      expect(document.body.querySelector('.dd-panel')).toBeNull();
      expect(document.activeElement).toBe(btn);
      expect(windowEsc).not.toHaveBeenCalled();
    } finally {
      window.removeEventListener('keydown', windowEsc);
      unmount(app);
      cleanup(target);
    }
  });

  it('accepts focus on empty panels so Escape stays scoped to the open layer', () => {
    const target = document.createElement('div');
    document.body.appendChild(target);
    const empty = createRawSnippet(() => ({ render: () => '<p>Nothing here</p>' }));
    const app = mount(Dropdown, { target, props: { label: labelSnippet, children: empty } });

    try {
      const btn = target.querySelector<HTMLButtonElement>('.dd-btn')!;
      btn.focus();
      btn.click();
      flushSync();

      const panel = target.querySelector<HTMLElement>('.dd-panel')!;
      expect(document.activeElement).toBe(panel);

      panel.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true }));
      flushSync();
      expect(target.querySelector('.dd-panel')).toBeNull();
      expect(document.activeElement).toBe(btn);
    } finally {
      unmount(app);
      cleanup(target);
    }
  });

  it('does not pull focus back to the trigger when an action moves focus elsewhere before closing', () => {
    const target = document.createElement('div');
    document.body.appendChild(target);
    const external = document.createElement('button');
    external.textContent = 'External editor';
    document.body.appendChild(external);

    const children = createRawSnippet(() => ({
      render: () => '<div class="menu"><button id="move-focus">Move</button></div>',
    }));
    const props = { label: labelSnippet, children, float: true, open: true };
    const app = mount(Dropdown, { target, props });

    try {
      flushSync();
      const panel = document.body.querySelector<HTMLElement>('.dd-panel')!;
      expect(document.activeElement).toBe(panel);

      external.focus();
      expect(document.activeElement).toBe(external);
      // Clicking outside on another focused control closes the panel without stealing focus back.
      document.dispatchEvent(new MouseEvent('mousedown', { bubbles: true }));
      flushSync();

      expect(document.body.querySelector('.dd-panel')).toBeNull();
      expect(document.activeElement).toBe(external);
    } finally {
      unmount(app);
      external.remove();
      cleanup(target);
    }
  });
});
