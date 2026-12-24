// @vitest-environment happy-dom
import { flushSync, mount, unmount } from 'svelte';
import { beforeEach, expect, it, vi } from 'vitest';
import { board } from '../../lib/store.svelte';
import { get, patch, post, put } from '../../lib/api';
import ConnectAgent from './ConnectAgent.svelte';

vi.mock('../../lib/api', async (original) => ({
  ...await original<typeof import('../../lib/api')>(),
  get: vi.fn(async (path: string) => (path.startsWith('/agent-connections') ? { connections: [] } : [])),
  patch: vi.fn(async () => ({})),
  post: vi.fn(async () => ({ token: 'test-token' })),
  put: vi.fn(async () => ({})),
}));

function setupMultiSectionBoard() {
  board.me = {
    account: { id: 'P1', handle: 'alex', display_name: 'Alex', kind: 'person', role: 'owner' },
    scopes: ['admin'], prefs: {}, token_id: 'T1',
    access: { all: true, level: 'edit', manage: true, general: true, sections: {}, lists: {} },
  };
  board.sections = [
    { id: 'S1', name: 'Personal', position: 0 },
    { id: 'S2', name: 'Work', position: 1 },
  ] as typeof board.sections;
  board.lists = {
    L1: { id: 'L1', section_id: 'S1', name: 'Home', position: 0, statuses: [] },
    L2: { id: 'L2', section_id: 'S1', name: 'Errands', position: 1, statuses: [] },
    L3: { id: 'L3', section_id: 'S2', name: 'Roadmap', position: 0, statuses: [] },
  } as unknown as typeof board.lists;
}

beforeEach(() => {
  vi.clearAllMocks();
  setupMultiSectionBoard();
});

it('points a newly connected MCP agent to the core work tool', async () => {
  const agent = { id: 'A1', handle: 'my-agent', display_name: 'My Agent', kind: 'agent' } as const;
  const target = document.createElement('div');
  document.body.appendChild(target);
  const app = mount(ConnectAgent, {
    target, props: { agents: [agent], preset: agent.id, intent: 'mcp', onclose: vi.fn(), oncreated: vi.fn() },
  });
  try {
    expect(target.querySelector<HTMLInputElement>('[aria-label="Let my agent use Slate"]')!.checked).toBe(true);
    target.querySelector<HTMLInputElement>('input[value="all"]')!.click();
    flushSync();
    target.querySelector('form')!.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    await vi.waitFor(() => expect(target.querySelector('[aria-label="Token"]')).not.toBeNull());
    expect(post).toHaveBeenCalledWith('/accounts/A1/tokens', { label: null, scopes: ['write'] });
    expect(target.textContent).toContain('read-only');
    expect(target.textContent).toContain('Nothing is claimed or completed');
    expect(target.querySelector('.snippet pre')?.textContent).not.toContain('test-token');
    expect(target.textContent).not.toContain('slate_work next');
    expect(target.textContent).not.toContain('slate_item report');
    expect(target.textContent).not.toContain('docs/agents/quickstart.md');
  } finally {
    await unmount(app);
    target.remove();
  }
});

it('pre-selects local method from intent and allows existing manual agents without list checkboxes', async () => {
  const agent = { id: 'A1', handle: 'my-agent', display_name: 'My Agent', kind: 'agent' } as const;
  const target = document.createElement('div');
  document.body.appendChild(target);
  board.me = {
    account: { id: 'P1', handle: 'alex', display_name: 'Alex', kind: 'person', role: 'owner' },
    scopes: ['admin'], prefs: {}, token_id: 'T1',
    access: { all: true, level: 'edit', manage: true, general: true, sections: {}, lists: {} },
  };
  const app = mount(ConnectAgent, {
    target, props: { agents: [agent], preset: agent.id, intent: 'local', onclose: vi.fn(), oncreated: vi.fn() },
  });
  try {
    expect(target.querySelector<HTMLInputElement>('[aria-label="Let Slate start my agent"]')!.checked).toBe(true);
    target.querySelector<HTMLInputElement>('[aria-label="I will pass tasks to it myself"]')!.click();
    flushSync();
    expect(target.querySelector('[aria-label="Selected lists"]')).toBeNull();
    const submit = target.querySelector<HTMLButtonElement>('button.primary')!;
    expect(submit.disabled).toBe(false);
  } finally {
    await unmount(app);
    target.remove();
  }
});

