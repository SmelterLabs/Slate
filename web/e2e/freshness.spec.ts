import { expect, test } from '@playwright/test';
import { signIn, streamLive } from './support';

// A board left open across a deploy reloads into the new build by itself, but never while
// someone is typing. The server names its bundle in /healthz `board`.

test.use({ serviceWorkers: 'block' });

async function open(page: import('@playwright/test').Page) {
  await signIn(page);
  // Count the board's reloads: the navigate event fires as location.reload() starts one, and
  // sessionStorage outlives it.
  await page.addInitScript(() => {
    const nav = (window as unknown as { navigation?: EventTarget }).navigation;
    nav?.addEventListener('navigate', (e) => {
      if ((e as Event & { navigationType?: string }).navigationType !== 'reload') return;
      sessionStorage.setItem('reloads', String(Number(sessionStorage.getItem('reloads') ?? 0) + 1));
    });
  });
  // Going live and loading the workspace can both trigger a check. Keep the first
  // in flight until both have happened, then wait for its visible acknowledgement.
  // Otherwise a visibility change can be coalesced with a second startup request.
  let release!: () => void;
  const ready = new Promise<void>((resolve) => { release = resolve; });
  await serveHealth(page, '9.8.0', undefined, ready);
  await page.goto('/#/everything');
  await streamLive(page);
  await expect(page.getByRole('toolbar', { name: 'View options' })).toBeVisible();
  await expect(page.getByRole('link', { name: 'My Work' })).toBeVisible();
  release();
  await expect(page.locator('.nav-brand .brand-rev')).toHaveText('v9.8.0');
}

const reloads = (page: import('@playwright/test').Page) =>
  page.evaluate(() => Number(sessionStorage.getItem('reloads') ?? 0));

// Change the visible version, not the internal revision, to prove the board consumed this
// response. Only the served bundle determines whether the page should actually reload.
async function serveHealth(
  page: import('@playwright/test').Page,
  version: string,
  board?: string,
  ready?: Promise<void>,
) {
  await page.route('**/healthz', async (route) => {
    const res = await route.fetch();
    const body = await res.json();
    await ready;
    await route.fulfill({
      response: res,
      json: { ...body, version, commits_ahead: 0, board: board ?? body.board },
    });
  }, { times: 1 });
}

/** The next check sees the server name a different bundle, as after a deploy. */
async function deployNewBuild(page: import('@playwright/test').Page) {
  let served = false;
  await page.route('**/healthz', async (route) => {
    // Once: after the reload the page runs "the new build", so later checks see the real one.
    if (served) return route.continue();
    served = true;
    const res = await route.fetch();
    await route.fulfill({ response: res, json: { ...(await res.json()), board: '/assets/index-NEWBUILD.js' } });
  });
}

const show = (page: import('@playwright/test').Page) =>
  page.evaluate(() => document.dispatchEvent(new Event('visibilitychange')));

test('an open board reloads into a new deploy when the tab is shown again', async ({ page }) => {
  await open(page);
  await page.evaluate(() => ((window as unknown as { stale: boolean }).stale = true));
  await deployNewBuild(page);
  const reloaded = page.waitForEvent('load');
  await show(page);
  await reloaded;
  await expect(page.getByRole('link', { name: 'My Work' })).toBeVisible();
  expect(await page.evaluate(() => (window as unknown as { stale?: boolean }).stale)).toBeUndefined();
  expect(await reloads(page), 'the reload counter sees a reload').toBe(1);
});

test('no reload when the deployed build is the one running', async ({ page }) => {
  await open(page);
  await page.evaluate(() => ((window as unknown as { stale: boolean }).stale = true));
  await serveHealth(page, '9.8.1');
  await show(page);
  await expect(page.locator('.nav-brand .brand-rev')).toHaveText('v9.8.1');
  expect(await reloads(page)).toBe(0);
  expect(await page.evaluate(() => (window as unknown as { stale?: boolean }).stale)).toBe(true);
});

test('waits for typing to finish before reloading', async ({ page }) => {
  await open(page);
  await page.evaluate(() => ((window as unknown as { stale: boolean }).stale = true));
  await page.locator('#add-task-btn').click();
  const box = page.locator('#quick-add');
  await box.click();
  await expect(box).toBeFocused();
  await serveHealth(page, '9.8.2', '/assets/index-NEWBUILD.js');
  await show(page);
  await expect(page.locator('.nav-brand .brand-rev')).toHaveText('v9.8.2');
  expect(await reloads(page), 'no reload while typing').toBe(0);
  expect(await page.evaluate(() => (window as unknown as { stale?: boolean }).stale)).toBe(true);
  const reloaded = page.waitForEvent('load');
  await box.blur();
  await reloaded;
  expect(await reloads(page), 'one reload after leaving the field').toBe(1);
  expect(await page.evaluate(() => (window as unknown as { stale?: boolean }).stale)).toBeUndefined();
  await expect(page.getByRole('link', { name: 'My Work' })).toBeVisible();
});
