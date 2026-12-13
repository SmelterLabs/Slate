// Hit-area tokens (DESIGN.md: 24px mouse / 44px coarse touch), keyboard focus-within reveals,
// single-tap lazy CardMenu triggers on touch, and 320px mobile layout across Classic and Quiet glass.
import { expect, type Page } from '@playwright/test';
import { api, calendarTest as test, seed, signIn, signedIn } from './support';

const made: string[] = [];
test.afterAll(async () => {
  for (const id of made.splice(0)) await api('PATCH', `/sections/${id}`, { archived: true });
});

async function setupWorkspace() {
  const sectionId = (await api<{ id: string }>('POST', '/sections', { name: `Targets ${Date.now()}`, audience: 'work' })).id;
  made.push(sectionId);
  const listId = (
    await api<{ id: string }>('POST', '/lists', {
      section_id: sectionId,
      name: 'Target audit',
      statuses: [
        { name: 'To do', kind: 'open' },
        { name: 'Doing', kind: 'active' },
        { name: 'Done', kind: 'done' },
      ],
    })
  ).id;
  // Ensure an agent exists so .card-run appears on assigned cards.
  const accounts = await api<{ handle: string; kind: string }[]>('GET', '/accounts');
  let agentHandle = accounts.find((a) => a.kind === 'agent')?.handle;
  if (!agentHandle) {
    agentHandle = `audit-agent-${Date.now()}`;
    await api('POST', '/accounts', { handle: agentHandle, display_name: 'Audit Agent', kind: 'agent' });
  }
  const item1 = await api<{ id: string }>('POST', '/items', {
    list_id: listId,
    title: 'Primary audit task',
    priority: 'high',
    tags: ['ux'],
    assignees: ['alex', agentHandle],
    body_md: 'Audit description',
  });
  await api('POST', `/items/${item1.id}/checklists`, { name: 'Steps', items: ['First check'] });
  const item2 = await api<{ id: string }>('POST', '/items', {
    list_id: listId,
    title: 'Secondary audit task',
    priority: 'normal',
  });
  return { listId, item1Id: item1.id, item2Id: item2.id };
}

async function auditDesktopMin24(page: Page) {
  return page.evaluate(() => {
    const sel = 'button, a[href], input, select, textarea, [role="button"], [tabindex]:not([tabindex="-1"])';
    const small: { tag: string; cls: string; label: string; w: number; h: number }[] = [];
    for (const el of document.querySelectorAll<HTMLElement>(sel)) {
      const s = getComputedStyle(el);
      if (s.display === 'none' || s.visibility === 'hidden' || parseFloat(s.opacity) === 0) continue;
      const r = el.getBoundingClientRect();
      if (r.width === 0 || r.height === 0) continue;
      if (r.width < 23.5 || r.height < 23.5) {
        small.push({
          tag: el.tagName.toLowerCase(),
          cls: (el.className || '').toString(),
          label: el.getAttribute('aria-label') || el.getAttribute('title') || (el.textContent || '').trim().slice(0, 30),
          w: Math.round(r.width * 10) / 10,
          h: Math.round(r.height * 10) / 10,
        });
      }
    }
    return small;
  });
}

