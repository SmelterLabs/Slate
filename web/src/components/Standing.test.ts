// @vitest-environment happy-dom
import { mount, unmount } from 'svelte';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { LIST, item } from '../lib/fixtures';
import type { Item } from '../lib/types';
import { defaultConfig } from '../lib/views';

const CFG = defaultConfig({ kind: 'list', id: 'L1' });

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
import Card from './Card.svelte';
import ItemRow from './ItemRow.svelte';
import TableRow from './TableRow.svelte';

beforeEach(() => {
  board.me = {
    account: { id: 'me', handle: 'alex', display_name: 'Alex', kind: 'person', role: 'owner' },
    token_id: 'T1',
    scopes: ['admin'],
    prefs: {},
  };
  board.accounts = {
    me: { id: 'me', handle: 'alex', display_name: 'Alex', kind: 'person' },
    sc: { id: 'sc', handle: 'my-agent', display_name: 'My Agent', kind: 'agent' },
  };
  board.lists = { L1: LIST };
  board.now = new Date('2026-10-29T12:00:00Z');
  board.runRequested = {};
});

describe('Standing line and stalled mark on Card, ItemRow, and TableRow', () => {
  const standing = {
    line: 'Sent the invoice. Nothing needed from you.',
    by_id: 'sc',
    at: '2026-10-29T11:00:00Z',
    move_id: 'me',
  };

  it('keeps the agent note in review tooltips on the card, list and table', async () => {
    const review = item({
      standing,
      agent: { state: 'review', by: 'sc', at: standing.at, note: 'The report is ready.' },
    });
    const card = document.createElement('div');
    const list = document.createElement('div');
    const table = document.createElement('tbody');
    const apps = [
      mount(Card, { target: card, props: { item: review, config: CFG } }),
      mount(ItemRow, { target: list, props: { item: review, config: CFG } }),
      mount(TableRow, { target: table, props: { item: review, columns: [] } }),
    ];
    try {
      for (const target of [card, list, table]) {
        const tip = target.querySelector('.agent-badge')?.getAttribute('title');
        expect(tip).toContain(review.agent!.note);
        expect(tip).not.toContain(standing.line);
      }
    } finally {
      await Promise.all(apps.map((app) => unmount(app)));
    }
  });

  it.each([
    ['me', ['me'], 'Needs you · 3 questions', 'Waiting on Alex'],
    ['me', ['me', 'me'], 'Needs you · 4 questions', 'Waiting on Alex'],
    ['other', ['me', 'other'], 'Needs you', 'Asked of you'],
  ])('counts open questions on a card waiting on %s with asks for %j', async (waiter, openAsks, text, why) => {
    const target = document.createElement('div');
    const cardItem = item({
      standing: { ...standing, line: '3 questions: Send the invoice?' },
      waiting_on_account_id: waiter,
      open_asks: openAsks,
      ask: {
        comment_id: 'C1', by_id: 'sc', at: standing.at,
        question: '3 questions: Send the invoice?', options: [],
        questions: [
          { question: 'Send the invoice?', options: ['Yes', 'No'] },
          { question: 'Which account?', options: [] },
          { question: 'Who signs?', options: [] },
        ],
      },
    });
    const app = mount(Card, { target, props: { item: cardItem, config: CFG } });
    try {
      const label = target.querySelector('[data-needs-you]');
      expect(label?.textContent?.replace(/\u00a0/g, ' ')).toBe(text);
      expect(label?.getAttribute('title')).toBe(why);
      if (waiter === 'me') expect(target.querySelector('[data-standing-line]')?.textContent).toBe('Send the invoice?');
    } finally {
      await unmount(app);
    }
  });

  const me = { id: 'me', handle: 'alex', display_name: 'Alex', kind: 'person' as const };
  const review = { state: 'review' as const, by: 'sc', at: standing.at, note: null };
  const blocked = { ...review, state: 'blocked' as const };
  const nobody = { ...standing, move_id: null };
  const moves: [string, Partial<Item>, string | null][] = [
    ['assigned to me, nothing needed', { assignees: [me] }, null],
    ['assigned to me, nobody named', { assignees: [me], standing: nobody }, null],
    ['waiting on me', { waiting_on_account_id: 'me' }, 'Your move'],
    ['waiting on me, parked', { waiting_on_account_id: 'me', parked_until: '2026-12-01', parked_note: 'Vendor reply' }, null],
    ['waiting on me, starts later', { waiting_on_account_id: 'me', later: true }, null],
    ['a review for me', { agent: review }, 'Your move'],
    ['a review for me, parked', { agent: review, parked_until: '2026-12-01', parked_note: 'Vendor reply' }, null],
    ['my card, its agent blocked on nobody', { assignees: [me], agent: blocked, standing: nobody }, 'Your move'],
    ["an agent's move", { standing: { ...standing, move_id: 'sc' } }, 'My Agent'],
  ];
  it.each(moves)('move mark on the card, list and table: %s', async (_name, over, mark) => {
    const it = item({ created_by: 'me', standing, ...over });
    const card = document.createElement('div');
    const list = document.createElement('div');
    const table = document.createElement('tbody');
    const apps = [
      mount(Card, { target: card, props: { item: it, config: CFG } }),
      mount(ItemRow, { target: list, props: { item: it, config: CFG } }),
      mount(TableRow, { target: table, props: { item: it, columns: [] } }),
    ];
    try {
      for (const target of [card, list, table]) {
        expect(target.querySelector('[data-standing-line]')?.textContent).toBe(standing.line);
        expect(target.querySelector('[data-standing-move]')?.textContent ?? null).toBe(mark);
      }
    } finally {
      await Promise.all(apps.map((app) => unmount(app)));
    }
  });

  it('an answered question is not counted', async () => {
    const target = document.createElement('div');
    const asked = item({
      waiting_on_account_id: 'me',
      open_asks: ['me'],
      ask: {
        comment_id: 'C1', by_id: 'sc', at: standing.at, question: '2 questions: Send it?', options: [],
        questions: [
          { question: 'Send it?', options: [], status: 'answered', answer: 'Yes' },
          { question: 'Who signs?', options: [], status: 'open' },
        ],
      },
    });
    const app = mount(Card, { target, props: { item: asked, config: CFG } });
    try {
      expect(target.querySelector('[data-needs-you]')?.textContent).toBe('Needs you');
    } finally {
      await unmount(app);
    }
  });

  const needs: [string, Partial<Item>, string | null, string?][] = [
    ['waiting on me', { waiting_on_account_id: 'me' }, 'waiting', 'Waiting on Alex'],
    ['asked of me', { open_asks: ['me'] }, 'asked', 'Asked of you'],
    ['a review for me', { agent: review }, 'review', 'Ready for review'],
    ['an agent blocked on nobody', { agent: blocked }, 'blocked', 'Agent blocked'],
    ['stalled', { stalled: true }, 'stalled', 'Stalled'],
    ['nothing asked', {}, null],
    ['waiting on someone else', { waiting_on_account_id: 'sc' }, null],
    ['asked of me, parked', { open_asks: ['me'], parked_until: '2026-12-01', parked_note: 'Vendor reply' }, null],
    ['waiting on me, in a reference list', { waiting_on_account_id: 'me', list_id: 'REF' }, null],
  ];
  it.each(needs)('ring and Needs you label on the card, list and table: %s', async (_name, over, need, why) => {
    board.lists = { L1: LIST, REF: { ...LIST, id: 'REF', reference: true } };
    const it = item({ created_by: 'me', ...over });
    const card = document.createElement('div');
    const list = document.createElement('div');
    const table = document.createElement('tbody');
    const bare = { ...CFG, card_fields: [] };
    const apps = [
      mount(Card, { target: card, props: { item: it, config: bare } }),
      mount(ItemRow, { target: list, props: { item: it, config: bare } }),
      mount(TableRow, { target: table, props: { item: it, columns: [] } }),
    ];
    try {
      for (const target of [card, list, table]) {
        const root = target.querySelector('[data-item]')!;
        expect(root.classList.contains('needs-me')).toBe(!!need);
        expect(root.getAttribute('data-need')).toBe(need);
        const labels = [...target.querySelectorAll('[data-needs-you]')];
        expect(labels.map((l) => [l.textContent, l.getAttribute('title')])).toEqual(need ? [['Needs you', why]] : []);
      }
    } finally {
      await Promise.all(apps.map((app) => unmount(app)));
    }
  });

  it('Card shows standing line with full text on title, Your move / account name / nothing, and neutral Stalled with Run now', async () => {
    const target = document.createElement('div');
    const cardItem = item({
      id: 'I1',
      title: 'Invoice client',
      due_at: '2026-10-28T10:00:00Z',
      waiting_on_account_id: 'me',
      assignees: [{ id: 'sc', handle: 'my-agent', display_name: 'My Agent', kind: 'agent' }],
      standing,
      stalled: true,
    });
    const app = mount(Card, { target, props: { item: cardItem, config: CFG } });

    const line = target.querySelector<HTMLElement>('[data-standing-line]');
    expect(line?.textContent?.trim()).toBe(standing.line);
    expect(line?.getAttribute('title')).toBe(standing.line);
    expect(target.querySelector('[data-standing-move]')?.textContent?.trim()).toBe('Your move');

    const stalled = target.querySelector('[data-stalled]');
    expect(stalled?.textContent).toContain('Stalled');
    const runBtn = stalled?.querySelector<HTMLButtonElement>('[data-stalled-run] button.run-now');
    expect(runBtn?.textContent).toContain('Run now');
    await unmount(app);

    // Other account's move shows their name; null move_id shows no move mark.
    const t2 = document.createElement('div');
    const app2 = mount(Card, {
      target: t2,
      props: { item: item({ standing: { ...standing, move_id: 'sc' } }), config: CFG },
    });
    expect(t2.querySelector('[data-standing-move]')?.textContent?.trim()).toBe('My Agent');
    await unmount(app2);

    const t3 = document.createElement('div');
    const app3 = mount(Card, {
      target: t3,
      props: { item: item({ standing: { ...standing, move_id: null } }), config: CFG },
    });
    expect(t3.querySelector('[data-standing-move]')).toBeNull();
    await unmount(app3);
  });

  it('ItemRow shows standing line under title and Stalled mark with Run now', async () => {
    const target = document.createElement('div');
    const rowItem = item({
      id: 'I2',
      title: 'Prepare report',
      waiting_on_account_id: 'me',
      assignees: [{ id: 'sc', handle: 'my-agent', display_name: 'My Agent', kind: 'agent' }],
      standing,
      stalled: true,
    });
    const app = mount(ItemRow, { target, props: { item: rowItem, config: CFG } });
    expect(target.querySelector('[data-standing-line]')?.textContent?.trim()).toBe(standing.line);
    expect(target.querySelector('[data-standing-move]')?.textContent?.trim()).toBe('Your move');
    expect(target.querySelector('[data-stalled]')?.textContent).toContain('Stalled');
    expect(target.querySelector('[data-stalled-run]')?.textContent).toContain('Run now');
    await unmount(app);
  });

  it('TableRow shows standing line inside the title cell (no new column) and Stalled mark with Run now', async () => {
    const table = document.createElement('table');
    const tbody = document.createElement('tbody');
    table.appendChild(tbody);
    const tableItem = item({
      id: 'I3',
      title: 'Check draft',
      waiting_on_account_id: 'me',
      assignees: [{ id: 'sc', handle: 'my-agent', display_name: 'My Agent', kind: 'agent' }],
      standing,
      stalled: true,
    });
    const app = mount(TableRow, { target: tbody, props: { item: tableItem, columns: [{ key: 'status', kind: 'status', label: 'Status', sort: null }] } });
    expect(tbody.querySelectorAll('td')).toHaveLength(2); // title cell + 1 column, no extra standing column
    const titleCell = tbody.querySelector('td.t-title');
    expect(titleCell?.querySelector('[data-standing-line]')?.textContent?.trim()).toBe(standing.line);
    expect(titleCell?.querySelector('[data-standing-move]')?.textContent?.trim()).toBe('Your move');
    expect(titleCell?.querySelector('[data-stalled]')?.textContent).toContain('Stalled');
    expect(titleCell?.querySelector('[data-stalled-run]')?.textContent).toContain('Run now');
    await unmount(app);
  });
});
