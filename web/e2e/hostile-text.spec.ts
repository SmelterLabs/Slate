// Text made to be slow for a browser to lay out, which no unit test sees: the task still opens.

import { expect, test } from '@playwright/test';
import { api, signedIn } from './support';

test('a task of unclosed links opens without holding the page', async ({ page }) => {
  const section = await api('POST', '/sections', { name: `Crafted ${Date.now()}`, audience: 'work' });
  const list = await api('POST', '/lists', { section_id: section.id, name: 'Crafted' });
  const task = await api('POST', '/items', { list_id: list.id, title: 'Crafted text', body_md: '[a]('.repeat(45_000) });
  await signedIn(page, `/#/list/${list.id}`, { ready: true });
  const longest = await page.evaluate(async (hash) => {
    let last = performance.now();
    let gap = 0;
    const until = last + 4000;
    location.hash = hash;
    while (performance.now() < until) {
      await new Promise((r) => setTimeout(r, 20));
      gap = Math.max(gap, performance.now() - last);
      last = performance.now();
    }
    return gap;
  }, `#/list/${list.id}?task=${task.id}`);
  await expect(page.getByRole('dialog')).toContainText('Crafted text');
  expect(longest).toBeLessThan(4000); // it held the page for over 20 seconds
});
