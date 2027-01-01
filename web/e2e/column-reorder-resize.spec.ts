// End-to-end tests for column drag-to-reorder, drag-to-resize, double-click width reset,
// Customize order preservation, draft + saved persistence across reload, and non-regression of
// header click-to-sort and row drag-and-drop in both Table and List views.
import { expect, test, type Locator, type Page } from '@playwright/test';
import { api, screenshots, signedIn } from './support';

const shot = screenshots('SLATE_COL_SHOTS');

test.use({ viewport: { width: 1600, height: 960 } });

const cleanupSections: string[] = [];

test.beforeEach(() => api('PATCH', '/me/prefs', { last_view: null, view_drafts: null }));
test.afterEach(() => api('PATCH', '/me/prefs', { last_view: null, view_drafts: null }));
test.afterAll(async () => {
  for (const id of cleanupSections.splice(0)) {
    await api('PATCH', `/sections/${id}`, { archived: true });
  }
});

interface ColumnLab {
  listId: string;
  clientFieldId: string;
  budgetFieldId: string;
  alphaId: string;
  betaId: string;
  tableViewId: string;
  listViewId: string;
}

async function setupLab(tag: string): Promise<ColumnLab> {
  const sec = await api<{ id: string }>('POST', '/sections', {
    name: `Col E2E ${tag}`,
    audience: 'work',
  });
  cleanupSections.push(sec.id);
  const lst = await api<{ id: string }>('POST', '/lists', {
    section_id: sec.id,
    name: 'Project Board',
    statuses: [
      { name: 'To do', kind: 'open' },
      { name: 'In progress', kind: 'active' },
      { name: 'Done', kind: 'done' },
    ],
  });
  const clientField = await api<{ id: string }>('POST', `/lists/${lst.id}/custom-fields`, {
    name: 'Client',
    field_type: 'text',
  });
  const budgetField = await api<{ id: string }>('POST', `/lists/${lst.id}/custom-fields`, {
    name: 'Budget',
    field_type: 'number',
  });

  const alpha = await api<{ id: string }>('POST', '/items', {
    list_id: lst.id,
    title: 'Alpha — Launch customer onboarding portal',
    priority: 'low',
    custom_fields: {
      [clientField.id]: 'Northstar Consulting Group — Enterprise',
      [budgetField.id]: 18500,
    },
  });
  const beta = await api<{ id: string }>('POST', '/items', {
    list_id: lst.id,
    title: 'Beta — Prepare quarterly budget summary',
    priority: 'urgent',
    tags: ['planning'],
    custom_fields: {
      [clientField.id]: 'Harbor Labs',
      [budgetField.id]: 4200,
    },
  });

  const initialCols = ['status', 'assignees', 'due', 'priority', 'tags', `cf:${clientField.id}`];
  const tableView = await api<{ id: string }>('POST', '/views', {
    name: 'Saved Table',
    scope_kind: 'list',
    scope_id: lst.id,
    config: { layout: 'table', group_by: 'status', columns: initialCols },
  });
  const listView = await api<{ id: string }>('POST', '/views', {
    name: 'Saved List',
    scope_kind: 'list',
    scope_id: lst.id,
    config: { layout: 'list', group_by: 'status', columns: initialCols },
  });

  return {
    listId: lst.id,
    clientFieldId: clientField.id,
    budgetFieldId: budgetField.id,
    alphaId: alpha.id,
    betaId: beta.id,
    tableViewId: tableView.id,
    listViewId: listView.id,
  };
}

async function openCustomize(page: Page) {
  await page.locator('button[title="Customize"]').click();
  await expect(page.getByLabel('Customize view')).toBeVisible();
}

async function setCustomizeChip(page: Page, label: string, wantOn: boolean) {
  const chip = page.locator('[aria-label="Customize view"] .cz-chip', { hasText: label }).first();
  const box = chip.locator('input[role="switch"]');
  await expect(box).toBeVisible();
  if ((await box.isChecked()) !== wantOn) await chip.click();
  await expect(box).toBeChecked({ checked: wantOn });
}

