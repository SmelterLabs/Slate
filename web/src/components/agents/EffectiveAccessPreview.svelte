<script lang="ts">
  // Exact effective-access preview for one agent account (GET /accounts/{id}/effective-access):
  // reachable projects/lists with levels, allowed/denied actions, and human sign-off rules.
  import { onMount } from 'svelte';
  import { get } from '../../lib/api';
  import type { EffectiveAccess } from '../../lib/types';

  let { accountId, displayName }: { accountId: string; displayName: string } = $props();

  let preview = $state<EffectiveAccess | null>(null);
  let error = $state<string | null>(null);

  onMount(async () => {
    try {
      preview = await get<EffectiveAccess>(`/accounts/${encodeURIComponent(accountId)}/effective-access`);
    } catch (e) {
      error = e instanceof Error ? e.message : 'Could not load effective access.';
    }
  });
</script>

<section class="access-preview" aria-label="Effective access for {displayName}">
  {#if error}
    <p class="muted">{error}</p>
  {:else if !preview}
    <p class="muted">Loading effective access…</p>
  {:else}
    <div class="ap-head">
      <strong>Effective access</strong>
      <span class="chip">{preview.role}</span>
      {#if preview.owner_account_id}
        <span class="chip tone-owner">Personal BYO · capped by owner</span>
      {/if}
      {#if preview.max_level}
        <span class="chip">Up to {preview.max_level}</span>
      {/if}
    </div>

    <div class="ap-grid">
      <div class="ap-col">
        <h4>Projects &amp; lists</h4>
        {#if !preview.lists.length}
          <p class="muted small">No lists reachable.</p>
        {:else}
          <ul class="ap-list">
            {#each preview.lists as l (l.id)}
              <li>
                <span class="ap-name">{l.name}{#if l.private} <span class="muted">(private)</span>{/if}</span>
                <span class="chip">{l.level}</span>
              </li>
            {/each}
          </ul>
        {/if}
      </div>

      <div class="ap-col">
        <h4>Actions &amp; guardrails</h4>
        {#if preview.actions_denied.length}
          <div class="denied-list">
            <span class="muted small">Denied:</span>
            {#each preview.actions.filter((a) => !a.allowed) as a (a.key)}
              <span class="chip warn" title={a.denied_by === 'owner' ? 'Denied by owner scope' : 'Denied by workspace rule'}>
                {a.label}{#if a.denied_by} ({a.denied_by}){/if}
              </span>
            {/each}
          </div>
        {:else}
          <p class="muted small">No action guardrails blocking this agent.</p>
        {/if}
        <p class="muted small">
          Completion: <b>{preview.sign_off.completion_mode === 'review_required' ? 'review required' : 'auto-close'}</b>
          · Approvals: <b>{preview.sign_off.runtime_approvals === 'workspace_member_only' ? 'workspace members only' : 'n/a'}</b>
        </p>
      </div>
    </div>
  {/if}
</section>

<style>
  .access-preview {
    margin-top: 12px;
    padding-top: 12px;
    border-top: 1px solid var(--line);
    font-size: 13px;
    display: grid;
    gap: 10px;
  }
  .ap-head {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 6px 8px;
  }
  .ap-grid {
    display: grid;
    grid-template-columns: minmax(0, 1fr) minmax(0, 1fr);
    gap: 14px;
  }
  .ap-col h4 {
    margin: 0 0 6px;
    font-size: 12px;
    color: var(--muted);
    text-transform: uppercase;
    letter-spacing: 0.03em;
  }
  .ap-list {
    list-style: none;
    margin: 0;
    padding: 0;
    display: grid;
    gap: 4px;
    max-height: 140px;
    overflow-y: auto;
  }
  .ap-list li {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 8px;
    padding: 3px 6px;
    border: 1px solid var(--line);
    border-radius: 6px;
  }
  .ap-name {
    min-width: 0;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .chip {
    display: inline-flex;
    align-items: center;
    font-size: 11px;
    padding: 1px 7px;
    border-radius: 999px;
    background: var(--chip);
    white-space: nowrap;
  }
  .chip.tone-owner {
    background: var(--accent-soft);
    color: var(--accent-ink);
  }
  .denied-list {
    display: flex;
    flex-direction: column;
    align-items: flex-start;
    gap: 4px;
    margin-bottom: 8px;
  }
  .chip.warn {
    background: color-mix(in srgb, var(--danger) 16%, transparent);
    color: var(--danger-ink);
    white-space: normal;
    line-height: 1.35;
    border-radius: 6px;
    padding: 3px 8px;
    max-width: 100%;
    overflow-wrap: anywhere;
  }
  .small {
    font-size: 12px;
    margin: 0 0 6px;
  }
  @media (max-width: 700px) {
    .ap-grid {
      grid-template-columns: minmax(0, 1fr);
    }
  }
</style>
