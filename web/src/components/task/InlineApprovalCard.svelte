<script lang="ts">
  // Inline command approval card rendered directly inside the card chat while an agent run is
  // paused for approval. Displays the tool, command, and description with Approve Once / Deny
  // buttons (plus Allow Session when included in the runtime's choices).
  import { plainlyVisible, type ApprovalChoice, type LiveApproval } from '../../lib/liveactivity.svelte';
  import { canDecideApproval } from '../../lib/permissions';
  import { board } from '../../lib/store.svelte';
  import type { Account } from '../../lib/types';
  import Icon from '../Icon.svelte';

  let { itemId, listId, approval, agent = null }: {
    itemId: string;
    listId: string | null;
    approval: LiveApproval;
    /** Whose command it is: only its owner decides for a member's personal agent. */
    agent?: Account | null;
  } = $props();

  let submission = $state<{ itemId: string; requestId: string; choice: ApprovalChoice } | null>(null);
  const submitting = $derived(
    submission && submission.itemId === itemId && submission.requestId === approval.request_id
      ? submission.choice
      : null,
  );
  const decided = $derived(approval.decided ?? null);
  const busy = $derived(submitting !== null || decided !== null);
  const canDecide = $derived(canDecideApproval(board.me, listId, agent));
  const owner = $derived(agent?.owner_account_id ? board.accountName(agent.owner_account_id) : undefined);
  const allowOnce = $derived(approval.choices.includes('once') && !approval.truncated);
  const allowSession = $derived(approval.choices.includes('session') && !approval.truncated);
  const command = $derived(plainlyVisible(approval.command ?? ''));
  /** A command this long scrolls inside its box: say so, or its end goes unread. */
  const longCommand = $derived(command.length > 600 || command.split('\n').length > 12);

  // Nothing is approved before its end has been on screen: blank lines can push the part that
  // matters below the box.
  let box = $state<HTMLPreElement>();
  let unread = $state(false);
  function look() {
    if (box && box.scrollTop + box.clientHeight >= box.scrollHeight - 4) unread = false;
  }
  $effect(() => {
    void command;
    unread = !!box;
    look();
  });

  async function pick(choice: ApprovalChoice) {
    if (busy || !canDecide) return;
    const currentItemId = itemId;
    const currentRequestId = approval.request_id;
    submission = { itemId: currentItemId, requestId: currentRequestId, choice };
    const ok = await board.decideApproval(currentItemId, currentRequestId, choice);
    if (!ok && submission?.itemId === currentItemId && submission?.requestId === currentRequestId) {
      submission = null;
    }
  }

  function decisionLabel(choice: ApprovalChoice): string {
    if (choice === 'deny') return 'Denied';
    if (choice === 'session') return 'Allowed for session';
    return 'Approved once';
  }
</script>

