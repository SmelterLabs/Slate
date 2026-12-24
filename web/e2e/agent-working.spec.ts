// "Agent is working…": when a person @mentions an agent in a thread, the thread shows a quiet
// line under its last message from the mention ("will answer…") through the runner's take
// ("is working…") until the turn ends with the reply. A board loaded mid-turn shows it too
// (`agent_turns` on GET /channels), and the channel itself never shows a thread's turn.
import { expect, test } from '@playwright/test';
import { spawnSync } from 'node:child_process';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { BASE_URL, api, seed, signedIn } from './support';

const here = dirname(fileURLToPath(import.meta.url));
const root = resolve(here, '..', '..');
const dbPath = join(here, '..', '.e2e', 'slate-e2e.db'); // playwright.config.ts's dbPath

/** The scheduler's chat-turn expiry, an hour ahead, on the e2e database (the server runs it off). */
function expireTurns() {
  const out = spawnSync('uv', ['run', 'python', join(here, 'turn_expire.py')], {
    cwd: root,
    env: { ...process.env, SLATE_DATABASE_PATH: dbPath },
    encoding: 'utf8',
  });
  expect(out.status, out.stderr).toBe(0);
  expect(Number(out.stdout.trim())).toBeGreaterThan(0);
}

test.use({ viewport: { width: 1440, height: 900 } });

test('a thread shows the agent answering from the mention to the reply', async ({ page }) => {
  const key = `list:${seed().listId}`;
  const agent = (await api<{ account: { id: string } }>('GET', '/me', undefined, seed().agent)).account.id;
  const root = await api<{ id: string }>('POST', `/channels/${key}/messages`, { body_md: 'Weekend plans' });
  await signedIn(page, `/#/chat/${key}?thread=${root.id}`);

  const thread = page.getByRole('complementary', { name: 'Thread' });
  await expect(thread.getByText('Weekend plans')).toBeVisible();
  const line = thread.locator(`[data-agent="${agent}"]`);
  await expect(line).toHaveCount(0);

  // The mention: the agent will answer.
  await api('POST', `/channels/${key}/messages`, { body_md: '@agent anything due Saturday?', parent_id: root.id });
  await expect(line).toHaveAttribute('data-agent-turn', 'waiting');
  await expect(line).toContainText('Agent will answer');

  // The runner takes the turn: the agent is working (live, then after a reload from the channel list).
  const taken = await api<{ chat: { lease: { run_id: string } } }>(
    'POST',
    '/work/next',
    { kinds: ['chat'], channel: key, thread_id: root.id },
    seed().agent,
  );
  await expect(line).toHaveAttribute('data-agent-turn', 'working');
  await expect(line).toContainText('Agent is working');
  await page.reload();
  await expect(thread.locator(`[data-agent="${agent}"]`)).toHaveAttribute('data-agent-turn', 'working');
  // A thread's turn shows in the thread, not under the channel's messages.
  await expect(page.locator('.chat-main').locator(`[data-agent="${agent}"]`)).toHaveCount(0);

  // The reply ends the turn: the line goes as the answer lands.
  await api(
    'POST',
    '/work/chat/finish',
    { channel: key, thread_id: root.id, outcome: 'done', reply: 'Nothing due Saturday.', run_id: taken.chat.lease.run_id },
    seed().agent,
  );
  await expect(thread.getByText('Nothing due Saturday.')).toBeVisible();
  await expect(thread.locator(`[data-agent="${agent}"]`)).toHaveCount(0);
});

test('a turn whose run was lost shows as stopped, and a person clears it', async ({ page }) => {
  const key = `list:${seed().listId}`;
  const agent = (await api<{ account: { id: string } }>('GET', '/me', undefined, seed().agent)).account.id;
  const root = await api<{ id: string }>('POST', `/channels/${key}/messages`, { body_md: 'Garage door' });
  await api('POST', `/channels/${key}/messages`, { body_md: '@agent who fixes these?', parent_id: root.id });
  await api('POST', '/work/next', { kinds: ['chat'], channel: key, thread_id: root.id, lease_seconds: 60 }, seed().agent);
  expireTurns();

  await signedIn(page, `/#/chat/${key}?thread=${root.id}`);
  const thread = page.getByRole('complementary', { name: 'Thread' });
  const line = thread.locator(`[data-agent="${agent}"]`);
  await expect(line).toHaveAttribute('data-agent-turn', 'expired');
  await expect(line).toContainText('Agent stopped answering');
  await line.locator('[data-clear-turn]').click();
  await expect(line).toHaveCount(0);
});

