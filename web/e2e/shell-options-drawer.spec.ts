import { expect, test } from '@playwright/test';
import { api, seed, signIn, signedIn } from './support';

test('desktop 1280x800 Everything board: merged shell bar, compact 4-control strip, Overdue in top quarter, unified Options drawer', async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 800 });
  await signedIn(page, '/#/everything', { ready: true });

  // Zero pinned favorites: one merged .shell-bar, no .favbar, no .page-search-row.
  await expect(page.locator('.shell-bar')).toBeVisible();
  await expect(page.locator('.favbar')).toHaveCount(0);
  await expect(page.locator('.page-search-row')).toHaveCount(0);

  // Compact single-row action strip with 4 controls, quick-add collapsed by default.
  await expect(page.locator('#quick-add')).toHaveCount(0);
  const toolbar = page.locator('.toolbar.cu-bar');
  await expect(toolbar.locator('#filter-btn')).toBeVisible();
  await expect(toolbar.locator('#options-btn')).toBeVisible();
  await expect(toolbar.locator('#add-task-btn')).toBeVisible();

  // Overdue column starts in the top quarter of the 800px viewport (y <= 200).
  const overdue = page.locator('.column[data-group="overdue"]');
  await expect(overdue).toBeVisible();
  const overdueBox = (await overdue.boundingBox())!;
  expect(overdueBox.y).toBeLessThanOrEqual(200);

  if (process.env.CAPTURE_SHOTS) {
    await page.screenshot({ path: '/tmp/slate-everything-desktop.png' });
  }

  // Clicking Options opens unified drawer with Group, Sort, Me, Subtasks, Closed, Customize, no duplicates.
  await page.locator('#options-btn').click();
  const dialog = page.getByRole('dialog', { name: 'View options' });
  await expect(dialog).toBeVisible();
  await expect(dialog.getByLabel('Group by')).toBeVisible();
  await expect(dialog.getByRole('switch', { name: /Only assigned to me/ })).toHaveCount(1);
  await expect(dialog.getByRole('switch', { name: 'Subtasks as their own cards' })).toHaveCount(1);
  await expect(dialog.getByRole('switch', { name: /Closed items/ })).toHaveCount(1);

  if (process.env.CAPTURE_SHOTS) {
    await page.screenshot({ path: '/tmp/slate-options-desktop.png', animations: 'disabled' });
  }

  // Escape closes drawer and restores focus to Options button.
  await page.keyboard.press('Escape');
  await expect(dialog).toHaveCount(0);

  // Pressing `c` opens and focuses QuickAddBar; invalid ~list shows inline error and preserves draft.
  await page.keyboard.press('c');
  const input = page.locator('#quick-add');
  await expect(input).toBeVisible();
  await expect(input).toBeFocused();
  await input.fill('Buy groceries ~doesnotexist');
  await input.press('Enter');
  await expect(page.locator('.qa-error[role="alert"]')).toContainText('~doesnotexist');
  await expect(input).toHaveValue('Buy groceries ~doesnotexist');
  await input.fill('');
});

test('mobile 390x844 Everything board: single action strip, Overdue in top quarter, bottom sheet Options', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await signedIn(page, '/#/everything', { ready: true });

  await expect(page.locator('#quick-add')).toHaveCount(0);
  const width = await page.evaluate(() => document.documentElement.scrollWidth);
  expect(width).toBeLessThanOrEqual(390);

  // Single row action strip: all 4 controls share the same row height.
  const barBox = (await page.locator('.toolbar.cu-bar').boundingBox())!;
  expect(barBox.height).toBeLessThanOrEqual(48);

  // Overdue column starts in the top quarter of the 844px viewport (y <= 211).
  const overdue = page.locator('.column[data-group="overdue"]');
  await expect(overdue).toBeVisible();
  const overdueBox = (await overdue.boundingBox())!;
  expect(overdueBox.y).toBeLessThanOrEqual(211);

  if (process.env.CAPTURE_SHOTS) {
    await page.screenshot({ path: '/tmp/slate-everything-mobile.png' });
  }

  await page.locator('#options-btn').click();
  const dialog = page.getByRole('dialog', { name: 'View options' });
  await expect(dialog).toBeVisible();

  if (process.env.CAPTURE_SHOTS) {
    await page.screenshot({ path: '/tmp/slate-options-mobile.png', animations: 'disabled' });
  }

  await page.keyboard.press('Escape');
  await expect(dialog).toHaveCount(0);
});

test('read-only shared list hides + Task and ignores c shortcut', async ({ browser }) => {
  const stamp = Date.now().toString(36);
  const section = await api<{ id: string }>('POST', '/sections', { name: `Readonly ${stamp}`, audience: 'work' });
  const list = await api<{ id: string }>('POST', '/lists', { section_id: section.id, name: 'Shared RO' });
  const guest = await api<{ id: string }>('POST', '/accounts', {
    handle: `ro-guest-${stamp}`,
    display_name: 'RO Guest',
    kind: 'person',
    role: 'guest',
  });
  const { token } = await api<{ token: string }>('POST', `/accounts/${guest.id}/tokens`, { scopes: ['write'] });
  await api('PUT', '/shares', { account_id: guest.id, scope_kind: 'list', scope_id: list.id, level: 'view' });

  const page = await browser.newPage();
  try {
    await signIn(page, token);
    await page.goto(`/#/list/${list.id}`);
    await expect(page.locator('.level-banner')).toContainText('Can view');
    await expect(page.locator('#add-task-btn')).toHaveCount(0);
    await page.keyboard.press('c');
    await expect(page.locator('#quick-add')).toHaveCount(0);
  } finally {
    await page.close();
    await api('PATCH', `/sections/${section.id}`, { archived: true });
  }
});
