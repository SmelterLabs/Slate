// Speed checks that a slow machine cannot fail: they compare two measurements made side by side
// on the same machine, never one measurement with a number of milliseconds.
import { expect } from 'vitest';
import type { Item } from './lib/types';

const TRIES = 20;

function clock(fn: () => unknown): number {
  const t = performance.now();
  fn();
  return performance.now() - t;
}

/**
 * Fail when `fn` costs over `limit` times what `than` costs. Each is timed in turn, and the best
 * time of each counts: a pause can only make a run longer, so a busy moment is measured again and
 * a real slowdown is there in every try. Give it two that take about as long: a busy machine
 * interrupts a long run every time and a short one never.
 */
export function costsAtMost(limit: number, fn: () => unknown, than: () => unknown, what = 'it'): void {
  let mine = Infinity;
  let theirs = Infinity;
  const start = performance.now();
  for (let n = 0; n < 5 || (n < TRIES && performance.now() - start < 10_000); n++) {
    theirs = Math.min(theirs, clock(than));
    mine = Math.min(mine, clock(fn));
    if (mine <= limit * theirs) return;
  }
  expect.fail(`${what} costs ${(mine / theirs).toFixed(1)} times the ${theirs.toFixed(2)} ms it is compared with; the limit is ${limit}`);
}

/**
 * Fail when `fn` costs over 3 times as much on `whole` as it does eight times over on `part`, an
 * eighth of it. A cost that grows with the size is the same for both; one that grows with its square
 * is 8 times as much.
 */
export function growsWithSize<T>(fn: (input: T) => unknown, whole: T, part: T, what: string): void {
  costsAtMost(3, () => fn(whole), () => {
    for (let n = 0; n < 8; n++) fn(part);
  }, `${what}, against eight times an eighth of it,`);
}

/** Check that `fn` reads a text of size `size` once, and return what it makes of it. */
export function growsWithLength<T>(fn: (text: string) => T, make: (size: number) => string, size: number): T {
  const text = make(size);
  growsWithSize(fn, text, make(size / 8), `text of size ${size}`);
  return fn(text);
}

/** The least a grouping of `items` could do: one pass, one sort by due date, one map by list. */
export function plainly(items: Item[]): Map<string, Item[]> {
  const rows = items.map((it): [string, Item] => [it.due_at ?? '~', it]);
  rows.sort((a, b) => (a[0] < b[0] ? -1 : a[0] > b[0] ? 1 : 0));
  const groups = new Map<string, Item[]>();
  for (const [, it] of rows) {
    const group = groups.get(it.list_id);
    if (group) group.push(it);
    else groups.set(it.list_id, [it]);
  }
  return groups;
}
