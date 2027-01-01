// Unified client-side readiness for an agent: joins the roster entry (GET /agents) with
// connection records (GET /agent-connections) into one status badge, capability-aware
// readiness (Tasks / Chat / Docs), one plain-language detail line, and an immediate Chat
// readiness signal.

import { isOnline } from './agents.svelte';
import { fullText } from './pickup';
import { turnLine, type AgentTurn, type TurnLine } from './chat';
import type { ConnectionData } from './connection-data.svelte';
import { connectionExpired, connectionStatus, type AgentConnection, type ConnectionSummary } from './connections';
import type { AgentEntry } from './types';

export type ReadinessTone = 'ready' | 'warn' | 'danger' | 'muted';
export type CapabilityStatus = 'ready' | 'connected' | 'unsupported' | 'offline' | 'unknown';

export interface CapabilityReadiness {
  tasks: CapabilityStatus;
  chat: CapabilityStatus;
  docs: CapabilityStatus;
}

export interface AgentReadiness {
  badge: string;
  detail: string;
  tone: ReadinessTone;
  ready: boolean;
  notConnected: boolean;
  latest: AgentConnection | undefined;
  capabilities: CapabilityReadiness;
}

export type ChatTurnStatus = TurnLine | 'not-connected' | 'offline' | 'full';

const UNKNOWN_CAPS: CapabilityReadiness = { tasks: 'unknown', chat: 'unknown', docs: 'unknown' };

function hasEverBeenSeen(entry: AgentEntry): boolean {
  return !!(entry.last_seen_at || entry.last_event_at || entry.live_streams > 0 || entry.online);
}

function hasCapability(row: AgentConnection, kind: 'tasks' | 'chat' | 'docs'): boolean {
  const caps = row.capabilities ?? [];
  if (kind === 'tasks') return caps.includes('tasks') || caps.includes('task');
  if (kind === 'docs') return caps.includes('docs') || caps.includes('doc');
  return caps.includes('chat');
}

function latestConnection(rows: AgentConnection[], now: Date): AgentConnection | undefined {
  const active = rows.filter((c) => c.state !== 'revoked' && !connectionExpired(c, now));
  // Prefer an active Ready connection when multiple connections exist (e.g. a second laptop waiting).
  const ready = active.filter((c) => connectionStatus(c, now).label === 'Ready');
  if (ready.length) return ready.at(-1);
  return active.at(-1) ?? rows.at(-1);
}

/** Derive per-work-kind readiness (Tasks, Chat, Docs) from live connections and optional summary. */
export function capabilityReadiness(
  rows: AgentConnection[],
  summary: ConnectionSummary | null | undefined,
  now: Date,
): CapabilityReadiness {
  const active = rows.filter((c) => c.state !== 'revoked' && !connectionExpired(c, now) && c.state !== 'waiting');
  if (!active.length && !summary?.has_connections) return UNKNOWN_CAPS;

  const healthy = active.filter((c) => {
    const label = connectionStatus(c, now).label;
    return label === 'Ready' || label === 'Connected; test not run';
  });

  if (!healthy.length) {
    if (summary && summary.healthy_connections > 0) {
      const fromSummary = (kind: 'tasks' | 'chat' | 'docs'): CapabilityStatus =>
        summary.by_work_kind[kind]?.supported ? 'ready' : 'unsupported';
      return { tasks: fromSummary('tasks'), chat: fromSummary('chat'), docs: fromSummary('docs') };
    }
    return { tasks: 'offline', chat: 'offline', docs: 'offline' };
  }

  const forKind = (kind: 'tasks' | 'chat' | 'docs'): CapabilityStatus => {
    const supporting = healthy.filter((c) => hasCapability(c, kind));
    if (!supporting.length) return 'unsupported';
    return supporting.some((c) => connectionStatus(c, now).label === 'Ready') ? 'ready' : 'connected';
  };

  return { tasks: forKind('tasks'), chat: forKind('chat'), docs: forKind('docs') };
}

