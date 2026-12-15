// Triage controls across My Work, Inbox, and the Needs You popover: clickable NeedsPanel
// actions, visible keyboard focus rings, two-step Clear all confirmation, ARIA tablist
// navigation, interactive My Work tiles, and c-shortcut Quick Add on My Work.
import { expect, test } from '@playwright/test';
import { addDays } from '../src/lib/when';
import { today } from './seed';
import { api, seed, signedIn } from './support';

async function scratch(name: string) {
  const section = await api<{ id: string }>('POST', '/sections', { name: `${name} section`, audience: 'work' });
  const list = await api<{ id: string }>('POST', '/lists', { section_id: section.id, name });
  return list.id;
}

test('NeedsPanel action buttons open items from My Work, Inbox, and the Needs You popover with visible focus rings', async ({ page }) => {
  const { agent } = seed();
  const listId = await scratch('TriageNeeds');
  const waiting = await api<{ id: string }>('POST', '/items', {
    list_id: listId,
    title: 'Triage waiting item',
    assignees: ['agent'],
  });
  const blocked = await api<{ id: string }>('POST', '/items', {
    list_id: listId,
    title: 'Triage blocked item',
    assignees: ['agent'],
  });

  try {
    await api('POST', `/items/${waiting.id}/report`, {
      state: 'blocked',
      waiting_on: 'alex',
      question: 'Confirm the release window?',
    }, agent);
    await api('POST', `/items/${blocked.id}/report`, {
      state: 'blocked',
      note: 'Waiting on credentials',
    }, agent);

    // 1. My Work: focus ring on .nd-main and direct click on Answer -> / Unblock ->
    await signedIn(page, '/#/home', { ready: true });
    const panel = page.locator('section.needs');
    const waitingRow = panel.locator(`[data-item="${waiting.id}"]`);
    const blockedRow = panel.locator(`[data-item="${blocked.id}"]`);
    await expect(waitingRow).toBeVisible();
    await expect(blockedRow).toBeVisible();

    // Keyboard focus displays the 2px accent :focus-visible outline on .nd-main.
    await waitingRow.locator('.nd-main').focus();
    await page.keyboard.press('Tab');
    await page.keyboard.press('Shift+Tab');
    const outline = await waitingRow.locator('.nd-main').evaluate((el) => {
      const cs = getComputedStyle(el);
      return { style: cs.outlineStyle, width: cs.outlineWidth };
    });
    expect(outline.style).not.toBe('none');
    expect(outline.width).toBe('2px');

    await waitingRow.locator('[data-open-item]').click();
    await expect(page.getByRole('dialog', { name: /Triage waiting item/ })).toBeVisible();
    await page.keyboard.press('Escape');

    await blockedRow.locator('[data-open-item]').click();
    await expect(page.getByRole('dialog', { name: /Triage blocked item/ })).toBeVisible();
    await page.keyboard.press('Escape');

    // 2. Inbox: direct click on Answer -> opens the item.
    await page.goto('/#/inbox');
    const inboxWaiting = page.locator(`section.needs [data-item="${waiting.id}"] [data-open-item]`);
    await expect(inboxWaiting).toBeVisible();
    await inboxWaiting.click();
    await expect(page.getByRole('dialog', { name: /Triage waiting item/ })).toBeVisible();
    await page.keyboard.press('Escape');

    // 3. Needs You popover: direct click on Answer -> opens the item and closes the popover.
    await page.goto(`/#/list/${listId}`);
    await page.locator('.nb-pill').click();
    const pop = page.locator('.nb-pop');
    await expect(pop).toBeVisible();
    await pop.locator(`[data-item="${waiting.id}"] [data-open-item]`).click();
    await expect(page.getByRole('dialog', { name: /Triage waiting item/ })).toBeVisible();
    await expect(pop).toHaveCount(0);
    await page.keyboard.press('Escape');
  } finally {
    await api('PATCH', `/items/${waiting.id}`, { waiting_on_account_id: null });
    await api('POST', `/items/${waiting.id}/report`, { state: 'idle', comment: false });
    await api('POST', `/items/${blocked.id}/report`, { state: 'idle', comment: false });
  }
});

