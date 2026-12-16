// @vitest-environment happy-dom
// Section colours on cards and rows (docs/design-system.md "Section colour"): which pages mix
// sections, and where a card then shows its section's wash and pill.
import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { mount, unmount } from 'svelte';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { LIST, item } from '../lib/fixtures';
import type { Section } from '../lib/types';
import { defaultConfig } from '../lib/views';

vi.mock('../lib/api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../lib/api')>();
  return {
    ...actual,
    api: vi.fn(async () => undefined),
    get: vi.fn(async () => []),
    post: vi.fn(async () => ({})),
    patch: vi.fn(async () => ({})),
    put: vi.fn(async () => ({})),
  };
});

import { board } from '../lib/store.svelte';
import { pointer } from '../lib/pointer.svelte';
import Card from './Card.svelte';
import ItemRow from './ItemRow.svelte';
import TableRow from './TableRow.svelte';

const section = (id: string, name: string, color: string | null = null): Section => ({
  id, name, slug: name.toLowerCase(), audience: 'work', position: 0,
  archived_at: null, created_at: '2026-10-20T00:00:00Z', color,
});
const HOME = section('S1', 'Personal', '#e5484d');
const WORK = section('S2', 'Work', '#0090ff');
const OTHER = { ...LIST, id: 'L2', section_id: 'S2', name: 'Work list' };

beforeEach(() => {
  board.me = {
    account: { id: 'me', handle: 'alex', display_name: 'Alex', kind: 'person', role: 'owner' },
    token_id: 'T1',
    scopes: ['admin'],
    prefs: {},
  };
  board.accounts = { me: { id: 'me', handle: 'alex', display_name: 'Alex', kind: 'person' } };
  board.sections = [HOME, WORK];
  board.lists = { L1: LIST, L2: OTHER };
  board.now = new Date('2026-10-29T12:00:00Z');
  board.selection = { kind: 'everything' };
});

describe('which pages mix sections', () => {
  it('Everything does; a section page does not', () => {
    expect(board.sectionMix).not.toBeNull();
    board.selection = { kind: 'section', id: 'S1' };
    expect(board.sectionMix).toBeNull();
  });

  it('a list page only with a section the store holds switched on', () => {
    board.selection = { kind: 'list', id: 'L1' };
    expect(board.sectionMix).toBeNull();
    board.me!.prefs = { also_show: { L1: { sections: ['S_gone'] } } };
    expect(board.sectionMix).toBeNull();
    board.me!.prefs = { also_show: { L1: { sections: ['S_gone', 'S2'] } } };
    expect(board.sectionMix?.S2).toEqual({ name: 'Work', color: '#0090ff', brought: true });
    expect(board.sectionMix?.S1.brought).toBe(false);
    // Another list's switches say nothing about this page.
    board.me!.prefs = { also_show: { L9: { sections: ['S2'] } } };
    expect(board.sectionMix).toBeNull();
  });
});

