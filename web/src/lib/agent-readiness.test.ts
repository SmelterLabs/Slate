import { describe, expect, it } from 'vitest';
import { agentReadiness, chatTurnReadiness } from './agent-readiness';
import type { AgentTurn } from './chat';
import type { ConnectionData } from './connection-data.svelte';
import type { AgentConnection } from './connections';
import { eventTypeLabel } from './history';
import type { AgentEntry } from './types';

const now = new Date('2026-11-02T20:00:00Z');

const baseEntry: AgentEntry = {
  account: { id: 'A1', handle: 'codex', display_name: 'Codex Runner', kind: 'agent' },
  wake: 'push',
  last_seen_at: null,
  last_seen_via: null,
  online: false,
  live_streams: 0,
  working: [],
  open_assigned: 1,
  events_24h: 0,
  last_event_at: null,
  throttled: 0,
};

const readyConn: AgentConnection = {
  id: 'C1',
  account_id: 'A1',
  label: 'Laptop',
  state: 'ready',
  capabilities: ['task'],
  last_seen_at: now.toISOString(),
  verified_at: now.toISOString(),
  detail: 'Agent test passed; connection active.',
};

const loaded = (rows: AgentConnection[], error: string | null = null): ConnectionData => ({
  rows,
  loaded: true,
  error,
});

describe('agentReadiness', () => {
  it('shows Not connected and paused delivery for an unseen push agent with no connections', () => {
    const r = agentReadiness(baseEntry, loaded([]), now);
    expect(r.badge).toBe('Not connected');
    expect(r.detail).toBe('No computer connected yet. Delivery is paused until setup is tested.');
    expect(r.tone).toBe('warn');
    expect(r.ready).toBe(false);
    expect(r.notConnected).toBe(true);
  });

  it('shows Ready when a local connection is active and verified', () => {
    const r = agentReadiness(baseEntry, loaded([readyConn]), now);
    expect(r.badge).toBe('Ready');
    expect(r.tone).toBe('ready');
    expect(r.ready).toBe(true);
    expect(r.notConnected).toBe(false);
  });

  it('shows Disconnected when the only connection was revoked', () => {
    const r = agentReadiness(baseEntry, loaded([{ ...readyConn, state: 'revoked' }]), now);
    expect(r.badge).toBe('Disconnected');
    expect(r.tone).toBe('warn');
    expect(r.notConnected).toBe(true);
  });

  it('keeps an older Ready connection when a newer pairing code expires', () => {
    const expiredServer: AgentConnection = {
      ...readyConn,
      id: 'C2',
      label: 'Backup laptop',
      state: 'expired',
      last_seen_at: null,
      verified_at: null,
      detail: 'Pairing code expired. Create a new connection.',
      expires_at: '2026-11-02T19:50:00Z',
    };
    const expiredWaiting: AgentConnection = {
      ...expiredServer,
      id: 'C3',
      state: 'waiting',
      expires_at: now.toISOString(),
    };
    const r1 = agentReadiness(baseEntry, loaded([readyConn, expiredServer]), now);
    expect(r1.badge).toBe('Ready');
    expect(r1.ready).toBe(true);
    expect(r1.latest?.id).toBe('C1');

    const r2 = agentReadiness(baseEntry, loaded([readyConn, expiredWaiting]), now);
    expect(r2.badge).toBe('Ready');
    expect(r2.ready).toBe(true);
    expect(r2.latest?.id).toBe('C1');

    const onlyExpired = agentReadiness(baseEntry, loaded([{ ...readyConn, state: 'revoked' }, expiredServer]), now);
    expect(onlyExpired.badge).toBe('Code expired');
    expect(onlyExpired.tone).toBe('warn');
    expect(onlyExpired.notConnected).toBe(true);
  });

  it('shows Needs attention with danger tone for problem connections', () => {
    const r = agentReadiness(baseEntry, loaded([{ ...readyConn, state: 'problem', detail: 'Runtime missing' }]), now);
    expect(r.badge).toBe('Needs attention');
    expect(r.detail).toBe('Runtime missing');
    expect(r.tone).toBe('danger');
  });

  it('shows unknown status without leaking offline when caller is not allowed', () => {
    const r = agentReadiness(baseEntry, undefined, now, { allowed: false });
    expect(r.badge).toBe('Status unknown');
    expect(r.detail).toContain('Connection status is not shared with your access');
    expect(r.notConnected).toBe(false);
  });

  it('distinguishes manual and scheduled agents with and without activity', () => {
    const manualUnseen = agentReadiness({ ...baseEntry, wake: 'manual' }, loaded([]), now);
    expect(manualUnseen.badge).toBe('Not connected');
    const manualSeen = agentReadiness({ ...baseEntry, wake: 'manual', last_seen_at: now.toISOString() }, loaded([]), now);
    expect(manualSeen.badge).toBe('Manual');

    const pullUnseen = agentReadiness({ ...baseEntry, wake: 'pull' }, loaded([]), now);
    expect(pullUnseen.badge).toBe('Not connected');
    const pullSeen = agentReadiness({ ...baseEntry, wake: 'pull', last_seen_at: now.toISOString() }, loaded([]), now);
    expect(pullSeen.badge).toBe('Scheduled');
  });

  it('derives capability-aware readiness for tasks, chat, and docs', () => {
    const taskOnly = agentReadiness(baseEntry, loaded([readyConn]), now);
    expect(taskOnly.capabilities).toEqual({ tasks: 'ready', chat: 'unsupported', docs: 'unsupported' });

    const fullConn: AgentConnection = {
      ...readyConn,
      capabilities: ['task', 'chat', 'doc', 'probe', 'stop_verify'],
    };
    const full = agentReadiness(baseEntry, loaded([fullConn]), now);
    expect(full.capabilities).toEqual({ tasks: 'ready', chat: 'ready', docs: 'ready' });

    const offline = agentReadiness(
      baseEntry,
      loaded([{ ...fullConn, state: 'offline', last_seen_at: '2026-11-02T18:00:00Z' }]),
      now,
    );
    expect(offline.capabilities).toEqual({ tasks: 'offline', chat: 'offline', docs: 'offline' });

    const waitingSecond: AgentConnection = {
      ...readyConn,
      id: 'C2',
      state: 'waiting',
      last_seen_at: null,
      verified_at: null,
      expires_at: '2026-11-02T20:10:00Z',
    };
    const keepsReady = agentReadiness(baseEntry, loaded([fullConn, waitingSecond]), now);
    expect(keepsReady.badge).toBe('Ready');
    expect(keepsReady.latest?.id).toBe('C1');
    expect(keepsReady.capabilities).toEqual({ tasks: 'ready', chat: 'ready', docs: 'ready' });
  });
});

