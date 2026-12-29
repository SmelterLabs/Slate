// @vitest-environment happy-dom
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { flushSync, mount, unmount } from 'svelte';
import ListLayout from '../components/ListLayout.svelte';
import { board } from './store.svelte';
import { defaultConfig, type Group } from './views';
import type { Item, List } from './types';

const status = { id: 's1', name: 'To do', kind: 'open' as const, color: '#64748b' };
const list = { id: 'L1', section_id: 'S1', name: 'Todo', slug: 'todo', position: 0, default_status_id: 's1', created_at: '2026-11-01T00:00:00Z', archived_at: null, statuses: [status] } as List;
const items = (key: string, n: number) =>
  Array.from({ length: n }, (_, i) => ({ id: `${key}-${i}`, list_id: 'L1', title: `${key} ${i}`, status, assignees: [], tags: [], position: i, created_at: '2026-11-01T00:00:00Z' }) as unknown as Item);

// The browser says when a place held for rows comes near the screen; here the test does.
let near: (el: Element) => void;
beforeEach(() => {
  vi.stubGlobal('IntersectionObserver', class {
    constructor(seen: (entries: { target: Element; isIntersecting: boolean }[]) => void) {
      near = (target) => (seen([{ target, isIntersecting: true }]), flushSync());
    }
    observe() {}
    unobserve() {}
  });
  board.lists = { L1: list };
  board.me = { account: { id: 'u1', handle: 'alex' }, prefs: {} } as unknown as typeof board.me;
});
afterEach(() => {
  vi.unstubAllGlobals();
  board.me = null;
});

it('builds a group as its end comes near, and keeps what it built through a prefs echo', () => {
  const target = document.body.appendChild(document.createElement('div'));
  const groups: Group[] = Array.from({ length: 40 }, (_, i) => ({ key: `g${i}`, title: `G${i}`, items: items(`g${i}`, 120), drop: null }));
  const props = $state({ groups, config: { ...defaultConfig({ kind: 'list', id: 'L1' }), layout: 'list' as const, group_by: 'tag' as const }, wide: false });
  const app = mount(ListLayout, { target, props });
  const rows = (key: string) => target.querySelectorAll(`[data-group="${key}"] .row`).length;
  const rest = (key: string) => target.querySelector(`[data-group="${key}"] [data-rest]`)!;
  try {
    flushSync();
    // 40 groups of 120: one group's first rows, not 40 times 100.
    expect(target.querySelectorAll('.row[data-item]')).toHaveLength(25);
    expect(target.querySelectorAll('.group-head')).toHaveLength(40);

    for (const built of [25, 50, 100]) {
      near(rest('g7'));
      expect(rows('g7')).toBe(built);
    }
    expect(rest('g7')).toBeNull();
    expect(target.querySelector('[data-group="g7"] .more')?.textContent).toContain('Show 20 more of 20');

    // The server echoes the account's preferences after every change to a view.
    board.me = { ...board.me!, prefs: { ...board.prefs } };
    flushSync();
    expect(rows('g7')).toBe(100);

    // A group with nothing left to build does not lose its last row to one added on top.
    props.groups = [groups[0], { ...groups[1], items: items('g1', 25) }];
    flushSync();
    near(rest('g1'));
    near(rest('g1'));
    props.groups = [groups[0], { ...groups[1], items: [...items('new', 1), ...items('g1', 25)] }];
    flushSync();
    expect(rows('g1')).toBe(26);
  } finally {
    void unmount(app);
    target.remove();
  }
});

it('holds the place of rows as tall as the first built ones, measured once until the board starts over', () => {
  const target = document.body.appendChild(document.createElement('div'));
  let tall = 73;
  // Rows lie one under the other, each `tall` high.
  const spy = vi.spyOn(Element.prototype, 'getBoundingClientRect').mockImplementation(function (this: Element) {
    const group = this.closest('[data-group]');
    const at = group ? [...group.querySelectorAll('[data-item], [data-rest]')].indexOf(this) : 0;
    return { top: at * tall, bottom: (at + 1) * tall, height: tall } as DOMRect;
  });
  const groups: Group[] = ['a', 'b', 'c'].map((key) => ({ key, title: key, items: items(key, 60), drop: null }));
  const app = mount(ListLayout, { target, props: { groups, config: { ...defaultConfig({ kind: 'list', id: 'L1' }), layout: 'list', group_by: 'tag' }, wide: false } });
  const rest = (key: string) => target.querySelector<HTMLElement>(`[data-group="${key}"] [data-rest]`)!;
  const scope = board.everythingScope;
  try {
    flushSync();
    expect([rest('a').style.height, rest('c').style.height]).toEqual([`${35 * 73}px`, `${60 * 73}px`]);
    // Another group's rows are taller: what is held elsewhere stays.
    tall = 120;
    near(rest('b'));
    expect([rest('b').style.height, rest('c').style.height]).toEqual([`${35 * 73}px`, `${60 * 73}px`]);
    board.everythingScope = scope === 'all' ? 'mine' : 'all';
    flushSync();
    expect(rest('c').style.height).toBe(`${60 * 120}px`);
  } finally {
    board.everythingScope = scope;
    spy.mockRestore();
    void unmount(app);
    target.remove();
  }
});
