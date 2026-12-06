import { expect, test } from '@playwright/test';
import { api, seed, signIn } from './support';

test('load failures tell you which board data could not be refreshed', async ({ page }) => {
  const { listId } = seed();
  const item = await api<{ id: string }>('POST', '/items', {
    list_id: listId,
    title: 'Visible while tags fail',
  });
  await page.route('**/api/v1/tags', (route) =>
    route.fulfill({ status: 503, json: { detail: 'Tags temporarily unavailable' } }),
  );
  await signIn(page);
  await page.goto(`/#/list/${listId}`);
  const card = page.locator('.card').filter({ hasText: 'Visible while tags fail' });
  await expect(card).toBeVisible();
  await expect(page.getByRole('alert')).toContainText('Could not load tags');

  await page.route(`**/api/v1/items/${item.id}`, (route) =>
    route.fulfill({ status: 503, json: { detail: 'Task temporarily unavailable' } }),
  );
  await card.click();
  await expect(page.getByRole('alert')).toContainText('Could not load task details');
});

test('a refused save leaves the control showing what is saved', async ({ page }) => {
  await page.route('**/api/v1/settings/agents', (route) =>
    route.request().method() === 'PUT'
      ? route.fulfill({ status: 503, json: { detail: 'Settings temporarily unavailable' } })
      : route.continue(),
  );
  await signIn(page);
  await page.goto('/#/settings/agents');
  const box = page.locator('[data-agent-rule]').first();
  const before = await box.isChecked();
  await box.click();
  await expect(page.getByRole('alert')).toContainText('Settings temporarily unavailable');
  await expect(box).toBeChecked({ checked: before });
});

test('a list that does not exist says so instead of showing another page', async ({ page }) => {
  await signIn(page);
  await page.goto('/#/list/nosuchlist01');
  await page.reload();
  await expect(page.getByRole('heading', { name: 'That list is gone' })).toBeVisible();
});
