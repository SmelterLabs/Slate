import { expect, test } from '@playwright/test';
import { api, seed, signIn, signedIn } from './support';

async function makeSection(name: string) {
  const section = await api<{ id: string; name: string }>('POST', '/sections', {
    name: `${name} ${Date.now()}`,
    audience: 'work',
  });
  return { id: section.id, key: `section:${section.id}`, name: section.name };
}

test('header Mark read clears channel unread badge and inline New divider renders above first unread', async ({ page }) => {
  const sec = await makeSection('Unread header');
  const first = await api<{ id: string }>('POST', `/channels/${sec.key}/messages`, { body_md: 'Already read message' }, seed().agent);
  await api('POST', `/channels/${sec.key}/read`, { message_ids: [first.id] });
  const tallBody = Array.from({ length: 60 }, (_, i) => `Section ${i}: long status update for release review.`).join('\n\n');
  const second = await api<{ id: string }>('POST', `/channels/${sec.key}/messages`, { body_md: tallBody }, seed().agent);

  await signIn(page);
  await page.clock.install();
  await page.goto(`/#/chat/${sec.key}`);

  const article = page.locator(`.chat-main [data-message="${second.id}"]`);
  await expect(article).toBeVisible();
  await article.evaluate((node) => node.scrollIntoView({ block: 'start' }));

  // Inline New divider appears before the first unread message.
  const divider = page.locator('.chat-main .chat-unread-divider');
  await expect(divider).toBeVisible();
  await expect(divider).toHaveText('New');

  // Header Mark read button is visible and zeroes channel unread.
  const headerMarkRead = page.locator('.chat-head').getByRole('button', { name: 'Mark read', exact: true });
  await expect(headerMarkRead).toBeVisible();
  await headerMarkRead.click();

  await expect(headerMarkRead).toHaveCount(0);
  await expect(divider).toHaveCount(0);
  await expect.poll(async () => (await api<{ unread: number }>('GET', `/channels/${sec.key}`)).unread).toBe(0);
});

test('scrolled-up channel and thread show floating Jump to latest pill with new arrival count', async ({ page }) => {
  const sec = await makeSection('Scroll jump');
  const root = await api<{ id: string }>('POST', `/channels/${sec.key}/messages`, { body_md: 'Thread root message' }, seed().agent);
  for (let i = 0; i < 30; i++) {
    await api('POST', `/channels/${sec.key}/messages`, { body_md: `Channel filler message ${i}` }, seed().agent);
  }
  for (let i = 0; i < 20; i++) {
    await api('POST', `/channels/${sec.key}/messages`, { body_md: `Thread reply ${i}`, parent_id: root.id }, seed().agent);
  }

  await signedIn(page, `/#/chat/${sec.key}`, { ready: true });
  const scroller = page.locator('.chat-scroll');
  await expect(scroller.getByText('Channel filler message 29', { exact: true })).toBeVisible();

  // Scroll to top of channel: floating Jump to latest pill appears.
  await scroller.evaluate((el) => {
    el.scrollTop = 0;
    el.dispatchEvent(new Event('scroll'));
  });
  const mainPill = page.locator('.chat-main .chat-jump-pill');
  await expect(mainPill).toBeVisible();
  await expect(mainPill).toContainText('Jump to latest');

  // Two new messages arrive below the viewport -> pill updates to "2 new messages".
  await api('POST', `/channels/${sec.key}/messages`, { body_md: 'Fresh arrival 1' }, seed().agent);
  await api('POST', `/channels/${sec.key}/messages`, { body_md: 'Fresh arrival 2' }, seed().agent);
  await expect(mainPill).toContainText('2 new messages');

  // Clicking the pill scrolls to the bottom and hides the pill.
  await mainPill.click();
  await expect(mainPill).toHaveCount(0);
  await expect(scroller.getByText('Fresh arrival 2', { exact: true })).toBeInViewport();

  // Open the thread and test the thread's floating jump pill too.
  await page.goto(`/#/chat/${sec.key}?thread=${root.id}`);
  const threadScroller = page.locator('.chat-thread-scroll');
  await expect(threadScroller.getByText('Thread reply 19', { exact: true })).toBeVisible();
  await threadScroller.evaluate((el) => {
    el.scrollTop = 0;
    el.dispatchEvent(new Event('scroll'));
  });
  const threadPill = page.locator('.chat-thread .chat-jump-pill');
  await expect(threadPill).toBeVisible();
  await expect(threadPill).toContainText('Jump to latest');

  await api('POST', `/channels/${sec.key}/messages`, { body_md: 'Fresh thread reply', parent_id: root.id }, seed().agent);
  await expect(threadPill).toContainText('1 new message');
  await threadPill.click();
  await expect(threadPill).toHaveCount(0);
});

