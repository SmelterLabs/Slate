// "Needs you": the bottom-right pill on every page, its pop-up list, the grouped panel on My
// Work, and the card on its own list still showing the agent's badge.
import { expect, test } from '@playwright/test';
import { api, scrollToCard, seed, signIn, watchFor } from './support';

test('needs you: pill on any page, grouped on My Work, cleared by Approve and close', async ({ page }) => {
  const { agent, listId } = seed();
  const review = await api<{ id: string }>('POST', '/items', {
    list_id: listId,
    title: 'Needs-you review card',
    assignees: ['agent'],
  });
  const stuck = await api<{ id: string }>('POST', '/items', {
    list_id: listId,
    title: 'Needs-you waiting card',
    assignees: ['agent'],
  });

  await signIn(page);
  await page.goto(`/#/list/${listId}`);
  await scrollToCard(page, page.locator('.card', { hasText: 'Needs-you review card' }));
  await expect(page.locator('.card', { hasText: 'Needs-you review card' })).toBeVisible();

  // Live: reports arrive over the stream and the pill follows.
  await api('POST', `/items/${review.id}/report`, { state: 'review', status: 'Check the draft', note: 'Draft is ready' }, agent);
  await api('POST', `/items/${stuck.id}/report`, { state: 'blocked', waiting_on: 'alex', question: 'What is the VIN?' }, agent);
  const pill = page.locator('.nb-pill');
  await expect(pill).toBeVisible();
  // Red: something is blocked on Alex.
  await expect(pill).toHaveClass(/tone-hot/);
  // The card on its list keeps its own agent badge.
  await expect(page.locator('.card', { hasText: 'Needs-you review card' }).locator('.agent-badge')).toHaveAttribute(
    'data-agent-state',
    'review',
  );

  // The list's row in the sidebar carries the same count, red (something waits on Alex).
  const mark = page.locator(`.nav-list:has(a[href="#/list/${listId}"]) .needs-mark`);
  await expect(mark).toHaveClass(/need-waiting/);
  // Hovering the row brings up its star and ⋯; the badge moves clear of them and stays clickable.
  const navRow = page.locator(`.nav-list:has(a[href="#/list/${listId}"])`);
  await navRow.hover();
  const actions = navRow.locator('.nav-actions');
  await expect(actions).toHaveCSS('opacity', '1');
  const [m, a] = [await mark.boundingBox(), await actions.boundingBox()];
  expect(m && a && m.x + m.width <= a.x).toBe(true);
  expect(
    await mark.evaluate((el) => {
      const r = el.getBoundingClientRect();
      return el.contains(document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2));
    }),
  ).toBe(true);

  await pill.click();
  const pop = page.locator('.nb-pop');
  await expect(pop.locator(`[data-item="${stuck.id}"]`)).toHaveAttribute('data-need', 'waiting');
  const row = pop.locator(`[data-item="${review.id}"]`);
  await expect(row).toHaveAttribute('data-need', 'review');
  await expect(row).toContainText('Check the draft');
  await expect(row).not.toContainText('Draft is ready');
  await page.keyboard.press('Escape');
  await expect(pop).toHaveCount(0);

  // My Work: grouped by reason, and no pill (the panel is right there).
  await page.goto('/#/home');
  const panel = page.locator('section.needs');
  await expect(panel.locator('.nd-group.need-waiting')).toContainText('Needs-you waiting card');
  await expect(panel.locator('.nd-group.need-review')).toContainText('Needs-you review card');
  await expect(page.locator('.nb-pill')).toHaveCount(0);

  // Approve and close closes the card, and the flag with it.
  await panel.locator(`[data-item="${review.id}"] [data-approve]`).click();
  await expect(panel.locator(`[data-item="${review.id}"]`)).toHaveCount(0);
  await expect
    .poll(async () => (await api<{ agent: unknown }>('GET', `/items/${review.id}`)).agent ?? null)
    .toBeNull();
});

