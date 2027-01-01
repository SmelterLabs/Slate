// Shared popover focus, arrow-key navigation, outside dismissal, and LIFO Escape stack:
// `use:popover={{ close, trigger, root, portal, outside, nav }}` on the opened panel element.
//
// - Opening moves focus into the panel automatically unless a child (such as MovePicker's search
//   box) already took focus. On coarse pointers (touch devices), text inputs are never auto-focused
//   so the virtual keyboard is not forced open.
// - ArrowDown, ArrowUp, Home, and End move focus across enabled menu/listbox items when focus is
//   not inside an editable control (input, textarea, select, contenteditable).
// - Escape is intercepted in a shared LIFO stack in document bubble phase so inner component
//   handlers (such as TimePicker's list Escape) run first, while Escape still stops before
//   trapFocus's dialog Escape and App's window-level Escape.
// - Closing restores focus to `trigger` when dismissed by Escape or item activation (unless the
//   action already moved focus to a new dialog or editor), and leaves focus alone on outside click.
// - Portaled panels (`portal: true`) register with their owning modal dialog in focustrap.ts so
//   Tab cycling stays inside the active modal context and focus never falls back to <body>.
import { registerPortal } from './focustrap';

export interface PopoverOptions {
  /** Close the popover (e.g. `() => (open = false)`). */
  close: () => void;
  /** Button that opened the popover; receives focus back on close. */
  trigger?: HTMLElement | null;
  /** Container excluded from outside-click checks (defaults to `trigger`). */
  root?: HTMLElement | null;
  /** True when the panel is portaled outside its owning dialog (e.g. under <body>). */
  portal?: boolean;
  /** Outside dismissal event: `'mousedown'` (default), `'click'` (bubble click), or `false`. */
  outside?: 'mousedown' | 'click' | false;
  /** Enable ArrowDown/ArrowUp/Home/End across enabled menu/listbox items. Default true. */
  nav?: boolean;
  /** Automatically move focus into the panel on open. Default true. */
  autofocus?: boolean;
}

interface DismissEntry {
  dismiss: () => void;
}

const stack: DismissEntry[] = [];
let listening = false;

const FOCUSABLE =
  'button:not(:disabled), input:not(:disabled), select:not(:disabled), textarea:not(:disabled), a[href], [contenteditable="true"], [tabindex]:not([tabindex="-1"])';

const MENU_ITEM_SELECTOR = [
  '[role="menuitem"]:not(:disabled):not([aria-disabled="true"])',
  '[role="menuitemradio"]:not(:disabled):not([aria-disabled="true"])',
  '[role="menuitemcheckbox"]:not(:disabled):not([aria-disabled="true"])',
  '[role="option"]:not(:disabled):not([aria-disabled="true"])',
  '.menu > button:not(:disabled)',
].join(', ');

const SELECTED_ITEM_SELECTOR = [
  '[role="menuitemradio"][aria-checked="true"]:not(:disabled):not([aria-disabled="true"])',
  '[role="option"][aria-selected="true"]',
  '.menu > button.on:not(:disabled)',
].join(', ');

const lost = (active: Element | null) => !active || active === document.body;

function isEditable(el: EventTarget | null): boolean {
  if (!(el instanceof HTMLElement)) return false;
  return /^(INPUT|TEXTAREA|SELECT)$/.test(el.tagName) || el.isContentEditable;
}

function isTextInput(el: HTMLElement): boolean {
  if (el.isContentEditable || el.tagName === 'TEXTAREA') return true;
  if (el.tagName !== 'INPUT') return false;
  const type = (el as HTMLInputElement).type;
  return !['button', 'submit', 'reset', 'checkbox', 'radio', 'file', 'color', 'range'].includes(type);
}

function isVisibleEnabled(el: HTMLElement): boolean {
  if (el.hidden || el.closest('[hidden]') || el.style.display === 'none') return false;
  if ('disabled' in el && (el as HTMLButtonElement).disabled) return false;
  if (el.getAttribute('aria-disabled') === 'true') return false;
  return true;
}

function isCoarsePointer(): boolean {
  return typeof window !== 'undefined' && typeof window.matchMedia === 'function' && window.matchMedia('(pointer: coarse)').matches;
}

function resolveOptionTarget(el: HTMLElement): HTMLElement | null {
  if (el.matches('[role="option"]') && el.tagName !== 'BUTTON' && !el.hasAttribute('tabindex')) {
    return el.querySelector<HTMLElement>('button:not(:disabled)');
  }
  return el;
}