test('staged draft attachments survive channel switches, thread toggles, and reloads; failed send restores only originating draft', async ({ page }) => {
  const secA = await makeSection('Draft A');
  const secB = await makeSection('Draft B');
  const root = await api<{ id: string }>('POST', `/channels/${secA.key}/messages`, { body_md: 'Thread anchor' }, seed().agent);

  await signedIn(page, `/#/chat/${secA.key}`, { ready: true });
  const composer = page.locator('.chat-main .chat-composer');
  const box = composer.locator('textarea');
  const picker = composer.locator('input[type=file]');

  // Attach a file and type a draft in channel A.
  await box.fill('Checklist for A');
  await picker.setInputFiles({ name: 'release-notes.pdf', mimeType: 'application/pdf', buffer: Buffer.from('%PDF-1.4\n%test\n') });
  const waiting = composer.getByRole('list', { name: 'Files to send' });
  await expect(waiting.getByText('release-notes.pdf')).toBeVisible();

  // Switch to channel B, open a thread, then switch back to A and reload -> file persists.
  await page.goto(`/#/chat/${secB.key}`);
  await expect(page.locator('.chat-main .chat-composer textarea')).toHaveValue('');
  await expect(page.locator('.chat-main .chat-composer').getByRole('list', { name: 'Files to send' })).toHaveCount(0);

  await page.goto(`/#/chat/${secA.key}?thread=${root.id}`);
  await expect(waiting.getByText('release-notes.pdf')).toBeVisible();
  await page.reload();
  await expect(page.locator('.chat-main .chat-composer').getByRole('list', { name: 'Files to send' }).getByText('release-notes.pdf')).toBeVisible();
  await expect(page.locator('.chat-main .chat-composer textarea')).toHaveValue('Checklist for A');

  // Delay and fail POST /channels/{secA.key}/messages, switch to channel B while in flight, and type in B.
  let releaseFail!: () => void;
  const failGate = new Promise<void>((resolve) => {
    releaseFail = resolve;
  });
  await page.route(`**/api/v1/channels/${encodeURIComponent(secA.key)}/messages`, async (route) => {
    if (route.request().method() === 'POST') {
      await failGate;
      await route.fulfill({
        status: 503,
        contentType: 'application/json',
        body: JSON.stringify({ detail: 'Temporary send outage' }),
      });
      return;
    }
    await route.continue();
  });

  await page.locator('.chat-main .chat-composer').getByRole('button', { name: 'Send' }).click();
  // Immediately switch to channel B and type something new.
  await page.goto(`/#/chat/${secB.key}`);
  const boxB = page.locator('.chat-main .chat-composer textarea');
  await boxB.fill('Working in B');

  // Now let channel A's send fail.
  releaseFail();
  await expect(page.getByText('Temporary send outage', { exact: true })).toBeVisible();

  // Channel B's composer must NOT be overwritten by channel A's failed text or file!
  await expect(boxB).toHaveValue('Working in B');
  await expect(page.locator('.chat-main .chat-composer').getByRole('list', { name: 'Files to send' })).toHaveCount(0);

  // Returning to channel A shows the restored text and staged file.
  await page.goto(`/#/chat/${secA.key}`);
  await expect(page.locator('.chat-main .chat-composer textarea')).toHaveValue('Checklist for A');
  await expect(page.locator('.chat-main .chat-composer').getByRole('list', { name: 'Files to send' }).getByText('release-notes.pdf')).toBeVisible();

  // Explicit removal still calls DELETE /message-files/{id}.
  const deletePromise = page.waitForRequest((req) => req.method() === 'DELETE' && /\/api\/v1\/message-files\//.test(req.url()));
  await page.locator('.chat-main .chat-composer').getByRole('button', { name: 'Remove release-notes.pdf' }).click();
  await deletePromise;
  await expect(page.locator('.chat-main .chat-composer').getByRole('list', { name: 'Files to send' })).toHaveCount(0);
});
