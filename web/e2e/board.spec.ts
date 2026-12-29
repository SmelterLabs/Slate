import { expect, type Page } from '@playwright/test';
import { workspaceDay } from '../src/lib/quickadd';
import { addDays } from '../src/lib/when';
import { today, WORKSPACE_TIMEZONE } from './seed';
import { api, calendarTest as test, screenshots, scrollToCard, seed, signedIn, streamLive, tokenForm, watchFor } from './support';

const shot = screenshots('SLATE_SCREENSHOTS', { scheme: 'dark' });

/** Skip the token screen: put the token where the board keeps it. */

async function openList(page: Page) {
  await signedIn(page, `/#/list/${seed().listId}`);
  await expect(page.locator('.column')).toHaveCount(3);
}

test('token screen signs in and shows the board columns', async ({ page }) => {
  await page.goto('/');
  await expect(page.getByRole('heading', { name: 'Sign in to Slate' })).toBeVisible();

  const token = await tokenForm(page);
  await token.field.fill('slate_nope_nope');
  await token.submit.click();
  await expect(page.getByText('did not accept that token')).toBeVisible();

  await token.field.fill(seed().alex);
  await token.submit.click();
  await expect(page.getByRole('link', { name: /Everything/ })).toBeVisible();
  await expect(page.getByText('Personal', { exact: true })).toBeVisible();

  await page.getByRole('link', { name: /^Home/ }).click();
  const columns = page.locator('.column .column-head');
  await expect(columns).toHaveText([/Open/, /Ready/, /Done/]);
  await expect(page.locator('.card', { hasText: 'Drag me to Ready' })).toBeVisible();
  // Cards name an assigned agent beside its robot glyph, and show tags, subtask counts and
  // overdue dates.
  const live = page.locator('.card', { hasText: 'Agent renames this' });
  await expect(live.locator('.avatar.agent svg')).toBeVisible();
  await expect(live.locator('.avatar.agent .avatar-name')).toHaveText('Agent');
  await expect(live.locator('.tag-pill')).toHaveText(['chores']);
  await expect(live.locator('.count-ic[title="Subtasks"]')).toHaveText('1');
  await expect(page.locator('.card', { hasText: 'Pay the water bill' }).locator('.due')).toHaveClass(
    /overdue/,
  );
  // The title names the active list and counts Needs you, not overdue tasks (lib/chatpanel windowBadge).
  await expect(page).toHaveTitle('Home · Slate');
  await shot(page, 'board');

  // Signing out (Settings, Account) clears the token and returns to the token screen.
  await page.getByRole('link', { name: 'Settings', exact: true }).click();
  await page.getByRole('link', { name: 'Account', exact: true }).click();
  await page.getByRole('button', { name: 'Sign out' }).click();
  await expect(page.getByRole('heading', { name: 'Sign in to Slate' })).toBeVisible();
  expect(await page.evaluate(() => localStorage.getItem('slate.token'))).toBeNull();
});

test('dragging a card to another column changes its status', async ({ page }) => {
  await openList(page);
  const card = page.locator('.card', { hasText: 'Drag me to Ready' });
  await card.dragTo(page.locator('.column[data-status="Ready"]'));
  await expect(
    page.locator('.column[data-status="Ready"] .card', { hasText: 'Drag me to Ready' }),
  ).toBeVisible();

  const { dragId } = seed();
  await expect
    .poll(async () => (await api<{ status: { name: string } }>('GET', `/items/${dragId}`)).status.name)
    .toBe('Ready');
});

test('a change made through the API appears without a reload', async ({ page }) => {
  await openList(page);
  await page.evaluate(() => ((window as unknown as { marker: number }).marker = 42));
  const { agent, liveId } = seed();
  await api('PATCH', `/items/${liveId}`, { title: 'Agent renamed this', priority: 'high' }, agent);

  await expect(page.locator('.card', { hasText: 'Agent renamed this' })).toBeVisible();
  await expect(page.locator('.card', { hasText: 'Agent renamed this' }).locator('.prio')).toHaveText('High');
  // Same page, no reload.
  expect(await page.evaluate(() => (window as unknown as { marker: number }).marker)).toBe(42);

  // The task window's activity column tells it in plain English, in small gray lines.
  await page.locator('.card', { hasText: 'Agent renamed this' }).click();
  await page.getByRole('tab', { name: 'History' }).click();
  const line = page.locator('.activity .ev', { hasText: 'Agent renamed this to “Agent renamed this”' });
  await expect(line).toContainText('via API');
  await expect(page.locator('.tw')).toContainText('A subtask');
  await shot(page, 'task-window');
});

