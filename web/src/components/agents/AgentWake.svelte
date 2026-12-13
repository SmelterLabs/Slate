<script lang="ts">
  // How Slate reaches one agent (accounts.wake), on its Agents-page card: a runner (push), its
  // own app's scheduler (pull: shows the prompt to save there), or a person carrying the task
  // (manual: Copy brief on the card). Admins change it here.
  import { patch } from '../../lib/api';
  import { saveControl } from '../../lib/control';
  import { board } from '../../lib/store.svelte';
  import type { Account, Wake } from '../../lib/types';
  import Icon from '../Icon.svelte';

  let { account, wake, admin, onchange }: { account: Account; wake: Wake; admin: boolean; onchange: () => void } =
    $props();

  const LABEL: Record<Wake, string> = {
    push: 'A local connection (Run now sends a task)',
    pull: 'Its own app checks Slate on a schedule',
    manual: 'By hand or in its app (Copy brief)',
  };

  const PULL_PROMPT = `Check my Slate tasks. Use slate_work with action "next" and params containing kinds: ["task"]. If it returns a task, keep item.id and lease.run_id as item_id and run_id. Do the task and send progress with slate_work "heartbeat" using those IDs. Then call slate_work "finish" with the same IDs and outcome "done", "review" (set status to one line of what to check), or "answered" (include your reply), "ask" (include a one-line question and the person's handle as waiting_on), or "blocked" (if waiting on another agent, set waiting_on to its handle). Repeat until "next" returns no task, then stop. Stop if a lease call reports a conflict.`;

  let showPrompt = $state(false);

  async function set(next: Wake) {
    try {
      await patch(`/accounts/${account.id}`, { wake: next });
      const known = board.accounts[account.id];
      if (known) known.wake = next;
      onchange();
    } catch (e) {
      board.flash(e instanceof Error ? e.message : String(e));
    }
  }

  async function copy() {
    try {
      await navigator.clipboard.writeText(PULL_PROMPT);
      board.flash('Prompt copied');
    } catch {
      board.flash(PULL_PROMPT);
    }
  }
</script>

<div class="agent-wake" data-wake={wake}>
  <label class="wake-field">
    <span class="muted small"><Icon name="robot" size={13} /> Delivery mode</span>
    {#if admin}
      <select
        aria-label="How {account.display_name} is woken"
        value={wake}
        onchange={(e) => {
          const el = e.currentTarget;
          void saveControl(el, () => board.accounts[account.id]?.wake ?? wake, () => set(el.value as Wake));
        }}
      >
        {#each Object.entries(LABEL) as [k, text] (k)}<option value={k}>{text}</option>{/each}
      </select>
    {:else}
      <span class="small">{LABEL[wake]}</span>
    {/if}
  </label>
  {#if wake === 'pull'}
    <button type="button" class="link small" aria-expanded={showPrompt} onclick={() => (showPrompt = !showPrompt)}
      >{showPrompt ? 'Hide scheduler prompt' : 'Prompt for its scheduler'}</button
    >
  {/if}
</div>
{#if wake === 'pull' && showPrompt}
  <div class="pull-prompt">
    <p class="muted small">
      Save this as a scheduled task in {account.display_name}'s app (for example every morning at 06:00), with
      Slate connected there.
    </p>
    <pre>{PULL_PROMPT}</pre>
    <button type="button" class="secondary" onclick={() => void copy()}>Copy prompt</button>
  </div>
{/if}

<style>
  .agent-wake {
    display: flex;
    flex-direction: column;
    gap: 8px;
    padding-top: 12px;
    border-top: 1px solid var(--line);
  }
  .wake-field {
    display: flex;
    flex-direction: column;
    gap: 6px;
  }
  .agent-wake select {
    width: 100%;
    max-width: 100%;
  }
  .agent-wake :global(svg) {
    vertical-align: -2px;
  }
  .pull-prompt pre {
    white-space: pre-wrap;
    font-size: 12px;
    padding: 8px;
    border-radius: 6px;
    background: var(--chip);
  }
  .secondary {
    font: inherit;
    color: var(--text);
    background: var(--panel);
    border: 1px solid var(--line);
    border-radius: 6px;
    padding: 6px 10px;
    cursor: pointer;
    white-space: nowrap;
  }
</style>