<div class="approval-card" data-inline-approval={approval.request_id} role="region" aria-label="Command approval required">
  <div class="approval-head">
    <span class="approval-title">
      <Icon name="alert" size={14} />
      <strong>Approval required</strong>
      {#if approval.tool}<span class="approval-tool">{plainlyVisible(approval.tool)}</span>{/if}
    </span>
    {#if decided}
      <span class="approval-status" class:denied={decided.choice === 'deny'} data-approval-decided={decided.choice}>
        {decisionLabel(decided.choice)}{decided.by ? ` by @${decided.by}` : ''}
      </span>
    {/if}
  </div>
  {#if approval.description}
    <p class="approval-desc" data-approval-description>{plainlyVisible(approval.description)}</p>
  {/if}
  {#if approval.command}
    {#if longCommand && !approval.truncated}
      <p class="approval-note" data-approval-long>
        Long command ({command.split('\n').length.toLocaleString()} lines, {command.length.toLocaleString()} characters). Scroll to its end to approve it.
      </p>
    {/if}
    <!-- svelte-ignore a11y_no_noninteractive_tabindex (a long command scrolls, so the keyboard must reach it) -->
    <pre class="approval-cmd" data-approval-command bind:this={box} onscroll={look} tabindex={longCommand || unread ? 0 : undefined}><code>{command}</code></pre>
  {/if}
  {#if approval.truncated}
    <p class="approval-note" data-approval-truncated>
      This request is too long to show in full, so it cannot be approved here. Approve it in the agent's own app, or deny it.
    </p>
  {/if}
  {#if !decided}
    {#if canDecide}
      <div class="approval-actions">
        {#if allowOnce}
          <button
            type="button"
            class="primary"
            data-approval-choice="once"
            disabled={busy || unread}
            title={unread ? 'Scroll to the end of the command first' : undefined}
            onclick={() => pick('once')}
          >
            {submitting === 'once' ? 'Approving…' : 'Approve Once'}
          </button>
        {/if}
        {#if allowSession}
          <button
            type="button"
            class="secondary"
            data-approval-choice="session"
            disabled={busy || unread}
            title={unread ? 'Scroll to the end of the command first' : undefined}
            onclick={() => pick('session')}
          >
            {submitting === 'session' ? 'Allowing…' : 'Allow Session'}
          </button>
        {/if}
        <button
          type="button"
          class="danger"
          data-approval-choice="deny"
          disabled={busy}
          onclick={() => pick('deny')}
        >
          {submitting === 'deny' ? 'Denying…' : 'Deny'}
        </button>
      </div>
    {:else}
      <p class="approval-readonly" data-approval-readonly>
        {owner && agent?.owner_account_id !== board.me?.account.id
          ? `Waiting for ${owner}: this agent runs on their computer`
          : 'Waiting for someone who can approve'}
      </p>
    {/if}
  {/if}
</div>

<style>
  .approval-card {
    margin-top: 8px;
    padding: 10px 12px;
    border-radius: 8px;
    border: 1px solid color-mix(in srgb, var(--prio-high) 45%, transparent);
    background: color-mix(in srgb, var(--prio-high) 8%, var(--panel));
    font-size: 12.5px;
    color: var(--text);
  }
  .approval-head {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 8px;
    flex-wrap: wrap;
    margin-bottom: 6px;
  }
  .approval-title {
    display: inline-flex;
    align-items: center;
    gap: 6px;
    color: var(--review-ink, var(--text));
  }
  .approval-tool {
    padding: 1px 6px;
    border-radius: 999px;
    border: 1px solid var(--line);
    background: var(--card);
    font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
    font-size: 11px;
    color: var(--muted);
  }
  .approval-status {
    font-size: 11.5px;
    font-weight: 600;
    color: var(--done-ink, var(--success));
  }
  .approval-status.denied {
    color: var(--danger-ink, var(--danger));
  }
  .approval-desc {
    margin: 0 0 6px;
    color: var(--text);
    line-height: 1.45;
    overflow-wrap: anywhere;
  }
  .approval-note {
    margin: 0 0 6px;
    font-weight: 600;
    line-height: 1.45;
  }
  .approval-cmd {
    margin: 0 0 8px;
    padding: 6px 8px;
    border-radius: 6px;
    border: 1px solid var(--line);
    background: var(--card);
    font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
    font-size: 11.5px;
    line-height: 1.45;
    white-space: pre-wrap;
    overflow-wrap: anywhere;
    max-height: 260px;
    overflow-y: auto;
  }
  .approval-actions {
    display: flex;
    align-items: center;
    gap: 8px;
    flex-wrap: wrap;
  }
  .approval-actions button {
    min-height: 28px;
    padding: 4px 10px;
    font-size: 12px;
  }
  .approval-actions button.danger {
    border: 1px solid color-mix(in srgb, var(--danger) 45%, transparent);
    background: color-mix(in srgb, var(--danger) 10%, transparent);
    color: var(--danger-ink, var(--danger));
  }
  .approval-actions button.danger:hover:not(:disabled) {
    background: color-mix(in srgb, var(--danger) 18%, transparent);
  }
  .approval-readonly {
    margin: 0;
    font-size: 12px;
    color: var(--muted);
    line-height: 1.4;
  }
</style>
