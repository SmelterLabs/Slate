// Only the cards near the screen are built. A column or group starts with its first few cards, or
// none when it is out of sight, and an empty element (`data-rest`) holds the place of the others.
// When that element comes within half a screen of view the group builds more, doubling each time,
// up to its limit ("Show more" raises it). Cards once built stay, so scrolling away never loses
// focus, typed text or the scroll position. Heads, counts and drop targets do not wait for this.
//
// Code that needs cards nobody has scrolled to yet asks for them: `build` ("Show on board", a drag
// that has to know where every card is) and `neighbour` (j, k and the arrow keys).
import { flushSync } from 'svelte';
import { SvelteMap } from 'svelte/reactivity';
import { board } from './store.svelte';

const rests = new WeakMap<Element, { grow: () => void; fill: () => void }>();

let observer: IntersectionObserver | undefined;
/** One observer for the page. `scrollMargin` is the same half screen inside a column or board that
 *  scrolls on its own; a browser without it builds the cards as their place scrolls into view. */
const nearScreen = () =>
  (observer ??= new IntersectionObserver(
    (seen) => {
      for (const e of seen) if (e.isIntersecting) rests.get(e.target)?.grow();
    },
    { rootMargin: '50%', scrollMargin: '50%' } as IntersectionObserverInit,
  ));

export class Near {
  // Another view, grouping or scope is another board: it starts over. The key is its own derived
  // string, so a view saved again as it was (every prefs echo) does not.
  #board = $derived(`${board.active.key} ${board.active.config.group_by} ${board.everythingScope}`);
  #built = $derived.by(() => (void this.#board, new SvelteMap<string, number>()));

  /** `first`: how many cards a group starts with. `atOnce`: how many groups start with them before
   *  anything is measured, so a page never paints empty first. */
  constructor(
    readonly first: number,
    private atOnce: number,
  ) {}

  /** How many cards of the group at `index` to render, of the `limit` it may show. */
  count = (key: string, index: number, limit: number) =>
    Math.min(limit, this.#built.get(key) ?? (index < this.atOnce ? this.first : 0));

  /** Have at least the group's first `count` cards. */
  build = (key: string, count: number) => {
    if ((this.#built.get(key) ?? 0) < count) this.#built.set(key, count);
  };

  /** Attach to the group's `data-rest` element, there while `count` is below `limit`. A group with
   *  nothing left to build takes its limit too: a card added on top must not push its last one out. */
  rest = (key: string, count: number, total: number, limit: number) => (el: Element) => {
    const fill = () => this.build(key, limit);
    rests.set(el, { fill, grow: () => (total <= count ? fill() : this.build(key, Math.max(this.first, count * 2))) });
    nearScreen().observe(el);
    return () => nearScreen().unobserve(el);
  };
}

/** The element matching `rows` after (1) or before (-1) the one `isCurrent` picks, in screen order,
 *  or the first or last when there is none. Its group builds its cards if it has not yet. */
export function neighbour(rows: string, isCurrent: (el: HTMLElement) => boolean, dir: 1 | -1): HTMLElement | undefined {
  for (;;) {
    const all = [...document.querySelectorAll<HTMLElement>(`${rows}, main [data-rest]`)].filter((el) => el.offsetParent);
    const at = all.findIndex(isCurrent);
    const next = at < 0 ? all.at(dir > 0 ? 0 : -1) : all[Math.min(all.length - 1, Math.max(0, at + dir))];
    const rest = next && rests.get(next);
    if (!rest) return next;
    flushSync(rest.fill);
  }
}