it('filters lists by selected project, resets checks on switch, and submits atomically', async () => {
  vi.mocked(post).mockImplementation(async (path: string) => {
    if (path === '/accounts') {
      return { id: 'A2', handle: 'research-bot', display_name: 'Research Bot', kind: 'agent', role: 'guest', wake: 'manual' };
    }
    if (path === '/agent-connections/pairings') {
      return {
        connection: { id: 'C1', account_id: 'A2', label: 'My computer', state: 'waiting', capabilities: [], last_seen_at: null, verified_at: null, detail: '', expires_at: new Date(Date.now() + 600_000).toISOString() },
        code: 'code-123',
        expires_at: new Date(Date.now() + 600_000).toISOString(),
      };
    }
    return {};
  });

  const target = document.createElement('div');
  document.body.appendChild(target);
  const app = mount(ConnectAgent, {
    target, props: { agents: [], onclose: vi.fn(), oncreated: vi.fn() },
  });
  try {
    target.querySelector<HTMLInputElement>('[aria-label="Let Slate start my agent"]')!.click();
    flushSync();

    const nameInput = target.querySelector<HTMLInputElement>('input[placeholder="Research bot"]')!;
    nameInput.value = 'Research Bot';
    nameInput.dispatchEvent(new Event('input', { bubbles: true }));
    flushSync();

    const projectSelect = target.querySelector<HTMLSelectElement>('select[aria-label="Project"]')!;
    expect(projectSelect.value).toBe('S1');
    expect(target.textContent).toContain('Lists in Personal');
    expect(target.textContent).toContain('Home');
    expect(target.textContent).toContain('Errands');
    expect(target.textContent).not.toContain('Roadmap');

    // Check Home in Personal, then switch project to Work: checks must reset.
    const homeCb = target.querySelector<HTMLInputElement>('input[type="checkbox"][value="L1"]')!;
    homeCb.click();
    flushSync();
    expect(homeCb.checked).toBe(true);

    projectSelect.value = 'S2';
    projectSelect.dispatchEvent(new Event('change', { bubbles: true }));
    flushSync();
    expect(target.textContent).toContain('Lists in Work');
    expect(target.textContent).toContain('Roadmap');
    expect(target.textContent).not.toContain('Home');

    const submitBtn = target.querySelector<HTMLButtonElement>('button.primary')!;
    expect(submitBtn.disabled).toBe(true);

    // Switch back to Personal and check both Home and Errands.
    projectSelect.value = 'S1';
    projectSelect.dispatchEvent(new Event('change', { bubbles: true }));
    flushSync();
    target.querySelector<HTMLInputElement>('input[type="checkbox"][value="L1"]')!.click();
    target.querySelector<HTMLInputElement>('input[type="checkbox"][value="L2"]')!.click();
    flushSync();
    expect(submitBtn.disabled).toBe(false);

    target.querySelector('form')!.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    await vi.waitFor(() => expect(vi.mocked(post)).toHaveBeenCalledTimes(2));

    expect(post).toHaveBeenNthCalledWith(1, '/accounts', {
      handle: 'research-bot',
      display_name: 'Research Bot',
      kind: 'agent',
      role: 'guest',
      wake: 'manual',
      initial_shares: { list_ids: ['L1', 'L2'], level: 'edit' },
    });
    expect(post).toHaveBeenNthCalledWith(2, '/agent-connections/pairings', {
      account_id: 'A2',
      label: 'My computer',
      list_ids: ['L1', 'L2'],
    });
    expect(put).not.toHaveBeenCalled();
  } finally {
    await unmount(app);
    target.remove();
  }
});

