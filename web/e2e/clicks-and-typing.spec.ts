// Clicks and typing do what they say:
// 1. Clicking Send keeps focus in the composer (task comments, chat, page discussion) on both
//    success and failure; on a phone a closed keyboard is not forced back open.
// 2. Needs you actions (Reply, Answer, Open, Unblock) are real buttons that open the card, and
//    Reply / Answer place the cursor in the answer box for that question.
// 3. The sidebar section chat icon never moves on hover; on a phone tapping @1 opens that chat
//    without hiding the section's name.
// 4. Typing a year into a task's due date saves only a complete date and never triggers an
//    out-of-range error on half-typed years.
import { expect, test, type Browser, type Page } from '@playwright/test';
import { api, screenshots, seed, signedIn, streamLive } from './support';

const shot = screenshots('SLATE_SHOTS');

const LAPTOP = { width: 1440, height: 900 };
const PHONE = { width: 412, height: 839 };

async function privateSection(name: string) {
  const section = await api<{ id: string; name: string }>('POST', '/sections', { name, audience: 'work' });
  await api('PATCH', `/sections/${section.id}`, { private: true });
  const list = await api<{ id: string; name: string }>('POST', '/lists', { section_id: section.id, name: 'Tasks' });
  return { section, list };
}

async function guestContext(
  browser: Browser,
  sectionId: string,
  handle: string,
  displayName: string,
  opts: { viewport: { width: number; height: number }; hasTouch?: boolean } = { viewport: LAPTOP },
) {
  const inv = await api<{ id: string; secret: string; account_id: string }>('POST', '/invitations', {
    section_id: sectionId,
    handle,
    display_name: displayName,
  });
  const ctx = await browser.newContext({
    viewport: opts.viewport,
    hasTouch: opts.hasTouch ?? false,
    isMobile: opts.hasTouch ?? false,
  });
  const page = await ctx.newPage();
  await page.goto(`/#/invite?secret=${encodeURIComponent(inv.secret)}`);
  await page.getByRole('button', { name: 'Accept invitation & sign in' }).click();
  await streamLive(page);
  return { ctx, page, accountId: inv.account_id, handle };
}

