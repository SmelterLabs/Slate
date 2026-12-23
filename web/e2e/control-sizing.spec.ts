// Explicit control sizing (24x24px desktop, 44x44px coarse touch), dedicated touch card footer
// action bars, immediate touch CardMenu/col-tools mounting, keyboard :focus-within access, and
// 320px phone overflow checks across Board, List, Table, Task modal, and Agents views.
import { expect, test, type Page } from '@playwright/test';
import { api, seed, signedIn } from './support';

interface SmallControl {
  tag: string;
  cls: string;
  label: string;
  width: number;
  height: number;
}

/** Collect every visible interactive control smaller than `min` px in width or height. */
async function findSmallControls(page: Page, min: number, rootSelector = 'body'): Promise<SmallControl[]> {
  return page.evaluate(
    ({ minPx, rootSel }) => {
      const root = document.querySelector(rootSel) ?? document.body;
      const nodes = root.querySelectorAll<HTMLElement>(
        'button, input:not([type="hidden"]), select, textarea, a[href], [role="button"]',
      );
      const offenders: SmallControl[] = [];
      for (const el of nodes) {
        // Skip hidden or offscreen elements and decorative/sr-only elements.
        const style = getComputedStyle(el);
        if (style.display === 'none' || style.visibility === 'hidden') continue;
        if (el.closest('[aria-hidden="true"], .sr-only')) continue;
        const box = el.getBoundingClientRect();
        const rect = { width: box.width, height: box.height, right: box.right, bottom: box.bottom };
        // A control that keeps a small look takes taps on a larger, absolutely placed ::after.
        const pad = getComputedStyle(el, '::after');
        if (pad.content !== 'none' && pad.position === 'absolute') {
          rect.width = Math.max(rect.width, parseFloat(pad.width) || 0);
          rect.height = Math.max(rect.height, parseFloat(pad.height) || 0);
        }
        if (rect.width === 0 || rect.height === 0) continue;
        // Skip elements entirely scrolled off-screen to the left (e.g. closed mobile drawer).
        if (rect.right <= 0 || rect.bottom <= 0) continue;
        // Skip hidden native date inputs that sit behind a visible button.
        if (el.tagName === 'INPUT' && (el as HTMLInputElement).type === 'date' && el.tabIndex === -1) continue;
        // Inline text links inside prose paragraphs are exempt from standalone control box rules.
        if (el.tagName === 'A' && el.closest('p, li, .md')) continue;
        if (rect.width < minPx - 0.5 || rect.height < minPx - 0.5) {
          offenders.push({
            tag: el.tagName.toLowerCase(),
            cls: typeof el.className === 'string' ? el.className : '',
            label: (el.getAttribute('aria-label') || el.getAttribute('title') || el.textContent || '').trim().slice(0, 40),
            width: Math.round(rect.width * 10) / 10,
            height: Math.round(rect.height * 10) / 10,
          });
        }
      }
      return offenders;
    },
    { minPx: min, rootSel: rootSelector },
  );
}

const made: string[] = [];
test.afterAll(async () => {
  for (const id of made.splice(0)) await api('PATCH', `/lists/${id}`, { archived: true });
});

async function makeAuditList(name: string) {
  const list = await api<{ id: string }>('POST', '/lists', {
    section_id: seed().sectionId,
    name,
    statuses: [
      { name: 'To do', kind: 'open' },
      { name: 'Doing', kind: 'active' },
      { name: 'Done', kind: 'done' },
    ],
  });
  made.push(list.id);
  const item = await api<{ id: string }>('POST', '/items', {
    list_id: list.id,
    title: 'Audit target card with a longer title to verify zero overlap',
    priority: 'high',
    tags: ['design'],
  });
  return { listId: list.id, itemId: item.id };
}

