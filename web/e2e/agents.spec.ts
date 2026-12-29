// Agents at work: a report puts a live badge on the card and in the task window, and the
// Agents page shows the roster and a feed that follows the stream.
import { expect, test } from '@playwright/test';
import { api, seed, signIn } from './support';

test('agent reports: card badge, task window, Agents page roster and live feed', async ({ page }) => {
  const { agent } = seed();
  const section = await api<{ id: string }>('POST', '/sections', { name: 'Agent work', audience: 'ai' });
  const list = await api<{ id: string }>('POST', '/lists', { section_id: section.id, name: 'Queue' });
  const item = await api<{ id: string }>('POST', '/items', {
    list_id: list.id,
    title: 'Summarise the router logs',
    assignees: ['agent'],
  });

  await signIn(page);
  await page.goto(`/#/list/${list.id}`);
  const card = page.locator('.card', { hasText: 'Summarise the router logs' });
  await expect(card).toBeVisible();

  // A "just started" 5% says nothing: no percent, no bar.
  await api('POST', `/items/${item.id}/report`, { state: 'working', note: 'Starting', progress: 5 }, agent);
  const badge = card.locator('.agent-badge');
  await expect(badge).toHaveAttribute('data-agent-state', 'working');
  await expect(badge).not.toContainText('%');
  await expect(badge.locator('.bar')).toHaveCount(0);

  // The agent reports real progress; the card's badge follows live.
  await api('POST', `/items/${item.id}/report`, { state: 'working', note: 'Reading the logs', progress: 30 }, agent);
  await expect(badge).toContainText('Agent');
  await expect(badge).toContainText('30%');
  await expect(badge.locator('.bar')).toHaveCount(1);
  // One line, not the List layout's row grid (a global .row class once leaked into the badge).
  expect((await badge.boundingBox())!.height).toBeLessThan(40);

  // The task window shows the full badge with the note.
  await card.getByText('Summarise the router logs').click();
  const tw = page.locator('.tw');
  await expect(tw.locator('.agent-now .agent-badge')).toContainText('Reading the logs');
  await page.keyboard.press('Escape');

  // The Agents page: the agent is on the roster with what it is on, and the feed has the report.
  await page.goto('/#/agents');
  const agentCard = page.locator('.agents-page article.agent', { hasText: /@agent(?![\w-])/ });
  await expect(agentCard).toContainText('Summarise the router logs');
  const feed = page.getByLabel('Agent activity');
  await expect(feed.locator('.ev').first()).toContainText('is working on this');

  // A new report lands in the feed and the roster without a reload.
  await api('POST', `/items/${item.id}/report`, { state: 'blocked', note: 'Need the VPN key' }, agent);
  await expect(feed.locator('.ev').first()).toContainText('is blocked on this');
  await expect(agentCard.locator('li.state-blocked')).toBeVisible();

  // Done clears the badge.
  await api('POST', `/items/${item.id}/report`, { state: 'done' }, agent);
  await expect(agentCard).not.toContainText('Summarise the router logs');
  await page.goto(`/#/list/${list.id}`);
  await expect(page.locator('.card', { hasText: 'Summarise the router logs' }).locator('.agent-badge')).toHaveCount(0);

  await api('PATCH', `/sections/${section.id}`, { archived: true });
});

