// @vitest-environment happy-dom
import { flushSync, mount, unmount } from 'svelte';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { board } from '../../lib/store.svelte';
import { post, put } from '../../lib/api';
import ConnectAgent from './ConnectAgent.svelte';

vi.mock('../../lib/api', async (original) => ({
  ...await original<typeof import('../../lib/api')>(),
  post: vi.fn(async () => ({ token: 'test-token' })),
  put: vi.fn(async () => ({})),
}));

const ownerMe = {
  account: { id: 'P1', handle: 'alex', display_name: 'Alex', kind: 'person', role: 'owner' },
  scopes: ['admin'],
  prefs: {},
  token_id: 'T1',
  access: { all: true, level: 'edit', manage: true, general: true, sections: {}, lists: {} },
} as const;

let target: HTMLDivElement;

beforeEach(() => {
  vi.mocked(post).mockReset();
  vi.mocked(post).mockResolvedValue({ token: 'test-token' });
  vi.mocked(put).mockReset();
  vi.mocked(put).mockResolvedValue({});
  target = document.createElement('div');
  document.body.appendChild(target);
  board.me = { ...ownerMe, scopes: [...ownerMe.scopes], prefs: {}, access: { ...ownerMe.access, sections: {}, lists: {} } };
  board.sections = [{ id: 'S1', name: 'Product', slug: 'product', position: 0, audience: 'work', created_at: '2026-01-01T00:00:00Z', archived_at: null }];
  board.lists = {
    L1: { id: 'L1', section_id: 'S1', name: 'Q4 Launch', slug: 'q4-launch', position: 0, default_status_id: null, created_at: '2026-01-01T00:00:00Z', archived_at: null, statuses: [] },
  };
});

afterEach(() => {
  board.sections = [];
  board.lists = {};
  target.remove();
});

it('points a newly connected MCP agent to the core work tool and uses plain-English guide copy', async () => {
  const agent = { id: 'A1', handle: 'my-agent', display_name: 'My Agent', kind: 'agent' } as const;
  const app = mount(ConnectAgent, {
    target, props: { agents: [agent], preset: agent.id, onclose: vi.fn(), oncreated: vi.fn() },
  });
  try {
    const mcpRadio = target.querySelector<HTMLInputElement>('input[type="radio"][value="mcp"]')!;
    expect(mcpRadio.hasAttribute('aria-label')).toBe(false);
    expect(mcpRadio.closest('label')?.textContent).toContain('Let my agent use Slate');
    expect(mcpRadio.closest('label')?.textContent).toContain('Add Slate to its app with an API token or MCP connector.');

    mcpRadio.click();
    flushSync();

    const nextBtn = Array.from(target.querySelectorAll('button')).find((b) => b.textContent?.trim() === 'Next')!;
    expect(nextBtn.disabled).toBe(false);
    nextBtn.click();
    flushSync();

    target.querySelector<HTMLInputElement>('input[value="all"]')!.click();
    flushSync();
    target.querySelector('form')!.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    await vi.waitFor(() => expect(target.querySelector('[aria-label="Token"]')).not.toBeNull());
    expect(post).toHaveBeenCalledWith('/accounts/A1/tokens', { label: null, scopes: ['write'] });
    expect(target.textContent).toContain('slate_work next');
    expect(target.textContent).not.toContain('slate_checkin');
    expect(target.textContent).not.toContain('docs/agents/quickstart.md');
  } finally {
    await unmount(app);
  }
});

it('hides "Everything its role allows" for a new MCP guest in Step 2 and explains why Create token waits', async () => {
  const app = mount(ConnectAgent, {
    target, props: { agents: [], onclose: vi.fn(), oncreated: vi.fn() },
  });
  try {
    expect(target.querySelector('.wizard-step.current')?.textContent).toContain('Method');
    target.querySelector<HTMLInputElement>('input[type="radio"][value="mcp"]')!.click();
    flushSync();

    const nameInput = target.querySelector<HTMLInputElement>('input[placeholder="Research bot"]')!;
    nameInput.value = 'Research bot';
    nameInput.dispatchEvent(new Event('input', { bubbles: true }));
    flushSync();

    const nextBtn = Array.from(target.querySelectorAll('button')).find((b) => b.textContent?.trim() === 'Next')!;
    nextBtn.click();
    flushSync();

    expect(target.querySelector('.wizard-step.current')?.textContent).toContain('Access');
    expect(target.textContent).not.toContain('Everything its role allows');
    expect(target.textContent).toContain('Selected lists (Required)');
    expect(target.textContent).toContain('Pick at least 1 list to continue');

    const submitBtn = Array.from(target.querySelectorAll('button')).find((b) => b.textContent?.trim() === 'Create token')!;
    expect(submitBtn.disabled).toBe(true);

    target.querySelector<HTMLInputElement>('.reach-list input[type="checkbox"]')!.click();
    flushSync();

    expect(submitBtn.disabled).toBe(false);
    expect(target.textContent).not.toContain('Pick at least 1 list to continue');
  } finally {
    await unmount(app);
  }
});

it('supports roving tabindex and ArrowRight/ArrowLeft/Home/End keyboard navigation on snippet tabs', async () => {
  const agent = { id: 'A1', handle: 'my-agent', display_name: 'My Agent', kind: 'agent' } as const;
  const app = mount(ConnectAgent, {
    target, props: { agents: [agent], preset: agent.id, onclose: vi.fn(), oncreated: vi.fn() },
  });
  try {
    target.querySelector<HTMLInputElement>('input[type="radio"][value="mcp"]')!.click();
    flushSync();
    Array.from(target.querySelectorAll('button')).find((b) => b.textContent?.trim() === 'Next')!.click();
    flushSync();
    target.querySelector<HTMLInputElement>('input[value="all"]')!.click();
    flushSync();
    target.querySelector('form')!.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    await vi.waitFor(() => expect(target.querySelector('[role="tablist"]')).not.toBeNull());

    const tabs = Array.from(target.querySelectorAll<HTMLButtonElement>('[role="tab"]'));
    expect(tabs.length).toBeGreaterThanOrEqual(4);
    expect(tabs[0].getAttribute('tabindex')).toBe('0');
    expect(tabs[1].getAttribute('tabindex')).toBe('-1');
    expect(tabs[0].getAttribute('aria-controls')).toBe('snippet-panel-claude');

    tabs[0].focus();
    tabs[0].dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowRight', bubbles: true }));
    flushSync();
    await vi.waitFor(() => expect(document.activeElement).toBe(tabs[1]));
    expect(tabs[1].getAttribute('aria-selected')).toBe('true');
    expect(tabs[1].getAttribute('tabindex')).toBe('0');
    expect(tabs[0].getAttribute('tabindex')).toBe('-1');

    tabs[1].dispatchEvent(new KeyboardEvent('keydown', { key: 'End', bubbles: true }));
    flushSync();
    const last = tabs[tabs.length - 1];
    await vi.waitFor(() => expect(document.activeElement).toBe(last));
    expect(last.getAttribute('aria-selected')).toBe('true');

    last.dispatchEvent(new KeyboardEvent('keydown', { key: 'Home', bubbles: true }));
    flushSync();
    await vi.waitFor(() => expect(document.activeElement).toBe(tabs[0]));
    expect(tabs[0].getAttribute('aria-selected')).toBe('true');

    tabs[0].dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowLeft', bubbles: true }));
    flushSync();
    await vi.waitFor(() => expect(document.activeElement).toBe(last));
    expect(last.getAttribute('aria-selected')).toBe('true');
  } finally {
    await unmount(app);
  }
});
