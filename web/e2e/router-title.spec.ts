import { expect, test, type Page } from '@playwright/test';
import { api, seed, signIn, signedIn } from './support';

/** Assert the contextual tab title, ignoring any leading `(N) ` Needs-you count prefix. */
async function expectTitle(page: Page, expected: string): Promise<void> {
  await expect.poll(async () => (await page.title()).replace(/^\(\d+\) /, '')).toBe(expected);
}

test('contextual browser tab titles across routes, scopes, docs, chat, settings, and open tasks', async ({ page }) => {
  const section = await api<{ id: string }>('POST', '/sections', { name: 'Roadmap', audience: 'personal' });
  const list = await api<{ id: string }>('POST', '/lists', { section_id: section.id, name: 'Launch' });
  const item = await api<{ id: string }>('POST', '/items', { list_id: list.id, title: 'Ship unified router' });
  const doc = await api<{ id: string }>('POST', '/docs', { title: 'Router Spec', body_md: 'Notes', section_id: section.id });

  await signedIn(page, '/#/home', { ready: true });
  await expectTitle(page, 'My Work · Slate');

  await page.goto('/#/inbox');
  await expectTitle(page, 'Inbox · Slate');

  await page.goto('/#/everything');
  await expectTitle(page, 'Everything · Slate');

  await page.goto(`/#/section/${section.id}`);
  await expectTitle(page, 'Roadmap · Slate');

  await page.goto(`/#/list/${list.id}`);
  await expectTitle(page, 'Launch · Slate');

  await page.goto(`/#/list/${list.id}/chat`);
  await expectTitle(page, '#Launch · Slate');

  await page.goto('/#/agents');
  await expectTitle(page, 'Agents · Slate');

  await page.goto('/#/archive');
  await expectTitle(page, 'Archive · Slate');

  await page.goto('/#/members');
  await expectTitle(page, 'Members · Slate');

  await page.goto('/#/audit');
  await expectTitle(page, 'Audit log · Slate');

  await page.goto('/#/health');
  await expectTitle(page, 'Health · Slate');

  await page.goto('/#/settings/notifications');
  await expectTitle(page, 'Notifications · Settings · Slate');

  await page.goto('/#/docs');
  await expectTitle(page, 'Docs · Slate');

  await page.goto(`/#/docs/${doc.id}`);
  await expectTitle(page, 'Router Spec · Slate');

  await page.goto('/#/chat/general');
  await expectTitle(page, '#General · Slate');

  // Opening a task updates the tab title to the task title; closing restores the page title.
  await page.goto(`/#/list/${list.id}`);
  await expectTitle(page, 'Launch · Slate');
  await page.locator('.card', { hasText: 'Ship unified router' }).click();
  await expect(page.locator('.tw')).toBeVisible();
  await expectTitle(page, 'Ship unified router · Slate');
  await page.keyboard.press('Escape');
  await expect(page.locator('.tw')).toHaveCount(0);
  await expectTitle(page, 'Launch · Slate');

  await api('PATCH', `/sections/${section.id}`, { archived: true });
});

test('browser Back closes an in-app opened task without leaving the page', async ({ page }) => {
  const section = await api<{ id: string }>('POST', '/sections', { name: 'NavBack', audience: 'personal' });
  const list = await api<{ id: string }>('POST', '/lists', { section_id: section.id, name: 'BackList' });
  const item = await api<{ id: string }>('POST', '/items', { list_id: list.id, title: 'Back button task' });

  await signedIn(page, `/#/list/${list.id}`, { ready: true });
  await expect(page.locator('.card', { hasText: 'Back button task' })).toBeVisible();

  await page.locator('.card', { hasText: 'Back button task' }).click();
  await expect(page.locator('.tw')).toBeVisible();
  await expect.poll(() => page.evaluate(() => location.hash)).toBe(`#/list/${list.id}?task=${item.id}`);

  // Browser Back removes ?task= and closes the modal while staying on the list.
  await page.goBack();
  await expect(page.locator('.tw')).toHaveCount(0);
  await expect.poll(() => page.evaluate(() => location.hash)).toBe(`#/list/${list.id}`);
  await expectTitle(page, 'BackList · Slate');

  // Browser Forward reopens the task modal.
  await page.goForward();
  await expect(page.locator('.tw')).toBeVisible();
  await expectTitle(page, 'Back button task · Slate');

  await api('PATCH', `/sections/${section.id}`, { archived: true });
});

