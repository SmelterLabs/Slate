import { expect, type Page } from '@playwright/test';
import { workspaceDay } from '../src/lib/quickadd';
import { addDays } from '../src/lib/when';
import { calendarNow, today, WORKSPACE_TIMEZONE } from './seed';
import { api, calendarTest as test, signIn } from './support';

// The ClickUp-style board: folded empty days, + Add Task per column, the Done column, clickable
// pills and the Customize panel. Runs last, in its own section so earlier specs are untouched.

test.use({ viewport: { width: 1920, height: 1080 } });

const column = (page: Page, key: string) => page.locator(`.column[data-group="${key}"]`);
const card = (page: Page, title: string) => page.locator('.card', { hasText: title });

let sectionId = '';
let listId = '';

test.beforeAll(async () => {
  sectionId = (await api<{ id: string }>('POST', '/sections', { name: `Board lab ${Date.now()}`, audience: 'personal' })).id;
  listId = (await api<{ id: string }>('POST', '/lists', { section_id: sectionId, name: 'Lab' })).id;
  await api('POST', '/items', { list_id: listId, title: 'Lab today', due_at: today(), tags: ['lab'] });
  await api('POST', '/items', { list_id: listId, title: 'Lab undated', body_md: 'has notes', priority: 'high' });
});

async function labBoard(page: Page) {
  await signIn(page);
  await page.goto(`/#/section/${sectionId}`);
  await expect(column(page, 'today')).toBeVisible();
}

test('empty day columns fold to a strip; opening one sticks across a reload', async ({ page }) => {
  await labBoard(page);
  const day = addDays(today(), 2);
  await expect(column(page, day)).toHaveClass(/collapsed/);
  await expect(column(page, 'today')).not.toHaveClass(/collapsed/);
  // Shown at once, saved to the account a moment later: reload once it is saved.
  const saved = page.waitForResponse((r) => r.request().method() === 'PATCH' && r.url().endsWith('/me/prefs') && r.ok());
  await column(page, day).locator('.column-strip').click();
  await expect(column(page, day)).not.toHaveClass(/collapsed/);
  await saved;
  await page.reload();
  await expect(column(page, day)).not.toHaveClass(/collapsed/);
  await column(page, day).getByRole('button', { name: 'Column options' }).click();
  await page.getByRole('button', { name: 'Collapse column' }).click();
  await expect(column(page, day)).toHaveClass(/collapsed/);
});

test('folded columns and the theme follow the account to another device', async ({ page, browser }) => {
  await labBoard(page);
  const day = addDays(today(), 3);
  await column(page, day).locator('.column-strip').click();
  await expect(column(page, day)).not.toHaveClass(/collapsed/);
  // The theme is the person's, not the view's: Settings, Appearance (a second tab of this device).
  const settings = await page.context().newPage();
  await settings.clock.setFixedTime(calendarNow());
  await signIn(settings);
  await settings.goto('/#/settings/appearance');
  const theme = settings.getByRole('group', { name: 'Theme' });
  await theme.getByRole('button', { name: 'Dark', exact: true }).click();
  await expect(page.locator('html')).toHaveAttribute('data-theme', 'dark');

  // A second device: its own, empty storage, signed in with the same account.
  const other = await browser.newContext({ timezoneId: WORKSPACE_TIMEZONE });
  const phone = await other.newPage();
  await phone.clock.setFixedTime(calendarNow());
  await labBoard(phone);
  await expect(column(phone, day)).not.toHaveClass(/collapsed/);
  await expect(phone.locator('html')).toHaveAttribute('data-theme', 'dark');

  // And live: folding it back on the first device folds it on the second.
  await column(page, day).getByRole('button', { name: 'Column options' }).click();
  await page.getByRole('button', { name: 'Collapse column' }).click();
  await expect(column(phone, day)).toHaveClass(/collapsed/);
  await theme.getByRole('button', { name: 'Auto', exact: true }).click();
  await expect(phone.locator('html')).not.toHaveAttribute('data-theme', /.+/);
  await other.close();
});

