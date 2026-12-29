// Autosave in a page: a typing pause costs one request, and the saved text is the typed text
// when someone else is editing too, when a save is slow, fails or loses its answer, and when the
// page is closed while one is on its way.
import { expect, test, type Page, type Request } from '@playwright/test';
import { api, seed, signIn, streamLive } from './support';

interface Doc { id: string; title: string; body_md: string; revision: number }

const editor = (page: Page) => page.getByRole('textbox', { name: 'Page text', exact: true });
const stored = (id: string) => api<Doc>('GET', `/docs/${id}`);
const storedText = (id: string) => async () => (await stored(id)).body_md;
const isSave = (id: string) => (r: { url(): string; request(): { method(): string } }) =>
  r.request().method() === 'PATCH' && r.url().endsWith(`/docs/${id}`);

async function newPage(body_md = 'First line', place: object = {}) {
  return api<Doc>('POST', '/docs', { title: `Autosave ${Date.now()}`, body_md, ...place });
}

async function open(page: Page, id: string) {
  await page.goto(`/#/docs/${id}`);
  await expect(editor(page)).toBeVisible();
  await streamLive(page);
}

/** Put the caret at the end of the page's last paragraph. */
async function toEnd(page: Page) {
  await editor(page).locator('p').last().click();
  await page.keyboard.press('Control+End');
}

/** Type `words` as one run, with no pause in it long enough to save: the page's clock stands still
 *  meanwhile, however slow the machine. */
async function type(page: Page, words: string) {
  await stopClock(page);
  await page.keyboard.type(words);
  await page.clock.resume();
}

/** Stop the page's clock a moment from now. Its timers run again with `runFor` or `resume`. */
async function stopClock(page: Page) {
  await expect(async () => {
    const now = await page.evaluate(() => Date.now());
    await page.clock.pauseAt(now + 1000); // refused when that is past already
  }).toPass();
}

/** The API calls this page makes from now on, without the stream, and a wait for it to go quiet:
 *  with its clock stopped, its timers are run until they and the answers bring no new call. */
function calls(page: Page) {
  const seen: string[] = [];
  const open = new Set<Request>();
  page.on('request', (r) => {
    const { pathname } = new URL(r.url());
    if (!pathname.startsWith('/api/v1/') || pathname.endsWith('/events/stream')) return;
    seen.push(`${r.method()} ${pathname.slice(7)}`);
    open.add(r);
  });
  page.on('requestfinished', (r) => void open.delete(r));
  page.on('requestfailed', (r) => void open.delete(r));
  const quiet = async () => {
    let before;
    do {
      before = seen.length;
      await page.clock.runFor(2000); // longer than every timer a live event starts
      await expect.poll(() => open.size).toBe(0);
    } while (seen.length > before);
  };
  return { seen, quiet };
}

test.beforeEach(async ({ page }) => {
  await page.clock.install();
  await signIn(page);
});

test('a typing pause sends one request, and the page around the text still follows', async ({ page }) => {
  const doc = await newPage();
  await api('POST', `/docs/${doc.id}/comments`, { body_md: 'Before the edit' });
  const { seen, quiet } = calls(page);
  await open(page, doc.id);
  await page.getByRole('button', { name: 'Discussion', exact: true }).click();
  const panel = page.getByRole('complementary', { name: 'Discussion' });
  await expect(panel.getByText('Before the edit')).toBeVisible();
  await expect(panel.locator('.dd-rev.stale')).toHaveCount(0);
  await toEnd(page);
  await stopClock(page);
  await quiet(); // what opening the page asks for has been asked
  seen.length = 0;
  // Each save's own live event has come once it shows in the discussion's history. The page's
  // timers apply it, so they run while this waits.
  const history = async (line: string) => {
    await expect(async () => {
      await page.clock.runFor(500);
      await expect(panel).toContainText(line, { timeout: 250 });
    }).toPass();
    await quiet();
  };
  let text = 'First line';
  for (const [more, line] of [[' and more', 'Alex edited the text'], [', then the rest', '2 changes']]) {
    const saved = page.waitForResponse(isSave(doc.id));
    await page.keyboard.type(more);
    text += more;
    await page.clock.runFor(1000);
    await saved;
    await history(line);
  }
  expect(seen).toEqual([`PATCH /docs/${doc.id}`, `PATCH /docs/${doc.id}`]);
  expect(await storedText(doc.id)()).toBe(text);
  await expect(panel.locator('.dd-rev.stale')).toHaveCount(1);

  const title = page.getByLabel('Page title');
  const renamed = `Renamed ${Date.now()}`;
  const saved = page.waitForResponse(isSave(doc.id));
  await title.fill(renamed);
  await page.clock.runFor(1000);
  await saved;
  await history('Alex renamed this');
  expect(seen).toHaveLength(3);
  await expect(page.locator(`a[href="#/docs/${doc.id}"]`).first()).toContainText(renamed);
});

