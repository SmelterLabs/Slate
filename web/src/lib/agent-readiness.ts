// Unified client-side readiness for an agent: joins the roster entry (GET /agents) with
// connection records (GET /agent-connections, admin-only) into one status badge, one
// plain-language detail line, and an immediate Chat readiness signal.

import { isOnline } from './agents.svelte';
import { turnLine, type AgentTurn, type TurnLine } from './chat';
import type { ConnectionData } from './connection-data.svelte';
import { connectionStatus, type AgentConnection } from './connections';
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

const STATUS_RANK: Record<string, number> = {
  Ready: 7,
  'Connected; test not run': 6,
  'Waiting for your computer': 5,
  Offline: 4,
  'Needs attention': 3,
  'Code expired': 2,
  'Status unknown': 1,
};

interface SelectedConnection {
  row: AgentConnection;
  status: ReturnType<typeof connectionStatus>;
}

function isLocalWake(wake: AgentEntry['wake']): boolean {
  return !wake || wake === 'push';
}

function selectConnection(
  rows: AgentConnection[],
  now: Date,
  wake: AgentEntry['wake'],
): SelectedConnection | undefined {
  let best: SelectedConnection | undefined;
  let bestRank = -1;
  let bestSeen = Number.NEGATIVE_INFINITY;
  let newestRevoked: AgentConnection | undefined;

  for (const row of rows) {
    if (row.state === 'revoked') {
      newestRevoked = row;
      continue;
    }
    const status = connectionStatus(row, now);
    const rank = STATUS_RANK[status.label] ?? 0;
    const parsed = row.last_seen_at ? Date.parse(row.last_seen_at) : Number.NEGATIVE_INFINITY;
    const seen = Number.isFinite(parsed) ? parsed : Number.NEGATIVE_INFINITY;
    if (rank > bestRank || (rank === bestRank && seen >= bestSeen)) {
      best = { row, status };
      bestRank = rank;
      bestSeen = seen;
    }
  }

  if (best) return best;
  if (isLocalWake(wake) && newestRevoked) {
    return { row: newestRevoked, status: connectionStatus(newestRevoked, now) };
  }
  return undefined;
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

  const selected = selectConnection(data.rows, now, entry.wake);
  if (selected && (isLocalWake(entry.wake) || selected.status.label === 'Ready')) {
    const { row: latest, status } = selected;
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

/** Immediate readiness check for a waiting Chat turn. Non-admins fall back to GET /agents presence. */
export function chatTurnReadiness(
  turn: AgentTurn,
  entry: AgentEntry | undefined,
  data: ConnectionData | undefined,
  now: Date,
): ChatTurnStatus {
  const base = turnLine(turn, now);
  if (turn.state !== 'waiting' || !entry) return base;

  const connLoaded = !!data?.loaded && !data.error;
  const selected = connLoaded ? selectConnection(data.rows, now, entry.wake) : undefined;
  if (selected?.status.label === 'Ready') return base;

  const everSeen = hasEverBeenSeen(entry);
  if (!everSeen) return 'not-connected';
  if (!isLocalWake(entry.wake)) return base;

  const onlineNow = entry.online || isOnline(entry, now);
  if (connLoaded && selected && !onlineNow) {
    if (selected.status.label === 'Offline' || selected.status.label === 'Needs attention') return 'offline';
    if (selected.status.label === 'Disconnected' || selected.status.label === 'Code expired') return 'not-connected';
  }
  return base;
}