test.describe('desktop targets and keyboard focus', () => {
  test.use({ viewport: { width: 1280, height: 800 } });

  test('zero visible interactive controls measure below 24x24px across Board, List, Table, Task modal, and Agents views', async ({
    page,
  }) => {
    const { listId } = await setupWorkspace();
    await signIn(page);

    // Board view (with hovered card + active filter chip)
    await page.goto(`/#/list/${listId}`);
    await expect(page.locator('.card').first()).toBeVisible();
    // Add a filter so .filter-chip .x is visible and audited.
    await page.getByRole('button', { name: 'Filter', exact: true }).click();
    const filterPanel = page.locator('.dd-panel');
    await filterPanel.getByRole('button', { name: '+ Rule' }).click();
    await filterPanel.getByRole('group', { name: 'Tag' }).getByLabel('#ux').check();
    await page.keyboard.press('Escape');
    await expect(page.locator('.filter-chip .x')).toBeVisible();
    await page.locator('.card').first().hover();
    expect(await auditDesktopMin24(page), 'Board view sub-24px controls').toEqual([]);

    // List view
    await page.getByRole('button', { name: 'List', exact: true }).click();
    await expect(page.locator('.row').first()).toBeVisible();
    await page.locator('.row').first().hover();
    expect(await auditDesktopMin24(page), 'List view sub-24px controls').toEqual([]);

    // Table view
    await page.getByRole('button', { name: 'Table', exact: true }).click();
    await expect(page.locator('.t-row').first()).toBeVisible();
    await page.locator('.t-row').first().hover();
    expect(await auditDesktopMin24(page), 'Table view sub-24px controls').toEqual([]);

    // Task modal
    await page.locator('.t-title-text').first().click();
    await expect(page.locator('.tw')).toBeVisible();
    expect(await auditDesktopMin24(page), 'Task modal sub-24px controls').toEqual([]);
    await page.keyboard.press('Escape');

    // Agents view
    await page.goto('/#/agents');
    await expect(page.locator('.agents-page, .roster, h2').first()).toBeVisible();
    expect(await auditDesktopMin24(page), 'Agents view sub-24px controls').toEqual([]);
  });

  test('Tab moves keyboard focus through Table and List row controls in DOM order and reveals each control', async ({
    page,
  }) => {
    const { listId } = await setupWorkspace();
    await signIn(page);
    await page.goto(`/#/list/${listId}`);

    // Table view keyboard Tab order: .select -> .check -> .t-title-text -> .t-rename -> .card-more
    await page.getByRole('button', { name: 'Table', exact: true }).click();
    const firstRow = page.locator('.t-row').first();
    await expect(firstRow).toBeVisible();

    const select = firstRow.locator('.select');
    await select.focus();

    const expectedClasses = ['select', 'check', 't-title-text', 't-rename', 'card-more'];
    for (let i = 0; i < expectedClasses.length; i++) {
      const cls = expectedClasses[i];
      if (i > 0) await page.keyboard.press('Tab');
      const state = await page.evaluate(() => {
        const el = document.activeElement as HTMLElement | null;
        if (!el) return null;
        const s = getComputedStyle(el);
        return { cls: el.className, opacity: parseFloat(s.opacity), visibility: s.visibility };
      });
      expect(state?.cls, `Tab step ${i} expected .${cls}`).toContain(cls);
      expect(state?.visibility, `.${cls} visibility`).toBe('visible');
      await expect
        .poll(() => page.evaluate(() => parseFloat(getComputedStyle(document.activeElement as HTMLElement).opacity)), {
          message: `.${cls} opacity`,
        })
        .toBe(1);
    }

    // Pressing Enter on .card-more opens CardMenu
    await page.keyboard.press('Enter');
    await expect(page.locator('.card-menu')).toBeVisible();
    await page.keyboard.press('Escape');
    await expect(page.locator('.card-menu')).toHaveCount(0);

    // List view keyboard Tab reveal: .select, .check, .card-more
    await page.getByRole('button', { name: 'List', exact: true }).click();
    const listRow = page.locator('.row[data-item]').first();
    await expect(listRow).toBeVisible();
    await listRow.locator('.select').focus();
    for (const sel of ['.select', '.check', '.card-more']) {
      const loc = listRow.locator(sel);
      await loc.focus();
      await expect
        .poll(() => loc.evaluate((el) => parseFloat(getComputedStyle(el).opacity)), { message: `List ${sel} opacity` })
        .toBe(1);
      expect(await loc.evaluate((el) => getComputedStyle(el).visibility), `List ${sel} visibility`).toBe('visible');
    }
  });
});

