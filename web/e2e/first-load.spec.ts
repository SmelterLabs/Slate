// The first visit loads the open tasks, then the finished ones and every description. While the
// second answer is out, and when it fails, nothing on the page may read as final that is not.
import { expect, test, type Page } from '@playwright/test';
import { addDays } from '../src/lib/when';
import { today } from './seed';
import { api, countRequests, seed, signIn } from './support';

type Made = { id: string };

/** One list: two open tasks (one with a description only a search of descriptions finds), one done. */
async function workspace(name: string) {
  const { sectionId } = seed();
  const list = await api<Made>('POST', '/lists', { section_id: sectionId, name });
  const make = (title: string, body_md = '') => api<Made>('POST', '/items', { list_id: list.id, title, body_md });
  const ladder = await make('Fix gutter', 'Bring the long ladder');
  await make('Paint fence');
  const done = await make('Sweep yard', 'With the wide broom');
  await api('PATCH', `/items/${done.id}`, { status: 'Done' });
  await api('POST', '/views', { scope_kind: 'list', scope_id: list.id, name: 'By priority', config: { group_by: 'priority' } });
  return { list, ladder, done };
}

/** Answer the whole `GET /items` (no query) as `how` says; the open tasks still load. */
async function onRest(page: Page, how: Parameters<Page['route']>[1]) {
  await page.route((url) => url.pathname === '/api/v1/items' && !url.search, (route, req) =>
    req.method() === 'GET' ? how(route, req) : route.continue(),
  );
}
/** Hold the rest back; the returned function lets it through. */
async function hold(page: Page) {
  let release!: () => void;
  const held = new Promise<void>((r) => (release = r));
  await onRest(page, async (route) => {
    await held;
    await route.continue();
  });
  return release;
}

const late = (page: Page) => page.locator('main [data-partial]');
const column = (page: Page, key: string) => page.locator(`main .column[data-group="${key}"]`);

test('open tasks show first, and what is still to come is not counted, searched or called empty', async ({ page }) => {
  const { list, done } = await workspace('Open tasks first');
  const release = await hold(page);
  await signIn(page);
  await page.goto(`/#/list/${list.id}`);
  const cards = page.locator('main .card');
  await expect(cards).toHaveCount(2);
  await expect(column(page, 'none').locator('.column-head .count')).toHaveText('2');
  await expect(column(page, 'done').locator('.count')).toHaveText('…');
  await expect(page.locator('main .list-count')).toHaveText('…');
  await expect(late(page)).toHaveCount(0);

  // A word only a description holds: not found yet is not "No tasks match".
  await page.locator('#filter-btn').click();
  const search = page.locator('#view-search');
  await search.fill('long ladder');
  await expect(late(page)).toContainText('Still loading finished tasks and descriptions');
  await expect(cards).toHaveCount(0);
  await expect(page.getByText('No tasks match')).toHaveCount(0);
  await expect(page.getByText('Nothing matches this view.')).toHaveCount(0);

  release();
  await expect(cards).toHaveCount(1);
  await expect(cards).toContainText('Fix gutter');
  await expect(late(page)).toHaveCount(0);
  await search.fill('no such words');
  await expect(page.getByText('No tasks match')).toBeVisible();
  await search.fill('');
  await expect(page.locator('main .list-count')).toHaveText('3');
  await expect(column(page, 'done').locator(`.card[data-item="${done.id}"]`)).toBeVisible();
  await expect(column(page, 'done').locator('.column-head .count')).toHaveText('1');
  await api('PATCH', `/lists/${list.id}`, { archived: true });
});

