// Shared popover controller and candidate sorting for account pickers (AssigneePicker and
// WatchersPicker): fine-pointer search focus, outside-click dismissal, Escape key handling
// without closing the enclosing dialog, and people-before-agents filtering.

import type { Account } from './types';

/** Filter `pool` by `query` (matching display_name or handle, case-insensitively) and sort
 * people before agents, then alphabetically by display_name. */
export function filterPickableAccounts(pool: Account[], query: string): Account[] {
  const s = query.trim().toLowerCase();
  return pool
    .filter((a) => !s || a.display_name.toLowerCase().includes(s) || a.handle.toLowerCase().includes(s))
    .sort(
      (a, b) =>
        Number(a.kind === 'agent') - Number(b.kind === 'agent') ||
        a.display_name.localeCompare(b.display_name),
    );
}

/** Popover state and document handlers for a searchable account picker. `pool` returns the
 * accounts currently eligible to pick (e.g. `board.pickable`, or excluding existing watchers). */
export class AccountPickerPopover {
  open = $state(false);
  q = $state('');
  root: HTMLElement | undefined = $state();
  trigger: HTMLElement | undefined = $state();
  search: HTMLInputElement | undefined = $state();
  #pool: () => Account[];
  readonly candidates = $derived.by(() => filterPickableAccounts(this.#pool(), this.q));

  constructor(pool: () => Account[]) {
    this.#pool = pool;
  }

  show() {
    this.open = true;
    // Straight to typing with a mouse; on a phone the keyboard would cover the list.
    if (typeof matchMedia === 'function' && matchMedia('(pointer: fine)').matches) {
      queueMicrotask(() => {
        if (this.open) this.search?.focus();
      });
    }
  }

  hide() {
    this.open = false;
    this.q = '';
  }

  toggle() {
    if (this.open) this.hide();
    else this.show();
  }

  outside = (e: PointerEvent) => {
    if (this.open && this.root && !this.root.contains(e.target as Node)) this.hide();
  };

  onkey = (e: KeyboardEvent) => {
    if (!this.open || e.key !== 'Escape') return;
    // Close only the picker, not the task window behind it.
    e.stopPropagation();
    this.hide();
    this.trigger?.focus();
  };
}