async function dragColumn(
  page: Page,
  from: Locator,
  to: Locator,
  edge: 'before' | 'after',
  onHover?: () => Promise<void>,
) {
  const a = (await from.boundingBox())!;
  const b = (await to.boundingBox())!;
  const startX = a.x + Math.min(a.width * 0.4, Math.max(14, a.width - 18));
  const startY = a.y + a.height / 2;
  const targetX =
    edge === 'before'
      ? b.x + Math.min(12, b.width * 0.25)
      : b.x + Math.max(b.width - 12, b.width * 0.75);
  const targetY = b.y + b.height / 2;

  await page.mouse.move(startX, startY);
  await page.mouse.down();
  await page.mouse.move(startX + (targetX > startX ? 10 : -10), startY, { steps: 4 });
  await page.mouse.move(targetX, targetY, { steps: 16 });
  await expect(to).toHaveClass(edge === 'before' ? /col-drop-before/ : /col-drop-after/);
  await onHover?.();
  await page.mouse.up();
}

async function resizeColumn(page: Page, handle: Locator, deltaX: number) {
  await handle.scrollIntoViewIfNeeded();
  const box = (await handle.boundingBox())!;
  const startX = box.x + box.width / 2;
  const startY = box.y + box.height / 2;
  await page.mouse.move(startX, startY);
  await page.mouse.down();
  await page.mouse.move(startX + deltaX, startY, { steps: 12 });
  await page.mouse.up();
}

async function dragRowToGroup(page: Page, row: Locator, groupHead: Locator) {
  const a = (await row.boundingBox())!;
  const b = (await groupHead.boundingBox())!;
  const startX = a.x + 80;
  const startY = a.y + a.height / 2;
  await page.mouse.move(startX, startY);
  await page.mouse.down();
  await page.mouse.move(startX + 10, startY + 6, { steps: 4 });
  await page.mouse.move(b.x + 80, b.y + b.height / 2, { steps: 16 });
  await expect(groupHead).toHaveClass(/over/);
  await page.mouse.up();
}

async function colOrder(locator: Locator): Promise<string[]> {
  return locator.evaluateAll((els) => els.map((el) => el.getAttribute('data-col') ?? ''));
}

async function widthOf(locator: Locator): Promise<number> {
  return Math.round((await locator.boundingBox())!.width);
}

