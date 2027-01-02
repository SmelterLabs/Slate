// Plain-word invitations, gated preview, used-link recovery, Share dialog auto-handle, and
// guest self-service second-device links (laptop + phone).
import { expect, test } from '@playwright/test';
import { api, screenshots, signedIn, streamLive } from './support';

const shot = screenshots('SLATE_SHOTS');

const LAPTOP = { width: 1440, height: 900 };
const PHONE = { width: 412, height: 839 };

async function privateSection(name: string) {
  const section = await api<{ id: string; name: string }>('POST', '/sections', { name, audience: 'work' });
  await api('PATCH', `/sections/${section.id}`, { private: true });
  const list = await api<{ id: string; name: string }>('POST', '/lists', { section_id: section.id, name: 'Tasks' });
  return { section, list };
}

test('Share form auto-fills handle and plain-word invite names inviter, project, sign-in name, and password benefit', async ({
  page,
  browser,
}) => {
  const { section } = await privateSection('Kitchen Remodel');
  try {
    await page.setViewportSize(LAPTOP);
    await signedIn(page, `/#/section/${section.id}`, { live: true });
    await page.getByRole('button', { name: 'Share & invite', exact: true }).click();
    const dialog = page.getByRole('dialog', { name: 'Share Kitchen Remodel' });

    // Concise one-line summary of guest visibility and 30-day session end.
    const summary = dialog.locator('[data-invite-summary]');
    await expect(summary).toContainText('Kitchen Remodel');
    await expect(summary).toContainText('30 days');

    // Auto-fill Guest handle from Guest name, while remaining editable.
    await dialog.getByLabel('Guest name').fill('Sam Example');
    await expect(dialog.getByLabel('Guest handle')).toHaveValue('sam-example');
    await dialog.getByLabel('Guest handle').fill('sam-kitchen');
    await dialog.getByLabel('Guest name').fill('Sam Kitchen');
    await expect(dialog.getByLabel('Guest handle')).toHaveValue('sam-kitchen');

    await shot(page, '07-share-invite-form', { selector: '[role="dialog"]' });

    await dialog.getByRole('button', { name: 'Create invitation link' }).click();
    const inviteLink = await dialog.getByLabel('Invitation link').inputValue();
    expect(inviteLink).toContain('#/invite?secret=');

    // Guest opens the link on a laptop: sees inviter, project, sign-in name, and why a password matters.
    const guestCtx = await browser.newContext({ viewport: LAPTOP });
    const guest = await guestCtx.newPage();
    try {
      await guest.goto(inviteLink);
      const card = guest.getByTestId('invite-card');
      await expect(card.getByRole('heading', { level: 1 })).toHaveText('Alex invited you to Kitchen Remodel');
      await expect(card).toContainText('Kitchen Remodel');
      await expect(card).toContainText('@sam-kitchen');
      await expect(card).toContainText(/phone or another computer/i);
      await expect(card).toContainText(/new link for each device/i);
      await expect(card).not.toContainText(/HttpOnly/i);
      await shot(guest, '08-invite-plain-words', { selector: '[data-testid="invite-card"]' });

      // Check phone size too: fits cleanly with no horizontal overflow, and accepts without a password.
      await guest.setViewportSize(PHONE);
      const overflow = await guest.evaluate(() => document.documentElement.scrollWidth > window.innerWidth + 1);
      expect(overflow).toBe(false);
      await card.getByRole('button', { name: 'Accept invitation & sign in' }).click();
      await streamLive(guest);
      await expect(guest.getByLabel('Project home')).toBeVisible();
    } finally {
      await guestCtx.close();
    }

    // Opening the now-used link reveals no names, offers "Already joined? Sign in" first, and opening
    // a new valid link in the same tab clears the old error.
    const freshInv = await api<{ secret: string }>('POST', '/invitations', {
      section_id: section.id,
      handle: 'sam-second',
      display_name: 'Sam Second',
    });
    const secondCtx = await browser.newContext({ viewport: LAPTOP });
    const second = await secondCtx.newPage();
    try {
      await second.goto(inviteLink);
      const card = second.getByTestId('invite-card');
      await expect(card.getByRole('heading', { level: 1 })).toContainText("can't be used");
      await expect(card).not.toContainText('Alex');
      await expect(card).not.toContainText('Kitchen Remodel');
      await expect(card).not.toContainText('sam-kitchen');
      await expect(card.getByRole('button', { name: 'Already joined? Sign in' })).toBeVisible();
      await expect(card).toContainText(/Settings.*Account/i);
      await shot(second, '09-used-link-recovery', { selector: '[data-testid="invite-card"]' });

      // Opening a new valid link in the same tab clears the old error cleanly.
      await second.goto(`/#/invite?secret=${encodeURIComponent(freshInv.secret)}`);
      await expect(card.getByRole('heading', { level: 1 })).toHaveText('Alex invited you to Kitchen Remodel');
      await expect(card).toContainText('@sam-second');
      await expect(card.getByRole('alert')).toHaveCount(0);

      // Clicking "Already joined? Sign in" on a used link goes directly to the sign-in screen.
      await second.goto(inviteLink);
      await card.getByRole('button', { name: 'Already joined? Sign in' }).click();
      await expect(second.getByTestId('signin-card')).toBeVisible();
    } finally {
      await secondCtx.close();
    }
  } finally {
    await api('PATCH', `/sections/${section.id}`, { archived: true }).catch(() => {});
  }
});

