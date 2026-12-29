// Autosave in a page: a typing pause costs one request, and the saved text is the typed text
// when someone else is editing too, when a save is slow, fails or loses its answer, and when the
// page is closed while one is on its way.
import { expect, test, type Page } from '@playwright/test';
import { api, countRequests, seed, signIn, streamLive } from './support';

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

/** The API calls this page makes from now on, without the stream. */
function calls(page: Page): string[] {
  const seen: string[] = [];
  page.on('request', (r) => {
    const { pathname } = new URL(r.url());
    if (pathname.startsWith('/api/v1/') && !pathname.endsWith('/events/stream')) seen.push(`${r.method()} ${pathname.slice(7)}`);
  });
  return seen;
}

test.beforeEach(async ({ page }) => signIn(page));

test('a typing pause sends one request, and the page around the text still follows', async ({ page }) => {
  const doc = await newPage();
  await api('POST', `/docs/${doc.id}/comments`, { body_md: 'Before the edit' });
  await open(page, doc.id);
  await page.getByRole('button', { name: 'Discussion', exact: true }).click();
  const panel = page.getByRole('complementary', { name: 'Discussion' });
  await expect(panel.getByText('Before the edit')).toBeVisible();
  await expect(panel.locator('.dd-rev.stale')).toHaveCount(0);
  await toEnd(page);
  await page.waitForTimeout(1000); // what opening the page asks for has been asked
  const seen = calls(page);
  let text = 'First line';
  for (const more of [' and more', ', then the rest']) {
    const saved = page.waitForResponse(isSave(doc.id));
    await page.keyboard.type(more);
    text += more;
    await saved;
    await page.waitForTimeout(1000); // longer than every timer a live event starts
  }
  expect(seen).toEqual([`PATCH /docs/${doc.id}`, `PATCH /docs/${doc.id}`]);
  expect(await storedText(doc.id)()).toBe(text);
  await expect(panel.getByText('Alex edited the text').first()).toBeVisible();
  await expect(panel.locator('.dd-rev.stale')).toHaveCount(1);

  const title = page.getByLabel('Page title');
  const renamed = `Renamed ${Date.now()}`;
  const saved = page.waitForResponse(isSave(doc.id));
  await title.fill(renamed);
  await saved;
  await page.waitForTimeout(1000);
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
  await expect.poll(storedText(doc.id), { timeout: 15_000 }).toBe(text);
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
  await page.keyboard.type(' mine');
  await saved;
  // Right behind the save, someone else adds a line: it shows here without a reload.
  await api('PATCH', `/docs/${doc.id}`, { append_md: 'Their line', base_revision: 2 }, seed().agent);
  await expect(editor(page)).toContainText('Their line');
  expect((await storedText(doc.id)()).trim()).toBe('First line mine\n\nTheir line');

  // They save while this page holds unsaved words: neither text is lost, and the person picks.
  await page.keyboard.press('Control+End');
  await page.keyboard.type(' unsaved');
  await api('PATCH', `/docs/${doc.id}`, { append_md: 'Another line', base_revision: 3 }, seed().agent);
  const conflict = page.locator('.doc-conflict');
  await expect(conflict).toContainText('Agent changed this page');
  await expect(editor(page)).toContainText('unsaved');
  await page.keyboard.type(' words');
  await page.waitForTimeout(1200);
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
  await signIn(other);
  await open(page, doc.id);
  await open(other, doc.id);
  let text = 'First line';
  for (const [tab, watching, more] of [[page, other, ' one'], [other, page, ' two'], [page, other, ' three']] as const) {
    await tab.bringToFront();
    await toEnd(tab);
    await tab.keyboard.type(more);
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
  await page.keyboard.type(' kept');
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
  await page.keyboard.type(' sent');
  await expect.poll(storedText(doc.id)).toBe('First line sent');
  await page.keyboard.type(' and typed on');
  await expect(editor(page)).toHaveText('First line sent and typed on');
  await page.locator('.doc-conflict').getByRole('button', { name: 'Keep mine' }).click();
  await expect.poll(storedText(doc.id)).toBe('First line sent and typed on');
  await expect(editor(page)).toHaveText('First line sent and typed on');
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
    await tab.keyboard.type(more);
    text += more;
    await under;
    await tab.close();
    tab = await context.newPage();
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
  await page.goto(`/#/list/${drawer.id}?doc=${doc.id}`);
  await expect(editor(page)).toBeVisible();
  await streamLive(page);
  await page.waitForTimeout(1000);
  const reads = countRequests(page, 'GET', `/lists/${drawer.id}/drawer`);
  const renamed = `Renamed in drawer ${Date.now()}`;
  const saved = page.waitForResponse(isSave(doc.id));
  await page.getByLabel('Page title').fill(renamed);
  await saved;
  await page.waitForTimeout(1000);
  expect(reads()).toBe(0);
  await page.getByRole('button', { name: 'All files' }).click();
  await expect(page.getByTestId('drawer-table')).toContainText(renamed);
});