test('the Quiet glass style is picked in Settings and follows the account to another device', async ({ page, browser }) => {
  await labBoard(page);
  await expect(page.locator('html')).not.toHaveAttribute('data-style', /.+/);
  // From the board: the gear at the foot of the sidebar, then Appearance (where Settings opens).
  await page.locator('.nav-foot').getByRole('link', { name: 'Settings' }).click();
  await expect(page.getByRole('heading', { name: 'Appearance', level: 1 })).toBeVisible();
  const style = page.getByRole('group', { name: 'Style' });
  await style.getByRole('button', { name: 'Quiet glass' }).click();
  await expect(page.locator('html')).toHaveAttribute('data-style', 'glass');
  await expect(style.getByRole('button', { name: 'Quiet glass' })).toHaveAttribute('aria-pressed', 'true');

  const other = await browser.newContext({ timezoneId: WORKSPACE_TIMEZONE });
  const phone = await other.newPage();
  await phone.clock.setFixedTime(calendarNow());
  await labBoard(phone);
  await expect(phone.locator('html')).toHaveAttribute('data-style', 'glass');

  // Back to Classic on the first device: the second follows live.
  await style.getByRole('button', { name: 'Classic' }).click();
  await expect(phone.locator('html')).not.toHaveAttribute('data-style', /.+/);
  await other.close();
});

test('+ Add Task in a day column files a task due that day, with quick-add syntax', async ({ page }) => {
  await labBoard(page);
  const tomorrow = addDays(today(), 1);
  await column(page, 'today').getByRole('button', { name: 'Add Task', exact: true }).click();
  const box = column(page, 'today').getByLabel('New task in Today');
  await box.fill('Typed in Today #lab !urgent');
  await box.press('Enter');
  await expect(column(page, 'today')).toContainText('Typed in Today');
  const found = await api<{ due_at: string; priority: string; tags: string[]; list_id: string }[]>(
    'GET',
    `/items?list_id=${listId}&q=Typed`,
  );
  expect(found).toHaveLength(1);
  expect(workspaceDay(new Date(found[0].due_at))).toBe(today());
  expect(found[0]).toMatchObject({ priority: 'urgent', tags: ['lab'], list_id: listId });
  await box.press('Escape');

  // A folded column opens for typing from its own + button once shown.
  await column(page, tomorrow).locator('.column-strip').click();
  await column(page, tomorrow).getByRole('button', { name: 'Add task to Tomorrow' }).click();
  await column(page, tomorrow).getByLabel('New task in Tomorrow').fill('Typed in the folded column');
  await column(page, tomorrow).getByLabel('New task in Tomorrow').press('Enter');
  await expect(column(page, tomorrow)).toContainText('Typed in the folded column');
});

test('the due pill reschedules in one click; dropping on Done completes', async ({ page }) => {
  await labBoard(page);
  const tomorrow = addDays(today(), 1);
  await card(page, 'Lab today').hover();
  await card(page, 'Lab today').getByRole('button', { name: 'Due date' }).click();
  await page.getByRole('button', { name: 'Tomorrow', exact: true }).click();
  await expect(column(page, tomorrow)).toContainText('Lab today');

  await card(page, 'Lab undated').dragTo(column(page, 'done'));
  await expect(column(page, 'done')).toContainText('Lab undated');
  await expect
    .poll(async () => (await api<{ status: { kind: string } }[]>('GET', `/items?list_id=${listId}&q=undated`))[0].status.kind)
    .toBe('done');
});

test('Customize toggles card fields and title lines for the view', async ({ page }) => {
  await labBoard(page);
  await expect(card(page, 'Lab today').locator('.tag-pill')).toHaveText(['lab']);
  await page.getByRole('button', { name: 'Customize' }).click();
  const panel = page.getByLabel('Customize view');
  await panel.getByRole('switch', { name: 'Tags' }).uncheck();
  await expect(card(page, 'Lab today').locator('.tag-pill')).toHaveCount(0);
  await panel.getByRole('button', { name: 'Full' }).click();
  await expect(card(page, 'Lab today').locator('.card-title')).not.toHaveClass(/clamped/);
  // Unsaved changes, as with any toolbar edit.
  await expect(page.locator('.view-tab.on .dirty')).toBeVisible();
});

test('right-click opens the card menu; priority from there', async ({ page }) => {
  await labBoard(page);
  await card(page, 'Lab today').click({ button: 'right' });
  await page.getByRole('button', { name: 'Priority low' }).click();
  await expect(card(page, 'Lab today').locator('.prio')).toHaveText('Low');
});

