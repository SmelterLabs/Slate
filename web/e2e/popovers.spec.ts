// Shared popover focus entry, arrow navigation, portaled Tab containment, and nested LIFO Escape
// dismissal across TaskModal header menus, Reminders, inline pickers, comment reactions, and CardMenu.
import { expect, test, type Locator, type Page } from '@playwright/test';
import { api, seed, signedIn } from './support';

test.use({ viewport: { width: 1600, height: 1000 } });

const fresh = () => Math.random().toString(36).slice(2, 6);

const holdsFocus = (loc: Locator) => loc.evaluate((el) => el.contains(document.activeElement));

test('portaled Move, Dock, Reminders, and Task actions menus inside centered TaskModal', async ({ page }) => {
  const tag = fresh();
  const section = await api<{ id: string }>('POST', '/sections', { name: `Pop ${tag}`, audience: 'personal' });
  const listA = await api<{ id: string }>('POST', '/lists', { section_id: section.id, name: `Alpha ${tag}` });
  await api<{ id: string }>('POST', '/lists', { section_id: section.id, name: `Beta ${tag}` });
  const item = await api<{ id: string }>('POST', '/items', {
    list_id: listA.id,
    title: `Keyboard menu task ${tag}`,
    due_at: '2030-01-15T17:00:00Z',
  });

  await signedIn(page, `/#/list/${listA.id}?task=${item.id}`, { ready: true });
  const win = page.getByRole('dialog', { name: `Task: Keyboard menu task ${tag}` });
  await expect(win).toBeVisible();
  await expect(win).toHaveAttribute('aria-modal', 'true');

  // 1. Move portaled dropdown: focus moves into search input, Tab stays in panel, Escape restores trigger.
  const moveBtn = win.getByRole('button', { name: 'Move to another list' });
  await moveBtn.focus();
  await page.keyboard.press('Enter');
  const movePanel = page.locator('.dd-panel.floating').last();
  await expect(movePanel).toBeVisible();
  await expect(movePanel.getByLabel('Find a list')).toBeFocused();
  for (let i = 0; i < 6; i++) {
    await page.keyboard.press('Tab');
    expect(await holdsFocus(movePanel), `Move Tab ${i + 1} escaped portaled panel`).toBe(true);
  }
  await page.keyboard.press('Escape');
  await expect(movePanel).toHaveCount(0);
  await expect(win).toBeVisible();
  await expect(moveBtn).toBeFocused();

  // 2. Dock portaled dropdown: focus enters checked option, arrows/Home/End navigate, Tab stays in panel, Escape restores trigger.
  const dockBtn = win.getByRole('button', { name: 'Where the window sits' });
  await dockBtn.focus();
  await page.keyboard.press('Enter');
  const dockPanel = page.locator('.dd-panel.floating').last();
  await expect(dockPanel).toBeVisible();
  const dockItems = dockPanel.getByRole('menuitemradio');
  await expect(dockItems.first()).toBeFocused(); // Center is checked by default

  await page.keyboard.press('ArrowDown');
  await expect(dockItems.nth(1)).toBeFocused();
  await page.keyboard.press('End');
  await expect(dockItems.last()).toBeFocused();
  await page.keyboard.press('Home');
  await expect(dockItems.first()).toBeFocused();
  await page.keyboard.press('ArrowUp');
  await expect(dockItems.last()).toBeFocused();

  for (let i = 0; i < 6; i++) {
    await page.keyboard.press('Tab');
    expect(await holdsFocus(dockPanel), `Dock Tab ${i + 1} escaped portaled panel`).toBe(true);
  }
  await page.keyboard.press('Shift+Tab');
  expect(await holdsFocus(dockPanel)).toBe(true);

  await page.keyboard.press('Escape');
  await expect(dockPanel).toHaveCount(0);
  await expect(win).toBeVisible();
  await expect(dockBtn).toBeFocused();

  // 3. Task actions Menu: focus enters first enabled item, arrows/Home/End navigate, Escape restores trigger.
  const actionsBtn = win.getByRole('button', { name: 'Task actions' });
  await actionsBtn.focus();
  await page.keyboard.press('Enter');
  const menuPop = win.locator('.menu-pop');
  await expect(menuPop).toBeVisible();
  const menuItems = menuPop.locator('[role="menuitem"]:not(:disabled)');
  await expect(menuItems.first()).toBeFocused();
  await page.keyboard.press('ArrowDown');
  await expect(menuItems.nth(1)).toBeFocused();
  await page.keyboard.press('End');
  await expect(menuItems.last()).toBeFocused();
  await page.keyboard.press('Home');
  await expect(menuItems.first()).toBeFocused();
  await page.keyboard.press('Escape');
  await expect(menuPop).toHaveCount(0);
  await expect(win).toBeVisible();
  await expect(actionsBtn).toBeFocused();

  // 4. Reminders portaled dropdown: focus moves into panel, Tab stays trapped, Escape restores trigger.
  await win.locator('[data-refs-toggle]').click();
  const remBtn = win.getByRole('button', { name: 'Remind me' });
  await remBtn.focus();
  await page.keyboard.press('Enter');
  const remPanel = page.locator('.dd-panel.floating').last();
  await expect(remPanel).toBeVisible();
  await expect.poll(() => holdsFocus(remPanel)).toBe(true);
  for (let i = 0; i < 16; i++) {
    await page.keyboard.press('Tab');
    expect(await holdsFocus(remPanel), `Reminders Tab ${i + 1} escaped portaled panel`).toBe(true);
  }
  await page.keyboard.press('Escape');
  await expect(remPanel).toHaveCount(0);
  await expect(win).toBeVisible();
  await expect(remBtn).toBeFocused();

  await api('PATCH', `/sections/${section.id}`, { archived: true });
});

