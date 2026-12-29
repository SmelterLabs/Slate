// Drag by finger (lib/touchdrag.ts) on an iPhone and an iPad, and manual order by mouse on a
// desktop: real touch events through Chromium's DevTools protocol, so the browser scrolls,
// fires its own long-press menu and synthesizes clicks exactly as it would under a finger.
import { expect, type Page } from '@playwright/test';
import { workspaceDay } from '../src/lib/quickadd';
import { HOLD_MS } from '../src/lib/touchdrag';
import { addDays } from '../src/lib/when';
import { today } from './seed';
import { api, calendarTest as test, countRequests, screenshots, seed, shotsDir, signedIn } from './support';

// SLATE_SCREENSHOTS=1 writes screenshots into docs/img/.
const shot = screenshots();

interface Made {
  listId: string;
  ids: Record<string, string>;
}

// Lists made here are archived afterwards, so later specs see the Everything board they expect.
const made: string[] = [];
test.afterAll(async () => {
  for (const id of made.splice(0)) await api('PATCH', `/lists/${id}`, { archived: true });
});

/** A fresh list (To do / Doing / Done) with the given cards, so tests don't share state. */
async function makeList(name: string, titles: string[]): Promise<Made> {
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
  const ids: Record<string, string> = {};
  for (const title of titles) ids[title] = (await api<{ id: string }>('POST', '/items', { list_id: list.id, title })).id;
  return { listId: list.id, ids };
}

type Pt = { x: number; y: number };

async function center(page: Page, selector: string): Promise<Pt> {
  // Mid-screen first: a finger cannot reach a row that other tests' cards pushed below the fold
  // or under the toast at the foot of the screen.
  await page.locator(selector).first().evaluate((el) => el.scrollIntoView({ block: 'center' }));
  const box = await page.locator(selector).first().boundingBox();
  if (!box) throw new Error(`no box for ${selector}`);
  return { x: box.x + box.width / 2, y: box.y + box.height / 2 };
}

/** The page has drawn its next frame: a finger's moves come one per frame, as a real one's do,
 * so the browser reads a slide (and its speed) rather than a jump. */
const frame = (page: Page) => page.evaluate(() => new Promise((r) => requestAnimationFrame(() => r(null))));

/** A finger: down, held until the card lifts (`lift`; otherwise it slides at once), then
 * through `path` (each point in eight moves, one per frame), and up. Each move resolves once the
 * page has handled it, so the drag has already seen where the finger is. A slide that a slow machine
 * starts so late that the finger has rested for a hold is taken back and made again. */
type Step = Pt | (() => Promise<Pt>) | { until: () => Promise<boolean> } | { run: () => Promise<void> };

async function finger(page: Page, from: Pt, path: Step[], lift = true) {
  const cdp = await page.context().newCDPSession(page);
  const touch = (type: 'touchStart' | 'touchMove' | 'touchEnd' | 'touchCancel', p?: Pt) =>
    cdp.send('Input.dispatchTouchEvent', { type, touchPoints: p ? [{ x: p.x, y: p.y }] : [] });
  const down = Date.now();
  await touch('touchStart', from);
  if (lift) await expect(page.locator('.touch-lifted')).toHaveCount(1); // the long press took
  let at = from;
  for (const step of path) {
    if ('run' in step) {
      await step.run(); // mid-gesture: a screenshot, a check
      continue;
    }
    if ('until' in step) {
      // Rest in place until it holds (auto-scroll at an edge keeps going while the finger is still).
      await expect.poll(step.until).toBe(true);
      continue;
    }
    const to = typeof step === 'function' ? await step() : step;
    for (let i = 1; i <= 8; i++) {
      await touch('touchMove', { x: at.x + ((to.x - at.x) * i) / 8, y: at.y + ((to.y - at.y) * i) / 8 });
      await frame(page);
    }
    if (!lift && Date.now() - down > HOLD_MS && (await page.locator('.touch-lifted').count())) {
      await touch('touchCancel');
      await cdp.detach();
      await expect(page.locator('.touch-lifted')).toHaveCount(0);
      return finger(page, from, path, lift);
    }
    at = to;
  }
  await touch('touchEnd');
  await cdp.detach();
}

