// Partner level for a single private project: owner invites Partner, changes Guest <-> Partner,
// Partner sees Share & invite (without Private toggle, workspace agents, or Partner controls),
// invites and removes guests in that project only, Guest sees 30-day expiry and no Share button,
// and Owner removal of Partner keeps Partner-invited guests by default (opt-in checkbox).
import path from 'node:path';
import fs from 'node:fs';
import { expect, test } from '@playwright/test';
import { api, signedIn, streamLive } from './support';

const LAPTOP = { width: 1440, height: 900 };
const PHONE = { width: 412, height: 839 };

async function privateSection(name: string) {
  const section = await api<{ id: string; name: string }>('POST', '/sections', {
    name,
    audience: 'work',
  });
  await api('PATCH', `/sections/${section.id}`, { private: true });
  const list = await api<{ id: string; name: string }>('POST', '/lists', {
    section_id: section.id,
    name: 'Tasks',
  });
  return { section, list };
}

function proofDir(): string | null {
  const dir = process.env.SLATE_SHOTS;
  if (!dir) return null;
  fs.mkdirSync(dir, { recursive: true });
  return dir;
}

test('Partner lifecycle on laptop and phone: owner, partner, and guest views', async ({
  page,
  browser,
}) => {
  test.slow();
  const { section, list } = await privateSection('Project Atlas');
  const { section: hiddenSection } = await privateSection('Private Vault');
  const wsAgent = await api<{ id: string }>('POST', '/accounts', {
    handle: `ws-agent-${Date.now().toString(36).slice(-4)}`,
    display_name: 'Workspace Bot',
    kind: 'agent',
    role: 'member',
  });
  await api('PUT', '/shares', {
    account_id: wsAgent.id,
    scope_kind: 'section',
    scope_id: section.id,
    level: 'edit',
  });
  await api('POST', '/items', {
    list_id: list.id,
    title: 'Finalize launch checklist',
  });

  const partnerCtx = await browser.newContext({ viewport: LAPTOP, serviceWorkers: 'block' });
  const partnerPhoneCtx = await browser.newContext({
    viewport: PHONE,
    serviceWorkers: 'block',
    isMobile: true,
    hasTouch: true,
  });
  const guestCtx = await browser.newContext({ viewport: LAPTOP, serviceWorkers: 'block' });
  const guestPhoneCtx = await browser.newContext({
    viewport: PHONE,
    serviceWorkers: 'block',
    isMobile: true,
    hasTouch: true,
  });

  const suffix = Date.now().toString(36).slice(-4);
  const samHandle = `sam-${suffix}`;
  const leeHandle = `lee-${suffix}`;

  try {
    // 1. Owner opens Share & invite on Project Atlas and invites Sam as Partner.
    await page.setViewportSize(LAPTOP);
    await signedIn(page, `/#/section/${section.id}`, { live: true });
    await page.getByRole('button', { name: 'Share & invite', exact: true }).click();
    const ownerDialog = page.getByRole('dialog', { name: 'Share Project Atlas' });
    await expect(ownerDialog.getByRole('switch', { name: 'Private' })).toBeVisible();

    await ownerDialog.getByRole('radio', { name: 'Partner (no end date)' }).click();
    await expect(ownerDialog.locator('[data-invite-summary]')).toContainText('no end date');
    await ownerDialog.getByLabel('Partner name').fill('Sam Partner');
    await ownerDialog.getByLabel('Partner handle').fill(samHandle);
    await ownerDialog.getByRole('button', { name: 'Create invitation link' }).click();
    const samLink = await ownerDialog.getByLabel('Invitation link').inputValue();
    expect(samLink).toContain('#/invite?secret=');

    // 2. Partner (Sam) opens invite link -> sees Partner copy (renews while used) and accepts.
    const samPage = await partnerCtx.newPage();
    await samPage.goto(samLink);
    await expect(samPage.getByTestId('invite-card')).toContainText('as a partner');
    await expect(samPage.getByTestId('invite-card')).toContainText('renews automatically');
    await samPage.getByRole('button', { name: 'Accept invitation & sign in' }).click();
    await expect(samPage.getByTestId('guest-first-page')).toBeVisible();
    await streamLive(samPage);

    // Partner sees no "Access ends", no Private Vault, no Repeating/Agents, and HAS Share & invite.
    await expect(samPage.locator('.me-ends')).toHaveCount(0);
    await expect(samPage.locator('.nav')).not.toContainText('Private Vault');
    await expect(samPage.locator('.nav')).not.toContainText('Repeating');
    await expect(samPage.locator('.nav')).not.toContainText('Agents');

    // Partner opens Share & invite, sees no Private toggle, no workspace agent, and invites Lee.
    await samPage.getByTestId('guest-first-page').getByRole('button', { name: 'Share & invite' }).click();
    const partnerDialog = samPage.getByRole('dialog', { name: 'Share Project Atlas' });
    await expect(partnerDialog.getByTestId('partner-scope-note')).toBeVisible();
    await expect(partnerDialog.getByRole('switch', { name: 'Private' })).toHaveCount(0);
    await expect(partnerDialog.getByRole('radio', { name: 'Partner (no end date)' })).toHaveCount(0);
    await expect(partnerDialog).not.toContainText('Workspace Bot');
    // Owner row is read-only for partner (no Remove button for Alex).
    await expect(partnerDialog.locator('[data-account="alex"] button')).toHaveCount(0);

    await partnerDialog.getByLabel('Guest name').fill('Lee Guest');
    await partnerDialog.getByLabel('Guest handle').fill(leeHandle);
    await partnerDialog.getByRole('button', { name: 'Create invitation link' }).click();
    const leeLink = await partnerDialog.getByLabel('Invitation link').inputValue();
    expect(leeLink).toContain('#/invite?secret=');

    // 3. Guest (Lee) accepts Sam's invitation -> sees inviter Sam, 30-day access, no Share button.
    const leePage = await guestCtx.newPage();
    await leePage.goto(leeLink);
    await expect(leePage.getByTestId('invite-card')).toContainText('Sam Partner invited you to Project Atlas');
    await expect(leePage.getByTestId('invite-card')).toContainText('30 days');
    await leePage.getByRole('button', { name: 'Accept invitation & sign in' }).click();
    await expect(leePage.getByTestId('guest-first-page')).toBeVisible();
    await streamLive(leePage);
    await expect(leePage.locator('.me-ends')).toContainText('Access ends');
    await expect(leePage.getByRole('button', { name: 'Share & invite' })).toHaveCount(0);
    await expect(leePage.getByRole('button', { name: 'Share', exact: true })).toHaveCount(0);
    await expect(leePage.locator('.nav')).not.toContainText('Private Vault');

    // Guest phone check (412x839): clean layout, no overflow, no Share button.
    const leeDeviceLink = await leePage.evaluate(async () => {
      const r = await fetch('/api/v1/me/device-link', {
        method: 'POST',
        headers: { 'X-Slate-Client': 'browser' },
      });
      const data = await r.json();
      return `${location.origin}${location.pathname}#/invite?secret=${encodeURIComponent(data.secret)}`;
    });
    const leePhone = await guestPhoneCtx.newPage();
    await leePhone.goto(leeDeviceLink);
    await leePhone.getByRole('button', { name: 'Sign in on this device' }).click();
    await expect(leePhone.getByTestId('guest-first-page')).toBeVisible();
    expect(
      await leePhone.evaluate(() => document.documentElement.scrollWidth > window.innerWidth),
    ).toBe(false);
    await expect(leePhone.getByRole('button', { name: 'Share & invite' })).toHaveCount(0);

    // 4. Partner's Share dialog now shows Lee as removable guest (laptop + screenshot).
    await expect(partnerDialog.locator(`[data-account="${leeHandle}"]`)).toBeVisible();
    await expect(
      partnerDialog.locator(`[data-account="${leeHandle}"]`).getByRole('button', { name: /Remove/ }),
    ).toBeVisible();
    // Once Lee has joined, Partner cannot reissue a sign-in link for Lee.
    const leeInviteRow = partnerDialog.getByTestId('invite-row').filter({ hasText: 'Lee Guest' });
    await expect(leeInviteRow).toBeVisible();
    await expect(leeInviteRow.getByRole('button', { name: /Copy a (new )?link/ })).toHaveCount(0);
    // Screenshot 2: Partner view of Share dialog (laptop).
    const pDir = proofDir();
    if (pDir) {
      await partnerDialog.screenshot({ path: path.join(pDir, '02-partner-share-dialog.png') });
    }

    // Partner phone check (412x839): zero overflow, Who has access above invitations.
    const samDeviceLink = await samPage.evaluate(async () => {
      const r = await fetch('/api/v1/me/device-link', {
        method: 'POST',
        headers: { 'X-Slate-Client': 'browser' },
      });
      const data = await r.json();
      return `${location.origin}${location.pathname}#/invite?secret=${encodeURIComponent(data.secret)}`;
    });
    const samPhone = await partnerPhoneCtx.newPage();
    await samPhone.goto(samDeviceLink);
    await samPhone.getByRole('button', { name: 'Sign in on this device' }).click();
    await expect(samPhone.getByTestId('guest-first-page')).toBeVisible();
    await samPhone.getByTestId('guest-first-page').getByRole('button', { name: 'Share & invite' }).click();
    const partnerPhoneDialog = samPhone.getByRole('dialog', { name: 'Share Project Atlas' });
    await expect(partnerPhoneDialog.locator(`[data-account="${leeHandle}"]`)).toBeVisible();
    const phoneMetrics = await partnerPhoneDialog.evaluate((el) => {
      const who = el.querySelector('.share-who')!.getBoundingClientRect();
      const inv = el.querySelector('.invite-panel')!.getBoundingClientRect();
      return {
        whoHeight: who.height,
        whoTop: who.top,
        invTop: inv.top,
        overflow: document.documentElement.scrollWidth > window.innerWidth,
      };
    });
    expect(phoneMetrics.whoHeight).toBeGreaterThan(40);
    expect(phoneMetrics.whoTop).toBeLessThan(phoneMetrics.invTop);
    expect(phoneMetrics.overflow).toBe(false);

    // 5. Owner sees Sam (Partner, no end date) and Lee (Guest · invited by Sam Partner).
    const samRow = ownerDialog.locator(`[data-account="${samHandle}"]`);
    const leeRow = ownerDialog.locator(`[data-account="${leeHandle}"]`);
    await expect(samRow).toContainText('Partner · no end date');
    await expect(leeRow).toContainText('Guest · invited by Sam Partner');
    await expect(ownerDialog.getByTestId('invite-row').filter({ hasText: 'Lee Guest' })).toContainText(
      'invited by Sam Partner',
    );
    // Screenshot 1: Owner Share dialog showing Partner + Guest invited by Partner + Partner invite toggle.
    if (pDir) {
      await ownerDialog.evaluate((el) => {
        el.scrollTop = 0;
      });
      await ownerDialog.screenshot({ path: path.join(pDir, '01-owner-share-partner.png') });
    }

    // Owner changes Sam from Partner -> Can edit -> Partner right in the dropdown.
    const samLevelSelect = samRow.getByLabel('Level for Sam Partner');
    await expect(samLevelSelect).toHaveValue('partner');
    await samLevelSelect.selectOption('edit');
    await expect(samLevelSelect).toHaveValue('edit');
    await samLevelSelect.selectOption('partner');
    await expect(samLevelSelect).toHaveValue('partner');

    // Owner clicks Remove on Sam -> sees unchecked checkbox to optionally remove Lee (keep by default).
    await samRow.getByRole('button', { name: 'Remove Sam Partner' }).click();
    const confirmBox = samRow.getByRole('alertdialog', { name: 'Confirm remove Sam Partner' });
    const removeGuestsCheck = confirmBox.getByRole('checkbox');
    await expect(removeGuestsCheck).toBeVisible();
    await expect(removeGuestsCheck).not.toBeChecked();
    await expect(confirmBox).toContainText('Lee Guest');
    await expect(confirmBox).toContainText('By default, guests Sam Partner invited keep their access');
    // Screenshot 3: Owner removing Partner with keep-by-default invited-guests option.
    if (pDir) {
      await ownerDialog.screenshot({ path: path.join(pDir, '03-owner-remove-partner-keep-guests.png') });
    }

    // Confirm remove with checkbox unchecked -> Sam is signed out, Lee keeps access!
    await confirmBox.getByRole('button', { name: 'Confirm remove', exact: true }).click();
    await expect(samRow).toHaveCount(0);
    await expect(leeRow).toBeVisible();

    // Verify Sam's sessions are ended immediately, while Lee still sees Project Atlas.
    const samMeStatus = await samPage.evaluate(async () => (await fetch('/api/v1/me')).status);
    expect(samMeStatus).toBe(401);
    const leeMeStatus = await leePage.evaluate(async () => (await fetch('/api/v1/me')).status);
    expect(leeMeStatus).toBe(200);
  } finally {
    await partnerCtx.close();
    await partnerPhoneCtx.close();
    await guestCtx.close();
    await guestPhoneCtx.close();
    await api('PATCH', `/sections/${section.id}`, { archived: true }).catch(() => {});
    await api('PATCH', `/sections/${hiddenSection.id}`, { archived: true }).catch(() => {});
  }
});
