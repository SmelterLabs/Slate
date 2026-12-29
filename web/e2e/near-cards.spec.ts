// Only the cards near the screen are built (lib/near.svelte.ts). What must not change: counts, the
// order j walks in, "Show on board", dragging by mouse and by finger, and where the page is scrolled.
import { expect, test, type Page } from '@playwright/test';
import { api, seed, signedIn, streamLive } from './support';

const LONG = 30; // the first column: more than the 25 cards a column shows before "Show more"
const OTHERS = 13;
const EACH = 12;
const tag = (n: number) => `near-${String(n).padStart(2, '0')}`;
const LAST = tag(OTHERS);

let sectionId = '';
let listId = '';
const items: { id: string; tag: string }[] = [];
const views: Record<string, string> = {};

test.beforeAll(async () => {
  sectionId = (await api<{ id: string }>('POST', '/sections', { name: `Near ${Date.now()}`, audience: 'work' })).id;
  listId = (
    await api<{ id: string }>('POST', '/lists', {
      section_id: sectionId,
      name: 'Near',
      statuses: [
        { name: 'To do', kind: 'open' },
        { name: 'Waiting for the supplier', kind: 'active' },
        { name: 'Done', kind: 'done' },
      ],
    })
  ).id;
  const plan = Array.from({ length: OTHERS + 1 }, (_, g) => Array.from({ length: g ? EACH : LONG }, () => tag(g))).flat();
  for (const [i, t] of plan.entries()) {
    // On a phone a long title takes more lines: every second group is taller, and the first is mixed.
    const long = t === tag(0) ? i % 5 > 2 : Number(t.slice(-2)) % 2 === 0;
    const title = `Near ${i}${long ? ' with a title that takes more than one line on a phone' : ''}`;
    items.push({ id: (await api<{ id: string }>('POST', '/items', { list_id: listId, title, tags: [t] })).id, tag: t });
  }
  // Only the very last task has the long status.
  await api('PATCH', `/items/${items.at(-1)!.id}`, { status: 'Waiting for the supplier' });
  for (const layout of ['Board', 'List', 'Table']) {
    const config = { layout: layout.toLowerCase(), group_by: 'tag', sort: [{ field: 'manual', dir: 'asc' }] };
    views[layout] = (await api<{ id: string }>('POST', '/views', { name: layout, scope_kind: 'list', scope_id: listId, shared: false, config })).id;
  }
});
test.afterAll(() => api('PATCH', `/sections/${sectionId}`, { archived: true }));

const cards = (page: Page) => page.locator('main :is(.card, .row, .t-row)[data-item]');
const group = (page: Page, key: string) => page.locator(`main [data-group="${key}"]`);
const built = (page: Page, key: string) => group(page, key).locator(':is(.card, .row, .t-row)[data-item]');
/** The list grouped by tag: fourteen columns or groups, 186 tasks. */
async function open(page: Page, layout = 'Board') {
  await signedIn(page, `/#/list/${listId}/v/${views[layout]}`, { ready: true });
  await expect(group(page, LAST).locator('.count')).toHaveText(String(EACH));
  await expect(built(page, tag(0)).first()).toBeVisible();
}

/** A browser without scroll anchoring (Safari 26 and older): it neither holds the page nor says it can. */
const withoutAnchoring = (page: Page) =>
  page.addInitScript(() => {
    const supports = CSS.supports.bind(CSS) as (...a: string[]) => boolean;
    CSS.supports = (...a: string[]) => a[0] !== 'overflow-anchor' && supports(...a);
    addEventListener('DOMContentLoaded', () => {
      document.head.append(Object.assign(document.createElement('style'), { textContent: '* { overflow-anchor: none !important; }' }));
    });
  });
const toTheEnd = (page: Page) =>
  expect(async () => {
    await page.locator('main').evaluate((el) => (el.scrollTop = el.scrollHeight));
    await expect(built(page, LAST)).toHaveCount(EACH, { timeout: 250 });
  }).toPass();

