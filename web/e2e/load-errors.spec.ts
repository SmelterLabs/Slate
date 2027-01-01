import { expect, test } from '@playwright/test';
import { api, countRequests, scrollToCard, seed, signIn } from './support';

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
  await scrollToCard(page, card);
  await expect(card).toBeVisible();
  await expect(page.getByRole('alert')).toContainText('Could not load tags');

  await page.route(`**/api/v1/items/${item.id}`, (route) =>
    route.fulfill({ status: 503, json: { detail: 'Task temporarily unavailable' } }),
  );
  await card.click();
  await expect(page.getByRole('alert')).toContainText('Could not load task details');
});

test('cards show before the agents list, and a view that needs its names waits for them', async ({ page }) => {
  const { sectionId } = seed();
  // An agent no card is assigned to: only the lists of accounts name it.
  const bot = await api<{ id: string }>('POST', '/accounts', { handle: 'other-agent', display_name: 'Other Agent', kind: 'agent' });
  const { token } = await api<{ token: string }>('POST', `/accounts/${bot.id}/tokens`, { label: 'e2e', scopes: ['read', 'write'] });
  const list = await api<{ id: string }>('POST', '/lists', { section_id: sectionId, name: 'Before the roster' });
  const make = (title: string, token?: string) => api('POST', '/items', { list_id: list.id, title }, token);
  await make('Filed by alex');
  await make('Filed by the agent', token);
  await api('POST', '/views', { scope_kind: 'list', scope_id: list.id, name: 'All cards', config: {} });
  const filed = await api<{ id: string }>('POST', '/views', {
    scope_kind: 'list', scope_id: list.id, name: 'From the agent',
    config: { filter: { op: 'and', rules: [{ field: 'created_by', cmp: 'is', value: ['other-agent'] }] } },
  });
  let release!: () => void;
  const held = new Promise<void>((r) => (release = r));
  for (const path of ['**/api/v1/agents?kind=all', '**/api/v1/accounts']) {
    await page.route(path, async (route) => {
      await held;
      await route.continue();
    });
  }
  await signIn(page);
  await page.goto(`/#/list/${list.id}`);
  const cards = page.locator('main .card');
  await expect(cards).toHaveCount(2);

  // Who `other-agent` is has not arrived: an outline, not "No tasks match" and not the wrong cards.
  await page.locator(`a[data-view="${filed.id}"]`).click();
  await expect(page.locator('main .skeleton-page')).toBeVisible();
  await expect(cards).toHaveCount(0);
  await expect(page.getByText('No tasks match')).toHaveCount(0);

  release();
  await expect(cards).toHaveCount(1);
  await expect(cards).toContainText('Filed by the agent');
  await expect(page.locator('main .skeleton-page')).toHaveCount(0);
  await api('PATCH', `/lists/${list.id}`, { archived: true });
  await api('PATCH', `/accounts/${bot.id}`, { disabled: true });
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

test('failed checklist mutations revert local state and restore add draft', async ({ page }) => {
  const { sectionId } = seed();
  const list = await api<{ id: string }>('POST', '/lists', { section_id: sectionId, name: 'Checklist rollback' });
  const item = await api<{ id: string }>('POST', '/items', {
    list_id: list.id,
    title: 'Checklist rollback task',
  });
  await api('POST', `/items/${item.id}/checklists`, {
    name: 'Launch steps',
    items: ['First step', 'Second step'],
  });

  await page.route('**/api/v1/checklists/*/items', (route) =>
    route.request().method() === 'POST'
      ? route.fulfill({ status: 503, json: { detail: 'Checklist add failed' } })
      : route.continue(),
  );
  await page.route('**/api/v1/checklist-items/*', (route) =>
    route.request().method() === 'PATCH'
      ? route.fulfill({ status: 503, json: { detail: 'Checklist item update failed' } })
      : route.continue(),
  );
  await page.route('**/api/v1/checklists/*', (route) =>
    route.request().method() === 'PATCH'
      ? route.fulfill({ status: 503, json: { detail: 'Checklist rename failed' } })
      : route.continue(),
  );

  await signIn(page);
  await page.goto(`/#/list/${list.id}?task=${item.id}`);
  const section = page.locator('section.checklist[aria-label="Checklist Launch steps"]');
  await expect(section).toBeVisible();

  // Add entry fails: temporary row disappears and draft is restored.
  const addInput = section.getByLabel('Add to Launch steps');
  await addInput.fill('Third step');
  await addInput.press('Enter');
  await expect(page.getByRole('alert')).toContainText('Checklist add failed');
  await expect(section.locator('li[data-entry]')).toHaveCount(2);
  await expect(addInput).toHaveValue('Third step');

  // Tick fails: checkbox reverts to unchecked.
  const firstBox = section.getByLabel('Done: First step');
  await firstBox.click();
  await expect(page.getByRole('alert')).toContainText('Checklist item update failed');
  await expect(firstBox).not.toBeChecked();

  // Inline edit fails: entry title reverts.
  await section.getByRole('button', { name: 'First step', exact: true }).click();
  const editInput = section.getByLabel('Checklist item');
  await editInput.fill('Edited step');
  await editInput.press('Enter');
  await expect(page.getByRole('alert')).toContainText('Checklist item update failed');
  await expect(section.getByRole('button', { name: 'First step', exact: true })).toBeVisible();

  // Checklist rename fails: heading reverts.
  await section.getByRole('button', { name: 'Launch steps', exact: true }).click();
  const renameInput = section.getByLabel('Checklist name');
  await renameInput.fill('Renamed steps');
  await renameInput.press('Enter');
  await expect(page.getByRole('alert')).toContainText('Checklist rename failed');
  await expect(section.getByRole('button', { name: 'Launch steps', exact: true })).toBeVisible();
  await api('PATCH', `/lists/${list.id}`, { archived: true });
});

test('a failed Approve and close restores the row in Needs you', async ({ page }) => {
  const { agent, sectionId } = seed();
  const list = await api<{ id: string }>('POST', '/lists', { section_id: sectionId, name: 'Review rollback' });
  const review = await api<{ id: string }>('POST', '/items', {
    list_id: list.id,
    title: 'Review rollback card',
    assignees: ['agent'],
  });
  await api('POST', `/items/${review.id}/report`, { state: 'review', status: 'Ready to check' }, agent);

  await page.route(`**/api/v1/items/${review.id}`, (route) =>
    route.request().method() === 'PATCH'
      ? route.fulfill({ status: 503, json: { detail: 'Could not close the card' } })
      : route.fallback(),
  );

  await signIn(page);
  await page.goto('/#/home');
  const row = page.locator(`section.needs [data-item="${review.id}"]`);
  await expect(row).toBeVisible();
  await row.locator('[data-approve]').click();
  await expect(page.getByRole('alert')).toContainText('Could not close the card');
  await expect(row).toBeVisible();
  await api('PATCH', `/lists/${list.id}`, { archived: true });
});

test('Command Palette shows loading and error states, blocks Enter while loading, and retries', async ({ page }) => {
  const { sectionId } = seed();
  const list = await api<{ id: string }>('POST', '/lists', { section_id: sectionId, name: 'Palette status' });
  const item = await api<{ id: string }>('POST', '/items', {
    list_id: list.id,
    title: 'Database upgrade',
  });
  await api('POST', `/items/${item.id}/comments`, { body_md: 'Notes for migrationcutover77' });

  let releaseFirst!: () => void;
  const firstHeld = new Promise<void>((r) => {
    releaseFirst = r;
  });
  let searchCalls = 0;
  await page.route('**/api/v1/search*', async (route) => {
    searchCalls += 1;
    if (searchCalls === 1) {
      await firstHeld;
      await route.fulfill({ status: 503, json: { detail: 'Could not reach the workspace search service.' } });
      return;
    }
    await route.continue();
  });

  const itemCreates = countRequests(page, 'POST', '/items');

  await signIn(page);
  await page.goto(`/#/list/${list.id}`);
  await page.keyboard.press('Control+k');
  const input = page.locator('.palette input');
  await expect(input).toBeVisible();
  await input.fill('migrationcutover77');

  // Loading state is shown and pressing Enter does not create a task.
  await expect(page.locator('[data-search-status="loading"]')).toContainText('Searching workspace...');
  await expect(page.locator('.palette-row.create')).toHaveAttribute('aria-selected', 'false');
  await page.keyboard.press('Enter');
  await expect(page.locator('.palette')).toBeVisible();
  expect(itemCreates()).toBe(0);

  // Release failure: error notice appears with Retry, + Create stays unselected.
  releaseFirst();
  const errRow = page.locator('[data-search-status="error"]');
  await expect(errRow).toContainText('Search unavailable. Could not reach the workspace search service.');
  await expect(page.locator('.palette-row.create')).toHaveAttribute('aria-selected', 'false');
  await page.keyboard.press('Enter');
  expect(itemCreates()).toBe(0);

  // Retry succeeds and shows the remote hit.
  await errRow.getByRole('button', { name: 'Retry' }).click();
  await expect(page.locator('.palette-row.remote', { hasText: 'Database upgrade' })).toBeVisible();
  await expect(errRow).toHaveCount(0);
  await api('PATCH', `/lists/${list.id}`, { archived: true });
});

test('Docs search shows loading, falls back to title matches on error, and retries', async ({ page }) => {
  await api('POST', '/docs', { title: 'Runbook alpha', body_md: 'Routine steps' });
  await api('POST', '/docs', { title: 'Hidden body match', body_md: 'Contains quartzdocs99 token' });

  let releaseFirst!: () => void;
  const firstHeld = new Promise<void>((r) => {
    releaseFirst = r;
  });
  let docSearchCalls = 0;
  await page.route('**/api/v1/docs?*', async (route) => {
    const url = new URL(route.request().url());
    if (!url.searchParams.has('q')) {
      await route.continue();
      return;
    }
    docSearchCalls += 1;
    if (docSearchCalls === 1) {
      await firstHeld;
      await route.fulfill({ status: 503, json: { detail: 'Doc search down' } });
      return;
    }
    await route.continue();
  });

  await signIn(page);
  await page.goto('/#/docs');
  const searchInput = page.getByLabel('Search docs');
  await expect(searchInput).toBeVisible();
  await searchInput.fill('quartzdocs99');

  // While loading, status row shows and empty-state text is suppressed.
  await expect(page.locator('[data-docs-search-status="loading"]')).toContainText('Searching pages and files...');
  await expect(page.getByText('No page or file matches.')).toHaveCount(0);

  // On failure, notice with Retry appears.
  releaseFirst();
  const errRow = page.locator('[data-docs-search-status="error"]');
  await expect(errRow).toContainText('Full-text search unavailable. Showing title matches.');

  // Clicking Retry recovers and returns the body match.
  await errRow.getByRole('button', { name: 'Retry' }).click();
  await expect(page.locator('.docs-hits', { hasText: 'Hidden body match' })).toBeVisible();
  await expect(errRow).toHaveCount(0);
});
