// Connection endpoints and SSE are MOCKED to the shared connection contract.
// Accounts, list shares, token creation and the rest of Slate use the disposable real server.
import { expect, test, type Page } from '@playwright/test';
import { BASE_URL, seed } from './support';
import type { AgentConnection } from '../src/lib/connections';

test.afterEach(async ({ request }) => {
  const headers = { Authorization: `Bearer ${seed().alex}` };
  const response = await request.get('/api/v1/accounts', { headers });
  const ours = new Set([
    'local-test-agent',
    'retry-test-agent',
    'manual-test-agent',
    'readback-test-agent',
    'mobile-pairing-agent',
  ]);
  const accounts = (await response.json()) as { id: string; handle: string; disabled_at: string | null }[];
  const enabled = accounts.filter((a) => ours.has(a.handle) && !a.disabled_at);
  for (const account of enabled) {
    const result = await request.patch(`/api/v1/accounts/${account.id}`, { headers, data: { disabled: true } });
    expect(result.ok()).toBe(true);
  }
});

async function fixture(page: Page, expiresIn = 600_000) {
  const state = { rows: [] as AgentConnection[], reads: 0, creates: 0, fail: false, readError: false };
  await page.addInitScript((token) => {
    localStorage.setItem('slate.token', token);
    class MockEvents extends EventTarget {
      onopen: (() => void) | null = null;
      onmessage: ((event: MessageEvent) => void) | null = null;
      onerror = null;
      constructor() {
        super();
        (window as any).connectionEvents = this;
        setTimeout(() => this.onopen?.(), 10);
      }
      close() {}
    }
    (window as any).EventSource = MockEvents;
  }, seed().alex);
  await page.route('**/api/v1/agent-connections**', async (route) => {
    const req = route.request();
    if (req.method() === 'GET') {
      state.reads++;
      if (state.readError) return route.fulfill({ status: 403, json: { detail: 'Not authorized' } });
      const account = new URL(req.url()).searchParams.get('account_id');
      return route.fulfill({ json: { connections: state.rows.filter((c) => c.account_id === account) } });
    }
    if (req.method() === 'DELETE') {
      const c = state.rows.find((c) => req.url().endsWith(`/${c.id}`))!;
      c.state = 'revoked';
      return route.fulfill({ status: 204 });
    }
    state.creates++;
    expect(new URL(req.url()).pathname).toBe('/api/v1/agent-connections/pairings');
    if (state.fail) return route.fulfill({ status: 503, json: { detail: 'Connection setup unavailable. Try again.' } });
    const body = req.postDataJSON();
    expect(body.list_ids).toEqual([seed().listId]);
    const expires_at = new Date(Date.now() + expiresIn).toISOString();
    const connection: AgentConnection = {
      id: `mock-${state.creates}`,
      account_id: body.account_id,
      label: body.label,
      state: 'waiting',
      capabilities: [],
      last_seen_at: null,
      verified_at: null,
      detail: 'Run the connection command on your computer.',
      expires_at,
    };
    state.rows.push(connection);
    return route.fulfill({ json: { connection, code: 'fixture-single-use-code-not-a-real-secret', expires_at } });
  });
  await page.goto('/#/agents');
  return state;
}

async function createAgent(page: Page, name: string) {
  await page.getByRole('button', { name: 'Add my agent', exact: true }).first().click();
  const dialog = page.getByRole('dialog', { name: 'Add my agent' });
  await dialog.getByLabel('Name', { exact: true }).fill(name);
  await dialog.getByRole('checkbox', { name: 'Personal › Home', exact: true }).check();
  const created = page.waitForResponse((r) => r.request().method() === 'POST' && r.url().endsWith('/accounts'));
  await dialog.getByRole('button', { name: 'Create agent', exact: true }).click();
  const account = await (await created).json();
  await expect(dialog).toBeHidden();
  await expect(page).toHaveURL(new RegExp(`#/agents/${account.handle}$`));
  return account;
}

async function emit(page: Page, account: string) {
  await page.evaluate((account_id) => {
    (window as any).connectionEvents.dispatchEvent(
      new MessageEvent('agent.connection_checked', {
        data: JSON.stringify({
          id: `mock-event-${Date.now()}`,
          type: 'agent.connection_checked',
          at: new Date().toISOString(),
          actor_id: account_id,
          subject_id: account_id,
          item_id: null,
          source: 'api',
          field: null,
          before: null,
          after: { account_id },
          session_ref: null,
        }),
      }),
    );
  }, account);
}

