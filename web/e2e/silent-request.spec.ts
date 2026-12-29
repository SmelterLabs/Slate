// One request that never gets its answer, while the live stream stays up, does not stop the board
// (docs/board.md "A read that goes silent"). The browser's clock is moved on, so nobody waits.
import { expect, test, type Page } from '@playwright/test';
import { SILENCE_MS } from '../src/lib/api';
import { api, seed, signIn } from './support';

/** Leave the next read of `path` without an answer. Resolves once it was asked. */
function silence(page: Page, path: RegExp): Promise<void> {
  return new Promise((asked) => {
    let struck = false;
    void page.route(path, (route) => {
      if (struck || route.request().method() !== 'GET') return route.fallback();
      struck = true;
      asked();
    });
  });
}

test('the cards and the open task keep updating behind a read that never answers', async ({ page }) => {
  const list = await api('POST', '/lists', { section_id: seed().sectionId, name: `Silent ${Date.now()}` });
  try {
    const ids: string[] = [];
    for (const title of ['First', 'Second']) ids.push((await api('POST', '/items', { list_id: list.id, title })).id);
    const assign = (n: number) => api('PATCH', `/items/${ids[n]}`, { assignees: ['alex'] });
    const card = (n: number) => page.locator(`main [data-item="${ids[n]}"]`);
    await page.clock.install();
    await signIn(page, seed().alex);
    await page.goto(`/#/list/${list.id}`);
    await expect(page.locator('.conn-live').first()).toBeVisible();
    await expect(card(1)).toBeVisible();

    const cards = silence(page, /\/items\?ids=/);
    await assign(0);
    await cards;
    await assign(1);
    await expect(card(1).locator('.avatar')).toHaveCount(0);
    await page.clock.fastForward(SILENCE_MS);
    await expect(card(1).locator('.avatar')).toHaveCount(1);
    await expect(card(0).locator('.avatar')).toHaveCount(1); // asked about again
    await expect(page.locator('.conn-live').first()).toBeVisible();

    await page.goto(`/#/list/${list.id}?task=${ids[0]}`);
    await expect(page.locator('.tw')).toBeVisible();
    const detail = silence(page, new RegExp(`/items/${ids[0]}$`));
    await api('POST', `/items/${ids[0]}/comments`, { body_md: 'One remark' });
    await detail;
    await page.clock.fastForward(SILENCE_MS);
    await expect(page.locator('.tw').getByText('One remark')).toBeVisible();
  } finally {
    await api('PATCH', `/lists/${list.id}`, { archived: true });
  }
});