test('typing through slow saves loses and reorders nothing', async ({ page }) => {
  const doc = await newPage();
  await page.route(`**/api/v1/docs/${doc.id}`, async (route) => {
    if (route.request().method() === 'PATCH') {
      const answer = await route.fetch(); // saved, and its live event out, long before the answer
      await new Promise((r) => setTimeout(r, 900));
      await route.fulfill({ response: answer });
    } else await route.continue();
  });
  await open(page, doc.id);
  await toEnd(page);
  let text = 'First line';
  for (let n = 0; n < 10; n++) {
    const word = ` word${n}`;
    await page.keyboard.type(word, { delay: 25 });
    text += word;
    await page.waitForTimeout(n % 2 ? 950 : 200); // some pauses save, some do not
  }
  await expect.poll(storedText(doc.id)).toBe(text);
  await expect(editor(page)).toHaveText(text);
  await expect(page.locator('.doc-conflict')).toHaveCount(0);
});

test('a pause after a space in the title keeps the space', async ({ page }) => {
  const doc = await newPage();
  await open(page, doc.id);
  const title = page.getByLabel('Page title');
  const saved = page.waitForResponse(isSave(doc.id));
  await title.fill('Garden ');
  await saved;
  await page.waitForTimeout(1000);
  await page.keyboard.type('plan');
  await expect(title).toHaveValue('Garden plan');
  await expect.poll(async () => (await stored(doc.id)).title).toBe('Garden plan');
});

test('two people on one page: the other text arrives, and a crossing asks', async ({ page }) => {
  const doc = await newPage();
  await open(page, doc.id);
  await toEnd(page);
  let saved = page.waitForResponse(isSave(doc.id));
  await type(page, ' mine');
  await saved;
  // Right behind the save, someone else adds a line: it shows here without a reload.
  await api('PATCH', `/docs/${doc.id}`, { append_md: 'Their line', base_revision: 2 }, seed().agent);
  await expect(editor(page)).toContainText('Their line');
  expect((await storedText(doc.id)()).trim()).toBe('First line mine\n\nTheir line');

  // They save while this page holds unsaved words: neither text is lost, and the person picks.
  await page.keyboard.press('Control+End');
  await stopClock(page); // their save comes before this page's own
  await page.keyboard.type(' unsaved');
  await api('PATCH', `/docs/${doc.id}`, { append_md: 'Another line', base_revision: 3 }, seed().agent);
  await page.clock.resume();
  const conflict = page.locator('.doc-conflict');
  await expect(conflict).toContainText('Agent changed this page');
  await expect(editor(page)).toContainText('unsaved');
  await page.keyboard.type(' words');
  await stopClock(page);
  await page.clock.runFor(1200);
  await page.clock.resume();
  expect((await storedText(doc.id)()).trim()).toBe('First line mine\n\nTheir line\n\nAnother line');
  const mine = await editor(page).innerText();
  saved = page.waitForResponse(isSave(doc.id));
  await conflict.getByRole('button', { name: 'Keep mine' }).click();
  await saved;
  const kept = await storedText(doc.id)();
  expect(kept).toContain('unsaved');
  expect(kept).toContain('words');
  expect(kept.trim().replace(/\s+/g, ' ')).toBe(mine.trim().replace(/\s+/g, ' '));
  await expect(conflict).toHaveCount(0);
});