test('embedded 3-step onboarding: least privilege, live SSE check-off, revoke readback, and no polling', async ({ page }) => {
  const state = await fixture(page);
  const account = await createAgent(page, 'Local Test Agent');
  expect(account.role).toBe('guest');
  expect(account.wake).toBe('manual');

  const detail = page.locator('.ag-detail');
  await expect(detail).toContainText('Local Test Agent cannot answer tasks or chat mentions yet');
  await expect(detail.locator('option[value="push"]')).toBeDisabled();

  await detail.getByRole('button', { name: 'Create connection code' }).click();
  await expect(detail.getByText('Waiting for your computer', { exact: true }).first()).toBeVisible();
  await expect(detail.getByLabel('Connection code')).toHaveAttribute('type', 'password');
  await expect(detail).toContainText(`slate-connect connect --url ${BASE_URL}`);
  await expect(detail).not.toContainText('--code');
  expect(await page.evaluate(() => JSON.stringify(localStorage))).not.toContain('fixture-single-use-code');
  expect(page.url()).not.toContain('fixture-single-use-code');

  const c = state.rows.at(-1)!;
  c.state = 'connected';
  c.last_seen_at = new Date().toISOString();
  await emit(page, c.account_id);
  await expect(detail).toContainText('Connected; test not run');

  c.state = 'problem';
  c.detail = 'Agent runtime unavailable. Install it on the agent computer.';
  await emit(page, c.account_id);
  await expect(detail).toContainText('Agent runtime unavailable');

  c.state = 'ready';
  c.verified_at = c.last_seen_at = new Date().toISOString();
  await emit(page, c.account_id);
  await expect(detail.locator('.readiness-pill')).toContainText('Ready');
  await expect(detail.locator('option[value="push"]')).toBeEnabled();

  await detail.getByRole('button', { name: /Manage connections/ }).click();
  await detail.getByRole('button', { name: 'Disconnect', exact: true }).click();
  await detail.getByRole('button', { name: 'Revoke access', exact: true }).click();
  await expect(detail).toContainText('Disconnected');
  await expect(detail).toContainText('does not stop a process');

  const reads = state.reads;
  await page.clock.install();
  await page.clock.fastForward(300_000);
  expect(state.reads).toBe(reads);
});

test('expired code has a new-code remedy and pairing failure retries inline', async ({ page }) => {
  const state = await fixture(page, -1);
  state.fail = true;
  await createAgent(page, 'Retry Test Agent');
  const detail = page.locator('.ag-detail');

  await detail.getByRole('button', { name: 'Create connection code' }).click();
  await expect(detail.getByRole('alert')).toContainText('Connection setup unavailable');

  state.fail = false;
  await detail.getByRole('button', { name: 'Create connection code' }).click();
  await expect(detail).toContainText('Code expired');
  await expect(detail.getByLabel('Connection code')).toHaveCount(0);
  await detail.getByRole('button', { name: 'Create a new code' }).click();
  expect(state.creates).toBe(3);
});

test('limited admin cannot manage connections and hidden presence is unknown', async ({ page }) => {
  const state = await fixture(page);
  await page.route('**/api/v1/me', async (route) => {
    const response = await route.fetch();
    const me = await response.json();
    me.access = { ...me.access, all: false, manage: false, limited: true };
    return route.fulfill({ json: me });
  });
  state.reads = 0;
  await page.reload();
  await expect(page.getByRole('heading', { name: 'Agents', exact: true })).toBeVisible();
  await expect(page.getByRole('button', { name: 'Add my agent' })).toHaveCount(0);
  await expect(page.getByRole('tab', { name: 'Access & Tokens' })).toHaveCount(0);
  await expect(page.locator('.ag-detail')).toContainText('Only workspace admins can pair or manage computer connections.');
  expect(state.reads).toBe(0);
});

test('revocation cannot claim success when readback is forbidden; recover explicitly', async ({ page }) => {
  const state = await fixture(page);
  await createAgent(page, 'Readback Test Agent');
  const detail = page.locator('.ag-detail');

  await detail.getByRole('button', { name: 'Create connection code' }).click();
  await expect(detail).toContainText('Waiting for your computer');
  await detail.getByRole('button', { name: /Manage connections/ }).click();
  await detail.getByRole('button', { name: 'Disconnect', exact: true }).click();
  state.readError = true;
  await detail.getByRole('button', { name: 'Revoke access', exact: true }).click();
  await expect(detail).toContainText('could not be confirmed');
  await expect(detail).not.toContainText('Disconnected');
  state.readError = false;
  await detail.getByRole('button', { name: 'Check again', exact: true }).click();
  await expect(detail).toContainText('Disconnected');
  await expect(detail).not.toContainText('could not be confirmed');
});

test('mobile workspace collapses cleanly below 900px and expires code without polling', async ({ page }) => {
  const state = await fixture(page);
  await page.setViewportSize({ width: 390, height: 844 });
  await createAgent(page, 'Mobile Pairing Agent');

  const detail = page.locator('.ag-detail');
  await expect(detail.getByRole('link', { name: /All agents/ })).toBeVisible();
  await detail.getByRole('button', { name: 'Create connection code' }).click();
  await expect(detail).toContainText('Waiting for your computer');
  expect(await detail.evaluate((el) => el.scrollWidth <= el.clientWidth + 1)).toBe(true);

  const reads = state.reads;
  await page.clock.install();
  await page.clock.fastForward(601_000);
  await expect(detail).toContainText('Code expired');
  await expect(detail.getByLabel('Connection code')).toHaveCount(0);
  expect(state.reads).toBe(reads);
});