async function statusOf(id: string) {
  return (await api<{ status: { name: string } }>('GET', `/items/${id}`)).status.name;
}

async function order(listId: string, status: string): Promise<string[]> {
  const items = await api<{ title: string; position: number; status: { name: string } }[]>(
    'GET',
    `/items?list_id=${listId}&limit=100`,
  );
  return items
    .filter((i) => i.status.name === status)
    .sort((a, b) => a.position - b.position)
    .map((i) => i.title);
}

/** A sideways swipe: no hold, a quick slide. */
async function swipeRow(page: Page, selector: string, dx: number) {
  const c = await center(page, selector);
  await finger(page, c, [{ x: c.x + dx, y: c.y }], false);
}

test.describe('iPhone', () => {
  test.use({ viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true });

  test('long-press lifts a card; dragging to the edge scrolls the board to the next column', async ({ page }) => {
    const { listId, ids } = await makeList('Touch board', ['Lift me', 'Stay put']);
    await signedIn(page, `/#/list/${listId}`);
    await expect(page.locator('.column')).toHaveCount(3);
    const start = await center(page, '.card:has-text("Lift me")');
    const before = await page.locator('.kanban').evaluate((el) => el.scrollLeft);

    await finger(page, start, [
      { x: 386, y: start.y }, // the right edge: the board scrolls along
      {
        until: async () => {
          const box = await page.locator('.column[data-status="Doing"]').boundingBox();
          return !!box && box.x < 150;
        },
      },
      async () => {
        // Back over Doing, now that it has scrolled in, and wait until the board takes it there.
        const box = (await page.locator('.column[data-status="Doing"]').boundingBox())!;
        return { x: Math.min(box.x + box.width / 2, 195), y: start.y };
      },
      { until: () => page.locator('.column[data-status="Doing"]').evaluate((el) => el.classList.contains('over')) },
      { run: () => shot(page, 'touch-drag-phone') },
    ]);
    await expect.poll(() => statusOf(ids['Lift me'])).toBe('Doing');
    expect(await page.locator('.kanban').evaluate((el) => el.scrollLeft)).toBeGreaterThan(before);
    await expect(page.locator('.touch-ghost')).toHaveCount(0);
    // The finger lifting did not open the task underneath.
    await expect(page.locator('.tw')).toHaveCount(0);
  });

  test('a quick swipe scrolls instead of dragging, and a tap still opens the task', async ({ page }) => {
    const { listId, ids } = await makeList('Touch swipe', ['Swipe past me']);
    await signedIn(page, `/#/list/${listId}`);
    const start = await center(page, '.card:has-text("Swipe past me")');
    const kanban = page.locator('.kanban');
    const scrolled = () => kanban.evaluate((el) => el.scrollLeft);
    // At rest: the board has not moved across two drawn frames (a fling moves it every frame).
    const resting = () =>
      kanban.evaluate(
        (el) =>
          new Promise<boolean>((r) => {
            const at = el.scrollLeft;
            requestAnimationFrame(() => requestAnimationFrame(() => r(el.scrollLeft === at)));
          }),
      );
    // The swipe scrolls the board and never lifts the card: no ghost, no card left pressed.
    await finger(page, start, [{ x: start.x - 200, y: start.y }], false);
    await expect.poll(scrolled).toBeGreaterThan(0);
    await expect.poll(resting).toBe(true);
    await expect(page.locator('.touch-pressed')).toHaveCount(0);
    await expect(page.locator('.touch-ghost')).toHaveCount(0);
    expect(await statusOf(ids['Swipe past me'])).toBe('To do');

    // Back to the start, and tap once the board is at rest there. Chromium still swallows a tap
    // that comes soon after a fling (it reads it as the touch that stops the fling), and nothing
    // in the page says when that window closes: tap until the task opens.
    // A fling still running moves the board on after it is put back, so put it back until it stays.
    await expect(async () => {
      await kanban.evaluate((el) => (el.scrollLeft = 0));
      expect(await resting()).toBe(true);
      expect(await scrolled()).toBe(0);
    }).toPass();
    await expect(async () => {
      if (!(await page.locator('.tw').count())) await page.locator('.card', { hasText: 'Swipe past me' }).tap({ timeout: 1000 });
      await expect(page.locator('.tw')).toBeVisible({ timeout: 300 });
    }).toPass({ intervals: [100, 200, 400] });
  });

  test('hold and let go without moving opens the card menu', async ({ page }) => {
    const { listId } = await makeList('Touch menu', ['Hold me']);
    await signedIn(page, `/#/list/${listId}`);
    const start = await center(page, '.card:has-text("Hold me")');
    await finger(page, start, []);
    await expect(page.locator('.card-menu, .menu-pop, .dd-panel').first()).toBeVisible();
    await expect(page.locator('.tw')).toHaveCount(0);
    await shot(page, 'touch-hold-menu');
  });
  test('swipe a My Work row right to complete, left to snooze to tomorrow', async ({ page }) => {
    const { listId, ids } = await makeList('Touch swipes', []);
    for (const title of ['Swipe done', 'Swipe later']) {
      ids[title] = (
        await api<{ id: string }>('POST', '/items', { list_id: listId, title, assignees: ['alex'], due_at: addDays(today(), -2) })
      ).id;
    }
    await signedIn(page, '/#/home');
    await expect(page.locator('.work-row', { hasText: 'Swipe done' })).toBeVisible();
    if (shotsDir()) {
      const c = await center(page, '.work-row:has-text("Swipe done")');
      await finger(page, c, [{ x: c.x + 120, y: c.y }, { run: () => shot(page, 'touch-swipe') }, { x: c.x, y: c.y }], false);
    }
    await swipeRow(page, '.work-row:has-text("Swipe done")', 160);
    await expect.poll(() => statusOf(ids['Swipe done'])).toBe('Done');

    await swipeRow(page, '.work-row:has-text("Swipe later")', -160);
    await expect(page.locator('.toast')).toContainText('Snoozed');
    await expect
      .poll(async () => {
        const it = await api<{ due_at: string }>('GET', `/items/${ids['Swipe later']}`);
        return workspaceDay(new Date(it.due_at));
      })
      .toBe(addDays(today(), 1));
    // A short swipe springs back and changes nothing.
    const before = await api<{ due_at: string }>('GET', `/items/${ids['Swipe later']}`);
    const changes = countRequests(page, 'PATCH', `/items/${ids['Swipe later']}`);
    await swipeRow(page, '.work-row:has-text("Swipe later")', -40);
    await expect(page.locator('.swipe-under')).toHaveCount(0); // sprung back: the swipe is over
    expect(changes(), 'a short swipe sends no change').toBe(0);
    expect((await api<{ due_at: string }>('GET', `/items/${ids['Swipe later']}`)).due_at).toBe(before.due_at);
  });

  test('pull down at the top to refresh', async ({ page }) => {
    const { listId } = await makeList('Touch pull', ['Already here']);
    await signedIn(page, `/#/list/${listId}`);
    await expect(page.locator('.card', { hasText: 'Already here' })).toBeVisible();
    const reloads: string[] = [];
    page.on('request', (r) => {
      if (new URL(r.url()).pathname === '/api/v1/lists') reloads.push(r.url());
    });
    const c = await center(page, '.card:has-text("Already here")');
    const cdp = await page.context().newCDPSession(page);
    await cdp.send('Input.dispatchTouchEvent', { type: 'touchStart', touchPoints: [{ x: c.x, y: c.y }] });
    for (let i = 1; i <= 12; i++) {
      await cdp.send('Input.dispatchTouchEvent', { type: 'touchMove', touchPoints: [{ x: c.x, y: c.y + i * 18 }] });
      await frame(page);
    }
    await expect(page.locator('.ptr.armed')).toBeVisible();
    await shot(page, 'touch-pull-refresh');
    await cdp.send('Input.dispatchTouchEvent', { type: 'touchEnd', touchPoints: [] });
    await expect.poll(() => reloads.length).toBeGreaterThan(0);
    await expect(page.locator('.ptr')).toHaveCount(0);
    await expect(page.locator('.card', { hasText: 'Already here' })).toBeVisible();
  });

  test('offline: a banner says so, and a change says it was not saved', async ({ page, context }) => {
    const { listId } = await makeList('Touch offline', ['No signal']);
    await signedIn(page, `/#/list/${listId}`);
    const card = page.locator('.card', { hasText: 'No signal' });
    await expect(card).toBeVisible();
    // Hold for the card menu first: a fresh DevTools session resets the offline emulation.
    await finger(page, await center(page, '.card:has-text("No signal")'), []);
    await context.setOffline(true);
    await expect(page.locator('.banner.offline')).toBeVisible();
    await page.locator('.card-menu').getByRole('menuitem', { name: 'Complete' }).tap();
    await expect(page.locator('.toast')).toContainText('offline');
    await shot(page, 'touch-offline');
    await context.setOffline(false);
    await expect(page.locator('.banner.offline')).toHaveCount(0);
  });
});