describe('a card on a page that mixes sections', () => {
  const show = (Component: typeof Card | typeof ItemRow, config = defaultConfig({ kind: 'everything' }), over = {}) => {
    const target = document.createElement('div');
    const app = mount(Component, { target, props: { item: item(over), config } });
    const el = target.querySelector<HTMLElement>('[data-item="I1"]')!;
    return { el, pill: el.querySelector('[data-section-pill]'), done: () => unmount(app) };
  };

  it('wears its section colour and a pill naming the section on Everything', async () => {
    for (const Component of [Card, ItemRow]) {
      const { el, pill, done } = show(Component);
      expect(el.classList.contains('section-tint')).toBe(true);
      expect(el.style.getPropertyValue('--section-color')).toBe('#e5484d');
      expect(pill?.textContent).toContain('Personal');
      expect(pill?.querySelector('.section-dot')).not.toBeNull();
      await done();
    }
  });

  it('keeps the colour but drops the pill on a section page, and shows no pill when the list field is off', async () => {
    board.selection = { kind: 'section', id: 'S1' };
    let card = show(Card);
    expect(card.el.classList.contains('section-tint')).toBe(true);
    expect(card.el.style.getPropertyValue('--section-color')).toBe('#e5484d');
    expect(card.pill).toBeNull();
    await card.done();
    // A plain list page, nothing switched on: the colour still shows.
    board.selection = { kind: 'list', id: 'L1' };
    card = show(Card, defaultConfig({ kind: 'list', id: 'L1' }));
    expect(card.el.classList.contains('section-tint')).toBe(true);
    expect(card.pill).toBeNull();
    await card.done();
    board.selection = { kind: 'everything' };
    const config = { ...defaultConfig({ kind: 'everything' }), card_fields: [] };
    card = show(Card, config);
    expect(card.el.classList.contains('section-tint')).toBe(true);
    expect(card.pill).toBeNull();
    await card.done();
  });

  it('ignores a stored colour that is not a colour', async () => {
    board.sections = [{ ...HOME, color: 'red;background:url(x)' }, WORK];
    for (const Component of [Card, ItemRow]) {
      const { el, pill, done } = show(Component);
      expect(el.classList.contains('section-tint')).toBe(false);
      expect(el.getAttribute('style') ?? '').not.toContain('url');
      expect(pill).toBeNull();
      await done();
    }
  });

  it('on a list page, a card brought in from another section always shows its pill, colour or not', async () => {
    board.selection = { kind: 'list', id: 'L1' };
    board.me!.prefs = { also_show: { L1: { sections: ['S2'] } } };
    board.sections = [HOME, { ...WORK, color: null }];
    const config = defaultConfig({ kind: 'list', id: 'L1' });
    for (const Component of [Card, ItemRow]) {
      const own = show(Component, config);
      expect(own.pill).toBeNull();
      expect(own.el.classList.contains('section-tint')).toBe(true);
      await own.done();
      const brought = show(Component, config, { list_id: 'L2' });
      expect(brought.pill?.textContent).toContain('Work');
      expect(brought.pill?.querySelector('.section-dot')).toBeNull();
      expect(brought.el.classList.contains('section-tint')).toBe(false);
      await brought.done();
    }
  });

  it('paints a flat translucent tint across the card with no gradient', () => {
    const css = readFileSync(join(__dirname, '..', 'board.css'), 'utf8').replace(/\/\*[\s\S]*?\*\//g, '');
    const rules = [...css.matchAll(/([^{}]+section-tint[^{}]*)\{([^}]*)\}/g)];
    expect(rules.length).toBeGreaterThan(0);
    for (const [, , decls] of rules) {
      expect(decls).not.toMatch(/gradient\s*\(/i);
    }
    expect(rules[0][2]).toMatch(/color-mix\s*\(\s*in srgb,\s*var\(--section-color\)/);
  });
});

describe('touch (hover: none) immediate CardMenu arming', () => {
  const setNoHover = (matches: boolean) => {
    vi.stubGlobal(
      'matchMedia',
      vi.fn(() => ({
        matches,
        media: '(hover: none)',
        addEventListener: vi.fn(),
        removeEventListener: vi.fn(),
      })),
    );
    pointer.sync();
  };

  it('mounts CardMenu immediately on initial render for Card, ItemRow, and TableRow when hover: none', async () => {
    setNoHover(true);
    try {
      const config = defaultConfig({ kind: 'list', id: 'L1' });

      const cardTarget = document.createElement('div');
      const cardApp = mount(Card, { target: cardTarget, props: { item: item(), config } });
      expect(cardTarget.querySelector('button.card-more')).not.toBeNull();
      expect(cardTarget.querySelector('.card-more-slot')).toBeNull();
      await unmount(cardApp);

      const rowTarget = document.createElement('div');
      const rowApp = mount(ItemRow, { target: rowTarget, props: { item: item(), config } });
      expect(rowTarget.querySelector('button.card-more')).not.toBeNull();
      await unmount(rowApp);

      const table = document.createElement('table');
      const tbody = document.createElement('tbody');
      table.appendChild(tbody);
      const tableApp = mount(TableRow, { target: tbody, props: { item: item(), columns: [] } });
      expect(tbody.querySelector('button.card-more')).not.toBeNull();
      await unmount(tableApp);
    } finally {
      vi.unstubAllGlobals();
      pointer.sync();
    }
  });

  it('defers CardMenu until hover/focus when hover is available', async () => {
    setNoHover(false);
    try {
      const config = defaultConfig({ kind: 'list', id: 'L1' });

      const cardTarget = document.createElement('div');
      const cardApp = mount(Card, { target: cardTarget, props: { item: item(), config } });
      expect(cardTarget.querySelector('button.card-more')).toBeNull();
      expect(cardTarget.querySelector('.card-more-slot')).not.toBeNull();
      await unmount(cardApp);

      const rowTarget = document.createElement('div');
      const rowApp = mount(ItemRow, { target: rowTarget, props: { item: item(), config } });
      expect(rowTarget.querySelector('button.card-more')).toBeNull();
      await unmount(rowApp);

      const table = document.createElement('table');
      const tbody = document.createElement('tbody');
      table.appendChild(tbody);
      const tableApp = mount(TableRow, { target: tbody, props: { item: item(), columns: [] } });
      expect(tbody.querySelector('button.card-more')).toBeNull();
      await unmount(tableApp);
    } finally {
      vi.unstubAllGlobals();
      pointer.sync();
    }
  });
});

describe('prioritized card status slot', () => {
  const renderCard = (over: Partial<ReturnType<typeof item>>) => {
    const target = document.createElement('div');
    const app = mount(Card, { target, props: { item: item(over), config: defaultConfig({ kind: 'list', id: 'L1' }) } });
    return { target, done: () => unmount(app) };
  };

  it('prioritizes Needs you/Ask over Agent, Parked, and StandingLine', async () => {
    const { target, done } = renderCard({
      waiting_on_account_id: 'me',
      open_asks: ['me'],
      agent: { state: 'working', note: 'Running', at: '2026-10-29T11:00:00Z', by: 'A1' },
      parked_until: '2026-11-10',
      parked_note: 'vendor',
      standing: { line: 'Standing text', by_id: 'A1', at: '2026-10-29T11:00:00Z', move_id: 'me' },
    });
    const slot = target.querySelector('[data-status-slot]');
    expect(slot?.getAttribute('data-status-slot')).toBe('needs');
    expect(slot?.querySelector('[data-asks="1"]')).not.toBeNull();
    expect(target.querySelector('.card-agent')).toBeNull();
    expect(target.querySelector('[data-parked]')).toBeNull();
    expect(target.querySelector('.card-standing')).toBeNull();
    await done();
  });

  it('prioritizes Agent over Parked and StandingLine when nothing needs the viewer', async () => {
    const { target, done } = renderCard({
      agent: { state: 'working', note: 'Drafting', at: '2026-10-29T11:00:00Z', by: 'A1' },
      parked_until: '2026-11-10',
      parked_note: 'vendor',
      standing: { line: 'Standing text', by_id: 'A1', at: '2026-10-29T11:00:00Z', move_id: 'A1' },
    });
    const slot = target.querySelector('[data-status-slot]');
    expect(slot?.getAttribute('data-status-slot')).toBe('agent');
    expect(slot?.querySelector('.card-agent')).not.toBeNull();
    expect(target.querySelector('[data-parked]')).toBeNull();
    expect(target.querySelector('.card-standing')).toBeNull();
    await done();
  });

  it('prioritizes Parked over StandingLine and falls back to StandingLine alone', async () => {
    const parked = renderCard({
      parked_until: '2026-11-10',
      parked_note: 'vendor',
      standing: { line: 'Standing text', by_id: 'A1', at: '2026-10-29T11:00:00Z', move_id: null },
    });
    expect(parked.target.querySelector('[data-status-slot]')?.getAttribute('data-status-slot')).toBe('parked');
    expect(parked.target.querySelector('.card-standing')).toBeNull();
    await parked.done();

    const standingOnly = renderCard({
      standing: { line: 'Ready for review', by_id: 'A1', at: '2026-10-29T11:00:00Z', move_id: null },
    });
    expect(standingOnly.target.querySelector('[data-status-slot]')?.getAttribute('data-status-slot')).toBe('standing');
    expect(standingOnly.target.querySelector('.card-standing')).not.toBeNull();
    await standingOnly.done();
  });
});