test('mentioning an agent that has never connected shows an immediate not-connected notice', async ({ page }) => {
  const handle = `unseen${Date.now() % 1_000_000}`;
  const created = await api<{ id: string }>('POST', '/accounts', {
    handle,
    display_name: 'Codex Runner',
    kind: 'agent',
    wake: 'push',
  });
  const key = `list:${seed().listId}`;
  const root = await api<{ id: string }>('POST', `/channels/${key}/messages`, { body_md: 'Need a quick review' });
  await signedIn(page, `/#/chat/${key}?thread=${root.id}`);

  const thread = page.getByRole('complementary', { name: 'Thread' });
  await expect(thread.getByText('Need a quick review')).toBeVisible();

  await api('POST', `/channels/${key}/messages`, { body_md: `@${handle} can you check this?`, parent_id: root.id });
  const line = thread.locator(`[data-agent="${created.id}"]`);
  await expect(line).toHaveAttribute('data-agent-turn', 'not-connected');
  await expect(line).toContainText('Codex Runner is not connected');

  await api('PATCH', `/accounts/${created.id}`, { disabled: true });
});

test('an agent whose runner cannot answer there says so, in chat and on a page', async ({ page }) => {
  const handle = `tasksonly${Date.now() % 1_000_000}`;
  const agent = await api('POST', '/accounts', { handle, display_name: 'Tasks Only', kind: 'agent', wake: 'push' });
  const paired = await api('POST', '/agent-connections/pairings', {
    account_id: agent.id, label: 'Workstation', list_ids: [seed().listId],
  });
  const joined = await fetch(`${BASE_URL}/api/v1/agent-connections/exchange`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ code: paired.code, device_name: 'dev-box', adapter: 'custom', version: '1.0', capabilities: ['tasks'] }),
  });
  expect(joined.ok).toBe(true);

  const key = `list:${seed().listId}`;
  await signedIn(page, `/#/chat/${key}`);
  const line = page.locator('.chat-main').locator(`[data-agent="${agent.id}"]`);
  const lists = page.waitForResponse((r) => r.url().endsWith('/api/v1/channels'));
  await api('POST', `/channels/${key}/messages`, { body_md: `@${handle} what is left?` });
  await expect(line).toContainText('Tasks Only can’t answer here');
  await expect(line).toContainText('Its runner does not answer in chat');
  await lists; // the channel list read after the message does not take the notice away
  await page.waitForTimeout(500);
  await expect(line).toHaveAttribute('data-agent-turn', 'unsupported');
  await line.locator('[data-clear-turn]').click();
  await expect(line).toHaveCount(0);

  const doc = await api('POST', '/docs', { title: 'Shopping plan', list_id: seed().listId, body_md: 'Buy paint.' });
  await page.goto(`/#/docs/${doc.id}`);
  await expect(page.getByLabel('Page title')).toHaveValue('Shopping plan');
  await api('PATCH', `/docs/${doc.id}`, { body_md: `Buy paint. @${handle} which one?` });
  await expect(page.locator(`[data-agent="${agent.id}"]`)).toContainText('Its runner does not answer on pages');
  await api('PATCH', `/accounts/${agent.id}`, { disabled: true });
});

test('a page opened while an agent is on it shows that, through to the answer', async ({ page }) => {
  const agent = (await api<{ account: { id: string } }>('GET', '/me', undefined, seed().agent)).account.id;
  const doc = await api('POST', '/docs', { title: 'Fence quote', list_id: seed().listId, body_md: 'Three posts. @agent what would it cost?' });
  await signedIn(page, `/#/docs/${doc.id}`);
  const line = page.locator(`[data-agent="${agent}"]`);
  await expect(line).toHaveCount(1);
  await expect(line).toContainText('Agent will answer');

  const taken = await api('POST', '/work/next', { kinds: ['doc'], doc_id: doc.id }, seed().agent);
  await expect(line).toContainText('Agent is working');
  await page.reload();
  await expect(line).toContainText('Agent is working');
  await page.getByRole('button', { name: 'Discussion', exact: true }).click();
  await expect(line).toHaveCount(1); // in the panel now

  await api(
    'POST', '/work/doc/finish',
    { doc_id: doc.id, thread_id: null, outcome: 'done', reply: 'About 300.', run_id: taken.doc.lease.run_id },
    seed().agent,
  );
  await expect(page.getByTestId('discussion-feed')).toContainText('About 300.');
  await expect(line).toHaveCount(0);
});
