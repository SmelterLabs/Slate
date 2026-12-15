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

  it('keeps Ready when a newer non-ready or revoked connection is added', () => {
    const newerVariants: AgentConnection[] = [
      { ...readyConn, id: 'C2', label: 'Desktop', state: 'waiting', last_seen_at: null, verified_at: null },
      { ...readyConn, id: 'C3', label: 'Desktop', state: 'connected', verified_at: null },
      { ...readyConn, id: 'C4', label: 'Desktop', state: 'offline', last_seen_at: '2026-11-02T19:00:00Z' },
      { ...readyConn, id: 'C5', label: 'Desktop', state: 'problem', detail: 'Runtime missing' },
      { ...readyConn, id: 'C6', label: 'Desktop', state: 'expired', last_seen_at: null, verified_at: null },
      { ...readyConn, id: 'C7', label: 'Desktop', state: 'revoked' },
    ];

    for (const newer of newerVariants) {
      const r = agentReadiness(baseEntry, loaded([readyConn, newer]), now);
      expect(r.badge).toBe('Ready');
      expect(r.tone).toBe('ready');
      expect(r.ready).toBe(true);
      expect(r.notConnected).toBe(false);
      expect(r.latest).toEqual(readyConn);
    }
  });

  it('ranks non-revoked connection statuses by operational readiness and never lets revoked hide an active row', () => {
    const connected: AgentConnection = { ...readyConn, id: 'C-conn', state: 'connected', verified_at: null };
    const waiting: AgentConnection = { ...readyConn, id: 'C-wait', state: 'waiting', last_seen_at: null, verified_at: null };
    const offline: AgentConnection = { ...readyConn, id: 'C-off', state: 'offline', last_seen_at: '2026-11-02T19:00:00Z' };
    const problem: AgentConnection = { ...readyConn, id: 'C-prob', state: 'problem', detail: 'Runtime missing' };
    const expired: AgentConnection = { ...readyConn, id: 'C-exp', state: 'expired', last_seen_at: null, verified_at: null };
    const unknown: AgentConnection = { ...readyConn, id: 'C-unk', state: 'connected', last_seen_at: null, verified_at: null };
    const revoked: AgentConnection = { ...readyConn, id: 'C-rev', state: 'revoked' };

    expect(agentReadiness(baseEntry, loaded([connected, waiting, offline, problem, expired, unknown, revoked]), now).latest?.id).toBe('C-conn');
    expect(agentReadiness(baseEntry, loaded([waiting, offline, problem, expired, unknown, revoked]), now).latest?.id).toBe('C-wait');
    expect(agentReadiness(baseEntry, loaded([offline, problem, expired, unknown, revoked]), now).latest?.id).toBe('C-off');
    expect(agentReadiness(baseEntry, loaded([problem, expired, unknown, revoked]), now).latest?.id).toBe('C-prob');
    expect(agentReadiness(baseEntry, loaded([expired, unknown, revoked]), now).latest?.id).toBe('C-exp');
    expect(agentReadiness(baseEntry, loaded([unknown, revoked]), now).latest?.id).toBe('C-unk');
  });

  it('breaks ties within the same status rank by most recent last_seen_at and then newest array position', () => {
    const fresher: AgentConnection = { ...readyConn, id: 'C-fresh', last_seen_at: '2026-11-02T19:59:50Z' };
    const staler: AgentConnection = { ...readyConn, id: 'C-stale', last_seen_at: '2026-11-02T19:59:10Z' };
    expect(agentReadiness(baseEntry, loaded([fresher, staler]), now).latest?.id).toBe('C-fresh');

    const sameTimeOld: AgentConnection = { ...readyConn, id: 'C-old', last_seen_at: '2026-11-02T19:59:30Z' };
    const sameTimeNew: AgentConnection = { ...readyConn, id: 'C-new', last_seen_at: '2026-11-02T19:59:30Z' };
    expect(agentReadiness(baseEntry, loaded([sameTimeOld, sameTimeNew]), now).latest?.id).toBe('C-new');

    const waitingOld: AgentConnection = { ...readyConn, id: 'C-w1', state: 'waiting', last_seen_at: null, verified_at: null };
    const waitingNew: AgentConnection = { ...readyConn, id: 'C-w2', state: 'waiting', last_seen_at: null, verified_at: null };
    expect(agentReadiness(baseEntry, loaded([waitingOld, waitingNew]), now).latest?.id).toBe('C-w2');
  });

  it('gives manual and pull wake modes precedence over revoked and non-ready local connections', () => {
    const revoked: AgentConnection = { ...readyConn, id: 'C-rev', state: 'revoked' };
    const offline: AgentConnection = { ...readyConn, id: 'C-off', state: 'offline', last_seen_at: '2026-11-02T18:00:00Z' };

    const manualSeen = { ...baseEntry, wake: 'manual' as const, last_seen_at: '2026-11-02T18:00:00Z' };
    const pullSeen = { ...baseEntry, wake: 'pull' as const, last_seen_at: '2026-11-02T18:00:00Z' };

    expect(agentReadiness(manualSeen, loaded([revoked]), now)).toMatchObject({ badge: 'Manual', tone: 'muted', notConnected: false, latest: undefined });
    expect(agentReadiness(manualSeen, loaded([offline]), now)).toMatchObject({ badge: 'Manual', tone: 'muted', notConnected: false, latest: undefined });
    expect(agentReadiness(pullSeen, loaded([revoked]), now)).toMatchObject({ badge: 'Scheduled', tone: 'ready', notConnected: false, latest: undefined });
    expect(agentReadiness(pullSeen, loaded([offline]), now)).toMatchObject({ badge: 'Scheduled', tone: 'ready', notConnected: false, latest: undefined });

    // Unseen manual/pull agents with revoked rows still show Not connected
    expect(agentReadiness({ ...baseEntry, wake: 'manual' }, loaded([revoked]), now).badge).toBe('Not connected');
    expect(agentReadiness({ ...baseEntry, wake: 'pull' }, loaded([revoked]), now).badge).toBe('Not connected');

    // Active Ready connection still surfaces Ready even when wake is manual or pull
    expect(agentReadiness(manualSeen, loaded([readyConn, revoked]), now)).toMatchObject({ badge: 'Ready', tone: 'ready', ready: true, latest: readyConn });
    expect(agentReadiness(pullSeen, loaded([readyConn, revoked]), now)).toMatchObject({ badge: 'Ready', tone: 'ready', ready: true, latest: readyConn });
  });

  it('falls back to the newest revoked row when push or unset wake has only revoked rows', () => {
    const olderRevoked: AgentConnection = { ...readyConn, id: 'C-rev-1', state: 'revoked' };
    const newerRevoked: AgentConnection = { ...readyConn, id: 'C-rev-2', state: 'revoked' };

    const pushResult = agentReadiness(baseEntry, loaded([olderRevoked, newerRevoked]), now);
    expect(pushResult).toMatchObject({ badge: 'Disconnected', tone: 'warn', notConnected: true, latest: newerRevoked });

    const unsetWakeEntry: AgentEntry = { ...baseEntry, wake: undefined };
    const unsetResult = agentReadiness(unsetWakeEntry, loaded([olderRevoked, newerRevoked]), now);
    expect(unsetResult).toMatchObject({ badge: 'Disconnected', tone: 'warn', notConnected: true, latest: newerRevoked });
  });
});