test('inline pickers and reaction popover inside TaskModal: arrow navigation and layered Escape', async ({ page }) => {
  const tag = fresh();
  const item = await api<{ id: string }>('POST', '/items', {
    list_id: seed().listId,
    title: `Inline pickers ${tag}`,
  });
  await api('POST', `/items/${item.id}/comments`, { body_md: `Reaction check ${tag}` });

  await signedIn(page, `/#/list/${seed().listId}?task=${item.id}`, { ready: true });
  const win = page.getByRole('dialog', { name: `Task: Inline pickers ${tag}` });
  await expect(win).toBeVisible();

  // 1. StatusPicker: arrows + Escape keeps TaskModal open and restores trigger.
  const statusBtn = win.locator('.status .name');
  await statusBtn.focus();
  await page.keyboard.press('Enter');
  const statusList = win.getByRole('listbox', { name: 'Statuses' });
  await expect(statusList).toBeVisible();
  const statusOpts = statusList.locator('[role="option"] button');
  await expect(statusOpts.first()).toBeFocused();
  await page.keyboard.press('End');
  await expect(statusOpts.last()).toBeFocused();
  await page.keyboard.press('Home');
  await expect(statusOpts.first()).toBeFocused();
  await page.keyboard.press('ArrowDown');
  await expect(statusOpts.nth(1)).toBeFocused();
  await page.keyboard.press('Escape');
  await expect(statusList).toHaveCount(0);
  await expect(win).toBeVisible();
  await expect(statusBtn).toBeFocused();

  // 2. PriorityPicker: arrows + Escape keeps TaskModal open and restores trigger.
  const prioBtn = win.locator('.prio .value');
  await prioBtn.focus();
  await page.keyboard.press('Enter');
  const prioList = win.getByRole('listbox', { name: 'Priorities' });
  await expect(prioList).toBeVisible();
  const prioOpts = prioList.locator('[role="option"] button');
  await expect(prioOpts.first()).toBeFocused();
  await page.keyboard.press('ArrowDown');
  await expect(prioOpts.nth(1)).toBeFocused();
  await page.keyboard.press('End');
  await expect(prioOpts.last()).toBeFocused();
  await page.keyboard.press('Escape');
  await expect(prioList).toHaveCount(0);
  await expect(win).toBeVisible();
  await expect(prioBtn).toBeFocused();

  // 3. Comment reaction popover (.react-pop): arrows + Escape keeps TaskModal open and restores trigger.
  const reactBtn = win.locator('.comment', { hasText: `Reaction check ${tag}` }).locator('.react-add');
  await reactBtn.focus();
  await page.keyboard.press('Enter');
  const reactPop = win.locator('.react-pop');
  await expect(reactPop).toBeVisible();
  const reactItems = reactPop.getByRole('menuitem');
  await expect(reactItems.first()).toBeFocused();
  await page.keyboard.press('ArrowDown');
  await expect(reactItems.nth(1)).toBeFocused();
  await page.keyboard.press('End');
  await expect(reactItems.last()).toBeFocused();
  await page.keyboard.press('Home');
  await expect(reactItems.first()).toBeFocused();
  await page.keyboard.press('Escape');
  await expect(reactPop).toHaveCount(0);
  await expect(win).toBeVisible();
  await expect(reactBtn).toBeFocused();

  // 4. DatePicker + nested TimePicker: 1st Escape closes time list, 2nd closes DatePicker, 3rd closes TaskModal.
  const dueBtn = win.getByRole('button', { name: /^Due:/ });
  await dueBtn.focus();
  await page.keyboard.press('Enter');
  const datePop = win.getByRole('group', { name: 'Due picker' });
  await expect(datePop).toBeVisible();
  await expect.poll(() => holdsFocus(datePop)).toBe(true);

  const timeInput = datePop.getByRole('combobox', { name: 'Due time' });
  await timeInput.focus();
  const timeList = datePop.getByRole('listbox', { name: 'Time options' });
  await expect(timeList).toBeVisible();

  await page.keyboard.press('Escape');
  await expect(timeList).toHaveCount(0);
  await expect(datePop).toBeVisible();
  await expect(win).toBeVisible();

  await page.keyboard.press('Escape');
  await expect(datePop).toHaveCount(0);
  await expect(win).toBeVisible();
  await expect(dueBtn).toBeFocused();

  await page.keyboard.press('Escape');
  await expect(win).toHaveCount(0);
});