test('clicking Send returns focus to task comments (success & failure), chat, and page discussion; phone keeps closed keyboard closed', async ({
  page,
  browser,
}) => {
  const { section, list } = await privateSection('Composer Focus');
  try {
    const card = await api<{ id: string }>('POST', '/items', {
      list_id: list.id,
      title: 'Comment focus check',
    });
    const doc = await api<{ id: string }>('POST', '/docs', {
      section_id: section.id,
      title: 'Discussion notes',
      body_md: 'Initial content',
    });

    await page.setViewportSize(LAPTOP);
    await signedIn(page, `/#/list/${list.id}?task=${card.id}`, { live: true });
    const dialog = page.getByRole('dialog', { name: /Comment focus check/ });
    await expect(dialog).toBeVisible();

    const box = dialog.getByRole('textbox', { name: 'Add comment' });
    await box.click();
    await box.fill('First comment by click');
    await dialog.locator('button.send').click();
    await expect(dialog.locator('article.comment', { hasText: 'First comment by click' })).toBeVisible();

    // Typing "me" right after clicking Send goes into the comment box (neither closing via "e"
    // nor assigning via "m").
    await page.keyboard.type('me');
    await expect(dialog).toBeVisible();
    await expect(box).toBeFocused();
    await expect(box).toHaveValue('me');
    const afterSuccess = await api<{ completed_at: string | null; assignees: unknown[] }>('GET', `/items/${card.id}`);
    expect(afterSuccess.completed_at).toBeNull();
    expect(afterSuccess.assignees).toHaveLength(0);

    // Failure: Send rejects once -> focus still returns to the comment box, "e" does not close card.
    let failedOnce = false;
    await page.route(`**/api/v1/items/${card.id}/comments`, async (route) => {
      if (!failedOnce && route.request().method() === 'POST') {
        failedOnce = true;
        await route.fulfill({ status: 500, contentType: 'application/json', body: JSON.stringify({ detail: 'Temporary error' }) });
        return;
      }
      await route.continue();
    });
    await box.fill('Will fail once');
    await dialog.locator('button.send').click();
    await expect(page.locator('.toast')).toContainText('Temporary error');
    await page.keyboard.type('e');
    await expect(dialog).toBeVisible();
    await expect(box).toBeFocused();
    await expect(box).toHaveValue('Will fail oncee');
    await page.unroute(`**/api/v1/items/${card.id}/comments`);
    await dialog.getByRole('button', { name: 'Close' }).click();

    // Chat composer: click Send then type "me".
    await page.goto(`/#/section/${section.id}/chat`);
    const chatRegion = page.getByRole('region', { name: '#Composer Focus chat' });
    const chatBox = chatRegion.getByRole('textbox', { name: 'Message #Composer Focus' });
    await chatBox.fill('Chat note by click');
    await chatRegion.getByRole('button', { name: 'Send', exact: true }).click();
    await expect(chatRegion.locator('.chat-msg', { hasText: 'Chat note by click' })).toBeVisible();
    await page.keyboard.type('me');
    await expect(chatBox).toBeFocused();
    await expect(chatBox).toHaveValue('me');

    // Page discussion composer: click Send then type "me".
    await page.goto(`/#/docs/${doc.id}`);
    await page.getByRole('button', { name: 'Discussion', exact: true }).click();
    const panel = page.getByRole('complementary', { name: 'Discussion' });
    const docBox = panel.getByRole('textbox', { name: 'Discussion comment' });
    await docBox.fill('Page note by click');
    await panel.getByRole('button', { name: 'Send', exact: true }).click();
    await expect(panel.getByText('Page note by click')).toBeVisible();
    await page.keyboard.type('me');
    await expect(docBox).toBeFocused();
    await expect(docBox).toHaveValue('me');

    // Phone (coarse pointer + touch) as guest: closing the keyboard before tapping Send must not
    // force focus back into the textarea.
    const guest = await guestContext(browser, section.id, 'sam-phone-focus', 'Sam Phone', {
      viewport: PHONE,
      hasTouch: true,
    });
    try {
      await guest.page.goto(`/#/list/${list.id}?task=${card.id}`);
      const gDialog = guest.page.getByRole('dialog', { name: /Comment focus check/ });
      const gBox = gDialog.getByRole('textbox', { name: 'Add comment' });
      await gBox.fill('Phone guest comment');
      await gBox.evaluate((el: HTMLTextAreaElement) => el.blur());
      await expect(gBox).not.toBeFocused();
      await gDialog.locator('button.send').tap();
      await expect(gDialog.locator('article.comment', { hasText: 'Phone guest comment' })).toBeVisible();
      await expect(gBox).not.toBeFocused();
    } finally {
      await guest.ctx.close();
    }
  } finally {
    await api('PATCH', `/sections/${section.id}`, { archived: true }).catch(() => {});
  }
});

