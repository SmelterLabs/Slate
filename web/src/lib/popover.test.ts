// @vitest-environment happy-dom
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { trapFocus } from './focustrap';
import { hasOpenPopover, popover, pushDismissLayer } from './popover';

function el(html: string): HTMLElement {
  const host = document.createElement('div');
  host.innerHTML = html;
  document.body.append(host);
  return host.firstElementChild as HTMLElement;
}

function key(k: string, target?: Element | null) {
  const e = new KeyboardEvent('keydown', { key: k, bubbles: true, cancelable: true });
  (target ?? document.activeElement ?? document.body).dispatchEvent(e);
  return e;
}

beforeEach(() => {
  document.body.innerHTML = '';
  vi.spyOn(HTMLElement.prototype, 'getClientRects').mockReturnValue([{}] as unknown as DOMRectList);
});

afterEach(() => {
  vi.restoreAllMocks();
});

describe('popover', () => {
  it('moves focus into the panel on open, prefers selected/checked items, and restores to trigger on Escape', async () => {
    const trigger = el('<button id="trig">Dock</button>');
    trigger.focus();
    const panel = el(
      '<div role="menu"><button role="menuitemradio" aria-checked="false" id="a">Center</button><button role="menuitemradio" aria-checked="true" id="b">Right</button></div>',
    );
    const close = vi.fn();
    const handle = popover(panel, { close, trigger });
    await Promise.resolve();

    expect(document.activeElement?.id).toBe('b');
    expect(hasOpenPopover()).toBe(true);

    const behind = vi.fn();
    window.addEventListener('keydown', behind);
    const ev = key('Escape');
    expect(ev.defaultPrevented).toBe(true);
    expect(close).toHaveBeenCalledTimes(1);
    expect(behind).not.toHaveBeenCalled();
    expect(document.activeElement).toBe(trigger);

    handle.destroy();
    expect(hasOpenPopover()).toBe(false);
    window.removeEventListener('keydown', behind);
  });

  it('preserves child-claimed focus on open and skips text inputs on coarse pointers', async () => {
    const trigger = el('<button>Move</button>');
    const panel = el('<div role="menu"><input id="search" type="text" /><button role="menuitem" id="item">List A</button></div>');
    const search = panel.querySelector<HTMLInputElement>('#search')!;
    search.focus();

    const handle = popover(panel, { close: vi.fn(), trigger });
    await Promise.resolve();
    expect(document.activeElement).toBe(search);
    handle.destroy();

    // Coarse pointer (touch): should not auto-focus the text input.
    vi.spyOn(window, 'matchMedia').mockImplementation(
      (q) => ({ matches: q === '(pointer: coarse)' }) as MediaQueryList,
    );
    trigger.focus();
    const panel2 = el('<div role="menu"><input id="search2" type="text" /><button role="menuitem" id="item2">List B</button></div>');
    const handle2 = popover(panel2, { close: vi.fn(), trigger });
    await Promise.resolve();
    expect(document.activeElement?.id).toBe('item2');
    handle2.destroy();
  });

  it('navigates enabled menu and listbox items with ArrowDown, ArrowUp, Home, and End, skipping disabled items', async () => {
    const trigger = el('<button>Actions</button>');
    const panel = el(
      '<div role="menu"><button role="menuitem" id="a">One</button><button role="menuitem" id="b" disabled>Two</button><button role="menuitem" id="c">Three</button><button role="menuitem" id="d">Four</button></div>',
    );
    const handle = popover(panel, { close: vi.fn(), trigger });
    await Promise.resolve();
    expect(document.activeElement?.id).toBe('a');

    key('ArrowDown');
    expect(document.activeElement?.id).toBe('c'); // skips disabled #b
    key('End');
    expect(document.activeElement?.id).toBe('d');
    key('ArrowDown');
    expect(document.activeElement?.id).toBe('a'); // wraps to start
    key('ArrowUp');
    expect(document.activeElement?.id).toBe('d'); // wraps to end
    key('Home');
    expect(document.activeElement?.id).toBe('a');

    handle.destroy();
  });

  it('does not hijack arrow keys when focus is inside an input', async () => {
    const trigger = el('<button>Move</button>');
    const panel = el('<div role="menu"><input id="q" /><button role="menuitem" id="a">A</button></div>');
    const input = panel.querySelector<HTMLInputElement>('#q')!;
    input.focus();
    const handle = popover(panel, { close: vi.fn(), trigger });
    await Promise.resolve();

    const ev = key('ArrowDown', input);
    expect(ev.defaultPrevented).toBe(false);
    expect(document.activeElement).toBe(input);
    handle.destroy();
  });

  it('dismisses nested layers LIFO and yields to inner defaultPrevented Escape before closing', async () => {
    const dialogClose = vi.fn();
    const dialog = el('<div role="dialog"><button id="trig">Open</button></div>');
    const trap = trapFocus(dialog, { onescape: dialogClose });
    const trigger = dialog.querySelector<HTMLButtonElement>('#trig')!;
    trigger.focus();

    const outerClose = vi.fn();
    const innerClose = vi.fn();
    const outerPanel = el('<div role="menu"><input id="inner-input" /><button role="menuitem">Item</button></div>');
    const outer = popover(outerPanel, { close: outerClose, trigger });
    const restoreInner = vi.fn();
    const popInner = pushDismissLayer(innerClose, restoreInner);

    // 1. Inner component that prevents default stops the stack from dismissing.
    const input = outerPanel.querySelector<HTMLInputElement>('#inner-input')!;
    const blockOnce = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        e.preventDefault();
        e.stopPropagation();
      }
    };
    input.addEventListener('keydown', blockOnce);
    input.focus();
    key('Escape', input);
    expect(innerClose).not.toHaveBeenCalled();
    expect(outerClose).not.toHaveBeenCalled();
    expect(dialogClose).not.toHaveBeenCalled();
    input.removeEventListener('keydown', blockOnce);

    // 2. Next Escape closes inner layer only.
    key('Escape', input);
    expect(innerClose).toHaveBeenCalledTimes(1);
    expect(restoreInner).toHaveBeenCalledTimes(1);
    expect(outerClose).not.toHaveBeenCalled();
    expect(dialogClose).not.toHaveBeenCalled();
    popInner();

    // 3. Next Escape closes outer popover and restores focus to trigger.
    key('Escape', input);
    expect(outerClose).toHaveBeenCalledTimes(1);
    expect(dialogClose).not.toHaveBeenCalled();
    expect(document.activeElement).toBe(trigger);
    outer.destroy();

    // 4. Final Escape closes the dialog.
    key('Escape', trigger);
    expect(dialogClose).toHaveBeenCalledTimes(1);
    trap.destroy();
  });

  it('restores focus on item activation unless focus already moved elsewhere, and does not steal focus on outside click', async () => {
    const trigger = el('<button id="t1">Menu</button>');
    const outsideBtn = el('<button id="out">Outside</button>');
    trigger.focus();

    // Item activation restores focus to trigger.
    const p1 = el('<div role="menu"><button role="menuitem" id="m1">Copy</button></div>');
    const h1 = popover(p1, { close: vi.fn(), trigger });
    await Promise.resolve();
    expect(document.activeElement?.id).toBe('m1');
    h1.destroy();
    expect(document.activeElement).toBe(trigger);

    // Action moved focus to editor -> do not steal focus back.
    const editor = el('<textarea id="ed"></textarea>');
    const p2 = el('<div role="menu"><button role="menuitem" id="m2">Edit</button></div>');
    const h2 = popover(p2, { close: vi.fn(), trigger });
    await Promise.resolve();
    editor.focus();
    h2.destroy();
    expect(document.activeElement).toBe(editor);

    // Outside mousedown closes without restoring focus to trigger.
    const close3 = vi.fn();
    const p3 = el('<div role="menu"><button role="menuitem" id="m3">Act</button></div>');
    const h3 = popover(p3, { close: close3, trigger });
    await Promise.resolve();
    outsideBtn.dispatchEvent(new MouseEvent('mousedown', { bubbles: true }));
    expect(close3).toHaveBeenCalledTimes(1);
    outsideBtn.focus();
    h3.destroy();
    expect(document.activeElement).toBe(outsideBtn);
  });

  it('moves focus from fallback container to selected option when async items mount', async () => {
    const trigger = el('<button id="trig">Status</button>');
    const panel = el('<ul role="listbox"></ul>');
    const h = popover(panel, { close: vi.fn(), trigger });
    await Promise.resolve();
    expect(document.activeElement).toBe(panel);

    panel.innerHTML =
      '<li role="option" aria-selected="false"><button id="s1">Open</button></li>' +
      '<li role="option" aria-selected="true"><button id="s2">Ready</button></li>';
    await Promise.resolve();
    expect(document.activeElement?.id).toBe('s2');

    h.destroy();
  });
});
