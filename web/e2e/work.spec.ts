// Productivity: the command palette, natural quick add, My Work, the inbox (live from an
// agent's comment), undo, j/k and g-chords.
import { expect, type Page } from '@playwright/test';
import { addDays } from '../src/lib/when';
import { today, WORKSPACE_TIMEZONE } from './seed';
import { api, calendarTest as test, screenshots, seed, signedIn } from './support';

const shot = screenshots();

interface Item {
  id: string;
  title: string;
  due_at: string | null;
  priority: string | null;
  tags: string[];
  list_id: string;
  archived_at: string | null;
}

async function scratch(name: string) {
  const section = await api<{ id: string }>('POST', '/sections', { name: `${name} section`, audience: 'work' });
  const list = await api<{ id: string }>('POST', '/lists', { section_id: section.id, name });
  return list.id;
}

const palette = (page: Page) => page.getByRole('dialog', { name: 'Search and commands' });

test('Ctrl+K finds a task by fuzzy title and opens it', async ({ page }) => {
  const listId = await scratch('Palette');
  await api('POST', '/items', { list_id: listId, title: 'Renew the insurance card' });
  await signedIn(page, '/', { ready: true });
  await page.keyboard.press('Control+k');
  await expect(palette(page)).toBeVisible();
  await page.keyboard.type('insurance crd');
  const row = palette(page).getByRole('listbox').getByRole('option').first();
  await expect(row).toContainText('Renew the insurance card');
  await shot(page, 'palette');
  await page.keyboard.press('Enter');
  await expect(palette(page)).toBeHidden();
  await expect(page.getByRole('dialog', { name: /Renew the insurance card/ })).toBeVisible();
});

test('Ctrl+K also searches task descriptions and chat on the server, grouped under the local matches', async ({ page }) => {
  const listId = await scratch('Deep search');
  await api('POST', '/items', { list_id: listId, title: 'Replace the bulb', body_md: 'The lighthouse keeper has spares' });
  await api('POST', `/channels/list:${listId}/messages`, { body_md: 'Ask the lighthouse keeper first' });
  await signedIn(page, '/', { ready: true });
  await page.keyboard.press('Control+k');
  await page.keyboard.type('lighthouse keeper');
  const dialog = palette(page);
  await expect(dialog.locator('[data-search-group="task"]')).toHaveText('Tasks');
  await expect(dialog.locator('[data-search-group="message"]')).toHaveText('Chat');
  await expect(dialog.getByRole('option', { name: /Replace the bulb/ })).toBeVisible();
  await dialog.getByRole('option', { name: /Ask the lighthouse keeper first/ }).click();
  await expect(page).toHaveURL(new RegExp(`#/chat/list:${listId}`));
  await expect(page.getByText('Ask the lighthouse keeper first')).toBeVisible();
});

