// Selection and the panels the board opens: the multi-select set (shift-click ranges)
// and the share, list settings and tag manager dialogs. Also "Show on board", which points at a
// card where it sits.

import { BoardEditors } from './editors.svelte';

export class BoardSelection extends BoardEditors {
  /** Visible item ids in screen order, set by the page: shift-click selects a range of it. */
  order: string[] = [];
  /** The page on screen is a scope's tasks, laid out in `order` (ScopePage sets both). */
  orderShown = false;
  /** The card "Show on board" is looking for, until ScopePage has shown it or said why not. */
  locating = $state<string | null>(null);
  #anchor: string | null = null;

  toggleSelect(id: string, range = false) {
    const from = this.#anchor ? this.order.indexOf(this.#anchor) : -1;
    const to = this.order.indexOf(id);
    if (range && from >= 0 && to >= 0) {
      const [lo, hi] = from < to ? [from, to] : [to, from];
      for (const x of this.order.slice(lo, hi + 1)) this.selected.add(x);
    } else if (this.selected.has(id)) {
      this.selected.delete(id);
    } else {
      this.selected.add(id);
    }
    this.#anchor = id;
  }

  /** Point at a card on the board: on this page when its view holds the card, else on the card's
   * own list. Never opens the task. */
  showOnBoard(id: string) {
    const listId = this.items[id]?.list_id;
    if (!listId) return;
    const own = this.selection.kind === 'list' && this.selection.id === listId;
    if (!this.orderShown || !(own || this.order.includes(id))) location.hash = this.href({ kind: 'list', id: listId });
    this.locating = id;
  }

  clearSelection() {
    this.selected.clear();
  }

  openShare(kind: 'section' | 'list', id: string) {
    this.shareTarget = { kind, id };
  }

  closeShare() {
    this.shareTarget = null;
  }

  openListSettings(listId: string) {
    this.listSettingsId = listId;
  }

  closeListSettings() {
    this.listSettingsId = null;
  }
}
