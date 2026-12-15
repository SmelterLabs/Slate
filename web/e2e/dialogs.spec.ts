// Every modal dialog behaves the same (lib/focustrap.ts): opening moves focus inside, Tab and
// Shift+Tab cycle through its controls and never reach the page behind, Escape closes it, and
// focus goes back to the control that opened it. The docked task window is not modal: Tab moves
// on to the board beside it. A dialog over another closes alone on Escape.
import { expect, test, type Locator, type Page } from '@playwright/test';
import { api, seed, signedIn, upload } from './support';

test.use({ viewport: { width: 1600, height: 1000 } });

/** A few letters that make this run's names its own, so a repeated run finds no clash. */
const fresh = () => Math.random().toString(36).slice(2, 6);

/** One blank 1x1 PNG, as an attachment on the item. */
function attachImage(itemId: string, name: string) {
  const png = Buffer.from(
    'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==',
    'base64',
  );
  return upload(`/items/${itemId}/attachments?filename=${name}`, png, 'image/png');
}

const holdsFocus = (dialog: Locator) => dialog.evaluate((d) => d.contains(document.activeElement));

/** How many Tab stops the dialog has (the most a Tab cycle needs before it wraps). */
const stops = (dialog: Locator) =>
  dialog.evaluate(
    (d) =>
      Array.from(
        d.querySelectorAll<HTMLElement>(
          'button:not(:disabled), input:not(:disabled), select:not(:disabled), textarea:not(:disabled), a[href], [contenteditable="true"], [tabindex]:not([tabindex="-1"])',
        ),
      ).filter((el) => el.getClientRects().length).length,
  );

/**
 * The shared contract. `open` opens the dialog (focusing what opens it, when that is a control);
 * `opener` is that control, which must have focus again after Escape.
 */
async function checkDialog(page: Page, dialog: Locator, open: () => Promise<void>, opener?: Locator) {
  await open();
  await expect(dialog).toBeVisible();
  await expect(dialog).toHaveAttribute('aria-modal', 'true');
  await expect.poll(() => holdsFocus(dialog)).toBe(true);

  // Forward past the last control and around again, then backward past the first.
  const n = Math.min(await stops(dialog), 40) + 2;
  for (let i = 0; i < n; i++) {
    await page.keyboard.press('Tab');
    expect(await holdsFocus(dialog), `Tab ${i + 1} of ${n} left the dialog`).toBe(true);
  }
  // A text box keeps Escape for itself (it leaves the box; lib/focustrap.ts), so go on back to
  // a control that does not before pressing it.
  const inTextBox = () =>
    page.evaluate(() => {
      const a = document.activeElement as HTMLElement;
      return /^(INPUT|TEXTAREA)$/.test(a.tagName) || a.isContentEditable;
    });
  for (let i = 0; i < 3 || (i < n + 3 && (await inTextBox())); i++) {
    await page.keyboard.press('Shift+Tab');
    expect(await holdsFocus(dialog), `Shift+Tab ${i + 1} left the dialog`).toBe(true);
  }

  await page.keyboard.press('Escape');
  await expect(dialog).toHaveCount(0);
  if (opener) await expect(opener).toBeFocused();
}

test('the task window, the file viewer over it, and the docked window', async ({ page }) => {
  const title = `Trap the focus ${fresh()}`;
  const item = await api<{ id: string }>('POST', '/items', { list_id: seed().listId, title });
  await attachImage(item.id, 'tiny.png');
  await signedIn(page, `/#/list/${seed().listId}`);
  const card = page.locator('.card', { hasText: title });
  const win = page.getByRole('dialog', { name: `Task: ${title}` });

  await checkDialog(page, win, () => card.click(), card);

  // The viewer over the window: Escape closes the viewer only, and focus goes back to the
  // thumbnail that opened it.
  await card.click();
  await expect(win).toBeVisible();
  const thumb = win.getByRole('button', { name: 'Open tiny.png' });
  const viewer = page.getByRole('dialog', { name: 'Viewing tiny.png' });
  await checkDialog(page, viewer, () => thumb.click(), thumb);
  await expect(win).toBeVisible();

  // Docked, the window is not modal: Tab moves on to the board beside it.
  await win.getByTitle('Where the window sits').click();
  await page.getByRole('menuitemradio', { name: 'Right third' }).click();
  await expect(win).toHaveAttribute('aria-modal', 'false');
  await win.getByRole('button', { name: 'Open tiny.png' }).focus();
  let left = false;
  for (let i = 0; i < 80 && !left; i++) {
    await page.keyboard.press('Tab');
    left = !(await holdsFocus(win));
  }
  expect(left).toBe(true);
  await page.evaluate(() => localStorage.removeItem('slate.taskWindow'));
});