function navigableItems(node: HTMLElement): HTMLElement[] {
  const seen = new Set<HTMLElement>();
  const out: HTMLElement[] = [];
  for (const raw of node.querySelectorAll<HTMLElement>(MENU_ITEM_SELECTOR)) {
    const el = resolveOptionTarget(raw);
    if (!el || seen.has(el) || !isVisibleEnabled(el)) continue;
    seen.add(el);
    out.push(el);
  }
  return out;
}

function initialFocusTarget(node: HTMLElement): HTMLElement {
  // Prefer an already-selected/checked menu or listbox option.
  for (const raw of node.querySelectorAll<HTMLElement>(SELECTED_ITEM_SELECTOR)) {
    const el = resolveOptionTarget(raw);
    if (el && isVisibleEnabled(el)) return el;
  }
  const coarse = isCoarsePointer();
  for (const el of node.querySelectorAll<HTMLElement>(FOCUSABLE)) {
    if (!isVisibleEnabled(el)) continue;
    if (coarse && isTextInput(el)) continue;
    return el;
  }
  return node;
}

function onDocKeydown(e: KeyboardEvent) {
  if (e.key !== 'Escape' || e.defaultPrevented || stack.length === 0) return;
  const top = stack.pop()!;
  syncListener();
  e.preventDefault();
  e.stopPropagation();
  top.dismiss();
}

function syncListener() {
  if (typeof document === 'undefined') return;
  if (stack.length > 0 && !listening) {
    document.addEventListener('keydown', onDocKeydown);
    listening = true;
  } else if (stack.length === 0 && listening) {
    document.removeEventListener('keydown', onDocKeydown);
    listening = false;
  }
}

/** True while any popover or nested dismiss layer is open on the stack. */
export function hasOpenPopover(): boolean {
  return stack.length > 0;
}

/**
 * Push a nested dismissal layer (such as CardMenu's MovePicker view) onto the shared LIFO Escape
 * stack. Returns a cleanup function to remove the layer when it closes.
 */
export function pushDismissLayer(close: () => void, restoreFocus?: () => void): () => void {
  const entry: DismissEntry = {
    dismiss() {
      close();
      restoreFocus?.();
    },
  };
  stack.push(entry);
  syncListener();
  return () => {
    const at = stack.indexOf(entry);
    if (at >= 0) {
      stack.splice(at, 1);
      syncListener();
    }
  };
}

/** True when the viewport is at or below the phone breakpoint (bottom-sheet layout). */
export function isPhoneViewport(): boolean {
  return (
    typeof window !== 'undefined' &&
    typeof window.matchMedia === 'function' &&
    window.matchMedia('(max-width: 760px)').matches
  );
}

/**
 * Svelte action: move `node` under `document.body` while mounted so `backdrop-filter`,
 * `transform`/`translate`, `overflow: hidden`, or sticky ancestors cannot trap or clip it.
 */
export function portal(node: HTMLElement, on = true) {
  if (!on) return;
  document.body.appendChild(node);
  return { destroy: () => node.remove() };
}

/**
 * Compute viewport coordinates for a portaled popover anchored to `anchor`, flipping above when
 * there is not enough room below and clamping inside the viewport. Returns `null` on phone
 * viewports where CSS renders the popover as a bottom sheet.
 */
export function placePopover(
  anchor: HTMLElement,
  panel: HTMLElement,
  align: 'left' | 'right' = 'left',
  { allowPhone = false }: { allowPhone?: boolean } = {},
): { top: number; left: number } | null {
  if (!allowPhone && isPhoneViewport()) return null;
  const b = anchor.getBoundingClientRect();
  const p = panel.getBoundingClientRect();
  const below = b.bottom + 4;
  const top = below + p.height > window.innerHeight - 8 ? Math.max(8, b.top - 4 - p.height) : below;
  const want = align === 'right' ? b.right - p.width : b.left;
  return { top, left: Math.max(8, Math.min(want, window.innerWidth - p.width - 8)) };
}