test('Table view: drag-reorder, drag-resize, double-click reset, Customize order, persistence, sort and row drag', async ({
  page,
}) => {
  const lab = await setupLab('Table');
  const cfClient = `cf:${lab.clientFieldId}`;
  const cfBudget = `cf:${lab.budgetFieldId}`;

  await signedIn(page, `/#/list/${lab.listId}/v/${lab.tableViewId}`, { ready: true, live: true });
  await expect(page.locator('table.grid-table')).toBeVisible();

  const headerCols = page.locator('.grid-table thead th[data-col]');
  const titleHead = page.locator('.grid-table thead th[data-col-head="title"]');
  await expect(titleHead).toContainText('Name');
  expect(await colOrder(headerCols)).toEqual(['status', 'assignees', 'due', 'priority', 'tags', cfClient]);

  // 1. Reorder custom field column before Status, and Priority after Status (Title stays pinned first).
  await dragColumn(
    page,
    page.locator(`.grid-table thead th[data-col="${cfClient}"]`),
    page.locator('.grid-table thead th[data-col="status"]'),
    'before',
    async () => {
      await shot(page, '01-table-column-drop-indicator', { selector: '.table-wrap' });
    },
  );
  await expect.poll(() => colOrder(headerCols)).toEqual([cfClient, 'status', 'assignees', 'due', 'priority', 'tags']);

  await dragColumn(
    page,
    page.locator('.grid-table thead th[data-col="priority"]'),
    page.locator('.grid-table thead th[data-col="status"]'),
    'after',
  );
  await expect.poll(() => colOrder(headerCols)).toEqual([cfClient, 'status', 'priority', 'assignees', 'due', 'tags']);

  // Name/Title header stays first in the row.
  await expect(page.locator('.grid-table thead tr').first().locator('th').first()).toHaveAttribute(
    'data-col-head',
    'title',
  );

  // Toggling a column in Customize appends new columns and removes hidden ones without re-sorting.
  await openCustomize(page);
  await setCustomizeChip(page, 'Budget', true);
  await setCustomizeChip(page, 'Assignees', false);
  await page.keyboard.press('Escape');
  await expect.poll(() => colOrder(headerCols)).toEqual([cfClient, 'status', 'priority', 'due', 'tags', cfBudget]);

  // 2. Resize Title/Name (widen), Client custom field (widen), and Priority (narrow).
  const initialTitleW = await widthOf(titleHead);
  const clientHead = page.locator(`.grid-table thead th[data-col="${cfClient}"]`);
  const prioHead = page.locator('.grid-table thead th[data-col="priority"]');
  const initialClientW = await widthOf(clientHead);
  const initialPrioW = await widthOf(prioHead);

  await resizeColumn(page, page.locator('.grid-table [data-col-resize="title"]'), 110);
  await resizeColumn(page, page.locator(`.grid-table [data-col-resize="${cfClient}"]`), 120);
  await resizeColumn(page, page.locator('.grid-table [data-col-resize="priority"]'), -40);

  const widenedTitleW = await widthOf(titleHead);
  const widenedClientW = await widthOf(clientHead);
  const narrowedPrioW = await widthOf(prioHead);
  expect(widenedTitleW).toBeGreaterThan(initialTitleW + 70);
  expect(widenedClientW).toBeGreaterThan(initialClientW + 70);
  expect(narrowedPrioW).toBeLessThan(initialPrioW - 20);

  await shot(page, '02-table-reordered-and-resized', { selector: '.table-wrap' });

  // Double-click Priority resize handle to reset it to default width.
  await page.locator('.grid-table [data-col-resize="priority"]').dblclick();
  await expect.poll(() => widthOf(prioHead)).toBeGreaterThan(narrowedPrioW + 15);

  // 3a. Draft persistence across reload (before saving the view).
  await expect
    .poll(async () => {
      const me = await api<{ prefs: { view_drafts?: Record<string, { columns?: string[]; column_widths?: Record<string, number> }> } }>(
        'GET',
        '/me',
      );
      return me.prefs.view_drafts?.[lab.tableViewId];
    })
    .toMatchObject({
      columns: [cfClient, 'status', 'priority', 'due', 'tags', cfBudget],
      column_widths: {
        title: expect.any(Number),
        [cfClient]: expect.any(Number),
      },
    });

  await page.reload();
  await expect(page.locator('table.grid-table')).toBeVisible();
  expect(await colOrder(headerCols)).toEqual([cfClient, 'status', 'priority', 'due', 'tags', cfBudget]);
  expect(Math.abs((await widthOf(titleHead)) - widenedTitleW)).toBeLessThanOrEqual(4);
  expect(Math.abs((await widthOf(clientHead)) - widenedClientW)).toBeLessThanOrEqual(4);

  // 3b. Save the view and confirm persistence across reload (with draft cleared).
  await page.getByRole('button', { name: 'Save', exact: true }).click();
  await expect
    .poll(async () => {
      const saved = await api<{ config: { columns?: string[]; column_widths?: Record<string, number> } }>(
        'GET',
        `/views/${lab.tableViewId}`,
      );
      return saved.config;
    })
    .toMatchObject({
      columns: [cfClient, 'status', 'priority', 'due', 'tags', cfBudget],
      column_widths: {
        title: expect.any(Number),
        [cfClient]: expect.any(Number),
      },
    });

  await page.reload();
  await expect(page.locator('table.grid-table')).toBeVisible();
  expect(await colOrder(headerCols)).toEqual([cfClient, 'status', 'priority', 'due', 'tags', cfBudget]);
  expect(Math.abs((await widthOf(titleHead)) - widenedTitleW)).toBeLessThanOrEqual(4);
  expect(Math.abs((await widthOf(clientHead)) - widenedClientW)).toBeLessThanOrEqual(4);

  // 4. Existing click-to-sort and row drag-and-drop still work without regressions.
  await page.locator('.grid-table thead th[data-col="priority"] button').click();
  await expect(page.locator('.grid-table thead th[data-col="priority"]')).toHaveAttribute('aria-sort', 'ascending');
  await page.locator('.grid-table thead th[data-col="priority"] button').click();
  await expect(page.locator('.grid-table thead th[data-col="priority"]')).toHaveAttribute('aria-sort', 'descending');
  const firstRowTitle = await page.locator('.grid-table tbody tr.t-row').first().locator('.t-title-text').textContent();
  expect(firstRowTitle).toContain('Beta');

  const inProgressHead = page.locator('.grid-table .group-head', { hasText: 'In progress' });
  await dragRowToGroup(page, page.locator(`tr[data-item="${lab.alphaId}"]`), inProgressHead);
  await expect
    .poll(async () => (await api<{ status: { name: string } }>('GET', `/items/${lab.alphaId}`)).status.name)
    .toBe('In progress');

  // 5. In narrowed resized Table columns, TagEditor suggestions and DatePicker popovers remain
  //    visible, unclipped, and clickable (portaled above the table).
  const dueHead = page.locator('.grid-table thead th[data-col="due"]');
  const tagsHead = page.locator('.grid-table thead th[data-col="tags"]');
  await resizeColumn(page, page.locator('.grid-table [data-col-resize="due"]'), -60);
  await resizeColumn(page, page.locator('.grid-table [data-col-resize="tags"]'), -100);
  expect(await widthOf(dueHead)).toBeLessThanOrEqual(110);
  expect(await widthOf(tagsHead)).toBeLessThanOrEqual(120);

  const alphaRow = page.locator(`tr[data-item="${lab.alphaId}"]`);
  await alphaRow.hover();

  const tagInput = alphaRow.locator('td[data-col="tags"] input[aria-label="Add tag"]');
  await tagInput.click();
  const suggest = page.locator('ul.suggest.floating[role="listbox"]');
  await expect(suggest).toBeVisible();
  const suggestBox = (await suggest.boundingBox())!;
  expect(suggestBox.width).toBeGreaterThanOrEqual(140);
  expect(suggestBox.height).toBeGreaterThan(20);
  await suggest.getByRole('button', { name: '#planning' }).click();
  await expect
    .poll(async () => (await api<{ tags: string[] }>('GET', `/items/${lab.alphaId}`)).tags)
    .toContain('planning');

  const dueTrigger = alphaRow.locator('td[data-col="due"] .datepick-value');
  await dueTrigger.click();
  const datePop = page.locator('.datepick-pop.floating');
  await expect(datePop).toBeVisible();
  const dateBox = (await datePop.boundingBox())!;
  expect(dateBox.width).toBeGreaterThanOrEqual(220);
  expect(dateBox.x + dateBox.width).toBeLessThanOrEqual(1600);
  await expect(datePop.locator('input[type="date"]')).toBeVisible();
  await expect(datePop.getByRole('button', { name: 'Done', exact: true })).toBeVisible();
  // Opening the time list expands the picker; it must remain inside the viewport.
  await datePop.locator('[aria-label="Due time"]').click();
  await expect(datePop.locator('[role="listbox"]')).toBeVisible();
  const expandedBox = (await datePop.boundingBox())!;
  expect(expandedBox.y).toBeGreaterThanOrEqual(0);
  expect(expandedBox.y + expandedBox.height).toBeLessThanOrEqual(960);
  await datePop.getByRole('button', { name: 'Tomorrow', exact: true }).click();
  await expect
    .poll(async () => (await api<{ due_at: string | null }>('GET', `/items/${lab.alphaId}`)).due_at)
    .not.toBeNull();
});