test('palette commands: > narrows to commands and g-chords navigate', async ({ page }) => {
  await signedIn(page, '/', { ready: true });
  await page.keyboard.press('Control+k');
  await page.keyboard.type('>inbox');
  await expect(palette(page).getByRole('option').first()).toContainText('Go to Inbox');
  await page.keyboard.press('Enter');
  await expect(page).toHaveURL(/#\/inbox/);
  await expect(page.getByRole('heading', { name: 'Inbox' })).toBeVisible();
  await page.locator('body').click({ position: { x: 5, y: 5 } });
  await page.keyboard.press('g');
  await page.keyboard.press('h');
  await expect(page).toHaveURL(/#\/home/);
  await expect(page.getByRole('region', { name: 'My Work' })).toBeVisible();
});

test('quick add reads a natural date, time, priority and tag', async ({ page }) => {
  const listId = await scratch('Natural');
  await signedIn(page, `/#/list/${listId}`, { ready: true });
  const input = page.getByLabel('Quick add');
  await input.fill('Call the bank tomorrow 4pm #personal !high');
  await expect(page.locator('.qa-preview')).toContainText('due');
  await expect(page.locator('.qa-preview')).toContainText('4pm');
  await input.press('Enter');
  await expect.poll(async () => (await api<Item[]>('GET', `/items?list_id=${listId}`)).length).toBe(1);
  const [item] = await api<Item[]>('GET', `/items?list_id=${listId}`);
  expect(item.title).toBe('Call the bank');
  expect(item.priority).toBe('high');
  expect(item.tags).toEqual(['personal']);
  const due = new Date(item.due_at!);
  const hm = new Intl.DateTimeFormat('en-GB', {
    timeZone: WORKSPACE_TIMEZONE,
    hour: '2-digit',
    minute: '2-digit',
    hourCycle: 'h23',
  }).format(due);
  expect(hm).toBe('16:00');
});

test('quick add "every monday" makes a recurring rule', async ({ page }) => {
  const listId = await scratch('Repeats');
  await signedIn(page, `/#/list/${listId}`, { ready: true });
  await page.getByLabel('Quick add').fill('Take out recycling every monday 7am');
  await expect(page.locator('.qa-preview')).toContainText('every week on Monday');
  await page.getByLabel('Quick add').press('Enter');
  await expect(page.getByRole('alert')).toContainText('repeats every week on Monday');
  const rules = await api<{ list_id: string; title_template: string; rrule: string }[]>('GET', '/recurrences');
  const rule = rules.find((r) => r.list_id === listId)!;
  expect(rule.title_template).toBe('Take out recycling');
  expect(rule.rrule).toBe('FREQ=WEEKLY;BYDAY=MO');
});

test('an agent mention lands in the inbox live; opening it marks it read', async ({ page }) => {
  const listId = await scratch('Inbox');
  const item = await api<Item>('POST', '/items', { list_id: listId, title: 'Check the gutter quote' });
  await signedIn(page, '/#/inbox', { ready: true });
  await expect(page.getByRole('heading', { name: 'Inbox' })).toBeVisible();
  await api('POST', `/items/${item.id}/comments`, { body_md: 'Quote is in, @alex' }, seed().agent);
  const row = page.locator(`.inbox-row[data-item="${item.id}"]`);
  await expect(row).toBeVisible({ timeout: 3000 });
  await expect(row).toHaveClass(/unread/);
  await expect(row).toContainText('commented');
  await expect(page.getByRole('link', { name: /^Inbox \d+ unread/ })).toBeVisible();
  await shot(page, 'inbox');
  await row.locator('.inbox-main').click();
  await expect(page.getByRole('dialog', { name: /Check the gutter quote/ })).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(row).not.toHaveClass(/unread/);
  await row.getByRole('button', { name: 'Clear' }).click();
  await expect(row).toBeHidden();
});

test('My Work shows my tasks by due date', async ({ page }) => {
  const listId = await scratch('Mine');
  await api('POST', '/items', { list_id: listId, title: 'Mine today', assignees: ['alex'], due_at: today() });
  await api('POST', '/items', { list_id: listId, title: 'Mine late', assignees: ['alex'], due_at: addDays(today(), -2) });
  await api('POST', '/items', { list_id: listId, title: 'Not mine', assignees: ['agent'] });
  await signedIn(page, '/#/home', { ready: true });
  const region = page.getByRole('region', { name: 'My Work' });
  await expect(region.locator('[data-bucket="overdue"]')).toContainText('Mine late');
  await expect(region.locator('.work-main')).not.toContainText('Not mine');
  await expect(region.locator('.work-side')).toContainText('Not mine'); // delegated
  await shot(page, 'my-work');
  // j moves the cursor, e completes it, Ctrl+Z undoes that.
  await page.locator('body').click({ position: { x: 5, y: 5 } });
  await page.keyboard.press('j');
  const focused = page.locator('[data-item].kb-focus');
  await expect(focused).toHaveCount(1);
  const id = await focused.getAttribute('data-item');
  // Undo is remembered when the board gets the PATCH answer, which can come after the server
  // has already saved: wait for the answer, not just the saved state, before Ctrl+Z.
  const saved = page.waitForResponse((r) => r.request().method() === 'PATCH' && r.url().endsWith(`/items/${id}`));
  await page.keyboard.press('e');
  await saved;
  await expect.poll(async () => (await api<{ status: { kind: string } }>('GET', `/items/${id}`)).status.kind).toBe('done');
  await page.keyboard.press('Control+z');
  await expect.poll(async () => (await api<{ status: { kind: string } }>('GET', `/items/${id}`)).status.kind).not.toBe('done');
});

test('keyboard shortcut does not complete a card after navigating away or leaving hover', async ({ page }) => {
  const listId = await scratch('StaleFocus');
  const item = await api<Item>('POST', '/items', { list_id: listId, title: 'Check delivery' });
  await signedIn(page, `/#/list/${listId}`, { ready: true });
  const card = page.locator(`[data-item="${item.id}"]`);
  await expect(card).toBeVisible();

  // Hover then navigate to My Work (where the unassigned task is not shown): `e` must do nothing.
  await card.hover();
  await page.keyboard.press('g');
  await page.keyboard.press('h');
  await expect(page.getByRole('region', { name: 'My Work' })).toBeVisible();
  await expect(page.getByText('Check delivery')).toHaveCount(0);
  await page.mouse.move(1, 1);
  await page.keyboard.press('e');
  await page.waitForTimeout(250);
  expect((await api<{ status: { kind: string } }>('GET', `/items/${item.id}`)).status.kind).toBe('open');

  // Back on the list: hover then move the pointer off the card; `e` must still do nothing.
  await page.goto(`/#/list/${listId}`);
  await expect(card).toBeVisible();
  await card.hover();
  await page.mouse.move(1, 1);
  await page.keyboard.press('e');
  await page.waitForTimeout(250);
  expect((await api<{ status: { kind: string } }>('GET', `/items/${item.id}`)).status.kind).toBe('open');

  // Opening the task intentionally and pressing `e` still completes it.
  await card.click();
  await expect(page.getByRole('dialog', { name: /Check delivery/ })).toBeVisible();
  const saved = page.waitForResponse((r) => r.request().method() === 'PATCH' && r.url().endsWith(`/items/${item.id}`));
  await page.keyboard.press('e');
  await saved;
  await expect.poll(async () => (await api<{ status: { kind: string } }>('GET', `/items/${item.id}`)).status.kind).toBe('done');
});

for (const layout of ['board', 'table'] as const) {
  test(`j and k keep their place while the mouse rests over the ${layout}`, async ({ page }) => {
    const listId = await scratch(`Resting mouse ${layout}`);
    for (let n = 0; n < 24; n++) await api('POST', '/items', { list_id: listId, title: `Step ${String(n).padStart(2, '0')}` });
    await signedIn(page, `/#/list/${listId}`, { ready: true });
    if (layout === 'table') await page.getByRole('button', { name: 'Table', exact: true }).click();
    const rows = page.locator('main [data-item]');
    const focused = page.locator('main [data-item].kb-focus');
    const press = async (key: string) => {
      await page.keyboard.press(key);
      // Longer than Chromium takes to tell the page what a scroll moved under the mouse.
      await page.waitForTimeout(120);
      await expect(focused).toHaveCount(1);
      return focused.getAttribute('data-item');
    };

    // From a mouse resting on a card, j goes on from that card, and scrolling does not move it.
    const start = 4;
    await rows.nth(start).hover();
    const seen: (string | null)[] = [];
    for (let n = 0; n < 16; n++) seen.push(await press('j'));
    for (let n = 0; n < 16; n++) seen.push(await press('k'));
    // Read now: only the cards near the screen are built, and the walk built the rest it needed.
    const order = await rows.evaluateAll((els) => els.map((el) => (el as HTMLElement).dataset.item));
    expect(seen.map((id) => order.indexOf(id ?? ''))).toEqual([
      ...Array.from({ length: 16 }, (_, n) => start + 1 + n),
      ...Array.from({ length: 16 }, (_, n) => start + 15 - n),
    ]);

    // A mouse that moves takes over again; one that moves off the cards leaves the place alone.
    await rows.nth(7).hover();
    expect(await press('j')).toBe(order[8]);
    await page.mouse.move(1, 1);
    expect(await press('j')).toBe(order[9]);
  });
}

test('put away from the task window can be undone from the toast', async ({ page }) => {
  const listId = await scratch('Undo');
  const item = await api<Item>('POST', '/items', { list_id: listId, title: 'Keep me' });
  await signedIn(page, `/#/list/${listId}?task=${item.id}`, { ready: true });
  const modal = page.getByRole('dialog', { name: /Keep me/ });
  await expect(modal).toBeVisible();
  await modal.getByRole('button', { name: 'Task actions' }).click();
  await page.getByRole('menuitem', { name: 'Put away' }).click();
  const toast = page.getByRole('alert');
  await expect(toast).toContainText('Put away “Keep me”');
  await toast.getByRole('button', { name: 'Undo' }).click();
  await expect.poll(async () => (await api<Item>('GET', `/items/${item.id}`)).archived_at).toBeNull();
});

test('phone: My Work, the inbox bell and search are in the top bar', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await signedIn(page, '/#/home', { ready: true });
  await expect(page.getByRole('region', { name: 'My Work' })).toBeVisible();
  await expect(page.locator('.topbar .where')).toHaveText('My Work');
  await shot(page, 'mobile-my-work');
  await page.locator('.topbar').getByRole('button', { name: 'Search' }).click();
  await expect(palette(page)).toBeVisible();
  await shot(page, 'mobile-palette');
  await page.keyboard.press('Escape');
  await page.locator('.topbar .top-inbox').click();
  await expect(page.getByRole('heading', { name: 'Inbox' })).toBeVisible();
});