test('the board builds the columns near the screen, and a column seen once stays', async ({ page }) => {
  await open(page);
  await streamLive(page);
  expect(await cards(page).count()).toBeLessThan(90);
  await expect(built(page, LAST)).toHaveCount(0);
  await expect(group(page, tag(0)).locator('.count')).toHaveText(String(LONG));

  // A change to a column nobody has looked at shows in its count.
  const extra = await api<{ id: string }>('POST', '/items', { list_id: listId, title: 'Near live', tags: [LAST] });
  await expect(group(page, LAST).locator('.count')).toHaveText(String(EACH + 1));
  await expect(built(page, LAST)).toHaveCount(0);
  await api('DELETE', `/items/${extra.id}`);
  await expect(group(page, LAST).locator('.count')).toHaveText(String(EACH));

  // Down the first column: up to its 25, then "Show more", with the place kept.
  const column = group(page, tag(0)).locator('.cards');
  await expect(async () => {
    await column.evaluate((el) => (el.scrollTop = el.scrollHeight));
    await expect(built(page, tag(0))).toHaveCount(25, { timeout: 250 });
  }).toPass();
  const top = await column.evaluate((el) => el.scrollTop);
  await group(page, tag(0)).getByRole('button', { name: 'Show 5 more of 5' }).click();
  await expect(built(page, tag(0))).toHaveCount(LONG);
  expect(await column.evaluate((el) => el.scrollTop)).toBe(top);

  await group(page, LAST).evaluate((el) => el.scrollIntoView({ inline: 'end' }));
  await expect(built(page, LAST).first()).toBeInViewport();
  await page.locator('.kanban').evaluate((el) => (el.scrollLeft = 0));
  await expect(built(page, tag(0)).first()).toBeAttached();
  expect(await built(page, LAST).count()).toBeGreaterThan(0);
  expect(await column.evaluate((el) => el.scrollTop)).toBe(top);
});

for (const layout of ['List', 'Table']) {
  test(`the ${layout} layout builds the groups near the screen, down to its end`, async ({ page }) => {
    await open(page, layout);
    expect(await cards(page).count()).toBeLessThan(90);
    await expect(built(page, LAST)).toHaveCount(0);
    const height = () => page.locator('main').evaluate((el) => el.scrollHeight);
    const before = await height();
    // The Table's columns fit every row from the start, so they stay put on the way down.
    const columns = () => page.locator('main thead th').evaluateAll((ths) => ths.map((th) => th.getBoundingClientRect().left));
    const lefts = await columns();
    await expect(async () => {
      await page.locator('main').evaluate((el) => (el.scrollTop = el.scrollHeight));
      await expect(built(page, LAST)).toHaveCount(EACH, { timeout: 250 });
    }).toPass();
    // The place held for unbuilt rows was about right, so the scrollbar does not jump.
    expect(Math.abs((await height()) - before) / before).toBeLessThan(0.15);
    for (const [i, left] of (await columns()).entries()) expect(Math.abs(left - lefts[i])).toBeLessThan(3);
  });
}

test('j walks every card in order, built yet or not', async ({ page }) => {
  await page.setViewportSize({ width: 1100, height: 420 });
  await open(page);
  const order = [...items.filter((i) => i.tag === tag(0)).slice(0, 25), ...items.filter((i) => i.tag !== tag(0))].slice(0, 60);
  await page.mouse.move(0, 0); // a card under the pointer would be where j starts
  // All in one go: no frame is painted in between, so nothing has come near the screen by itself.
  const seen = await page.evaluate((n) => {
    const at: (string | undefined)[] = [];
    for (let i = 0; i < n; i++) {
      window.dispatchEvent(new KeyboardEvent('keydown', { key: 'j', bubbles: true }));
      at.push(document.querySelector<HTMLElement>('main .kb-focus')?.dataset.item);
    }
    return at;
  }, order.length);
  expect(seen).toEqual(order.map((i) => i.id));
});

for (const layout of ['Board', 'List', 'Table']) {
  test(`"Show on board" reaches a card in a group not built yet: ${layout}`, async ({ page }) => {
    const target = items.at({ Board: -1, List: -2, Table: -3 }[layout]!)!;
    await api('POST', `/items/${target.id}/comments`, { body_md: 'Which colour?', assignee: 'alex' }, seed().agent);
    await open(page, layout);
    const card = page.locator(`main :is(.card, .row, .t-row)[data-item="${target.id}"]`);
    await expect(card).toHaveCount(0);
    await page.locator('.nb-pill').click();
    await page.locator(`.nb-pop [data-item="${target.id}"] [data-show-on-board]`).click();
    await expect(card).toBeFocused();
    await expect(card).toBeInViewport({ ratio: 0.5 });
  });
}

test('"Show on board" reaches a card a screen or two up, past rows not built yet, without scroll anchoring', async ({ page }) => {
  await page.setViewportSize({ width: 1000, height: 720 });
  const target = items.find((i) => i.tag === tag(OTHERS - 2))!; // the first of its group: the rest are in between
  await api('POST', `/items/${target.id}/comments`, { body_md: 'Which size?', assignee: 'alex' }, seed().agent);
  await withoutAnchoring(page);
  await open(page, 'List');
  // Taller than the place held for them, so building them on the way moves the page.
  await page.addStyleTag({ content: `[data-group="${target.tag}"] .row { min-height: 60px; }` });
  await toTheEnd(page);
  const card = page.locator(`main .row[data-item="${target.id}"]`);
  await expect(card).toHaveCount(0);
  await page.locator('.nb-pill').click();
  await page.locator(`.nb-pop [data-item="${target.id}"] [data-show-on-board]`).click();
  await expect(card).toBeFocused();
  await expect(card).toBeInViewport({ ratio: 0.5 });
});