test.describe('iPad', () => {
  test.use({ viewport: { width: 820, height: 1180 }, hasTouch: true, isMobile: true });

  test('drag a card between two others: it stays in that order', async ({ page }) => {
    const { listId } = await makeList('Touch order', ['First', 'Second', 'Third']);
    await signedIn(page, `/#/list/${listId}`);
    await expect(page.locator('.column[data-status="To do"] .card')).toHaveCount(3);
    const third = await center(page, '.card:has-text("Third")');
    const first = await page.locator('.card:has-text("First")').boundingBox();
    await finger(page, third, [{ x: third.x, y: first!.y + 4 }, { run: () => shot(page, 'touch-reorder-ipad') }]);
    await expect.poll(() => order(listId, 'To do')).toEqual(['Third', 'First', 'Second']);
    await expect(page.locator('.column[data-status="To do"] .card .title, .column[data-status="To do"] .card')).not.toHaveCount(0);
  });

  test('a card held by a part that someone else’s change takes away still follows and drops', async ({ page }) => {
    const { listId, ids } = await makeList('Touch redrawn', ['Held']);
    await api('PATCH', `/items/${ids.Held}`, { body_md: 'Some words' });
    await signedIn(page, `/#/list/${listId}`, { live: true });
    const mark = '.card:has-text("Held") [title="Has a description"]';
    const start = await center(page, mark);
    const doing = (await page.locator('.column[data-status="Doing"]').boundingBox())!;
    await finger(page, start, [
      { x: start.x + 20, y: start.y + 20 },
      {
        run: async () => {
          await api('PATCH', `/items/${ids.Held}`, { body_md: '' }, seed().agent);
          await expect(page.locator(`.column ${mark}`)).toHaveCount(0);
        },
      },
      { x: doing.x + doing.width / 2, y: start.y },
    ]);
    await expect(page.locator('.touch-ghost')).toHaveCount(0);
    await expect.poll(() => statusOf(ids.Held)).toBe('Doing');
  });

  test('reorder checklist entries by finger', async ({ page }) => {
    const { listId, ids } = await makeList('Touch checklist', ['Has a checklist']);
    await api('POST', `/items/${ids['Has a checklist']}/checklists`, { name: 'Steps', items: ['One', 'Two', 'Three'] });
    await signedIn(page, `/#/list/${listId}`);
    await page.locator('.card', { hasText: 'Has a checklist' }).tap();
    const three = page.locator('.checklist li', { hasText: 'Three' });
    await three.scrollIntoViewIfNeeded();
    const from = await center(page, '.checklist li:has-text("Three") .grip');
    const one = await page.locator('.checklist li', { hasText: 'One' }).boundingBox();
    await finger(page, from, [{ x: from.x, y: one!.y + 3 }]);
    await expect
      .poll(async () => {
        const [cl] = await api<{ items: { title: string; position: number }[] }[]>(
          'GET',
          `/items/${ids['Has a checklist']}/checklists`,
        );
        return [...cl.items].sort((a, b) => a.position - b.position).map((e) => e.title);
      })
      .toEqual(['Three', 'One', 'Two']);
  });
});

test.describe('desktop', () => {
  test('drag a card between two others with the mouse keeps that order', async ({ page }) => {
    const { listId } = await makeList('Mouse order', ['Alpha', 'Bravo', 'Charlie']);
    await signedIn(page, `/#/list/${listId}`);
    const target = page.locator('.card', { hasText: 'Alpha' });
    await page.locator('.card', { hasText: 'Charlie' }).dragTo(target, { targetPosition: { x: 20, y: 3 } });
    await expect.poll(() => order(listId, 'To do')).toEqual(['Charlie', 'Alpha', 'Bravo']);
  });
});