test('quick add parses #tag !high due:tomorrow into one item', async ({ page }) => {
  await openList(page);
  const input = page.getByLabel('Quick add');
  await input.fill('Buy gutter guards #home !high @agent due:tomorrow');
  await expect(page.locator('.qa-preview')).toContainText('#home');
  await input.press('Enter');

  const card = page.locator('.card', { hasText: 'Buy gutter guards' });
  await expect(card).toBeVisible();
  await expect(card.locator('.tag-pill')).toHaveText(['home']);
  await expect(input).toHaveValue('');

  const { listId } = seed();
  const found = await api<
    {
      title: string;
      tags: string[];
      priority: string;
      due_at: string;
      assignees: { handle: string }[];
    }[]
  >('GET', `/items?list_id=${listId}&q=gutter`);
  expect(found).toHaveLength(1);
  const item = found[0];
  expect(item.title).toBe('Buy gutter guards');
  expect(item.tags).toEqual(['home']);
  expect(item.priority).toBe('high');
  expect(item.assignees.map((a) => a.handle)).toEqual(['agent']);
  const tomorrow = addDays(today(), 1);
  const due = new Date(item.due_at);
  expect(workspaceDay(due)).toBe(tomorrow);
  const hour = new Intl.DateTimeFormat('en-US', {
    timeZone: WORKSPACE_TIMEZONE,
    hour: 'numeric',
    hour12: false,
  }).format(due);
  expect(hour).toBe('17');
});

test('the old Today page opens the Agenda view, which lists overdue items', async ({ page }) => {
  await signedIn(page, '/#/today');
  await expect(page.getByRole('tab', { name: /Agenda/ })).toHaveAttribute('aria-selected', 'true');
  const overdue = page.locator('[data-group="overdue"]');
  await expect(overdue).toContainText('Pay the water bill');
  await shot(page, 'today');
  // Everything opens on the view it was last left on: leave it as it was.
  await api('PATCH', '/me/prefs', { last_view: null });
});

test('a refused token anywhere returns to the token screen', async ({ page }) => {
  await page.addInitScript(() => localStorage.setItem('slate.token', 'slate_revoked_x'));
  await page.goto('/');
  await expect(page.getByRole('heading', { name: 'Sign in to Slate' })).toBeVisible();
});

test('usable at 390 px: nav drawer, horizontal board, full-screen task window', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await openList(page);
  await expect(page.locator('.nav')).not.toBeInViewport();
  await page.getByRole('button', { name: 'Menu' }).click();
  await expect(page.locator('.nav')).toBeInViewport();
  await page.getByRole('link', { name: /^Home/ }).click();
  await expect(page.locator('.nav')).not.toBeInViewport();

  const kanban = page.locator('.kanban');
  const scroll = await kanban.evaluate((el) => el.scrollWidth > el.clientWidth);
  expect(scroll).toBe(true);
  await shot(page, 'mobile-board');

  await page.locator('.card').first().click();
  const box = await page.locator('.tw').boundingBox();
  expect(box?.width).toBe(390);
  await shot(page, 'mobile-task-window');
});

// Any of several tries will do: a busy machine is slow now and then, while a board that waits or
// polls is slow every time.
test('a change made through the API is on the board within a second', async ({ page }) => {
  await openList(page);
  await streamLive(page);
  const { agent, listId } = seed();
  const { id } = await api<{ id: string }>('POST', '/items', { list_id: listId, title: 'Timed' });
  await scrollToCard(page, page.locator(`.card[data-item="${id}"]`)); // other specs' cards share its column
  const took: number[] = [];
  while (!took.length || (Math.min(...took) >= 1000 && took.length < 8)) {
    const title = `Timed ${took.length}`;
    const shown = await watchFor(page.locator('main'), { text: title });
    await api('PATCH', `/items/${id}`, { title }, agent);
    const start = performance.now(); // the write is acknowledged
    await shown();
    took.push(performance.now() - start);
  }
  await api('DELETE', `/items/${id}`);
  expect(Math.min(...took), `ms per try: ${took.map(Math.round)}`).toBeLessThan(1000);
});

test('a dropped stream shows the banner, then catches up what it missed', async ({
  page,
  context,
}) => {
  await openList(page);
  // Let the stream deliver one event first, so the board holds a cursor.
  const { agent, dragId } = seed();
  await api('PATCH', `/items/${dragId}`, { title: 'Before the outage' }, agent);
  await expect(page.locator('.card', { hasText: 'Before the outage' })).toBeVisible();

  await context.setOffline(true);
  await expect(page.getByRole('status')).toContainText("You're offline");
  await api('PATCH', `/items/${dragId}`, { title: 'Changed while offline' }, agent);
  await context.setOffline(false);

  await expect(page.locator('.card', { hasText: 'Changed while offline' })).toBeVisible();
  await expect(page.getByRole('status')).toHaveCount(0);
});

test('a refused drag snaps back and says why', async ({ page }) => {
  await openList(page);
  await page.route('**/api/v1/items/*', (route) =>
    route.request().method() === 'PATCH'
      ? route.fulfill({ status: 422, json: { detail: 'nope, not today' } })
      : route.continue(),
  );
  const card = page.locator('.card', { hasText: 'Pay the water bill' });
  await card.dragTo(page.locator('.column[data-status="Done"]'));
  await expect(page.getByRole('alert')).toContainText('nope, not today');
  await expect(page.getByRole('alert')).not.toHaveClass(/soft/);
  await expect(
    page.locator('.column[data-status="Open"] .card', { hasText: 'Pay the water bill' }),
  ).toBeVisible();
});