const middle = async (page: Page, id: string) => {
  const box = (await page.locator(`.card[data-item="${id}"]`).boundingBox())!;
  return { x: box.x + box.width / 2, y: box.y + box.height / 2 };
};
const tagsOf = async (id: string) => (await api<{ tags: string[] }>('GET', `/items/${id}`)).tags;

test('by mouse: a card dropped on a column the board had not built', async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 720 });
  await open(page);
  const from = await middle(page, items[1].id);
  await page.mouse.move(from.x, from.y);
  await page.mouse.down();
  await page.mouse.move(from.x + 20, from.y + 10, { steps: 4 });
  await group(page, LAST).evaluate((el) => el.scrollIntoView({ inline: 'end' }));
  const to = (await group(page, LAST).boundingBox())!;
  await page.mouse.move(to.x + to.width / 2, to.y + 120, { steps: 8 });
  await expect(group(page, LAST)).toHaveClass(/over/);
  await page.mouse.up();
  await expect.poll(() => tagsOf(items[1].id)).toEqual([LAST]);
  await expect(page.locator(`.card[data-item="${items[1].id}"]`)).toBeVisible();
  await api('PATCH', `/items/${items[1].id}`, { tags: [tag(0)] });
});

test.describe('on a phone', () => {
  test.use({ viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true });

  for (const layout of ['List', 'Table']) {
    for (const anchoring of [true, false]) {
      test(`the ${layout} holds still while reading up, ${anchoring ? 'with' : 'without'} the browser's scroll anchoring`, async ({ page }) => {
        if (!anchoring) await withoutAnchoring(page);
        await open(page, layout);
        await streamLive(page);
        const main = page.locator('main');
        const before = await main.evaluate((el) => el.scrollHeight);
        await toTheEnd(page);

        // Up a third of a screen at a time, following a row that stays in view, while others work.
        const moved: number[] = [];
        for (let i = 0; (await main.evaluate((el) => el.scrollTop)) > 0; i++) {
          if (i % 4 === 0) await api('PATCH', `/items/${items[(i * 7) % items.length].id}`, { priority: (i / 4) % 2 ? 'high' : 'low' });
          moved.push(
            await main.evaluate(async (el) => {
              const row = [...el.querySelectorAll('[data-item]')].find((r) => r.getBoundingClientRect().top > innerHeight * 0.25)!;
              const step = Math.min(el.scrollTop, Math.round(innerHeight / 3));
              const top = row.getBoundingClientRect().top;
              el.scrollTop -= step;
              for (let frame = 0; frame < 6; frame++) await new Promise(requestAnimationFrame);
              return Math.round(row.getBoundingClientRect().top - top - step);
            }),
          );
        }
        expect(moved.length).toBeGreaterThan(20);
        expect(moved.filter((px) => Math.abs(px) > 2)).toEqual([]);
        // The place held was about right from the start, so the scrollbar was too.
        const after = await main.evaluate((el) => el.scrollHeight);
        expect(Math.abs(after - before) / after).toBeLessThan(0.15);
      });
    }
  }

  test('one screen of cards at first; a finger drags a card along to columns built on the way', async ({ page }) => {
    await open(page);
    expect(await cards(page).count()).toBeLessThan(45);
    await expect(built(page, tag(6))).toHaveCount(0);

    const from = await middle(page, items[2].id);
    const cdp = await page.context().newCDPSession(page);
    const touch = (type: 'touchStart' | 'touchMove' | 'touchEnd', x?: number) =>
      cdp.send('Input.dispatchTouchEvent', { type, touchPoints: x === undefined ? [] : [{ x, y: from.y }] });
    await touch('touchStart', from.x);
    await expect(page.locator('.touch-lifted')).toHaveCount(1);
    await touch('touchMove', from.x + 60);
    await touch('touchMove', 386); // held at the edge, the board scrolls along
    await expect.poll(async () => ((await group(page, tag(6)).boundingBox())?.x ?? 999) < 150, { timeout: 15_000 }).toBe(true);
    await touch('touchMove', 195);
    await expect(page.locator('.column.over')).toHaveCount(1);
    const over = (await page.locator('.column.over').getAttribute('data-group'))!;
    expect(await built(page, over).count()).toBeGreaterThan(0);
    await touch('touchEnd');
    await expect.poll(() => tagsOf(items[2].id)).toEqual([over]);
    await api('PATCH', `/items/${items[2].id}`, { tags: [tag(0)] });
  });
});
