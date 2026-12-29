// "Show on board" on a Needs you row: it finds the card where it sits, scrolls to it, lights it and
// gives it the keyboard, without opening the task or changing the saved view.
import { expect, test, type Page } from '@playwright/test';
import { api, screenshots, seed, signedIn, watchFor } from './support';

const shot = screenshots('SHOW_ON_BOARD_SHOTS');
const LONG = 32; // more cards than a column renders at first

const newList = async (name: string) => {
  const { id: section_id } = await api<{ id: string }>('POST', '/sections', { name, audience: 'work' });
  const { id, statuses } = await api<{ id: string; statuses: { id: string; name: string; kind: string }[] }>(
    'POST', '/lists', { section_id, name: `${name} list` });
  return { id, section_id, statuses, done: () => api('PATCH', `/sections/${section_id}`, { archived: true }) };
};
/** A list whose last column is long, with the card that needs Alex at its very end. */
const longList = async (name: string) => {
  const list = await newList(name);
  const column = list.statuses.filter((s) => s.kind !== 'done').at(-1)!;
  const status = column.name;
  await Promise.all(Array.from({ length: LONG }, (_, i) =>
    api('POST', '/items', { list_id: list.id, status, title: `Filler ${i + 1}` })));
  const card = await api<{ id: string }>('POST', '/items', { list_id: list.id, status, title: `${name}: choose the paint` });
  await ask(card.id);
  return { ...list, card: card.id, column: column.name };
};
const ask = (id: string) =>
  api('POST', `/items/${id}/comments`, { body_md: 'Which colour?', assignee: 'alex' }, seed().agent);

const card = (page: Page, id: string) => page.locator(`:is(.card, .row, .t-row)[data-item="${id}"]`);
const show = async (page: Page, id: string) => {
  await page.locator('.nb-pill').click();
  await page.locator(`.nb-pop [data-item="${id}"] [data-show-on-board]`).click();
};
/** Do `act`, which shows the card on its board: lit for a moment, in view, focused. */
const shown = async (page: Page, id: string, act: () => Promise<unknown> = () => show(page, id)) => {
  const lit = await watchFor(page.locator('body'), { selector: `[data-item="${id}"].located` });
  await act();
  await lit();
  await expect(card(page, id)).toBeFocused();
  // Its whole height: a Table row can be wider than the window.
  await expect.poll(() => card(page, id).evaluate((el) => {
    const [r, box] = [el.getBoundingClientRect(), el.closest('.cards')?.getBoundingClientRect()];
    return r.top >= (box?.top ?? 0) - 1 && r.bottom <= Math.min(box?.bottom ?? innerHeight, innerHeight) + 1;
  })).toBe(true);
  await expect(card(page, id)).toBeInViewport({ ratio: 0.5 });
  await expect(page.locator('.nb-pop')).toHaveCount(0);
  await expect(page.locator('.modal')).toHaveCount(0);
  expect(page.url()).not.toContain('task=');
};

test('an off-screen card on this page: Board, List and Table scroll to it and light it', async ({ page }) => {
  const list = await longList('Off-screen');
  await page.setViewportSize({ width: 900, height: 620 });
  await signedIn(page, `/#/list/${list.id}`, { ready: true });
  for (const view of ['Board', 'List', 'Table']) {
    await page.getByRole('button', { name: view, exact: true }).click();
    await expect(page.locator(':is(.card, .row, .t-row)[data-item]').first()).toBeAttached();
    await expect(card(page, list.card)).not.toBeInViewport();
    const url = page.url();
    if (view === 'Board') {
      await page.locator('.nb-pill').click();
      await shot(page, 'panel');
      await page.keyboard.press('Escape');
    }
    await shown(page, list.card);
    expect(page.url()).toBe(url);
    await shot(page, `shown-${view.toLowerCase()}`);
    await expect(card(page, list.card)).not.toHaveClass(/located/);
  }
  await list.done();
});

test('a section page that shows the card keeps its place', async ({ page }) => {
  const list = await longList('Same page');
  await signedIn(page, `/#/section/${list.section_id}`, { ready: true });
  await expect(page.locator('.card').first()).toBeVisible();
  const url = page.url();
  await shown(page, list.card);
  expect(page.url()).toBe(url);
  await list.done();
});

