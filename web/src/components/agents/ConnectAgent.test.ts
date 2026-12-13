// @vitest-environment happy-dom
import { flushSync, mount, unmount } from 'svelte';
import { expect, it, vi } from 'vitest';
import { board } from '../../lib/store.svelte';
import { post } from '../../lib/api';
import ConnectAgent from './ConnectAgent.svelte';

vi.mock('../../lib/api', async (original) => ({
  ...await original<typeof import('../../lib/api')>(),
  post: vi.fn(async () => ({ token: 'test-token' })),
}));

it('uses plain-English setup guidance after creating an MCP token and respects intent', async () => {
  const agent = { id: 'A1', handle: 'my-agent', display_name: 'My Agent', kind: 'agent' } as const;
  const target = document.createElement('div');
  document.body.appendChild(target);
  board.me = {
    account: { id: 'P1', handle: 'alex', display_name: 'Alex', kind: 'person', role: 'owner' },
    scopes: ['admin'], prefs: {}, token_id: 'T1',
    access: { all: true, level: 'edit', manage: true, general: true, sections: {}, lists: {} },
  };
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
    expect(target.textContent).toContain('check for assigned tasks');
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
