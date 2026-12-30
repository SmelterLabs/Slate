// Fenced code and text blocks in rendered Markdown (card conversations, descriptions, chat
// messages, doc discussions and doc history previews) carry a slim top bar with a one-click Copy
// button, and stay intact when content re-renders in place.
import { expect, test } from '@playwright/test';
import { api, seed, signIn, streamLive } from './support';

const readClipboard = (page: import('@playwright/test').Page) =>
  page.evaluate(() => navigator.clipboard.readText()).then((s) => s.replace(/\r\n/g, '\n'));

test('card conversation and description fenced blocks copy cleanly and survive in-place comment edits', async ({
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
  const comment = await api<{ id: string }>('POST', `/items/${item.id}/comments`, {
    body_md: `Two snippets to copy:\n\n\`\`\`\n${blockOne}\n\`\`\`\n\n\`\`\`ts\n${blockTwo}\n\`\`\``,
  });

  await signIn(page);
  await page.goto(`/#/list/${list.id}?task=${item.id}`);
  await streamLive(page);

  const tw = page.locator('.tw');
  await expect(tw).toBeVisible();

  // 1. Card conversation comment: two fenced blocks, each with its own top bar and Copy button.
  const commentEl = tw.locator(`.comment[data-comment="${comment.id}"]`);
  const commentBlocks = commentEl.locator('.md-code');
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
  expect(await readClipboard(page)).toBe(blockOne);

  // Clicking Copy on block 2 copies block 2's text independently.
  await copyBtn2.click();
  await expect(copyBtn2).toHaveAttribute('data-copied', 'true');
  await expect(copyBtn2).toHaveText('Copied');
  expect(await readClipboard(page)).toBe(blockTwo);

  // Editing the displayed comment in place replaces both blocks cleanly with one fresh bar.
  const updatedCommentSnippet = 'SELECT count(*) FROM items;';
  await api('PATCH', `/comments/${comment.id}`, {
    body_md: `Updated query:\n\n\`\`\`sql\n${updatedCommentSnippet}\n\`\`\``,
  });
  await expect(commentEl.locator('.md-code')).toHaveCount(1);
  await expect(commentEl.locator('.md-code-bar')).toHaveCount(1);
  await expect(commentEl.locator('.md-code-lang')).toHaveText('sql');
  await expect(commentEl.locator('.md.text')).not.toContainText('Two snippets to copy');
  const updatedCommentCopy = commentEl.locator('button.md-code-copy');
  await updatedCommentCopy.click();
  await expect(updatedCommentCopy).toHaveAttribute('data-copied', 'true');
  expect(await readClipboard(page)).toBe(updatedCommentSnippet);

  // 2. Card description (AutoText): clicking Copy copies the snippet without entering edit mode.
  const descBlock = tw.locator('.autotext .md-code').first();
  await expect(descBlock).toBeVisible();
  await expect(descBlock.locator('.md-code-lang')).toHaveText('bash');
  const descCopy = descBlock.locator('button.md-code-copy');
  await descCopy.click();
  await expect(descCopy).toHaveAttribute('data-copied', 'true');
  await expect(descCopy).toHaveText('Copied');
  expect(await readClipboard(page)).toBe(descSnippet);
  // Still in rendered view, not switched to the textarea editor.
  await expect(tw.locator('.autotext .md.rendered')).toBeVisible();
  await expect(tw.locator('.autotext textarea')).toHaveCount(0);

  // Clicking the header bar background outside the button also keeps AutoText out of edit mode.
  await descBlock.locator('.md-code-lang').click();
  await expect(tw.locator('.autotext .md.rendered')).toBeVisible();
  await expect(tw.locator('.autotext textarea')).toHaveCount(0);

  await api('PATCH', `/sections/${section.id}`, { archived: true });
});

test('chat messages, doc discussions, and doc history previews copy fenced blocks and update cleanly in place', async ({
  page,
  context,
}) => {
  await context.grantPermissions(['clipboard-read', 'clipboard-write']);
  seed();

  const chatSnippetV1 = 'curl -s http://127.0.0.1:8000/healthz';
  const chatSnippetV2 = 'curl -sf http://127.0.0.1:8000/healthz | jq .status';
  const leadingV1 = '{"phase": "initial"}';
  const leadingV2 = '{"phase": "updated"}';
  const docSnippet = 'slate migrate && slate serve';
  const rev1Snippet = 'echo "version one"';
  const rev2Snippet = 'SELECT 2 AS version_no;';

  const section = await api<{ id: string }>('POST', '/sections', { name: 'Chat Docs Copy', audience: 'work' });
  const trailingMsg = await api<{ id: string }>('POST', `/channels/section:${section.id}/messages`, {
    body_md: `Check health:\n\n\`\`\`sh\n${chatSnippetV1}\n\`\`\``,
  });
  const leadingMsg = await api<{ id: string }>('POST', `/channels/section:${section.id}/messages`, {
    body_md: `\`\`\`json\n${leadingV1}\n\`\`\`\n\nOriginal status note.`,
  });
  const doc = await api<{ id: string }>('POST', '/docs', {
    section_id: section.id,
    title: 'Runbook notes',
    body_md: `\`\`\`sh\n${rev1Snippet}\n\`\`\``,
  });
  await api('PATCH', `/docs/${doc.id}`, { new_version: true, note: 'First version' });
  await api('PATCH', `/docs/${doc.id}`, {
    body_md: `\`\`\`sql\n${rev2Snippet}\n\`\`\``,
  });
  await api('POST', `/docs/${doc.id}/comments`, {
    body_md: `Startup command:\n\n\`\`\`\n${docSnippet}\n\`\`\``,
  });

  await signIn(page);

  // 1. Chat messages: copy initial block, then edit messages ending and starting with fenced blocks live.
  await page.goto(`/#/chat/section:${section.id}`);
  await streamLive(page);

  const trailingEl = page.locator(`.chat-msg[data-message="${trailingMsg.id}"]`);
  const leadingEl = page.locator(`.chat-msg[data-message="${leadingMsg.id}"]`);
  await expect(trailingEl.locator('.md-code')).toHaveCount(1);
  await expect(leadingEl.locator('.md-code')).toHaveCount(1);

  const chatCopy = trailingEl.locator('button.md-code-copy');
  await chatCopy.click();
  await expect(chatCopy).toHaveAttribute('data-copied', 'true');
  await expect(chatCopy).toHaveText('Copied');
  expect(await readClipboard(page)).toBe(chatSnippetV1);

  // Remote edit to message ending in a fenced block: body stays visible, no duplicate or stale bars.
  await api('PATCH', `/messages/${trailingMsg.id}`, {
    body_md: `Updated health check:\n\n\`\`\`bash\n${chatSnippetV2}\n\`\`\``,
  });
  await expect(trailingEl.locator('.chat-body')).toContainText('Updated health check:');
  await expect(trailingEl.locator('.chat-body')).not.toContainText('Check health:');
  await expect(trailingEl.locator('.chat-edited')).toContainText('(edited)');
  await expect(trailingEl.locator('.md-code')).toHaveCount(1);
  await expect(trailingEl.locator('.md-code-bar')).toHaveCount(1);
  await expect(trailingEl.locator('.md-code-lang')).toHaveText('bash');
  await trailingEl.locator('button.md-code-copy').click();
  await expect(trailingEl.locator('button.md-code-copy')).toHaveAttribute('data-copied', 'true');
  expect(await readClipboard(page)).toBe(chatSnippetV2);

  // Remote edit to message starting with a fenced block: old bar and old text are completely replaced.
  await api('PATCH', `/messages/${leadingMsg.id}`, {
    body_md: `\`\`\`json\n${leadingV2}\n\`\`\`\n\nRevised status note.`,
  });
  await expect(leadingEl.locator('.chat-body')).toContainText('Revised status note.');
  await expect(leadingEl.locator('.chat-body')).not.toContainText('Original status note.');
  await expect(leadingEl.locator('.md-code')).toHaveCount(1);
  await expect(leadingEl.locator('.md-code-bar')).toHaveCount(1);
  await leadingEl.locator('button.md-code-copy').click();
  await expect(leadingEl.locator('button.md-code-copy')).toHaveAttribute('data-copied', 'true');
  expect(await readClipboard(page)).toBe(leadingV2);

  // 2. Doc discussion copy button.
  await page.goto(`/#/docs/${doc.id}`);
  await page.getByRole('button', { name: 'Discussion', exact: true }).click();
  const docCopy = page.locator('.dd-body .md-code button.md-code-copy').first();
  await expect(docCopy).toBeVisible();
  await docCopy.click();
  await expect(docCopy).toHaveAttribute('data-copied', 'true');
  await expect(docCopy).toHaveText('Copied');
  expect(await readClipboard(page)).toBe(docSnippet);

  // 3. Doc history "How it read": switching versions replaces fenced blocks without leaving stale Copy bars.
  await page.getByRole('button', { name: 'Page history', exact: true }).click();
  await page.getByRole('tab', { name: 'How it read' }).click();
  const preview = page.locator('.dh-preview');
  await expect(preview.locator('.md-code')).toHaveCount(1);
  await expect(preview.locator('.md-code-bar')).toHaveCount(1);
  await expect(preview.locator('.md-code-lang')).toHaveText('sh');
  await preview.locator('button.md-code-copy').click();
  expect(await readClipboard(page)).toBe(rev1Snippet);

  // Switch to v2 (same block index, different fenced block): zero stale bars.
  await page.locator('.dh-list button', { hasText: 'v2' }).click();
  await expect(preview.locator('.md-code')).toHaveCount(1);
  await expect(preview.locator('.md-code-bar')).toHaveCount(1);
  await expect(preview.locator('.md-code-lang')).toHaveText('sql');
  await preview.locator('button.md-code-copy').click();
  expect(await readClipboard(page)).toBe(rev2Snippet);

  // Switch back to v1: still exactly one block and bar.
  await page.locator('.dh-list button', { hasText: 'v1' }).click();
  await expect(preview.locator('.md-code')).toHaveCount(1);
  await expect(preview.locator('.md-code-bar')).toHaveCount(1);
  await expect(preview.locator('.md-code-lang')).toHaveText('sh');
  await preview.locator('button.md-code-copy').click();
  expect(await readClipboard(page)).toBe(rev1Snippet);

  await api('PATCH', `/sections/${section.id}`, { archived: true });
});
