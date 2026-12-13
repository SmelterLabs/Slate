import { expect, type Page } from '@playwright/test';
import { today } from './seed';
import { addDays } from '../src/lib/when';
import { api, calendarTest as test, screenshots, seed, signIn } from './support';

const shot = screenshots('SLATE_PARITY_SHOTS');

// ClickUp parity: the Table layout, dependencies and the tag manager.
// Builds its own section and list so it does not disturb the other specs' data.

interface Built {
  listId: string;
  ids: Record<string, string>;
}

let built: Built | null = null;
async function setup(): Promise<Built> {
  if (built) return built;
  // A failed test restarts the worker, losing `built`; the server's data survives, so find it.
  const lists = await api<{ id: string; name: string }[]>('GET', '/lists');
  const existing = lists.find((l) => l.name === 'Projects');
  if (existing) {
    const items = await api<{ id: string; title: string }[]>('GET', `/items?list_id=${existing.id}`);
    const ids: Record<string, string> = {};
    for (const i of items) ids[i.title] = i.id;
    built = { listId: existing.id, ids };
    return built;
  }
  const section = await api<{ id: string }>('POST', '/sections', { name: 'Parity', audience: 'work' });
  const list = await api<{ id: string }>('POST', '/lists', { section_id: section.id, name: 'Projects' });
  const ids: Record<string, string> = {};
  for (const [title, extra] of [
    ['Plan the deck', { due_at: today(), tags: ['parity-a'] }],
    ['Build the deck', { due_at: addDays(today(), 2), tags: ['parity-b'] }],
    ['Paint the shed', {}],
  ] as const) {
    ids[title] = (await api<{ id: string }>('POST', '/items', { list_id: list.id, title, ...extra })).id;
  }
  built = { listId: list.id, ids };
  return built;
}

async function openList(page: Page, listId: string) {
  await signIn(page);
  await page.goto(`/#/list/${listId}`);
  await expect(page.locator('.list-page')).toBeVisible();
}

test.use({ viewport: { width: 1600, height: 1000 } });

test('Table: edit the title in place and show item counts', async ({ page }) => {
  const b = await setup();
  await openList(page, b.listId);
  await page.getByRole('button', { name: 'Table', exact: true }).click();
  const row = page.locator('tr.t-row', { hasText: 'Build the deck' });
  await expect(row).toBeVisible();
  await row.hover();
  // The name opens the task window, as on the board; the pencil renames in place.
  await row.getByRole('button', { name: 'Build the deck', exact: true }).click();
  await expect(page.locator('.tw')).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(page.locator('.tw')).toHaveCount(0);
  await row.hover();
  await row.getByRole('button', { name: 'Rename Build the deck' }).click();
  // While editing, the title is an input's value, not text, so find the row by id.
  const editing = page.locator(`tr.t-row[data-item="${b.ids['Build the deck']}"]`);
  await editing.getByLabel('Title').fill('Build the big deck');
  await editing.getByLabel('Title').press('Enter');
  await expect(page.locator('tr.t-row', { hasText: 'Build the big deck' })).toBeVisible();

  const totals = page.locator('tr.t-total').first();
  await expect(totals).toHaveText('3 items');

  // An agent's write lands in the table live.
  await api('PATCH', `/items/${b.ids['Paint the shed']}`, { priority: 'high' }, seed().agent);
  await expect(page.locator('tr.t-row.prio-stripe-high', { hasText: 'Paint the shed' })).toBeVisible();
  await shot(page, 'table');
});

test('Item panel: add a dependency', async ({ page }) => {
  const b = await setup();
  await openList(page, b.listId);
  await page.getByRole('button', { name: 'List', exact: true }).click();
  await page.locator('.row', { hasText: 'Paint the shed' }).getByText('Paint the shed').click();
  await page.locator('[data-inspector-tab="properties"]').click();
  await page.getByRole('button', { name: '+ Add dependency' }).click();
  await page.getByLabel('Find item').fill('Plan the');
  await page.getByRole('listbox', { name: 'Items' }).getByRole('button', { name: /Plan the deck/ }).click();
  await expect(page.locator('.deps .blocked-badge')).toBeVisible();
  const links = await api<{ blocked_by: string[]; blocked: boolean }>('GET', `/items/${b.ids['Paint the shed']}/links`);
  expect(links.blocked_by).toEqual([b.ids['Plan the deck']]);
  await shot(page, 'item-panels');
});

test('Tag manager: recolour, merge and delete', async ({ page }) => {
  const b = await setup();
  await openList(page, b.listId);
  await page.locator('.nav-foot').getByRole('link', { name: 'Settings' }).click();
  await page.getByRole('navigation', { name: 'Settings' }).getByRole('link', { name: 'Tags' }).click();
  const dialog = page.getByRole('region', { name: 'Tags' });
  const rowA = dialog.locator('.tag-row[data-tag="parity-a"]');
  await expect(rowA).toContainText('1 item');
  await rowA.getByRole('button', { name: 'Merge' }).click();
  await rowA.getByLabel('Merge into').selectOption('parity-b');
  await rowA.getByRole('button', { name: 'Merge', exact: true }).last().click();
  await expect(dialog.locator('.tag-row[data-tag="parity-a"]')).toHaveCount(0);
  await expect(dialog.locator('.tag-row[data-tag="parity-b"]')).toContainText('2 items');
  const plan = await api<{ tags: string[] }>('GET', `/items/${b.ids['Plan the deck']}`);
  expect(plan.tags).toEqual(['parity-b']);
  await shot(page, 'tag-manager');

  const rowB = dialog.locator('.tag-row[data-tag="parity-b"]');
  await rowB.getByLabel('Colour of parity-b').click();
  await rowB.getByLabel('Colour #a78bfa').click();
  await expect.poll(async () => (await api<{ name: string; color: string }[]>('GET', '/tags')).find((t) => t.name === 'parity-b')?.color).toBe('#a78bfa');
  await rowB.getByRole('button', { name: 'Delete' }).click();
  await rowB.getByRole('button', { name: 'Delete' }).last().click();
  await expect(dialog.locator('.tag-row[data-tag="parity-b"]')).toHaveCount(0);
});
