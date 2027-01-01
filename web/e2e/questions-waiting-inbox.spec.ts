// Step 6: person-to-person question answering (with Keep it open & Reopen), @name ? Ask offer,
// My Work "Waiting on others" (owner & guest, oldest first, folded when empty, no badge), and
// Inbox scrubbed excerpts + sidebar/Unread count agreement at 1440x900 and 412x839.
import { expect, test } from '@playwright/test';
import { api, signIn, signedIn, streamLive } from './support';

const SHOTS = process.env.STEP6_SHOTS_DIR || '';

async function createGuestProject() {
  const suffix = Date.now().toString(36);
  const sec = await api<{ id: string }>('POST', '/sections', {
    name: `Questions ${suffix}`,
    audience: 'personal',
    project: true,
  });
  const list = await api<{ id: string }>('POST', '/lists', {
    section_id: sec.id,
    name: 'Tasks',
  });
  await api('PATCH', `/sections/${sec.id}`, { private: true });
  const samHandle = `sam-${suffix}`;
  const sam = await api<{ id: string }>('POST', '/accounts', {
    handle: samHandle,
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
  return { sec, list, samToken: samTok.token, samHandle };
}

test('reply answers a person question with Keep it open, Reopen, Ask offer, Waiting on others, and Inbox excerpts/counts', async ({
  browser,
}) => {
  const { sec, list, samToken, samHandle } = await createGuestProject();
  const ownerCtx = await browser.newContext({ viewport: { width: 1440, height: 900 } });
  const guestCtx = await browser.newContext({ viewport: { width: 1440, height: 900 } });
  const phoneCtx = await browser.newContext({ viewport: { width: 412, height: 839 } });
  try {
    const me = await api<{ account: { id: string; handle: string } }>('GET', '/me');

    // Create two cards: card 1 has one question to Sam; card 2 will have two open questions to Sam.
    const card1 = await api<{ id: string; title: string }>('POST', '/items', {
      list_id: list.id,
      title: 'Choose kitchen pendant',
    });
    const card2 = await api<{ id: string; title: string }>('POST', '/items', {
      list_id: list.id,
      title: 'Confirm paint shades',
    });

    // 1. Desktop owner (1440x900): @sam ? offers "Ask Sam" without sending an Ask on its own.
    const owner = await ownerCtx.newPage();
    await signedIn(owner, `/#/list/${list.id}?task=${card1.id}`, { live: true });
    const ownerBox = owner.getByLabel('Add comment');
    await ownerBox.fill(`@${samHandle} brass or matte black?`);
    await expect(owner.locator('[data-ask-offer]')).toBeVisible();
    await expect(owner.locator('[data-offer-ask]')).toHaveText('Ask Sam');
    // Send button still says "Comment" until the user clicks "Ask Sam".
    await expect(owner.locator('.composer .send')).toContainText('Comment');
    // Click "Ask Sam" -> switches to Ask Sam and sends an open question.
    await owner.locator('[data-offer-ask]').click();
    await expect(owner.locator('.composer .send')).toContainText('Ask Sam');
    await owner.locator('.composer .send').click();
    await expect(owner.locator('[data-ask="open"]').filter({ hasText: 'Asked Sam · Open' })).toBeVisible();

    // Also ask two open questions on card 2 to verify multi-question behavior.
    const q2a = await api<{ id: string }>('POST', `/items/${card2.id}/comments`, {
      body_md: 'Wall colour: warm white or alabaster?',
      assignee: samHandle,
    });
    await api<{ id: string }>('POST', `/items/${card2.id}/comments`, {
      body_md: 'Trim sheen: satin or semi-gloss?',
      assignee: samHandle,
    });

    // Owner visits My Work -> Waiting on others opens automatically, shows Sam with oldest question first.
    await owner.goto('/#/home');
    const waitingCard = owner.locator('[data-card="waiting-on-others"]');
    await expect(waitingCard.locator('.waiting-head')).toHaveAttribute('aria-expanded', 'true');
    const samGroup = waitingCard.locator(`[data-waiting-person="${samHandle}"]`);
    await expect(samGroup).toBeVisible();
    await expect(samGroup.locator('.waiting-row')).toHaveCount(3);
    await expect(samGroup.locator('.waiting-row').first()).toContainText('brass or matte black?');
    if (SHOTS) {
      await owner.screenshot({ path: `${SHOTS}/17-mywork-waiting-on-others-desktop.png` });
    }

    // 2. Guest signs in at desktop (1440x900): fresh guest has empty Waiting on others, folded by default.
    const guest = await guestCtx.newPage();
    await signIn(guest, samToken);
    await guest.goto('/#/home');
    await streamLive(guest);
    const guestWaiting = guest.locator('[data-card="waiting-on-others"]');
    await expect(guestWaiting).toBeVisible();
    await expect(guestWaiting.locator('.waiting-head')).toHaveAttribute('aria-expanded', 'false');
    await guest.goto(`/#/list/${list.id}?task=${card1.id}`);

    // Guest opens card 1: only 1 open question to Sam -> composer shows "Answers Alex's question" + "Keep it open".
    await expect(guest.locator('[data-answer-bar="answering"]')).toContainText("Answers Alex's question");
    await expect(guest.locator('[data-keep-question-open]')).toBeVisible();
    const guestBox = guest.getByLabel('Add comment');
    await guestBox.fill('Checking with the electrician today.');
    if (SHOTS) {
      await guest.locator('.tw').screenshot({ path: `${SHOTS}/16-composer-answer-and-ask-offer.png` });
    }
    // Click "Keep it open" and send -> question stays Open!
    await guest.locator('[data-keep-question-open]').click();
    await expect(guest.locator('[data-answer-bar="kept"]')).toBeVisible();
    await guest.locator('.composer .send').click();
    await expect(guest.getByText('Checking with the electrician today.')).toBeVisible();
    await expect(guest.locator('[data-ask="open"]').filter({ hasText: 'Asked Sam · Open' })).toBeVisible();

    // Now send the actual answer (default = marks answered) -> pill becomes "Asked Sam · Answered".
    await expect(guest.locator('[data-answer-bar="answering"]')).toBeVisible();
    await guestBox.fill('Matte black works best.');
    await guest.locator('.composer .send').click();
    await expect(guest.locator('[data-ask="resolved"]').filter({ hasText: 'Asked Sam · Answered' })).toBeVisible();

    // Guest opens card 2 (2 open questions): plain comment answers NONE of them!
    await guest.goto(`/#/list/${list.id}?task=${card2.id}`);
    await expect(guest.locator('[data-answer-bar]')).toHaveCount(0);
    await guest.getByLabel('Add comment').fill('Taking a look at the paint swatches now.');
    await guest.locator('.composer .send').click();
    await expect(guest.getByText('Taking a look at the paint swatches now.')).toBeVisible();
    await expect(guest.locator('[data-ask="open"]')).toHaveCount(2);

    // Clicking Question 1's own Reply targets Question 1 and marks ONLY Question 1 answered.
    await guest.locator(`[data-reply-comment="${q2a.id}"]`).click();
    await expect(guest.locator('[data-answer-bar="answering"]')).toBeVisible();
    await guest.getByLabel('Add comment').fill(`@${me.account.handle} Warm white for the walls.`);
    await guest.locator('.composer .send').click();
    await expect(guest.locator('[data-ask="resolved"]').filter({ hasText: 'Asked Sam · Answered' })).toHaveCount(1);
    await expect(guest.locator('[data-ask="open"]')).toHaveCount(1);

    // 3. Owner sees "Asked Sam · Answered" on card 1 and can Reopen it with one click.
    await owner.goto(`/#/list/${list.id}?task=${card1.id}`);
    await expect(owner.locator('[data-ask="resolved"]').filter({ hasText: 'Asked Sam · Answered' })).toBeVisible();
    const reopenBtn = owner.locator('[data-reopen-question]').first();
    await expect(reopenBtn).toBeVisible();
    await reopenBtn.click();
    await expect(owner.locator('[data-ask="open"]').filter({ hasText: 'Asked Sam · Open' })).toBeVisible();

    // 4. Phone (412x839): Guest checks Inbox excerpts + sidebar/Unread count agreement.
    // Also post a chat mention and a low-noise status change (loudness 1) to verify count agreement.
    await api('POST', `/channels/section:${sec.id}/messages`, {
      body_md: `@${samHandle} Can you bring the tile sample Thursday?`,
    });
    await api('PATCH', `/items/${card1.id}`, { priority: 'low' });

    const phone = await phoneCtx.newPage();
    await signIn(phone, samToken);
    await phone.goto('/#/inbox');
    await streamLive(phone);
    await expect(phone.locator('.inbox-list')).toBeVisible();
    await expect(phone.locator('[data-inbox-excerpt]').first()).toBeVisible();
    await expect(phone.locator('.inbox-list')).toContainText('bring the tile sample Thursday');

    // Verify sidebar Inbox badge and Inbox page Unread tab count agree exactly.
    const unreadTabCount = await phone
      .locator('.inbox-tabs [role="tab"]', { hasText: 'Unread' })
      .locator('.count')
      .textContent();
    await phone.getByRole('button', { name: 'Menu', exact: true }).click();
    const navInboxCount = await phone
      .locator('.nav > a.nav-item[href="#/inbox"] .count')
      .textContent();
    expect(navInboxCount?.trim()).toBe(unreadTabCount?.trim());
    await phone.keyboard.press('Escape');
    expect(await phone.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
    if (SHOTS) {
      await phone.screenshot({ path: `${SHOTS}/18-inbox-excerpts-and-counts-phone.png` });
    }
  } finally {
    await phoneCtx.close();
    await guestCtx.close();
    await ownerCtx.close();
    await api('PATCH', `/sections/${sec.id}`, { archived: true }).catch(() => {});
  }
});