describe('chatTurnReadiness', () => {
  const waiting: AgentTurn = { agent_id: 'A1', thread_id: null, state: 'waiting', since: now.toISOString() };

  it('immediately flags never-seen agents as not-connected for both admins and non-admins', () => {
    expect(chatTurnReadiness(waiting, baseEntry, loaded([]), now)).toBe('not-connected');
    expect(chatTurnReadiness(waiting, baseEntry, undefined, now)).toBe('not-connected');
  });

  it('allows waiting when the agent has a ready connection or was recently seen', () => {
    const expiredConn: AgentConnection = {
      ...readyConn,
      id: 'C2',
      state: 'expired',
      last_seen_at: null,
      verified_at: null,
      expires_at: '2026-11-02T19:50:00Z',
    };
    expect(chatTurnReadiness(waiting, baseEntry, loaded([readyConn]), now)).toBe('waiting');
    expect(chatTurnReadiness(waiting, baseEntry, loaded([readyConn, expiredConn]), now)).toBe('waiting');
    expect(chatTurnReadiness(waiting, { ...baseEntry, last_seen_at: '2026-11-02T18:00:00Z', online: false }, loaded([expiredConn]), now)).toBe('not-connected');
    expect(chatTurnReadiness(waiting, { ...baseEntry, last_seen_at: now.toISOString(), online: true }, loaded([]), now)).toBe('waiting');
    expect(chatTurnReadiness(waiting, { ...baseEntry, last_seen_at: now.toISOString(), online: true }, undefined, now)).toBe('waiting');
  });

  it('flags offline connection when admin has loaded connection data and agent is not online', () => {
    const seenLongAgo = { ...baseEntry, last_seen_at: '2026-11-02T18:00:00Z', online: false };
    const offlineConn: AgentConnection = { ...readyConn, state: 'offline', last_seen_at: '2026-11-02T18:00:00Z' };
    expect(chatTurnReadiness(waiting, seenLongAgo, loaded([offlineConn]), now)).toBe('offline');
    // Non-admin without connection data falls back gracefully to normal turnLine
    expect(chatTurnReadiness(waiting, seenLongAgo, undefined, now)).toBe('waiting');
  });

  it('never overrides working or expired turns', () => {
    expect(chatTurnReadiness({ ...waiting, state: 'working' }, baseEntry, loaded([]), now)).toBe('working');
    expect(chatTurnReadiness({ ...waiting, state: 'expired' }, baseEntry, loaded([]), now)).toBe('expired');
  });
});

describe('eventTypeLabel', () => {
  it('maps internal event keys to plain English', () => {
    expect(eventTypeLabel('item.reported')).toBe('progress reports');
    expect(eventTypeLabel('item.status_changed')).toBe('status changes');
    expect(eventTypeLabel('message.posted')).toBe('chat messages');
    expect(eventTypeLabel('custom.some_action')).toBe('some action');
  });
});
