// Access visibility, final removal of guests across devices and sections, and Private preview
// with atomic keep for members and workspace agents.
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

test('Share dialog keeps Who has access visible before invitations at 1440x900 and phone size', async ({
  page,
  browser,
}) => {
  const { section } = await privateSection('Access List Check');
  try {
    const inv = await api<{ id: string; account_id: string }>('POST', '/invitations', {
      section_id: section.id,
      handle: 'sam-layout',
      display_name: 'Sam Layout',
    });
    await api('PUT', '/shares', {
      account_id: inv.account_id,
      scope_kind: 'section',
      scope_id: section.id,
      level: 'edit',
    });

    await page.setViewportSize(LAPTOP);
    await signedIn(page, `/#/section/${section.id}`, { live: true });
    await page.getByRole('button', { name: 'Share & invite', exact: true }).click();
    const dialog = page.getByRole('dialog', { name: 'Share Access List Check' });
    await expect(dialog.locator('.share-who .share-row')).toHaveCount(2);

    // Desktop 1440x900: Who has access has positive height and sits above the invitation panel.
    const desktop = await dialog.evaluate((el) => {
      const who = el.querySelector('.share-who')!.getBoundingClientRect();
      const invPanel = el.querySelector('.invite-panel')!.getBoundingClientRect();
      return { whoHeight: who.height, whoTop: who.top, invTop: invPanel.top };
    });
    expect(desktop.whoHeight).toBeGreaterThan(40);
    expect(desktop.whoTop).toBeLessThan(desktop.invTop);

    // Invitation row displays guest name and date, never raw account_id.
    const invRow = dialog.getByTestId('invite-row').first();
    await expect(invRow).toContainText('Sam Layout');
    await expect(invRow).toContainText('Pending');
    await expect(invRow).not.toContainText(inv.account_id);

    // Pending invitation can be cancelled by itself.
    await invRow.getByRole('button', { name: 'Cancel invitation', exact: true }).click();
    await invRow.getByRole('button', { name: 'Confirm cancel', exact: true }).click();
    await expect(invRow).toContainText('Cancelled');

    // Phone 412x839: Who has access stays visible above invitations with no horizontal overflow.
    const phoneCtx = await browser.newContext({ viewport: PHONE, hasTouch: true, isMobile: true });
    try {
      const phone = await phoneCtx.newPage();
      await signedIn(phone, `/#/section/${section.id}`, { live: true });
      await phone.getByRole('button', { name: 'Share & invite', exact: true }).click();
      const phoneDialog = phone.getByRole('dialog', { name: 'Share Access List Check' });
      await expect(phoneDialog.locator('.share-who .share-row')).toHaveCount(2);
      const mobile = await phoneDialog.evaluate((el) => {
        const who = el.querySelector('.share-who')!.getBoundingClientRect();
        const invPanel = el.querySelector('.invite-panel')!.getBoundingClientRect();
        return {
          whoHeight: who.height,
          whoTop: who.top,
          invTop: invPanel.top,
          overflow: document.documentElement.scrollWidth > window.innerWidth,
        };
      });
      expect(mobile.whoHeight).toBeGreaterThan(40);
      expect(mobile.whoTop).toBeLessThan(mobile.invTop);
      expect(mobile.overflow).toBe(false);
    } finally {
      await phoneCtx.close();
    }
  } finally {
    await api('PATCH', `/sections/${section.id}`, { archived: true }).catch(() => {});
  }
});