test('Needs you Reply, Answer, Open and Unblock are real buttons that open the card and focus answers (owner and guest)', async ({
  page,
  browser,
}) => {
  const { agent } = seed();
  const ownerSection = await api<{ id: string; name: string }>('POST', '/sections', { name: 'Owner Needs', audience: 'work' });
  const guestSpace = await privateSection('Guest Needs');
  try {
    const list = await api<{ id: string; name: string }>('POST', '/lists', { section_id: ownerSection.id, name: 'Tasks' });

    // 1. Asked -> "Reply →"
    const askedCard = await api<{ id: string }>('POST', '/items', {
      list_id: list.id,
      title: 'Asked card',
    });
    await api('POST', `/items/${askedCard.id}/comments`, {
      body_md: 'Can you confirm the timeline?',
      assignee: 'alex',
    }, agent);

    // 2. Waiting (plain single question) -> "Answer →"
    const waitSingle = await api<{ id: string }>('POST', '/items', {
      list_id: list.id,
      title: 'Waiting single question',
      assignees: ['agent'],
    });
    await api('POST', `/items/${waitSingle.id}/report`, {
      state: 'blocked',
      waiting_on: 'alex',
      question: 'Which invoice number should I use?',
    }, agent);

    // 3. Waiting (multi-question structured ask) -> "Answer →" focuses first question input
    const waitMulti = await api<{ id: string }>('POST', '/items', {
      list_id: list.id,
      title: 'Waiting multi question',
      assignees: ['agent'],
    });
    await api('POST', `/items/${waitMulti.id}/report`, {
      state: 'blocked',
      waiting_on: 'alex',
      questions: [
        { question: 'Which environment?', options: [] },
        { question: 'Notify the client?', options: ['Yes', 'No'] },
      ],
    }, agent);

    // 4. Blocked without waiting_on -> "Unblock →"
    const blockedCard = await api<{ id: string }>('POST', '/items', {
      list_id: list.id,
      title: 'Blocked card',
      assignees: ['agent'],
    });
    await api('POST', `/items/${blockedCard.id}/report`, {
      state: 'blocked',
      note: 'Missing staging credentials',
    }, agent);

    // 5. Stalled without agent -> "Open →" (simulate stalled flag on list read)
    const stalledCard = await api<{ id: string }>('POST', '/items', {
      list_id: list.id,
      title: 'Stalled open card',
    });

    await page.route('**/api/v1/items**', async (route) => {
      const url = new URL(route.request().url());
      if (route.request().method() === 'GET' && url.pathname === '/api/v1/items') {
        const resp = await route.fetch();
        const body = await resp.json();
        if (Array.isArray(body)) {
          for (const it of body) {
            if (it.id === stalledCard.id) it.stalled = true;
          }
        }
        await route.fulfill({ response: resp, json: body });
        return;
      }
      await route.continue();
    });

    await page.setViewportSize(LAPTOP);
    await signedIn(page, '/#/home', { live: true });
    const panel = page.locator('section.needs');
    await expect(panel.locator(`[data-item="${askedCard.id}"]`)).toBeVisible();
    await expect(panel.locator(`[data-item="${waitSingle.id}"]`)).toBeVisible();
    await expect(panel.locator(`[data-item="${waitMulti.id}"]`)).toBeVisible();
    await expect(panel.locator(`[data-item="${blockedCard.id}"]`)).toBeVisible();
    await expect(panel.locator(`[data-item="${stalledCard.id}"]`)).toBeVisible();

    await shot(page, '04-needs-you-buttons', { selector: 'section.needs' });

    // Click Reply → on My Work -> opens card and focuses comment box.
    const replyBtn = panel.locator(`[data-item="${askedCard.id}"]`).getByRole('button', { name: 'Reply →' });
    await replyBtn.click();
    await expect(page.getByRole('dialog', { name: /Asked card/ })).toBeVisible();
    await expect(page.getByRole('textbox', { name: 'Add comment' })).toBeFocused();
    await page.getByRole('button', { name: 'Close', exact: true }).click();

    // Click Answer → (single question) on My Work -> opens card and focuses comment box.
    await panel.locator(`[data-item="${waitSingle.id}"]`).getByRole('button', { name: 'Answer →' }).click();
    await expect(page.getByRole('dialog', { name: /Waiting single question/ })).toBeVisible();
    await expect(page.getByRole('textbox', { name: 'Add comment' })).toBeFocused();
    await page.getByRole('button', { name: 'Close', exact: true }).click();

    // Click Answer → (multi-question) -> opens card and focuses first question input.
    await panel.locator(`[data-item="${waitMulti.id}"]`).getByRole('button', { name: 'Answer →' }).click();
    await expect(page.getByRole('dialog', { name: /Waiting multi question/ })).toBeVisible();
    await expect(page.getByRole('textbox', { name: 'Answer to question 1' })).toBeFocused();
    await page.getByRole('button', { name: 'Close', exact: true }).click();

    // Click Unblock → -> opens card.
    await panel.locator(`[data-item="${blockedCard.id}"]`).getByRole('button', { name: 'Unblock →' }).click();
    await expect(page.getByRole('dialog', { name: /Blocked card/ })).toBeVisible();
    await page.getByRole('button', { name: 'Close', exact: true }).click();

    // Click Open → -> opens card.
    await panel.locator(`[data-item="${stalledCard.id}"]`).getByRole('button', { name: 'Open →' }).click();
    await expect(page.getByRole('dialog', { name: /Stalled open card/ })).toBeVisible();
    await page.getByRole('button', { name: 'Close', exact: true }).click();

    // Also works from the Inbox page's Needs you panel.
    await page.goto('/#/inbox');
    const inboxPanel = page.locator('section.needs');
    await expect(inboxPanel.locator(`[data-item="${waitSingle.id}"]`)).toBeVisible();
    await inboxPanel.locator(`[data-item="${waitSingle.id}"]`).getByRole('button', { name: 'Answer →' }).click();
    await expect(page.getByRole('dialog', { name: /Waiting single question/ })).toBeVisible();
    await expect(page.getByRole('textbox', { name: 'Add comment' })).toBeFocused();
    await page.getByRole('button', { name: 'Close', exact: true }).click();

    // Also works from the floating "N need you" pop-up on a list page (and closes the pop-up).
    await page.goto(`/#/list/${list.id}`);
    await page.locator('.nb-pill').click();
    const pop = page.locator('.nb-pop');
    await expect(pop).toBeVisible();
    await pop.locator(`[data-item="${askedCard.id}"]`).getByRole('button', { name: 'Reply →' }).click();
    await expect(pop).toHaveCount(0);
    await expect(page.getByRole('dialog', { name: /Asked card/ })).toBeVisible();
    await expect(page.getByRole('textbox', { name: 'Add comment' })).toBeFocused();
    await page.getByRole('button', { name: 'Close', exact: true }).click();

    // Also works for a guest asked a question by the owner, at 1440x900 and phone size.
    const guest = await guestContext(browser, guestSpace.section.id, 'sam-needs', 'Sam Needs', { viewport: LAPTOP });
    try {
      const guestCard = await api<{ id: string }>('POST', '/items', {
        list_id: guestSpace.list.id,
        title: 'Guest approval question',
      });
      await api('POST', `/items/${guestCard.id}/comments`, {
        body_md: 'Does the revised schedule work?',
        assignee: guest.handle,
      });
      await guest.page.goto('/#/home');
      const gReply = guest.page.locator(`section.needs [data-item="${guestCard.id}"]`).getByRole('button', { name: 'Reply →' });
      await expect(gReply).toBeVisible();
      await gReply.click();
      await expect(guest.page.getByRole('dialog', { name: /Guest approval question/ })).toBeVisible();
      await expect(guest.page.getByRole('textbox', { name: 'Add comment' })).toBeFocused();
      await guest.page.getByRole('button', { name: 'Close', exact: true }).click();

      await guest.page.setViewportSize(PHONE);
      await expect(gReply).toBeVisible();
      await gReply.click();
      await expect(guest.page.getByRole('dialog', { name: /Guest approval question/ })).toBeVisible();
      await expect(guest.page.getByRole('textbox', { name: 'Add comment' })).toBeFocused();
    } finally {
      await guest.ctx.close();
    }
  } finally {
    await api('PATCH', `/sections/${ownerSection.id}`, { archived: true }).catch(() => {});
    await api('PATCH', `/sections/${guestSpace.section.id}`, { archived: true }).catch(() => {});
  }
});

