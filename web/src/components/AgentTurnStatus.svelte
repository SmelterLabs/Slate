<script lang="ts">
  // Shared agent turn-status banner/pill used by both Chat and Docs.
  // Surfaces waiting, unsupported, working, unable-to-answer (with safe failure summary),
  // expired, retry, and clear states so failed or released turns never disappear silently.
  import { untrack } from 'svelte';
  import { agents } from '../lib/agents.svelte';
  import { chatTurnReadiness } from '../lib/agent-readiness';
  import type { AgentTurn } from '../lib/chat';
  import { connections } from '../lib/connection-data.svelte';
  import { canManageConnections } from '../lib/connections';
  import { fullText } from '../lib/pickup';
  import { board } from '../lib/store.svelte';
  import type { Account } from '../lib/types';
  import Avatars from './Avatars.svelte';

  let {
    turns,
    onclear = null,
    onretry = null,
    ondismiss = null,
  }: {
    turns: AgentTurn[];
    onclear?: ((turn: AgentTurn) => void | Promise<unknown>) | null;
    onretry?: ((turn: AgentTurn, who: Account) => void | Promise<unknown>) | null;
    ondismiss?: ((turn: AgentTurn) => void) | null;
  } = $props();

  const canWatchConnections = $derived(canManageConnections(board.me));
  const waitingIds = $derived([...new Set(turns.filter((t) => t.state === 'waiting').map((t) => t.agent_id))]);

  $effect(() => {
    if (!canWatchConnections || !waitingIds.length) return;
    const ids = waitingIds;
    const stops = untrack(() => ids.map((id) => connections.watch(id)));
    return () => {
      for (const stop of stops) stop();
    };
  });

  const shown = $derived(
    turns.flatMap((t) => {
      const who = board.accounts[t.agent_id];
      if (!who) return [];
      const line = chatTurnReadiness(t, agents.entry(t.agent_id), connections.byAccount[t.agent_id], board.now);
      return [{ t, who, line }];
    }),
  );
  const person = $derived(board.me?.account.kind === 'person');
</script>

{#if shown.length}
  <div class="chat-working turn-status-list" role="status" aria-live="polite">
    {#each shown as { t, who, line } (`${t.agent_id}:${t.thread_id ?? ''}`)}
      <div
        class="chat-working-row turn-status-pill"
        class:tone-warn={line === 'expired' || line === 'unpicked' || line === 'offline' || line === 'not-connected' || line === 'unsupported'}
        class:tone-danger={line === 'unable'}
        data-agent-turn={line}
        data-agent={t.agent_id}
      >
        <Avatars people={[who]} />
        <span class="turn-status-text">
          {#if line === 'expired'}
            <span>{who.display_name} stopped answering</span>
          {:else if line === 'unable'}
            <span>{who.display_name} couldn’t answer</span>
            {#if t.summary}<span class="turn-status-summary muted">· {t.summary}</span>{/if}
          {:else if line === 'unsupported'}
            <span>{who.display_name} can’t answer here</span>
            {#if t.summary}<span class="turn-status-summary muted">· {t.summary}</span>{/if}
          {:else if line === 'not-connected'}
            <span title="{who.display_name} has no active connection yet. Check {who.display_name} on the Agents page."
              >{who.display_name} is not connected</span
            >
          {:else if line === 'offline'}
            <span title="{who.display_name}'s connection is offline. Check {who.display_name} on the Agents page."
              >{who.display_name} is offline</span
            >
          {:else if line === 'full'}
            <span>{who.display_name} {fullText(agents.entry(t.agent_id))}</span>
          {:else if line === 'unpicked'}
            <span title="No runner has taken this. Check {who.display_name} on the Agents page."
              >{who.display_name} hasn't picked this up</span
            >
          {:else}
            <span
              >{who.display_name} {t.state === 'working' ? 'is working' : 'will answer'}<span
                class="chat-working-dots"
                aria-hidden="true"><span>.</span><span>.</span><span>.</span></span
              ></span
            >
          {/if}
        </span>
        {#if person}
          <span class="turn-status-actions">
            {#if (line === 'unable' || line === 'expired') && onretry}
              <button
                type="button"
                class="link small"
                data-retry-turn
                title="Ask {who.display_name} to try again"
                onclick={() => void onretry(t, who)}>Retry</button
              >
            {/if}
            {#if line === 'expired' && onclear}
              <button
                type="button"
                class="link small"
                data-clear-turn
                title="{who.display_name}'s run ended without an answer: Clear ends it. Mentioning {who.display_name} again asks once more."
                onclick={() => void onclear(t)}>Clear</button
              >
            {:else if (line === 'unable' || line === 'unsupported') && ondismiss}
              <button
                type="button"
                class="link small"
                data-clear-turn
                title="Dismiss this status"
                onclick={() => ondismiss(t)}>Clear</button
              >
            {/if}
          </span>
        {/if}
      </div>
    {/each}
  </div>
{/if}

<style>
  .turn-status-list {
    display: flex;
    flex-direction: column;
    gap: 4px;
  }
  .turn-status-pill {
    display: flex;
    align-items: center;
    gap: 8px;
    flex-wrap: wrap;
    padding: 5px 10px;
    border-radius: var(--radius);
    background: var(--panel);
    border: 1px solid var(--line);
    font-size: var(--fs-sm);
  }
  .turn-status-pill.tone-warn {
    border-color: color-mix(in srgb, var(--warning) 45%, var(--line));
    background: color-mix(in srgb, var(--warning) 8%, var(--panel));
  }
  .turn-status-pill.tone-danger {
    border-color: color-mix(in srgb, var(--danger) 45%, var(--line));
    background: color-mix(in srgb, var(--danger) 8%, var(--panel));
  }
  .turn-status-text {
    display: inline-flex;
    align-items: center;
    flex-wrap: wrap;
    gap: 4px;
    flex: 1 1 160px;
    min-width: 0;
  }
  .turn-status-summary {
    font-size: var(--fs-xs);
    overflow-wrap: anywhere;
  }
  .turn-status-actions {
    display: inline-flex;
    align-items: center;
    gap: 8px;
    margin-left: auto;
  }
</style>