test('Table view: widths held after a resize stay out of the next Table view tab', async ({ page }) => {
  const lab = await setupLab('Switch');
  await api('POST', '/views', {
    name: 'Other Table',
    scope_kind: 'list',
    scope_id: lab.listId,
    config: {
      layout: 'table',
      group_by: 'status',
      columns: ['status', 'due', 'priority', 'tags'],
      column_widths: { title: 300 },
    },
  });
  await signedIn(page, `/#/list/${lab.listId}/v/${lab.tableViewId}`, { ready: true, live: true });
  const resized = page.locator('.grid-table thead th.col-resized');
  await expect(page.locator('table.grid-table')).toBeVisible();

  await resizeColumn(page, page.locator('.grid-table [data-col-resize="due"]'), 60);
  // Every column is held where it was, so nothing moves on release.
  await expect(resized).toHaveCount(7);

  await page.getByRole('tab', { name: 'Other Table' }).click();
  await expect(page.locator('.grid-table thead th[data-col]')).toHaveCount(4);
  await expect(resized).toHaveCount(1);
  await expect(resized).toHaveAttribute('data-col-head', 'title');
  await shot(page, '04-other-table-keeps-own-widths', { selector: '.table-wrap' });
});

test('Table view at 390px phone width: tag suggestions stay inside the viewport and pick a suggestion', async ({
  page,
}) => {
  const lab = await setupLab('PhoneTags');
  await page.setViewportSize({ width: 390, height: 844 });
  await signedIn(page, `/#/list/${lab.listId}/v/${lab.tableViewId}`, { ready: true, live: true });
  await expect(page.locator('table.grid-table')).toBeVisible();

  const alphaRow = page.locator(`tr[data-item="${lab.alphaId}"]`);
  const tagsCell = alphaRow.locator('td[data-col="tags"]');
  await tagsCell.scrollIntoViewIfNeeded();
  await alphaRow.hover();

  const tagInput = tagsCell.locator('input[aria-label="Add tag"]');
  await expect(tagInput).toBeVisible();
  await tagInput.click();

  const suggest = page.locator('ul.suggest.floating[role="listbox"]');
  await expect(suggest).toBeVisible();
  const box = (await suggest.boundingBox())!;
  expect(box.x).toBeGreaterThanOrEqual(0);
  expect(box.y).toBeGreaterThanOrEqual(0);
  expect(box.x + box.width).toBeLessThanOrEqual(390);
  expect(box.y + box.height).toBeLessThanOrEqual(844);

  await suggest.getByRole('button', { name: '#planning' }).click();
  await expect
    .poll(async () => (await api<{ tags: string[] }>('GET', `/items/${lab.alphaId}`)).tags)
    .toContain('planning');
});