test('sidebar section chat icon never moves on hover; phone @1 badge opens chat without hiding section name', async ({
  page,
  browser,
}) => {
  const { section } = await privateSection('Sidebar Icon Check');
  try {
    await page.setViewportSize(LAPTOP);
    await signedIn(page, '/#/home', { live: true });

    const nav = page.getByRole('navigation', { name: 'Lists' });
    const heading = nav.locator(`.nav-section[data-section-id="${section.id}"] .nav-heading`);
    const chatLink = heading.locator(`[data-section-chat="${section.id}"]`);
    await expect(chatLink).toBeVisible();

    // Scroll into view first (a long sidebar from earlier tests may scroll), then measure before
    // hover, hover directly over the chat icon, and confirm zero movement.
    await chatLink.scrollIntoViewIfNeeded();
    const before = await chatLink.boundingBox();
    expect(before).not.toBeNull();
    await chatLink.hover();
    const after = await chatLink.boundingBox();
    expect(after).not.toBeNull();
    expect(Math.abs(after!.x - before!.x)).toBeLessThanOrEqual(0.5);
    expect(Math.abs(after!.y - before!.y)).toBeLessThanOrEqual(0.5);

    // Clicking the hovered chat icon opens the section chat, never the options menu.
    await chatLink.click();
    await expect(page.getByRole('region', { name: '#Sidebar Icon Check chat' })).toBeVisible();
    await expect(page.getByRole('menu')).toHaveCount(0);
    // Close the chat side panel so a later @alex mention lands unread as @1 in the sidebar.
    await page.getByRole('button', { name: 'Close chat' }).click();
    await expect(page.getByRole('region', { name: '#Sidebar Icon Check chat' })).toHaveCount(0);

    // Now post a mention for a guest and verify both desktop hover stability with @1 and phone tap.
    const guest = await guestContext(browser, section.id, 'sam-chat-badge', 'Sam Chat', {
      viewport: PHONE,
      hasTouch: true,
    });
    try {
      // Owner posts a mention for the guest (visible to guests), and guest posts a mention for alex.
      await api('POST', `/channels/section:${section.id}/messages`, {
        body_md: `@${guest.handle} please review this thread`,
      });

      await guest.page.evaluate(async (secId) => {
        const res = await fetch(`/api/v1/channels/section:${secId}/messages`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json', 'X-Slate-Client': 'browser', 'X-Slate-Source': 'ui' },
          body: JSON.stringify({ body_md: '@alex quick check on @1 badge' }),
        });
        if (!res.ok) throw new Error(`guest chat post failed: ${res.status} ${await res.text()}`);
      }, section.id);
      const hotBadge = nav.locator(`[data-section-chat="${section.id}"].hot`);
      await expect(hotBadge).toContainText('@');
      await hotBadge.scrollIntoViewIfNeeded();
      const beforeHot = await hotBadge.boundingBox();
      await hotBadge.hover();
      const afterHot = await hotBadge.boundingBox();
      expect(beforeHot && afterHot).toBeTruthy();
      expect(Math.abs(afterHot!.x - beforeHot!.x)).toBeLessThanOrEqual(0.5);
      expect(Math.abs(afterHot!.y - beforeHot!.y)).toBeLessThanOrEqual(0.5);
      await shot(page, '05-sidebar-chat-hover', { selector: `.nav-section[data-section-id="${section.id}"]` });

      // Guest on phone (412x839, touch): open nav drawer, verify section name is visible alongside @1,
      // and tapping @1 opens the section chat.
      await guest.page.goto('/#/home');
      await guest.page.getByRole('button', { name: 'Menu' }).tap();
      const gNav = guest.page.getByRole('navigation', { name: 'Lists' });
      const gHeading = gNav.locator(`.nav-section[data-section-id="${section.id}"] .nav-heading`);
      const gName = gHeading.locator('.space-name');
      const gBadge = gHeading.locator(`[data-section-chat="${section.id}"].hot`);
      await expect(gBadge).toContainText('@1');
      await expect(gName).toBeVisible();
      const nameBox = await gName.boundingBox();
      const badgeBox = await gBadge.boundingBox();
      expect(nameBox && badgeBox).toBeTruthy();
      expect(nameBox!.width).toBeGreaterThan(60);
      expect(nameBox!.x + nameBox!.width).toBeLessThanOrEqual(badgeBox!.x + 2);
      await shot(guest.page, '06-phone-section-chat-badge', { selector: 'nav[aria-label="Lists"]' });

      await gBadge.tap();
      await expect(guest.page.getByRole('region', { name: '#Sidebar Icon Check chat' })).toBeVisible();
    } finally {
      await guest.ctx.close();
    }
  } finally {
    await api('PATCH', `/sections/${section.id}`, { archived: true }).catch(() => {});
  }
});