/** From the first card on, note every card on screen whose laid-out place or height changes. */
async function watchCards(page: Page) {
  await page.addInitScript(() => {
    const seen = new Map<string, string>();
    const moves: string[] = [];
    // Laid-out, not drawn: a card still easing in is drawn scaled.
    const place = (card: HTMLElement) => {
      let [x, y] = [0, 0];
      for (let el = card as HTMLElement | null; el; el = el.offsetParent as HTMLElement | null) [x, y] = [x + el.offsetLeft, y + el.offsetTop];
      return `${x},${y} ${card.offsetWidth}x${card.offsetHeight}`;
    };
    const look = () => {
      for (const card of document.querySelectorAll<HTMLElement>('main .card[data-item]')) {
        const [id, at] = [card.dataset.item!, place(card)];
        if (seen.has(id) && seen.get(id) !== at) moves.push(`${card.innerText.replace(/\s+/g, ' ')}: ${seen.get(id)} -> ${at}`);
        seen.set(id, at);
      }
      requestAnimationFrame(look);
    };
    requestAnimationFrame(look);
    Object.assign(window, { cardsSeen: seen, cardMoves: moves });
  });
  return () => page.evaluate(() => (window as unknown as { cardMoves: string[] }).cardMoves);
}

/** A list with every kind of card that something loaded later could change. */
async function mixedCards() {
  const { sectionId } = seed();
  const list = await api<Made>('POST', '/lists', {
    section_id: sectionId,
    name: `Steady cards ${Date.now()}`,
    statuses: [{ name: 'To do', kind: 'open' }, { name: 'Doing', kind: 'active' }, { name: 'Done', kind: 'done' }],
  });
  const make = (title: string, more: object = {}) => api<Made>('POST', '/items', { list_id: list.id, title, ...more });
  const yesterday = addDays(today(), -1);
  const bare = await make('Bare card');
  const noted = await make('Noted card', { body_md: 'Bring the long ladder' });
  const blank = await make('Blank card', { body_md: ' \n ' });
  await make('Agent card', { assignees: ['agent'], due_at: yesterday });
  for (const [title, rrule] of [['Repeating card', 'FREQ=DAILY;INTERVAL=14'], ['Ended card', 'FREQ=WEEKLY']]) {
    const item = await make(title, { due_at: today(), priority: 'high', tags: ['steady', 'cards'] });
    const rule = await api<Made>('POST', '/recurrences', { list_id: list.id, title_template: title, rrule, trigger: 'on_done', adopt_item_id: item.id });
    if (title === 'Ended card') await api('PATCH', `/recurrences/${rule.id}`, { ended: true });
  }
  const parent = await make('Finished parent', { body_md: 'With the wide broom' });
  await make('Child of a finished card', { parent_id: parent.id });
  await api('PATCH', `/items/${parent.id}`, { status: 'Done' });
  const talked = await make('Talked about card', { assignees: ['agent', 'alex'] });
  await api('POST', `/items/${talked.id}/comments`, { body_md: '@alex have a look' }, seed().agent);
  await make('Last card');
  await make('Card under way', { status: 'Doing' });
  await api('POST', '/views', { scope_kind: 'list', scope_id: list.id, name: 'Board', config: { group_by: 'status', show_subtasks: true } });
  return { list, bare, noted, blank };
}

for (const [name, viewport] of [['wide', { width: 1600, height: 1400 }], ['phone', { width: 390, height: 844 }]] as const) {
  test(`no card moves while the rest of the board arrives on a slow link (${name})`, async ({ page }) => {
    const { list, bare, noted, blank } = await mixedCards();
    await page.setViewportSize(viewport);
    const cdp = await page.context().newCDPSession(page);
    await cdp.send('Network.emulateNetworkConditions', { offline: false, latency: 150, downloadThroughput: 200_000, uploadThroughput: 90_000 });
    const release = await hold(page);
    const moves = await watchCards(page);
    // What the board reads beside its first answer, and a card shows: rules, dots, agents, colours.
    const beside = ['recurrences', 'me/comment-dots', 'agents', 'tags'].map((path) =>
      page.waitForResponse((r) => new URL(r.url()).pathname === `/api/v1/${path}`).then((r) => r.finished()),
    );
    await signIn(page);
    await page.goto(`/#/list/${list.id}`);
    const mark = (id: string) => page.locator(`main .card[data-item="${id}"]`).getByTitle('Has a description');
    // Right from the first answer, not when the text arrives.
    await expect(mark(noted.id)).toBeVisible();
    for (const id of [bare.id, blank.id]) await expect(mark(id)).toHaveCount(0);
    await Promise.all(beside);
    await expect(page.locator('main [data-repeat]')).toHaveText('Every 14 days · when done');
    await expect(page.locator('main [data-dot]')).toBeVisible();
    await expect(page.locator('main [data-run-state]')).toBeVisible();
    const early = await moves();
    await expect(page.locator('main .list-count')).toHaveText('…');
    release();
    await expect(page.locator('main .list-count')).not.toHaveText('…');
    await page.evaluate(() => new Promise((done) => requestAnimationFrame(() => requestAnimationFrame(done))));
    expect({ early, all: await moves() }).toEqual({ early: [], all: [] });
    await api('PATCH', `/lists/${list.id}`, { archived: true });
  });
}

