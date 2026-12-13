<script lang="ts">
  import { fullStamp } from '../../lib/format';
  import { untrack } from 'svelte';
  import { connections } from '../../lib/connection-data.svelte';
  import { connectionStatus } from '../../lib/connections';
  import { board } from '../../lib/store.svelte';
  import type { AgentEntry } from '../../lib/types';

  let { entry, admin, onconnect }: { entry: AgentEntry; admin: boolean; onconnect: () => void } = $props();
  let confirm = $state<string | null>(null);
  let busy = $state(false);
  let error = $state<string | null>(null);
  const allowed = $derived(admin || board.me?.account.id === entry.account.id);
  const data = $derived(connections.byAccount[entry.account.id]);
  const rows = $derived(data?.rows ?? []);
  const latest = $derived(rows.filter((c) => c.state !== 'revoked').at(-1) ?? rows.at(-1));
  const summary = $derived(
    latest
      ? connectionStatus(latest, board.now).label
      : (entry.readiness?.label ?? 'Setup needed'),
  );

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
  {#if !allowed}
    <p class="muted">Connection status is not shared with your access.</p>
  {:else}
    <div class="conn-head">
      <p class="conn-summary" role="status" aria-live="polite">{!data?.loaded ? 'Checking connection…' : data.error ? 'Status unknown' : summary}</p>
      {#if admin}<button type="button" class="secondary" onclick={onconnect}>Set up a connection</button>{/if}
    </div>
    {#if data?.error}
      <p class="bad" role="alert">{data.error}</p>
      <button type="button" class="secondary" onclick={() => { error = null; confirm = null; void connections.load(entry.account.id); }}>Check again</button>
    {:else if data?.loaded && !rows.length}
      <p class="muted">No local computer is connected to {entry.account.display_name} yet.</p>
    {/if}
    {#if rows.length}
      <ul>
        {#each rows as row (row.id)}
          {@const status = connectionStatus(row, board.now)}
          <li>
            <div class="row-top">
              <b>{row.label}</b>
              <span class="chip">{status.label}</span>
            </div>
            <p class="muted">{status.detail}</p>
            {#if row.last_seen_at}<p class="muted">Last check: {fullStamp(row.last_seen_at)}</p>{/if}
            {#if row.verified_at}<p class="muted">Last successful agent test: {fullStamp(row.verified_at)}</p>{/if}
            {#if admin && row.state !== 'revoked'}
              {#if confirm === row.id}
                <p>Revoke this connection’s Slate access? This does not stop its process or revoke other connections.</p>
                <div class="inline">
                  <button type="button" class="danger" disabled={busy} onclick={() => void revoke(row.id)}>{busy ? 'Disconnecting…' : 'Revoke access'}</button>
                  <button type="button" class="link" disabled={busy} onclick={() => (confirm = null)}>Cancel</button>
                </div>
              {:else}
                <button type="button" class="secondary" onclick={() => (confirm = row.id)}>Disconnect</button>
              {/if}
            {/if}
          </li>
        {/each}
      </ul>
    {/if}
    {#if error}<p class="bad" role="alert">{error}</p>{/if}
  {/if}
</section>

<style>
  .connections { font-size: var(--fs-sm); overflow-wrap: anywhere; }
  .conn-head { display: flex; align-items: center; justify-content: space-between; gap: 10px; margin-bottom: 10px; }
  .conn-summary { margin: 0; font-weight: 600; color: var(--text); }
  .row-top { display: flex; align-items: center; justify-content: space-between; gap: 8px; margin-bottom: 4px; }
  .chip { font-size: var(--fs-xs); padding: 2px 8px; border-radius: var(--radius-pill); background: var(--chip); white-space: nowrap; }
  p { margin: 4px 0 8px; }
  ul { list-style: none; margin: 8px 0; padding: 0; }
  li { border-top: 1px solid var(--line); padding: 10px 0; }
  .bad { color: var(--danger-ink); }
  .secondary, .danger { font: inherit; border-radius: 6px; padding: 6px 10px; cursor: pointer; white-space: nowrap; }
  .secondary { color: var(--text); background: var(--panel); border: 1px solid var(--line); }
  .danger { background: var(--danger-fill); border: 1px solid var(--danger); color: #fff; }
</style>
