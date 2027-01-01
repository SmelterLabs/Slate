// Step 5: Tell the owner when a workspace agent's answer is hidden from guests, warn in the
// composer before writing to a guest, share one answer (text + files) under the sharer's name,
// and undo cleanly live without revealing any agent identity or hidden-state hint to guests.
import { expect, test } from '@playwright/test';
import { api, signIn, signedIn, streamLive } from './support';

const SHOT_DIR = process.env.SLATE_SHOT_DIR || '';
const PNG_1X1_B64 =
  'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+ip1sAAAAASUVORK5CYII=';

test('owner sees hidden notice and composer warning, shares one answer with files, and undoes live', async ({
  page,
  browser,
}) => {
  test.slow();
  const suffix = Date.now();
  const sec = await api<{ id: string }>('POST', '/sections', {
    name: `Kitchen quote ${suffix}`,
    audience: 'work',
  });
  const guestCtx = await browser.newContext({ viewport: { width: 1440, height: 900 } });
  try {
    await api('PATCH', `/sections/${sec.id}`, { private: true });
    const list = await api<{ id: string }>('POST', '/lists', {
      section_id: sec.id,
      name: 'Tasks',
    });

    // Create a workspace agent and share it into the project.
    const wsAgent = await api<{ id: string; handle: string }>('POST', '/accounts', {
      handle: `my-agent-${suffix}`,
      display_name: 'My Agent',
      kind: 'agent',
      role: 'member',
    });
    const agentTok = await api<{ token: string }>('POST', `/accounts/${wsAgent.id}/tokens`, {
      scopes: ['write'],
    });
    await api('PUT', '/shares', {
      account_id: wsAgent.id,
      scope_kind: 'section',
      scope_id: sec.id,
      level: 'edit',
    });

    // Create Sam as the single guest shared on the project.
    const sam = await api<{ id: string; handle: string }>('POST', '/accounts', {
      handle: `sam-${suffix}`,
      display_name: 'Sam',
      kind: 'person',
      role: 'guest',
    });
    await api('PUT', '/shares', {
      account_id: sam.id,
      scope_kind: 'section',
      scope_id: sec.id,
      level: 'edit',
    });
    const samTok = await api<{ token: string }>('POST', `/accounts/${sam.id}/tokens`, {
      scopes: ['write'],
    });

    // Create a card and have My Agent post two answers (the newest with a pasted image).
    const card = await api<{ id: string }>('POST', '/items', {
      list_id: list.id,
      title: 'Cabinet estimate',
      assignees: [wsAgent.handle],
    });
    const firstNote = await api<{ id: string }>(
      'POST',
      `/items/${card.id}/comments`,
      { body_md: 'Internal margin check: keep 18% buffer.' },
      agentTok.token,
    );
    const draftAnswer = await api<{ id: string }>(
      'POST',
      `/items/${card.id}/comments`,
      {
        body_md: `Updated cabinet draft: matte oak finish, 6-week lead time.\n![cabinet-sketch](data:image/png;base64,${PNG_1X1_B64})`,
      },
      agentTok.token,
    );

    // Guest signs in and opens the card at 1440x900 (live SSE).
    const guest = await guestCtx.newPage();
    await signIn(guest, samTok.token);
    await guest.goto(`/#/section/${sec.id}?task=${card.id}`);
    await streamLive(guest);
    const guestModal = guest.getByRole('dialog');
    await expect(guestModal).toBeVisible();

    // BEFORE sharing: guest sees neither agent answer, no file, and zero hint anything is hidden.
    await expect(guestModal).not.toContainText('matte oak finish');
    await expect(guestModal).not.toContainText('Internal margin check');
    await expect(guestModal).not.toContainText('My Agent');
    await expect(guestModal.locator('[data-guest-hidden]')).toHaveCount(0);
    await expect(guestModal.locator('[data-guest-shared]')).toHaveCount(0);
    await expect(guestModal.locator('[data-composer-hidden-warn]')).toHaveCount(0);

    // OWNER opens the card at 1440x900.
    await page.setViewportSize({ width: 1440, height: 900 });
    await signedIn(page, `/#/section/${sec.id}?task=${card.id}`, { live: true });
    const ownerModal = page.getByRole('dialog');
    await expect(ownerModal).toBeVisible();

    // Both agent answers show "Guests can't see this" and "Share with Sam".
    const draftBanner = ownerModal.locator(`[data-guest-hidden="${draftAnswer.id}"]`);
    await expect(draftBanner).toBeVisible();
    await expect(draftBanner).toContainText("Guests can't see this");
    await expect(draftBanner.getByRole('button', { name: 'Share with Sam' })).toBeVisible();

    // Typing to Sam in the composer triggers the pre-send warning with the same Share button.
    const box = ownerModal.getByLabel('Add comment');
    await box.fill(`@sam-${suffix} Please check the cabinet draft above.`);
    const warn = ownerModal.locator('[data-composer-hidden-warn]');
    await expect(warn).toBeVisible();
    await expect(warn).toContainText("Sam can't see the latest answer above.");
    await expect(warn.getByRole('button', { name: 'Share with Sam' })).toBeVisible();

    if (SHOT_DIR) {
      await ownerModal.screenshot({ path: `${SHOT_DIR}/13-owner-hidden-and-composer-warn.png` });
    }

    // Owner clicks Share with Sam right from the composer warning.
    await warn.getByRole('button', { name: 'Share with Sam' }).click();
    await expect(warn).toHaveCount(0);
    const sharedBanner = ownerModal.locator(`[data-guest-shared="${draftAnswer.id}"]`);
    await expect(sharedBanner).toBeVisible();
    await expect(sharedBanner).toContainText('Shared with Sam');
    await expect(sharedBanner.getByRole('button', { name: 'Undo' })).toBeVisible();
    // The other agent note stays hidden.
    await expect(ownerModal.locator(`[data-guest-hidden="${firstNote.id}"]`)).toBeVisible();

    // LIVE on guest's open card: the shared answer appears under Alex's name with its image,
    // with NO trace of My Agent, NO hint it was shared/hidden, and the other answer still hidden.
    const guestComment = guestModal.locator(`[data-comment="${draftAnswer.id}"]`);
    await expect(guestComment).toBeVisible();
    await expect(guestComment).toContainText('Alex');
    await expect(guestComment).toContainText('matte oak finish');
    await expect(guestComment.locator('img[alt*="cabinet-sketch"]')).toBeVisible();
    await expect(guestModal).not.toContainText('My Agent');
    await expect(guestModal).not.toContainText('Internal margin check');
    await expect(guestModal.locator('[data-guest-hidden]')).toHaveCount(0);
    await expect(guestModal.locator('[data-guest-shared]')).toHaveCount(0);

    if (SHOT_DIR) {
      await guestModal.screenshot({ path: `${SHOT_DIR}/14-guest-sees-shared-answer-desktop.png` });
    }

    // Adding a second guest flips the button text to "Share with guests".
    const guest2 = await api<{ id: string }>('POST', '/accounts', {
      handle: `pat-${suffix}`,
      display_name: 'Pat',
      kind: 'person',
      role: 'guest',
    });
    await api('PUT', '/shares', {
      account_id: guest2.id,
      scope_kind: 'section',
      scope_id: sec.id,
      level: 'edit',
    });
    await expect(
      ownerModal.locator(`[data-guest-hidden="${firstNote.id}"]`).getByRole('button', {
        name: 'Share with guests',
      }),
    ).toBeVisible();

    // Phone viewport (412x839) for both owner and guest: clean layout, no horizontal overflow.
    await page.setViewportSize({ width: 412, height: 839 });
    await expect(ownerModal.locator(`[data-guest-shared="${draftAnswer.id}"]`)).toBeVisible();
    const ownerPhoneOverflow = await page.evaluate(
      () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
    );
    expect(ownerPhoneOverflow).toBeLessThanOrEqual(2);
    if (SHOT_DIR) {
      await page.screenshot({ path: `${SHOT_DIR}/15-owner-shared-answer-phone.png`, fullPage: false });
    }

    await guest.setViewportSize({ width: 412, height: 839 });
    await expect(guestComment).toBeVisible();
    const guestPhoneOverflow = await guest.evaluate(
      () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
    );
    expect(guestPhoneOverflow).toBeLessThanOrEqual(2);

    // Owner clicks Undo -> answer disappears LIVE from the guest's card.
    await ownerModal.locator(`[data-unshare-comment="${draftAnswer.id}"]`).click();
    await expect(ownerModal.locator(`[data-guest-hidden="${draftAnswer.id}"]`)).toBeVisible();
    await expect(guestModal.locator(`[data-comment="${draftAnswer.id}"]`)).toHaveCount(0);
    await expect(guestModal).not.toContainText('matte oak finish');
  } finally {
    await guestCtx.close();
    await api('PATCH', `/sections/${sec.id}`, { archived: true }).catch(() => {});
  }
});