test('hand a task to an agent: it lands in the agent check-in as assigned and mentioned', async ({ page }) => {
  const { agent } = seed();
  const section = await api<{ id: string }>('POST', '/sections', { name: 'Hand-offs', audience: 'ai' });
  const list = await api<{ id: string }>('POST', '/lists', { section_id: section.id, name: 'Inbox test' });
  const item = await api<{ id: string }>('POST', '/items', { list_id: list.id, title: 'Book the plumber' });
  const start = (await api<{ next_since: string }>('GET', '/checkin?limit=1', undefined, agent)).next_since;

  await signIn(page);
  await page.goto(`/#/list/${list.id}?task=${item.id}`);
  const tw = page.locator('.tw');
  await tw.getByRole('button', { name: /Hand to an agent/ }).click();
  const form = tw.getByRole('form', { name: 'Hand to an agent' });
  await form.getByLabel('Agent').selectOption('agent');
  await form.getByLabel('What should it do?').fill('Find a slot next week.');
  await form.getByRole('button', { name: 'Hand off' }).click();
  await expect(form).toHaveCount(0);
  await expect(tw.locator('.activity .comment', { hasText: 'Find a slot next week.' })).toBeVisible();

  const inbox = await api<{ queue: { id: string }[]; news: { why: string; item_id: string }[] }>(
    'GET',
    `/checkin?since=${start}`,
    undefined,
    agent,
  );
  expect(inbox.queue.map((i) => i.id)).toContain(item.id);
  expect(inbox.news.filter((n) => n.item_id === item.id).map((n) => n.why)).toEqual(['assigned', 'mentioned']);

  // The agent picks it up; the hand-off button gives way to its badge.
  await api('POST', `/items/${item.id}/report`, { state: 'working', note: 'Calling around' }, agent);
  await expect(tw.locator('.agent-now .agent-badge')).toContainText('Calling around');
  await expect(tw.getByRole('button', { name: /Hand to an agent/ })).toHaveCount(0);

  await api('PATCH', `/sections/${section.id}`, { archived: true });
});

test('Next up on the Agents page: what each agent runs next, live after Run now', async ({ page }) => {
  const { agent } = seed();
  void agent;
  const section = await api<{ id: string }>('POST', '/sections', { name: 'Planned work', audience: 'ai' });
  const list = await api<{ id: string }>('POST', '/lists', { section_id: section.id, name: 'Plan' });
  await api('POST', '/items', { list_id: list.id, title: 'Water the ferns', assignees: ['agent'] });
  const later = await api<{ id: string }>('POST', '/items', {
    list_id: list.id,
    title: 'File the quarterly report',
    assignees: ['agent'],
    due_at: '2031-03-01',
  });

  await signIn(page);
  await page.goto('/#/agents');
  const next = page.locator('[data-next-up]');
  const agentPlan = next.locator('[data-plan-agent="agent"]');
  await expect(agentPlan).toContainText('Water the ferns');
  await expect(agentPlan.locator('li', { hasText: 'Water the ferns' }).locator('.when')).toHaveText('now');
  await expect(agentPlan).not.toContainText('File the quarterly report'); // years away

  // Run now opens the gate: the task joins the plan without a reload.
  await api('POST', `/items/${later.id}/run`);
  const pressed = agentPlan.locator('li', { hasText: 'File the quarterly report' });
  await expect(pressed).toHaveAttribute('data-plan-reason', 'run_requested');

  // A task opens from the block, and the item view carries the request so the card says so.
  await pressed.getByRole('button', { name: 'File the quarterly report' }).click();
  await expect(page.getByRole('dialog', { name: /File the quarterly report/ })).toBeVisible();
  const view = await api<{ run_requested_at: string | null }>('GET', `/items/${later.id}`);
  expect(view.run_requested_at).not.toBeNull();

  await api('PATCH', `/sections/${section.id}`, { archived: true });
});

