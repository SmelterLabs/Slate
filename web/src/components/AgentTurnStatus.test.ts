// @vitest-environment happy-dom
// A mention waiting on an agent that is then set to Manual reads "can't answer here", and Clear
// takes that line away, in chat and on a page.
import { flushSync, mount, unmount, type Component } from 'svelte';
import { afterEach, expect, it } from 'vitest';
import { agents } from '../lib/agents.svelte';
import type { AgentTurn } from '../lib/chat';
import { chat } from '../lib/chat.svelte';
import { docs } from '../lib/docs.svelte';
import { board } from '../lib/store.svelte';
import type { AgentEntry, Me } from '../lib/types';
import AgentWorking from './chat/AgentWorking.svelte';
import DocTurns from './docs/DocTurns.svelte';

const account = { id: 'A1', handle: 'my-agent', display_name: 'My Agent', kind: 'agent' as const };
const entry = (wake: string) => ({
  account, last_seen_at: null, last_seen_via: null, online: false, live_streams: 0, working: [],
  open_assigned: 0, events_24h: 0, last_event_at: null, throttled: 0, wake,
}) as AgentEntry;
const turn = (state: AgentTurn['state']): AgentTurn => ({ agent_id: 'A1', thread_id: null, state });

afterEach(() => {
  chat.turns = {};
  docs.turns = {};
  agents.roster = [];
  board.accounts = {};
  board.me = null;
});

it.each([
  ['chat', chat, AgentWorking, { channel: 'P1' }],
  ['a page', docs, DocTurns, { docId: 'P1' }],
] as const)('%s: Clear works on a waiting agent switched to Manual, and leaves its next turn', (_, store, view, place) => {
  board.me = { account: { id: 'ME', handle: 'alex', display_name: 'Alex', kind: 'person', role: 'member' }, scopes: ['read', 'write'], token_id: 'T', prefs: {} } as Me;
  board.accounts = { A1: account };
  agents.roster = [entry('push')];
  store.turns = { P1: [turn('waiting')] };
  const target = document.createElement('div');
  const app = mount(view as Component<Record<string, unknown>>, {
    target,
    props: { ...place, get turns() { return store.turns.P1; } },
  });
  try {
    flushSync();
    const line = () => target.querySelector('[data-agent="A1"]')?.getAttribute('data-agent-turn') ?? null;
    const button = () => target.querySelector<HTMLButtonElement>('[data-clear-turn]');
    expect([line(), button()]).toEqual(['not-connected', null]);
    agents.roster = [{ ...entry('push'), live_streams: 1, slots: 1, running: 1 }];
    flushSync();
    expect([line(), button()]).toEqual(['full', null]);
    agents.roster = [entry('manual')];
    flushSync();
    expect(line()).toBe('unsupported');
    button()!.click();
    flushSync();
    expect(line()).toBeNull();
    store.turns = { P1: [turn('working')] };
    flushSync();
    expect([line(), button()]).toEqual(['working', null]);
  } finally {
    unmount(app);
  }
});