test('the board: list settings, tags, shortcuts and the command palette', async ({ page }) => {
  const larder = `Larder ${fresh()}`;
  const section = await api<{ id: string }>('POST', '/sections', { name: `${larder} section`, audience: 'work' });
  await api('POST', '/lists', { section_id: section.id, name: larder });
  await signedIn(page, `/#/list/${seed().listId}`);
  await expect(page.locator('.card').first()).toBeVisible();

  const options = page
    .locator(`.nav-section[data-section="${larder} section"]`)
    .getByRole('button', { name: `${larder} options` });
  await checkDialog(
    page,
    page.getByRole('dialog', { name: 'List settings' }),
    async () => {
      await options.click();
      await page.getByRole('menuitem', { name: 'List settings…' }).click();
    },
    options,
  );

  await page.locator('.card').first().focus();
  await page.locator('.card').first().press('?');
  await checkDialog(page, page.getByRole('dialog', { name: 'Keyboard shortcuts' }), async () => {});

  await checkDialog(page, page.getByRole('dialog', { name: 'Search and commands' }), () => page.keyboard.press('Control+k'));
});

test('sharing, member access and adding an agent', async ({ page }) => {
  const project = `Trap project ${fresh()}`;
  const section = await api<{ id: string }>('POST', '/sections', { name: project, audience: 'work' });
  await api('PATCH', `/sections/${section.id}`, { private: true }); // a project that can be shared
  await signedIn(page, `/#/section/${section.id}`);
  const share = page.getByRole('button', { name: 'Share & invite', exact: true });
  await checkDialog(page, page.getByRole('dialog', { name: `Share ${project}` }), () => share.click(), share);

  await page.goto('/#/members');
  const access = page.getByRole('button', { name: 'Access', exact: true }).first();
  await checkDialog(page, page.getByRole('dialog', { name: /^Access for / }), () => access.click(), access);

  await page.goto('/#/agents');
  const add = page.getByRole('button', { name: 'Add my agent', exact: true }).first();
  await checkDialog(page, page.getByRole('dialog', { name: 'Add my agent' }), () => add.click(), add);
});

test('chat: turning a message into a task', async ({ page }) => {
  const hinges = `Hinges ${fresh()}`;
  const section = await api<{ id: string }>('POST', '/sections', { name: `${hinges} section`, audience: 'work' });
  const list = await api<{ id: string }>('POST', '/lists', { section_id: section.id, name: hinges });
  await api('POST', `/channels/list:${list.id}/messages`, { body_md: 'Oil the hinges this week' });
  await signedIn(page, `/#/list/${list.id}/chat`);
  const mine = page.locator('.chat-main .chat-msg', { hasText: 'Oil the hinges' });
  await mine.hover();
  const make = mine.getByRole('button', { name: 'Turn into task' });
  await checkDialog(page, page.getByRole('dialog', { name: 'Turn into task' }), () => make.click(), make);
});

test('docs: a new page, an upload and the move picker', async ({ page }) => {
  const outline = `Trap outline ${fresh()}`;
  await api('POST', '/docs', { title: outline, body_md: 'Text' });
  await signedIn(page, '/#/docs');
  const create = page.getByRole('button', { name: 'New page', exact: true }).first();
  await checkDialog(page, page.getByRole('dialog', { name: 'New page' }), () => create.click(), create);

  const upload = page.getByRole('button', { name: 'Upload', exact: true });
  await checkDialog(page, page.getByRole('dialog', { name: 'Upload a file' }), () => upload.click(), upload);

  // Opened from a menu item: focus goes back to the menu's button once the menu is gone.
  const actions = page.getByRole('button', { name: `Actions for ${outline}` });
  await checkDialog(
    page,
    page.getByRole('dialog', { name: `Move “${outline}” to…` }),
    async () => {
      await actions.click();
      await page.getByRole('menuitem', { name: 'Move…' }).click();
    },
    actions,
  );
});