test('two tabs of one person: a save in one shows in the other', async ({ page, context }) => {
  const doc = await newPage();
  const other = await context.newPage();
  await other.clock.install();
  await signIn(other);
  await open(page, doc.id);
  await open(other, doc.id);
  let text = 'First line';
  for (const [tab, watching, more] of [[page, other, ' one'], [other, page, ' two'], [page, other, ' three']] as const) {
    await tab.bringToFront();
    await toEnd(tab);
    await type(tab, more);
    text += more;
    await expect(editor(watching)).toHaveText(text);
  }
  expect(await storedText(doc.id)()).toBe(text);
  await expect(page.locator('.doc-conflict')).toHaveCount(0);
  await expect(other.locator('.doc-conflict')).toHaveCount(0);
});

test('a save that fails keeps the text and sends it on retry', async ({ page }) => {
  const doc = await newPage();
  await open(page, doc.id);
  await toEnd(page);
  await page.route(`**/api/v1/docs/${doc.id}`, (route) =>
    route.request().method() === 'PATCH' ? route.fulfill({ status: 503, json: { detail: 'Busy' } }) : route.continue());
  await type(page, ' kept');
  const failed = page.locator('.doc-conflict');
  await expect(failed).toContainText('Your draft is still here');
  await page.unroute(`**/api/v1/docs/${doc.id}`);
  expect(await storedText(doc.id)()).toBe('First line');
  await failed.getByRole('button', { name: 'Retry save' }).click();
  await expect.poll(storedText(doc.id)).toBe('First line kept');
  await toEnd(page);
  await page.keyboard.type(' again');
  await expect.poll(storedText(doc.id)).toBe('First line kept again');
});

test('a connection lost before the answer leaves both texts, and the person picks', async ({ page }) => {
  const doc = await newPage();
  await open(page, doc.id);
  await toEnd(page);
  let first = true;
  await page.route(`**/api/v1/docs/${doc.id}`, async (route) => {
    if (route.request().method() !== 'PATCH' || !first) return route.continue();
    first = false;
    await route.fetch(); // Slate saved it
    await new Promise((r) => setTimeout(r, 500));
    await route.abort('connectionreset'); // and nobody here heard
  });
  await type(page, ' sent');
  await expect.poll(storedText(doc.id)).toBe('First line sent');
  await page.keyboard.type(' and typed on');
  await expect(editor(page)).toHaveText('First line sent and typed on');
  await page.locator('.doc-conflict').getByRole('button', { name: 'Keep mine' }).click();
  await expect.poll(storedText(doc.id)).toBe('First line sent and typed on');
  await expect(editor(page)).toHaveText('First line sent and typed on');
});

test('Keep mine and Take theirs still work when the newer page could not be read', async ({ page }) => {
  for (const [choice, text] of [['Keep mine', 'First line mine'], ['Take theirs', 'First line\n\nTheir line']] as const) {
    const doc = await newPage();
    await open(page, doc.id);
    await toEnd(page);
    // Nothing brings the newer page here: not its event, and not the read after the refused save.
    let lost = 0;
    await page.route(`**/api/v1/docs/${doc.id}`, (route) => {
      if (route.request().method() !== 'GET') return route.continue();
      lost++;
      return route.abort('connectionreset');
    });
    await api('PATCH', `/docs/${doc.id}`, { append_md: 'Their line', base_revision: 1 }, seed().agent);
    await type(page, ' mine');
    const conflict = page.locator('.doc-conflict');
    await expect(conflict).toContainText('changed this page');
    await expect.poll(() => lost).toBeGreaterThan(0);
    // Pressed while the link is still down: it says so, and the words stay.
    await conflict.getByRole('button', { name: choice }).click();
    await expect(page.locator('.toast')).toContainText('Could not reach Slate');
    await expect(conflict).toBeVisible();
    await expect(editor(page)).toHaveText('First line mine');

    await page.unroute(`**/api/v1/docs/${doc.id}`);
    await conflict.getByRole('button', { name: choice }).click();
    await expect(conflict).toHaveCount(0);
    await expect.poll(async () => (await storedText(doc.id)()).trim()).toBe(text);
    await toEnd(page);
    await page.keyboard.type(' again');
    await expect.poll(async () => (await storedText(doc.id)()).trim()).toBe(`${text} again`);
  }
});