test('a subtask that needs you is on its list, even with its parent finished and subtasks hidden', async ({ page }) => {
  const section = await api<{ id: string }>('POST', '/sections', { name: 'Needs subtask', audience: 'work' });
  const list = await api<{ id: string }>('POST', '/lists', { section_id: section.id, name: 'Needs subtask list' });
  const parent = await api<{ id: string }>('POST', '/items', { list_id: list.id, title: 'Plan the garden' });
  const child = await api<{ id: string }>('POST', '/items', { parent_id: parent.id, title: 'Order the seeds', assignees: ['agent'] });
  await api('POST', '/items', { parent_id: parent.id, title: 'Rake the beds' });
  await api('PATCH', `/items/${parent.id}`, { status: 'done' });
  await api('POST', `/items/${child.id}/report`, { state: 'review', status: 'Check the seed order' }, seed().agent);

  await signIn(page);
  await page.goto(`/#/list/${list.id}`);
  const nav = page.locator(`.nav-list:has(a[href="#/list/${list.id}"])`);
  await expect(nav.locator('.needs-mark')).toHaveAttribute('data-needs-list', '1');
  await expect(nav.locator('.count')).toHaveText('1');
  for (const layout of ['Board', 'List', 'Table']) {
    await page.getByRole('button', { name: layout, exact: true }).click();
    const card = page.locator(`:is(.card, .row, .t-row)[data-item="${child.id}"]`);
    await expect(card).toHaveAttribute('data-need', 'review');
    await expect(page.getByText('Rake the beds')).toHaveCount(0);
  }
  await page.getByRole('button', { name: 'Board', exact: true }).click();
  await expect(page.locator(`.card[data-item="${child.id}"] .card-parent`)).toContainText('Plan the garden');
  if (process.env.SHOT) await page.screenshot({ path: process.env.SHOT });

  // Dealt with: the mark and the card go together.
  await api('POST', `/items/${child.id}/report`, { state: 'idle', comment: false });
  await expect(nav.locator('.needs-mark')).toHaveCount(0);
  await expect(page.locator(`.card[data-item="${child.id}"]`)).toHaveCount(0);
  await expect(nav.locator('.count')).toHaveText('0');
  await api('PATCH', `/sections/${section.id}`, { archived: true });
});

test('waiting on you: the card shows the question at the top, and Answer goes to it', async ({ page }) => {
  const { agent, listId } = seed();
  const card = await api<{ id: string }>('POST', '/items', {
    list_id: listId,
    title: 'Waiting-question card',
    assignees: ['agent'],
  });
  const long = Array.from({ length: 30 }, (_, i) => `- Checked ledger line ${i + 1}.`).join('\n');
  await api('POST', `/items/${card.id}/report`, {
    state: 'blocked',
    waiting_on: 'alex',
    question: 'Should I leave those details unopened?',
    reply: `**Status so far.**\n\n${long}\n\nTo finish: opening the details was declined; should I leave those details unopened? Sign-out is unconfirmed.`,
  }, agent);
  // Alex stops the agent's run: the badge goes, the wait stays (the case that showed nothing).
  await api('POST', `/items/${card.id}/report`, { state: 'idle', comment: false });

  await signIn(page);
  await page.goto(`/#/list/${listId}`);
  // The card on the board says so too, in red, even with the agent's badge gone.
  const onBoard = page.locator('.card', { hasText: 'Waiting-question card' });
  await scrollToCard(page, onBoard);
  await expect(onBoard).toHaveClass(/needs-me/);
  await expect(onBoard).toHaveAttribute('data-need', 'waiting');
  const label = onBoard.locator('[data-needs-you]');
  await expect(label).toHaveText('Needs you');
  await expect(label).toHaveAttribute('title', 'Waiting on Alex');
  await expect(onBoard.locator('[data-waiting]')).toHaveCount(0); // not said twice
  await page.locator('.nb-pill').click();
  await page.locator(`.nb-pop [data-item="${card.id}"] .nd-main`).click();

  const banner = page.locator('[data-banner="waiting"]');
  await expect(banner).toContainText('Agent asks');
  await expect(banner.locator('[data-waiting-question]')).toHaveText('Should I leave those details unopened?');

  const lit = await watchFor(page.locator('body'), { selector: 'article.comment.lit' });
  await banner.locator('[data-answer]').click();
  await lit();
  await expect(page.locator('article.comment')).toContainText('should I leave those details unopened?');
  await expect(page.locator('textarea[aria-label="Add comment"]')).toBeFocused();

  // Answering (a comment by Alex) clears the wait, and the banner with it.
  await page.keyboard.type('Leave them unopened.');
  await page.keyboard.press('Enter');
  await expect(banner).toHaveCount(0);
});

