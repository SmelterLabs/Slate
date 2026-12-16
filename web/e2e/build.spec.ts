import { expect, test } from '@playwright/test';
import { signIn } from './support';

test('Settings → Updates shows the running build revision and keeps the sidebar brand clean', async ({ page, request }) => {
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
  await expect(page.locator('.nav-brand .brand-rev')).toHaveCount(0);
  await page.goto('/#/settings/updates');
  const revEl = page.locator('[data-build-rev]');
  await expect(revEl).toContainText(`Slate ${full}`);
});
