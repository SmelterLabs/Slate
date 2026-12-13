// @vitest-environment happy-dom
import { flushSync, mount, unmount } from 'svelte';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { connections } from '../../lib/connection-data.svelte';
import { eventTypeLabel } from '../../lib/history';
import { board } from '../../lib/store.svelte';
import type { AgentEntry } from '../../lib/types';
import AgentSetupChecklist from './AgentSetupChecklist.svelte';

const baseEntry: AgentEntry = {
  account: {
    id: 'ag1',
    handle: 'scout',
    display_name: 'Scout',
    kind: 'agent',
  },
  wake: 'manual',
  online: false,
  live_streams: 0,
  last_seen_at: null,
  last_seen_via: null,
  last_event_at: null,
  open_assigned: 0,
  events_24h: 0,
  throttled: 0,
  working: [],
};

const ctx = {
  name: () => 'Scout',
  status: () => undefined,
  title: () => undefined,
};

describe('AgentSetupChecklist', () => {
  beforeEach(() => {
    connections.reset();
    board.me = {
      account: {
        id: 'u1',
        handle: 'owner',
        display_name: 'Owner',
        kind: 'person',
        role: 'owner',
      },
      token_id: 'tok-owner',
      scopes: ['read', 'write', 'admin'],
      prefs: {},
      access: {
        all: true,
        level: 'edit',
        manage: true,
        general: true,
        sections: {},
        lists: {},
      },
    };
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => new Response(JSON.stringify({ connections: [] }), { status: 200 })),
    );
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    connections.reset();
    document.body.innerHTML = '';
  });

  it('shows 3-step onboarding and gates push delivery until a verified connection is ready', () => {
    const target = document.createElement('div');
    document.body.appendChild(target);
    connections.byAccount['ag1'] = { rows: [], loaded: true, error: null };

    const comp = mount(AgentSetupChecklist, {
      target,
      props: {
        entry: baseEntry,
        admin: true,
        privatePresence: false,
        ctx,
        onchanged: vi.fn(),
      },
    });
    flushSync();

    // Step 1 is done; push option is disabled until a ready connection exists.
    expect(target.textContent).toContain('Agent account created');
    expect(target.textContent).toContain('Connect your computer');
    expect(target.textContent).toContain('Verify connection');
    const pushOption = target.querySelector('option[value="push"]') as HTMLOptionElement | null;
    expect(pushOption?.disabled).toBe(true);

    // Simulate live SSE connection update to ready (probe_passed).
    const nowIso = new Date().toISOString();
    connections.byAccount['ag1'] = {
      loaded: true,
      error: null,
      rows: [
        {
          id: 'conn1',
          account_id: 'ag1',
          label: 'Work Laptop',
          state: 'ready',
          capabilities: [],
          last_seen_at: nowIso,
          verified_at: nowIso,
          detail: 'Agent test passed; connection active.',
        },
      ],
    };
    flushSync();

    expect(pushOption?.disabled).toBe(false);
    expect(target.textContent).toContain('Work Laptop');

    unmount(comp);
  });

  it('maps internal event types to plain-language labels', () => {
    expect(eventTypeLabel('item.created')).toBe('Tasks created');
    expect(eventTypeLabel('item.reported')).toBe('Progress reports');
    expect(eventTypeLabel('item.commented')).toBe('Comments posted');
    expect(eventTypeLabel('agent.connection_checked')).toBe('Connection checks');
    expect(eventTypeLabel('unknown.internal_key')).toBe('Workspace activity');
  });
});