test('confirm dialog: stacks over TaskModal, confirms 1-item checklist & Inbox Clear all, and CardMenu Put away runs in one click', async ({
  page,
}) => {
  const title = `Confirm flow ${fresh()}`;
  const item = await api<{ id: string }>('POST', '/items', { list_id: seed().listId, title });
  const cl = await api<{ id: string }>('POST', `/items/${item.id}/checklists`, { name: 'Quick list' });
  await api('POST', `/checklists/${cl.id}/items`, { title: 'Only item' });
  // Create an inbox entry for Alex by having the agent mention Alex on the task.
  await api('POST', `/items/${item.id}/comments`, { body_md: '@alex please review this' }, seed().agent);

  // 1. ConfirmDialog over TaskModal: 1-item checklist delete confirms with Cancel focused; Escape closes only ConfirmDialog.
  await signedIn(page, `/#/list/${seed().listId}?task=${item.id}`);
  const win = page.getByRole('dialog', { name: `Task: ${title}` });
  await expect(win).toBeVisible();
  const clMenu = win.getByRole('button', { name: 'Checklist actions' });
  await clMenu.click();
  await page.getByRole('menuitem', { name: 'Delete checklist' }).click();
  const clDlg = page.getByRole('alertdialog', { name: 'Delete checklist?' });
  await expect(clDlg).toBeVisible();
  await expect(clDlg).toContainText('1 item');
  await expect(clDlg.getByRole('button', { name: 'Cancel', exact: true })).toBeFocused();
  await page.keyboard.press('Escape');
  await expect(clDlg).toHaveCount(0);
  await expect(win).toBeVisible();
  await expect(clMenu).toBeFocused();

  // Delete (undo create) also opens ConfirmDialog with Cancel focused; Escape keeps TaskModal open.
  const taskMenu = win.getByRole('button', { name: 'Task actions' });
  await taskMenu.click();
  await page.getByRole('menuitem', { name: 'Delete (undo create)' }).click();
  const delDlg = page.getByRole('alertdialog', { name: 'Delete task?' });
  await expect(delDlg).toBeVisible();
  await expect(delDlg.getByRole('button', { name: 'Cancel', exact: true })).toBeFocused();
  await page.keyboard.press('Escape');
  await expect(delDlg).toHaveCount(0);
  await expect(win).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(win).toHaveCount(0);

  // 2. CardMenu Put away runs in one click with Undo toast.
  const card = page.locator('.card', { hasText: title });
  await card.hover();
  await card.getByRole('button', { name: 'Task actions' }).click();
  await page.getByRole('menuitem', { name: 'Put away' }).click();
  const toast = page.getByRole('alert');
  await expect(toast).toContainText(`Put away “${title}”`);
  await toast.getByRole('button', { name: 'Undo' }).click();
  await expect.poll(async () => (await api<{ archived_at: string | null }>('GET', `/items/${item.id}`)).archived_at).toBeNull();

  // 3. Inbox Clear all opens ConfirmDialog with entry count; Cancel leaves entries intact.
  await page.goto('/#/inbox');
  const clearAll = page.getByRole('button', { name: 'Clear all', exact: true });
  await expect(clearAll).toBeEnabled();
  await clearAll.click();
  const inboxDlg = page.getByRole('alertdialog', { name: 'Clear all inbox entries?' });
  await expect(inboxDlg).toBeVisible();
  await expect(inboxDlg).toContainText(/\b(1 entry|all \d+ entries)\b/);
  await expect(inboxDlg.getByRole('button', { name: 'Cancel', exact: true })).toBeFocused();
  await inboxDlg.getByRole('button', { name: 'Cancel', exact: true }).click();
  await expect(inboxDlg).toHaveCount(0);
  await expect(clearAll).toBeEnabled();
});