test('a wait a person set shows who is waiting without promoting prose to an Ask', async ({ page }) => {
  const { listId } = seed();
  const handle = `pat${Date.now().toString(36)}`;
  const pat = await api<{ id: string }>('POST', '/accounts', { handle, display_name: 'Pat', kind: 'person' });
  const token = (await api<{ token: string }>('POST', `/accounts/${pat.id}/tokens`, { scopes: ['write'] })).token;
  const card = await api<{ id: string }>('POST', '/items', { list_id: listId, title: 'Person-wait card' });
  await api('POST', `/items/${card.id}/comments`, { body_md: 'The quote is attached. Can you sign it off?' }, token);
  await api('PATCH', `/items/${card.id}`, { waiting_on_account_id: 'alex' }, token);
  expect((await api<{ ask: unknown }>('GET', `/items/${card.id}`)).ask ?? null).toBeNull();

  await signIn(page);
  await page.goto(`/#/list/${listId}?task=${card.id}`);
  const banner = page.locator('.tw [data-banner="waiting"]');
  await expect(banner).toContainText('Pat is waiting on you');
  await expect(banner.locator('[data-waiting-question]')).toHaveCount(0);
  await expect(page.locator('.tw .feed')).toContainText('Can you sign it off?');
  await expect(banner.locator('[data-answer-option]')).toHaveCount(0);

  // Not waiting on me ends the wait, and the box goes (nothing left on Alex for later specs).
  await banner.locator('[data-not-waiting]').click();
  await expect(banner).toHaveCount(0);
});

test('waiting on you while the agent is still blocked: one box, not two', async ({ page }) => {
  const { agent, listId } = seed();
  const card = await api<{ id: string }>('POST', '/items', {
    list_id: listId,
    title: 'One-box card',
    assignees: ['agent'],
  });
  await api('POST', `/items/${card.id}/report`, {
    state: 'blocked',
    waiting_on: 'alex',
    question: 'Which registrar holds the domain?',
    url: 'https://example.com/runs/1',
  }, agent);

  await signIn(page);
  await page.goto(`/#/list/${listId}?task=${card.id}`);
  const tw = page.locator('.tw');
  const banner = tw.locator('[data-banner="waiting"]');
  await expect(banner).toContainText('Agent asks');
  await expect(banner.locator('[data-waiting-question]')).toHaveText('Which registrar holds the domain?');
  // The agent's blocked badge would repeat the same sentence: the banner carries its parts.
  await expect(tw.locator('.agent-badge')).toHaveCount(0);
  await expect(banner.locator('[data-waiting-age]')).toBeVisible();
  await expect(banner.locator('[data-waiting-open]')).toHaveAttribute('href', 'https://example.com/runs/1');

  // Clear takes the agent's badge off; the wait, and the box, stay.
  await banner.locator('[data-clear-blocked]').click();
  await expect
    .poll(async () => (await api<{ agent: unknown }>('GET', `/items/${card.id}`)).agent ?? null)
    .toBeNull();
  await expect(banner).toBeVisible();
  await expect(banner.locator('[data-clear-blocked]')).toHaveCount(0);
  await expect(tw.locator('.agent-badge')).toHaveCount(0);

  // Not waiting on me ends the wait, and the box goes.
  await banner.locator('[data-not-waiting]').click();
  await expect(banner).toHaveCount(0);
});