it('hides the list picker and allows immediate submit for existing manual agent', async () => {
  const agent = { id: 'A1', handle: 'my-agent', display_name: 'My Agent', kind: 'agent', role: 'guest', wake: 'push' } as const;
  vi.mocked(patch).mockResolvedValue({ ...agent, wake: 'manual' });
  const target = document.createElement('div');
  document.body.appendChild(target);
  const app = mount(ConnectAgent, {
    target, props: { agents: [agent], preset: agent.id, onclose: vi.fn(), oncreated: vi.fn() },
  });
  try {
    target.querySelector<HTMLInputElement>('[aria-label="I will pass tasks to it myself"]')!.click();
    flushSync();

    expect(target.querySelector('fieldset.reach')).toBeNull();
    expect(target.querySelectorAll('input[type="checkbox"]').length).toBe(0);
    const submitBtn = target.querySelector<HTMLButtonElement>('button.primary')!;
    expect(submitBtn.disabled).toBe(false);

    target.querySelector('form')!.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    await vi.waitFor(() => expect(target.querySelector('[aria-label="Manual agent added"]')).not.toBeNull());
    expect(patch).toHaveBeenCalledWith('/accounts/A1', { wake: 'manual' });
    expect(post).not.toHaveBeenCalled();
    expect(put).not.toHaveBeenCalled();
  } finally {
    await unmount(app);
    target.remove();
  }
});

it('keeps multi-section list picking for new member MCP agents', async () => {
  const target = document.createElement('div');
  document.body.appendChild(target);
  const app = mount(ConnectAgent, {
    target, props: { agents: [], onclose: vi.fn(), oncreated: vi.fn() },
  });
  try {
    target.querySelector<HTMLInputElement>('[aria-label="Let my agent use Slate"]')!.click();
    flushSync();

    const roleSelect = target.querySelector<HTMLSelectElement>('select[aria-label="Agent role"]')!;
    roleSelect.value = 'member';
    roleSelect.dispatchEvent(new Event('change', { bubbles: true }));
    flushSync();

    expect(target.querySelector('select[aria-label="Project"]')).toBeNull();
    expect(target.textContent).toContain('Personal › Home');
    expect(target.textContent).toContain('Work › Roadmap');
  } finally {
    await unmount(app);
    target.remove();
  }
});

const MEMBER = {
  account: { id: 'M1', handle: 'member', display_name: 'Member', kind: 'person', role: 'member' },
  scopes: ['read', 'write'], prefs: {}, token_id: 'T2', allow_member_byo: true,
  access: { all: true, level: 'edit', manage: false, general: true, sections: {}, lists: {} },
} as unknown as NonNullable<typeof board.me>;
const MINE = { id: 'A1', handle: 'my-agent', display_name: 'My Agent', kind: 'agent', owner_account_id: 'M1' } as const;
const THEIRS = { id: 'A2', handle: 'other-agent', display_name: 'Other Agent', kind: 'agent', owner_account_id: 'M2' } as const;

/** The dialog on "I will pass tasks to it myself", as the owning member opens it on their agent. */
function manual(preset: string | null = MINE.id) {
  board.me = MEMBER;
  const target = document.createElement('div');
  document.body.appendChild(target);
  const app = mount(ConnectAgent, { target, props: { agents: [THEIRS, MINE], preset, intent: 'manual', onclose: vi.fn(), oncreated: vi.fn() } });
  flushSync();
  const submit = () => target.querySelector('form')!.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
  return { target, submit, close: async () => { await unmount(app); target.remove(); } };
}

it('confirms an owner’s switch to manual from the reply, without the admins’ account list', async () => {
  vi.mocked(patch).mockResolvedValue({ ...MINE, wake: 'manual' });
  vi.mocked(get).mockRejectedValue(new Error('this needs an admin'));
  const { target, submit, close } = manual();
  try {
    submit();
    await vi.waitFor(() => expect(target.querySelector('[aria-label="Manual agent added"]')).not.toBeNull());
    expect(patch).toHaveBeenCalledWith('/accounts/A1', { wake: 'manual' });
    expect(get).not.toHaveBeenCalled();
    expect(target.textContent).toContain('Agent set to manual delivery.');
  } finally {
    await close();
  }
});

it('says so when the reply does not show the change', async () => {
  vi.mocked(patch).mockResolvedValue({ ...MINE, wake: 'push' });
  const { target, submit, close } = manual();
  try {
    submit();
    await vi.waitFor(() => expect(target.textContent).toContain('could not be confirmed'));
    expect(target.querySelector('[aria-label="Manual agent added"]')).toBeNull();
  } finally {
    await close();
  }
});

it('offers a member only their own agents to connect', async () => {
  const { target, close } = manual(null);
  try {
    target.querySelector<HTMLInputElement>('input[type="radio"][value="existing"]')!.click();
    flushSync();
    expect([...target.querySelectorAll('label.field select option')].map((o) => o.textContent?.trim())).toEqual(['My Agent (@my-agent)']);
  } finally {
    await close();
  }
});