test('the task window edits title, autosaves the description, adds subtasks and comments', async ({
  page,
}) => {
  await openList(page);
  await page.locator('.card', { hasText: 'Pay the water bill' }).click();
  const tw = page.locator('.tw');
  const desc = tw.getByRole('region', { name: 'Description' });
  await expect(desc.locator('.md strong')).toHaveText('4411');
  await expect(desc.locator('.md a')).toHaveAttribute('href', 'https://example.com');

  await tw.getByLabel('Title').fill('Pay the water bill now');
  await tw.getByLabel('Title').press('Enter');
  await expect(page.locator('.card', { hasText: 'Pay the water bill now' })).toBeVisible();

  // No Edit button: click into the box, type, and it saves itself.
  await desc.locator('.md').click();
  const saved = await watchFor(desc, { text: '✓ Saved' });
  await desc.getByLabel('Description').fill('Paid *online*.');
  await saved();
  await desc.getByLabel('Description').press('Escape');
  await expect(desc.locator('.md em')).toHaveText('online');
  await expect(page.locator('.tw')).toBeVisible(); // Esc left the box, not the window

  await tw.getByRole('button', { name: 'Subtask', exact: true }).click();
  await tw.getByLabel('Add subtask').fill('Find the account number');
  await tw.getByLabel('Add subtask').press('Enter');
  const subs = tw.getByRole('region', { name: 'Subtasks' });
  await expect(subs).toContainText('Find the account number');
  await subs.getByRole('button', { name: 'Complete Find the account number' }).click();
  await expect(subs.locator('li.done')).toContainText('Find the account number');
  await expect(
    page.locator('.card', { hasText: 'Pay the water bill now' }).locator('.count-ic[title="Subtasks"]'),
  ).toHaveText('1');

  // Subtasks nest four deep: open the subtask, give it one of its own; the crumbs climb the
  // whole trail, and back in the parent its row shows the nested count.
  await subs.getByRole('button', { name: 'Find the account number', exact: true }).click();
  await expect(tw.getByLabel('Title')).toHaveValue('Find the account number');
  await tw.getByRole('button', { name: 'Subtask', exact: true }).click();
  await tw.getByLabel('Add subtask').fill('Check the last statement');
  await tw.getByLabel('Add subtask').press('Enter');
  await expect(tw.getByRole('region', { name: 'Subtasks' })).toContainText('Check the last statement');
  await tw.getByRole('region', { name: 'Subtasks' }).getByRole('button', { name: 'Check the last statement', exact: true }).click();
  const crumbs = tw.getByRole('navigation', { name: 'Where this task lives' });
  await expect(crumbs.getByRole('button', { name: 'Pay the water bill now' })).toBeVisible();
  await expect(crumbs.getByRole('button', { name: 'Find the account number' })).toBeVisible();
  await crumbs.getByRole('button', { name: 'Pay the water bill now' }).click();
  await expect(tw.getByLabel('Title')).toHaveValue('Pay the water bill now');
  await expect(subs.locator('li', { hasText: 'Find the account number' }).locator('.nested')).toHaveText('1');

  await tw.getByLabel('Add comment').fill('Done at the portal, @agent');
  await tw.getByRole('listbox', { name: 'Mention someone' }).getByRole('option', { name: /@agent(?![\w-])/ }).click();
  await tw.getByLabel('Add comment').press('Enter');
  const comment = tw.locator('.activity .comment', { hasText: 'Done at the portal' });
  await expect(comment).toContainText('Alex');
  await expect(comment.locator('.mention')).toHaveText('@agent');

  await comment.hover();
  await comment.getByRole('button', { name: 'Add reaction' }).click();
  await comment.getByRole('menuitem', { name: 'React 👍' }).click();
  await expect(comment.getByRole('button', { name: /👍 1/ })).toBeVisible();

  await expect(tw.locator('.activity')).toContainText('You edited the description');
  await expect(tw.locator('.activity')).toContainText('You renamed this to “Pay the water bill now”');
});

test('a description that fails to save stays in the box, and Retry sends it', async ({ page }) => {
  await openList(page);
  await page.locator('.card', { hasText: 'Pay the water bill' }).click();
  const desc = page.locator('.tw').getByRole('region', { name: 'Description' });
  const fail = (route: import('@playwright/test').Route) =>
    route.request().method() === 'PATCH'
      ? route.fulfill({ status: 500, contentType: 'application/json', body: '{"detail":"down"}' })
      : route.fallback();
  await page.route('**/api/v1/items/*', fail);
  await desc.locator('.md').click();
  await desc.getByLabel('Description').fill('Kept after a failed save');
  await desc.getByLabel('Description').press('Escape');
  const retry = desc.getByRole('button', { name: /Not saved/ });
  await expect(retry).toBeVisible();
  await expect(desc.locator('.md')).toHaveText('Kept after a failed save');

  await page.unroute('**/api/v1/items/*', fail);
  const saved = await watchFor(desc, { text: '✓ Saved' });
  await retry.click();
  await saved();
  await expect(desc.locator('.md')).toHaveText('Kept after a failed save');
});
