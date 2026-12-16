// Unified client-side readiness for an agent: joins the roster entry (GET /agents) with
// connection records (GET /agent-connections, admin-only) into one status badge, one
// plain-language detail line, and an immediate Chat readiness signal.

import { isOnline } from './agents.svelte';
import { turnLine, type AgentTurn, type TurnLine } from './chat';
import type { ConnectionData } from './connection-data.svelte';
import { connectionExpired, connectionStatus, type AgentConnection } from './connections';
import type { AgentEntry } from './types';

export type ReadinessTone = 'ready' | 'warn' | 'danger' | 'muted';

export interface AgentReadiness {
  badge: string;
  detail: string;
  tone: ReadinessTone;
  ready: boolean;
  notConnected: boolean;
  latest: AgentConnection | undefined;
}

export type ChatTurnStatus = TurnLine | 'not-connected' | 'offline';

function hasEverBeenSeen(entry: AgentEntry): boolean {
  return !!(entry.last_seen_at || entry.last_event_at || entry.live_streams > 0 || entry.online);
}

function latestConnection(rows: AgentConnection[], now: Date): AgentConnection | undefined {
  return rows.filter((c) => c.state !== 'revoked' && !connectionExpired(c, now)).at(-1) ?? rows.at(-1);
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
    };
  }

  const latest = latestConnection(data.rows, now);
  if (latest) {
    const status = connectionStatus(latest, now);
    if (status.label === 'Ready') {
      return { badge: status.label, detail: status.detail, tone: 'ready', ready: true, notConnected: false, latest };
    }
    if (status.label === 'Needs attention') {
      return { badge: status.label, detail: status.detail, tone: 'danger', ready: false, notConnected: true, latest };
    }
    if (status.label === 'Status unknown') {
      return { badge: status.label, detail: status.detail, tone: 'muted', ready: false, notConnected: false, latest };
    }
    if (status.label === 'Connected; test not run') {
      return { badge: status.label, detail: status.detail, tone: 'warn', ready: false, notConnected: false, latest };
    }
    return { badge: status.label, detail: status.detail, tone: 'warn', ready: false, notConnected: true, latest };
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
        }
      : {
          badge: 'Not connected',
          detail: 'Manual delivery is set. Copy task briefs by hand, or set up a local connection.',
          tone: 'warn',
          ready: false,
          notConnected: true,
          latest: undefined,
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
        }
      : {
          badge: 'Not connected',
          detail: 'Waiting for its app to check Slate on a schedule. No activity seen yet.',
          tone: 'warn',
          ready: false,
          notConnected: true,
          latest: undefined,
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
    };
  }
  return {
    badge: 'Not connected',
    detail: 'No computer connected yet. Delivery is paused until setup is tested.',
    tone: 'warn',
    ready: false,
    notConnected: true,
    latest: undefined,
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
