// What leaves with an archived list, and what an ended repeating rule still shows, without a
// reload in the first case and after one in the second.
import { expect } from '@playwright/test';
import { today } from './seed';
import { api, calendarTest as test, signedIn } from './support';

test('archiving a list or its section takes its cards out of My Work live; restoring brings them back', async ({ page }) => {
  const section = await api('POST', '/sections', { name: 'Garden plans', audience: 'personal' });
  const list = await api('POST', '/lists', { section_id: section.id, name: 'Beds' });
  await api('POST', '/items', { list_id: list.id, title: 'Order the seeds', due_at: today(), assignees: ['alex'] });
  await signedIn(page, '/#/home');
  const row = page.locator('.work-main').getByText('Order the seeds');
  await expect(row).toBeVisible();
  for (const path of [`/lists/${list.id}`, `/sections/${section.id}`]) {
    await api('PATCH', path, { archived: true });
    await expect(row).toHaveCount(0);
    await api('PATCH', path, { archived: false });
    await expect(row).toBeVisible();
  }
});

test('an ended rule is under Ended after a reload, and its card no longer says it repeats', async ({ page }) => {
  const section = await api('POST', '/sections', { name: 'Old habits', audience: 'personal' });
  const list = await api('POST', '/lists', { section_id: section.id, name: 'Habits' });
  const item = await api('POST', '/items', { list_id: list.id, title: 'Write the newsletter', due_at: today() });
  const rule = await api('POST', '/recurrences', {
    list_id: list.id, title_template: 'Write the newsletter', rrule: 'FREQ=WEEKLY', adopt_item_id: item.id,
  });
  await signedIn(page, `/#/list/${list.id}`);
  const card = page.locator('.card', { hasText: 'Write the newsletter' });
  await expect(card.locator('[data-repeat]')).toHaveText('Weekly');
  await api('PATCH', `/recurrences/${rule.id}`, { ended: true });
  await expect(card.locator('[data-repeat]')).toHaveCount(0);
  await page.reload();
  await expect(card).toBeVisible();
  await expect(card.locator('[data-repeat]')).toHaveCount(0);

  await page.goto('/#/rules');
  await expect(page.locator(`[data-rule="${rule.id}"]`)).toHaveCount(0); // Active opens first
  await page.getByRole('tab', { name: /^Ended/ }).click();
  await expect(page.locator(`[data-rule="${rule.id}"]`)).toContainText('Write the newsletter');
});
