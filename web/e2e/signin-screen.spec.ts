import { expect, test } from '@playwright/test';
import { signedIn } from './support';

test('unauthenticated sign-in has one main landmark, Show/Hide toggle, collapsed guest help, and mobile fit', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto('/');

  await expect(page.locator('main')).toHaveCount(1);
  await expect(page.getByRole('heading', { name: 'Slate' })).toBeVisible();
  await expect(page.getByText(/Paste your Slate token once/)).toBeVisible();

  const tokenInput = page.getByLabel('Token', { exact: true });
  await expect(tokenInput).toHaveAttribute('type', 'password');
  await tokenInput.fill('slate_demo_secret');

  const toggle = page.getByRole('button', { name: 'Show token' });
  await expect(toggle).toHaveAttribute('aria-pressed', 'false');
  await toggle.click();
  await expect(tokenInput).toHaveAttribute('type', 'text');
  await expect(page.getByRole('button', { name: 'Hide token' })).toHaveAttribute('aria-pressed', 'true');

  const disclosure = page.locator('details.token-guest-help');
  await expect(disclosure).not.toHaveAttribute('open', '');
  await page.getByText('Signing in as a project guest?').click();
  await expect(disclosure).toHaveAttribute('open', '');

  const noOverflow = await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth);
  expect(noOverflow).toBe(true);

  const cardPadding = await page.locator('.token-card').evaluate((el) => parseFloat(getComputedStyle(el).paddingTop));
  expect(cardPadding).toBeGreaterThanOrEqual(16);
});

test('sign-in classifies network failure, 502, 503, and 401 with distinct alerts and aria bindings', async ({ page }) => {
  await page.goto('/');
  const tokenInput = page.getByLabel('Token', { exact: true });
  const signInBtn = page.getByRole('button', { name: 'Sign in' });
  const alert = page.getByRole('alert');

  const outcomes: string[] = [];
  const modes: Array<'abort' | 502 | 503 | 401> = ['abort', 502, 503, 401];

  for (const mode of modes) {
    await page.unroute('**/api/v1/me');
    await page.route('**/api/v1/me', (route) => {
      if (mode === 'abort') return route.abort('failed');
      return route.fulfill({
        status: mode,
        contentType: 'application/json',
        body: JSON.stringify({ detail: `status ${mode}` }),
      });
    });

    await tokenInput.fill('slate_test_token_value');
    await signInBtn.click();

    await expect(alert).toBeVisible();
    await expect(tokenInput).toHaveAttribute('aria-invalid', 'true');
    const describedBy = await tokenInput.getAttribute('aria-describedby');
    expect(describedBy).toBeTruthy();
    await expect(alert).toHaveAttribute('id', describedBy!);

    outcomes.push((await alert.textContent()) ?? '');
  }

  expect(new Set(outcomes).size).toBe(4);
  expect(outcomes[0]).toMatch(/connection|offline|reach Slate/i);
  expect(outcomes[1]).toContain('502');
  expect(outcomes[2]).toContain('503');
  expect(outcomes[3]).toContain('Slate did not accept that token');
});

test('guest acceptance shows signed-in callout and Cancel exits without a full page reload', async ({ page }) => {
  await signedIn(page, '/#/home', { ready: true });

  await page.evaluate(() => {
    (window as unknown as { __noReloadMarker?: string }).__noReloadMarker = 'alive';
    location.hash = '#/invite?secret=synthetic-cancel-check';
  });

  await expect(page.locator('.token-callout[role="alert"]')).toContainText('You are already signed in on this browser.');
  await page.getByRole('button', { name: 'Cancel', exact: true }).click();

  await expect(page.locator('.token-card')).toHaveCount(0);
  const marker = await page.evaluate(() => (window as unknown as { __noReloadMarker?: string }).__noReloadMarker);
  expect(marker).toBe('alive');
});