describe('chatTurnReadiness', () => {
  const waiting: AgentTurn = { agent_id: 'A1', thread_id: null, state: 'waiting', since: now.toISOString() };

  it('immediately flags never-seen agents as not-connected for both admins and non-admins', () => {
    expect(chatTurnReadiness(waiting, baseEntry, loaded([]), now)).toBe('not-connected');
    expect(chatTurnReadiness(waiting, baseEntry, undefined, now)).toBe('not-connected');
  });

  it('allows waiting when the agent has a ready connection or was recently seen', () => {
    expect(chatTurnReadiness(waiting, baseEntry, loaded([readyConn]), now)).toBe('waiting');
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

  it('keeps normal waiting status when any connection is Ready despite newer offline, problem, expired, or revoked rows', () => {
    const seenLongAgo = { ...baseEntry, last_seen_at: '2026-11-02T18:00:00Z', online: false };
    const newerVariants: AgentConnection[] = [
      { ...readyConn, id: 'C2', state: 'offline', last_seen_at: '2026-11-02T18:00:00Z' },
      { ...readyConn, id: 'C3', state: 'problem', detail: 'Runtime missing' },
      { ...readyConn, id: 'C4', state: 'expired', last_seen_at: null, verified_at: null },
      { ...readyConn, id: 'C5', state: 'revoked' },
    ];

    for (const newer of newerVariants) {
      expect(chatTurnReadiness(waiting, seenLongAgo, loaded([readyConn, newer]), now)).toBe('waiting');
    }
  });

  it('ignores historical revoked or inactive local rows for seen manual and pull agents', () => {
    const revoked: AgentConnection = { ...readyConn, id: 'C-rev', state: 'revoked' };
    const offline: AgentConnection = { ...readyConn, id: 'C-off', state: 'offline', last_seen_at: '2026-11-02T18:00:00Z' };

    const manualSeen = { ...baseEntry, wake: 'manual' as const, last_seen_at: '2026-11-02T18:00:00Z', online: false };
    const pullSeen = { ...baseEntry, wake: 'pull' as const, last_seen_at: '2026-11-02T18:00:00Z', online: false };

    expect(chatTurnReadiness(waiting, manualSeen, loaded([revoked]), now)).toBe('waiting');
    expect(chatTurnReadiness(waiting, manualSeen, loaded([offline]), now)).toBe('waiting');
    expect(chatTurnReadiness(waiting, pullSeen, loaded([revoked]), now)).toBe('waiting');
    expect(chatTurnReadiness(waiting, pullSeen, loaded([offline]), now)).toBe('waiting');

    // Push agent with only revoked rows still flags not-connected when offline
    const pushSeen = { ...baseEntry, wake: 'push' as const, last_seen_at: '2026-11-02T18:00:00Z', online: false };
    expect(chatTurnReadiness(waiting, pushSeen, loaded([revoked]), now)).toBe('not-connected');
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
