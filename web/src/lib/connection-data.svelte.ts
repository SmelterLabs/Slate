import { api, ApiError, get } from './api';
import type { AgentConnection, ConnectionSummary } from './connections';
import type { SlateEvent } from './types';

export interface ConnectionData {
  rows: AgentConnection[];
  summary?: ConnectionSummary | null;
  loaded: boolean;
  error: string | null;
}

/** How old an answer may get before a new roster asks again (`recheck`): one that failed or that no
 * event reaches this account about, and one with a connection that time or its token can end. */
const UNHEARD_MS = 10_000;
const LIVE_MS = 120_000;

/** Initial fetch + the board's existing SSE stream. No network timer. */
class Connections {
  byAccount = $state<Record<string, ConnectionData>>({});
  #scope = 0;
  #generation = new Map<string, number>();
  #watchers = new Map<string, number>();
  #unheard = new Set<string>();
  #askedAt = new Map<string, number>();

  /** `heard`: this account is sent the agent's connection events. An admin and the agent itself
   * are; a member is not, for their own agent (docs/permissions.md). */
  watch(id: string, heard = true): () => void {
    if (!heard) this.#unheard.add(id);
    this.#watchers.set(id, (this.#watchers.get(id) ?? 0) + 1);
    void this.load(id);
    const scope = this.#scope;
    return () => {
      if (scope !== this.#scope) return;
      const count = (this.#watchers.get(id) ?? 1) - 1;
      if (count) this.#watchers.set(id, count);
      else {
        this.#watchers.delete(id);
        this.#unheard.delete(id);
      }
    };
  }

  async load(id: string): Promise<void> {
    const scope = this.#scope;
    const generation = (this.#generation.get(id) ?? 0) + 1;
    this.#generation.set(id, generation);
    this.#askedAt.set(id, performance.now());
    this.byAccount[id] ??= { rows: [], summary: null, loaded: false, error: null };
    const current = () => scope === this.#scope && generation === this.#generation.get(id);
    try {
      const result = await get<{ connections: AgentConnection[]; summary?: ConnectionSummary | null }>(`/agent-connections?account_id=${encodeURIComponent(id)}`);
      if (current()) this.byAccount[id] = { rows: result.connections, summary: result.summary ?? null, loaded: true, error: null };
    } catch (err) {
      if (!current()) return;
      this.byAccount[id] = { rows: [], summary: null, loaded: true, error: err instanceof ApiError && [403, 404].includes(err.status)
        ? 'Connection details are not available with your access.'
        : 'Could not check the connection. Try again; its status is unknown.' };
    }
  }

  onEvent(ev: SlateEvent) {
    if (!ev.type.startsWith('agent.connection_')) return;
    const account = (ev.after as { account_id?: string } | null)?.account_id
      ?? (ev.before as { account_id?: string } | null)?.account_id;
    // Redacted events may omit account metadata; re-read only already entitled, open panels.
    for (const id of this.#watchers.keys()) if (!account || account === id) void this.load(id);
  }

  /** The roster was read again: so is what no event would put right. */
  recheck() {
    for (const id of this.#watchers.keys()) {
      const { rows, error } = this.byAccount[id];
      const live = rows.some((c) => c.state !== 'revoked' && c.state !== 'expired');
      const keep = error || this.#unheard.has(id) ? UNHEARD_MS : live ? LIVE_MS : Infinity;
      if (performance.now() - this.#askedAt.get(id)! >= keep) void this.load(id);
    }
  }

  async revoke(accountId: string, id: string) {
    await api('DELETE', `/agent-connections/${encodeURIComponent(id)}`);
    await this.load(accountId);
    if (this.byAccount[accountId]?.rows.find((c) => c.id === id)?.state !== 'revoked') {
      throw new Error('Revocation was requested, but could not be confirmed. Check the connection again.');
    }
  }

  reset() {
    this.#scope++;
    this.#generation.clear();
    this.#watchers.clear();
    this.#unheard.clear();
    this.#askedAt.clear();
    this.byAccount = {};
  }
}
export const connections = new Connections();
