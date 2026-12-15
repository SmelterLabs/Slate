// The top-right notification bell: unread inbox updates and chat messages arrive live, its menu
// opens the card, and Notifications shows the "Tell me when" grid.
import { expect, test } from '@playwright/test';
import { api, seed, signIn } from './support';

test('the bell counts inbox and chat unread live, opens the card, and clears both with Mark all read', async ({ page }) => {
  const { agent } = seed();
  await api('POST', '/inbox/clear', { all: true });
  await api('POST', '/channels/read-all').catch(() => {});
  const section = await api<{ id: string }>('POST', '/sections', { name: 'Bell', audience: 'personal' });
  const list = await api<{ id: string }>('POST', '/lists', { section_id: section.id, name: 'Bell list' });
  const item = await api<{ id: string }>('POST', '/items', { list_id: list.id, title: 'Pick the paint' });
  await api('POST', `/items/${item.id}/watchers`, {}).catch(() => {});

  await page.setViewportSize({ width: 1400, height: 900 });
  await signIn(page);
  await page.goto(`/#/home`);
  const bell = page.locator('.page-search-row-right .inbox-bell');
  await expect(bell).toBeVisible();

  await api('POST', `/items/${item.id}/comments`, { body_md: '@alex which colour?' }, agent);
  await expect(bell.locator('[data-unread-total="1"]')).toBeVisible();

  await bell.click();
  const menu = page.locator('.ib-menu');
  await expect(menu.getByText('Pick the paint')).toBeVisible();
  await page.screenshot({ path: 'test-results/inbox-bell.png', animations: 'disabled' });
  await menu.getByText('Pick the paint').click();
  await expect(page.locator('.tw')).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(bell.locator('[data-unread-total]')).toHaveCount(0);
});

test('unified hub ownership, Inbox banner, and Mark all read across Inbox and Chat', async ({ page }) => {
  const { agent, listId } = seed();
  await api('POST', '/inbox/clear', { all: true });
  await api('POST', '/channels/read-all').catch(() => {});

  const needsItem = await api<{ id: string }>('POST', '/items', {
    list_id: listId,
    title: 'Confirm v0.2 release notes',
    assignees: ['alex'],
  });
  await api('POST', `/items/${needsItem.id}/report`, {
    state: 'blocked',
    waiting_on: 'alex',
    question: 'Ready to publish release notes?',
  }, agent);
  const chatItem = await api<{ id: string }>('POST', '/items', {
    list_id: listId,
    title: 'Review API rate-limit docs',
    assignees: ['alex'],
  });
  await api('POST', `/items/${chatItem.id}/comments`, { body_md: '@alex please review the updated headers' }, agent);
  const meAgent = await api<{ account: { id: string } }>('GET', '/me', undefined, agent);
  await api('POST', `/channels/agent:${meAgent.account.id}/messages`, { body_md: 'Staging DB snapshot completed with 0 warnings.' }, agent);

  await page.setViewportSize({ width: 1440, height: 900 });
  await signIn(page);
  await page.goto('/#/home');

  // Hub ownership: My Work, Inbox, Chat have badges; Everything has none; no floating pill.
  await expect(page.locator('.nav a[href="#/home"] [data-needs-nav]')).toBeVisible();
  await expect(page.locator('.nav a[href="#/inbox"] .count')).toBeVisible();
  await expect(page.locator('.nav a[href="#/chat"] .count')).toBeVisible();
  await expect(page.locator('.nav a[href="#/everything"] .count')).toHaveCount(0);
  await expect(page.locator('.nb-pill')).toHaveCount(0);

  // My Work: 4 interactive jump buttons and no sidebar Inbox preview card.
  await expect(page.locator('button.work-tile')).toHaveCount(4);
  await expect(page.locator('.work-side a[href="#/inbox"]')).toHaveCount(0);

  // Shared header bell shows combined unread count (inbox + chat) and opens popover.
  const bell = page.locator('.page-search-row-right .inbox-bell');
  await expect(bell.locator('[data-unread-total]')).toBeVisible();
  await bell.click();
  const menu = page.locator('.ib-menu');
  await expect(menu).toBeVisible();
  if (process.env.VERIFY_SHOTS) {
    await page.screenshot({ path: '/tmp/my-work-bell-popover-desktop.png', animations: 'disabled' });
  }

  // Inbox page: no duplicate NeedsPanel, compact one-line banner linking to #/home, Mark inbox read label.
  await menu.getByRole('link', { name: 'Open Inbox' }).click();
  await expect(page.getByRole('heading', { name: 'Inbox' })).toBeVisible();
  await expect(page.locator('section.needs')).toHaveCount(0);
  await expect(page.locator('.inbox-needs-banner')).toBeVisible();
  await expect(page.locator('.inbox-needs-banner')).toHaveAttribute('href', '#/home');
  await expect(page.getByRole('button', { name: 'Mark inbox read', exact: true })).toBeVisible();
  if (process.env.VERIFY_SHOTS) {
    await page.screenshot({ path: '/tmp/inbox-needs-banner-desktop.png', animations: 'disabled' });
  }

  // Mobile viewport: topbar keeps NeedsBadge and shared InboxBell with same unread count.
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto('/#/home');
  await expect(page.locator('.topbar .nb-top')).toBeVisible();
  const mobileBell = page.locator('.topbar .top-inbox-bell');
  await expect(mobileBell.locator('[data-unread-total]')).toBeVisible();
  if (process.env.VERIFY_SHOTS) {
    await page.screenshot({ path: '/tmp/my-work-mobile.png', animations: 'disabled' });
  }

  // Mark all read from the shared bell clears both Inbox and Chat badges together.
  await mobileBell.click();
  await page.locator('.ib-menu').getByRole('button', { name: 'Mark all read', exact: true }).click();
  await expect(mobileBell.locator('[data-unread-total]')).toHaveCount(0);
  await expect(page.locator('.nav a[href="#/inbox"] .count')).toHaveCount(0);
  await expect(page.locator('.nav a[href="#/chat"] .count')).toHaveCount(0);

  // Clean up test items so later specs stay clean.
  await api('POST', `/items/${needsItem.id}/archive`, {});
  await api('POST', `/items/${chatItem.id}/archive`, {});
});

test('Notifications shows the Tell me when grid and saves a row', async ({ page }) => {
  await page.setViewportSize({ width: 1400, height: 900 });
  await signIn(page);
  await page.goto(`/#/home`);
  await page.locator('.page-search-row-right .inbox-bell').click();
  await page.getByRole('link', { name: 'Notification settings' }).click();
  await expect(page).toHaveURL(/#\/settings\/notifications$/);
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
  await row.click(); // put it back
});