test('signed-in guest creates a second-device link in Settings and removal kills both devices and unused links', async ({
  page,
  browser,
}) => {
  const { section } = await privateSection('Device Handoff');
  const inv = await api<{ secret: string; account_id: string }>('POST', '/invitations', {
    section_id: section.id,
    handle: 'sam-devices',
    display_name: 'Sam Devices',
  });

  // Device 1 (laptop): guest joins without a password, then makes a second-device link in Settings.
  const laptopCtx = await browser.newContext({ viewport: LAPTOP });
  const laptop = await laptopCtx.newPage();
  const phoneCtx = await browser.newContext({ viewport: PHONE, hasTouch: true, isMobile: true });
  const phone = await phoneCtx.newPage();
  try {
    await laptop.goto(`/#/invite?secret=${encodeURIComponent(inv.secret)}`);
    await laptop.getByRole('button', { name: 'Accept invitation & sign in' }).click();
    await streamLive(laptop);

    await laptop.goto('/#/settings/account');
    const createBtn = laptop.getByRole('button', { name: 'Create a link for another device' });
    await expect(createBtn).toBeVisible();
    await createBtn.click();
    const link1 = await laptop.getByLabel('Second-device sign-in link').inputValue();
    expect(link1).toContain('#/invite?secret=');

    // Device 2 (phone): opens the self-issued link and signs in to the same project.
    await phone.goto(link1);
    const card = phone.getByTestId('invite-card');
    await expect(card.getByRole('heading', { level: 1 })).toHaveText('Sign in on this device');
    await expect(card).toContainText('@sam-devices');
    await card.getByRole('button', { name: 'Sign in on this device' }).tap();
    await streamLive(phone);
    await expect(phone.getByLabel('Project home')).toBeVisible();

    // Create a second unused device link before the owner removes Sam.
    await createBtn.click();
    const unusedLink = await laptop.getByLabel('Second-device sign-in link').inputValue();

    // Owner removes Sam from the section.
    await page.setViewportSize(LAPTOP);
    await signedIn(page, `/#/section/${section.id}`, { live: true });
    await page.getByRole('button', { name: 'Share & invite', exact: true }).click();
    const dialog = page.getByRole('dialog', { name: 'Share Device Handoff' });
    const samRow = dialog.locator('.share-who .share-row', { hasText: 'Sam Devices' });
    await samRow.getByRole('button', { name: 'Remove' }).click();
    await samRow.getByRole('button', { name: 'Confirm remove' }).click();
    await expect(samRow).toHaveCount(0);

    // Both devices lose access immediately.
    await expect
      .poll(async () => (await laptop.request.get('/api/v1/me')).status())
      .toBe(401);
    await expect
      .poll(async () => (await phone.request.get('/api/v1/me')).status())
      .toBe(401);

    // Unused second-device link is dead and reveals nothing.
    const thirdCtx = await browser.newContext({ viewport: LAPTOP });
    const third = await thirdCtx.newPage();
    try {
      await third.goto(unusedLink);
      const deadCard = third.getByTestId('invite-card');
      await expect(deadCard.getByRole('heading', { level: 1 })).toContainText("can't be used");
      await expect(deadCard).not.toContainText('Sam Devices');
      await expect(deadCard).not.toContainText('sam-devices');
    } finally {
      await thirdCtx.close();
    }
  } finally {
    await laptopCtx.close();
    await phoneCtx.close();
    await api('PATCH', `/sections/${section.id}`, { archived: true }).catch(() => {});
  }
});

test('legacy #/invite/<secret> link previews, scrubs the URL fragment, and signs the guest in', async ({
  browser,
}) => {
  const { section } = await privateSection('Legacy Email Link');
  const inv = await api<{ secret: string }>('POST', '/invitations', {
    section_id: section.id,
    handle: 'sam-email-link',
    display_name: 'Sam Email',
  });
  const guestCtx = await browser.newContext({ viewport: LAPTOP });
  const guest = await guestCtx.newPage();
  try {
    await guest.goto(`/#/invite/${encodeURIComponent(inv.secret)}`);
    const card = guest.getByTestId('invite-card');
    await expect(card.getByRole('heading', { level: 1 })).toHaveText('Alex invited you to Legacy Email Link');
    await expect(card).toContainText('@sam-email-link');
    expect(await guest.evaluate(() => location.hash)).toBe('#/home');
    await card.getByRole('button', { name: 'Accept invitation & sign in' }).click();
    await streamLive(guest);
    await expect(guest.getByLabel('Project home')).toBeVisible();
  } finally {
    await guestCtx.close();
    await api('PATCH', `/sections/${section.id}`, { archived: true }).catch(() => {});
  }
});
