import { expect, test } from '@playwright/test';
import { addRevision, api, seed, signIn } from './support';

async function drawer() {
  const section = await api('POST', '/sections', { name: `Collab ${Date.now()}`, audience: 'work' });
  return api('POST', '/lists', { name: 'Files', section_id: section.id, kind: 'drawer' });
}

test.beforeEach(async ({ page }) => {
  await signIn(page);
});

test('a phone drawer opens the document first, with discussion still reachable', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  const list = await drawer();
  const doc = await api('POST', '/docs', { title: 'Phone plan', list_id: list.id, body_md: 'Read this plan first.' });
  await page.goto(`/#/list/${list.id}?doc=${doc.id}`);
  await expect(page.locator('.doc-rendered')).toContainText('Read this plan first.');
  await expect(page.getByRole('complementary', { name: 'Discussion', exact: true })).not.toBeVisible();
  await page.getByRole('button', { name: 'Discussion', exact: true }).click();
  await expect(page.getByLabel('Discussion comment')).toBeVisible();
  await page.getByRole('button', { name: 'Close discussion' }).click();
  await expect(page.locator('.doc-rendered')).toBeVisible();
  await page.screenshot({ path: test.info().outputPath('phone-content.png'), fullPage: true });
});

test('drawer name filter states its scope', async ({ page }) => {
  const list = await drawer();
  await page.goto(`/#/list/${list.id}`);
  await expect(page.getByRole('textbox', { name: 'Filter this folder by name' })).toBeVisible();
});

test('a conflicted draft pauses navigation, shows inline diff, survives reload, and keep mine remains guarded', async ({ page }) => {
  const doc = await api('POST', '/docs', { title: 'Conflict plan', body_md: 'Shared line\nOriginal line' });
  const other = await api('POST', '/docs', { title: 'Other plan', body_md: 'Other' });
  await page.goto(`/#/docs/${doc.id}`);
  await page.locator('.doc-rendered').click();
  await page.getByRole('textbox', { name: 'Page text', exact: true }).fill('Shared line\nMy unsaved text');
  await api('PATCH', `/docs/${doc.id}`, { body_md: 'Shared line\nTheir saved text' }, seed().agent);
  await expect(page.locator('.doc-conflict')).toBeVisible();

  // Inspect inline conflict diff (Side by side and Unified).
  await page.getByRole('button', { name: 'Compare changes', exact: true }).click();
  await expect(page.getByTestId('conflict-diff')).toBeVisible();
  await expect(page.getByTestId('conflict-side-by-side')).toContainText('Their saved text');
  await expect(page.getByTestId('conflict-side-by-side')).toContainText('My unsaved text');
  await page.getByRole('tab', { name: 'Unified', exact: true }).click();
  await expect(page.getByTestId('conflict-unified')).toContainText('− Their saved text');
  await expect(page.getByTestId('conflict-unified')).toContainText('+ My unsaved text');

  // Navigating away pauses and shows the inline leave-confirmation bar.
  await page.evaluate(id => location.hash = `#/docs/${id}`, other.id);
  const leaveBar = page.getByTestId('doc-leave-confirm');
  await expect(leaveBar).toBeVisible();
  await expect(page.locator('.doc-rendered')).toContainText('My unsaved text');
  await leaveBar.getByRole('button', { name: 'Stay and resolve', exact: true }).click();
  await expect(leaveBar).not.toBeVisible();

  // Choosing Leave anyway proceeds while preserving the draft for when we return.
  await page.evaluate(id => location.hash = `#/docs/${id}`, other.id);
  await expect(leaveBar).toBeVisible();
  await leaveBar.getByRole('button', { name: 'Leave anyway', exact: true }).click();
  await expect(page.locator('.doc-rendered')).toContainText('Other');

  await page.evaluate(id => location.hash = `#/docs/${id}`, doc.id);
  await expect(page.locator('.doc-rendered')).toContainText('My unsaved text');
  await page.reload();
  await expect(page.locator('.doc-rendered')).toContainText('My unsaved text');
  await expect(page.getByRole('button', { name: 'Download my draft' })).toBeVisible();
  let revision: unknown;
  await page.route(`**/api/v1/docs/${doc.id}`, async route => {
    if (route.request().method() === 'PATCH') revision = route.request().postDataJSON().base_revision;
    await route.continue();
  });
  await page.getByRole('button', { name: 'Keep mine', exact: true }).click();
  await expect.poll(async () => (await api('GET', `/docs/${doc.id}`)).body_md).toContain('My unsaved text');
  expect(revision).toBe(2);
});

test('reloading an unsaved local draft with an unchanged server revision shows local recovery instead of a collaborator conflict', async ({ page }) => {
  const doc = await api('POST', '/docs', { title: 'Recovery plan', body_md: 'Server baseline' });
  const me = await api('GET', '/me');
  const key = `slate.doc-draft:${me.account.id}:${doc.id}`;
  await page.goto('/#/docs');
  await page.evaluate(({ k, rev }) => {
    localStorage.setItem(k, JSON.stringify({ title: 'Recovery plan', body_md: 'Local offline edit', icon: null, base_revision: rev }));
  }, { k: key, rev: doc.revision });

  await page.goto(`/#/docs/${doc.id}`);
  const recovery = page.getByTestId('doc-recovery');
  await expect(recovery).toBeVisible();
  await expect(recovery).toContainText('Unsaved local draft restored');
  await expect(page.locator('.doc-rendered')).toContainText('Local offline edit');

  // Reloading again keeps the unconfirmed recovered draft without silently overwriting the server.
  await page.reload();
  await expect(recovery).toBeVisible();
  expect((await api('GET', `/docs/${doc.id}`)).body_md).toBe('Server baseline');

  await recovery.getByRole('button', { name: 'Save draft', exact: true }).click();
  await expect(recovery).not.toBeVisible();
  await expect.poll(async () => (await api('GET', `/docs/${doc.id}`)).body_md).toBe('Local offline edit');
  await expect.poll(() => page.evaluate(k => localStorage.getItem(k), key)).toBeNull();
});

