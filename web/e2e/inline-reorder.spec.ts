// Inline reorder menus, status actions, Alt-arrow shortcuts, checklist reordering, and favorites reordering.
import { expect, type Page } from '@playwright/test';
import { api, calendarTest as test, signedIn } from './support';

const made: string[] = [];
test.afterAll(async () => {
  for (const id of made.splice(0)) await api('PATCH', `/sections/${id}`, { archived: true });
});

async function makeList(cards: { title: string; priority?: string }[]) {
  const sectionId = (await api<{ id: string }>('POST', '/sections', { name: `Reorder lab ${Date.now()}`, audience: 'personal' })).id;
  made.push(sectionId);
  const listId = (
    await api<{ id: string }>('POST', '/lists', {
      section_id: sectionId,
      name: 'Sprint 1',
      statuses: [
        { name: 'To do', kind: 'open' },
        { name: 'In progress', kind: 'active' },
        { name: 'Done', kind: 'done' },
      ],
    })
  ).id;
  const ids: Record<string, string> = {};
  for (const c of cards) ids[c.title] = (await api<{ id: string }>('POST', '/items', { list_id: listId, ...c })).id;
  return { sectionId, listId, ids };
}

async function cardTitlesInColumn(page: Page, status: string) {
  return page.locator(`.column[data-status="${status}"] .card .card-title`).allTextContents();
}

