import { expect, test } from '@playwright/test';
import { api, seed, signIn, signedIn } from './support';

test('contextual browser tab titles across routes, scopes, docs, chat, settings, and open tasks', async ({ page }) => {
  const section = await api<{ id: string }>('POST', '/sections', { name: 'Roadmap', audience: 'personal' });
  const list = await api<{ id: string }>('POST', '/lists', { section_id: section.id, name: 'Launch' });
  const item = await api<{ id: string }>('POST', '/items', { list_id: list.id, title: 'Ship unified router' });
  const doc = await api<{ id: string }>('POST', '/docs', { title: 'Router Spec', body_md: 'Notes', section_id: section.id });

  await signedIn(page, '/#/home', { ready: true });
  await expect(page).toHaveTitle('My Work · Slate');

  await page.goto('/#/inbox');
  await expect(page).toHaveTitle('Inbox · Slate');

  await page.goto('/#/everything');
  await expect(page).toHaveTitle('Everything · Slate');

  await page.goto(`/#/section/${section.id}`);
  await expect(page).toHaveTitle('Roadmap · Slate');

  await page.goto(`/#/list/${list.id}`);
  await expect(page).toHaveTitle('Launch · Slate');

  await page.goto(`/#/list/${list.id}/chat`);
  await expect(page).toHaveTitle('#Launch · Slate');

  await page.goto('/#/agents');
  await expect(page).toHaveTitle('Agents · Slate');

  await page.goto('/#/archive');
  await expect(page).toHaveTitle('Archive · Slate');

  await page.goto('/#/members');
  await expect(page).toHaveTitle('Members · Slate');

  await page.goto('/#/audit');
  await expect(page).toHaveTitle('Audit log · Slate');

  await page.goto('/#/health');
  await expect(page).toHaveTitle('Health · Slate');

  await page.goto('/#/settings/notifications');
  await expect(page).toHaveTitle('Notifications · Settings · Slate');

  await page.goto('/#/docs');
  await expect(page).toHaveTitle('Docs · Slate');

  await page.goto(`/#/docs/${doc.id}`);
  await expect(page).toHaveTitle('Router Spec · Slate');

  await page.goto('/#/chat/general');
  await expect(page).toHaveTitle('#General · Slate');

  // Opening a task updates the tab title to the task title; closing restores the page title.
  await page.goto(`/#/list/${list.id}`);
  await expect(page).toHaveTitle('Launch · Slate');
  await page.locator('.card', { hasText: 'Ship unified router' }).click();
  await expect(page.locator('.tw')).toBeVisible();
  await expect(page).toHaveTitle('Ship unified router · Slate');
  await page.keyboard.press('Escape');
  await expect(page.locator('.tw')).toHaveCount(0);
  await expect(page).toHaveTitle('Launch · Slate');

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
  await expect(page).toHaveTitle('BackList · Slate');

  // Browser Forward reopens the task modal.
  await page.goForward();
  await expect(page.locator('.tw')).toBeVisible();
  await expect(page).toHaveTitle('Back button task · Slate');

  await api('PATCH', `/sections/${section.id}`, { archived: true });
});

test('deep-linked ?task= reopens on secondary pages and closing strips ?task= in place', async ({ page }) => {
  const { listId } = seed();
  const item = await api<{ id: string }>('POST', '/items', { list_id: listId, title: 'Deep link secondary task' });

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
    await expect(page).toHaveTitle('Deep link secondary task · Slate');

    // Closing a deep-linked task strips ?task= in place and preserves unrelated params (e.g. ?tab=trash).
    await page.keyboard.press('Escape');
    await expect(tw).toHaveCount(0);
    await expect.poll(() => page.evaluate(() => location.hash)).toBe(route);
  }
});

test('g chords and docked sidebar navigation close TaskModal cleanly and save title edits', async ({ page }) => {
  const section = await api<{ id: string }>('POST', '/sections', { name: 'NavAway', audience: 'personal' });
  const list = await api<{ id: string }>('POST', '/lists', { section_id: section.id, name: 'AwayList' });
  const item = await api<{ id: string }>('POST', '/items', { list_id: list.id, title: 'Original chord title' });

  await signedIn(page, `/#/list/${list.id}`, { ready: true });
  await page.locator('.card', { hasText: 'Original chord title' }).click();
  const tw = page.locator('.tw');
  await expect(tw).toBeVisible();

  // Navigate with `g i` while modal is open -> closes modal and lands on Inbox.
  await page.keyboard.press('g');
  await page.keyboard.press('i');
  await expect(tw).toHaveCount(0);
  await expect.poll(() => page.evaluate(() => location.hash)).toBe('#/inbox');
  await expect(page).toHaveTitle('Inbox · Slate');

  // Reopen, dock the task window, edit the title without blurring, and click a sidebar link.
  await page.goto(`/#/list/${list.id}`);
  await page.locator('.card', { hasText: 'Original chord title' }).click();
  await expect(tw).toBeVisible();
  await tw.getByTitle('Where the window sits').click();
  await page.getByRole('menuitemradio', { name: 'Right third' }).click();
  await expect(tw).toHaveClass(/docked/);

  const titleInput = tw.getByLabel('Title');
  await titleInput.fill('Saved on sidebar nav');
  await page.locator('nav a[href="#/home"]').click();
  await expect(tw).toHaveCount(0);
  await expect.poll(() => page.evaluate(() => location.hash)).toBe('#/home');
  await expect(page).toHaveTitle('My Work · Slate');

  // Verify the in-progress title edit was saved on destroy.
  await expect
    .poll(async () => (await api<{ title: string }>('GET', `/items/${item.id}`)).title)
    .toBe('Saved on sidebar nav');

  await api('PATCH', `/sections/${section.id}`, { archived: true });
});