test('leaving a page while it saves loses nothing', async ({ page, context }) => {
  const doc = await newPage();
  const next = await newPage('Next page');
  await open(page, doc.id);
  await toEnd(page);
  let seen!: () => void;
  const sent = new Promise<void>((r) => (seen = r));
  let hold = true;
  await page.route(`**/api/v1/docs/${doc.id}`, async (route) => {
    if (route.request().method() === 'PATCH' && hold) {
      hold = false;
      seen();
      await new Promise((r) => setTimeout(r, 700));
    }
    await route.continue();
  });
  await page.keyboard.type(' sent');
  await sent;
  await page.keyboard.type(' and more');
  // Another page in the app: the words typed during the save go out before it opens.
  await page.evaluate((id) => (location.hash = `#/docs/${id}`), next.id);
  await expect(editor(page)).toHaveText('Next page');
  expect(await storedText(doc.id)()).toBe('First line sent and more');

  // The tab itself, closed with a save on its way: whether Slate got it or not, it all comes back.
  let text = 'First line sent and more';
  let tab = page;
  for (const arrives of [true, false]) {
    await open(tab, doc.id);
    await toEnd(tab);
    const more = arrives ? ' arrived' : ' unsent';
    let closing!: () => void;
    const under = new Promise<void>((r) => (closing = r));
    await tab.route(`**/api/v1/docs/${doc.id}`, async (route) => {
      if (route.request().method() !== 'PATCH') return route.continue();
      if (arrives) await route.fetch(); // saved, but the tab never hears
      else await route.abort('connectionreset');
      closing();
    });
    await type(tab, more);
    text += more;
    await under;
    await tab.close();
    tab = await context.newPage();
    await tab.clock.install();
    await signIn(tab);
    await open(tab, doc.id);
    await expect(editor(tab)).toHaveText(text);
    if (!arrives) await tab.locator('.doc-conflict').getByRole('button', { name: 'Keep mine' }).click();
    await expect.poll(storedText(doc.id)).toBe(text);
    await expect(tab.locator('.doc-conflict')).toHaveCount(0);
  }
});

test('a page open in a drawer saves without reading the drawer, which catches up on the way back', async ({ page }) => {
  const drawer = await api<{ id: string }>('POST', '/lists', { section_id: seed().sectionId, name: `Autosave ${Date.now()}`, kind: 'drawer' });
  const doc = await newPage('Drawer page', { list_id: drawer.id });
  const { seen, quiet } = calls(page);
  await page.goto(`/#/list/${drawer.id}?doc=${doc.id}`);
  await expect(editor(page)).toBeVisible();
  await streamLive(page);
  await stopClock(page);
  await quiet();
  seen.length = 0;
  const renamed = `Renamed in drawer ${Date.now()}`;
  const saved = page.waitForResponse(isSave(doc.id));
  await page.getByLabel('Page title').fill(renamed);
  await page.clock.runFor(1000);
  await saved;
  // A change made after the save has come through the stream, so the save's own event has too.
  await api('POST', `/docs/${doc.id}/comments`, { body_md: 'After the rename' }, seed().agent);
  await expect(async () => {
    await quiet();
    expect(seen).toContain(`GET /docs/${doc.id}/activity`);
  }).toPass();
  expect(seen).not.toContain(`GET /lists/${drawer.id}/drawer`);
  await page.clock.resume();
  await page.getByRole('button', { name: 'All files' }).click();
  await expect(page.getByTestId('drawer-table')).toContainText(renamed);
});