test('no card moves when the agents list comes after the first card', async ({ page }) => {
  const { list } = await mixedCards();
  await page.setViewportSize({ width: 1600, height: 1400 });
  let answer!: () => void;
  const held = new Promise<void>((r) => (answer = r));
  await page.route((url) => url.pathname === '/api/v1/agents', async (route) => {
    await held;
    await route.continue();
  });
  // Who a runner wakes is in the accounts, which the first card does not wait for either.
  await page.route((url) => url.pathname === '/api/v1/items', async (route) => {
    await named;
    await route.continue();
  });
  const named = page.waitForResponse((r) => new URL(r.url()).pathname === '/api/v1/accounts').then((r) => r.finished());
  const moves = await watchCards(page);
  await signIn(page);
  await page.goto(`/#/list/${list.id}`);
  await expect(page.locator('main .list-count')).not.toHaveText('…');
  await expect(page.locator('main [data-run-state]')).toHaveCount(0);
  await expect(page.getByText('Check agent status')).toBeHidden();
  answer();
  await expect(page.locator('main [data-run-state="no-runner"]')).toBeVisible();
  expect(await moves()).toEqual([]);
  await api('PATCH', `/lists/${list.id}`, { archived: true });
});

test('a task opened and edited before its description arrived keeps it, and undo puts it back', async ({ page }) => {
  const { list, ladder } = await workspace('Edit before the rest');
  const release = await hold(page);
  await signIn(page);
  await page.goto(`/#/list/${list.id}?task=${ladder.id}`);
  await expect(page.getByText('Bring the long ladder')).toBeVisible();
  const body = async () => (await api<{ body_md: string }>('GET', `/items/${ladder.id}`)).body_md;

  await page.getByText('Bring the long ladder').click();
  await page.keyboard.press('Control+End');
  await page.keyboard.type(' and gloves');
  await page.keyboard.press('Control+Enter');
  // The board has the answer, not only the server: before that there is nothing to undo yet.
  await expect(page.locator('section.desc').getByText('✓ Saved')).toBeVisible();
  expect(await body()).toBe('Bring the long ladder and gloves');
  await page.keyboard.press('Escape');
  await expect(page.locator('.modal, [role="dialog"]')).toHaveCount(0);
  await page.locator('main .list-head h2').click();
  await page.keyboard.press('Control+z');
  await expect.poll(body).toBe('Bring the long ladder');

  release();
  await expect(page.locator('main .list-count')).toHaveText('3');
  expect(await body()).toBe('Bring the long ladder');
  await api('PATCH', `/lists/${list.id}`, { archived: true });
});

