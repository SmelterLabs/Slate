// The ring and the "Needs you" label on cards, List rows and Table rows. The ring is read from the
// computed style: a class name alone does not show that a theme's own shadow leaves it painted.
import { expect, test, type Locator, type Page } from '@playwright/test';
import { api, seed, signedIn } from './support';

const shadow = (el: Locator) => el.evaluate((node) => getComputedStyle(node).boxShadow);
const layout = (page: Page, name: 'Board' | 'List' | 'Table') =>
  page.getByRole('button', { name, exact: true }).click();
const newList = async (name: string, section: object = {}) => {
  const { id: section_id } = await api<{ id: string }>('POST', '/sections', { name, audience: 'work', ...section });
  const { id } = await api<{ id: string }>('POST', '/lists', { section_id, name: `${name} list` });
  return { id, done: () => api('PATCH', `/sections/${section_id}`, { archived: true }) };
};
const ask = (id: string, body_md: string) =>
  api<{ id: string }>('POST', `/items/${id}/comments`, { body_md, assignee: 'alex' }, seed().agent);

for (const color of [null, 'blue']) {
  test(`the ring paints in every style, at rest, hovered and selected${color ? ', on a section colour' : ''}`, async ({ page }) => {
    test.slow(); // four style and theme pairs, two layouts, three states
    const list = await newList(`Ring ${color ?? 'plain'}`, color ? { color } : {});
    const make = (title: string) => api<{ id: string }>('POST', '/items', { list_id: list.id, title });
    const [mine, quiet] = [await make('Choose the paint'), await make('Order the paint')];
    await ask(mine.id, 'Which colour?');
    await signedIn(page, `/#/list/${list.id}`, { ready: true, live: true });
    const el = (id: string) => page.locator(`[role][data-item="${id}"]`);
    try {
      for (const style of ['glass', 'classic']) {
        for (const theme of ['dark', 'light']) {
          await api('PATCH', '/me/prefs', { style, theme });
          await expect(page.locator(`html[data-scheme="${theme}"]${style === 'glass' ? '[data-style="glass"]' : ':not([data-style])'}`)).toBeAttached();
          for (const view of ['Board', 'List'] as const) {
            await layout(page, view);
            await expect(el(mine.id)).toHaveAttribute('data-need', 'asked');
            // The ring is the first shadow; the pane's own shadows stay under it.
            for (const state of ['rest', 'hover', 'selected']) {
              const seen: string[] = [];
              for (const id of [mine.id, quiet.id]) {
                await page.mouse.move(0, 0);
                if (state !== 'rest') await el(id).hover();
                if (state === 'selected') {
                  await el(id).getByLabel('Select').click();
                  await expect(el(id)).toHaveClass(/selected/);
                }
                await el(id).evaluate((e) => Promise.allSettled(e.getAnimations().map((a) => a.finished))); // the shadow's own transition
                seen.push(await shadow(el(id)));
                if (state === 'selected') await el(id).getByLabel('Select').click();
              }
              const at = `${style} ${theme} ${view} ${state}`;
              const width = state === 'selected' ? '4px' : '2px';
              expect(seen[0], at).not.toBe(seen[1]);
              expect(seen[0], at).toMatch(new RegExp(`^(rgb|color)\\([^)]+\\) 0px 0px 0px ${width}`));
              expect(seen[0].replace(/^\w+\([^)]+\)[^,]*/, ''), at).toBe(seen[1].replace(/^\w+\([^)]+\)[^,]*/, ''));
            }
          }
        }
      }
    } finally {
      await api('PATCH', '/me/prefs', { style: null, theme: null });
      await list.done();
    }
  });
}

test('an open question labels the card, the List row and the Table row until it is resolved', async ({ page }) => {
  const list = await newList('Label');
  const make = (title: string) => api<{ id: string }>('POST', '/items', { list_id: list.id, title });
  const [one, two, quiet] = [await make('Pick a venue'), await make('Pick a date'), await make('Print the menus')];
  const venue = await ask(one.id, 'Hall or garden?');
  const dates = [await ask(two.id, 'Friday?'), await ask(two.id, 'Or Saturday?')];
  await signedIn(page, `/#/list/${list.id}`, { ready: true, live: true });
  const labels = page.locator('[data-item] [data-needs-you]');
  const label = (id: string) => page.locator(`[data-item="${id}"] [data-needs-you]`);
  const count = page.locator(`.nav-list:has(a[href="#/list/${list.id}"]) [data-needs-list]`);
  for (const view of ['Board', 'List', 'Table'] as const) {
    await layout(page, view);
    await expect(label(one.id)).toHaveText('Needs you');
    await expect(label(one.id)).toHaveAttribute('title', 'Asked of you');
    await expect(label(two.id)).toHaveText('Needs you · 2 questions');
    await expect(label(quiet.id)).toHaveCount(0);
    await expect(count).toHaveAttribute('data-needs-list', String(await labels.count()));
  }
  // The Table row's edge is drawn by its cells.
  const cell = (id: string) => shadow(page.locator(`tr[data-item="${id}"] td`).first());
  expect(await cell(one.id)).not.toBe(await cell(quiet.id));

  await api('POST', `/comments/${venue.id}/resolve`);
  for (const view of ['Table', 'List', 'Board'] as const) {
    await layout(page, view);
    await expect(label(one.id)).toHaveCount(0);
    await expect(labels).toHaveCount(1);
    await expect(count).toHaveAttribute('data-needs-list', '1');
  }
  for (const c of dates) await api('POST', `/comments/${c.id}/resolve`);
  await expect(labels).toHaveCount(0);
  await expect(count).toHaveCount(0);
  await list.done();
});

test('cards in a full column keep their height, title and label', async ({ page }) => {
  const list = await newList('Full column');
  for (const title of ['One', 'Two', 'Three', 'Four', 'Five', 'Six']) {
    const { id } = await api<{ id: string }>('POST', '/items', { list_id: list.id, title });
    if (title !== 'Six') await ask(id, 'Which one?');
  }
  await page.setViewportSize({ width: 1100, height: 620 });
  await signedIn(page, `/#/list/${list.id}`, { ready: true });
  await expect(page.locator('.card')).toHaveCount(6);
  const heights = await page.locator('.card').evaluateAll((els) =>
    els.map((el) => [el.querySelector('.card-title')!.clientHeight > 0, el.scrollHeight <= el.clientHeight]));
  expect(heights).toEqual(Array(6).fill([true, true]));
  await list.done();
});