test('beforeunload warns when a document has unsaved edits', async ({ page }) => {
  const doc = await api('POST', '/docs', { title: 'Unload guard', body_md: 'Baseline' });
  await page.goto(`/#/docs/${doc.id}`);
  await page.locator('.doc-rendered').click();
  // Hold PATCH so the document stays dirty/pending while we dispatch beforeunload.
  await page.route(`**/api/v1/docs/${doc.id}`, async route => {
    if (route.request().method() === 'PATCH') await route.fulfill({ status: 503, contentType: 'application/json', body: '{"detail":"Offline"}' });
    else await route.continue();
  });
  await page.getByRole('textbox', { name: 'Page text', exact: true }).fill('Unsaved edit');
  const prevented = await page.evaluate(() => {
    const ev = new Event('beforeunload', { cancelable: true });
    window.dispatchEvent(ev);
    return ev.defaultPrevented;
  });
  expect(prevented).toBe(true);
});

test('a failed page save offers an immediate draft download', async ({ page }) => {
  const doc = await api('POST', '/docs', { title: 'Offline plan', body_md: 'Original' });
  await page.route(`**/api/v1/docs/${doc.id}`, async route => {
    if (route.request().method() === 'PATCH') await route.fulfill({ status: 503, contentType: 'application/json', body: '{"detail":"Offline"}' });
    else await route.continue();
  });
  await page.goto(`/#/docs/${doc.id}`);
  await page.locator('.doc-rendered').click();
  const failedSave = page.waitForResponse(r => r.url().endsWith(`/docs/${doc.id}`) && r.request().method() === 'PATCH');
  await page.getByRole('textbox', { name: 'Page text', exact: true }).fill('My offline draft');
  expect((await failedSave).status()).toBe(503);
  await expect(page.getByRole('button', { name: 'Download my draft' })).toBeVisible();
  const download = page.waitForEvent('download');
  await page.getByRole('button', { name: 'Download my draft' }).click();
  const stream = await (await download).createReadStream();
  const chunks: Buffer[] = [];
  for await (const chunk of stream) chunks.push(Buffer.from(chunk));
  expect(Buffer.concat(chunks).toString()).toContain('My offline draft');
});

test('review on an old viewed file revision sends that revision, even after upload' , async ({ page }) => {
  const doc = await api('POST', '/docs', { title: 'Revision source', kind: 'file' });
  for (const n of [1, 2]) await addRevision(doc.id, 'a.txt', `Revision ${n}`, { note: `revision${n}` });
  await page.goto(`/#/docs/${doc.id}`);
  await page.getByRole('button', { name: 'Revisions', exact: true }).click();
  await page.locator('.rev-item[data-revision="1"] .rev-pick').click();
  await expect(page.locator('.file-view')).toHaveAttribute('data-revision', '1');
  await page.getByRole('button', { name: 'Discussion', exact: true }).click();
  await page.getByRole('tab', { name: /Review/ }).click();
  await page.getByRole('button', { name: 'comment on a page' }).click();
  await page.getByRole('textbox', { name: 'Page', exact: true }).fill('1');
  await page.getByLabel('Review comment', { exact: true }).fill('Check old revision');
  await page.getByRole('button', { name: 'Start thread', exact: true }).click();
  await expect.poll(async () => (await api('GET', `/docs/${doc.id}/comments`)).length).toBe(1);
  const comments = await api('GET', `/docs/${doc.id}/comments`);
  expect(comments[0].anchor_revision).toBe(1);
  expect(comments[0].outdated).toBe(true);
});

test('task from a drawer offers only task lists and keeps failed form open' , async ({ page }) => {
  const list = await drawer();
  const doc = await api('POST', '/docs', { title: 'Task source', list_id: list.id, body_md: 'Call supplier' });
  await page.goto(`/#/docs/${doc.id}`);
  await page.locator('.doc-rendered p').evaluate(el => {
    const range = document.createRange(); range.selectNodeContents(el);
    const sel = window.getSelection()!; sel.removeAllRanges(); sel.addRange(range);
    document.dispatchEvent(new Event('selectionchange'));
  });
  await page.locator('.doc-bubble').getByRole('button', { name: /task/i }).click();
  const form = page.locator('.doc-newtask');
  await expect(form.locator(`option[value="${list.id}"]`)).toHaveCount(0);
  await page.route(`**/api/v1/docs/${doc.id}/tasks`, route => route.fulfill({ status: 422, contentType: 'application/json', body: '{"detail":"Not saved"}' }));
  await form.getByRole('button', { name: 'Create task', exact: true }).click();
  await expect(page.getByText('Not saved', { exact: true })).toBeVisible();
  await expect(form).toBeVisible();
  await expect(page.getByText('Task “Call supplier” created', { exact: true })).not.toBeVisible();
  await page.unroute(`**/api/v1/docs/${doc.id}/tasks`);
  await form.getByRole('button', { name: 'Create task', exact: true }).click();
  await expect(form).not.toBeVisible();
  await expect(page.locator('.task-embed')).toContainText('Call supplier');
});