test('CardMenu to MovePicker nested Escape closes MovePicker first, then CardMenu', async ({ page }) => {
  const tag = fresh();
  const list = await api<{ id: string }>('POST', '/lists', { section_id: seed().sectionId, name: `PopMenu ${tag}` });
  await api<{ id: string }>('POST', '/items', { list_id: list.id, title: `Nested card ${tag}` });
  await signedIn(page, `/#/list/${list.id}`, { ready: true });

  const card = page.locator('.card', { hasText: `Nested card ${tag}` });
  await card.hover();
  const trigger = card.getByRole('button', { name: 'Task actions' });
  await trigger.click();
  const menu = page.locator('.card-menu');
  await expect(menu).toBeVisible();

  await menu.getByRole('menuitem', { name: 'Move to…' }).click();
  await expect(menu.getByLabel('Find a list')).toBeFocused();

  // 1st Escape exits MovePicker back to CardMenu.
  await page.keyboard.press('Escape');
  await expect(menu.getByLabel('Find a list')).toHaveCount(0);
  await expect(menu.getByRole('menuitem', { name: 'Move to…' })).toBeVisible();
  await expect(menu.getByRole('menuitem', { name: 'Move to…' })).toBeFocused();

  // 2nd Escape closes CardMenu and returns focus to card trigger.
  await page.keyboard.press('Escape');
  await expect(menu).toHaveCount(0);
  await expect(trigger).toBeFocused();
});
