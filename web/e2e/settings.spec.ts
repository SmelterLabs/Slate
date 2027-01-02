// Settings: one page behind the gear at the foot of the sidebar, with its categories on the left.
import { expect, test } from '@playwright/test';
import { api, seed, signIn } from './support';

test('the gear opens Settings on Appearance; each category has its own address', async ({ page }) => {
  await signIn(page);
  await page.goto('/#/home');
  const foot = page.locator('.nav-foot');
  // The footer is the person and one gear: nothing else to hunt through.
  await expect(foot.getByRole('button')).toHaveCount(0);
  await foot.getByRole('link', { name: 'Settings' }).click();
  await expect(page).toHaveURL(/#\/settings$/);
  await expect(page.getByRole('heading', { name: 'Appearance', level: 1 })).toBeVisible();

  const list = page.getByRole('navigation', { name: 'Settings' });
  await expect(list.getByRole('link')).toHaveText([
    'Appearance',
    'Notifications',
    'Shortcuts',
    'Account',
    'Tags',
    'General',
    'AI task creation',
    'Agent rules',
    'Members',
    'Health',
    'Updates',
    'Audit log',
  ]);
  await list.getByRole('link', { name: 'Agent rules' }).click();
  await expect(page).toHaveURL(/#\/settings\/agents$/);
  await expect(page.getByRole('heading', { name: 'Agent rules', level: 1 })).toBeVisible();
  await expect(page.locator('[data-agent-rule]').first()).toBeVisible();
  await list.getByRole('link', { name: 'Shortcuts' }).click();
  await expect(page.getByRole('region', { name: 'Shortcuts' })).toContainText('Search everything and run commands');
});

test('a narrow window picks the category from one drop-down that names them all', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await signIn(page);
  await page.goto('/#/settings');
  const pick = page.getByRole('combobox', { name: 'Settings category' });
  await expect(pick).toBeVisible();
  await expect(pick).toHaveValue('appearance');
  await expect(pick.locator('option')).toHaveCount(12);
  await expect(page.getByRole('navigation', { name: 'Settings' }).getByRole('link', { name: 'Health' })).toBeHidden();
  await pick.selectOption({ label: 'Account' });
  await expect(page).toHaveURL(/#\/settings\/account$/);
  await expect(page.getByRole('button', { name: 'Sign out', exact: true })).toBeVisible();
});

test('the Members, Health and Audit log addresses open as categories of Settings', async ({ page }) => {
  await signIn(page);
  const list = page.getByRole('navigation', { name: 'Settings' });
  for (const [hash, name] of [
    ['#/members', 'Members'],
    ['#/health', 'Health'],
    ['#/audit', 'Audit log'],
  ]) {
    await page.goto(`/${hash}`);
    await expect(page.getByRole('heading', { name, level: 1 })).toBeVisible();
    await expect(list.getByRole('link', { name, exact: true })).toHaveAttribute('aria-current', 'page');
  }
  // They are not rows of the sidebar's More list any more.
  const nav = page.getByRole('navigation', { name: 'Lists' });
  for (const name of ['Members', 'Health', 'Audit log', 'Settings'])
    await expect(nav.locator('#nav-more').getByRole('link', { name, exact: true })).toHaveCount(0);
});

test('a guest gets their own settings and is told the workspace ones are not theirs', async ({ page }) => {
  const handle = `settings-guest-${Date.now()}`;
  const acct = await api<{ id: string }>('POST', '/accounts', { handle, display_name: 'Guest', kind: 'person', role: 'guest' });
  await api('PUT', '/shares', { account_id: acct.id, scope_kind: 'list', scope_id: seed().listId, level: 'edit' });
  const { token } = await api<{ token: string }>('POST', `/accounts/${acct.id}/tokens`, { scopes: ['write'] });
  await signIn(page, token);
  await page.goto('/#/settings');
  const list = page.getByRole('navigation', { name: 'Settings' });
  await expect(list.getByRole('link')).toHaveText(['Appearance', 'Notifications', 'Shortcuts', 'Account', 'Tags', 'Audit log']);
  await list.getByRole('link', { name: 'Account' }).click();
  await expect(page.getByRole('region', { name: 'Account', exact: true })).toContainText(`@${handle}`);
  await page.goto('/#/settings/workspace');
  await expect(page.getByText('Owners and admins only')).toBeVisible();
});

test('Customize holds only what belongs to the view', async ({ page }) => {
  await signIn(page);
  await page.goto(`/#/list/${seed().listId}`);
  await page.getByRole('button', { name: 'Customize' }).click();
  const panel = page.getByLabel('Customize view');
  await expect(panel.getByRole('group', { name: 'Theme' })).toHaveCount(0);
  await expect(panel.getByRole('group', { name: 'Style' })).toHaveCount(0);
  await expect(panel.getByRole('switch')).toHaveCount(19); // 15 card details and 4 column options
  await panel.getByRole('link', { name: /Theme and style are in Settings/ }).click();
  await expect(page).toHaveURL(/#\/settings\/appearance$/);
});

test('toggling one notification checkbox preserves API-only push reasons', async ({ page }) => {
  const handle = `notify-prefs-${Date.now()}`;
  const acct = await api<{ id: string }>('POST', '/accounts', { handle, display_name: 'Prefs User', kind: 'person', role: 'member' });
  const { token } = await api<{ token: string }>('POST', `/accounts/${acct.id}/tokens`, { scopes: ['write'] });
  await api('PATCH', '/me/prefs', { push_reasons: ['archived', 'moved'] }, token);

  await signIn(page, token);
  await page.goto('/#/settings/notifications');
  const box = page.getByRole('checkbox', { name: "I'm mentioned or asked something: toast / push" });
  await expect(box).toBeVisible();
  const saved = page.waitForResponse((r) => r.request().method() === 'PATCH' && r.url().endsWith('/me/prefs'));
  await box.check();
  await saved;

  const me = await api<{ prefs: { push_reasons?: string[] } }>('GET', '/me', undefined, token);
  expect(me.prefs.push_reasons).toEqual(expect.arrayContaining(['mention', 'archived', 'moved']));
});

test('Account searches every browser timezone and saves clock and date order prefs', async ({ page }) => {
  const handle = `tz-prefs-${Date.now()}`;
  const acct = await api<{ id: string }>('POST', '/accounts', { handle, display_name: 'Time User', kind: 'person', role: 'member' });
  const { token } = await api<{ token: string }>('POST', `/accounts/${acct.id}/tokens`, { scopes: ['write'] });

  await signIn(page, token);
  await page.goto('/#/settings/account');

  const tzInput = page.getByRole('combobox', { name: 'Personal timezone' });
  await tzInput.click();
  await tzInput.fill('nairobi');
  await page.getByRole('option', { name: /Africa\/Nairobi/ }).click();
  const tzSaved = page.waitForResponse((r) => r.request().method() === 'PUT' && r.url().endsWith('/me/timezone'));
  await page.getByRole('button', { name: 'Save timezone' }).click();
  await tzSaved;

  const pref1 = page.waitForResponse((r) => r.request().method() === 'PATCH' && r.url().endsWith('/me/prefs'));
  await page.getByRole('group', { name: 'Clock format' }).getByRole('button', { name: '24-hour' }).click();
  await pref1;

  const pref2 = page.waitForResponse((r) => r.request().method() === 'PATCH' && r.url().endsWith('/me/prefs'));
  await page.getByRole('group', { name: 'Date order' }).getByRole('button', { name: 'Day / Month' }).click();
  await pref2;

  const me = await api<{ account: { timezone?: string | null }; prefs: { time_format?: string; date_order?: string } }>(
    'GET',
    '/me',
    undefined,
    token,
  );
  expect(me.account.timezone).toBe('Africa/Nairobi');
  expect(me.prefs.time_format).toBe('24h');
  expect(me.prefs.date_order).toBe('dmy');
});

test('General settings saves workspace default due time and agent start time', async ({ page }) => {
  await signIn(page);
  await page.goto('/#/settings/workspace');

  const section = page.getByRole('region', { name: 'Workspace schedule' });
  await expect(section).toBeVisible();

  const dueInput = section.getByRole('combobox', { name: 'Default due time' });
  await dueInput.fill('14:30');
  await dueInput.press('Enter');

  const startInput = section.getByRole('combobox', { name: 'Agent start time' });
  await startInput.fill('08:15');
  await startInput.press('Enter');

  const saved = page.waitForResponse((r) => r.request().method() === 'PUT' && r.url().endsWith('/settings/schedule'));
  await section.getByRole('button', { name: 'Save schedule' }).click();
  // Only the clock times were edited: the zone is not sent, so the server's own stays in force.
  expect((await saved).request().postDataJSON()).not.toHaveProperty('timezone');

  const schedule = await api<{ default_due_time: string; agent_start_time: string }>('GET', '/settings/schedule');
  expect(schedule.default_due_time).toBe('14:30');
  expect(schedule.agent_start_time).toBe('08:15');

  // Restore defaults so later tests in the shared E2E database see 17:00 and 06:00.
  await api('PUT', '/settings/schedule', { default_due_time: '17:00', agent_start_time: '06:00' });
});
