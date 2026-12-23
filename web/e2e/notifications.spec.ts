// Notifications: an @mention reaches the sidebar's Inbox count live and opens its card from the
// Inbox, and Settings shows the "Tell me when" grid (rows of reasons against toast/push).
import { expect, test } from '@playwright/test';
import { api, seed, signedIn } from './support';

test('an @mention shows in the sidebar Inbox count live and opens the card', async ({ page }) => {
  const { agent } = seed();
  await api('POST', '/inbox/clear', { all: true });
  const section = await api<{ id: string }>('POST', '/sections', { name: 'Paint', audience: 'personal' });
  const list = await api<{ id: string }>('POST', '/lists', { section_id: section.id, name: 'Paint list' });
  const item = await api<{ id: string }>('POST', '/items', { list_id: list.id, title: 'Pick the paint' });

  await signedIn(page, '/#/home', { live: true });
  const inbox = page.locator('.nav > a.nav-item[href="#/inbox"]');
  await expect(inbox.locator('.count')).toHaveCount(0);

  await api('POST', `/items/${item.id}/comments`, { body_md: '@alex which colour?' }, agent);
  await expect(inbox.getByLabel('1 unread')).toBeVisible();

  await inbox.click();
  await page.locator('.inbox-main', { hasText: 'Pick the paint' }).click();
  await expect(page.locator('.tw')).toBeVisible();
  await expect(inbox.locator('.count')).toHaveCount(0);
});

test('Notifications shows the Tell me when grid and saves a row', async ({ page }) => {
  const saved = (await api<{ prefs: { push_reasons?: string[] } }>('GET', '/me')).prefs.push_reasons ?? null;
  await signedIn(page, '/#/settings/notifications');
  const grid = page.locator('.ns-grid');
  await expect(grid).toBeVisible();
  const row = grid.locator('tr[data-group="watching"] input[type="checkbox"]').first();
  const before = await row.isChecked();
  await row.click();
  await expect(row).toBeChecked({ checked: !before });
  await page.screenshot({ path: 'test-results/notify-grid.png' });
  // The box flips before the save lands: wait for the server to have it.
  await expect
    .poll(async () => {
      const me = await api<{ prefs: { push_reasons?: string[] } }>('GET', '/me');
      return (me.prefs.push_reasons ?? []).includes('status');
    })
    .toBe(!before);
  await api('PATCH', '/me/prefs', { push_reasons: saved }); // later specs start from the defaults
});
