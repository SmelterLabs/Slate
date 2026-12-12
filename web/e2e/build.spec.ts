import { expect, test } from '@playwright/test';
import { signIn } from './support';

test('the sidebar shows the running version and links an admin to updates', async ({ page, request }) => {
  const response = await request.get('/healthz');
  expect(response.ok()).toBe(true);
  const { rev, version, commit, commits_ahead: ahead } = await response.json();
  expect(rev).toMatch(/^(\d+|dev)$/);
  expect(version).toMatch(/^v?\d+\.\d+\.\d+/);
  if (ahead !== null) {
    expect(Number.isInteger(ahead)).toBe(true);
    expect(ahead).toBeGreaterThanOrEqual(0);
  }
  const release = `v${version.replace(/^v/, '')}`;
  const label = ahead ? `${release}+${ahead}` : release;
  const full = ahead && commit ? `${label} · ${commit}` : label;
  await signIn(page);
  await page.goto('/#/home');
  const badge = page.locator('.nav-brand .brand-rev');
  await expect(badge).toHaveText(label);
  await expect(badge).toHaveAttribute('title', `Slate ${full} — click for version & updates`);
  await expect(badge).toHaveAttribute('href', '#/settings/updates');
});
