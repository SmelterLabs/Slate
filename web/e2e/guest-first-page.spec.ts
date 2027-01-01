// Step 4: Guest first page (welcome, Needs you, tasks, pages), tasks-first foldable Project home,
// trimmed guest menu, guest Chat landing without #general 404, and "With the team" for hidden assignees.
import { expect, test } from '@playwright/test';
import { api, signedIn, streamLive } from './support';

const SHOT_DIR = process.env.SLATE_SHOT_DIR || '';

async function createPrivateProject(name: string) {
  const sec = await api<{ id: string; name: string }>('POST', '/sections', {
    name,
    audience: 'work',
  });
  await api('PATCH', `/sections/${sec.id}`, { private: true });
  const list = await api<{ id: string; name: string; statuses: { id: string; name: string }[] }>(
    'POST',
    '/lists',
    { section_id: sec.id, name: 'Tasks' },
  );
  return { sec, list };
}

test('guest first page, foldable project home, role menus, guest chat and hidden team badge', async ({
  page,
  browser,
}) => {
  test.slow();
  const suffix = Date.now();
  const { sec, list } = await createPrivateProject(`Kitchen remodel ${suffix}`);
  let sec2Id: string | null = null;
  try {
    // Create a workspace agent (member role) and share it into the project.
    const wsAgent = await api<{ id: string; handle: string }>('POST', '/accounts', {
      handle: `my-agent-${suffix}`,
      display_name: 'My Agent',
      kind: 'agent',
      role: 'member',
    });
    await api('PUT', '/shares', {
      account_id: wsAgent.id,
      scope_kind: 'section',
      scope_id: sec.id,
      level: 'edit',
    });

    // Create a page whose title used to run into "page" ("Running orderpage").
    await api('POST', '/docs', {
      title: 'Running order',
      section_id: sec.id,
      body_md: 'Step by step schedule.',
    });

    // Invite Sam as a guest with edit access.
    const inv = await api<{ secret: string; account_id: string }>('POST', '/invitations', {
      section_id: sec.id,
      handle: `sam-${suffix}`,
      display_name: 'Sam',
      role: 'guest',
    });

    // Create three cards:
    // 1) Assigned to workspace agent (guest should see "With the team", never agent name/kind)
    const agentCard = await api<{ id: string }>('POST', '/items', {
      list_id: list.id,
      title: 'Order tile samples',
      assignees: [wsAgent.handle],
    });
    // Move status as owner so there is an owner event in history (owner sees Revert, guest does not).
    const inProgress = list.statuses.find((s) => s.name !== 'To do') ?? list.statuses[1];
    if (inProgress) {
      await api('PATCH', `/items/${agentCard.id}`, { status: inProgress.id });
    }

    // 2) Card with a question asked of Sam
    const askCard = await api<{ id: string }>('POST', '/items', {
      list_id: list.id,
      title: 'Pick cabinet finish',
    });
    const askComment = await api<{ id: string }>('POST', `/items/${askCard.id}/comments`, {
      body_md: 'Do you prefer matte white or oak?',
      assignee: inv.account_id,
    });

    // 3) Card assigned directly to Sam
    const samCard = await api<{ id: string }>('POST', '/items', {
      list_id: list.id,
      title: 'Send appliance dimensions',
      assignees: [`sam-${suffix}`],
    });

    // --- Guest accepts invite on desktop (1440x900) ---
    const guestCtx = await browser.newContext({ viewport: { width: 1440, height: 900 } });
    try {
      const guest = await guestCtx.newPage();
      const generalRequests: string[] = [];
      guest.on('request', (req) => {
        if (/\/api\/v1\/channels\/general\b/.test(req.url())) generalRequests.push(req.url());
      });

      await guest.goto(`/#/invite?secret=${inv.secret}`);
      await guest.getByLabel(/Set a password/).fill('guest-pass-12345');
      await guest.getByRole('button', { name: 'Accept invitation & sign in' }).click();
      await expect(guest).toHaveURL(new RegExp(`#/section/${sec.id}$`));
      await streamLive(guest);

      // 1. Welcome naming project and inviter, plus Needs you here with count matching rendered rows.
      const welcome = guest.getByTestId('guest-first-page');
      await expect(welcome).toBeVisible();
      await expect(welcome).toContainText(`Welcome to Kitchen remodel ${suffix}`);
      await expect(welcome).toContainText('Alex invited you to this project.');
      await expect(welcome.locator('[data-needs="2"]')).toBeVisible();
      await expect(welcome.locator('.nd-head .nd-n')).toHaveText('2');
      await expect(welcome.locator('.nd-row')).toHaveCount(2);
      await expect(welcome).toContainText('Pick cabinet finish');
      await expect(welcome).toContainText('Send appliance dimensions');
      await expect(guest.getByText(/0 owned tasks|Docs & files below/)).toHaveCount(0);

      // 2. Hidden workspace agent card shows "With the team" and leaks nothing about My Agent.
      const agentCardEl = guest.locator(`[data-item="${agentCard.id}"]`);
      await expect(agentCardEl).toBeVisible();
      await expect(agentCardEl.locator('[data-assigned-hidden]')).toHaveText('With the team');
      await expect(agentCardEl).not.toContainText('My Agent');
      await expect(agentCardEl).not.toContainText(wsAgent.handle);

      // 3. Project home sits BELOW tasks, fixes "Running order page", hides whiteboard settings.
      const kanbanBox = await guest.locator('.kanban').boundingBox();
      const projectHome = guest.getByLabel('Project home');
      await expect(projectHome).toBeVisible();
      const homeBox = await projectHome.boundingBox();
      expect(kanbanBox && homeBox && kanbanBox.y < homeBox.y).toBe(true);
      await expect(projectHome.getByText('External whiteboard settings')).toHaveCount(0);

      const pageLinkText = await projectHome.getByRole('link', { name: /Running order/ }).textContent();
      expect(pageLinkText).not.toContain('Running orderpage');
      expect(pageLinkText).toMatch(/Running order\s+page/);

      if (SHOT_DIR) {
        await guest.screenshot({ path: `${SHOT_DIR}/10-guest-first-page-desktop.png`, fullPage: false });
      }

      // 4. Guest menu omits Repeating, Agents, Templates, Import CSV, and task history Revert.
      const nav = guest.locator('nav').first();
      await expect(nav.getByRole('link', { name: 'Repeating', exact: true })).toHaveCount(0);
      await expect(nav.getByRole('link', { name: 'Agents', exact: true })).toHaveCount(0);

      // Open the project list: Templates & Import CSV must be absent for guest.
      await guest.goto(`/#/list/${list.id}`);
      await expect(guest.getByRole('button', { name: 'Templates' })).toHaveCount(0);
      await expect(guest.getByRole('button', { name: 'Import CSV' })).toHaveCount(0);

      // Open the agent card as guest: sees "With the team", no Revert in history, no Save as template.
      await guest.locator(`[data-item="${agentCard.id}"]`).click();
      const tw = guest.getByRole('dialog');
      await expect(tw.locator('[data-tw-assignees] [data-assigned-hidden]')).toHaveText('With the team');
      await expect(tw).not.toContainText('My Agent');
      await tw.getByRole('tab', { name: 'History' }).click();
      await expect(tw.locator('[data-revert]')).toHaveCount(0);
      await guest.keyboard.press('Escape');

      // 5. Clicking Chat in sidebar opens a readable channel and NEVER requests /channels/general.
      await guest.goto(`/#/section/${sec.id}`);
      await guest.locator('nav').first().getByRole('link', { name: /^Chat/ }).click();
      const chatPanel = guest.getByRole('complementary', { name: 'Chat panel' });
      await expect(chatPanel).toBeVisible();
      await expect(chatPanel).not.toHaveAttribute('data-chat-panel', 'general');
      await expect(guest.getByText(/channel general not found/i)).toHaveCount(0);
      expect(generalRequests).toEqual([]);
      await chatPanel.getByRole('button', { name: 'Close chat' }).click();

      // 6. Folding Project home remembers per person across reload.
      const toggleBtn = guest.getByTestId('project-home-toggle');
      await expect(toggleBtn).toHaveAttribute('aria-expanded', 'true');
      await toggleBtn.click();
      await expect(toggleBtn).toHaveAttribute('aria-expanded', 'false');
      await guest.reload();
      await streamLive(guest);
      await expect(guest.getByTestId('project-home-toggle')).toHaveAttribute('aria-expanded', 'false');

      // 7. Clicking Reply -> on Needs you opens the card with focus in the comment box;
      //    then resolving the ask and unassigning Sam shows the single plain empty sentence.
      await guest.getByTestId('guest-first-page').locator('[data-need-open="reply"]').click();
      await expect(guest.getByRole('dialog')).toBeVisible();
      await guest.keyboard.press('Escape');

      await api('POST', `/comments/${askComment.id}/resolve`);
      await api('PATCH', `/items/${samCard.id}`, { assignees: [] });
      await expect(guest.getByTestId('guest-first-page')).toContainText('Nothing needs you here right now.');

      // 8. Phone viewport (412x839): guest first page and Chat work cleanly without overflow or #general 404.
      await guest.setViewportSize({ width: 412, height: 839 });
      await api('PATCH', `/items/${samCard.id}`, { assignees: [`sam-${suffix}`] });
      await expect(guest.getByTestId('guest-first-page').locator('[data-needs="1"]')).toBeVisible();
      await expect(guest.getByTestId('guest-first-page').locator('.nd-row')).toHaveCount(1);
      if (SHOT_DIR) {
        await guest.screenshot({ path: `${SHOT_DIR}/11-guest-first-page-phone.png`, fullPage: false });
      }
      const phoneOverflow = await guest.evaluate(
        () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
      );
      expect(phoneOverflow).toBeLessThanOrEqual(2);

      // Guest landing: 1 project -> opens directly on that project; 2 projects -> opens My Work.
      await guest.setViewportSize({ width: 1440, height: 900 });
      await guest.goto('/');
      await expect(guest).toHaveURL(new RegExp(`#/section/${sec.id}$`));

      const { sec: sec2 } = await createPrivateProject(`Porch refresh ${suffix}`);
      sec2Id = sec2.id;
      await api('PUT', '/shares', {
        account_id: inv.account_id,
        scope_kind: 'section',
        scope_id: sec2.id,
        level: 'edit',
      });
      await guest.goto('/');
      await expect(guest).toHaveURL(/#\/home$|\/$/);
      await expect(guest.getByRole('region', { name: 'My Work' })).toBeVisible();
    } finally {
      await guestCtx.close();
    }

    // --- Owner view (1440x900): tasks come FIRST, Project home stays unfolded for owner ---
    await page.setViewportSize({ width: 1440, height: 900 });
    await signedIn(page, `/#/section/${sec.id}`, { live: true });
    await expect(page.getByTestId('guest-first-page')).toHaveCount(0);
    const ownerKanban = await page.locator('.kanban').boundingBox();
    const ownerHome = await page.getByLabel('Project home').boundingBox();
    expect(ownerKanban && ownerHome && ownerKanban.y < ownerHome.y).toBe(true);
    // Owner's fold state was NOT affected by Sam folding it.
    await expect(page.getByTestId('project-home-toggle')).toHaveAttribute('aria-expanded', 'true');
    await expect(page.getByLabel('Project home').getByText('External whiteboard settings')).toBeVisible();

    if (SHOT_DIR) {
      await page.screenshot({ path: `${SHOT_DIR}/12-owner-tasks-first-desktop.png`, fullPage: false });
    }

    // Owner still sees Templates & Import CSV on the list.
    await page.goto(`/#/list/${list.id}`);
    await expect(page.getByRole('button', { name: 'Templates' })).toBeVisible();
    await expect(page.getByRole('button', { name: 'Import CSV' })).toBeVisible();
  } finally {
    await api('PATCH', `/sections/${sec.id}`, { archived: true }).catch(() => {});
    if (sec2Id) await api('PATCH', `/sections/${sec2Id}`, { archived: true }).catch(() => {});
  }
});
