// Full inbox triage lifecycle: mark unread (even below read_through), snooze with preset +
// Snoozed tab + Unsnooze, Clear all confirmation popover + Undo toast, and Cleared tab Restore.
import { expect, test } from '@playwright/test';
import { api, seed, signIn } from './support';

async function newList(name: string) {
  const section = await api<{ id: string }>('POST', '/sections', { name: `${name} area`, audience: 'work' });
  return api<{ id: string }>('POST', '/lists', { section_id: section.id, name });
}

test.beforeEach(async ({ page }) => {
  await signIn(page);
});

test('mark unread persists across reload even after Mark all read', async ({ page }) => {
  const list = await newList('Inbox unread');
  const item = await api<{ id: string }>('POST', '/items', { list_id: list.id, title: 'Fix OAuth token refresh race' });
  await api('POST', `/items/${item.id}/comments`, { body_md: 'Can you verify the retry window?' }, seed().agent);

  await page.goto('/#/inbox');
  const row = page.locator(`.inbox-row[data-item="${item.id}"]`);
  await expect(row).toHaveClass(/unread/);

  // Mark all read sets InboxState.read_through past this entry.
  await page.getByRole('button', { name: 'Mark all read' }).click();
  await expect(row).not.toHaveClass(/unread/);

  // Mark unread restores the unread dot and bold title and persists after reload.
  await row.hover();
  await row.getByRole('button', { name: 'Mark unread' }).click();
  await expect(row).toHaveClass(/unread/);

  await page.reload();
  const reloadedRow = page.locator(`.inbox-row[data-item="${item.id}"]`);
  await expect(reloadedRow).toHaveClass(/unread/);
});

test('snooze preset moves row to Snoozed tab and allows Unsnooze', async ({ page }) => {
  const list = await newList('Inbox snooze');
  const item = await api<{ id: string }>('POST', '/items', { list_id: list.id, title: 'Q4 billing webhook retries' });
  await api('POST', `/items/${item.id}/comments`, { body_md: 'Moved to In Review' }, seed().agent);

  await page.goto('/#/inbox');
  const row = page.locator(`.inbox-row[data-item="${item.id}"]`);
  await expect(row).toBeVisible();

  await row.hover();
  await row.getByRole('button', { name: 'Snooze', exact: true }).click();
  const menu = page.getByRole('menu', { name: 'Snooze until' });
  await expect(menu).toBeVisible();

  await menu.getByRole('menuitem', { name: /Tomorrow morning/ }).click();
  await expect(row).toHaveCount(0);
  await expect(page.locator('.toast')).toContainText('Snoozed');
  await expect(page.locator('.toast .toast-action')).toHaveText('Undo');

  // Open Snoozed tab and verify wake time + Unsnooze button.
  await page.getByRole('tab', { name: /Snoozed/ }).click();
  const snoozedRow = page.locator(`.inbox-row[data-item="${item.id}"]`);
  await expect(snoozedRow).toBeVisible();
  await expect(snoozedRow).toContainText('Snoozed until');

  await snoozedRow.hover();
  await snoozedRow.getByRole('button', { name: 'Unsnooze' }).click();
  await expect(snoozedRow).toHaveCount(0);

  await page.getByRole('tab', { name: /^All/ }).click();
  await expect(page.locator(`.inbox-row[data-item="${item.id}"]`)).toBeVisible();
});

test('Clear all confirms first, Undo restores rows, and Cleared tab restores single rows', async ({ page }) => {
  const list = await newList('Inbox clear');
  const itemA = await api<{ id: string }>('POST', '/items', { list_id: list.id, title: 'Mobile nav spacing' });
  const itemB = await api<{ id: string }>('POST', '/items', { list_id: list.id, title: 'Design tokens audit' });
  await api('POST', `/items/${itemA.id}/comments`, { body_md: 'Spacing check' }, seed().agent);
  await api('POST', `/items/${itemB.id}/comments`, { body_md: 'Token check' }, seed().agent);

  await page.goto('/#/inbox');
  const rowA = page.locator(`.inbox-row[data-item="${itemA.id}"]`);
  const rowB = page.locator(`.inbox-row[data-item="${itemB.id}"]`);
  await expect(rowA).toBeVisible();
  await expect(rowB).toBeVisible();

  // Clear all opens confirmation popover first.
  await page.getByRole('button', { name: 'Clear all' }).click();
  const confirm = page.getByRole('dialog', { name: 'Confirm clear all' });
  await expect(confirm).toBeVisible();
  await confirm.getByRole('button', { name: 'Clear all' }).click();

  await expect(rowA).toHaveCount(0);
  await expect(rowB).toHaveCount(0);
  await expect(page.locator('.toast .toast-action')).toHaveText('Undo');

  // Undo restores the cleared rows.
  await page.locator('.toast .toast-action').click();
  await expect(rowA).toBeVisible();
  await expect(rowB).toBeVisible();

  // Clear single row, then restore it from the Cleared tab.
  await rowA.hover();
  await rowA.getByRole('button', { name: 'Clear', exact: true }).click();
  await expect(rowA).toHaveCount(0);

  await page.getByRole('tab', { name: 'Cleared' }).click();
  const clearedRowA = page.locator(`.inbox-row[data-item="${itemA.id}"]`);
  await expect(clearedRowA).toBeVisible();
  await clearedRowA.hover();
  await clearedRowA.getByRole('button', { name: 'Restore' }).click();
  await expect(clearedRowA).toHaveCount(0);

  await page.getByRole('tab', { name: /^All/ }).click();
  await expect(rowA).toBeVisible();
});