test.describe('coarse pointer and no-hover touch targets', () => {
  test.use({ viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true });

  /** Effective hit box of an element, including any ::after hit-area expansion. */
  async function hitBoxes(page: Page, selector: string) {
    return page.locator(selector).evaluateAll((els) =>
      els.map((el) => {
        const r = el.getBoundingClientRect();
        const after = getComputedStyle(el, '::after');
        const hasAfter = after.content && after.content !== 'none';
        const aw = hasAfter ? parseFloat(after.width) || 0 : 0;
        const ah = hasAfter ? parseFloat(after.height) || 0 : 0;
        const w = Math.max(r.width, aw);
        const h = Math.max(r.height, ah);
        const cx = r.left + r.width / 2;
        const cy = r.top + r.height / 2;
        return { left: cx - w / 2, right: cx + w / 2, top: cy - h / 2, bottom: cy + h / 2, w, h };
      }),
    );
  }

  function expectNoOverlap(boxes: { left: number; right: number; top: number; bottom: number }[], name: string) {
    for (let i = 0; i < boxes.length; i++) {
      for (let j = i + 1; j < boxes.length; j++) {
        const a = boxes[i];
        const b = boxes[j];
        const ox = Math.min(a.right, b.right) - Math.max(a.left, b.left);
        const oy = Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top);
        // Allow <= 1px subpixel rounding tolerance.
        expect(ox > 1 && oy > 1, `${name} siblings ${i} and ${j} overlap by ${ox}x${oy}`).toBe(false);
      }
    }
  }

  test('touch targets reach 44x44px without sibling overlap, and triggers are visible and open on first tap', async ({
    page,
  }) => {
    const { listId } = await setupWorkspace();
    await signedIn(page, `/#/list/${listId}`);
    const card = page.locator('.card', { hasText: 'Primary audit task' });
    await expect(card).toBeVisible();

    // Without prior hover: .col-tools and .card-tools / .card-more are immediately visible.
    const colToolsOpacity = await page.locator('.col-tools').first().evaluate((el) => parseFloat(getComputedStyle(el).opacity));
    expect(colToolsOpacity).toBe(1);
    const cardMoreOpacity = await card.locator('.card-more').evaluate((el) => parseFloat(getComputedStyle(el).opacity));
    expect(cardMoreOpacity).toBe(1);

    // Check 44x44px hit boxes and zero sibling overlap in .col-tools and .card-tools.
    const colBtns = await hitBoxes(page, '.column:first-child .col-tools button');
    expect(colBtns.length).toBeGreaterThanOrEqual(2);
    for (const b of colBtns) {
      expect(b.w).toBeGreaterThanOrEqual(43.5);
      expect(b.h).toBeGreaterThanOrEqual(43.5);
    }
    expectNoOverlap(colBtns, '.col-tools');

    const cardToolBtns = await hitBoxes(page, '.card:has-text("Primary audit task") .card-tools button');
    expect(cardToolBtns.length).toBeGreaterThanOrEqual(3); // check, card-run, card-more
    for (const b of cardToolBtns) {
      expect(b.w).toBeGreaterThanOrEqual(43.5);
      expect(b.h).toBeGreaterThanOrEqual(43.5);
    }
    expectNoOverlap(cardToolBtns, '.card-tools');

    const copyBoxes = await hitBoxes(page, '.card:has-text("Primary audit task") .card-copy');
    expect(copyBoxes[0].w).toBeGreaterThanOrEqual(43.5);
    expect(copyBoxes[0].h).toBeGreaterThanOrEqual(43.5);

    // First tap on card .card-more opens CardMenu immediately without prior hover.
    await card.locator('.card-more').tap();
    await expect(page.locator('.card-menu')).toBeVisible();
    await page.keyboard.press('Escape');
    await expect(page.locator('.card-menu')).toHaveCount(0);

    // Check .filter-chip .x reaches 44x44px on coarse pointer.
    await page.getByRole('button', { name: 'Filter', exact: true }).tap();
    const filterPanel = page.locator('.dd-panel');
    await filterPanel.getByRole('button', { name: '+ Rule' }).tap();
    await filterPanel.getByRole('group', { name: 'Tag' }).getByLabel('#ux').check();
    await page.keyboard.press('Escape');
    await expect(page.locator('.filter-chip .x')).toBeVisible();
    const chipX = await hitBoxes(page, '.filter-chip .x');
    expect(chipX[0].w).toBeGreaterThanOrEqual(43.5);
    expect(chipX[0].h).toBeGreaterThanOrEqual(43.5);

    // Table view on touch: .card-more visible on initial render and opens on first tap; .select and .check >= 44px without overlap.
    await page.getByRole('button', { name: 'Table', exact: true }).tap();
    const tRow = page.locator('.t-row').first();
    await expect(tRow).toBeVisible();
    const tMoreOpacity = await tRow.locator('.card-more').evaluate((el) => parseFloat(getComputedStyle(el).opacity));
    expect(tMoreOpacity).toBe(1);
    const tRowControls = await hitBoxes(page, '.t-row:first-child .select, .t-row:first-child .check');
    for (const b of tRowControls) {
      expect(b.w).toBeGreaterThanOrEqual(43.5);
      expect(b.h).toBeGreaterThanOrEqual(43.5);
    }
    expectNoOverlap(tRowControls, '.t-row .select + .check');
    await tRow.locator('.card-more').tap();
    await expect(page.locator('.card-menu')).toBeVisible();
  });
});

test.describe('320px mobile viewport in Classic and Quiet glass', () => {
  test.use({ viewport: { width: 320, height: 640 }, hasTouch: true, isMobile: true });

  test('no horizontal page overflow on 320px viewport in Classic and Quiet glass themes', async ({ page }) => {
    const { listId } = await setupWorkspace();
    await signedIn(page, `/#/list/${listId}`);
    await expect(page.locator('.card').first()).toBeVisible();

    // Classic theme
    const classicOverflow = await page.evaluate(() => document.documentElement.scrollWidth > window.innerWidth);
    expect(classicOverflow).toBe(false);

    // Quiet glass theme
    await page.evaluate(() => {
      document.documentElement.setAttribute('data-style', 'glass');
      document.documentElement.setAttribute('data-scheme', 'dark');
    });
    const glassOverflow = await page.evaluate(() => document.documentElement.scrollWidth > window.innerWidth);
    expect(glassOverflow).toBe(false);
  });
});