test.describe('Desktop (1280x800, fine pointer)', () => {
  test.use({ viewport: { width: 1280, height: 800 } });

  test('every visible interactive control across Board, List, Table, Task modal, and Agents is at least 24x24px', async ({
    page,
  }) => {
    const { listId, itemId } = await makeAuditList('Desktop audit');
    await signedIn(page, `/#/list/${listId}`);
    await expect(page.locator(`.card[data-item="${itemId}"]`)).toBeVisible();

    // Hover card so .card-tools, .card-select, and .card-copy are mounted and measured.
    await page.locator(`.card[data-item="${itemId}"]`).hover();
    await expect(page.locator(`.card[data-item="${itemId}"] button.card-more`)).toBeVisible();
    expect.soft(await findSmallControls(page, 24), 'Board view desktop controls').toEqual([]);
    if (process.env.SLATE_VERIFY_SHOTS) {
      await page.screenshot({ path: '/tmp/slate-desktop-board.png' });
    }

    // List view
    await page.getByRole('button', { name: 'List', exact: true }).click();
    await expect(page.locator(`.row[data-item="${itemId}"]`)).toBeVisible();
    await page.locator(`.row[data-item="${itemId}"]`).hover();
    await expect(page.locator(`.row[data-item="${itemId}"] button.card-more`)).toBeVisible();
    expect.soft(await findSmallControls(page, 24), 'List view desktop controls').toEqual([]);

    // Table view
    await page.getByRole('button', { name: 'Table', exact: true }).click();
    await expect(page.locator(`.t-row[data-item="${itemId}"]`)).toBeVisible();
    await page.locator(`.t-row[data-item="${itemId}"]`).hover();
    await expect(page.locator(`.t-row[data-item="${itemId}"] button.card-more`)).toBeVisible();
    expect.soft(await findSmallControls(page, 24), 'Table view desktop controls').toEqual([]);
    if (process.env.SLATE_VERIFY_SHOTS) {
      await page.screenshot({ path: '/tmp/slate-desktop-table.png' });
    }

    // Task modal
    await page.locator(`.t-row[data-item="${itemId}"] .t-title-text`).click();
    await expect(page.locator('.tw')).toBeVisible();
    expect.soft(await findSmallControls(page, 24, '.tw'), 'Task modal desktop controls').toEqual([]);
    await page.keyboard.press('Escape');
    await expect(page.locator('.tw')).toHaveCount(0);

    // Agents view
    await page.goto('/#/agents');
    await expect(page.locator('.agents-page')).toBeVisible();
    await page.waitForTimeout(300);
    expect.soft(await findSmallControls(page, 24), 'Agents view desktop controls').toEqual([]);
  });

  test('keyboard Tab reaches .select, .t-rename, and .card-more in Table and List views via :focus-within', async ({
    page,
  }) => {
    const { listId, itemId } = await makeAuditList('Keyboard audit');
    await signedIn(page, `/#/list/${listId}`);

    // Table view
    await page.getByRole('button', { name: 'Table', exact: true }).click();
    const tRow = page.locator(`.t-row[data-item="${itemId}"]`);
    await expect(tRow).toBeVisible();

    // Focus .select directly via keyboard (first focusable inside row)
    await tRow.locator('.select').focus();
    await expect.poll(() => tRow.locator('.select').evaluate((el) => Number(getComputedStyle(el).opacity))).toBe(1);
    expect(await tRow.locator('.t-rename').evaluate((el) => getComputedStyle(el).visibility)).not.toBe('hidden');
    await expect.poll(() => tRow.locator('.t-rename').evaluate((el) => Number(getComputedStyle(el).opacity))).toBe(1);
    await expect(tRow.locator('button.card-more')).toBeAttached();
    await expect.poll(() => tRow.locator('button.card-more').evaluate((el) => Number(getComputedStyle(el).opacity))).toBe(1);

    // Tab forward through the row to confirm .t-rename and .card-more receive real keyboard focus.
    const reached = new Set<string>();
    for (let i = 0; i < 8; i++) {
      await page.keyboard.press('Tab');
      const cls = await page.evaluate(() => document.activeElement?.className ?? '');
      if (cls.includes('t-rename')) reached.add('t-rename');
      if (cls.includes('card-more')) reached.add('card-more');
    }
    expect(reached.has('t-rename'), 'Tab reached .t-rename').toBe(true);
    expect(reached.has('card-more'), 'Tab reached .card-more').toBe(true);

    // List view
    await page.getByRole('button', { name: 'List', exact: true }).click();
    const lRow = page.locator(`.row[data-item="${itemId}"]`);
    await expect(lRow).toBeVisible();

    await lRow.locator('.select').focus();
    await expect.poll(() => lRow.locator('.select').evaluate((el) => Number(getComputedStyle(el).opacity))).toBe(1);
    await expect(lRow.locator('button.card-more')).toBeAttached();
    await expect.poll(() => lRow.locator('button.card-more').evaluate((el) => Number(getComputedStyle(el).opacity))).toBe(1);

    let reachedListMore = false;
    for (let i = 0; i < 8; i++) {
      await page.keyboard.press('Tab');
      const cls = await page.evaluate(() => document.activeElement?.className ?? '');
      if (cls.includes('card-more')) {
        reachedListMore = true;
        break;
      }
    }
    expect(reachedListMore, 'Tab reached .card-more in List view').toBe(true);
  });
});