/** Combine an agent's roster entry and connection store record into one card status. */
export function agentReadiness(
  entry: AgentEntry,
  data: ConnectionData | undefined,
  now: Date,
  options: { allowed?: boolean } = {},
): AgentReadiness {
  const allowed = options.allowed ?? true;
  if (!allowed) {
    return {
      badge: 'Status unknown',
      detail: 'Connection status is not shared with your access. It is unknown, not offline.',
      tone: 'muted',
      ready: false,
      notConnected: false,
      latest: undefined,
      capabilities: UNKNOWN_CAPS,
    };
  }
  if (!data?.loaded) {
    return {
      badge: 'Checking connection…',
      detail: 'Checking connection status…',
      tone: 'muted',
      ready: false,
      notConnected: false,
      latest: undefined,
      capabilities: UNKNOWN_CAPS,
    };
  }
  if (data.error) {
    return {
      badge: 'Status unknown',
      detail: data.error,
      tone: 'muted',
      ready: false,
      notConnected: false,
      latest: undefined,
      capabilities: UNKNOWN_CAPS,
    };
  }

  const capabilities = capabilityReadiness(data.rows, data.summary, now);
  const latest = latestConnection(data.rows, now);
  if (latest) {
    const status = connectionStatus(latest, now);
    if (status.label === 'Ready') {
      return { badge: status.label, detail: status.detail, tone: 'ready', ready: true, notConnected: false, latest, capabilities };
    }
    if (status.label === 'Needs attention') {
      return { badge: status.label, detail: status.detail, tone: 'danger', ready: false, notConnected: true, latest, capabilities };
    }
    if (status.label === 'Status unknown') {
      return { badge: status.label, detail: status.detail, tone: 'muted', ready: false, notConnected: false, latest, capabilities };
    }
    if (status.label === 'Connected; test not run') {
      return { badge: status.label, detail: status.detail, tone: 'warn', ready: false, notConnected: false, latest, capabilities };
    }
    return { badge: status.label, detail: status.detail, tone: 'warn', ready: false, notConnected: true, latest, capabilities };
  }

  const seen = hasEverBeenSeen(entry);
  if (entry.wake === 'manual') {
    return seen
      ? {
          badge: 'Manual',
          detail: 'Copy task briefs by hand or use its own app. No local computer connected.',
          tone: 'muted',
          ready: false,
          notConnected: false,
          latest: undefined,
          capabilities,
        }
      : {
          badge: 'Not connected',
          detail: 'Manual delivery is set. Copy task briefs by hand, or set up a local connection.',
          tone: 'warn',
          ready: false,
          notConnected: true,
          latest: undefined,
          capabilities,
        };
  }
  if (entry.wake === 'pull') {
    return seen
      ? {
          badge: 'Scheduled',
          detail: 'Its own app checks Slate on a schedule. Recent activity seen.',
          tone: 'ready',
          ready: false,
          notConnected: false,
          latest: undefined,
          capabilities,
        }
      : {
          badge: 'Not connected',
          detail: 'Waiting for its app to check Slate on a schedule. No activity seen yet.',
          tone: 'warn',
          ready: false,
          notConnected: true,
          latest: undefined,
          capabilities,
        };
  }
  if (seen) {
    return {
      badge: 'Setup not verified',
      detail: 'Activity seen, but no local connection has passed an agent test yet.',
      tone: 'warn',
      ready: false,
      notConnected: false,
      latest: undefined,
      capabilities,
    };
  }
  return {
    badge: 'Not connected',
    detail: 'No computer connected yet. Delivery is paused until setup is tested.',
    tone: 'warn',
    ready: false,
    notConnected: true,
    latest: undefined,
    capabilities,
  };
}

/** Immediate readiness check for a waiting Chat or Doc turn. Non-admins fall back to GET /agents presence. */
export function chatTurnReadiness(
  turn: AgentTurn,
  entry: AgentEntry | undefined,
  data: ConnectionData | undefined,
  now: Date,
): ChatTurnStatus {
  const base = turnLine(turn, now);
  if (turn.state !== 'waiting' || !entry) return base;
  if (entry.wake === 'manual') return 'unsupported';
  if (fullText(entry)) return 'full';

  const connLoaded = !!data?.loaded && !data.error;
  const latest = connLoaded ? latestConnection(data.rows, now) : undefined;
  const latestStatus = latest ? connectionStatus(latest, now) : null;
  if (latestStatus?.label === 'Ready') return base;

  const everSeen = hasEverBeenSeen(entry);
  const onlineNow = entry.online || isOnline(entry, now);

  if (!everSeen) return 'not-connected';
  if (connLoaded && latestStatus && !onlineNow) {
    if (latestStatus.label === 'Offline' || latestStatus.label === 'Needs attention') return 'offline';
    if (latestStatus.label === 'Disconnected' || latestStatus.label === 'Code expired') return 'not-connected';
  }
  return base;
}
