// The groups of the List and Table layouts: which are folded (Later is, until opened) and how many
// rows each one renders (each tab of the Archive page too). Kept while the page is on screen, never
// saved.

const PAGE = 100;
/** How many more rows "Show more" renders. */
export const MORE = 300;

export class RowGroups {
  #folded = $state<Record<string, boolean>>({});
  #limits = $state<Record<string, number>>({});

  isFolded = (key: string) => this.#folded[key] ?? key === 'later';
  toggle = (key: string) => {
    this.#folded[key] = !this.isFolded(key);
  };
  limit = (key: string) => this.#limits[key] ?? PAGE;
  more = (key: string) => {
    this.#limits[key] = this.limit(key) + MORE;
  };
  /** "Show on board" (ScopePage): open the group and render at least its first `count` rows. */
  reveal = (key: string, count: number) => {
    this.#folded[key] = false;
    this.#limits[key] = Math.max(this.limit(key), count);
  };
}