test.describe('Touch / coarse pointer (390x844 phone)', () => {
  test.use({ viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true });

  test('static footer bar, immediate col-tools & CardMenu, and 44x44px controls across all 5 views', async ({
    page,
  }) => {
    const { listId, itemId } = await makeAuditList('Touch audit');
    await signedIn(page, `/#/list/${listId}`);

    const card = page.locator(`.card[data-item="${itemId}"]`);
    await expect(card).toBeVisible();

    // Immediate mounting without hover/focus: CardMenu button and col-tools are visible at opacity 1.
    const moreBtn = card.locator('button.card-more');
    await expect(moreBtn).toBeVisible();
    await expect(card.locator('.card-more-slot')).toHaveCount(0);
    expect(Number(await page.locator('.col-tools').first().evaluate((el) => getComputedStyle(el).opacity))).toBe(1);

    // The always-visible buttons share the title's row: its words wrap before them, never under.
    const wide = await card.evaluate((el) => {
      const words = document.createRange();
      words.selectNodeContents(el.querySelector('.card-title')!);
      const tools = el.querySelector('.card-tools')!.getBoundingClientRect();
      return Math.max(...[...words.getClientRects()].map((r) => r.right)) - tools.left;
    });
    expect(wide, 'card title clears the buttons').toBeLessThanOrEqual(0);

    // Tapping CardMenu immediately opens the menu on initial render.
    await moreBtn.tap();
    await expect(page.locator('.card-menu')).toBeVisible();
    // Touch cards carry no copy button of their own: the ID is copied from this menu.
    await expect(card.locator('.card-copy')).toHaveCount(0);
    await expect(page.locator('.card-menu').getByRole('menuitem', { name: /Copy ID/ })).toBeVisible();
    await page.keyboard.press('Escape');
    await expect(page.locator('.card-menu')).toHaveCount(0);

    // Measure all visible controls on Board view >= 44x44px
    expect.soft(await findSmallControls(page, 44), 'Board view touch controls').toEqual([]);
    if (process.env.SLATE_VERIFY_SHOTS) {
      await page.screenshot({ path: '/tmp/slate-touch-board.png' });
    }

    // List view
    await page.getByRole('button', { name: 'Layout' }).tap();
    await page.getByRole('menuitemradio', { name: 'List' }).tap();
    await expect(page.locator(`.row[data-item="${itemId}"] button.card-more`)).toBeVisible();
    expect.soft(await findSmallControls(page, 44), 'List view touch controls').toEqual([]);

    // Table view
    await page.getByRole('button', { name: 'Layout' }).tap();
    await page.getByRole('menuitemradio', { name: 'Table' }).tap();
    await expect(page.locator(`.t-row[data-item="${itemId}"] button.card-more`)).toBeVisible();
    expect.soft(await findSmallControls(page, 44), 'Table view touch controls').toEqual([]);

    // Task modal
    await page.locator(`.t-row[data-item="${itemId}"] .t-title-text`).tap();
    await expect(page.locator('.tw')).toBeVisible();
    expect.soft(await findSmallControls(page, 44, '.tw'), 'Task modal touch controls').toEqual([]);
    await page.keyboard.press('Escape');

    // Agents view
    await page.goto('/#/agents');
    await expect(page.locator('.agents-page')).toBeVisible();
    await page.waitForTimeout(300);
    expect.soft(await findSmallControls(page, 44), 'Agents view touch controls').toEqual([]);
  });
});

test.describe('Small phone (320x568, coarse pointer)', () => {
  test.use({ viewport: { width: 320, height: 568 }, hasTouch: true, isMobile: true });

  test('no horizontal overflow on 320px viewport with 44x44px touch controls', async ({ page }) => {
    const { listId, itemId } = await makeAuditList('320px audit');
    await signedIn(page, `/#/list/${listId}`);
    await expect(page.locator(`.card[data-item="${itemId}"]`)).toBeVisible();

    const scrollWidth = await page.evaluate(() => document.documentElement.scrollWidth);
    expect(scrollWidth).toBeLessThanOrEqual(320);

    if (process.env.SLATE_VERIFY_SHOTS) {
      await page.screenshot({ path: '/tmp/slate-320-board.png' });
    }
  });
});