test('typing a year into a task due date saves only a complete date with no out-of-range error', async ({ page }) => {
  const { section, list } = await privateSection('Date Typing');
  try {
    const card = await api<{ id: string }>('POST', '/items', {
      list_id: list.id,
      title: 'Type due year card',
      due_at: '2026-01-10',
    });

    const sentDueDates: unknown[] = [];
    await page.route(`**/api/v1/items/${card.id}`, async (route) => {
      if (route.request().method() === 'PATCH') {
        const data = route.request().postDataJSON() as Record<string, unknown> | null;
        if (data && 'due_at' in data) sentDueDates.push(data.due_at);
      }
      await route.continue();
    });

    await page.setViewportSize(LAPTOP);
    await signedIn(page, `/#/list/${list.id}?task=${card.id}`, { live: true });
    const dialog = page.getByRole('dialog', { name: /Type due year card/ });
    await expect(dialog).toBeVisible();

    await dialog.getByRole('button', { name: /^Due:/ }).click();
    const dateInput = dialog.getByLabel('Due date');
    await expect(dateInput).toBeVisible();

    // Focus the date input (starts on month), step to the year segment, and type 2027 via keyboard
    // so Chromium fires intermediate change events for 0002-01-10, 0020-01-10, 0202-01-10 before
    // 2027-01-10 completes.
    await dateInput.focus();
    await page.keyboard.press('ArrowRight');
    await page.keyboard.press('ArrowRight');
    await page.keyboard.type('2027');

    await expect
      .poll(async () => (await api<{ due_at: string | null }>('GET', `/items/${card.id}`)).due_at)
      .toMatch(/^2027-01-10/);

    await expect(page.locator('.toast')).toHaveCount(0);
    expect(sentDueDates).toEqual(['2027-01-10']);
  } finally {
    await api('PATCH', `/sections/${section.id}`, { archived: true }).catch(() => {});
  }
});
