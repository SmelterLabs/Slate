// Phone and installed-app (PWA) checks: manifest, icons, service worker shell cache, and a
// layout that fits a 390 px touch screen without sideways scrolling or iOS focus zoom.
import { expect, test } from '@playwright/test';
import { api, BASE_URL, seed, signedIn } from './support';

test.use({ viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true });

test('installable: manifest, icons and theme are served', async ({ page, request }) => {
  await page.goto('/');
  const href = await page.locator('link[rel="manifest"]').getAttribute('href');
  const res = await request.get(href!);
  expect(res.ok()).toBe(true);
  expect(res.headers()['content-type']).toContain('manifest+json');
  const manifest = await res.json();
  expect(manifest).toMatchObject({ name: 'Slate', display: 'standalone', start_url: '/' });
  const sizes = manifest.icons.map((i: { sizes: string }) => i.sizes);
  expect(sizes).toEqual(expect.arrayContaining(['192x192', '512x512']));
  expect(manifest.icons.some((i: { purpose: string }) => i.purpose === 'maskable')).toBe(true);
  // The share sheet target: a GET to the app's root with the shared title, text and url.
  expect(manifest.share_target).toMatchObject({
    action: '/',
    method: 'GET',
    params: { title: 'title', text: 'text', url: 'url' },
  });
  for (const icon of manifest.icons) expect((await request.get(icon.src)).ok()).toBe(true);
  const apple = await page.locator('link[rel="apple-touch-icon"]').getAttribute('href');
  expect((await request.get(apple!)).ok()).toBe(true);
  await expect(page.locator('meta[name="viewport"]')).toHaveAttribute('content', /viewport-fit=cover/);
});

