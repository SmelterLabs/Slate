// The groups of the List and Table layouts: which are folded (Later is, until opened) and how many
// rows each one renders (each tab of the Archive page too): up to a limit "Show more" raises, and
// in the layouts only those near the screen (lib/near.svelte.ts). Kept while the page is on screen,
// never saved.
import { Near } from './near.svelte';

const PAGE = 100;
/** How many more rows "Show more" renders. */
export const MORE = 300;

export class RowGroups {
  #folded = $state<Record<string, boolean>>({});
  #limits = $state<Record<string, number>>({});
  readonly near = new Near(25, 1);
  /** About how tall a row and its gap are, for the place held for rows not built yet: a desktop's,
   *  until there are rows to measure (a phone's are two or three times as tall). */
  rowHeight = $state(40);
  #measured = '';

  isFolded = (key: string) => this.#folded[key] ?? key === 'later';
  toggle = (key: string) => {
    this.#folded[key] = !this.isFolded(key);
    this.near.build(key, this.near.first);
  };
  /** Attach to the group's `data-rest` element: `Near.rest`, and the first one after built rows measures
   *  them, once each time the board starts over. Following every group would redraw all held places for ever. */
  rest = (key: string, count: number, total: number, limit: number) => (el: Element) => {
    const first = this.#measured === this.near.start ? null : el.parentElement!.querySelector('[data-item]');
    if (first) {
      const height = (el.getBoundingClientRect().top - first.getBoundingClientRect().top) / Math.min(count, total);
      if (height > 0) {
        this.#measured = this.near.start;
        this.rowHeight = height;
      }
    }
    return this.near.rest(key, count, total, limit)(el);
  };
  limit = (key: string) => this.#limits[key] ?? PAGE;
  more = (key: string) => {
    this.#limits[key] = this.limit(key) + MORE;
  };
  /** "Show on board" (ScopePage): open the group and render at least its first `count` rows. */
  reveal = (key: string, count: number) => {
    this.#folded[key] = false;
    this.#limits[key] = Math.max(this.limit(key), count);
    this.near.build(key, count);
  };
}