test.describe('inline reorder, status actions, and Alt-arrow shortcuts', () => {
  test.use({ viewport: { width: 1440, height: 900 } });

  test('Board CardMenu shows Status chips and Reorder controls, and single-click moves work', async ({ page }) => {
    const l = await makeList([
      { title: 'Audit light-mode token contrast', priority: 'high' },
      { title: 'Fix focus ring contrast', priority: 'urgent' },
      { title: 'Document keyboard shortcuts', priority: 'normal' },
    ]);
    await signedIn(page, `/#/list/${l.listId}`);
    await expect(page.locator('.column[data-status="To do"] .card')).toHaveCount(3);

    // Open CardMenu on the first To do card.
    const firstCard = page.locator('.card', { hasText: 'Audit light-mode token contrast' });
    await firstCard.hover();
    await firstCard.getByRole('button', { name: 'Task actions' }).click();

    const menu = page.locator('.card-menu');
    await expect(menu).toBeVisible();
    await expect(menu.getByRole('menuitemradio', { name: 'To do' })).toHaveAttribute('aria-checked', 'true');
    await expect(menu.getByRole('menuitemradio', { name: 'In progress' })).toHaveAttribute('aria-checked', 'false');
    await expect(menu.getByRole('menuitemradio', { name: 'Done' })).toHaveAttribute('aria-checked', 'false');
    await expect(menu.getByRole('menuitem', { name: /Move up/ })).toBeDisabled();
    await expect(menu.getByRole('menuitem', { name: /Move down/ })).toBeEnabled();
    await expect(menu.getByRole('menuitem', { name: /Move to In progress/ })).toBeVisible();

    if (process.env.SLATE_CAPTURE_SHOTS) {
      await page.screenshot({ path: '/tmp/card-menu-board.png' });
    }

    // Tap Move down -> moves to second position and announces in polite live region.
    await menu.getByRole('menuitem', { name: /Move down/ }).click();
    await expect.poll(() => cardTitlesInColumn(page, 'To do')).toEqual([
      'Fix focus ring contrast',
      'Audit light-mode token contrast',
      'Document keyboard shortcuts',
    ]);
    await expect(page.locator('[aria-live="polite"]')).toContainText('Moved Audit light-mode token contrast to position 2 of 3');

    // Open CardMenu again and tap In progress status chip.
    await firstCard.hover();
    await firstCard.getByRole('button', { name: 'Task actions' }).click();
    await page.locator('.card-menu').getByRole('menuitemradio', { name: 'In progress' }).click();
    await expect(page.locator('.column[data-status="In progress"] .card', { hasText: 'Audit light-mode token contrast' })).toBeVisible();
    await expect(page.locator('[aria-live="polite"]')).toContainText('Changed Audit light-mode token contrast status to In progress');
  });

  test('Alt+ArrowUp/Down reorders in Board & List views, Alt+ArrowLeft/Right moves columns and preserves focus', async ({ page }) => {
    const l = await makeList([
      { title: 'Alpha task' },
      { title: 'Beta task' },
      { title: 'Gamma task' },
    ]);
    await signedIn(page, `/#/list/${l.listId}`);
    await expect(page.locator('.column[data-status="To do"] .card')).toHaveCount(3);

    const alpha = page.locator('.card', { hasText: 'Alpha task' });
    await alpha.focus();
    await expect(alpha).toBeFocused();

    // Alt+ArrowDown moves Alpha below Beta and keeps focus on Alpha.
    await page.keyboard.press('Alt+ArrowDown');
    await expect.poll(() => cardTitlesInColumn(page, 'To do')).toEqual(['Beta task', 'Alpha task', 'Gamma task']);
    await expect(alpha).toBeFocused();
    await expect(page.locator('[aria-live="polite"]')).toContainText('Moved Alpha task to position 2 of 3');

    // Alt+ArrowRight moves Alpha into In progress and keeps focus on Alpha.
    await page.keyboard.press('Alt+ArrowRight');
    const alphaInProg = page.locator('.column[data-status="In progress"] .card', { hasText: 'Alpha task' });
    await expect(alphaInProg).toBeVisible();
    await expect(alphaInProg).toBeFocused();
    await expect(page.locator('[aria-live="polite"]')).toContainText('Moved Alpha task to In progress');

    // Alt+ArrowLeft moves Alpha back to To do.
    await page.keyboard.press('Alt+ArrowLeft');
    await expect(page.locator('.column[data-status="To do"] .card', { hasText: 'Alpha task' })).toBeVisible();
    await expect(page.locator('.column[data-status="To do"] .card', { hasText: 'Alpha task' })).toBeFocused();

    // Switch to List layout with 'b' and reorder with Alt+ArrowUp.
    await page.keyboard.press('b');
    await expect(page.locator('.table .row[data-item]')).toHaveCount(3);
    const gammaRow = page.locator('.table .row[data-item]', { hasText: 'Gamma task' });
    await gammaRow.focus();
    await page.keyboard.press('Alt+ArrowUp');
    await expect(page.locator('[aria-live="polite"]')).toContainText('Moved Gamma task to position');
    await expect(gammaRow).toBeFocused();
  });

  test('Checklists reorder via buttons and Alt+Arrow, FavoritesBar reorders via buttons and Alt+Arrow, and ? sheet documents shortcuts', async ({ page }) => {
    const l = await makeList([{ title: 'Checklist & Fav task' }]);
    const itemId = l.ids['Checklist & Fav task'];
    const cl = await api<{ id: string }>('POST', `/items/${itemId}/checklists`, { name: 'Steps' });
    await api('POST', `/checklists/${cl.id}/items`, { title: 'Step one' });
    await api('POST', `/checklists/${cl.id}/items`, { title: 'Step two' });
    await api('POST', `/checklists/${cl.id}/items`, { title: 'Step three' });

    // Create a second list and pin both lists to favorites.
    const list2 = (await api<{ id: string }>('POST', '/lists', { section_id: l.sectionId, name: 'Sprint 2' })).id;
    const fav1 = (await api<{ id: string }>('POST', '/favorites', { kind: 'list', target_id: l.listId })).id;
    const fav2 = (await api<{ id: string }>('POST', '/favorites', { kind: 'list', target_id: list2 })).id;

    try {
      await signedIn(page, `/#/list/${l.listId}`);
      // Favorites bar reorder via button.
      const favBar = page.locator('.favbar');
      await expect(favBar.locator('.fav-chip')).toHaveCount(2);
      const chip1 = favBar.locator(`[data-fav-id="${fav1}"]`);
      await chip1.hover();
      await chip1.getByRole('button', { name: 'Move Sprint 1 right' }).click();
      await expect.poll(async () => favBar.locator('.fav-chip .fav-label').allTextContents()).toEqual(['Sprint 2', 'Sprint 1']);
      await expect(page.locator('[aria-live="polite"]')).toContainText('Moved Sprint 1 to position 2 of 2 in favorites');

      // Favorites bar reorder back via Alt+ArrowLeft.
      await chip1.locator('a.fav-link').focus();
      await page.keyboard.press('Alt+ArrowLeft');
      await expect.poll(async () => favBar.locator('.fav-chip .fav-label').allTextContents()).toEqual(['Sprint 1', 'Sprint 2']);

      // Open task modal and reorder checklist entries via button and Alt+Arrow.
      await page.locator('.card', { hasText: 'Checklist & Fav task' }).click();
      const entries = page.locator('.checklist .entries li[data-entry]');
      await expect(entries).toHaveCount(3);
      await expect(entries.locator('.text')).toHaveText(['Step one', 'Step two', 'Step three']);

      await entries.first().hover();
      await entries.first().getByRole('button', { name: 'Move Step one down' }).click();
      await expect(entries.locator('.text')).toHaveText(['Step two', 'Step one', 'Step three']);
      await expect(page.locator('.sr-only[role="status"][aria-live="polite"]')).toContainText('Moved Step one to position 2 of 3');

      await entries.nth(1).locator('.text').focus();
      await page.keyboard.press('Alt+ArrowUp');
      await expect(entries.locator('.text')).toHaveText(['Step one', 'Step two', 'Step three']);

      // Close modal and open ? shortcuts sheet.
      await page.keyboard.press('Escape');
      await page.keyboard.press('?');
      const sheet = page.getByRole('dialog', { name: 'Keyboard shortcuts' });
      await expect(sheet).toBeVisible();
      await expect(sheet).toContainText('Alt + ↑ / ↓');
      await expect(sheet).toContainText('Alt + ← / →');
      if (process.env.SLATE_CAPTURE_SHOTS) {
        await page.screenshot({ path: '/tmp/shortcuts-sheet.png' });
      }
    } finally {
      await api('DELETE', `/favorites/${fav1}`).catch(() => {});
      await api('DELETE', `/favorites/${fav2}`).catch(() => {});
    }
  });
});