test('a page shared from the phone opens quick add prefilled, with the link in the description', async ({ page }) => {
  // How the share sheet launches the installed app (manifest share_target, GET).
  await signedIn(page, '/?title=How%20to%20file%20expenses&text=Worth%20a%20read&url=https%3A%2F%2Fexample.com%2Fexpenses');
  await expect(page).toHaveURL(/#\/everything$/); // the params leave the address at once
  const input = page.getByLabel('Quick add');
  await expect(input).toHaveValue('How to file expenses');
  await expect(page.locator('.qa-preview')).toContainText('example.com/expenses');
  await input.press('Enter');
  await expect(input).toHaveValue('');
  const headers = { Authorization: `Bearer ${seed().alex}` };
  await expect
    .poll(async () => {
      const items = (await (await fetch(`${BASE_URL}/api/v1/items?q=file%20expenses`, { headers })).json()) as { id: string }[];
      if (!items.length) return null;
      const item = (await (await fetch(`${BASE_URL}/api/v1/items/${items[0].id}`, { headers })).json()) as { body_md: string | null };
      return item.body_md;
    })
    .toContain('https://example.com/expenses');
  // A bare link becomes a Read item, through the in-app route too.
  await page.goto('/#/share?url=https%3A%2F%2Fexample.com%2Fnotes%2F7');
  await expect(page).not.toHaveURL(/share/);
  await expect(input).toHaveValue('Read example.com/notes/7');
  await page.getByRole('button', { name: 'drop the note' }).click();
  await expect(page.locator('.qa-preview')).not.toContainText('example.com');
});

test('the service worker caches the shell, so the app opens offline', async ({ page, context }) => {
  await page.goto('/');
  await page.evaluate(() => navigator.serviceWorker.ready);
  await page.reload(); // now controlled by the worker
  await expect.poll(() => page.evaluate(() => !!navigator.serviceWorker.controller)).toBe(true);

  await context.setOffline(true);
  await page.reload();
  await expect(page.getByRole('heading', { name: 'Slate' })).toBeVisible();
  await context.setOffline(false);
});

test('the service worker never answers API calls', async ({ page }) => {
  await signedIn(page, `/#/list/${seed().listId}`);
  await page.evaluate(() => navigator.serviceWorker.ready);
  const api: boolean[] = [];
  page.on('response', (r) => {
    if (new URL(r.url()).pathname.startsWith('/api/')) api.push(r.fromServiceWorker());
  });
  await page.reload();
  await expect(page.locator('.column')).toHaveCount(3);
  expect(api.length).toBeGreaterThan(0);
  const fromWorker = api.some(Boolean);
  expect(fromWorker).toBe(false);
});

test('fits a phone: no sideways page scroll, 16 px inputs, menus stay on screen', async ({ page }) => {
  await signedIn(page, `/#/list/${seed().listId}`);
  await expect(page.locator('.column')).toHaveCount(3);
  const width = await page.evaluate(() => document.documentElement.scrollWidth);
  expect(width).toBeLessThanOrEqual(390);

  const size = await page.locator('#quick-add').evaluate((el) => getComputedStyle(el).fontSize);
  expect(parseFloat(size)).toBeGreaterThanOrEqual(16);

  await page.getByRole('button', { name: 'Customize' }).click();
  const panel = await page.locator('.dd-panel').boundingBox();
  expect(panel!.x).toBeGreaterThanOrEqual(0);
  expect(panel!.x + panel!.width).toBeLessThanOrEqual(390);
  expect(panel!.y + panel!.height).toBeLessThanOrEqual(844);

  // Customize is a tall sheet on a phone; Escape closes it (a tap outside does too).
  await page.keyboard.press('Escape');
  await page.locator('.card').first().click();
  await expect(page.locator('.tw')).toBeVisible();
  const overflow = await page.locator('.tw-body').evaluate((el) => el.scrollWidth > el.clientWidth);
  expect(overflow).toBe(false);
});

test('table layout caps the pinned title column and keeps scrolling columns visible on a 390 px phone', async ({ page }) => {
  const item = await api<{ id: string }>('POST', '/items', {
    list_id: seed().listId,
    title: 'Benchmark SQLite WAL checkpoint latency across mobile devices',
    assignees: ['alex'],
  });
  await signedIn(page, `/#/list/${seed().listId}`);
  await page.getByRole('button', { name: 'Layout' }).click();
  await page.getByRole('menuitemradio', { name: 'Table' }).click();
  const row = page.locator(`tr.t-row[data-item="${item.id}"]`);
  await expect(row).toBeVisible();

  const titleBox = (await row.locator('td.t-title').boundingBox())!;
  expect(titleBox.width).toBeGreaterThanOrEqual(150);
  expect(titleBox.width).toBeLessThanOrEqual(Math.ceil(390 * 0.52) + 2);

  const statusBox = (await row.locator('td.t-status').boundingBox())!;
  expect(statusBox.x).toBeLessThan(390);
  expect(statusBox.x + statusBox.width).toBeLessThanOrEqual(390);

  const pageWidth = await page.evaluate(() => document.documentElement.scrollWidth);
  expect(pageWidth).toBeLessThanOrEqual(390);
});

test('composer send button stays inside the composer at 375 px mobile width', async ({ page }) => {
  await page.setViewportSize({ width: 375, height: 844 });
  const item = await api<{ id: string }>('POST', '/items', {
    list_id: seed().listId,
    title: 'Mobile composer bounds',
  });
  await signedIn(page, `/#/list/${seed().listId}?task=${item.id}`);
  const win = page.locator('.tw');
  await expect(win.locator('.composer')).toBeVisible();

  const ask = win.locator('.composer select.ask');
  const options = await ask.locator('option').evaluateAll((els) =>
    els.map((el) => (el as HTMLOptionElement).value).filter(Boolean),
  );
  if (options.length) {
    await ask.selectOption(options[0]);
  }

  const composerBox = (await win.locator('.composer').boundingBox())!;
  const sendBox = (await win.locator('.composer .send').boundingBox())!;
  expect(sendBox.x).toBeGreaterThanOrEqual(composerBox.x - 1);
  expect(sendBox.x + sendBox.width).toBeLessThanOrEqual(composerBox.x + composerBox.width + 1);
});

test('mobile topbar Update icon opens a visible Update Slate dialog at 390x844 and closes on Escape', async ({ page }) => {
  let mockStatus = {
    enabled: true,
    channel: 'stable',
    current_version: '0.2.0',
    current_rev: 'abc1234',
    current_commit: 'abc1234',
    commits_ahead: 0,
    commits_behind: 0,
    display_version: 'v0.2.0',
    active_runs: 0,
    available: true,
    latest_version: 'v0.2.1',
    latest_title: 'v0.2.1',
    notes_md: null as string | null,
    release_url: 'https://example.com/releases/v0.2.1',
    published_at: '2026-12-01T00:00:00Z',
    checked_at: '2026-12-01T00:00:00Z',
    error: null,
    updater_configured: true,
    updater_status: null,
    target_ref: 'v0.2.1',
    manual_command:
      'docker compose -f /opt/slate/docker-compose.yml pull && docker compose -f /opt/slate/docker-compose.yml up -d --force-recreate --remove-orphans slate',
  };

  await page.route('**/api/v1/settings/updates', async (route) => {
    await route.fulfill({ json: mockStatus });
  });
  await page.route('**/api/v1/settings/updates/check', async (route) => {
    await route.fulfill({ json: mockStatus });
  });

  await signedIn(page, '/#/everything');
  await expect(page.locator('.page-search-row')).toBeHidden();

  const trigger = page.locator('.topbar .upd-trigger-icon');
  await expect(trigger).toBeVisible();
  await trigger.click();

  const dialog = page.getByRole('dialog', { name: 'Update Slate' });
  await expect(dialog).toBeVisible();
  await expect(dialog).toContainText('Slate v0.2.0');
  await expect(dialog).toContainText('v0.2.1');

  const box = (await dialog.boundingBox())!;
  expect(box.x).toBeGreaterThanOrEqual(0);
  expect(box.x + box.width).toBeLessThanOrEqual(390);
  expect(box.y).toBeGreaterThanOrEqual(0);
  expect(box.y + box.height).toBeLessThanOrEqual(844);

  const updateNowBox = (await dialog.getByRole('button', { name: 'Update now' }).boundingBox())!;
  const cancelBox = (await dialog.getByRole('button', { name: 'Cancel' }).boundingBox())!;
  expect(updateNowBox.x + updateNowBox.width).toBeLessThanOrEqual(390);
  expect(updateNowBox.y + updateNowBox.height).toBeLessThanOrEqual(844);
  expect(cancelBox.x + cancelBox.width).toBeLessThanOrEqual(390);
  expect(cancelBox.y + cancelBox.height).toBeLessThanOrEqual(844);

  await page.keyboard.press('Escape');
  await expect(dialog).toBeHidden();

  // Long release notes and manual command must scroll without clipping Copy or Close on 390x844.
  mockStatus = {
    ...mockStatus,
    updater_configured: false,
    notes_md: Array.from({ length: 24 }, (_, i) => `- Release note line ${i + 1}: improved mobile layout and update reliability`).join('\n'),
  };
  await trigger.click();
  await expect(dialog).toBeVisible();

  const manualBox = (await dialog.boundingBox())!;
  expect(manualBox.x).toBeGreaterThanOrEqual(0);
  expect(manualBox.x + manualBox.width).toBeLessThanOrEqual(390);
  expect(manualBox.y + manualBox.height).toBeLessThanOrEqual(844);

  const copyBox = (await dialog.getByRole('button', { name: 'Copy' }).boundingBox())!;
  const closeBox = (await dialog.getByRole('button', { name: 'Close', exact: true }).last().boundingBox())!;
  expect(copyBox.x + copyBox.width).toBeLessThanOrEqual(390);
  expect(closeBox.x + closeBox.width).toBeLessThanOrEqual(390);
  expect(closeBox.y + closeBox.height).toBeLessThanOrEqual(844);

  await dialog.getByRole('button', { name: 'Close', exact: true }).last().click();
  await expect(dialog).toBeHidden();
});

test('740x844 hides the floating Needs pill and switches adapted views to mobile layout', async ({ page }) => {
  await page.setViewportSize({ width: 740, height: 844 });
  const item = await api<{ id: string }>('POST', '/items', {
    list_id: seed().listId,
    title: 'Waiting on Alex at 740px',
    assignees: ['agent'],
  });
  await api(
    'POST',
    `/items/${item.id}/report`,
    { state: 'blocked', waiting_on: 'alex', question: 'Confirm mobile layout?' },
    seed().agent,
  );

  await signedIn(page, '/#/everything');
  await expect(page.locator('.topbar .nb-top')).toBeVisible();
  await expect(page.locator('.nb-float')).toBeHidden();

  // Health switches to its mobile table layout at 740px (previously stuck at 720px).
  await page.goto('/#/health');
  await expect(page.locator('.health-page')).toBeVisible();
  await expect(page.locator('.health-tr.head')).toBeHidden();
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(740);

  // Members stacks rows and wraps search at 740px (previously stuck at 700px).
  await page.goto('/#/members');
  await expect(page.locator('.members-page')).toBeVisible();
  const searchBasis = await page.locator('.members-search').evaluate((el) => getComputedStyle(el).flexBasis);
  expect(searchBasis).toBe('100%');
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(740);

  // Tablet 768x1024: Settings uses compact category picker and Command Palette stays within bounds.
  await page.setViewportSize({ width: 768, height: 1024 });
  await page.goto('/#/settings');
  await expect(page.locator('.set-pick')).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(768);

  await page.keyboard.press('ControlOrMeta+k');
  const palette = page.locator('.palette');
  await expect(palette).toBeVisible();
  const paletteBox = (await palette.boundingBox())!;
  expect(paletteBox.x).toBeGreaterThanOrEqual(0);
  expect(paletteBox.x + paletteBox.width).toBeLessThanOrEqual(768);
  expect(paletteBox.y + paletteBox.height).toBeLessThanOrEqual(1024);
});
