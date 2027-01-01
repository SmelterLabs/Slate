// "Waiting on others" on My Work: open person-to-person questions you asked and open cards
// waiting on other people, fetched from GET /today/waiting and refreshed live when comments
// or items change. Adds no notifications and no sidebar badge.

import { get } from './api';
import { board } from './store.svelte';
import type { SlateEvent, WaitingPerson } from './types';

const RELEVANT = new Set([
  'comment.assigned',
  'comment.resolved',
  'comment.deleted',
  'comment.edited',
  'item.updated',
  'item.status_changed',
  'item.archived',
  'item.unarchived',
  'item.trashed',
  'item.restored',
  'item.reported',
  'items.changed',
]);

class WaitingStore {
  groups = $state<WaitingPerson[]>([]);
  loaded = $state(false);
  #off: (() => void) | null = null;
  #timer: ReturnType<typeof setTimeout> | undefined;

  start() {
    this.#off?.();
    this.#off = board.onEvent((ev) => this.#heard(ev));
    void this.refresh();
  }

  stop() {
    this.#off?.();
    this.#off = null;
    clearTimeout(this.#timer);
  }

  #heard(ev: SlateEvent) {
    if (!RELEVANT.has(ev.type)) return;
    clearTimeout(this.#timer);
    this.#timer = setTimeout(() => void this.refresh(), 250);
  }

  async refresh() {
    try {
      this.groups = await get<WaitingPerson[]>('/today/waiting');
      this.loaded = true;
    } catch {
      // Quiet secondary panel on My Work; keep the last good list until the next event.
    }
  }
}

export const waiting = new WaitingStore();
