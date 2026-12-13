// Compact board chrome, single-row mobile toolbar, Customize badge, hidden empty bars,
// read-only CTA gating, and plain quick-add inline error feedback.
import { expect } from '@playwright/test';
import { api, calendarTest as test, seed, signedIn, signIn } from './support';

// Toolbar changes and earlier specs (e.g. board.spec.ts opening Agenda) are remembered on the
// account until cleared: start and leave clean so Everything opens on its default "This week" board.
test.beforeEach(() => api('PATCH', '/me/prefs', { last_view: null, view_drafts: null }));
test.afterAll(() => api('PATCH', '/me/prefs', { last_view: null, view_drafts: null }));

const saveShot = async (page: import('@playwright/test').Page, name: string) => {
  if (process.env.VERIFY_SHOTS) {
    await page.screenshot({ path: `/tmp/${name}.png`, animations: 'disabled' });
  }
};

test('mobile Everything board (390x844): single-row toolbar, readable quick-add, Overdue above 32% height', async ({
  page,
}) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await signedIn(page, '/#/everything', { ready: true });

  const overdue = page.locator('.column[data-group="overdue"]');
  await expect(overdue).toBeVisible();

  // Single-row toolbar: all visible toolbar buttons share one horizontal row and are >= 40px tall.
  const toolbar = page.locator('.toolbar');
  const tbBox = (await toolbar.boundingBox())!;
  expect(tbBox.height).toBeLessThanOrEqual(48);
  const layoutDd = toolbar.getByRole('button', { name: 'Layout' });
  await expect(layoutDd).toBeVisible();
  await expect(toolbar.locator('> .seg')).toBeHidden();
  expect((await layoutDd.boundingBox())!.height).toBeGreaterThanOrEqual(40);
  expect((await toolbar.getByRole('button', { name: 'Group by' }).boundingBox())!.height).toBeGreaterThanOrEqual(40);

  // Readable quick-add placeholder on phone.
  const qa = page.locator('#quick-add');
  await expect(qa).toHaveAttribute('placeholder', 'Add a task…');

  // Overdue column starts above 32% of the 844px viewport (< 270px).
  const overdueBox = (await overdue.boundingBox())!;
  expect(overdueBox.y).toBeLessThan(844 * 0.32);

  await saveShot(page, 'everything-mobile-390x844');

  // Compact layout dropdown switches to List and back to Board.
  await layoutDd.click();
  await page.getByRole('menuitemradio', { name: 'List' }).click();
  await expect(layoutDd).toContainText('List');
  await layoutDd.click();
  await page.getByRole('menuitemradio', { name: 'Board' }).click();
  await expect(layoutDd).toContainText('Board');
});

test('desktop Everything board (1280x800): hides empty favorites bar, keeps Messages & Agents accessible, lifts first card', async ({
  page,
}) => {
  for (const f of await api<{ id: string }[]>('GET', '/favorites')) {
    await api('DELETE', `/favorites/${f.id}`);
  }
  await page.setViewportSize({ width: 1280, height: 800 });
  await signedIn(page, '/#/everything', { ready: true });

  await expect(page.getByRole('toolbar', { name: 'Favorites' })).toHaveCount(0);
  const right = page.locator('.page-search-row-right');
  await expect(right.locator('.waiting-bell')).toBeVisible();
  await expect(right.getByRole('button', { name: /^Chat with an agent/ })).toBeVisible();

  const firstCard = page.locator('.column[data-group="overdue"] .card').first();
  await expect(firstCard).toBeVisible();
  const cardBox = (await firstCard.boundingBox())!;
  // First task card starts in the upper third of the 800px desktop viewport (< 267px).
  expect(cardBox.y).toBeLessThan(800 / 3);

  await saveShot(page, 'everything-desktop-1280x800');
});

test('read-only list hides + Task and QuickAddBar while keeping the read-only banner visible', async ({
  browser,
}) => {
  const stamp = Date.now().toString(36);
  const section = await api<{ id: string }>('POST', '/sections', { name: `Readonly ${stamp}`, audience: 'work' });
  const list = await api<{ id: string }>('POST', '/lists', { section_id: section.id, name: 'Shared Spec' });
  await api('POST', '/items', { list_id: list.id, title: 'Review Q4 milestones' });
  const guest = await api<{ id: string }>('POST', '/accounts', {
    handle: `viewer-${stamp}`,
    display_name: 'Viewer',
    kind: 'person',
    role: 'guest',
  });
  const { token } = await api<{ token: string }>('POST', `/accounts/${guest.id}/tokens`, { scopes: ['read'] });
  await api('PUT', '/shares', { account_id: guest.id, scope_kind: 'list', scope_id: list.id, level: 'view' });

  const page = await browser.newPage({ viewport: { width: 1280, height: 800 } });
  try {
    await signIn(page, token);
    await page.goto(`/#/list/${list.id}`);
    await expect(page.getByText('Review Q4 milestones')).toBeVisible();
    await expect(page.locator('.level-banner')).toContainText('Can view');
    await expect(page.locator('.add-task')).toHaveCount(0);
    await expect(page.locator('#quick-add')).toHaveCount(0);
    await expect(page.locator('.col-add-btn')).toHaveCount(0);
    await saveShot(page, 'readonly-list-gated-cta');
  } finally {
    await page.close();
    await api('PATCH', `/sections/${section.id}`, { archived: true });
  }
});

test('plain quick-add displays inline error on submit when ~list token matches no list', async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 800 });
  await signedIn(page, `/#/list/${seed().listId}`, { ready: true });

  const input = page.locator('#quick-add');
  await input.fill('Buy coffee ~doesnotexist');
  await input.press('Enter');

  const alert = page.locator('#quick-add-error[role="alert"]');
  await expect(alert).toBeVisible();
  await expect(alert).toContainText('~doesnotexist');
  await expect(input).toHaveAttribute('aria-invalid', 'true');

  await saveShot(page, 'quickadd-unknown-list-error');
});
