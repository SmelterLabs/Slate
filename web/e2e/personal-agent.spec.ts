// A member who is not an admin manages the personal agent that is theirs, on the real server;
// another member sees it and is offered nothing to manage.
import { expect, test } from '@playwright/test';
import { api, signIn } from './support';

async function member(handle: string) {
  const account = await api('POST', '/accounts', { handle, display_name: handle, kind: 'person', role: 'member' });
  return (await api('POST', `/accounts/${account.id}/tokens`, { scopes: ['write'], label: 'e2e' })).token as string;
}

test('a member manages their own personal agent; another member cannot', async ({ page, browser }) => {
  const run = Date.now() % 1_000_000;
  const owner = await member(`owner${run}`);
  const other = await member(`other${run}`);
  const agent = await api('POST', '/me/agents', { handle: `mine${run}`, display_name: `Mine ${run}` }, owner);
  await api('POST', `/accounts/${agent.id}/tokens`, { scopes: ['write'], label: 'laptop' }, owner);

  await signIn(page, owner);
  await page.goto('/#/agents');
  const card = page.locator('article.agent', { hasText: agent.display_name });
  await expect(card.getByRole('button', { name: 'Set up connection' })).toBeVisible();
  await card.getByRole('button', { name: 'Manage' }).click();
  const manage = page.getByLabel(`Usage and tokens for ${agent.display_name}`);
  await expect(manage).toContainText('laptop');
  await expect(manage.getByRole('button', { name: 'New token' })).toBeVisible();

  await card.getByRole('button', { name: 'Set up connection' }).click();
  const dialog = page.getByRole('dialog', { name: 'Add my agent' });
  await dialog.getByLabel('I will pass tasks to it myself').check();
  await dialog.locator('button.primary').click();
  await expect(dialog.getByRole('status')).toContainText('Agent set to manual delivery');
  expect((await api('GET', '/me/agents', undefined, owner))[0].wake).toBe('manual');

  const context = await browser.newContext();
  const theirs = await context.newPage();
  await signIn(theirs, other);
  await theirs.goto('/#/agents');
  const seen = theirs.locator('article.agent', { hasText: agent.display_name });
  await expect(seen.getByRole('button', { name: 'Feed' })).toBeVisible();
  await expect(seen.getByRole('button')).toHaveCount(1);
  await context.close();
  await api('PATCH', `/accounts/${agent.id}`, { disabled: true });
});