test('a long blocked badge stays inside its card and keeps the agent name', async ({ page }) => {
  const { agent, listId } = seed();
  const item = await api<{ id: string }>('POST', '/items', {
    list_id: listId,
    title: 'Badge width card',
    assignees: ['agent'],
  });
  await api(
    'POST',
    `/items/${item.id}/report`,
    { state: 'blocked', waiting_on: 'alex', question: 'Need a decision', url: 'https://example.com/session/1' },
    agent,
  );

  await page.setViewportSize({ width: 900, height: 800 });
  await signIn(page);
  await page.goto(`/#/list/${listId}`);
  const card = page.locator('.card', { hasText: 'Badge width card' });
  const badge = card.locator('.agent-badge');
  await expect(badge).toHaveAttribute('data-agent-state', 'blocked');
  await expect(badge.locator('.open')).toBeVisible();

  // Squeeze the card to a narrow column's width: the badge must shrink with it, not spill out.
  await card.evaluate((el) => {
    (el as HTMLElement).style.width = '200px';
  });
  const fit = await card.evaluate((el) => {
    const c = el.getBoundingClientRect();
    const b = el.querySelector('.agent-badge')!.getBoundingClientRect();
    const open = el.querySelector('.agent-badge .open')!.getBoundingClientRect();
    const who = el.querySelector('.agent-badge .who')!.getBoundingClientRect();
    return { cardRight: c.right, badgeRight: b.right, openRight: open.right, who: who.width };
  });
  expect(fit.badgeRight).toBeLessThanOrEqual(fit.cardRight);
  expect(fit.openRight).toBeLessThanOrEqual(fit.badgeRight);
  // The agent's name is never squeezed away entirely.
  expect(fit.who).toBeGreaterThan(8);

  // Leave the shared database as found: a card waiting on Alex changes every later page.
  await api('POST', `/items/${item.id}/report`, { state: 'idle', comment: false }, agent);
  await api('DELETE', `/items/${item.id}`);
});

test('a working card moves until the work stops, and its pill always reads Working', async ({ page }) => {
  const { agent, listId } = seed();
  const item = await api<{ id: string }>('POST', '/items', { list_id: listId, title: 'Moving card', assignees: ['agent'] });
  const report = (state: string, more = {}) => api('POST', `/items/${item.id}/report`, { state, comment: false, ...more }, agent);
  await report('working', { url: 'https://example.com/session/1' });

  await signIn(page);
  await page.goto(`/#/list/${listId}`);
  const card = page.locator('.card', { hasText: 'Moving card' });
  const badge = card.locator('.agent-badge');
  const sweep = card.locator('[data-agent-sweep] i');
  const stripes = card.locator('[data-agent-stripes] i');
  const motion = (el: Element) => getComputedStyle(el).animationName;
  await expect(sweep).toHaveCount(1);
  expect(await sweep.evaluate(motion)).toContain('sweep');
  expect(await stripes.evaluate(motion)).toContain('stripes');

  // Column width, compact width and the narrowest a kiosk column gets: the word is never cut and
  // the pill never spills, with a percent and an hours-old age too.
  for (const progress of [undefined, 45]) {
    if (progress) await report('working', { progress, url: 'https://example.com/session/1' });
    if (progress) await expect(badge).toContainText('45%');
    for (const width of ['', '200px', '154px']) {
      await card.evaluate((el, w) => ((el as HTMLElement).style.width = w), width);
      const fit = await badge.evaluate((b) => {
        const what = b.querySelector('.what')!;
        const pill = b.getBoundingClientRect();
        return { cut: what.scrollWidth - what.clientWidth, spill: b.querySelector('.open')!.getBoundingClientRect().right - pill.right, over: pill.right - b.closest('.card')!.getBoundingClientRect().right };
      });
      expect(fit.cut, `cut at ${width || 'column width'}`).toBeLessThanOrEqual(0);
      expect(fit.spill, `spill at ${width || 'column width'}`).toBeLessThan(0);
      expect(fit.over).toBeLessThan(0);
    }
    await card.evaluate((el) => ((el as HTMLElement).style.width = ''));
  }

  // A table row gives the pill less room than a card: it fits there too.
  await page.getByRole('button', { name: 'Table', exact: true }).click();
  const cell = page.locator('.t-row', { hasText: 'Moving card' }).locator('.agent-badge');
  await expect(cell.locator('[data-agent-stripes]')).toHaveCount(1);
  const table = await cell.evaluate((b) => {
    const what = b.querySelector('.what')!;
    return { cut: what.scrollWidth - what.clientWidth, spill: b.querySelector('.open')!.getBoundingClientRect().right - b.getBoundingClientRect().right };
  });
  expect(table.cut).toBeLessThanOrEqual(0);
  expect(table.spill).toBeLessThan(0);
  await page.getByRole('button', { name: 'Board', exact: true }).click();

  // Reduced motion: nothing moves, the tinted edge and the stripes stay as the still cue.
  await page.emulateMedia({ reducedMotion: 'reduce' });
  await expect(sweep).toBeHidden();
  expect(await stripes.evaluate(motion)).toBe('none');
  await expect(card.locator('[data-agent-sweep]')).toBeVisible();
  await page.emulateMedia({ reducedMotion: null });

  // Any other report stops it live.
  for (const state of ['review', 'failed', 'working', 'idle']) {
    await report(state, { note: 'Next' });
    await expect(sweep).toHaveCount(state === 'working' ? 1 : 0);
    await expect(stripes).toHaveCount(state === 'working' ? 1 : 0);
  }
  await api('DELETE', `/items/${item.id}`);
});

