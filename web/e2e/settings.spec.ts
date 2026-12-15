// Settings: one page behind the gear at the foot of the sidebar, with its categories on the left.
import { expect, test } from '@playwright/test';
import { api, seed, signIn } from './support';

test('the gear opens Settings on Preferences; each category has its own address', async ({ page }) => {
  await signIn(page);
  await page.goto('/#/home');
  const foot = page.locator('.nav-foot');
  // The footer is the person and one gear: nothing else to hunt through.
  await expect(foot.getByRole('button')).toHaveCount(0);
  await foot.getByRole('link', { name: 'Settings' }).click();
  await expect(page).toHaveURL(/#\/settings$/);
  await expect(page.getByRole('heading', { name: 'Preferences', level: 1 })).toBeVisible();
  await expect(page.getByLabel('Hide cards due more than N days away')).toBeVisible();
  await expect(page.getByLabel('Weekly sweep day')).toBeVisible();

  const list = page.getByRole('navigation', { name: 'Settings' });
  await expect(list.getByRole('link')).toHaveText([
    'Preferences',
    'Notifications',
    'Shortcuts',
    'Account',
    'Tags',
    'AI & agents',
    'Members',
    'System',
    'Audit log',
  ]);
  await list.getByRole('link', { name: 'AI & agents' }).click();
  await expect(page).toHaveURL(/#\/settings\/ai$/);
  await expect(page.getByRole('heading', { name: 'AI & agents', level: 1 })).toBeVisible();
  await expect(page.getByRole('tab', { name: 'Task creation' })).toHaveAttribute('aria-selected', 'true');
  await expect(page.getByRole('combobox', { name: 'Default list' })).toBeVisible();
  await page.getByRole('tab', { name: 'Agent rules' }).click();
  await expect(page).toHaveURL(/#\/settings\/ai\?tab=rules$/);
  await expect(page.locator('[data-agent-rule]').first()).toBeVisible();

  await list.getByRole('link', { name: 'System' }).click();
  await expect(page).toHaveURL(/#\/settings\/system$/);
  await expect(page.getByRole('tab', { name: 'Health' })).toHaveAttribute('aria-selected', 'true');
  await page.getByRole('tab', { name: 'Updates' }).click();
  await expect(page).toHaveURL(/#\/settings\/system\?tab=updates$/);
  await expect(page.getByRole('region', { name: 'Update channel' })).toBeVisible();

  await list.getByRole('link', { name: 'Shortcuts' }).click();
  await expect(page.getByRole('region', { name: 'Shortcuts' })).toContainText('Search everything and run commands');
});

test('a narrow window picks the category from one drop-down that names them all', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await signIn(page);
  await page.goto('/#/settings');
  const pick = page.getByRole('combobox', { name: 'Settings category' });
  await expect(pick).toBeVisible();
  await expect(pick).toHaveValue('preferences');
  await expect(pick.locator('option')).toHaveCount(9);
  await expect(page.getByRole('navigation', { name: 'Settings' }).getByRole('link', { name: 'System' })).toBeHidden();
  await pick.selectOption({ label: 'Account' });
  await expect(page).toHaveURL(/#\/settings\/account$/);
  await expect(page.getByRole('button', { name: 'Sign out' })).toBeVisible();
});

test('legacy Settings routes and top-level Members, Health and Audit log open the right category and sub-tab', async ({ page }) => {
  await signIn(page);
  const list = page.getByRole('navigation', { name: 'Settings' });

  await page.goto('/#/members');
  await expect(page.getByRole('heading', { name: 'Members', level: 1 })).toBeVisible();
  await expect(list.getByRole('link', { name: 'Members', exact: true })).toHaveAttribute('aria-current', 'page');
  // No duplicate Audit log button in Members header.
  await expect(page.locator('.members-page .work-head').getByRole('link', { name: 'Audit log' })).toHaveCount(0);

  await page.goto('/#/health');
  await expect(page.getByRole('heading', { name: 'System', level: 1 })).toBeVisible();
  await expect(page.getByRole('tab', { name: 'Health' })).toHaveAttribute('aria-selected', 'true');
  await expect(list.getByRole('link', { name: 'System', exact: true })).toHaveAttribute('aria-current', 'page');

  await page.goto('/#/settings/updates');
  await expect(page.getByRole('tab', { name: 'Updates' })).toHaveAttribute('aria-selected', 'true');
  await expect(list.getByRole('link', { name: 'System', exact: true })).toHaveAttribute('aria-current', 'page');

  await page.goto('/#/settings/agents');
  await expect(page.getByRole('tab', { name: 'Agent rules' })).toHaveAttribute('aria-selected', 'true');
  await expect(list.getByRole('link', { name: 'AI & agents', exact: true })).toHaveAttribute('aria-current', 'page');

  await page.goto('/#/settings/workspace');
  await expect(page.getByRole('tab', { name: 'Task creation' })).toHaveAttribute('aria-selected', 'true');
  await expect(page.getByRole('combobox', { name: 'Default list' })).toBeVisible();

  await page.goto('/#/settings/appearance');
  await expect(page.getByRole('heading', { name: 'Preferences', level: 1 })).toBeVisible();
  await expect(list.getByRole('link', { name: 'Preferences', exact: true })).toHaveAttribute('aria-current', 'page');

  await page.goto('/#/audit');
  await expect(page.getByRole('heading', { name: 'Audit log', level: 1 })).toBeVisible();
  await expect(list.getByRole('link', { name: 'Audit log', exact: true })).toHaveAttribute('aria-current', 'page');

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
  await expect(list.getByRole('link')).toHaveText(['Preferences', 'Notifications', 'Shortcuts', 'Account', 'Tags', 'Audit log']);
  await list.getByRole('link', { name: 'Account' }).click();
  await expect(page.getByRole('region', { name: 'Account' })).toContainText(`@${handle}`);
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