test('List view: drag-reorder, drag-resize, double-click reset, Customize order, persistence, sort and row drag', async ({
  page,
}) => {
  const lab = await setupLab('List');
  const cfClient = `cf:${lab.clientFieldId}`;
  const cfBudget = `cf:${lab.budgetFieldId}`;

  await signedIn(page, `/#/list/${lab.listId}/v/${lab.listViewId}`, { ready: true, live: true });
  await expect(page.locator('.table .row.head')).toBeVisible();

  const headerCols = page.locator('.table .row.head [data-col]');
  const titleHead = page.locator('.table .row.head [data-col-head="title"]');
  // Grouped by status hides the redundant Status column in List view.
  expect(await colOrder(headerCols)).toEqual(['assignees', 'due', 'priority', 'tags', cfClient]);

  // 1. Reorder custom field before Assignees and sortable Priority after Due (Title stays first).
  await dragColumn(
    page,
    page.locator(`.table .row.head [data-col="${cfClient}"]`),
    page.locator('.table .row.head [data-col="assignees"]'),
    'before',
  );
  await expect.poll(() => colOrder(headerCols)).toEqual([cfClient, 'assignees', 'due', 'priority', 'tags']);

  await dragColumn(
    page,
    page.locator('.table .row.head [data-col="priority"]'),
    page.locator('.table .row.head [data-col="assignees"]'),
    'after',
  );
  await expect.poll(() => colOrder(headerCols)).toEqual([cfClient, 'assignees', 'priority', 'due', 'tags']);
  await expect(page.locator('.table .row.head > .cell').first()).toHaveAttribute('data-col-head', 'title');

  // Toggling columns in Customize keeps custom order and preserves hidden Status column.
  await openCustomize(page);
  await setCustomizeChip(page, 'Budget', true);
  await setCustomizeChip(page, 'Tags', false);
  await page.keyboard.press('Escape');
  await expect.poll(() => colOrder(headerCols)).toEqual([cfClient, 'assignees', 'priority', 'due', cfBudget]);

  // 2. Resize Title (narrow then widen), Client custom field (widen), and Due (narrow).
  const clientHead = page.locator(`.table .row.head [data-col="${cfClient}"]`);
  const dueHead = page.locator('.table .row.head [data-col="due"]');
  const initialTitleW = await widthOf(titleHead);
  const initialClientW = await widthOf(clientHead);
  const initialDueW = await widthOf(dueHead);

  await resizeColumn(page, page.locator('.table [data-col-resize="title"]'), -80);
  const narrowedTitleW = await widthOf(titleHead);
  expect(narrowedTitleW).toBeLessThan(initialTitleW - 40);

  await resizeColumn(page, page.locator(`.table [data-col-resize="${cfClient}"]`), 110);
  await resizeColumn(page, page.locator('.table [data-col-resize="due"]'), -50);

  const widenedClientW = await widthOf(clientHead);
  const narrowedDueW = await widthOf(dueHead);
  expect(widenedClientW).toBeGreaterThan(initialClientW + 70);
  expect(narrowedDueW).toBeLessThan(initialDueW - 30);

  // Header and ItemRow cell stay aligned at the resized width.
  const firstRowClient = page.locator(`.table .row[data-item="${lab.alphaId}"] [data-col="${cfClient}"]`);
  expect(Math.abs((await widthOf(firstRowClient)) - widenedClientW)).toBeLessThanOrEqual(2);

  await shot(page, '03-list-reordered-and-resized', { selector: '.table' });

  // Double-click Due resize handle resets it back to default width.
  await page.locator('.table [data-col-resize="due"]').dblclick();
  await expect.poll(() => widthOf(dueHead)).toBeGreaterThan(narrowedDueW + 30);

  // 3a. Draft persistence across reload (before saving).
  await expect
    .poll(async () => {
      const me = await api<{ prefs: { view_drafts?: Record<string, { columns?: string[]; column_widths?: Record<string, number> }> } }>(
        'GET',
        '/me',
      );
      return me.prefs.view_drafts?.[lab.listViewId];
    })
    .toMatchObject({
      columns: ['status', cfClient, 'assignees', 'priority', 'due', cfBudget],
      column_widths: {
        title: expect.any(Number),
        [cfClient]: expect.any(Number),
      },
    });

  await page.reload();
  await expect(page.locator('.table .row.head')).toBeVisible();
  expect(await colOrder(headerCols)).toEqual([cfClient, 'assignees', 'priority', 'due', cfBudget]);
  expect(Math.abs((await widthOf(titleHead)) - narrowedTitleW)).toBeLessThanOrEqual(4);
  expect(Math.abs((await widthOf(clientHead)) - widenedClientW)).toBeLessThanOrEqual(4);

  // 3b. Save the view and confirm persistence across reload.
  await page.getByRole('button', { name: 'Save', exact: true }).click();
  await expect
    .poll(async () => {
      const saved = await api<{ config: { columns?: string[]; column_widths?: Record<string, number> } }>(
        'GET',
        `/views/${lab.listViewId}`,
      );
      return saved.config;
    })
    .toMatchObject({
      columns: ['status', cfClient, 'assignees', 'priority', 'due', cfBudget],
      column_widths: {
        title: expect.any(Number),
        [cfClient]: expect.any(Number),
      },
    });

  await page.reload();
  await expect(page.locator('.table .row.head')).toBeVisible();
  expect(await colOrder(headerCols)).toEqual([cfClient, 'assignees', 'priority', 'due', cfBudget]);
  expect(Math.abs((await widthOf(titleHead)) - narrowedTitleW)).toBeLessThanOrEqual(4);
  expect(Math.abs((await widthOf(clientHead)) - widenedClientW)).toBeLessThanOrEqual(4);

  // 4. Existing click-to-sort and row drag-and-drop still work without regressions.
  await page.locator('.table .row.head [data-col="priority"] button').click();
  await page.locator('.table .row.head [data-col="priority"] button').click();
  const firstListTitle = await page.locator('.table .row[data-item]').first().locator('.row-title').textContent();
  expect(firstListTitle).toContain('Beta');

  const inProgressHead = page.locator('.table .group-head', { hasText: 'In progress' });
  await dragRowToGroup(page, page.locator(`.table .row[data-item="${lab.alphaId}"]`), inProgressHead);
  await expect
    .poll(async () => (await api<{ status: { name: string } }>('GET', `/items/${lab.alphaId}`)).status.name)
    .toBe('In progress');

  // At 1024px and below, List switches to its compact grid so inactive resize handles are hidden.
  await page.setViewportSize({ width: 1024, height: 900 });
  await expect(page.locator('.table .row.head [data-col-resize="title"]')).toBeHidden();
});
