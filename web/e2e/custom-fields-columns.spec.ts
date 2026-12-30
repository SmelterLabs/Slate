import { expect, test, type Page } from '@playwright/test';
import { api, signedIn } from './support';

test.use({ viewport: { width: 1600, height: 960 } });
test.beforeEach(() => api('PATCH', '/me/prefs', { last_view: null, view_drafts: null }));

async function openCustomize(page: Page) {
  await page.locator('button[title="Customize"]').click();
  await expect(page.getByLabel('Customize view')).toBeVisible();
}

async function setCustomizeChip(page: Page, label: string, wantOn: boolean) {
  const chip = page.locator('[aria-label="Customize view"] .cz-chip', { hasText: label }).first();
  const box = chip.locator('input[role="switch"]');
  await expect(box).toBeVisible();
  if ((await box.isChecked()) !== wantOn) {
    await chip.click();
  }
  await expect(box).toBeChecked({ checked: wantOn });
}

test('Description and Latest comment start off, toggle in Table and List views, and persist in a saved view', async ({
  page,
}) => {
  const sec = await api<{ id: string }>('POST', '/sections', { name: 'Columns E2E', audience: 'work' });
  const lst = await api<{ id: string }>('POST', '/lists', { section_id: sec.id, name: 'Release' });
  const item = await api<{ id: string }>('POST', '/items', {
    list_id: lst.id,
    title: 'Publish release notes',
    body_md: 'Draft **release summary** for Q2 milestone',
  });
  await api('POST', `/items/${item.id}/comments`, { body_md: 'Reviewed and ready to publish.' });

  await signedIn(page, `/#/list/${lst.id}`, { ready: true, live: true });

  // Switch to Table layout: Description and Latest comment must start off.
  await page.locator('.toolbar .seg button', { hasText: 'Table' }).click();
  await expect(page.locator('.grid-table')).toBeVisible();
  await expect(page.locator('.grid-table thead th[data-col="description"]')).toHaveCount(0);
  await expect(page.locator('.grid-table thead th[data-col="latest_comment"]')).toHaveCount(0);

  // Open Customize and enable Description + Latest comment.
  await openCustomize(page);
  await expect(
    page.locator('[data-customize-columns] .cz-chip', { hasText: 'Description' }).locator('input'),
  ).not.toBeChecked();
  await expect(
    page.locator('[data-customize-columns] .cz-chip', { hasText: 'Latest comment' }).locator('input'),
  ).not.toBeChecked();
  await setCustomizeChip(page, 'Description', true);
  await setCustomizeChip(page, 'Latest comment', true);
  await page.keyboard.press('Escape');

  await expect(page.locator('.grid-table thead th[data-col="description"]')).toBeVisible();
  await expect(page.locator('.grid-table thead th[data-col="latest_comment"]')).toBeVisible();
  const row = page.locator(`tr[data-item="${item.id}"]`);
  await expect(row.locator('td[data-col="description"]')).toContainText('Draft release summary for Q2 milestone');
  await expect(row.locator('td[data-col="latest_comment"]')).toContainText('Reviewed and ready to publish.');

  // Save the view so columns persist across reload.
  await page.getByRole('button', { name: 'Save view' }).click();
  await page.getByLabel('New view name').fill('Release Table');
  await page.getByLabel('New view name').press('Enter');
  await expect(page.getByRole('tab', { name: 'Release Table' })).toHaveAttribute('aria-selected', 'true');

  // Reload and confirm saved Table columns persisted.
  await page.reload();
  await expect(page.locator('.grid-table thead th[data-col="description"]')).toBeVisible();
  await expect(page.locator('.grid-table thead th[data-col="latest_comment"]')).toBeVisible();
  await expect(page.locator(`tr[data-item="${item.id}"] td[data-col="latest_comment"]`)).toContainText(
    'Reviewed and ready to publish.',
  );

  // Switch to List layout and verify the same toggled columns render cleanly.
  await page.locator('.toolbar .seg button', { hasText: 'List' }).click();
  await expect(page.locator('.table .row.head [data-col="description"]')).toBeVisible();
  await expect(page.locator('.table .row.head [data-col="latest_comment"]')).toBeVisible();
  const listRow = page.locator(`.row[data-item="${item.id}"]`);
  await expect(listRow.locator('[data-col="description"]')).toContainText('Draft release summary for Q2 milestone');
  await expect(listRow.locator('[data-col="latest_comment"]')).toContainText('Reviewed and ready to publish.');

  // Toggle both columns back off in Customize and verify they disappear.
  await openCustomize(page);
  await setCustomizeChip(page, 'Description', false);
  await setCustomizeChip(page, 'Latest comment', false);
  await page.keyboard.press('Escape');
  await expect(page.locator('.table .row.head [data-col="description"]')).toHaveCount(0);
  await expect(page.locator('.table .row.head [data-col="latest_comment"]')).toHaveCount(0);
});