test('a task closed while its description is being saved saves it once, and undo puts the old one back', async ({ page }) => {
  const { list, ladder } = await workspace('Close while saving');
  let answer!: () => void;
  const held = new Promise<void>((r) => (answer = r));
  const saves: unknown[] = [];
  await page.route(`**/api/v1/items/${ladder.id}`, async (route, req) => {
    if (req.method() !== 'PATCH') return route.continue();
    saves.push(req.postDataJSON());
    const response = await route.fetch();
    await held;
    await route.fulfill({ response });
  });
  await signIn(page);
  await page.goto(`/#/list/${list.id}?task=${ladder.id}`);
  const body = async () => (await api<{ body_md: string }>('GET', `/items/${ladder.id}`)).body_md;
  await page.getByText('Bring the long ladder').click();
  await page.keyboard.press('Control+End');
  await page.keyboard.type(' and gloves');
  await page.keyboard.press('Control+Enter');
  await expect.poll(body).toBe('Bring the long ladder and gloves');
  await page.keyboard.press('Escape');
  await expect(page.locator('.modal, [role="dialog"]')).toHaveCount(0);

  const answered = page.waitForResponse((r) => r.request().method() === 'PATCH' && r.url().endsWith(ladder.id));
  answer();
  await (await answered).finished();
  await page.locator('main .list-head h2').click();
  // The answer has reached the browser; the board takes it in a moment later.
  await expect(async () => {
    await page.keyboard.press('Control+z');
    expect(await body()).toBe('Bring the long ladder');
  }).toPass();
  expect(saves).toEqual([{ body_md: 'Bring the long ladder and gloves' }]);
  await api('PATCH', `/lists/${list.id}`, { archived: true });
});

test('when the rest fails the open tasks stay, the page says so, and it is asked for again', async ({ page }) => {
  const { list } = await workspace('The rest fails');
  let down = true;
  await onRest(page, (route) =>
    down ? route.fulfill({ status: 503, json: { detail: 'Tasks temporarily unavailable' } }) : route.continue(),
  );
  const asked = countRequests(page, 'GET', '/items');
  const moves = await watchCards(page);
  await signIn(page);
  await page.goto(`/#/list/${list.id}`);
  await expect(page.locator('main .card')).toHaveCount(2);
  await expect(page.getByRole('alert')).toContainText('Could not load finished tasks and descriptions');
  await expect(late(page)).toContainText('have not loaded yet. Trying again');
  await expect(late(page)).toBeInViewport();
  await expect(column(page, 'done').locator('.count')).toHaveText('…');
  down = false;
  await expect(page.locator('main .list-count')).toHaveText('3', { timeout: 15_000 });
  await expect(late(page)).toHaveCount(0);
  expect(asked()).toBeLessThanOrEqual(6); // it backs off, it does not hammer
  expect(await moves()).toEqual([]);
  await api('PATCH', `/lists/${list.id}`, { archived: true });
});

test('My Work and a list with only finished tasks wait for them too', async ({ page }) => {
  const { sectionId } = seed();
  const list = await api<Made>('POST', '/lists', { section_id: sectionId, name: 'All finished' });
  const only = await api<Made>('POST', '/items', { list_id: list.id, title: 'Already swept', assignees: ['alex'] });
  await api('PATCH', `/items/${only.id}`, { status: 'Done' });
  await api('POST', '/views', { scope_kind: 'list', scope_id: list.id, name: 'Rows', config: { layout: 'list' } });
  const release = await hold(page);
  await signIn(page);
  await page.goto(`/#/list/${list.id}`);
  await expect(late(page)).toContainText('Still loading');
  await expect(page.getByText('Nothing here yet')).toHaveCount(0);
  await page.goto('/#/home');
  const tile = page.locator('.work-tile', { hasText: 'Done this week' });
  await expect(tile).toContainText('…');
  // The tile leads somewhere before its tasks are in: their card, which says they are coming.
  const finished = page.locator('[data-card="done-recently"]');
  await page.setViewportSize({ width: 1280, height: 320 });
  await expect(finished).not.toBeInViewport();
  await tile.click();
  await expect(finished).toBeInViewport();
  await expect(finished).toContainText('Still loading finished tasks');
  release();
  await expect(tile).not.toContainText('…');
  await expect(finished).toContainText('Already swept');
  await expect(finished).not.toContainText('Still loading');
  await api('PATCH', `/lists/${list.id}`, { archived: true });
});