test('deep-linked ?task= reopens on secondary pages and closing strips ?task= in place', async ({ page }) => {
  const { sectionId } = seed();
  const list = await api<{ id: string }>('POST', '/lists', { section_id: sectionId, name: 'Deep link secondary' });
  const item = await api<{ id: string }>('POST', '/items', { list_id: list.id, title: 'Deep link secondary task' });

  await signIn(page);
  for (const route of [
    '#/agents',
    '#/archive?tab=trash',
    '#/members',
    '#/audit',
    '#/health',
    '#/settings/notifications',
  ]) {
    const sep = route.includes('?') ? '&' : '?';
    await page.goto(`/${route}${sep}task=${item.id}`);
    const tw = page.locator('.tw');
    await expect(tw.getByLabel('Title')).toHaveValue('Deep link secondary task');
    await expectTitle(page, 'Deep link secondary task · Slate');

    // Closing a deep-linked task strips ?task= in place and preserves unrelated params (e.g. ?tab=trash).
    await page.keyboard.press('Escape');
    await expect(tw).toHaveCount(0);
    await expect.poll(() => page.evaluate(() => location.hash)).toBe(route);
  }
  await api('PATCH', `/lists/${list.id}`, { archived: true });
});

test('g chords close centered TaskModal cleanly, save title edits, and keep docked windows open on nav', async ({ page }) => {
  const section = await api<{ id: string }>('POST', '/sections', { name: 'NavAway', audience: 'personal' });
  const list = await api<{ id: string }>('POST', '/lists', { section_id: section.id, name: 'AwayList' });
  const item = await api<{ id: string }>('POST', '/items', { list_id: list.id, title: 'Original chord title' });

  await signedIn(page, `/#/list/${list.id}`, { ready: true });
  await page.locator('.card', { hasText: 'Original chord title' }).click();
  const tw = page.locator('.tw');
  await expect(tw).toBeVisible();

  // Navigate with `g i` while centered modal is open -> closes modal and lands on Inbox.
  await page.keyboard.press('g');
  await page.keyboard.press('i');
  await expect(tw).toHaveCount(0);
  await expect.poll(() => page.evaluate(() => location.hash)).toBe('#/inbox');
  await expectTitle(page, 'Inbox · Slate');

  // Reopen, edit the title without blurring, and close via Escape -> title edit saves on destroy.
  await page.goto(`/#/list/${list.id}`);
  await page.locator('.card', { hasText: 'Original chord title' }).click();
  await expect(tw).toBeVisible();
  await tw.getByLabel('Title').fill('Saved on close');
  await page.keyboard.press('Escape');
  await expect(tw).toHaveCount(0);
  await expect
    .poll(async () => (await api<{ title: string }>('GET', `/items/${item.id}`)).title)
    .toBe('Saved on close');

  // Reopen, dock the task window, and click a sidebar link -> docked window stays open beside the new page.
  await page.locator('.card', { hasText: 'Saved on close' }).click();
  await expect(tw).toBeVisible();
  await tw.getByTitle('Where the window sits').click();
  await page.getByRole('menuitemradio', { name: 'Right third' }).click();
  await expect(tw).toHaveClass(/docked/);

  await page.locator('nav a[href="#/home"]').click();
  await expect(tw).toBeVisible();
  await expect.poll(() => page.evaluate(() => location.hash)).toBe(`#/home?task=${item.id}`);
  await expectTitle(page, 'Saved on close · Slate');

  // Reset dock to center so later tests in the suite start centered.
  await tw.getByTitle('Where the window sits').click();
  await page.getByRole('menuitemradio', { name: 'Centered' }).click();
  await page.keyboard.press('Escape');
  await expect(tw).toHaveCount(0);

  await api('PATCH', `/sections/${section.id}`, { archived: true });
});
