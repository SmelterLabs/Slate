// Text made to be slow for a browser to lay out, which no unit test sees: the task still opens.

import { expect, test, type Page } from '@playwright/test';
import { api, signedIn } from './support';

/** Open the task at `hash` and give the longest the page stood still until its text was drawn. */
const opening = (page: Page, hash: string, text: string) =>
  page.evaluate(async ([hash, text]) => {
    let last = performance.now();
    let gap = 0;
    const tick = setInterval(() => {
      gap = Math.max(gap, performance.now() - last);
      last = performance.now();
    }, 10);
    location.hash = hash;
    const pause = () => new Promise((r) => setTimeout(r, 20));
    while (!document.querySelector('[role="dialog"]')?.textContent?.includes(text)) await pause();
    for (let frame = 0; frame < 3; frame++) await new Promise(requestAnimationFrame);
    await pause();
    clearInterval(tick);
    return gap;
  }, [hash, text]);

test('a task of unclosed links opens without holding the page', async ({ page }) => {
  const section = await api('POST', '/sections', { name: `Crafted ${Date.now()}`, audience: 'work' });
  const list = await api('POST', '/lists', { section_id: section.id, name: 'Crafted' });
  const task = async (title: string, body_md: string) =>
    `#/list/${list.id}?task=${(await api('POST', '/items', { list_id: list.id, title, body_md })).id}`;
  const crafted = await task('Crafted text', '[a]('.repeat(45_000));
  const ordinary = await task('Ordinary text', 'abc '.repeat(45_000));
  await signedIn(page, `/#/list/${list.id}`, { ready: true });
  // Timed against ordinary text of the same length in the same page, so the machine's own speed
  // drops out. Text that holds the page does so every time; a busy machine does not.
  let plain = Infinity;
  let held = Infinity;
  let tries = 0;
  do {
    plain = Math.min(plain, await opening(page, ordinary, 'abc abc'));
    held = Math.min(held, await opening(page, crafted, '[a]([a]('));
  } while (held > plain * 10 && ++tries < 5);
  expect(held, `ordinary text of this length holds the page for ${Math.round(plain)} ms`).toBeLessThanOrEqual(plain * 10);
});