test('Inbox requires Clear all confirmation with Escape cancel and supports keyboard tab navigation', async ({ page }) => {
  const { agent } = seed();
  const listId = await scratch('TriageInbox');
  const item = await api<{ id: string }>('POST', '/items', { list_id: listId, title: 'Verify inbox guard' });
  await api('POST', `/items/${item.id}/comments`, { body_md: 'Ping @alex for triage' }, agent);

  await signedIn(page, '/#/inbox', { ready: true });
  const row = page.locator(`.inbox-row[data-item="${item.id}"]`);
  await expect(row).toBeVisible({ timeout: 3000 });

  // Accessible row markup: decorative dot + item-specific Clear button label.
  await expect(row.locator('.inbox-dot')).toHaveAttribute('aria-hidden', 'true');
  await expect(row.getByRole('button', { name: 'Clear Verify inbox guard' })).toBeVisible();

  // Clicking Clear all reveals confirmation without calling POST /inbox/clear.
  let clearAllPosted = false;
  page.on('request', (req) => {
    if (req.method() === 'POST' && req.url().includes('/inbox/clear')) {
      const body = req.postDataJSON() as { all?: boolean } | null;
      if (body?.all) clearAllPosted = true;
    }
  });

  await page.getByRole('button', { name: 'Clear all' }).click();
  await expect(page.getByRole('button', { name: 'Confirm clear all' })).toBeVisible();
  await expect(page.getByRole('button', { name: 'Cancel' })).toBeVisible();
  expect(clearAllPosted).toBe(false);

  // Escape cancels without clearing.
  await page.keyboard.press('Escape');
  await expect(page.getByRole('button', { name: 'Confirm clear all' })).toHaveCount(0);
  await expect(row).toBeVisible();
  expect(clearAllPosted).toBe(false);

  // Keyboard tablist navigation with roving tabindex and linked tabpanel.
  const tablist = page.getByRole('tablist', { name: 'Filter inbox' });
  const allTab = tablist.getByRole('tab', { name: /^All/ });
  const unreadTab = tablist.getByRole('tab', { name: /^Unread/ });
  const agentsTab = tablist.getByRole('tab', { name: /^Agent activity/ });
  const panel = page.getByRole('tabpanel');

  await allTab.focus();
  await expect(allTab).toHaveAttribute('tabindex', '0');
  await expect(unreadTab).toHaveAttribute('tabindex', '-1');
  await expect(panel).toHaveAttribute('aria-labelledby', 'inbox-tab-all');

  await page.keyboard.press('ArrowRight');
  await expect(unreadTab).toBeFocused();
  await expect(unreadTab).toHaveAttribute('aria-selected', 'true');
  await expect(panel).toHaveAttribute('aria-labelledby', 'inbox-tab-unread');

  await page.keyboard.press('End');
  await expect(agentsTab).toBeFocused();
  await expect(agentsTab).toHaveAttribute('aria-selected', 'true');

  await page.keyboard.press('Home');
  await expect(allTab).toBeFocused();
  await expect(allTab).toHaveAttribute('aria-selected', 'true');

  // Clean up our inbox row.
  await row.getByRole('button', { name: 'Clear Verify inbox guard' }).click();
  await expect(row).toBeHidden();
});

test('My Work tiles are interactive jump controls and pressing c focuses Quick Add', async ({ page }) => {
  const listId = await scratch('TriageHome');
  const overdue = await api<{ id: string }>('POST', '/items', {
    list_id: listId,
    title: 'Overdue jump target',
    assignees: ['alex'],
    due_at: addDays(today(), -2),
  });

  try {
    await signedIn(page, '/#/home', { ready: true });
    const region = page.getByRole('region', { name: 'My Work' });

    // All 6 tiles are interactive buttons or links (no inert div.work-tile).
    await expect(region.locator('.work-tile')).toHaveCount(6);
    await expect(region.locator('div.work-tile')).toHaveCount(0);

    // Pressing c focuses the embedded #quick-add input.
    await page.locator('body').click({ position: { x: 5, y: 5 } });
    await page.keyboard.press('c');
    await expect(region.locator('#quick-add')).toBeFocused();
    await page.keyboard.press('Escape');

    // Fold the Overdue bucket, then verify the Overdue and Open tiles unfold it.
    // Overdue is the first bucket in BUCKETS, so Open always targets it even when
    // earlier specs in the shared E2E database leave items in later buckets.
    const overdueHead = region.locator('[data-bucket="overdue"] .work-group-head');
    await expect(overdueHead).toHaveAttribute('aria-expanded', 'true');
    await overdueHead.click();
    await expect(overdueHead).toHaveAttribute('aria-expanded', 'false');

    await region.locator('[data-tile="overdue"]').click();
    await expect(overdueHead).toHaveAttribute('aria-expanded', 'true');
    await expect(region.locator('[data-bucket="overdue"]')).toContainText('Overdue jump target');

    await overdueHead.click();
    await expect(overdueHead).toHaveAttribute('aria-expanded', 'false');
    await region.locator('[data-tile="open"]').click();
    await expect(overdueHead).toHaveAttribute('aria-expanded', 'true');

    // Clicking Unread navigates to #/inbox.
    await region.locator('[data-tile="unread"]').click();
    await expect(page).toHaveURL(/#\/inbox/);
  } finally {
    await api('DELETE', `/items/${overdue.id}`);
  }
});
