import { expect } from '@playwright/test';
import type { Item, List, Prefs } from '../src/lib/types';
import { api, calendarTest as test, seed, signedIn } from './support';

test.use({ viewport: { width: 1920, height: 1080 } });

test('brings in cards by section, saves the switches and drags within the source list', async ({ page }) => {
  const { listId } = seed();
  const home = await api<List>('GET', `/lists/${listId}`);
  const prefs = (await api<{ prefs: Prefs }>('GET', '/me')).prefs;
  const section = await api<{ id: string }>('POST', '/sections', { name: 'Also show lab', audience: 'work' });
  let sourceId: string | undefined;
  const itemIds: string[] = [];
  try {
    const source = await api<List>('POST', '/lists', {
      section_id: section.id, name: 'Source tasks',
      statuses: [{ name: 'Inbox', kind: 'open' }, { name: 'Underway', kind: 'active' }],
    });
    sourceId = source.id;
    const assigned = await api<Item>('POST', '/items', {
      list_id: source.id, title: 'Assigned source card', assignees: ['alex'],
    });
    itemIds.push(assigned.id);
    const other = await api<Item>('POST', '/items', { list_id: source.id, title: 'Unassigned source card' });
    itemIds.push(other.id);
    const open = home.statuses.find((s) => s.kind === 'open')!;
    const active = home.statuses.find((s) => s.kind === 'active')!;
    const ownActive = source.statuses.find((s) => s.kind === 'active')!;

    await signedIn(page, `/#/list/${listId}`);
    const openOptions = async () => {
      const dialog = page.getByRole('dialog', { name: 'View options' });
      if (!(await dialog.isVisible())) await page.locator('#options-btn').click();
      return dialog;
    };
    const closeOptions = async () => {
      const dialog = page.getByRole('dialog', { name: 'View options' });
      if (await dialog.isVisible()) await page.keyboard.press('Escape');
    };
    const dialog = await openOptions();
    const toggle = dialog.getByRole('group', { name: 'Also show', exact: true }).getByRole('button', { name: /^Also show lab/ });
    const mine = page.locator(`.card[data-item="${assigned.id}"]`);
    const unassigned = page.locator(`.card[data-item="${other.id}"]`);
    const openColumn = page.locator(`.column[data-group="${open.id}"]`);
    const activeColumn = page.locator(`.column[data-group="${active.id}"]`);

    await expect(toggle).toHaveAccessibleName('Also show lab 1');
    await toggle.click();
    await expect(openColumn.locator(mine)).toBeVisible();
    await expect(unassigned).toHaveCount(0);
    await dialog.getByRole('button', { name: 'Everyone', exact: true }).click();
    await closeOptions();
    await expect(openColumn.locator(unassigned)).toBeVisible();
    await mine.dragTo(activeColumn.locator('.column-head'));
    await expect(activeColumn.locator(mine)).toBeVisible();
    await expect.poll(async () => {
      const current = await api<Item>('GET', `/items/${assigned.id}`);
      return { list: current.list_id, status: current.status?.id, position: current.position };
    }).toEqual({ list: source.id, status: ownActive.id, position: assigned.position });

    await page.reload();
    await openOptions();
    await expect(toggle).toHaveAttribute('aria-pressed', 'true');
    await expect(dialog.getByRole('button', { name: 'Everyone', exact: true })).toHaveAttribute('aria-pressed', 'true');
    await closeOptions();
    await expect(activeColumn.locator(mine)).toBeVisible();

    await page.goto(`/?kiosk=1#/list/${listId}`);
    await expect(activeColumn.locator(mine)).toBeVisible();
    await expect(page.getByRole('group', { name: 'Also show', exact: true })).toHaveCount(0);
    await page.goto(`/#/list/${listId}`);
    await openOptions();
    await expect(toggle).toHaveAttribute('aria-pressed', 'true');

    const savedOff = page.waitForResponse((r) => r.request().method() === 'PATCH' && new URL(r.url()).pathname.endsWith('/me/prefs'));
    await toggle.click();
    await closeOptions();
    await expect(mine).toHaveCount(0);
    await expect(unassigned).toHaveCount(0);
    expect((await savedOff).ok()).toBe(true);
  } finally {
    await api('PATCH', '/me/prefs', { also_show: prefs.also_show ?? null });
    if (sourceId) await api('PATCH', `/lists/${sourceId}`, { archived: true });
    await api('PATCH', `/sections/${section.id}`, { archived: true });
  }
});

test("the list's own section is a pill: off shows only what is brought in, and filing a card brings it back", async ({ page }) => {
  const { listId } = seed();
  const prefs = (await api<{ prefs: Prefs }>('GET', '/me')).prefs;
  const section = await api<{ id: string }>('POST', '/sections', { name: 'Own pill lab', audience: 'work' });
  let sourceId: string | undefined;
  try {
    const source = await api<List>('POST', '/lists', { section_id: section.id, name: 'Own pill source' });
    sourceId = source.id;
    const brought = await api<Item>('POST', '/items', { list_id: source.id, title: 'Brought in card', assignees: ['alex'] });
    await signedIn(page, `/#/list/${listId}`);
    const openOptions = async () => {
      const dialog = page.getByRole('dialog', { name: 'View options' });
      if (!(await dialog.isVisible())) await page.locator('#options-btn').click();
      return dialog;
    };
    const closeOptions = async () => {
      const dialog = page.getByRole('dialog', { name: 'View options' });
      if (await dialog.isVisible()) await page.keyboard.press('Escape');
    };
    const dialog = await openOptions();
    const bar = dialog.getByRole('group', { name: 'Also show', exact: true });
    const own = bar.getByRole('button', { name: /^Personal/ });
    const other = bar.getByRole('button', { name: /^Own pill lab/ });
    const local = page.locator('.card', { hasText: 'Pay the water bill' });

    // On to start with, and it cannot leave the board empty.
    await expect(own).toHaveAttribute('aria-pressed', 'true');
    await expect(own).toHaveAttribute('aria-disabled', 'true');
    await other.click();
    await expect(page.locator(`.card[data-item="${brought.id}"]`)).toBeVisible();
    await expect(local).toBeVisible();

    await own.click();
    await expect(own).toHaveAttribute('aria-pressed', 'false');
    await closeOptions();
    await expect(local).toHaveCount(0);
    await expect(page.locator(`.card[data-item="${brought.id}"]`)).toBeVisible();
    await page.reload();
    await openOptions();
    await expect(own).toHaveAttribute('aria-pressed', 'false');
    await closeOptions();
    await expect(local).toHaveCount(0);

    // A card filed on this page must be seen on it.
    const title = `Filed while hidden ${Date.now()}`;
    await page.locator('#add-task-btn').click();
    await page.locator('#quick-add').fill(title);
    await page.keyboard.press('Enter');
    await expect(page.locator('.card', { hasText: title })).toBeVisible();
    await openOptions();
    await expect(own).toHaveAttribute('aria-pressed', 'true');
    await closeOptions();
    await expect(local).toBeVisible();
  } finally {
    await api('PATCH', '/me/prefs', { also_show: prefs.also_show ?? null });
    if (sourceId) await api('PATCH', `/lists/${sourceId}`, { archived: true });
    await api('PATCH', `/sections/${section.id}`, { archived: true });
  }
});