test('Remove ends access on all devices for a guest with a password, and re-login shows nothing shared', async ({
  page,
  browser,
}) => {
  test.slow();
  const { section, list } = await privateSection('Private Removal');
  const laptopCtx = await browser.newContext({ viewport: LAPTOP, serviceWorkers: 'block' });
  const phoneCtx = await browser.newContext({ viewport: PHONE, serviceWorkers: 'block', isMobile: true, hasTouch: true });
  try {
    const card = await api<{ id: string }>('POST', '/items', { list_id: list.id, title: 'Private plan' });
    const inv = await api<{ id: string; secret: string; account_id: string }>('POST', '/invitations', {
      section_id: section.id,
      handle: 'sam-pw',
      display_name: 'Sam Password',
    });

    // Device 1 (laptop): accept invitation and set a password.
    const laptop = await laptopCtx.newPage();
    await laptop.goto(`/#/invite?secret=${encodeURIComponent(inv.secret)}`);
    await laptop.locator('input[type="password"]').first().fill('sam-password-1');
    await laptop.getByRole('button', { name: 'Accept invitation & sign in' }).click();
    await expect(laptop.getByLabel('Project home')).toBeVisible();
    await streamLive(laptop);

    // Device 2 (phone): sign in with handle + password.
    const phone = await phoneCtx.newPage();
    await phone.goto('/');
    await phone.getByLabel('Email or handle').fill('sam-pw');
    await phone.getByLabel('Password', { exact: true }).fill('sam-password-1');
    await phone.getByRole('button', { name: 'Sign in', exact: true }).click();
    await expect(phone.getByRole('navigation', { name: 'Lists' }).getByText('Private Removal')).toBeAttached();
    await streamLive(phone);

    // Owner removes Sam Password from the Share dialog.
    await page.setViewportSize(LAPTOP);
    await signedIn(page, `/#/section/${section.id}`, { live: true });
    await page.getByRole('button', { name: 'Share & invite', exact: true }).click();
    const dialog = page.getByRole('dialog', { name: 'Share Private Removal' });
    const row = dialog.locator('.share-row[data-account="sam-pw"]');
    await expect(row).toBeVisible();
    await row.getByRole('button', { name: 'Remove Sam Password' }).click();
    await expect(dialog.locator('.share-remove-confirm')).toContainText('signs them out on all devices');
    await shot(page, '01-share-who-and-remove', { selector: '.share-dialog' });
    await dialog.getByRole('button', { name: 'Confirm remove', exact: true }).click();
    await expect(row).toHaveCount(0);

    // Both devices are signed out.
    await laptop.reload();
    await expect(laptop.getByRole('heading', { name: 'Sign in to Slate' })).toBeVisible();
    await phone.reload();
    await expect(phone.getByRole('heading', { name: 'Sign in to Slate' })).toBeVisible();

    // Guest signs in again with password on laptop and phone: plainly sees nothing is shared.
    await laptop.getByLabel('Email or handle').fill('sam-pw');
    await laptop.getByLabel('Password', { exact: true }).fill('sam-password-1');
    await laptop.getByRole('button', { name: 'Sign in', exact: true }).click();
    await expect(laptop.getByText('Nothing is shared with you any more')).toBeVisible();
    await laptop.goto(`/#/list/${list.id}?task=${card.id}`);
    await expect(laptop.getByText('Nothing is shared with you any more')).toBeVisible();
    await expect(laptop.getByText('Private plan')).toHaveCount(0);

    await phone.getByLabel('Email or handle').fill('sam-pw');
    await phone.getByLabel('Password', { exact: true }).fill('sam-password-1');
    await phone.getByRole('button', { name: 'Sign in', exact: true }).click();
    await expect(phone.getByText('Nothing is shared with you any more')).toBeVisible();
    await shot(phone, '03-removed-guest-phone');
  } finally {
    await laptopCtx.close();
    await phoneCtx.close();
    await api('PATCH', `/sections/${section.id}`, { archived: true }).catch(() => {});
  }
});

test('Removing a guest in two sections names the kept section and preserves access to it', async ({
  page,
  browser,
}) => {
  const first = await privateSection('Project First');
  const second = await privateSection('Project Second');
  const guestCtx = await browser.newContext({ viewport: LAPTOP, serviceWorkers: 'block' });
  try {
    await api('POST', '/items', { list_id: first.list.id, title: 'First task' });
    await api('POST', '/items', { list_id: second.list.id, title: 'Second task' });

    const inv = await api<{ id: string; secret: string; account_id: string }>('POST', '/invitations', {
      section_id: first.section.id,
      handle: 'sam-two',
      display_name: 'Sam Two',
    });
    await api('PUT', '/shares', {
      account_id: inv.account_id,
      scope_kind: 'section',
      scope_id: second.section.id,
      level: 'edit',
    });

    const guest = await guestCtx.newPage();
    await guest.goto(`/#/invite?secret=${encodeURIComponent(inv.secret)}`);
    await guest.getByRole('button', { name: 'Accept invitation & sign in' }).click();
    await expect(guest.getByLabel('Project home')).toBeVisible();
    await streamLive(guest);
    await expect(guest.locator('.nav-section')).toHaveCount(2);

    await page.setViewportSize(LAPTOP);
    await signedIn(page, `/#/section/${first.section.id}`, { live: true });
    await page.getByRole('button', { name: 'Share & invite', exact: true }).click();
    const dialog = page.getByRole('dialog', { name: 'Share Project First' });
    await dialog.locator('.share-row[data-account="sam-two"]').getByRole('button', { name: 'Remove Sam Two' }).click();
    await expect(dialog.locator('.share-remove-confirm')).toContainText('keep access to Project Second');
    await dialog.getByRole('button', { name: 'Confirm remove', exact: true }).click();

    await expect(guest.locator('.nav-section')).toHaveCount(1);
    await expect(guest.locator('.nav-section[data-section="Project Second"]')).toBeVisible();
    await guest.goto(`/#/list/${second.list.id}`);
    await expect(guest.getByText('Second task')).toBeVisible();
  } finally {
    await guestCtx.close();
    await api('PATCH', `/sections/${first.section.id}`, { archived: true }).catch(() => {});
    await api('PATCH', `/sections/${second.section.id}`, { archived: true }).catch(() => {});
  }
});