test('a card on another list: goes to its own list, from a list and from My Work', async ({ page }) => {
  const [list, other] = [await longList('Far away'), await newList('Elsewhere')];
  await signedIn(page, `/#/list/${other.id}`, { ready: true });
  await shown(page, list.card);
  await expect(page).toHaveURL(new RegExp(`#/list/${list.id}`));

  await page.goto('/#/home');
  await shown(page, list.card, () => page.locator(`.needs [data-item="${list.card}"] [data-show-on-board]`).press('Enter'));
  await expect(page).toHaveURL(new RegExp(`#/list/${list.id}`));
  await list.done();
  await other.done();
});

test('a collapsed column opens for this visit, and the account keeps its fold', async ({ page }) => {
  const list = await longList('Folded');
  await signedIn(page, `/#/list/${list.id}`, { ready: true });
  const column = page.locator('.column', { has: page.locator('.column-head', { hasText: new RegExp(list.column, 'i') }) });
  const saved = page.waitForResponse((r) => r.url().endsWith('/me/prefs') && r.request().method() === 'PATCH');
  await column.getByTitle('Column options').click();
  await page.getByRole('button', { name: 'Collapse column' }).click();
  await saved;
  const strip = page.locator(`.column-strip[title="Show ${list.column}"]`);
  await expect(strip).toBeVisible();
  const folds = async () => (await api<{ prefs: { collapsed?: object } }>('GET', '/me')).prefs.collapsed;
  const before = await folds();
  expect(before).toBeTruthy();
  await shown(page, list.card);
  expect(await folds()).toEqual(before);
  await page.reload();
  await expect(strip).toBeVisible();
  await list.done();
});

test('a card the filters hide: says so, moves nothing and keeps the view', async ({ page }) => {
  const list = await longList('Filtered');
  const view = await api<{ id: string }>('POST', '/views', {
    name: 'High only', scope_kind: 'list', scope_id: list.id, shared: false,
    config: { filter: { op: 'and', rules: [{ field: 'priority', cmp: 'is', value: ['high'] }] } },
  });
  await signedIn(page, `/#/list/${list.id}/v/${view.id}`, { ready: true });
  await expect(page.locator('.filter-chip')).toHaveCount(1);
  const url = page.url();
  await show(page, list.card);
  await expect(page.locator('.toast')).toContainText('The current filters hide “Filtered: choose the paint”');
  await shot(page, 'hidden');
  expect(page.url()).toBe(url);
  await expect(page.locator('.filter-chip')).toHaveCount(1);
  await expect(page.locator('.modal')).toHaveCount(0);
  await list.done();
});

test('reduced motion: a still highlight and no animated scroll', async ({ page }) => {
  const list = await longList('Still');
  await page.emulateMedia({ reducedMotion: 'reduce' });
  await signedIn(page, `/#/list/${list.id}`, { ready: true });
  await page.evaluate(() => {
    const real = Element.prototype.scrollIntoView;
    Element.prototype.scrollIntoView = function (o) {
      (window as any).scrolled = (o as ScrollIntoViewOptions).behavior;
      real.call(this, o);
    };
  });
  await shown(page, list.card);
  expect(await page.evaluate(() => (window as any).scrolled)).toBe('auto');
  expect(await card(page, list.card).evaluate((el) => parseFloat(getComputedStyle(el).animationDuration))).toBeLessThan(0.01);
  await list.done();
});

test('on a phone the button shares the row’s first line and is large enough to tap', async ({ page }) => {
  const list = await longList('Phone');
  await page.setViewportSize({ width: 390, height: 844 });
  await signedIn(page, '/#/home');
  const row = page.locator(`.needs [data-item="${list.card}"]`);
  const button = row.locator('[data-show-on-board]');
  const [main, box] = [(await row.locator('.nd-main').boundingBox())!, (await button.boundingBox())!];
  expect(box.x).toBeGreaterThanOrEqual(main.x + main.width);
  expect(box.y).toBeLessThan(main.y + main.height);
  expect(Math.min(box.width, box.height)).toBeGreaterThanOrEqual(44);
  await shot(page, 'phone');
  await shown(page, list.card, () => button.click());
  await list.done();
});
