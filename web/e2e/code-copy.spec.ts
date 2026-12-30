// Fenced code and text blocks in rendered Markdown (card conversations, descriptions, chat
// messages and doc discussions) carry a slim top bar with a one-click Copy button.
import { expect, test } from '@playwright/test';
import { api, seed, signIn } from './support';

test('card conversation and description fenced blocks copy cleanly without covering line 1 or triggering edit mode', async ({
  page,
  context,
}) => {
  await context.grantPermissions(['clipboard-read', 'clipboard-write']);
  seed();

  const section = await api<{ id: string }>('POST', '/sections', { name: 'Code Copy', audience: 'work' });
  const list = await api<{ id: string }>('POST', '/lists', { section_id: section.id, name: 'Snippets' });
  const descSnippet = 'echo "hello from description"';
  const item = await api<{ id: string }>('POST', '/items', {
    list_id: list.id,
    title: 'Review deploy snippets',
    body_md: `Run this check first:\n\n\`\`\`bash\n${descSnippet}\n\`\`\``,
  });

  const blockOne = 'Line one of the prompt\nLine two with details';
  const blockTwo =
    'const longCommand = "select id, title, status_id, updated_at from items where archived_at is null order by updated_at desc limit 50";';
  await api('POST', `/items/${item.id}/comments`, {
    body_md: `Two snippets to copy:\n\n\`\`\`\n${blockOne}\n\`\`\`\n\n\`\`\`ts\n${blockTwo}\n\`\`\``,
  });

  await signIn(page);
  await page.goto(`/#/list/${list.id}?task=${item.id}`);

  const tw = page.locator('.tw');
  await expect(tw).toBeVisible();

  // 1. Card conversation comment: two fenced blocks, each with its own top bar and Copy button.
  const commentBlocks = tw.locator('.comment .md-code');
  await expect(commentBlocks).toHaveCount(2);

  const firstBlock = commentBlocks.nth(0);
  const secondBlock = commentBlocks.nth(1);
  await expect(firstBlock.locator('.md-code-lang')).toHaveCount(0);
  await expect(secondBlock.locator('.md-code-lang')).toHaveText('ts');

  // Top bar sits strictly above <pre> (never overlapping line 1).
  const barBox = (await secondBlock.locator('.md-code-bar').boundingBox())!;
  const preBox = (await secondBlock.locator('pre').boundingBox())!;
  expect(barBox.y + barBox.height).toBeLessThanOrEqual(preBox.y + 1);

  // Horizontal scrolling inside <pre> keeps the Copy button pinned inside the block header.
  const secondPre = secondBlock.locator('pre');
  await secondPre.evaluate((el) => {
    el.scrollLeft = 400;
  });
  const blockBox = (await secondBlock.boundingBox())!;
  const copyBtn2 = secondBlock.locator('button.md-code-copy');
  const btnBoxAfterScroll = (await copyBtn2.boundingBox())!;
  expect(btnBoxAfterScroll.x + btnBoxAfterScroll.width).toBeLessThanOrEqual(blockBox.x + blockBox.width + 1);
  expect(btnBoxAfterScroll.x).toBeGreaterThanOrEqual(blockBox.x);

  // Clicking Copy on block 1 copies its exact text (no button label) and shows Copied.
  const copyBtn1 = firstBlock.locator('button.md-code-copy');
  await copyBtn1.click();
  await expect(copyBtn1).toHaveAttribute('data-copied', 'true');
  await expect(copyBtn1).toHaveText('Copied');
  await expect(copyBtn2).toHaveText('Copy');
  expect((await page.evaluate(() => navigator.clipboard.readText())).replace(/\r\n/g, '\n')).toBe(blockOne);

  // Clicking Copy on block 2 copies block 2's text independently.
  await copyBtn2.click();
  await expect(copyBtn2).toHaveAttribute('data-copied', 'true');
  await expect(copyBtn2).toHaveText('Copied');
  expect(await page.evaluate(() => navigator.clipboard.readText())).toBe(blockTwo);

  // 2. Card description (AutoText): clicking Copy copies the snippet without entering edit mode.
  const descBlock = tw.locator('.autotext .md-code').first();
  await expect(descBlock).toBeVisible();
  await expect(descBlock.locator('.md-code-lang')).toHaveText('bash');
  const descCopy = descBlock.locator('button.md-code-copy');
  await descCopy.click();
  await expect(descCopy).toHaveAttribute('data-copied', 'true');
  await expect(descCopy).toHaveText('Copied');
  expect(await page.evaluate(() => navigator.clipboard.readText())).toBe(descSnippet);
  // Still in rendered view, not switched to the textarea editor.
  await expect(tw.locator('.autotext .md.rendered')).toBeVisible();
  await expect(tw.locator('.autotext textarea')).toHaveCount(0);

  // Clicking the header bar background outside the button also keeps AutoText out of edit mode.
  await descBlock.locator('.md-code-lang').click();
  await expect(tw.locator('.autotext .md.rendered')).toBeVisible();
  await expect(tw.locator('.autotext textarea')).toHaveCount(0);

  await api('PATCH', `/sections/${section.id}`, { archived: true });
});

test('chat messages and doc discussions copy fenced blocks', async ({ page, context }) => {
  await context.grantPermissions(['clipboard-read', 'clipboard-write']);
  seed();

  const chatSnippet = 'curl -s http://127.0.0.1:8000/healthz';
  const docSnippet = 'slate migrate && slate serve';

  const section = await api<{ id: string }>('POST', '/sections', { name: 'Chat Docs Copy', audience: 'work' });
  await api('POST', `/channels/section:${section.id}/messages`, {
    body_md: `Check health:\n\n\`\`\`sh\n${chatSnippet}\n\`\`\``,
  });
  const doc = await api<{ id: string }>('POST', '/docs', {
    section_id: section.id,
    title: 'Runbook notes',
    body_md: 'Short guide.',
  });
  await api('POST', `/docs/${doc.id}/comments`, {
    body_md: `Startup command:\n\n\`\`\`\n${docSnippet}\n\`\`\``,
  });

  await signIn(page);

  // Chat message copy button.
  await page.goto(`/#/chat/section:${section.id}`);
  const chatCopy = page.locator('.chat-body .md-code button.md-code-copy').first();
  await expect(chatCopy).toBeVisible();
  await chatCopy.click();
  await expect(chatCopy).toHaveAttribute('data-copied', 'true');
  await expect(chatCopy).toHaveText('Copied');
  expect(await page.evaluate(() => navigator.clipboard.readText())).toBe(chatSnippet);

  // Doc discussion copy button.
  await page.goto(`/#/docs/${doc.id}`);
  await page.getByRole('button', { name: 'Discussion' }).click();
  const docCopy = page.locator('.dd-body .md-code button.md-code-copy').first();
  await expect(docCopy).toBeVisible();
  await docCopy.click();
  await expect(docCopy).toHaveAttribute('data-copied', 'true');
  await expect(docCopy).toHaveText('Copied');
  expect(await page.evaluate(() => navigator.clipboard.readText())).toBe(docSnippet);

  await api('PATCH', `/sections/${section.id}`, { archived: true });
});