test('Turning on Private previews affected members and agents, keeps selected, and stays one click when empty', async ({
  page,
}) => {
  const sec = await api<{ id: string }>('POST', '/sections', { name: 'Private Preview', audience: 'work' });
  const emptySec = await api<{ id: string }>('POST', '/sections', { name: 'Empty Private', audience: 'work' });
  try {
    const list = await api<{ id: string }>('POST', '/lists', { section_id: sec.id, name: 'Work' });

    const kept = await api<{ id: string }>('POST', '/accounts', {
      handle: 'kept-agent',
      display_name: 'Kept Agent',
      kind: 'agent',
      role: 'member',
    });
    const keptTok = (await api<{ token: string }>('POST', `/accounts/${kept.id}/tokens`, { scopes: ['write'] })).token;
    const left = await api<{ id: string }>('POST', '/accounts', {
      handle: 'left-agent',
      display_name: 'Left Agent',
      kind: 'agent',
      role: 'member',
    });
    const leftTok = (await api<{ token: string }>('POST', `/accounts/${left.id}/tokens`, { scopes: ['write'] })).token;

    const keptCard = await api<{ id: string }>('POST', '/items', {
      list_id: list.id,
      title: 'Kept agent work',
      assignees: ['kept-agent'],
    });
    const leftCard = await api<{ id: string }>('POST', '/items', {
      list_id: list.id,
      title: 'Left agent work',
      assignees: ['left-agent'],
    });

    await page.setViewportSize(LAPTOP);
    await signedIn(page, `/#/section/${sec.id}`, { live: true });
    await page.getByRole('button', { name: 'Share', exact: true }).first().click();
    const dialog = page.getByRole('dialog', { name: 'Share Private Preview' });

    // Turning on Private lists both agents ticked by default.
    await dialog.getByRole('switch', { name: 'Private' }).click();
    const confirm = dialog.locator('.share-private-confirm');
    await expect(confirm).toBeVisible();
    const keptBox = confirm.getByLabel(/Kept Agent/);
    const leftBox = confirm.getByLabel(/Left Agent/);
    await expect(keptBox).toBeChecked();
    await expect(leftBox).toBeChecked();
    await shot(page, '02-private-keep-preview', { selector: '.share-dialog' });

    // Untick Left Agent, keep Kept Agent, and apply in one click.
    await leftBox.uncheck();
    await confirm.getByRole('button', { name: 'Make private', exact: true }).click();
    await expect(confirm).toBeHidden();
    await expect(dialog.getByRole('switch', { name: 'Private' })).toBeChecked();
    await expect(dialog.locator('.share-row[data-account="kept-agent"]')).toBeVisible();
    await expect(dialog.locator('.share-row[data-account="left-agent"]')).toHaveCount(0);

    // Kept agent is still offered its card; left-out agent is not.
    const offerKept = await api<{ lease: { item_id: string } | null }>(
      'POST',
      '/work/next',
      { item_id: keptCard.id, kinds: ['task'] },
      keptTok,
    );
    expect(offerKept.lease?.item_id).toBe(keptCard.id);
    const offerLeft = await api<{ lease: { item_id: string } | null }>(
      'POST',
      '/work/next',
      { item_id: leftCard.id, kinds: ['task'] },
      leftTok,
    );
    expect(offerLeft.lease).toBeNull();

    // Turning on Private with nobody affected stays one click.
    await dialog.getByRole('button', { name: 'Close' }).click();
    await page.goto(`/#/section/${emptySec.id}`);
    await page.getByRole('button', { name: 'Share', exact: true }).first().click();
    const emptyDialog = page.getByRole('dialog', { name: 'Share Empty Private' });
    await emptyDialog.getByRole('switch', { name: 'Private' }).click();
    await expect(emptyDialog.locator('.share-private-confirm')).toHaveCount(0);
    await expect(emptyDialog.getByRole('switch', { name: 'Private' })).toBeChecked();
  } finally {
    await api('PATCH', `/sections/${sec.id}`, { archived: true }).catch(() => {});
    await api('PATCH', `/sections/${emptySec.id}`, { archived: true }).catch(() => {});
  }
});