test('a member opens the Agents page without an error: statistics are for owners and admins', async ({ page }) => {
  const member = await api<{ id: string }>('POST', '/accounts', {
    handle: `member-${Date.now()}`,
    display_name: 'Member',
    kind: 'person',
    role: 'member',
  });
  const { token } = await api<{ token: string }>('POST', `/accounts/${member.id}/tokens`, { scopes: ['read', 'write'] });
  const stats: string[] = [];
  page.on('request', (r) => { if (r.url().includes('/api/v1/stats')) stats.push(r.url()); });
  await signIn(page, token);
  // The plan is read in the same moment the statistics would be: once it has answered, so
  // would they have.
  const plan = page.waitForResponse((r) => r.url().includes('/api/v1/agents/plan'));
  await page.goto('/#/agents');
  await expect(page.getByRole('heading', { name: 'Agents' })).toBeVisible();
  await plan;
  await expect(page.getByRole('alert')).toHaveCount(0);
  expect(stats).toEqual([]);
});

test('Next up, kept current change by change, is what a fresh read says, for the owner and for a guest', async ({ page, browser }) => {
  type Plan = { agents: { handle: string; next: { title: string; reason: string }[]; leases: { title: string; state: string }[] }[] };
  type Id = { id: string };
  const stamp = Date.now();
  const section = await api<Id>('POST', '/sections', { name: 'Greenhouse', audience: 'ai' });
  const list = await api<Id & { statuses: { name: string; kind: string }[] }>('POST', '/lists', { section_id: section.id, name: 'Beds' });
  const other = await api<Id>('POST', '/lists', { section_id: section.id, name: 'Paths' });
  const done = list.statuses.find((s) => s.kind === 'done')!.name;
  const account = (handle: string, kind: string, role?: string) =>
    api<Id & { handle: string }>('POST', '/accounts', { handle: `${handle}-${stamp}`, display_name: handle, kind, ...(role ? { role } : {}) });
  const tokenOf = async (who: Id) => (await api<{ token: string }>('POST', `/accounts/${who.id}/tokens`, { scopes: ['read', 'write'] })).token;
  const shareWith = (who: Id, listId: string) =>
    api<Id>('PUT', '/shares', { account_id: who.id, scope_kind: 'list', scope_id: listId, level: 'edit' });
  const [first, second] = [await account('first', 'agent'), await account('second', 'agent')];
  // An agent of the project, which its guest may know; the guest sees no other.
  const project = await account('project', 'agent', 'guest');
  const guest = await account('guest', 'person', 'guest');
  await shareWith(project, list.id);
  await shareWith(guest, list.id);
  const guestToken = await tokenOf(guest);
  const task = (title: string, assignees: string[], listId = list.id) => api<Id>('POST', '/items', { list_id: listId, title, assignees });
  const water = await task('Water', [first.handle]);
  const weed = await task('Weed', [project.handle]);
  const seeds = await task('Order seeds', ['alex']);

  const guestPage = await (await browser.newContext({ serviceWorkers: 'block' })).newPage();
  const views = [{ who: 'owner', page, token: seed().alex }, { who: 'guest', page: guestPage, token: guestToken }].map((v) => {
    const reads: string[] = [];
    v.page.on('request', (r) => {
      const { pathname, search } = new URL(r.url());
      if (pathname.endsWith('/agents/plan')) reads.push(search);
    });
    return { ...v, reads };
  });
  for (const v of views) {
    await signIn(v.page, v.token);
    await v.page.goto('/#/agents');
    await expect(v.page.locator('[data-next-up]')).not.toContainText('Loading');
  }
  const shown = (p: typeof page) =>
    p.locator('[data-plan-agent]').evaluateAll((agents) =>
      agents.map((a) => [
        (a as HTMLElement).dataset.planAgent,
        ...[...a.querySelectorAll<HTMLElement>('li')].map((li) => `${li.querySelector('.item')!.textContent} ${li.dataset.planReason ?? li.dataset.leaseState}`),
      ]),
    );
  const same = async (what: string, whose = views) => {
    for (const v of whose) {
      const { agents } = await api<Plan>('GET', '/agents/plan', undefined, v.token);
      const fresh = agents
        .filter((a) => a.next.length || a.leases.length)
        .map((a) => [a.handle, ...a.leases.map((l) => `${l.title} ${l.state}`), ...a.next.map((n) => `${n.title} ${n.reason}`)]);
      await expect.poll(() => shown(v.page), { message: `${what}, ${v.who}` }).toEqual(fresh);
    }
  };
  const patch = (item: Id, body: object) => api('PATCH', `/items/${item.id}`, body);
  const move = (item: Id, to: Id) => api('POST', '/items/bulk', { ids: [item.id], changes: { list_id: to.id } });
  await same('at the start');
  const before = views[0].reads.length;

  await patch(water, { assignees: [second.handle] });
  await same('handed to another agent');
  await patch(water, { assignees: [second.handle, project.handle] });
  await same('shared by two');
  await patch(weed, { due_at: '2031-03-01' });
  await same('put off for years');
  await api('POST', `/items/${weed.id}/run`);
  await same('run now');
  await api('POST', `/items/${seeds.id}/comments`, { body_md: 'Which ones?', assignee: first.handle });
  await same('asked on a card of somebody else');
  const plant = await task('Plant out', [first.handle, project.handle]);
  await api('POST', `/items/${plant.id}/links`, { kind: 'blocked_by', item_id: seeds.id });
  await same('blocked');
  await patch(seeds, { status: done });
  await same('the blocker done, on its own card');
  await api('POST', '/work/next', { item_id: plant.id }, await tokenOf(first));
  await same('taken', views.slice(0, 1)); // a guest is not told what a workspace agent does: at the next change
  await api('POST', `/items/${water.id}/trash`);
  await same('in the trash');
  await api('POST', `/items/${water.id}/restore`);
  await same('and back');
  await move(weed, other);
  await same('moved to a list the guest cannot see');
  await move(weed, list);
  await same('and back');
  // Not one of these made the owner's board read everybody's plan again.
  const reads = views[0].reads.slice(before);
  expect(reads.length).toBeGreaterThan(5);
  expect(reads.filter((search) => !search.startsWith('?items='))).toEqual([]);

  const late = await account('late', 'agent', 'guest');
  await shareWith(late, list.id);
  await task('Label', [late.handle]);
  await same('an agent added, with work');
  await api('PATCH', `/accounts/${second.id}`, { disabled: true });
  await same('an agent disabled');
  await api('PATCH', `/accounts/${second.id}`, { disabled: false });
  await same('and enabled again');
  await task('Sweep', [project.handle], other.id);
  const shared = await shareWith(guest, other.id);
  await same('the guest is given another list');
  await api('DELETE', `/shares/${shared.id}`);
  await same('and it is taken back');
  await api('PATCH', `/lists/${list.id}`, { archived: true });
  await same('the list archived');

  await guestPage.context().close();
  for (const who of [first, second, project, late, guest]) await api('PATCH', `/accounts/${who.id}`, { disabled: true });
  await api('PATCH', `/sections/${section.id}`, { archived: true });
});