test('overflowing due-date board keeps its horizontal scrollbar in view across styles and viewports', async ({ page }) => {
  const wideSection = (await api<{ id: string }>('POST', '/sections', { name: `Wide scroll ${Date.now()}`, audience: 'personal' })).id;
  const wideList = (await api<{ id: string }>('POST', '/lists', { section_id: wideSection, name: 'Combo' })).id;
  try {
    await api('POST', '/items', { list_id: wideList, title: 'Past task', due_at: addDays(today(), -2) });
    for (let i = 0; i < 12; i++) {
      await api('POST', '/items', { list_id: wideList, title: `Today card ${i + 1}`, due_at: today() });
    }
    for (let d = 1; d <= 6; d++) {
      await api('POST', '/items', { list_id: wideList, title: `Day +${d} task`, due_at: addDays(today(), d) });
    }
    await api('POST', '/items', { list_id: wideList, title: 'Later task', due_at: addDays(today(), 14) });
    await api('POST', '/items', { list_id: wideList, title: 'No date card' });

    await page.setViewportSize({ width: 1280, height: 720 });
    await signIn(page);
    await page.goto(`/#/section/${wideSection}`);
    await expect(column(page, 'today')).toBeVisible();
    await expect(column(page, 'none')).toBeAttached();

    const checkHorizontalScroll = async () => {
      const layout = await page.evaluate(() => {
        const main = document.querySelector<HTMLElement>('main.main')!;
        const kanban = document.querySelector<HTMLElement>('.kanban.cu-board')!;
        const mainRect = main.getBoundingClientRect();
        const kanbanRect = kanban.getBoundingClientRect();
        const style = getComputedStyle(kanban);
        return {
          mainOverflowY: main.scrollHeight - main.clientHeight,
          kanbanBottom: kanbanRect.bottom,
          mainBottom: mainRect.bottom,
          viewportHeight: window.innerHeight,
          overflowX: style.overflowX,
          scrollWidth: kanban.scrollWidth,
          clientWidth: kanban.clientWidth,
        };
      });
      expect(layout.mainOverflowY).toBeLessThanOrEqual(1);
      expect(layout.kanbanBottom).toBeLessThanOrEqual(layout.mainBottom + 1);
      expect(layout.kanbanBottom).toBeLessThanOrEqual(layout.viewportHeight + 1);
      expect(layout.overflowX).toBe('auto');
      expect(layout.scrollWidth).toBeGreaterThan(layout.clientWidth + 100);

      // Scroll right to the "No due date" column and confirm it enters the visible board.
      const scrolled = await page.evaluate(() => {
        const kanban = document.querySelector<HTMLElement>('.kanban.cu-board')!;
        const noneCol = kanban.querySelector<HTMLElement>('.column[data-group="none"]')!;
        noneCol.scrollIntoView({ inline: 'center', block: 'nearest' });
        const kr = kanban.getBoundingClientRect();
        const nr = noneCol.getBoundingClientRect();
        return { scrollLeft: kanban.scrollLeft, colLeft: nr.left, colRight: nr.right, boardLeft: kr.left, boardRight: kr.right };
      });
      expect(scrolled.scrollLeft).toBeGreaterThan(0);
      expect(scrolled.colLeft).toBeGreaterThanOrEqual(scrolled.boardLeft - 1);
      expect(scrolled.colRight).toBeLessThanOrEqual(scrolled.boardRight + 1);

      // Reset scroll and verify per-column vertical scrolling + sticky header on Today.
      const colScroll = await page.evaluate(() => {
        const kanban = document.querySelector<HTMLElement>('.kanban.cu-board')!;
        kanban.scrollLeft = 0;
        const todayCol = kanban.querySelector<HTMLElement>('.column[data-group="today"]')!;
        const head = todayCol.querySelector<HTMLElement>('.column-head')!;
        const cards = todayCol.querySelector<HTMLElement>('.cards')!;
        const beforeTop = head.getBoundingClientRect().top;
        cards.scrollTop = 200;
        const afterTop = head.getBoundingClientRect().top;
        return { scrollHeight: cards.scrollHeight, clientHeight: cards.clientHeight, scrollTop: cards.scrollTop, beforeTop, afterTop };
      });
      expect(colScroll.scrollHeight).toBeGreaterThan(colScroll.clientHeight);
      expect(colScroll.scrollTop).toBeGreaterThan(0);
      expect(Math.abs(colScroll.afterTop - colScroll.beforeTop)).toBeLessThanOrEqual(1);
    };

    // Classic style at desktop width.
    await checkHorizontalScroll();

    // Quiet glass style at desktop width.
    await page.evaluate(() => {
      document.documentElement.dataset.style = 'glass';
      document.documentElement.dataset.scheme = 'dark';
    });
    await checkHorizontalScroll();

    // Narrow / phone viewport: horizontal scrolling still reaches "No due date" inside the viewport.
    await page.setViewportSize({ width: 390, height: 844 });
    await checkHorizontalScroll();
  } finally {
    await api('PATCH', `/sections/${wideSection}`, { archived: true });
  }
});