test('creates list-scoped custom fields, edits on card and inline in Table, persists across reload, and isolates other lists', async ({
  page,
}) => {
  const sec = await api<{ id: string }>('POST', '/sections', { name: 'Custom Fields E2E', audience: 'work' });
  const listA = await api<{ id: string }>('POST', '/lists', { section_id: sec.id, name: 'Projects A' });
  const listB = await api<{ id: string }>('POST', '/lists', { section_id: sec.id, name: 'Projects B' });
  const itemA = await api<{ id: string }>('POST', '/items', {
    list_id: listA.id,
    title: 'Onboard Harbor',
  });
  const itemB = await api<{ id: string }>('POST', '/items', {
    list_id: listB.id,
    title: 'Unrelated task in B',
  });

  await signedIn(page, `/#/list/${listA.id}`, { ready: true, live: true });

  // Open List settings on List A and create all four custom field types.
  await page.locator('button[aria-label="List settings"], button[title="List settings"]').first().click();
  const editor = page.locator('[data-custom-fields-editor]');
  await expect(editor).toBeVisible();

  // 1. Short text: Client
  await editor.getByRole('button', { name: '+ Add custom field' }).click();
  await editor.getByLabel('New field name').fill('Client');
  await editor.getByLabel('New field type').selectOption('text');
  await editor.getByRole('button', { name: 'Add field' }).click();
  await expect(editor.locator('[data-cf-row]')).toHaveCount(1);

  // 2. Dropdown: Stage (Draft, Active, Shipped)
  await editor.getByRole('button', { name: '+ Add custom field' }).click();
  await editor.getByLabel('New field name').fill('Stage');
  await editor.getByLabel('New field type').selectOption('dropdown');
  await editor.locator('[data-cf-options="new"] [aria-label="Option 1"]').fill('Draft');
  await editor.getByRole('button', { name: '+ Add option' }).click();
  await editor.locator('[data-cf-options="new"] [aria-label="Option 2"]').fill('Active');
  await editor.getByRole('button', { name: '+ Add option' }).click();
  await editor.locator('[data-cf-options="new"] [aria-label="Option 3"]').fill('Shipped');
  await editor.getByRole('button', { name: 'Add field' }).click();
  await expect(editor.locator('[data-cf-row]')).toHaveCount(2);

  // 3. Number: Budget
  await editor.getByRole('button', { name: '+ Add custom field' }).click();
  await editor.getByLabel('New field name').fill('Budget');
  await editor.getByLabel('New field type').selectOption('number');
  await editor.getByRole('button', { name: 'Add field' }).click();
  await expect(editor.locator('[data-cf-row]')).toHaveCount(3);

  // 4. Checkbox: Approved
  await editor.getByRole('button', { name: '+ Add custom field' }).click();
  await editor.getByLabel('New field name').fill('Approved');
  await editor.getByLabel('New field type').selectOption('checkbox');
  await editor.getByRole('button', { name: 'Add field' }).click();
  await expect(editor.locator('[data-cf-row]')).toHaveCount(4);

  // Close List settings.
  await page.locator('.settings button[aria-label="Close"]').click();
  await expect(page.locator('.settings')).toHaveCount(0);

  // Open the card in List A and edit all 4 custom fields in the task modal.
  await page.locator(`[data-item="${itemA.id}"]`).click();
  const modalCf = page.locator('[data-custom-fields]');
  await expect(modalCf).toBeVisible();

  await modalCf.getByLabel('Client').fill('Harbor Labs');
  await modalCf.getByLabel('Client').press('Enter');
  await modalCf.getByLabel('Stage').selectOption('Active');
  await modalCf.getByLabel('Budget').fill('12500');
  await modalCf.getByLabel('Budget').press('Enter');
  await modalCf.getByLabel('Approved').check();
  await expect(modalCf.locator('[data-cf-type="checkbox"]')).toContainText('Yes');

  // Close modal, reload, and verify all 4 values persisted on the card.
  await page.locator('.tw button[aria-label="Close"]').click();
  await expect(page.locator('.tw')).toHaveCount(0);

  await page.reload();
  await expect(page.locator(`[data-item="${itemA.id}"]`)).toBeVisible();
  await page.locator(`[data-item="${itemA.id}"]`).click();
  await expect(modalCf.getByLabel('Client')).toHaveValue('Harbor Labs');
  await expect(modalCf.getByLabel('Stage')).toHaveValue('Active');
  await expect(modalCf.getByLabel('Budget')).toHaveValue('12500');
  await expect(modalCf.getByLabel('Approved')).toBeChecked();
  await page.locator('.tw button[aria-label="Close"]').click();

  // Switch to Table view, enable all 4 custom field columns in Customize, and edit inline.
  await page.locator('.toolbar .seg button', { hasText: 'Table' }).click();
  await expect(page.locator('.grid-table')).toBeVisible();
  await openCustomize(page);
  await expect(page.locator('[data-customize-custom-fields]')).toBeVisible();
  await setCustomizeChip(page, 'Client', true);
  await setCustomizeChip(page, 'Stage', true);
  await setCustomizeChip(page, 'Budget', true);
  await setCustomizeChip(page, 'Approved', true);
  await page.keyboard.press('Escape');

  const tableRow = page.locator(`tr[data-item="${itemA.id}"]`);
  await tableRow.hover();

  await tableRow.getByLabel('Client').fill('Northstar');
  await tableRow.getByLabel('Client').press('Enter');
  await tableRow.getByLabel('Stage').selectOption('Shipped');
  await tableRow.getByLabel('Budget').fill('18000');
  await tableRow.getByLabel('Budget').press('Enter');
  await tableRow.getByLabel('Approved').uncheck();

  // Wait for server persistence via API before reload, then verify in UI after reload.
  await expect
    .poll(async () => {
      const got = await api<{ custom_fields: Record<string, unknown> }>('GET', `/items/${itemA.id}`);
      return Object.values(got.custom_fields).map(String).sort();
    })
    .toEqual(['18000', 'false', 'Northstar', 'Shipped'].sort());

  await page.reload();
  await page.locator(`[data-item="${itemA.id}"]`).click();
  await expect(modalCf.getByLabel('Client')).toHaveValue('Northstar');
  await expect(modalCf.getByLabel('Stage')).toHaveValue('Shipped');
  await expect(modalCf.getByLabel('Budget')).toHaveValue('18000');
  await expect(modalCf.getByLabel('Approved')).not.toBeChecked();
  await page.locator('.tw button[aria-label="Close"]').click();

  // Navigate to List B and confirm strict list isolation (Customize, card modal, List settings).
  await page.goto(`/#/list/${listB.id}`);
  await expect(page.locator(`[data-item="${itemB.id}"]`)).toBeVisible();

  await page.locator('.toolbar .seg button', { hasText: 'Table' }).click();
  await openCustomize(page);
  await expect(page.locator('[data-customize-custom-fields]')).toHaveCount(0);
  await page.keyboard.press('Escape');

  await page.locator(`[data-item="${itemB.id}"]`).click();
  await expect(page.locator('.tw')).toBeVisible();
  await expect(page.locator('[data-custom-fields]')).toHaveCount(0);
  await page.locator('.tw button[aria-label="Close"]').click();

  await page.locator('button[aria-label="List settings"], button[title="List settings"]').first().click();
  await expect(page.locator('[data-custom-fields-editor]')).toContainText('No custom fields yet.');
});
