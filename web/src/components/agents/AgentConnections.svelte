<script lang="ts">
  import { fullStamp } from '../../lib/format';
  import { untrack, type Snippet } from 'svelte';
  import type { AgentReadiness } from '../../lib/agent-readiness';
  import { connections } from '../../lib/connection-data.svelte';
  import { connectionStatus } from '../../lib/connections';
  import { board } from '../../lib/store.svelte';
  import type { AgentEntry } from '../../lib/types';

  let {
    entry,
    admin,
    readiness,
    onconnect,
    delivery,
  }: {
    entry: AgentEntry;
    admin: boolean;
    readiness: AgentReadiness;
    onconnect: () => void;
    delivery?: Snippet;
  } = $props();
  let open = $state(false);
  let confirm = $state<string | null>(null);
  let busy = $state(false);
  let error = $state<string | null>(null);
  const allowed = $derived(admin || board.me?.account.id === entry.account.id);
  const data = $derived(connections.byAccount[entry.account.id]);
  const rows = $derived(data?.rows ?? []);

  $effect(() => {
    const id = entry.account.id;
    if (allowed) return untrack(() => connections.watch(id));
  });
  async function revoke(id: string) {
    if (!admin) return;
    busy = true; error = null;
    try { await connections.revoke(entry.account.id, id); confirm = null; }
    catch (e) { error = e instanceof Error ? e.message : 'Could not disconnect. Try again.'; }
    finally { busy = false; }
  }
</script>

<section class="connections" aria-label="Connections for {entry.account.display_name}">
  {#if allowed}
    <span class="sr-only" role="status" aria-live="polite">{readiness.badge}</span>
  {/if}
  <div class="readiness-bar">
    <p class="readiness-detail muted">{readiness.detail}</p>
    {#if allowed}
      <div class="readiness-actions">
        {#if admin}
          <button class="secondary nowrap" onclick={onconnect}>Set up connection</button>
        {/if}
        {@render delivery?.()}
        {#if rows.length > 0 || data?.error || open}
          <button class="link small nowrap" aria-expanded={open} onclick={() => (open = !open)}>Connections</button>
        {/if}
      </div>
    {/if}
  </div>
  {#if allowed && open}
    <div class="conn-drawer">
      {#if data?.error}
        <p role="alert">{data.error}</p>
        <button class="secondary" onclick={() => { error = null; confirm = null; void connections.load(entry.account.id); }}>Check again</button>
      {:else if data?.loaded && !rows.length}
        <p class="muted">No local computers connected. App access and scheduled checks do not require a local connection.</p>
      {/if}
      {#if rows.length}
        <ul>
          {#each rows as row (row.id)}
            {@const status = connectionStatus(row, board.now)}
            <li>
              <b>{row.label}</b> · <span>{status.label}</span>
              <p class="muted">{status.detail}</p>
              {#if row.last_seen_at}<p class="muted">Last check: {fullStamp(row.last_seen_at)}</p>{/if}
              {#if row.verified_at}<p class="muted">Last successful agent test: {fullStamp(row.verified_at)}</p>{/if}
              {#if admin && row.state !== 'revoked'}
                {#if confirm === row.id}
                  <p>Revoke this connection’s Slate access? This does not stop its process or revoke other connections.</p>
                  <button class="secondary" disabled={busy} onclick={() => void revoke(row.id)}>{busy ? 'Disconnecting…' : 'Revoke access'}</button>
                  <button class="link" disabled={busy} onclick={() => (confirm = null)}>Cancel</button>
                {:else}
                  <button class="secondary" onclick={() => (confirm = row.id)}>Disconnect</button>
                {/if}
              {/if}
            </li>
          {/each}
        </ul>
      {/if}
      {#if error}<p role="alert">{error}</p>{/if}
    </div>
  {/if}
</section>

<style>
  .connections {
    border-top: 1px solid var(--line);
    margin-top: 12px;
    padding-top: 12px;
    font-size: var(--fs-sm);
    overflow-wrap: anywhere;
  }
  .sr-only {
    position: absolute;
    width: 1px;
    height: 1px;
    padding: 0;
    margin: -1px;
    overflow: hidden;
    clip: rect(0, 0, 0, 0);
    white-space: nowrap;
    border: 0;
  }
  .readiness-bar {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    justify-content: space-between;
    gap: 10px 16px;
  }
  .readiness-detail {
    margin: 0;
    flex: 1 1 240px;
    font-size: 13px;
  }
  .readiness-actions {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 10px 12px;
    flex: 0 1 auto;
  }
  .nowrap {
    white-space: nowrap;
  }
  .conn-drawer {
    margin-top: 10px;
  }
  .conn-drawer p {
    margin: 4px 0 8px;
  }
  ul {
    list-style: none;
    margin: 8px 0;
    padding: 0;
  }
  li {
    border-top: 1px solid var(--line);
    padding: 8px 0;
  }
  .secondary {
    font: inherit;
    color: var(--text);
    background: var(--panel);
    border: 1px solid var(--line-strong);
    border-radius: var(--radius);
    padding: 5px 12px;
    cursor: pointer;
  }
  .secondary:hover {
    background: var(--card-hover);
  }
</style>