export function popover(node: HTMLElement, options: PopoverOptions) {
  let opts = options;
  let destroyed = false;
  let outsideDismissed = false;
  let focusRestored = false;
  let rafId = 0;
  let contentObserver: MutationObserver | null = null;

  if (!node.hasAttribute('tabindex')) node.tabIndex = -1;

  let unregisterPortal = opts.portal ? registerPortal(node, opts.trigger ?? opts.root) : () => {};

  function restoreTriggerFocus() {
    if (focusRestored || outsideDismissed) return;
    const trigger = opts.trigger;
    const active = document.activeElement;
    if (trigger?.isConnected && (lost(active) || node.contains(active))) {
      focusRestored = true;
      trigger.focus({ preventScroll: true });
    }
  }

  const entry: DismissEntry = {
    dismiss() {
      opts.close();
      restoreTriggerFocus();
    },
  };
  stack.push(entry);
  syncListener();

  function stopWatchingContent() {
    contentObserver?.disconnect();
    contentObserver = null;
  }

  function watchForContent() {
    if (contentObserver || typeof MutationObserver === 'undefined') return;
    contentObserver = new MutationObserver(() => {
      if (destroyed || !node.isConnected || document.activeElement !== node) {
        stopWatchingContent();
        return;
      }
      const target = initialFocusTarget(node);
      if (target !== node) {
        stopWatchingContent();
        target.focus({ preventScroll: true });
      }
    });
    contentObserver.observe(node, { childList: true, subtree: true });
  }

  function enterFocus(retriesLeft: number) {
    if (destroyed || !node.isConnected || opts.autofocus === false) return;
    if (node.contains(document.activeElement)) return;
    if (typeof getComputedStyle === 'function' && getComputedStyle(node).visibility === 'hidden' && retriesLeft > 0) {
      rafId = requestAnimationFrame(() => enterFocus(retriesLeft - 1));
      return;
    }
    const target = initialFocusTarget(node);
    target.focus({ preventScroll: true });
    if (target === node && document.activeElement === node) {
      watchForContent();
    }
  }

  if (opts.autofocus !== false) {
    queueMicrotask(() => enterFocus(2));
  }

  function onNodeKeydown(e: KeyboardEvent) {
    if (opts.nav === false || e.defaultPrevented || e.altKey || e.ctrlKey || e.metaKey) return;
    if (e.key !== 'ArrowDown' && e.key !== 'ArrowUp' && e.key !== 'Home' && e.key !== 'End') return;
    if (isEditable(e.target)) return;
    const items = navigableItems(node);
    if (items.length === 0) return;
    const idx = items.indexOf(document.activeElement as HTMLElement);
    let next: number;
    if (e.key === 'ArrowDown') next = idx < 0 ? 0 : (idx + 1) % items.length;
    else if (e.key === 'ArrowUp') next = idx < 0 ? items.length - 1 : (idx - 1 + items.length) % items.length;
    else if (e.key === 'Home') next = 0;
    else next = items.length - 1;
    e.preventDefault();
    e.stopPropagation();
    items[next].focus();
  }
  node.addEventListener('keydown', onNodeKeydown);

  function isOutside(target: EventTarget | null): boolean {
    if (!(target instanceof Node)) return false;
    if (node.contains(target)) return false;
    if (opts.trigger?.contains(target)) return false;
    if (opts.root?.contains(target)) return false;
    return true;
  }

  function onOutsideMousedown(e: MouseEvent) {
    if (isOutside(e.target)) {
      outsideDismissed = true;
      opts.close();
    }
  }

  function onOutsideClick(e: MouseEvent) {
    if (isOutside(e.target)) {
      outsideDismissed = true;
      opts.close();
    }
  }

  let outsideMode: PopoverOptions['outside'] = false;
  function bindOutside(mode: PopoverOptions['outside']) {
    const next = mode === undefined ? 'mousedown' : mode;
    if (next === outsideMode) return;
    if (outsideMode === 'mousedown') document.removeEventListener('mousedown', onOutsideMousedown);
    else if (outsideMode === 'click') window.removeEventListener('click', onOutsideClick);
    outsideMode = next;
    if (outsideMode === 'mousedown') document.addEventListener('mousedown', onOutsideMousedown);
    else if (outsideMode === 'click') window.addEventListener('click', onOutsideClick);
  }
  bindOutside(opts.outside);

  return {
    update(next: PopoverOptions) {
      const portalChanged = Boolean(next.portal) !== Boolean(opts.portal) || next.trigger !== opts.trigger || next.root !== opts.root;
      opts = next;
      bindOutside(opts.outside);
      if (portalChanged) {
        unregisterPortal();
        unregisterPortal = opts.portal ? registerPortal(node, opts.trigger ?? opts.root) : () => {};
      }
    },
    destroy() {
      destroyed = true;
      cancelAnimationFrame(rafId);
      stopWatchingContent();
      node.removeEventListener('keydown', onNodeKeydown);
      bindOutside(false);
      const at = stack.indexOf(entry);
      if (at >= 0) {
        stack.splice(at, 1);
        syncListener();
      }
      restoreTriggerFocus();
      unregisterPortal();
    },
  };
}
